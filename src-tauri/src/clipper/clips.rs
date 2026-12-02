use crate::db::Database;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Clip {
    pub id: String,
    pub session_id: Option<String>,
    pub game_id: Option<String>,
    pub source_video: String,
    pub clip_path: Option<String>,
    pub edited_clip_path: Option<String>,
    pub start_time_ms: i64,
    pub end_time_ms: i64,
    pub duration_ms: Option<i64>,
    pub status: String,
    pub composite_score: Option<f64>,
    pub decima_confidence: Option<f64>,
    pub thumbnail_path: Option<String>,
    pub title: Option<String>,
    pub transcript: Option<String>,
    pub transcript_segments: Option<String>,
    pub rationale: Option<String>,
    pub mood_scores: Option<String>,
    pub format_recommendation: Option<String>,
    pub collection_theme: Option<String>,
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ClipStatusCounts {
    pub total: i64,
    pub pending_review: i64,
    pub approved: i64,
    pub rejected: i64,
    pub posted: i64,
    pub processed: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct GamePendingCount {
    pub game_id: String,
    pub count: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ClipSignal {
    pub id: String,
    pub clip_id: String,
    pub signal_type: String,
    pub signal_value: f64,
    pub signal_data: Option<String>,
    pub timestamp_ms: i64,
}

const CLIP_SELECT_COLS: &str = "id, session_id, game_id, source_video, clip_path, edited_clip_path, start_time_ms, end_time_ms, duration_ms, status, composite_score, decima_confidence, thumbnail_path, title, transcript, transcript_segments, rationale, mood_scores, format_recommendation, collection_theme, created_at";

fn row_to_clip(row: &rusqlite::Row<'_>) -> rusqlite::Result<Clip> {
    Ok(Clip {
        id: row.get(0)?,
        session_id: row.get(1)?,
        game_id: row.get(2)?,
        source_video: row.get(3)?,
        clip_path: row.get(4)?,
        edited_clip_path: row.get(5)?,
        start_time_ms: row.get(6)?,
        end_time_ms: row.get(7)?,
        duration_ms: row.get(8)?,
        status: row.get(9)?,
        composite_score: row.get(10)?,
        decima_confidence: row.get(11)?,
        thumbnail_path: row.get(12)?,
        title: row.get(13)?,
        transcript: row.get(14)?,
        transcript_segments: row.get(15)?,
        rationale: row.get(16)?,
        mood_scores: row.get(17)?,
        format_recommendation: row.get(18)?,
        collection_theme: row.get(19)?,
        created_at: row.get(20)?,
    })
}

pub fn create_clip(db: &Database, clip: &Clip) -> Result<(), String> {
    let conn = db.conn()?;
    conn.execute(
        "INSERT INTO clips (id, session_id, game_id, source_video, clip_path, edited_clip_path, start_time_ms, end_time_ms, duration_ms, status, composite_score, decima_confidence, thumbnail_path, title, transcript, transcript_segments, rationale, mood_scores, format_recommendation, collection_theme)
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18, ?19, ?20)",
        rusqlite::params![
            clip.id, clip.session_id, clip.game_id, clip.source_video, clip.clip_path,
            clip.edited_clip_path, clip.start_time_ms, clip.end_time_ms, clip.duration_ms,
            clip.status, clip.composite_score, clip.decima_confidence, clip.thumbnail_path,
            clip.title, clip.transcript, clip.transcript_segments, clip.rationale,
            clip.mood_scores, clip.format_recommendation, clip.collection_theme,
        ],
    ).map_err(|e| format!("Failed to create clip: {}", e))?;
    Ok(())
}

pub fn get_clip(db: &Database, clip_id: &str) -> Result<Clip, String> {
    let conn = db.conn()?;
    let sql = format!("SELECT {} FROM clips WHERE id = ?1", CLIP_SELECT_COLS);
    conn.query_row(&sql, rusqlite::params![clip_id], row_to_clip)
        .map_err(|e| format!("Clip not found: {}", e))
}

pub fn update_edited_clip_path(db: &Database, clip_id: &str, edited_path: &str) -> Result<(), String> {
    let conn = db.conn()?;
    conn.execute(
        "UPDATE clips SET edited_clip_path = ?1 WHERE id = ?2",
        rusqlite::params![edited_path, clip_id],
    )
    .map_err(|e| format!("Failed to update edited clip path: {}", e))?;
    Ok(())
}

pub fn update_clip_edited_path(db: &Database, clip_id: &str, edited_path: &str) -> Result<(), String> {
    update_edited_clip_path(db, clip_id, edited_path)
}

pub fn list_clips(db: &Database, game_id: Option<&str>, status: Option<&str>, limit: u32) -> Result<Vec<Clip>, String> {
    let conn = db.conn()?;
    let mut conditions = vec!["1=1".to_string()];
    let mut params: Vec<Box<dyn rusqlite::types::ToSql>> = vec![];

    if let Some(gid) = game_id {
        conditions.push(format!("game_id = ?{}", params.len() + 1));
        params.push(Box::new(gid.to_string()));
    }
    if let Some(s) = status {
        conditions.push(format!("status = ?{}", params.len() + 1));
        params.push(Box::new(s.to_string()));
    }

    let query = format!(
        "SELECT {} FROM clips WHERE {} ORDER BY COALESCE(composite_score, decima_confidence * 100.0, 0.0) DESC, created_at DESC LIMIT {}",
        CLIP_SELECT_COLS,
        conditions.join(" AND "),
        limit,
    );

    let mut stmt = conn.prepare(&query).map_err(|e| format!("DB error: {}", e))?;
    let param_refs: Vec<&dyn rusqlite::types::ToSql> = params.iter().map(|p| p.as_ref()).collect();

    let clips = stmt
        .query_map(param_refs.as_slice(), row_to_clip)
        .map_err(|e| format!("Query error: {}", e))?
        .filter_map(|r| r.ok())
        .collect();

    Ok(clips)
}

pub fn get_clip_status_counts(db: &Database) -> Result<ClipStatusCounts, String> {
    let conn = db.conn()?;
    let mut stmt = conn
        .prepare("SELECT status, COUNT(*) FROM clips GROUP BY status")
        .map_err(|e| format!("DB error: {}", e))?;

    let mut counts = ClipStatusCounts {
        total: 0,
        pending_review: 0,
        approved: 0,
        rejected: 0,
        posted: 0,
        processed: 0,
    };

    let rows = stmt
        .query_map([], |row| Ok((row.get::<_, String>(0)?, row.get::<_, i64>(1)?)))
        .map_err(|e| format!("Query error: {}", e))?;

    for row in rows.flatten() {
        let (status, count) = row;
        counts.total += count;
        match status.as_str() {
            "detected" | "scored" => counts.pending_review += count,
            "approved" => counts.approved += count,
            "rejected" => counts.rejected += count,
            "posted" => counts.posted += count,
            "processed" => counts.processed += count,
            _ => {}
        }
    }

    Ok(counts)
}

pub fn get_pending_counts_by_game(db: &Database) -> Result<Vec<GamePendingCount>, String> {
    let conn = db.conn()?;
    let mut stmt = conn
        .prepare(
            "SELECT COALESCE(NULLIF(TRIM(LOWER(game_id)), ''), 'unknown') AS gid, COUNT(*) \
             FROM clips \
             WHERE status IN ('detected', 'scored') \
             GROUP BY gid \
             ORDER BY COUNT(*) DESC, gid ASC",
        )
        .map_err(|e| format!("DB error: {}", e))?;

    let rows = stmt
        .query_map([], |row| {
            Ok(GamePendingCount {
                game_id: row.get(0)?,
                count: row.get(1)?,
            })
        })
        .map_err(|e| format!("Query error: {}", e))?;

    Ok(rows.filter_map(|r| r.ok()).collect())
}

pub fn list_pending_review_clips(
    db: &Database,
    game_id: Option<&str>,
    limit: i64,
) -> Result<Vec<Clip>, String> {
    let conn = db.conn()?;
    let clamped_limit = limit.max(1);
    let cleaned_game = game_id.map(str::trim).filter(|s| !s.is_empty());

    let (query, params): (String, Vec<Box<dyn rusqlite::types::ToSql>>) =
        if let Some(gid) = cleaned_game {
            (
                format!(
                    "SELECT {} FROM clips WHERE status IN ('detected', 'scored') AND LOWER(game_id) = LOWER(?1) ORDER BY COALESCE(composite_score, 0) DESC, created_at DESC LIMIT ?2",
                    CLIP_SELECT_COLS
                ),
                vec![Box::new(gid.to_string()), Box::new(clamped_limit)],
            )
        } else {
            (
                format!(
                    "SELECT {} FROM clips WHERE status IN ('detected', 'scored') ORDER BY COALESCE(composite_score, 0) DESC, created_at DESC LIMIT ?1",
                    CLIP_SELECT_COLS
                ),
                vec![Box::new(clamped_limit)],
            )
        };

    let mut stmt = conn.prepare(&query).map_err(|e| format!("DB error: {}", e))?;
    let param_refs: Vec<&dyn rusqlite::types::ToSql> = params.iter().map(|p| p.as_ref()).collect();

    let clips = stmt
        .query_map(param_refs.as_slice(), row_to_clip)
        .map_err(|e| format!("Query error: {}", e))?
        .filter_map(|r| r.ok())
        .collect();

    Ok(clips)
}

pub fn update_clip_status(db: &Database, clip_id: &str, status: &str) -> Result<(), String> {
    let conn = db.conn()?;
    conn.execute(
        "UPDATE clips SET status = ?1 WHERE id = ?2",
        rusqlite::params![status, clip_id],
    ).map_err(|e| format!("Failed to update clip: {}", e))?;
    Ok(())
}

pub fn store_clip_signal(db: &Database, signal: &ClipSignal) -> Result<(), String> {
    let conn = db.conn()?;
    conn.execute(
        "INSERT INTO clip_signals (id, clip_id, signal_type, signal_value, signal_data, timestamp_ms) VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
        rusqlite::params![signal.id, signal.clip_id, signal.signal_type, signal.signal_value, signal.signal_data, signal.timestamp_ms],
    ).map_err(|e| format!("Failed to store signal: {}", e))?;
    Ok(())
}

/// Remove prior unreviewed (`detected` / `scored`) clips for the same source video so
/// re-processing replaces stale drafts without touching approved or posted clips.
pub fn delete_unreviewed_clips_for_source(db: &Database, source_video: &str) -> Result<usize, String> {
    let conn = db.conn()?;
    let mut stmt = conn
        .prepare("SELECT id, clip_path, edited_clip_path FROM clips WHERE source_video = ?1 AND status IN ('detected', 'scored')")
        .map_err(|e| format!("DB error: {}", e))?;
    let stale: Vec<(String, Option<String>, Option<String>)> = stmt
        .query_map(rusqlite::params![source_video], |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)))
        .map_err(|e| format!("Query error: {}", e))?
        .filter_map(|r| r.ok())
        .collect();
    drop(stmt);

    for (cid, cpath, epath) in &stale {
        let _ = conn.execute("DELETE FROM clip_signals WHERE clip_id = ?1", rusqlite::params![cid]);
        let _ = conn.execute("DELETE FROM clip_scores WHERE clip_id = ?1", rusqlite::params![cid]);
        let _ = conn.execute("DELETE FROM clip_feedback WHERE clip_id = ?1", rusqlite::params![cid]);
        let _ = conn.execute("DELETE FROM compositions WHERE clip_id = ?1", rusqlite::params![cid]);
        let _ = conn.execute("DELETE FROM clips WHERE id = ?1", rusqlite::params![cid]);
        if let Some(p) = cpath {
            let _ = std::fs::remove_file(p);
        }
        if let Some(p) = epath {
            let _ = std::fs::remove_file(p);
        }
    }
    Ok(stale.len())
}

/// Infer canonical GamePilot game_id from a recording's folder path or filename.
/// Falls back to a clean slug of the immediate parent folder when organized under a multi-game root
/// (e.g. `Medal/Clips/ARC Raiders/clip.mp4` -> `arc-raiders`).
pub fn infer_game_from_path(video_path: &str) -> Option<String> {
    let lower = video_path.to_lowercase();
    let compact: String = lower.chars().filter(|c| c.is_ascii_alphanumeric()).collect();

    let patterns: &[(&str, &[&str])] = &[
        ("league", &["leagueoflegends", "league of legends"]),
        ("tft", &["teamfighttactics", "teamfight tactics"]),
        ("valorant", &["valorant"]),
        ("cs2", &["counterstrike2", "counter-strike 2", "counterstrike", "csgo", "cs2"]),
        ("fortnite", &["fortnite"]),
        ("apex", &["apexlegends", "apex legends"]),
        ("overwatch", &["overwatch"]),
        ("minecraft", &["minecraft"]),
        ("tarkov", &["escapefromtarkov", "escape from tarkov", "tarkov"]),
        ("poe", &["pathofexile", "path of exile"]),
        ("runescape", &["runescape", "oldschoolrunescape", "osrs", "runelite"]),
        ("cod", &["callofduty", "call of duty", "warzone", "blackops"]),
        ("pubg", &["pubg", "playerunknownsbattlegrounds"]),
        ("rocket-league", &["rocketleague", "rocket league"]),
        ("roblox", &["roblox"]),
        ("destiny2", &["destiny2", "destiny 2"]),
        ("battlefield", &["battlefield"]),
        ("arc-raiders", &["arcraiders", "arc raiders"]),
        ("project-zomboid", &["projectzomboid", "project zomboid"]),
        ("civ6", &["civilizationvi", "civilization vi"]),
        ("yugioh", &["yugioh", "yu-gi-oh"]),
        ("mtg-arena", &["magicthegathering", "mtg arena"]),
        ("pokemmo", &["pokemmo"]),
    ];

    for (game_id, needles) in patterns {
        for needle in *needles {
            if lower.contains(needle) || compact.contains(needle) {
                return Some((*game_id).to_string());
            }
        }
    }

    // Dynamic fallback for multi-game libraries (e.g. Medal/Clips/<Game Folder>/<file>.mp4)
    let generic_folders: &[&str] = &[
        "temp", "tmp", "clips", "videos", "captures", "recordings", "medal", "obs",
        "downloads", "desktop", "documents", "users", "media", "output", "exports",
        "gamepilot", "nvidia", "shadowplay", "geforce", "outplayed",
    ];
    // Split on both `/` and `\` so Windows paths parse identically on Linux/macOS CI
    let segments: Vec<&str> = video_path
        .split(['/', '\\'])
        .filter(|s| !s.is_empty())
        .collect();
    if segments.len() >= 2 {
        let parent_name = segments[segments.len() - 2];
        let trimmed = parent_name.trim();
        let parent_lower = trimmed.to_lowercase();
        if trimmed.len() >= 2
            && !trimmed.ends_with(':')
            && !generic_folders.contains(&parent_lower.as_str())
            && !parent_lower.starts_with("gp_")
            && !parent_lower.starts_with("tmp")
        {
            let slug: String = parent_lower
                .chars()
                .map(|c| if c.is_ascii_alphanumeric() { c } else { '-' })
                .collect::<String>()
                .split('-')
                .filter(|seg| !seg.is_empty())
                .collect::<Vec<_>>()
                .join("-");
            if slug.len() >= 2 {
                return Some(slug);
            }
        }
    }

    None
}

#[cfg(test)]
mod tests {
    use super::{
        create_clip, get_clip, get_clip_status_counts, get_pending_counts_by_game,
        infer_game_from_path, list_pending_review_clips, update_clip_edited_path, Clip,
        ClipStatusCounts, GamePendingCount,
    };
    use crate::db::Database;

    fn make_test_clip(id: &str, game_id: Option<&str>, status: &str, score: Option<f64>) -> Clip {
        Clip {
            id: id.to_string(),
            session_id: None,
            game_id: game_id.map(str::to_string),
            source_video: "vod.mp4".to_string(),
            clip_path: None,
            edited_clip_path: None,
            start_time_ms: 0,
            end_time_ms: 10_000,
            duration_ms: Some(10_000),
            status: status.to_string(),
            composite_score: score,
            decima_confidence: Some(0.8),
            thumbnail_path: None,
            title: Some(format!("Clip {}", id)),
            transcript: None,
            transcript_segments: None,
            rationale: None,
            mood_scores: None,
            format_recommendation: None,
            collection_theme: None,
            created_at: String::new(),
        }
    }

    #[test]
    fn infers_game_from_medal_and_folder_paths() {
        assert_eq!(
            infer_game_from_path(r"E:\Game Utilities\Medal\Clips\League of Legends\MedalTVLeagueofLegends20261109.mp4"),
            Some("league".to_string())
        );
        assert_eq!(
            infer_game_from_path(r"E:\Game Utilities\Medal\Clips\ARC Raiders\raid1.mp4"),
            Some("arc-raiders".to_string())
        );
        assert_eq!(
            infer_game_from_path(r"E:\Game Utilities\Medal\Clips\Peak\climb.mp4"),
            Some("peak".to_string())
        );
        assert_eq!(
            infer_game_from_path(r"C:\Videos\Valorant\ace_clutch.mp4"),
            Some("valorant".to_string())
        );
        assert_eq!(
            infer_game_from_path(r"D:\Captures\Counter-Strike 2\clip.mp4"),
            Some("cs2".to_string())
        );
        assert_eq!(
            infer_game_from_path(r"C:\Temp\random_recording.mp4"),
            None
        );
    }

    #[test]
    fn pending_review_clips_and_status_counts_survive_more_than_50_approved_clips() {
        let db = Database::open_in_memory().expect("in-memory db");

        // Insert 3 pending clips first (lower scores than approved clips)
        create_clip(&db, &make_test_clip("pend-1", Some("league"), "detected", Some(40.0))).unwrap();
        create_clip(&db, &make_test_clip("pend-2", Some("League"), "scored", Some(72.0))).unwrap();
        create_clip(&db, &make_test_clip("pend-3", Some("valorant"), "scored", Some(55.0))).unwrap();

        // Insert 60 newer, higher-scoring approved clips + other statuses
        for i in 0..60 {
            create_clip(
                &db,
                &make_test_clip(&format!("appr-{}", i), Some("league"), "approved", Some(95.0)),
            )
            .unwrap();
        }
        create_clip(&db, &make_test_clip("rej-1", Some("league"), "rejected", Some(20.0))).unwrap();
        create_clip(&db, &make_test_clip("post-1", Some("valorant"), "posted", Some(90.0))).unwrap();
        create_clip(&db, &make_test_clip("proc-1", Some("cs2"), "processed", Some(80.0))).unwrap();

        let counts = get_clip_status_counts(&db).unwrap();
        assert_eq!(
            counts,
            ClipStatusCounts {
                total: 66,
                pending_review: 3,
                approved: 60,
                rejected: 1,
                posted: 1,
                processed: 1,
            }
        );

        let all_pending = list_pending_review_clips(&db, None, 50).unwrap();
        let pending_ids: Vec<&str> = all_pending.iter().map(|c| c.id.as_str()).collect();
        assert_eq!(pending_ids, vec!["pend-2", "pend-3", "pend-1"]);

        // Case-insensitive game filter
        let league_pending = list_pending_review_clips(&db, Some("LEAGUE"), 50).unwrap();
        let league_ids: Vec<&str> = league_pending.iter().map(|c| c.id.as_str()).collect();
        assert_eq!(league_ids, vec!["pend-2", "pend-1"]);
    }

    #[test]
    fn pending_counts_by_game_groups_case_insensitively_and_handles_nulls() {
        let db = Database::open_in_memory().expect("in-memory db");

        create_clip(&db, &make_test_clip("c1", Some("League"), "detected", Some(70.0))).unwrap();
        create_clip(&db, &make_test_clip("c2", Some("  league "), "scored", Some(80.0))).unwrap();
        create_clip(&db, &make_test_clip("c3", Some("valorant"), "scored", Some(75.0))).unwrap();
        create_clip(&db, &make_test_clip("c4", None, "detected", Some(60.0))).unwrap();
        create_clip(&db, &make_test_clip("c5", Some("   "), "scored", Some(65.0))).unwrap();
        // Non-pending statuses must be excluded
        create_clip(&db, &make_test_clip("c6", Some("valorant"), "approved", Some(90.0))).unwrap();
        create_clip(&db, &make_test_clip("c7", Some("cs2"), "rejected", Some(30.0))).unwrap();

        let counts = get_pending_counts_by_game(&db).unwrap();
        assert_eq!(
            counts,
            vec![
                GamePendingCount {
                    game_id: "league".to_string(),
                    count: 2,
                },
                GamePendingCount {
                    game_id: "unknown".to_string(),
                    count: 2,
                },
                GamePendingCount {
                    game_id: "valorant".to_string(),
                    count: 1,
                },
            ]
        );
    }

    #[test]
    fn updates_clip_edited_path_persisted_in_db() {
        let db = Database::open_in_memory().expect("in-memory db");
        create_clip(&db, &make_test_clip("edit-1", Some("league"), "scored", Some(85.0))).unwrap();

        let before = get_clip(&db, "edit-1").unwrap();
        assert_eq!(before.edited_clip_path, None);

        update_clip_edited_path(&db, "edit-1", r"C:\Exports\edit-1_final.mp4").unwrap();

        let after = get_clip(&db, "edit-1").unwrap();
        assert_eq!(
            after.edited_clip_path.as_deref(),
            Some(r"C:\Exports\edit-1_final.mp4")
        );
    }
}
