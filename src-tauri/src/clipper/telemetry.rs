use crate::db::Database;
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicI64, Ordering};
use tauri::Manager;

pub const CS2_GSI_PORT: u16 = 49817;

static LEAGUE_LIVE_ACTIVE: AtomicBool = AtomicBool::new(false);
static LAST_TELEMETRY_POLL_MS: AtomicI64 = AtomicI64::new(0);

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct GameTelemetryEvent {
    pub id: String,
    pub game_id: String,
    pub event_type: String,
    pub label: String,
    pub importance: f64,
    pub occurred_at_ms: i64,
    pub source: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct GameEvent {
    pub timestamp_ms: i64,
    pub event_type: String,
    pub label: String,
    pub confidence: f64,
    pub source: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct MedalClipMatch {
    pub events: Vec<GameEvent>,
    pub medal_duration_ms: Option<i64>,
    pub duration_drift_ms: i64,
    pub alignment_ok: bool,
}

/// Sanity-check Medal clip duration against probed video duration to detect trim-offset drift.
/// Returns `(aligned, drift_ms)` where `aligned = drift_ms.abs() <= 5000` when `medal_duration_ms` is present.
pub fn verify_medal_duration_alignment(
    medal_duration_ms: Option<i64>,
    video_duration_ms: i64,
) -> (bool, i64) {
    match medal_duration_ms {
        Some(medal_ms) => {
            let drift_ms = video_duration_ms - medal_ms;
            (drift_ms.abs() <= 5_000, drift_ms)
        }
        None => (true, 0),
    }
}

pub fn store_game_event(
    db: &Database,
    event: &GameTelemetryEvent,
    raw_json: Option<&str>,
) -> Result<bool, String> {
    let conn = db.conn()?;
    let rows = conn
        .execute(
            "INSERT OR IGNORE INTO game_events \
             (id, game_id, event_type, label, importance, occurred_at_ms, source, raw_json) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
            rusqlite::params![
                event.id,
                event.game_id,
                event.event_type,
                event.label,
                event.importance,
                event.occurred_at_ms,
                event.source,
                raw_json,
            ],
        )
        .map_err(|e| format!("Failed to store game event: {}", e))?;
    Ok(rows > 0)
}

pub fn list_telemetry_events(
    db: &Database,
    game_id: Option<&str>,
    limit: usize,
) -> Vec<GameTelemetryEvent> {
    let Ok(conn) = db.conn() else {
        return Vec::new();
    };
    let lim = limit.clamp(1, 500) as i64;
    let map_row = |row: &rusqlite::Row<'_>| -> rusqlite::Result<GameTelemetryEvent> {
        Ok(GameTelemetryEvent {
            id: row.get(0)?,
            game_id: row.get(1)?,
            event_type: row.get(2)?,
            label: row.get(3)?,
            importance: row.get(4)?,
            occurred_at_ms: row.get(5)?,
            source: row.get(6)?,
        })
    };

    if let Some(gid) = game_id.filter(|s| !s.trim().is_empty()) {
        let Ok(mut stmt) = conn.prepare(
            "SELECT id, game_id, event_type, label, importance, occurred_at_ms, source \
             FROM game_events WHERE game_id = ?1 ORDER BY occurred_at_ms DESC LIMIT ?2",
        ) else {
            return Vec::new();
        };
        let rows = stmt
            .query_map(rusqlite::params![gid, lim], map_row)
            .map(|r| r.filter_map(|x| x.ok()).collect())
            .unwrap_or_default();
        rows
    } else {
        let Ok(mut stmt) = conn.prepare(
            "SELECT id, game_id, event_type, label, importance, occurred_at_ms, source \
             FROM game_events ORDER BY occurred_at_ms DESC LIMIT ?1",
        ) else {
            return Vec::new();
        };
        let rows = stmt
            .query_map(rusqlite::params![lim], map_row)
            .map(|r| r.filter_map(|x| x.ok()).collect())
            .unwrap_or_default();
        rows
    }
}

/// Parse Riot's official local Live Client Data API `/liveclientdata/eventdata` JSON
/// (or `/liveclientdata/allgamedata`'s `events` object) into highlight telemetry events.
pub fn parse_league_event_json(
    val: &serde_json::Value,
    game_start_wall_ms: i64,
) -> Vec<GameTelemetryEvent> {
    let events_arr = val
        .get("Events")
        .and_then(|v| v.as_array())
        .or_else(|| val.get("events").and_then(|e| e.get("Events")).and_then(|v| v.as_array()));

    let Some(items) = events_arr else {
        return Vec::new();
    };

    // 2-minute bucket for game start so slight polling drift yields identical dedup IDs.
    let start_bucket = game_start_wall_ms / 120_000;
    let mut out = Vec::new();

    for ev in items {
        let Some(name) = ev.get("EventName").and_then(|v| v.as_str()) else {
            continue;
        };
        let Some(event_time_s) = ev.get("EventTime").and_then(|v| v.as_f64()) else {
            continue;
        };
        let event_id = ev
            .get("EventID")
            .and_then(|v| v.as_i64())
            .unwrap_or_else(|| (event_time_s * 100.0) as i64);

        let (event_type, label, importance) = match name {
            "Ace" => ("Ace", "Team Ace!".to_string(), 0.98),
            "Multikill" => {
                let streak = ev.get("KillStreak").and_then(|v| v.as_i64()).unwrap_or(2);
                let killer = ev.get("KillerName").and_then(|v| v.as_str()).unwrap_or("Player");
                let label = match streak {
                    5 => format!("PENTAKILL by {}", killer),
                    4 => format!("Quadrakill by {}", killer),
                    3 => format!("Triple Kill by {}", killer),
                    _ => format!("Double Kill by {}", killer),
                };
                let imp = if streak >= 4 { 0.99 } else { 0.95 };
                ("Multikill", label, imp)
            }
            "BaronKill" => {
                let stolen = ev.get("Stolen").and_then(|v| v.as_str()) == Some("True");
                let lbl = if stolen { "Baron Steal!" } else { "Baron Nashor Slain" };
                ("BaronKill", lbl.to_string(), if stolen { 0.99 } else { 0.95 })
            }
            "DragonKill" => {
                let stolen = ev.get("Stolen").and_then(|v| v.as_str()) == Some("True");
                let dtype = ev.get("DragonType").and_then(|v| v.as_str()).unwrap_or("Dragon");
                let lbl = if stolen {
                    format!("{} Dragon Steal!", dtype)
                } else {
                    format!("{} Dragon Slain", dtype)
                };
                ("DragonKill", lbl, if stolen { 0.97 } else { 0.91 })
            }
            "HeraldKill" => ("HeraldKill", "Rift Herald Slain".to_string(), 0.90),
            "FirstBlood" => {
                let recipient = ev.get("Recipient").and_then(|v| v.as_str()).unwrap_or("Player");
                ("FirstBlood", format!("First Blood ({})", recipient), 0.92)
            }
            "ChampionKill" => {
                let killer = ev.get("KillerName").and_then(|v| v.as_str()).unwrap_or("Champion");
                let victim = ev.get("VictimName").and_then(|v| v.as_str()).unwrap_or("Enemy");
                ("ChampionKill", format!("{} killed {}", killer, victim), 0.88)
            }
            "TurretKilled" => ("TurretKilled", "Turret Destroyed".to_string(), 0.84),
            "InhibKilled" => ("InhibKilled", "Inhibitor Destroyed".to_string(), 0.87),
            _ => continue,
        };

        let occurred_at_ms = game_start_wall_ms + (event_time_s * 1000.0).round() as i64;
        out.push(GameTelemetryEvent {
            id: format!("league-{}-{}", start_bucket, event_id),
            game_id: "league".to_string(),
            event_type: event_type.to_string(),
            label,
            importance,
            occurred_at_ms,
            source: "league_live_client_api".to_string(),
        });
    }

    out
}

/// Pure read-only parser for PUBG's `PUBG.replayinfo` JSON summary file.
pub fn parse_pubg_replayinfo_json(replay_id: &str, text: &str) -> Vec<GameTelemetryEvent> {
    let cleaned = text
        .trim_start_matches('\u{feff}')
        .trim_end_matches('\0')
        .trim();
    let Ok(val) = serde_json::from_str::<serde_json::Value>(cleaned) else {
        return Vec::new();
    };

    let timestamp_ms = val
        .get("Timestamp")
        .or_else(|| val.get("timestamp"))
        .and_then(|v| v.as_i64())
        .unwrap_or_else(|| chrono::Utc::now().timestamp_millis());

    let length_ms = val
        .get("LengthInMS")
        .or_else(|| val.get("lengthInMS"))
        .and_then(|v| v.as_i64())
        .unwrap_or(0)
        .max(0);

    let kills = val
        .get("KillCount")
        .or_else(|| val.get("NumKills"))
        .or_else(|| val.get("kills"))
        .and_then(|v| v.as_i64())
        .unwrap_or(0);

    let rank = val
        .get("Rank")
        .or_else(|| val.get("rank"))
        .and_then(|v| v.as_i64())
        .unwrap_or(0);

    let is_winner = val
        .get("bIsWinner")
        .or_else(|| val.get("isWinner"))
        .and_then(|v| v.as_bool())
        .unwrap_or(false)
        || rank == 1;

    let map_name = val
        .get("MapName")
        .or_else(|| val.get("FriendlyName"))
        .and_then(|v| v.as_str())
        .unwrap_or("PUBG Match");

    let safe_id: String = replay_id
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() || c == '-' || c == '_' { c } else { '_' })
        .take(48)
        .collect();

    let mut out = Vec::new();
    let end_ms = timestamp_ms + length_ms;

    if is_winner {
        out.push(GameTelemetryEvent {
            id: format!("pubg-{}-win", safe_id),
            game_id: "pubg".to_string(),
            event_type: "ChickenDinner".to_string(),
            label: format!("Winner Winner Chicken Dinner! ({} kills, {})", kills, map_name),
            importance: 0.99,
            occurred_at_ms: end_ms,
            source: "pubg_replayinfo".to_string(),
        });
    }

    if kills > 0 {
        let importance = if kills >= 6 {
            0.96
        } else if kills >= 3 {
            0.92
        } else {
            0.86
        };
        out.push(GameTelemetryEvent {
            id: format!("pubg-{}-kills", safe_id),
            game_id: "pubg".to_string(),
            event_type: "MatchKills".to_string(),
            label: format!(
                "{} Kill Match on {} (Rank #{})",
                kills,
                map_name,
                if rank > 0 { rank.to_string() } else { "?".to_string() }
            ),
            importance,
            occurred_at_ms: timestamp_ms + (length_ms / 2),
            source: "pubg_replayinfo".to_string(),
        });
    }

    if out.is_empty() {
        out.push(GameTelemetryEvent {
            id: format!("pubg-{}-match", safe_id),
            game_id: "pubg".to_string(),
            event_type: "MatchSummary".to_string(),
            label: format!("PUBG Match on {}", map_name),
            importance: 0.80,
            occurred_at_ms: timestamp_ms,
            source: "pubg_replayinfo".to_string(),
        });
    }

    out
}

/// Read-only scan of `%LOCALAPPDATA%\TslGame\Saved\Demos\*\PUBG.replayinfo`.
pub fn scan_pubg_replayinfo(db: &Database) -> usize {
    let Some(local_app_data) = std::env::var_os("LOCALAPPDATA").map(PathBuf::from) else {
        return 0;
    };
    let demos_dir = local_app_data.join("TslGame").join("Saved").join("Demos");
    scan_pubg_replayinfo_in_dir(db, &demos_dir)
}

pub fn scan_pubg_replayinfo_in_dir(db: &Database, demos_dir: &Path) -> usize {
    if !demos_dir.exists() {
        return 0;
    }
    let Ok(entries) = std::fs::read_dir(demos_dir) else {
        return 0;
    };
    let mut inserted = 0usize;
    for entry in entries.flatten() {
        let dir = entry.path();
        if !dir.is_dir() {
            continue;
        }
        let info_path = dir.join("PUBG.replayinfo");
        if !info_path.exists() {
            continue;
        }
        let replay_id = dir
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("replay");
        let Ok(bytes) = std::fs::read(&info_path) else {
            continue;
        };
        let text = String::from_utf8_lossy(&bytes);
        let events = parse_pubg_replayinfo_json(replay_id, &text);
        for ev in events {
            if store_game_event(db, &ev, Some(text.trim_end_matches('\0'))).unwrap_or(false) {
                inserted += 1;
            }
        }
    }
    inserted
}

/// Pure read-only parser for Minecraft `latest.log` lines (`[HH:MM:SS] ...`).
/// `base_ms` is the Unix epoch ms for midnight (00:00:00) of the log file's date.
pub fn parse_minecraft_log_events(log_text: &str, base_ms: i64) -> Vec<GameTelemetryEvent> {
    let mut out = Vec::new();
    for (idx, line) in log_text.lines().enumerate() {
        let trimmed = line.trim();
        if !trimmed.starts_with('[') || trimmed.len() < 10 {
            continue;
        }
        let time_str = &trimmed[1..9];
        let parts: Vec<&str> = time_str.split(':').collect();
        if parts.len() != 3 {
            continue;
        }
        let (Ok(h), Ok(m), Ok(s)) = (
            parts[0].parse::<i64>(),
            parts[1].parse::<i64>(),
            parts[2].parse::<i64>(),
        ) else {
            continue;
        };
        if h > 23 || m > 59 || s > 59 {
            continue;
        }
        let lower = trimmed.to_lowercase();
        let (event_type, importance) = if lower.contains("has completed the challenge") {
            ("Challenge", 0.96)
        } else if lower.contains("has made the advancement") || lower.contains("has reached the goal") {
            ("Advancement", 0.90)
        } else if lower.contains("ender dragon") || lower.contains("wither") {
            ("BossEvent", 0.95)
        } else if lower.contains("was slain by")
            || lower.contains("blew up")
            || lower.contains("fell from a high place")
            || lower.contains("tried to swim in lava")
            || lower.contains("hit the ground too hard")
            || lower.contains("was blown up by")
        {
            ("Death", 0.91)
        } else {
            continue;
        };

        let msg = trimmed
            .split("[CHAT]")
            .nth(1)
            .or_else(|| trimmed.split("INFO]:").nth(1))
            .unwrap_or(trimmed)
            .trim();
        let occurred_at_ms = base_ms + (h * 3600 + m * 60 + s) * 1000;
        out.push(GameTelemetryEvent {
            id: format!("mc-{}-{}", occurred_at_ms, idx),
            game_id: "minecraft".to_string(),
            event_type: event_type.to_string(),
            label: msg.chars().take(120).collect(),
            importance,
            occurred_at_ms,
            source: "minecraft_latest_log".to_string(),
        });
    }
    out
}

/// Pure read-only parser for Path of Exile `Client.txt` lines (`YYYY/MM/DD HH:MM:SS ...`).
pub fn parse_poe_log_events(log_text: &str) -> Vec<GameTelemetryEvent> {
    let mut out = Vec::new();
    for (idx, line) in log_text.lines().enumerate() {
        let trimmed = line.trim();
        if trimmed.len() < 20 {
            continue;
        }
        let ts_prefix = &trimmed[..19];
        let Ok(dt) = chrono::NaiveDateTime::parse_from_str(ts_prefix, "%Y/%m/%d %H:%M:%S") else {
            continue;
        };
        let lower = trimmed.to_lowercase();
        let (event_type, importance) = if lower.contains("mirror of kalandra") {
            ("MirrorDrop", 1.0)
        } else if lower.contains("divine orb") || lower.contains("mageblood") || lower.contains("headhunter") {
            ("BigLoot", 0.96)
        } else if lower.contains("has been slain") {
            ("Death", 0.92)
        } else if lower.contains("is now level") {
            ("LevelUp", 0.86)
        } else if lower.contains("maven")
            || lower.contains("sirus")
            || lower.contains("the shaper")
            || lower.contains("uber elder")
            || lower.contains("searing exarch")
            || lower.contains("eater of worlds")
        {
            ("BossEncounter", 0.94)
        } else {
            continue;
        };

        let msg = trimmed
            .split("] ")
            .last()
            .unwrap_or(trimmed)
            .trim();
        let occurred_at_ms = dt.and_utc().timestamp_millis();
        out.push(GameTelemetryEvent {
            id: format!("poe-{}-{}", occurred_at_ms, idx),
            game_id: "poe".to_string(),
            event_type: event_type.to_string(),
            label: msg.chars().take(120).collect(),
            importance,
            occurred_at_ms,
            source: "poe_client_txt".to_string(),
        });
    }
    out
}

/// Pure read-only parser for Escape from Tarkov `EFT/Logs` lines (`YYYY-MM-DD HH:MM:SS.fff ...`).
pub fn parse_tarkov_log_events(log_text: &str) -> Vec<GameTelemetryEvent> {
    let mut out = Vec::new();
    for (idx, line) in log_text.lines().enumerate() {
        let trimmed = line.trim();
        if trimmed.len() < 19 {
            continue;
        }
        let ts_prefix = &trimmed[..19];
        let Ok(dt) = chrono::NaiveDateTime::parse_from_str(ts_prefix, "%Y-%m-%d %H:%M:%S") else {
            continue;
        };
        let lower = trimmed.to_lowercase();
        let (event_type, importance) = if lower.contains("survived") || lower.contains("extract") {
            ("RaidExtract", 0.95)
        } else if lower.contains("killed") || lower.contains("raidended") || lower.contains("mia") {
            ("RaidEnd", 0.92)
        } else if lower.contains("boss") || lower.contains("killa") || lower.contains("tagilla") || lower.contains("reshala") {
            ("BossSpotted", 0.94)
        } else if lower.contains("gamestarted") || lower.contains("raid started") {
            ("RaidStart", 0.82)
        } else {
            continue;
        };

        let msg = trimmed
            .split('|')
            .last()
            .unwrap_or(trimmed)
            .trim();
        let occurred_at_ms = dt.and_utc().timestamp_millis();
        out.push(GameTelemetryEvent {
            id: format!("tarkov-{}-{}", occurred_at_ms, idx),
            game_id: "tarkov".to_string(),
            event_type: event_type.to_string(),
            label: msg.chars().take(120).collect(),
            importance,
            occurred_at_ms,
            source: "tarkov_logs".to_string(),
        });
    }
    out
}

/// Align stored `game_events` to an explicit wall-clock window `[video_start_ms, video_start_ms + duration_ms]`
/// with a ±30s tolerance margin, returning sidecar-ready relative timestamps.
pub fn match_events_in_window(
    db: &Database,
    game_id: Option<&str>,
    video_start_ms: i64,
    duration_ms: i64,
) -> Vec<serde_json::Value> {
    let Ok(conn) = db.conn() else {
        return Vec::new();
    };
    let margin_ms: i64 = 30_000;
    let safe_dur = duration_ms.max(1_000);
    let win_start = video_start_ms - margin_ms;
    let win_end = video_start_ms + safe_dur + margin_ms;

    let map_row = |row: &rusqlite::Row<'_>| -> rusqlite::Result<(String, String, f64, i64, String)> {
        Ok((
            row.get(0)?,
            row.get(1)?,
            row.get(2)?,
            row.get(3)?,
            row.get(4)?,
        ))
    };

    let rows: Vec<(String, String, f64, i64, String)> = if let Some(gid) = game_id.filter(|s| !s.trim().is_empty()) {
        conn.prepare(
            "SELECT event_type, label, importance, occurred_at_ms, source \
             FROM game_events \
             WHERE game_id = ?1 AND occurred_at_ms >= ?2 AND occurred_at_ms <= ?3 \
             ORDER BY occurred_at_ms ASC LIMIT 120",
        )
        .ok()
        .and_then(|mut s| {
            s.query_map(rusqlite::params![gid, win_start, win_end], map_row)
                .ok()
                .map(|iter| iter.filter_map(|r| r.ok()).collect())
        })
        .unwrap_or_default()
    } else {
        conn.prepare(
            "SELECT event_type, label, importance, occurred_at_ms, source \
             FROM game_events \
             WHERE occurred_at_ms >= ?1 AND occurred_at_ms <= ?2 \
             ORDER BY occurred_at_ms ASC LIMIT 120",
        )
        .ok()
        .and_then(|mut s| {
            s.query_map(rusqlite::params![win_start, win_end], map_row)
                .ok()
                .map(|iter| iter.filter_map(|r| r.ok()).collect())
        })
        .unwrap_or_default()
    };

    rows.into_iter()
        .map(|(event_type, label, importance, occurred_at_ms, source)| {
            let rel_ms = (occurred_at_ms - video_start_ms).clamp(0, safe_dur);
            serde_json::json!({
                "timestamp_ms": rel_ms,
                "event_type": event_type,
                "label": label,
                "importance": importance,
                "source": source,
            })
        })
        .collect()
}

/// Align stored `game_events` to a recording file using its modified time minus `duration_ms` (±30s margin).
pub fn match_events_for_video(
    db: &Database,
    game_id: Option<&str>,
    video_path: &str,
    duration_ms: i64,
) -> Vec<serde_json::Value> {
    let Ok(meta) = std::fs::metadata(video_path) else {
        return Vec::new();
    };
    let Ok(modified) = meta.modified() else {
        return Vec::new();
    };
    let Ok(since_epoch) = modified.duration_since(std::time::UNIX_EPOCH) else {
        return Vec::new();
    };
    let video_end_ms = since_epoch.as_millis() as i64;
    let safe_dur = duration_ms.max(1_000);
    let video_start_ms = video_end_ms - safe_dur;
    match_events_in_window(db, game_id, video_start_ms, safe_dur)
}

/// Optional read-only Medal store directory (`%APPDATA%\Medal\store`).
pub fn default_medal_store_dir() -> Option<PathBuf> {
    std::env::var_os("APPDATA").map(|d| PathBuf::from(d).join("Medal").join("store"))
}

fn normalize_medal_path(path: &str) -> String {
    path.trim()
        .replace('\\', "/")
        .trim_end_matches('/')
        .to_lowercase()
}

fn medal_file_name(path: &str) -> Option<String> {
    let norm = normalize_medal_path(path);
    norm.rsplit('/')
        .next()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string)
}

fn extract_medal_duration_ms(clip: &serde_json::Value) -> Option<i64> {
    if let Some(ms) = clip
        .get("DurationMs")
        .or_else(|| clip.get("durationMs"))
        .or_else(|| clip.get("lengthMs"))
        .or_else(|| clip.get("LengthInMS"))
        .or_else(|| clip.get("metadata").and_then(|m| m.get("durationMs")))
        .and_then(|v| v.as_f64())
        .filter(|v| v.is_finite() && *v > 0.0)
    {
        return Some(ms.round() as i64);
    }

    let secs = clip
        .get("Duration")
        .or_else(|| clip.get("duration"))
        .or_else(|| clip.get("videoLengthSeconds"))
        .or_else(|| clip.get("length"))
        .or_else(|| clip.get("Length"))
        .or_else(|| clip.get("metadata").and_then(|m| m.get("duration")))
        .or_else(|| clip.get("metadata").and_then(|m| m.get("length")))
        .and_then(|v| v.as_f64())
        .filter(|v| v.is_finite() && *v > 0.0)?;

    Some((secs * 1000.0).round() as i64)
}

/// Optional read-only parser for Medal's `clips.json` with duration-drift alignment check.
/// Matches a clip entry by normalized case-insensitive `FilePath` or exact filename,
/// extracts bookmarks (`time >= 0.0`), and extracts up to 3 `actionsPerMinute` burst spikes
/// (> 2x median non-zero APM) at seconds that do not already have a bookmark.
pub fn parse_medal_clips_json_with_alignment(
    json_text: &str,
    video_path: &str,
    video_duration_ms: i64,
) -> MedalClipMatch {
    let empty = MedalClipMatch {
        events: Vec::new(),
        medal_duration_ms: None,
        duration_drift_ms: 0,
        alignment_ok: true,
    };
    let cleaned = json_text
        .trim_start_matches('\u{feff}')
        .trim_end_matches('\0')
        .trim();
    if cleaned.is_empty() || video_path.trim().is_empty() {
        return empty;
    }
    let Ok(val) = serde_json::from_str::<serde_json::Value>(cleaned) else {
        return empty;
    };
    let Some(root_obj) = val.as_object() else {
        return empty;
    };

    let target_norm = normalize_medal_path(video_path);
    let target_name = medal_file_name(video_path);

    let mut exact_match: Option<&serde_json::Value> = None;
    let mut name_match: Option<&serde_json::Value> = None;

    for (_uuid, entry) in root_obj {
        let Some(fp) = entry
            .get("FilePath")
            .or_else(|| entry.get("filePath"))
            .and_then(|v| v.as_str())
        else {
            continue;
        };
        let fp_norm = normalize_medal_path(fp);
        if fp_norm == target_norm {
            exact_match = Some(entry);
            break;
        }
        if name_match.is_none() {
            if let (Some(ref tn), Some(en)) = (&target_name, medal_file_name(fp)) {
                if &en == tn {
                    name_match = Some(entry);
                }
            }
        }
    }

    let Some(clip) = exact_match.or(name_match) else {
        return empty;
    };

    let medal_duration_ms = extract_medal_duration_ms(clip);
    let (alignment_ok, duration_drift_ms) =
        verify_medal_duration_alignment(medal_duration_ms, video_duration_ms);

    let game_title = clip
        .get("GameTitle")
        .or_else(|| clip.get("gameTitle"))
        .and_then(|v| v.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .unwrap_or("Medal Bookmark");

    let clip_event_name = clip
        .get("metadata")
        .and_then(|m| m.get("eventobj"))
        .and_then(|e| e.get("name"))
        .and_then(|n| n.as_str())
        .map(str::trim)
        .filter(|s| !s.is_empty());

    let mut events: Vec<GameEvent> = Vec::new();
    let mut bookmarked_seconds: HashSet<i64> = HashSet::new();

    if let Some(bookmarks) = clip.get("bookmarks").and_then(|v| v.as_array()) {
        for bm in bookmarks {
            let Some(time_s) = bm.get("time").and_then(|v| v.as_f64()) else {
                continue;
            };
            if !time_s.is_finite() || time_s < 0.0 {
                continue;
            }
            let timestamp_ms = (time_s * 1000.0).round() as i64;
            let bm_sec = time_s.floor() as i64;
            bookmarked_seconds.insert(bm_sec);
            bookmarked_seconds.insert((timestamp_ms + 500) / 1000);

            let label = bm
                .get("metadata")
                .and_then(|m| m.get("eventobj"))
                .and_then(|e| e.get("name"))
                .and_then(|n| n.as_str())
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .or_else(|| {
                    bm.get("label")
                        .and_then(|l| l.as_str())
                        .map(str::trim)
                        .filter(|s| !s.is_empty())
                })
                .or(clip_event_name)
                .unwrap_or(game_title)
                .to_string();

            events.push(GameEvent {
                timestamp_ms,
                event_type: "medal_bookmark".to_string(),
                label,
                confidence: 0.95,
                source: "medal".to_string(),
            });
        }
    }

    // Extract up to 3 actionsPerMinute burst spikes (> 2x median non-zero APM) where no bookmark exists
    if let Some(apm_arr) = clip
        .get("metadata")
        .and_then(|m| m.get("actionsPerMinute"))
        .and_then(|v| v.as_array())
    {
        let values: Vec<(usize, f64)> = apm_arr
            .iter()
            .enumerate()
            .filter_map(|(idx, item)| {
                let val = item.as_f64().or_else(|| {
                    item.get("value")
                        .or_else(|| item.get("apm"))
                        .and_then(|x| x.as_f64())
                })?;
                if val.is_finite() {
                    Some((idx, val))
                } else {
                    None
                }
            })
            .collect();

        let mut non_zero: Vec<f64> = values
            .iter()
            .map(|&(_, v)| v)
            .filter(|&v| v > 0.0)
            .collect();
        if !non_zero.is_empty() {
            non_zero.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
            let mid = non_zero.len() / 2;
            let median = if non_zero.len() % 2 == 1 {
                non_zero[mid]
            } else {
                (non_zero[mid - 1] + non_zero[mid]) / 2.0
            };
            let threshold = median * 2.0;

            let mut spikes: Vec<(usize, f64)> = values
                .into_iter()
                .filter(|&(sec_idx, val)| {
                    val > 0.0
                        && val > threshold
                        && !bookmarked_seconds.contains(&(sec_idx as i64))
                })
                .collect();
            spikes.sort_by(|a, b| {
                b.1.partial_cmp(&a.1)
                    .unwrap_or(std::cmp::Ordering::Equal)
                    .then_with(|| a.0.cmp(&b.0))
            });
            for (sec_idx, val) in spikes.into_iter().take(3) {
                events.push(GameEvent {
                    timestamp_ms: (sec_idx as i64) * 1000,
                    event_type: "medal_apm_spike".to_string(),
                    label: format!("High APM Burst ({:.0} APM)", val),
                    confidence: 0.85,
                    source: "medal".to_string(),
                });
            }
        }
    }

    events.sort_by_key(|e| e.timestamp_ms);
    MedalClipMatch {
        events,
        medal_duration_ms,
        duration_drift_ms,
        alignment_ok,
    }
}

/// Optional read-only parser for Medal's `clips.json`.
/// Matches a clip entry by normalized case-insensitive `FilePath` or exact filename,
/// extracts bookmarks (`time >= 0.0`), and extracts up to 3 `actionsPerMinute` burst spikes
/// (> 2x median non-zero APM) at seconds that do not already have a bookmark.
pub fn parse_medal_clips_json(json_text: &str, video_path: &str) -> Vec<GameEvent> {
    parse_medal_clips_json_with_alignment(json_text, video_path, 0).events
}

/// Safely read Medal's `clips.json` for a given video path with trim-offset duration alignment metadata.
pub fn read_medal_events_for_video_with_alignment(
    video_path: &str,
    video_duration_ms: i64,
    store_dir: Option<&Path>,
) -> MedalClipMatch {
    let empty = MedalClipMatch {
        events: Vec::new(),
        medal_duration_ms: None,
        duration_drift_ms: 0,
        alignment_ok: true,
    };
    let Some(dir) = store_dir.map(PathBuf::from).or_else(default_medal_store_dir) else {
        return empty;
    };
    let clips_json = dir.join("clips.json");
    if !clips_json.exists() {
        return empty;
    }
    let Ok(text) = std::fs::read_to_string(&clips_json) else {
        return empty;
    };
    parse_medal_clips_json_with_alignment(&text, video_path, video_duration_ms)
}

/// Safely read Medal's `clips.json` for a given video path. Returns empty vec if Medal is absent or unreadable.
pub fn read_medal_events_for_video(video_path: &str, store_dir: Option<&Path>) -> Vec<GameEvent> {
    read_medal_events_for_video_with_alignment(video_path, 0, store_dir).events
}

/// Optional read-only check of Medal installation status: `(clips_json_exists, indexed_clip_count)`.
pub fn get_medal_status(store_dir: Option<&Path>) -> (bool, usize) {
    let Some(dir) = store_dir.map(PathBuf::from).or_else(default_medal_store_dir) else {
        return (false, 0);
    };
    let clips_json = dir.join("clips.json");
    if !clips_json.exists() {
        return (false, 0);
    }
    let count = std::fs::read_to_string(&clips_json)
        .ok()
        .and_then(|text| {
            let cleaned = text.trim_start_matches('\u{feff}').trim();
            serde_json::from_str::<serde_json::Value>(cleaned).ok()
        })
        .and_then(|v| v.as_object().map(|m| m.len()))
        .unwrap_or(0);
    (true, count)
}

/// Write standard Valve `gamestate_integration_gamepilot.cfg` (read-only official GSI).
/// Writes to CS2's `cfg` directory if discovered, otherwise `app_data_dir/telemetry/gamestate_integration_gamepilot.cfg`.
pub fn generate_cs2_gsi_config(app_data_dir: &Path) -> Result<(PathBuf, u16), String> {
    let cs2_candidates = [
        PathBuf::from(r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\csgo\cfg"),
        PathBuf::from(r"D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\csgo\cfg"),
        PathBuf::from(r"E:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\csgo\cfg"),
    ];
    let target_dir = cs2_candidates
        .into_iter()
        .find(|p| p.exists())
        .unwrap_or_else(|| app_data_dir.join("telemetry"));

    std::fs::create_dir_all(&target_dir)
        .map_err(|e| format!("Failed to create CS2 GSI directory: {}", e))?;

    let cfg_path = target_dir.join("gamestate_integration_gamepilot.cfg");
    let cfg_content = format!(
        r#""GamePilot Local Telemetry v1"
{{
    "uri" "http://127.0.0.1:{port}"
    "timeout" "5.0"
    "buffer" "0.1"
    "throttle" "0.2"
    "heartbeat" "30.0"
    "data"
    {{
        "provider" "1"
        "map" "1"
        "round" "1"
        "player_id" "1"
        "player_state" "1"
        "player_match_stats" "1"
        "phase_countdowns" "1"
    }}
}}
"#,
        port = CS2_GSI_PORT
    );

    std::fs::write(&cfg_path, cfg_content)
        .map_err(|e| format!("Failed to write CS2 GSI config: {}", e))?;

    Ok((cfg_path, CS2_GSI_PORT))
}

pub fn get_telemetry_status(db: &Database, app_data_dir: &Path) -> serde_json::Value {
    let total_events: i64 = db
        .conn()
        .ok()
        .and_then(|c| c.query_row("SELECT COUNT(*) FROM game_events", [], |r| r.get(0)).ok())
        .unwrap_or(0);

    let counts_by_game: serde_json::Map<String, serde_json::Value> = db
        .conn()
        .ok()
        .and_then(|c| {
            let mut stmt = c
                .prepare("SELECT game_id, COUNT(*) FROM game_events GROUP BY game_id")
                .ok()?;
            let mut m = serde_json::Map::new();
            let rows = stmt
                .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?)))
                .ok()?;
            for (gid, cnt) in rows.flatten() {
                m.insert(gid, serde_json::json!(cnt));
            }
            Some(m)
        })
        .unwrap_or_default();

    let cs2_cfg_exists = [
        PathBuf::from(r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\csgo\cfg\gamestate_integration_gamepilot.cfg"),
        app_data_dir.join("telemetry").join("gamestate_integration_gamepilot.cfg"),
    ]
    .iter()
    .any(|p| p.exists());

    let pubg_demos_exists = std::env::var_os("LOCALAPPDATA")
        .map(|d| PathBuf::from(d).join("TslGame").join("Saved").join("Demos").exists())
        .unwrap_or(false);

    let league_live = LEAGUE_LIVE_ACTIVE.load(Ordering::Relaxed);
    let mut active_collectors: Vec<&str> = vec![
        "League Live Client API",
        "Minecraft/PoE/Tarkov Read-Only Logs",
    ];
    if pubg_demos_exists {
        active_collectors.push("PUBG Replay Metadata");
    }
    if cs2_cfg_exists {
        active_collectors.push("CS2 Official GSI");
    }

    serde_json::json!({
        "anti_cheat_safe": true,
        "mode": "read_only_files_and_official_local_apis",
        "active_collectors": active_collectors,
        "recent_events_count": total_events,
        "league_live": league_live,
        "cs2_gsi_installed": cs2_cfg_exists,
        "league_live_active": league_live,
        "last_poll_ms": LAST_TELEMETRY_POLL_MS.load(Ordering::Relaxed),
        "total_events": total_events,
        "events_by_game": counts_by_game,
        "collectors": {
            "league_live_client_api": {
                "active": LEAGUE_LIVE_ACTIVE.load(Ordering::Relaxed),
                "endpoint": "https://127.0.0.1:2999/liveclientdata/eventdata",
                "safe_with": "Riot Vanguard (official Riot API)"
            },
            "pubg_replayinfo": {
                "detected": pubg_demos_exists,
                "safe_with": "BattlEye (read-only replay JSON)"
            },
            "cs2_gsi": {
                "configured": cs2_cfg_exists,
                "port": CS2_GSI_PORT,
                "safe_with": "VAC (official Valve GSI)"
            },
            "plain_text_logs": {
                "games": ["minecraft", "poe", "tarkov"],
                "safe_with": "Read-only plain-text logs"
            }
        }
    })
}

/// Lightweight background Tokio recorder (every 4s):
/// - Polls official League Live Client Data API (`127.0.0.1:2999`) when a League game is active.
/// - Periodically indexes PUBG `PUBG.replayinfo` files on disk (read-only).
pub fn start_telemetry_recorder(app_handle: tauri::AppHandle) {
    tauri::async_runtime::spawn(async move {
        let client = reqwest::Client::builder()
            .danger_accept_invalid_certs(true)
            .timeout(std::time::Duration::from_secs(2))
            .build()
            .unwrap_or_else(|_| reqwest::Client::new());

        let mut seen_ids: HashSet<String> = HashSet::new();
        let mut tick: u64 = 0;

        loop {
            tokio::time::sleep(std::time::Duration::from_secs(4)).await;
            tick = tick.wrapping_add(1);
            let now_ms = chrono::Utc::now().timestamp_millis();
            LAST_TELEMETRY_POLL_MS.store(now_ms, Ordering::Relaxed);

            // 1. Official Riot League Live Client Data API
            let event_resp = client
                .get("https://127.0.0.1:2999/liveclientdata/eventdata")
                .send()
                .await;

            match event_resp {
                Ok(resp) if resp.status().is_success() => {
                    LEAGUE_LIVE_ACTIVE.store(true, Ordering::Relaxed);
                    if let Ok(event_json) = resp.json::<serde_json::Value>().await {
                        // Fetch gameTime to anchor EventTime seconds to real wall-clock ms
                        let game_time_s = client
                            .get("https://127.0.0.1:2999/liveclientdata/gamestats")
                            .send()
                            .await
                            .ok()
                            .and_then(|r| if r.status().is_success() { Some(r) } else { None });

                        let elapsed_s = match game_time_s {
                            Some(r) => r
                                .json::<serde_json::Value>()
                                .await
                                .ok()
                                .and_then(|v| v.get("gameTime").and_then(|g| g.as_f64()))
                                .unwrap_or(0.0),
                            None => 0.0,
                        };
                        let game_start_wall_ms = if elapsed_s > 0.0 {
                            now_ms - (elapsed_s * 1000.0).round() as i64
                        } else {
                            now_ms
                        };

                        let parsed = parse_league_event_json(&event_json, game_start_wall_ms);
                        if !parsed.is_empty() {
                            let state = app_handle.state::<crate::AppState>();
                            for ev in parsed {
                                if seen_ids.insert(ev.id.clone()) {
                                    let _ = store_game_event(&state.db, &ev, None);
                                }
                            }
                            if seen_ids.len() > 2000 {
                                seen_ids.clear();
                            }
                        }
                    }
                }
                _ => {
                    LEAGUE_LIVE_ACTIVE.store(false, Ordering::Relaxed);
                }
            }

            // 2. Periodically scan read-only PUBG replayinfo files (every ~60s)
            if tick % 15 == 1 {
                let h = app_handle.clone();
                let _ = tokio::task::spawn_blocking(move || {
                    let state = h.state::<crate::AppState>();
                    let _ = scan_pubg_replayinfo(&state.db);
                })
                .await;
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_league_live_client_events_with_wall_clock_and_dedup() {
        let payload = serde_json::json!({
            "Events": [
                { "EventID": 0, "EventName": "GameStart", "EventTime": 0.0 },
                { "EventID": 1, "EventName": "FirstBlood", "EventTime": 145.5, "Recipient": "ShacoMain" },
                { "EventID": 2, "EventName": "ChampionKill", "EventTime": 310.2, "KillerName": "ShacoMain", "VictimName": "Yasuo" },
                { "EventID": 3, "EventName": "Multikill", "EventTime": 314.0, "KillerName": "ShacoMain", "KillStreak": 5 },
                { "EventID": 4, "EventName": "BaronKill", "EventTime": 1320.0, "Stolen": "True" },
                { "EventID": 5, "EventName": "Ace", "EventTime": 1330.0 }
            ]
        });

        let game_start = 1_730_000_000_000i64;
        let events = parse_league_event_json(&payload, game_start);
        assert_eq!(events.len(), 5);
        assert_eq!(events[0].event_type, "FirstBlood");
        assert_eq!(events[0].occurred_at_ms, game_start + 145_500);
        assert!(events[2].label.contains("PENTAKILL"));
        assert!(events[3].label.contains("Baron Steal"));
        assert_eq!(events[4].event_type, "Ace");

        // Verify dedup across slight clock drift within same bucket
        let events_b = parse_league_event_json(&payload, game_start + 1200);
        assert_eq!(events[0].id, events_b[0].id);
    }

    #[test]
    fn parses_pubg_replayinfo_json_with_trailing_nulls() {
        let raw = "\u{feff}{\"Timestamp\": 1730001000000, \"LengthInMS\": 1500000, \"MapName\": \"Erangel\", \"KillCount\": 8, \"Rank\": 1, \"bIsWinner\": true}\0\0";
        let events = parse_pubg_replayinfo_json("match.bro.official.pc-2018-01", raw);
        assert_eq!(events.len(), 2);
        assert_eq!(events[0].event_type, "ChickenDinner");
        assert_eq!(events[0].importance, 0.99);
        assert_eq!(events[1].event_type, "MatchKills");
        assert!(events[1].label.contains("8 Kill Match"));
    }

    #[test]
    fn parses_minecraft_poe_and_tarkov_logs() {
        let mc_log = "\
[14:02:10] [Render thread/INFO]: [CHAT] Steve has made the advancement [Diamonds!]
[14:05:33] [Render thread/INFO]: [CHAT] Steve was slain by Creeper
[14:06:00] [Render thread/INFO]: Loaded 1200 chunks
";
        let base_ms = 1_730_000_000_000i64;
        let mc_events = parse_minecraft_log_events(mc_log, base_ms);
        assert_eq!(mc_events.len(), 2);
        assert_eq!(mc_events[0].event_type, "Advancement");
        assert_eq!(mc_events[1].event_type, "Death");
        assert_eq!(
            mc_events[0].occurred_at_ms,
            base_ms + (14 * 3600 + 2 * 60 + 10) * 1000
        );

        let poe_log = "\
2026/11/10 19:20:05 12345 cff [INFO Client 1] : Exile has been slain.
2026/11/10 19:25:12 12345 cff [INFO Client 1] : Found Mirror of Kalandra!
";
        let poe_events = parse_poe_log_events(poe_log);
        assert_eq!(poe_events.len(), 2);
        assert_eq!(poe_events[0].event_type, "Death");
        assert_eq!(poe_events[1].event_type, "MirrorDrop");

        let tarkov_log = "\
2026-11-10 21:00:00.123|Info|GameStarted on Customs
2026-11-10 21:18:45.999|Info|RaidEnded Survived Extract ZB-1011
";
        let tarkov_events = parse_tarkov_log_events(tarkov_log);
        assert_eq!(tarkov_events.len(), 2);
        assert_eq!(tarkov_events[0].event_type, "RaidStart");
        assert_eq!(tarkov_events[1].event_type, "RaidExtract");
    }

    #[test]
    fn aligns_game_events_to_video_wall_clock_window() {
        let db = Database::open_in_memory().unwrap();
        let tmp_dir = std::env::temp_dir().join(format!("gp_tel_align_{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&tmp_dir).unwrap();
        let video_file = tmp_dir.join("league_match.mp4");
        std::fs::write(&video_file, b"fake-mp4").unwrap();

        let mtime_ms = std::fs::metadata(&video_file)
            .unwrap()
            .modified()
            .unwrap()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_millis() as i64;
        let duration_ms = 600_000i64;
        let video_start_ms = mtime_ms - duration_ms;

        // Inside video window (+120s)
        store_game_event(
            &db,
            &GameTelemetryEvent {
                id: "ev-in".into(),
                game_id: "league".into(),
                event_type: "Multikill".into(),
                label: "Triple Kill".into(),
                importance: 0.96,
                occurred_at_ms: video_start_ms + 120_000,
                source: "league_live_client_api".into(),
            },
            None,
        )
        .unwrap();

        // Outside video window (-5 min before start)
        store_game_event(
            &db,
            &GameTelemetryEvent {
                id: "ev-out".into(),
                game_id: "league".into(),
                event_type: "ChampionKill".into(),
                label: "Old kill".into(),
                importance: 0.88,
                occurred_at_ms: video_start_ms - 300_000,
                source: "league_live_client_api".into(),
            },
            None,
        )
        .unwrap();

        let matched = match_events_for_video(
            &db,
            Some("league"),
            video_file.to_str().unwrap(),
            duration_ms,
        );
        assert_eq!(matched.len(), 1);
        assert_eq!(matched[0]["event_type"], "Multikill");
        let ts = matched[0]["timestamp_ms"].as_i64().unwrap();
        assert!((ts - 120_000).abs() <= 2_000);

        let _ = std::fs::remove_dir_all(&tmp_dir);
    }

    #[test]
    fn generates_valid_cs2_gsi_config_file() {
        let tmp_dir = std::env::temp_dir().join(format!("gp_cs2_gsi_{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&tmp_dir).unwrap();
        let (path, port) = generate_cs2_gsi_config(&tmp_dir).unwrap();
        assert_eq!(port, CS2_GSI_PORT);
        assert!(path.exists());
        let text = std::fs::read_to_string(&path).unwrap();
        assert!(text.contains(&format!("http://127.0.0.1:{}", CS2_GSI_PORT)));
        assert!(text.contains("player_match_stats"));
        let _ = std::fs::remove_dir_all(&tmp_dir);
    }

    #[test]
    fn parses_medal_clips_json_bookmarks_and_apm_spikes() {
        let sample_json = r#"{
            "1111-2222-3333": {
                "FilePath": "E:\\Medal\\Clips\\League of Legends\\MedalTVLeague20261201.mp4",
                "GameTitle": "League of Legends",
                "metadata": {
                    "eventobj": { "name": "Multikill", "tags": { "streak": 3 } },
                    "actionsPerMinute": [0, 40, 45, 50, 50, 140, 180, 45, 160, 200, 130]
                },
                "bookmarks": [
                    {
                        "time": 6.0,
                        "label": null,
                        "metadata": {
                            "eventobj": { "name": "Enemy Slain", "priority": 1300, "tags": { "role": "adc" } }
                        }
                    },
                    {
                        "time": 24.99,
                        "label": "Baron Steal"
                    },
                    {
                        "time": -1.5,
                        "label": "Invalid Negative"
                    }
                ]
            }
        }"#;

        // Exact path match (case-insensitive + slash-normalized)
        let events = parse_medal_clips_json(
            sample_json,
            "e:/medal/clips/league of legends/medaltvleague20261201.mp4",
        );
        // Expected:
        // Bookmarks: 6000ms ("Enemy Slain"), 24990ms ("Baron Steal")
        // Non-zero APM values: [40, 45, 45, 50, 50, 130, 140, 160, 180, 200] -> median = (50+130)/2 = 90 -> threshold = 180
        // Values > 180: sec 9 (200). Sec 6 (180) is not > 180 AND is bookmarked anyway.
        assert_eq!(events.len(), 3);
        assert_eq!(events[0].timestamp_ms, 6000);
        assert_eq!(events[0].event_type, "medal_bookmark");
        assert_eq!(events[0].label, "Enemy Slain");
        assert_eq!(events[0].confidence, 0.95);
        assert_eq!(events[0].source, "medal");

        assert_eq!(events[1].timestamp_ms, 9000);
        assert_eq!(events[1].event_type, "medal_apm_spike");
        assert!(events[1].label.contains("200"));
        assert_eq!(events[1].source, "medal");

        assert_eq!(events[2].timestamp_ms, 24990);
        assert_eq!(events[2].event_type, "medal_bookmark");
        assert_eq!(events[2].label, "Baron Steal");

        // Filename-only fallback match
        let by_name = parse_medal_clips_json(
            sample_json,
            r"C:\DifferentFolder\MedalTVLeague20261201.mp4",
        );
        assert_eq!(by_name.len(), 3);

        // Non-matching OBS / ShadowPlay recording returns empty vec
        let obs_events = parse_medal_clips_json(
            sample_json,
            r"D:\OBS\2026-12-01_21-00-00.mkv",
        );
        assert!(obs_events.is_empty());
    }

    #[test]
    fn medal_store_reads_safely_when_present_or_missing() {
        let tmp_dir = std::env::temp_dir().join(format!("gp_medal_test_{}", uuid::Uuid::new_v4()));
        // Missing dir -> (false, 0) and empty events
        assert_eq!(get_medal_status(Some(&tmp_dir)), (false, 0));
        assert!(read_medal_events_for_video("any.mp4", Some(&tmp_dir)).is_empty());

        std::fs::create_dir_all(&tmp_dir).unwrap();
        let clips_json = tmp_dir.join("clips.json");
        std::fs::write(
            &clips_json,
            r#"{
                "a": { "FilePath": "D:\\Clips\\match.mp4", "GameTitle": "Valorant", "bookmarks": [{ "time": 12.5 }] },
                "b": { "FilePath": "D:\\Clips\\other.mp4", "GameTitle": "CS2", "bookmarks": [] }
            }"#,
        )
        .unwrap();

        assert_eq!(get_medal_status(Some(&tmp_dir)), (true, 2));
        let evs = read_medal_events_for_video(r"D:\Clips\match.mp4", Some(&tmp_dir));
        assert_eq!(evs.len(), 1);
        assert_eq!(evs[0].timestamp_ms, 12_500);
        assert_eq!(evs[0].label, "Valorant");

        let _ = std::fs::remove_dir_all(&tmp_dir);
    }

    #[test]
    fn verifies_medal_duration_alignment_and_drift() {
        assert_eq!(verify_medal_duration_alignment(None, 30_000), (true, 0));
        assert_eq!(verify_medal_duration_alignment(Some(30_000), 30_000), (true, 0));
        assert_eq!(verify_medal_duration_alignment(Some(30_000), 35_000), (true, 5_000));
        assert_eq!(verify_medal_duration_alignment(Some(30_000), 25_000), (true, -5_000));
        assert_eq!(verify_medal_duration_alignment(Some(30_000), 35_001), (false, 5_001));
        assert_eq!(verify_medal_duration_alignment(Some(60_000), 42_000), (false, -18_000));

        let sample_json = r#"{
            "uuid-1": {
                "FilePath": "D:\\Clips\\trimmed.mp4",
                "GameTitle": "League of Legends",
                "Duration": 60,
                "bookmarks": [{ "time": 15.0, "label": "Pentakill" }]
            }
        }"#;

        let aligned = parse_medal_clips_json_with_alignment(sample_json, r"D:\Clips\trimmed.mp4", 62_000);
        assert_eq!(aligned.medal_duration_ms, Some(60_000));
        assert_eq!(aligned.duration_drift_ms, 2_000);
        assert!(aligned.alignment_ok);
        assert_eq!(aligned.events.len(), 1);

        let drifted = parse_medal_clips_json_with_alignment(sample_json, r"D:\Clips\trimmed.mp4", 45_000);
        assert_eq!(drifted.medal_duration_ms, Some(60_000));
        assert_eq!(drifted.duration_drift_ms, -15_000);
        assert!(!drifted.alignment_ok);
    }
}
