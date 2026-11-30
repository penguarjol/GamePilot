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

    type FeedbackRow = (String, Option<i64>, Option<String>, Option<String>, Option<f64>);
    let map_row = |r: &rusqlite::Row<'_>| -> rusqlite::Result<FeedbackRow> {
        Ok((
            r.get::<_, String>(0)?,
            r.get::<_, Option<i64>>(1)?,
            r.get::<_, Option<String>>(2)?,
            r.get::<_, Option<String>>(3)?,
            r.get::<_, Option<f64>>(4)?,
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

        for (action, agreed, reason, title, score) in collected {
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
                });

                if action == "reject" || is_agreed == Some(false) {
                    total_rejected += 1;
                    rejected.push(item);
                } else if action == "approve" || action == "favorite" || is_agreed == Some(true) {
                    total_approved += 1;
                    approved.push(item);
                }
        }
    }

    // Dampen audio-only weight slightly when user frequently disagrees or rejects clips
    let total = (total_approved + total_rejected).max(1) as f64;
    let reject_ratio = total_rejected as f64 / total;
    let audio_weight_scale = if total_rejected >= 2 && reject_ratio > 0.5 {
        (1.0 - (reject_ratio - 0.5) * 0.5).clamp(0.70, 1.0)
    } else {
        1.0
    };

    serde_json::json!({
        "approved_examples": approved,
        "rejected_examples": rejected,
        "stats": {
            "total_approved": total_approved,
            "total_rejected": total_rejected,
            "total_agreed": total_agreed,
            "total_disagreed": total_disagreed,
            "audio_weight_scale": audio_weight_scale,
        }
    })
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
    }
}
