use serde::{Deserialize, Serialize};

fn default_feedback_at() -> String {
    chrono::Utc::now().to_rfc3339()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ClipFeedback {
    pub id: String,
    pub clip_id: String,
    pub action: String,
    pub rating: Option<i32>,
    pub rationale_agreed: Option<bool>,
    pub written_reason: Option<String>,
    #[serde(default = "default_feedback_at")]
    pub feedback_at: String,
}

pub fn store_feedback(db: &crate::db::Database, feedback: &ClipFeedback) -> Result<(), String> {
    let conn = db.conn()?;
    let ts = if feedback.feedback_at.trim().is_empty() {
        chrono::Utc::now().to_rfc3339()
    } else {
        feedback.feedback_at.clone()
    };
    conn.execute(
        "INSERT INTO clip_feedback (id, clip_id, action, rating, rationale_agreed, written_reason, feedback_at)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
        rusqlite::params![
            feedback.id,
            feedback.clip_id,
            feedback.action,
            feedback.rating,
            feedback.rationale_agreed,
            feedback.written_reason,
            ts,
        ],
    )
    .map_err(|e| format!("Failed to store feedback: {}", e))?;
    Ok(())
}

/// Build a structured continuous-learning feedback summary from past user reviews
/// so the clustering engine and Ollama Qwen3 scorer adapt to the user's real taste.
pub fn get_feedback_summary(
    db: &crate::db::Database,
    game_id: Option<&str>,
    limit: usize,
) -> serde_json::Value {
    let Ok(conn) = db.conn() else {
        return serde_json::json!({ "approved_examples": [], "rejected_examples": [], "stats": {} });
    };

    let sql = if game_id.is_some() {
        "SELECT f.action, f.rationale_agreed, f.written_reason, c.title, c.composite_score, c.game_id, c.format_recommendation \
         FROM clip_feedback f LEFT JOIN clips c ON c.id = f.clip_id \
         WHERE (c.game_id = ?1 OR c.game_id IS NULL) \
         ORDER BY f.feedback_at DESC LIMIT ?2"
    } else {
        "SELECT f.action, f.rationale_agreed, f.written_reason, c.title, c.composite_score, c.game_id, c.format_recommendation \
         FROM clip_feedback f LEFT JOIN clips c ON c.id = f.clip_id \
         ORDER BY f.feedback_at DESC LIMIT ?1"
    };

    let mut approved: Vec<serde_json::Value> = Vec::new();
    let mut rejected: Vec<serde_json::Value> = Vec::new();
    let mut total_agreed: i64 = 0;
    let mut total_disagreed: i64 = 0;
    let mut total_approved: i64 = 0;
    let mut total_rejected: i64 = 0;
    let mut high_score_rejects: i64 = 0;
    let mut low_score_approves: i64 = 0;
    let mut standalone_complaints: i64 = 0;

    type FeedbackRow = (
        String,
        Option<i64>,
        Option<String>,
        Option<String>,
        Option<f64>,
        Option<String>,
    );
    let map_row = |r: &rusqlite::Row<'_>| -> rusqlite::Result<FeedbackRow> {
        Ok((
            r.get::<_, String>(0)?,
            r.get::<_, Option<i64>>(1)?,
            r.get::<_, Option<String>>(2)?,
            r.get::<_, Option<String>>(3)?,
            r.get::<_, Option<f64>>(4)?,
            r.get::<_, Option<String>>(6)?,
        ))
    };

    if let Ok(mut stmt) = conn.prepare(sql) {
        let collected: Vec<FeedbackRow> = if let Some(gid) = game_id {
            stmt.query_map(rusqlite::params![gid, limit as i64], map_row)
                .map(|rows| rows.filter_map(|r| r.ok()).collect())
                .unwrap_or_default()
        } else {
            stmt.query_map(rusqlite::params![limit as i64], map_row)
                .map(|rows| rows.filter_map(|r| r.ok()).collect())
                .unwrap_or_default()
        };

        for (action, agreed, reason, title, score, format_rec) in collected {
            let is_agreed = agreed.map(|v| v != 0);
            if is_agreed == Some(true) {
                total_agreed += 1;
            } else if is_agreed == Some(false) {
                total_disagreed += 1;
            }

            let item = serde_json::json!({
                "action": action,
                "title": title,
                "score": score,
                "rationale_agreed": is_agreed,
                "written_reason": reason,
                "format_recommendation": format_rec,
            });

            if action == "reject" || is_agreed == Some(false) {
                total_rejected += 1;
                if score.unwrap_or(0.0) >= 70.0 {
                    high_score_rejects += 1;
                }
                let reason_low = reason.as_deref().unwrap_or("").to_lowercase();
                if reason_low.contains("compilation")
                    || reason_low.contains("montage")
                    || reason_low.contains("standalone")
                    || reason_low.contains("weak alone")
                    || format_rec.as_deref() == Some("standalone")
                {
                    standalone_complaints += 1;
                }
                rejected.push(item);
            } else if action == "approve" || action == "favorite" || is_agreed == Some(true) {
                total_approved += 1;
                if let Some(sc) = score {
                    if sc > 0.0 && sc < 65.0 {
                        low_score_approves += 1;
                    }
                }
                approved.push(item);
            }
        }
    }

    // Per-signal lift learning from clip_signals joined with clip_feedback & clips
    let mut audio_app = 0.0f64;
    let mut audio_rej = 0.0f64;
    let mut scene_app = 0.0f64;
    let mut scene_rej = 0.0f64;
    let mut motion_app = 0.0f64;
    let mut motion_rej = 0.0f64;
    let mut reaction_app = 0.0f64;
    let mut reaction_rej = 0.0f64;

    let sig_sql = if game_id.is_some() {
        "SELECT s.signal_type, COALESCE(s.signal_value, 0.5), f.action, f.rationale_agreed \
         FROM clip_signals s \
         JOIN clips c ON c.id = s.clip_id \
         JOIN clip_feedback f ON f.clip_id = c.id \
         WHERE (c.game_id = ?1 OR c.game_id IS NULL) \
         ORDER BY f.feedback_at DESC LIMIT 400"
    } else {
        "SELECT s.signal_type, COALESCE(s.signal_value, 0.5), f.action, f.rationale_agreed \
         FROM clip_signals s \
         JOIN clips c ON c.id = s.clip_id \
         JOIN clip_feedback f ON f.clip_id = c.id \
         ORDER BY f.feedback_at DESC LIMIT 400"
    };

    type SigRow = (String, f64, String, Option<i64>);
    let map_sig = |r: &rusqlite::Row<'_>| -> rusqlite::Result<SigRow> {
        Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
    };

    if let Ok(mut stmt) = conn.prepare(sig_sql) {
        let rows: Vec<SigRow> = if let Some(gid) = game_id {
            stmt.query_map(rusqlite::params![gid], map_sig)
                .map(|it| it.filter_map(|r| r.ok()).collect())
                .unwrap_or_default()
        } else {
            stmt.query_map([], map_sig)
                .map(|it| it.filter_map(|r| r.ok()).collect())
                .unwrap_or_default()
        };

        for (sig_type, sig_val, action, agreed) in rows {
            let is_rejected = action == "reject" || agreed == Some(0);
            let is_approved = !is_rejected
                && (action == "approve" || action == "favorite" || agreed == Some(1));
            if !is_rejected && !is_approved {
                continue;
            }
            let w = sig_val.clamp(0.25, 1.5);
            let st = sig_type.to_lowercase();
            let bucket = if st.contains("audio") || st.contains("loud") || st.contains("volume") {
                Some((&mut audio_app, &mut audio_rej))
            } else if st.contains("scene") || st.contains("cut") {
                Some((&mut scene_app, &mut scene_rej))
            } else if st.contains("motion")
                || st.contains("kill")
                || st.contains("death")
                || st.contains("visual")
                || st.contains("action")
                || st.contains("telemetry")
            {
                Some((&mut motion_app, &mut motion_rej))
            } else if st.contains("reaction")
                || st.contains("speech")
                || st.contains("whisper")
                || st.contains("voice")
                || st.contains("comms")
                || st.contains("laugh")
            {
                Some((&mut reaction_app, &mut reaction_rej))
            } else {
                None
            };

            if let Some((app_acc, rej_acc)) = bucket {
                if is_approved {
                    *app_acc += w;
                } else {
                    *rej_acc += w;
                }
            }
        }
    }

    let calc_scale = |app: f64, rej: f64| -> f64 {
        let denom = app + rej + 2.0;
        let raw = 1.0 + ((app - rej) / denom) * 0.70;
        (raw.clamp(0.55, 1.45) * 1000.0).round() / 1000.0
    };

    let audio_scale = calc_scale(audio_app, audio_rej);
    let scene_scale = calc_scale(scene_app, scene_rej);
    let motion_scale = calc_scale(motion_app, motion_rej);
    let reaction_scale = calc_scale(reaction_app, reaction_rej);

    let score_bias = (low_score_approves as f64 * 2.5 - high_score_rejects as f64 * 3.0)
        .clamp(-12.0, 10.0);
    let standalone_bar_shift = (standalone_complaints as f64 * 2.5).clamp(0.0, 12.0);

    // Dampen audio-only weight slightly when user frequently disagrees or rejects clips
    let total = (total_approved + total_rejected).max(1) as f64;
    let reject_ratio = total_rejected as f64 / total;
    let legacy_audio_scale = if total_rejected >= 2 && reject_ratio > 0.5 {
        (1.0 - (reject_ratio - 0.5) * 0.5).clamp(0.70, 1.0)
    } else {
        1.0
    };
    let audio_weight_scale = legacy_audio_scale.min(audio_scale);

    serde_json::json!({
        "approved_examples": approved,
        "rejected_examples": rejected,
        "signal_weights": {
            "audio_scale": audio_scale,
            "scene_scale": scene_scale,
            "motion_scale": motion_scale,
            "reaction_scale": reaction_scale,
            "score_bias": score_bias,
            "standalone_bar_shift": standalone_bar_shift,
        },
        "stats": {
            "total_approved": total_approved,
            "total_rejected": total_rejected,
            "total_agreed": total_agreed,
            "total_disagreed": total_disagreed,
            "audio_weight_scale": audio_weight_scale,
        }
    })
}

/// Count how many feedback rows exist for a given `game_id` after `since_iso` (for auto-evolution tracking).
pub fn count_feedback_since(
    db: &crate::db::Database,
    game_id: &str,
    since_iso: Option<&str>,
) -> usize {
    let Ok(conn) = db.conn() else {
        return 0;
    };
    let count: i64 = match since_iso.filter(|s| !s.trim().is_empty()) {
        Some(ts) => conn
            .query_row(
                "SELECT COUNT(*) FROM clip_feedback f \
                 JOIN clips c ON c.id = f.clip_id \
                 WHERE c.game_id = ?1 AND f.feedback_at > ?2",
                rusqlite::params![game_id, ts],
                |row| row.get(0),
            )
            .unwrap_or(0),
        None => conn
            .query_row(
                "SELECT COUNT(*) FROM clip_feedback f \
                 JOIN clips c ON c.id = f.clip_id \
                 WHERE c.game_id = ?1",
                rusqlite::params![game_id],
                |row| row.get(0),
            )
            .unwrap_or(0),
    };
    count.max(0) as usize
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::db::Database;

    #[test]
    fn deserializes_feedback_without_feedback_at_field() {
        let json = r#"{
            "id": "fb-1",
            "clip_id": "clip-1",
            "action": "reject",
            "rating": null,
            "rationale_agreed": false,
            "written_reason": "Needs montage context, weak alone"
        }"#;
        let fb: ClipFeedback = serde_json::from_str(json).expect("should deserialize without feedback_at");
        assert_eq!(fb.action, "reject");
        assert_eq!(fb.rationale_agreed, Some(false));
        assert!(!fb.feedback_at.is_empty());
    }

    #[test]
    fn feedback_summary_captures_written_reasons_and_adjusts_audio_weight() {
        let db = Database::open_in_memory().unwrap();
        let conn = db.conn().unwrap();
        conn.execute(
            "INSERT INTO clips (id, game_id, source_video, start_time_ms, end_time_ms, title, composite_score) \
             VALUES ('c1', 'league', 'v.mp4', 0, 10000, 'Loud Rage', 88)",
            [],
        ).unwrap();
        conn.execute(
            "INSERT INTO clips (id, game_id, source_video, start_time_ms, end_time_ms, title, composite_score) \
             VALUES ('c2', 'league', 'v.mp4', 10000, 20000, 'Weak Clip', 65)",
            [],
        ).unwrap();
        drop(conn);

        for (id, cid) in [("f1", "c1"), ("f2", "c2")] {
            store_feedback(&db, &ClipFeedback {
                id: id.into(),
                clip_id: cid.into(),
                action: "reject".into(),
                rating: None,
                rationale_agreed: Some(false),
                written_reason: Some("Too weak standalone, montage only".into()),
                feedback_at: String::new(),
            }).unwrap();
        }

        let summary = get_feedback_summary(&db, Some("league"), 10);
        assert_eq!(summary["rejected_examples"].as_array().unwrap().len(), 2);
        assert!(summary["stats"]["audio_weight_scale"].as_f64().unwrap() < 1.0);
        assert!(summary["signal_weights"]["standalone_bar_shift"].as_f64().unwrap() > 0.0);
    }

    #[test]
    fn per_signal_weight_learning_drops_audio_and_raises_motion() {
        let db = Database::open_in_memory().unwrap();
        let conn = db.conn().unwrap();
        conn.execute(
            "INSERT INTO clips (id, game_id, source_video, start_time_ms, end_time_ms, title, composite_score) \
             VALUES ('c-aud1', 'pubg', 'v.mp4', 0, 10000, 'Just yelling', 78)",
            [],
        ).unwrap();
        conn.execute(
            "INSERT INTO clips (id, game_id, source_video, start_time_ms, end_time_ms, title, composite_score) \
             VALUES ('c-aud2', 'pubg', 'v.mp4', 10000, 20000, 'Loud mic pop', 74)",
            [],
        ).unwrap();
        conn.execute(
            "INSERT INTO clips (id, game_id, source_video, start_time_ms, end_time_ms, title, composite_score) \
             VALUES ('c-mot1', 'pubg', 'v.mp4', 20000, 30000, 'Clean 1v3', 82)",
            [],
        ).unwrap();
        conn.execute(
            "INSERT INTO clips (id, game_id, source_video, start_time_ms, end_time_ms, title, composite_score) \
             VALUES ('c-mot2', 'pubg', 'v.mp4', 30000, 40000, 'Headshot flick', 85)",
            [],
        ).unwrap();

        conn.execute(
            "INSERT INTO clip_signals (id, clip_id, signal_type, signal_value, timestamp_ms) VALUES ('s1', 'c-aud1', 'audio_peak', 0.95, 5000)",
            [],
        ).unwrap();
        conn.execute(
            "INSERT INTO clip_signals (id, clip_id, signal_type, signal_value, timestamp_ms) VALUES ('s2', 'c-aud2', 'audio_peak', 0.90, 15000)",
            [],
        ).unwrap();
        conn.execute(
            "INSERT INTO clip_signals (id, clip_id, signal_type, signal_value, timestamp_ms) VALUES ('s3', 'c-mot1', 'motion', 0.92, 25000)",
            [],
        ).unwrap();
        conn.execute(
            "INSERT INTO clip_signals (id, clip_id, signal_type, signal_value, timestamp_ms) VALUES ('s4', 'c-mot2', 'kill', 0.95, 35000)",
            [],
        ).unwrap();
        drop(conn);

        for (fid, cid, act) in [
            ("f-a1", "c-aud1", "reject"),
            ("f-a2", "c-aud2", "reject"),
            ("f-m1", "c-mot1", "approve"),
            ("f-m2", "c-mot2", "approve"),
        ] {
            store_feedback(&db, &ClipFeedback {
                id: fid.into(),
                clip_id: cid.into(),
                action: act.into(),
                rating: None,
                rationale_agreed: Some(act == "approve"),
                written_reason: None,
                feedback_at: "2026-11-30T10:00:00Z".into(),
            }).unwrap();
        }

        let summary = get_feedback_summary(&db, Some("pubg"), 20);
        let sw = &summary["signal_weights"];
        let audio_scale = sw["audio_scale"].as_f64().unwrap();
        let motion_scale = sw["motion_scale"].as_f64().unwrap();
        assert!(audio_scale < 1.0 && audio_scale >= 0.55, "audio_scale={}", audio_scale);
        assert!(motion_scale > 1.0 && motion_scale <= 1.45, "motion_scale={}", motion_scale);
        assert_eq!(count_feedback_since(&db, "pubg", Some("2026-11-29T00:00:00Z")), 4);
        assert_eq!(count_feedback_since(&db, "pubg", Some("2026-12-01T00:00:00Z")), 0);
    }
}
