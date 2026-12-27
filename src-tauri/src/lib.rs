#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

pub mod clipper;
pub mod db;
pub mod events;
pub mod gamemodule;
pub mod games;
pub mod governor;
pub mod hardware;
pub mod launch;
pub mod minecraft;
pub mod overlay;
pub mod platform;
pub mod recommendations;
pub mod sessions;
pub mod sharing;
pub mod system;
pub mod telemetry;
pub mod vision;

use db::Database;
use std::collections::HashMap;
use std::path::PathBuf;
use tauri::{Emitter, Manager};

struct AppState {
    db: Database,
    app_handle: tauri::AppHandle,
}

static SIDECAR_STATE: std::sync::OnceLock<std::sync::Arc<clipper::sidecar::SidecarState>> =
    std::sync::OnceLock::new();

static ACTIVE_DETECT_TASKS: std::sync::OnceLock<std::sync::Mutex<HashMap<String, (String, String)>>> =
    std::sync::OnceLock::new();

fn active_detect_tasks() -> &'static std::sync::Mutex<HashMap<String, (String, String)>> {
    ACTIVE_DETECT_TASKS.get_or_init(|| std::sync::Mutex::new(HashMap::new()))
}

static CANCELLED_DETECT_JOBS: std::sync::OnceLock<std::sync::Mutex<HashMap<String, std::time::Instant>>> =
    std::sync::OnceLock::new();

fn cancelled_detect_jobs() -> &'static std::sync::Mutex<HashMap<String, std::time::Instant>> {
    CANCELLED_DETECT_JOBS.get_or_init(|| std::sync::Mutex::new(HashMap::new()))
}

static QUEUE_PAUSED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

fn sort_video_paths_shortest_first(paths: &mut [String]) {
    paths.sort_by_key(|p| std::fs::metadata(p).map(|m| m.len()).unwrap_or(u64::MAX));
}

fn read_bool_pref(db: &Database, key: &str, default_val: bool) -> bool {
    db.conn()
        .ok()
        .and_then(|conn| {
            conn.query_row(
                "SELECT value FROM user_preferences WHERE key = ?1",
                rusqlite::params![key],
                |row| row.get::<_, String>(0),
            )
            .ok()
        })
        .map(|v| {
            let low = v.trim().to_lowercase();
            matches!(low.as_str(), "1" | "true" | "yes" | "on")
        })
        .unwrap_or(default_val)
}

fn read_string_pref(db: &Database, key: &str, default_val: &str) -> String {
    db.conn()
        .ok()
        .and_then(|conn| {
            conn.query_row(
                "SELECT value FROM user_preferences WHERE key = ?1",
                rusqlite::params![key],
                |row| row.get::<_, String>(0),
            )
            .ok()
        })
        .unwrap_or_else(|| default_val.to_string())
}

fn recommended_workers_for_vram(vram_mb: u64) -> usize {
    if vram_mb <= 12_500 {
        1
    } else {
        2
    }
}

fn default_parallel_workers(db: &Database) -> usize {
    if let Ok(conn) = db.conn() {
        if let Ok(saved) = conn.query_row(
            "SELECT value FROM user_preferences WHERE key = 'parallel_workers'",
            [],
            |row| row.get::<_, String>(0),
        ) {
            if let Ok(n) = saved.trim().parse::<usize>() {
                return n.clamp(1, 4);
            }
        }
        if let Ok(vram) = conn.query_row(
            "SELECT gpu_vram_mb FROM devices WHERE gpu_vram_mb IS NOT NULL ORDER BY updated_at DESC LIMIT 1",
            [],
            |row| row.get::<_, i64>(0),
        ) {
            if vram > 0 {
                return recommended_workers_for_vram(vram as u64);
            }
        }
    }
    1
}

fn is_job_cancelled(db: &Database, job_id: &str) -> bool {
    let in_mem = cancelled_detect_jobs()
        .lock()
        .ok()
        .is_some_and(|map| map.contains_key(job_id));
    if in_mem {
        return true;
    }
    db.conn()
        .ok()
        .and_then(|conn| {
            conn.query_row(
                "SELECT status FROM processing_jobs WHERE id = ?1",
                rusqlite::params![job_id],
                |r| r.get::<_, String>(0),
            )
            .ok()
        })
        .is_some_and(|st| st == "failed")
}

fn ensure_native_asset_dirs(app_data_dir: &std::path::Path) -> (PathBuf, PathBuf, PathBuf, PathBuf) {
    let stickers = app_data_dir.join("stickers");
    let sfx = app_data_dir.join("sfx");
    let music = app_data_dir.join("music");
    let vfx = app_data_dir.join("vfx");
    let _ = std::fs::create_dir_all(&stickers);
    let _ = std::fs::create_dir_all(&sfx);
    let _ = std::fs::create_dir_all(&music);
    let _ = std::fs::create_dir_all(&vfx);
    (stickers, sfx, music, vfx)
}

fn voiceprint_file_path(app_data_dir: &std::path::Path) -> PathBuf {
    app_data_dir.join("voiceprint_me.json")
}

fn read_voice_enrollment_status(app_data_dir: &std::path::Path, db: &Database) -> serde_json::Value {
    let vp_path = voiceprint_file_path(app_data_dir);
    let caption_color_mode = {
        let v = read_string_pref(db, "caption_color_mode", "simple");
        let trimmed = v.trim();
        if trimmed.is_empty() {
            "simple".to_string()
        } else {
            trimmed.to_string()
        }
    };
    let custom_glossary = read_string_pref(db, "custom_glossary", "");

    if vp_path.exists() {
        let parsed = std::fs::read_to_string(&vp_path)
            .ok()
            .and_then(|raw| serde_json::from_str::<serde_json::Value>(&raw).ok());
        let sample_duration_s = parsed
            .as_ref()
            .and_then(|v| v.get("sample_duration_s").and_then(|x| x.as_f64()));
        let updated_at = parsed.as_ref().and_then(|v| {
            v.get("updated_at")
                .or_else(|| v.get("created_at"))
                .and_then(|x| x.as_str())
                .map(str::to_string)
        });
        serde_json::json!({
            "enrolled": true,
            "sample_duration_s": sample_duration_s,
            "updated_at": updated_at,
            "path": vp_path.to_string_lossy().to_string(),
            "caption_color_mode": caption_color_mode,
            "custom_glossary": custom_glossary,
        })
    } else {
        serde_json::json!({
            "enrolled": false,
            "sample_duration_s": serde_json::Value::Null,
            "updated_at": serde_json::Value::Null,
            "path": vp_path.to_string_lossy().to_string(),
            "caption_color_mode": caption_color_mode,
            "custom_glossary": custom_glossary,
        })
    }
}

fn resolve_montage_title_card(
    include_title_card: Option<bool>,
    title_card: Option<&str>,
    comp_title: &str,
) -> Option<String> {
    let custom = title_card
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string);
    match include_title_card {
        Some(false) => None,
        Some(true) => custom.or_else(|| {
            let fallback = comp_title.trim();
            if fallback.is_empty() {
                None
            } else {
                Some(fallback.to_string())
            }
        }),
        None => custom,
    }
}

fn load_active_brand_preset(db: &Database) -> Option<serde_json::Value> {
    let preferred_id = read_string_pref(db, "active_brand_preset", "");
    let conn = db.conn().ok()?;
    let map_row = |row: &rusqlite::Row<'_>| -> rusqlite::Result<serde_json::Value> {
        Ok(serde_json::json!({
            "id": row.get::<_, String>(0)?,
            "name": row.get::<_, String>(1)?,
            "watermark_text": row.get::<_, String>(2)?,
            "watermark_pos": row.get::<_, String>(3)?,
            "caption_style": row.get::<_, String>(4)?,
            "vertical_layout": row.get::<_, String>(5)?,
            "normalize_lufs": row.get::<_, i64>(6)? != 0,
            "auto_duck_music": row.get::<_, i64>(7)? != 0,
            "discord_fit": row.get::<_, i64>(8)? != 0,
            "updated_at": row.get::<_, Option<String>>(9)?,
        }))
    };

    if !preferred_id.trim().is_empty() {
        if let Ok(v) = conn.query_row(
            "SELECT id, name, watermark_text, watermark_pos, caption_style, vertical_layout, normalize_lufs, auto_duck_music, discord_fit, updated_at \
             FROM brand_presets WHERE id = ?1",
            rusqlite::params![preferred_id.trim()],
            map_row,
        ) {
            return Some(v);
        }
    }
    conn.query_row(
        "SELECT id, name, watermark_text, watermark_pos, caption_style, vertical_layout, normalize_lufs, auto_duck_music, discord_fit, updated_at \
         FROM brand_presets ORDER BY updated_at DESC LIMIT 1",
        [],
        map_row,
    )
    .ok()
}

const DEFAULT_SPEAKER_PROFILES: [(&str, &str, &str); 4] = [
    ("speaker_1", "You", "#22d3ee"),
    ("speaker_2", "Squadmate 1", "#facc15"),
    ("speaker_3", "Squadmate 2", "#4ade80"),
    ("speaker_4", "Squadmate 3", "#fb7185"),
];

fn load_speaker_profiles(db: &Database) -> Vec<serde_json::Value> {
    let mut saved: HashMap<String, (String, String, Option<String>)> = HashMap::new();
    if let Ok(conn) = db.conn() {
        if let Ok(mut stmt) = conn.prepare(
            "SELECT speaker_id, name, color, updated_at FROM speaker_profiles ORDER BY speaker_id ASC",
        ) {
            if let Ok(rows) = stmt.query_map([], |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, String>(2)?,
                    row.get::<_, Option<String>>(3)?,
                ))
            }) {
                for (sid, name, color, updated_at) in rows.flatten() {
                    saved.insert(sid, (name, color, updated_at));
                }
            }
        }
    }

    let mut profiles: Vec<serde_json::Value> = Vec::with_capacity(DEFAULT_SPEAKER_PROFILES.len() + saved.len());
    for (default_id, default_name, default_color) in DEFAULT_SPEAKER_PROFILES {
        if let Some((name, color, updated_at)) = saved.remove(default_id) {
            profiles.push(serde_json::json!({
                "speaker_id": default_id,
                "name": name,
                "color": color,
                "is_default": false,
                "updated_at": updated_at,
            }));
        } else {
            profiles.push(serde_json::json!({
                "speaker_id": default_id,
                "name": default_name,
                "color": default_color,
                "is_default": true,
                "updated_at": serde_json::Value::Null,
            }));
        }
    }

    let mut extra: Vec<(String, (String, String, Option<String>))> = saved.into_iter().collect();
    extra.sort_by(|a, b| a.0.cmp(&b.0));
    for (sid, (name, color, updated_at)) in extra {
        profiles.push(serde_json::json!({
            "speaker_id": sid,
            "name": name,
            "color": color,
            "is_default": false,
            "updated_at": updated_at,
        }));
    }

    profiles
}

fn save_speaker_profile_in_db(
    db: &Database,
    speaker_id: &str,
    name: &str,
    color: &str,
) -> Result<serde_json::Value, String> {
    let sid = speaker_id.trim();
    if sid.is_empty() {
        return Err("speaker_id is required".to_string());
    }
    let clean_name = {
        let trimmed = name.trim();
        if trimmed.is_empty() {
            sid.to_string()
        } else {
            trimmed.to_string()
        }
    };
    let clean_color = {
        let trimmed = color.trim();
        if trimmed.is_empty() {
            "#22d3ee".to_string()
        } else if !trimmed.starts_with('#') && trimmed.len() == 6 && trimmed.chars().all(|c| c.is_ascii_hexdigit()) {
            format!("#{}", trimmed)
        } else {
            trimmed.to_string()
        }
    };

    let conn = db.conn()?;
    conn.execute(
        "INSERT OR REPLACE INTO speaker_profiles (speaker_id, name, color, updated_at) \
         VALUES (?1, ?2, ?3, datetime('now'))",
        rusqlite::params![sid, &clean_name, &clean_color],
    )
    .map_err(|e| format!("Failed to save speaker profile: {}", e))?;

    Ok(serde_json::json!({
        "speaker_id": sid,
        "name": clean_name,
        "color": clean_color,
    }))
}

fn delete_speaker_profile_in_db(db: &Database, speaker_id: &str) -> Result<(), String> {
    let conn = db.conn()?;
    conn.execute(
        "DELETE FROM speaker_profiles WHERE speaker_id = ?1",
        rusqlite::params![speaker_id.trim()],
    )
    .map_err(|e| format!("Failed to delete speaker profile: {}", e))?;
    Ok(())
}

fn inject_speaker_profiles_if_missing(payload: &mut serde_json::Value, db: &Database) {
    if let Some(obj) = payload.as_object_mut() {
        let missing = match obj.get("speaker_profiles") {
            None => true,
            Some(v) => v.is_null(),
        };
        if missing {
            obj.insert(
                "speaker_profiles".to_string(),
                serde_json::Value::Array(load_speaker_profiles(db)),
            );
        }
    }
}

fn set_clip_thumbnail_in_db(
    db: &Database,
    clip_id: &str,
    thumbnail_path: &str,
) -> Result<serde_json::Value, String> {
    let conn = db.conn()?;
    let rows = conn
        .execute(
            "UPDATE clips SET thumbnail_path = ?1 WHERE id = ?2",
            rusqlite::params![thumbnail_path, clip_id],
        )
        .map_err(|e| format!("Failed to update clip thumbnail: {}", e))?;
    if rows == 0 {
        return Err(format!("Clip not found: {}", clip_id));
    }
    Ok(serde_json::json!({
        "clip_id": clip_id,
        "thumbnail_path": thumbnail_path,
    }))
}

fn format_game_label(game_id: Option<&str>) -> Option<String> {
    let gid = game_id?.trim();
    if gid.is_empty() {
        return None;
    }
    let label = match gid.to_lowercase().as_str() {
        "cs2" => "CS2".to_string(),
        "pubg" => "PUBG".to_string(),
        "cod" => "COD".to_string(),
        "tft" => "TFT".to_string(),
        "poe" => "Path of Exile".to_string(),
        "lol" | "league" => "League of Legends".to_string(),
        "arc-raiders" => "ARC Raiders".to_string(),
        _ => gid
            .split(['-', '_'])
            .filter(|s| !s.is_empty())
            .map(|w| {
                let mut chars = w.chars();
                match chars.next() {
                    Some(first) => format!("{}{}", first.to_uppercase(), chars.as_str()),
                    None => String::new(),
                }
            })
            .collect::<Vec<_>>()
            .join(" "),
    };
    if label.is_empty() { None } else { Some(label) }
}

fn compute_clip_impact_ms(db: &Database, clip: &clipper::clips::Clip) -> i64 {
    let dur_ms = clip
        .duration_ms
        .unwrap_or((clip.end_time_ms - clip.start_time_ms).max(1000))
        .max(1000);

    if let Some(ref raw) = clip.rationale {
        if let Ok(v) = serde_json::from_str::<serde_json::Value>(raw) {
            for key in ["impact_ms", "peak_ms"] {
                if let Some(ms) = v.get(key).and_then(|x| x.as_i64()) {
                    if ms > 0 && ms < dur_ms {
                        return ms;
                    }
                }
            }
            if let Some(zoom_s) = v
                .get("edit_plan")
                .and_then(|p| p.get("zoom_peak_s"))
                .and_then(|x| x.as_f64())
            {
                let ms = (zoom_s * 1000.0).round() as i64;
                if ms > 0 && ms < dur_ms {
                    return ms;
                }
            }
            for key in ["peak_timestamp_ms", "timestamp_ms"] {
                if let Some(abs_ms) = v.get(key).and_then(|x| x.as_i64()) {
                    let rel = abs_ms - clip.start_time_ms;
                    if rel > 0 && rel < dur_ms {
                        return rel;
                    }
                }
            }
        }
    }

    if let Ok(conn) = db.conn() {
        if let Ok(abs_ms) = conn.query_row(
            "SELECT timestamp_ms FROM clip_signals WHERE clip_id = ?1 ORDER BY signal_value DESC LIMIT 1",
            rusqlite::params![&clip.id],
            |row| row.get::<_, i64>(0),
        ) {
            let rel = abs_ms - clip.start_time_ms;
            if rel > 0 && rel < dur_ms {
                return rel;
            }
        }
    }

    dur_ms / 2
}

fn probe_video_duration_ms(video_path: &str) -> i64 {
    let mut cmd = std::process::Command::new("ffprobe");
    cmd.args([
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        video_path,
    ]);
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    if let Ok(out) = cmd.output() {
        if out.status.success() {
            if let Ok(secs) = String::from_utf8_lossy(&out.stdout).trim().parse::<f64>() {
                if secs > 0.5 && secs < 43_200.0 {
                    return (secs * 1000.0).round() as i64;
                }
            }
        }
    }
    600_000
}

fn default_game_skill_template(game_id: &str) -> String {
    let safe = clipper::skills::sanitize_game_id(game_id);
    let title: String = safe
        .split(['-', '_'])
        .filter(|s| !s.is_empty())
        .map(|w| {
            let mut chars = w.chars();
            match chars.next() {
                Some(first) => format!("{}{}", first.to_uppercase(), chars.as_str()),
                None => String::new(),
            }
        })
        .collect::<Vec<_>>()
        .join(" ");
    format!(
        "---\n\
         game_id: {safe}\n\
         game_name: {title}\n\
         genre: gaming\n\
         version: 1\n\
         audio_threshold_db: -18.0\n\
         audio_min_gap_s: 5.0\n\
         max_raw_peaks_per_10m: 18\n\
         audio_weight: 0.25\n\
         motion_weight: 0.30\n\
         scene_weight: 0.15\n\
         reaction_weight: 0.30\n\
         clip_pre_pad_s: 6.0\n\
         clip_post_pad_s: 4.0\n\
         max_clips_per_30m: 12\n\
         kill_keywords: [\"kill\", \"clutch\", \"ace\", \"wipe\", \"outplay\", \"win\"]\n\
         fail_keywords: [\"dead\", \"rip\", \"threw\", \"sold\", \"cooked\", \"unlucky\"]\n\
         hype_keywords: [\"no way\", \"insane\", \"clipped\", \"let's go\", \"holy\"]\n\
         ---\n\
         # {title} Clip Skill\n\n\
         ## Highlight Rubric\n\
         - Prioritize converging gameplay action, visual bursts, telemetry events, and genuine voice reactions.\n\
         - Separate complete standalone plays from short montage/compilation moments.\n",
        safe = safe,
        title = if title.is_empty() { "Gaming".to_string() } else { title },
    )
}

fn cleanup_stale_processing_jobs(db: &Database) -> usize {
    if let Ok(conn) = db.conn() {
        return conn
            .execute(
                "UPDATE processing_jobs \
                 SET status = 'failed', error = 'Interrupted when app closed', stage_detail = 'Interrupted', completed_at = datetime('now') \
                 WHERE status NOT IN ('done', 'failed')",
                [],
            )
            .unwrap_or(0);
    }
    0
}

fn mark_job_cancelled_in_db(db: &Database, job_id: &str) -> bool {
    if let Ok(conn) = db.conn() {
        return conn
            .execute(
                "UPDATE processing_jobs \
                 SET status = 'failed', error = 'Cancelled by user', stage_detail = 'Cancelled by user', completed_at = datetime('now') \
                 WHERE id = ?1 AND status NOT IN ('done', 'failed')",
                rusqlite::params![job_id],
            )
            .unwrap_or(0)
            > 0;
    }
    false
}

static WATCHER_HANDLE: std::sync::OnceLock<std::sync::Mutex<Option<notify::RecommendedWatcher>>> =
    std::sync::OnceLock::new();

fn watcher_handle() -> &'static std::sync::Mutex<Option<notify::RecommendedWatcher>> {
    WATCHER_HANDLE.get_or_init(|| std::sync::Mutex::new(None))
}

fn load_watch_folders(db: &Database) -> Vec<String> {
    let Ok(conn) = db.conn() else {
        return Vec::new();
    };
    let pref_json: Option<String> = conn
        .query_row(
            "SELECT value FROM user_preferences WHERE key = 'watch_folders'",
            [],
            |row| row.get(0),
        )
        .ok();
    let raw = pref_json.unwrap_or_else(|| {
        conn.query_row(
            "SELECT watch_folders FROM recording_config WHERE id = 'default'",
            [],
            |row| row.get(0),
        )
        .unwrap_or_else(|_| "[]".to_string())
    });

    serde_json::from_str::<Vec<serde_json::Value>>(&raw)
        .unwrap_or_default()
        .into_iter()
        .filter_map(|v| {
            if let Some(s) = v.as_str() {
                Some(s.to_string())
            } else {
                v.get("path").and_then(|p| p.as_str()).map(|s| s.to_string())
            }
        })
        .filter(|s| !s.trim().is_empty())
        .collect()
}

fn reload_file_watcher(app_handle: tauri::AppHandle) {
    let folders = {
        let state = app_handle.state::<AppState>();
        load_watch_folders(&state.db)
    };
    if folders.is_empty() {
        if let Ok(mut guard) = watcher_handle().lock() {
            *guard = None;
        }
        return;
    }

    let config = clipper::watcher::WatcherConfig {
        folders: folders
            .iter()
            .map(|p| clipper::watcher::WatchFolder {
                path: p.clone(),
                source: "Watch Folder".to_string(),
                active: true,
            })
            .collect(),
    };

    let handle_for_cb = app_handle.clone();
    match clipper::watcher::start_watcher(config, move |event| {
        log::info!(
            "Watch folder detected new recording: {} (game={:?}, {} bytes)",
            event.path,
            event.game_id,
            event.size_bytes
        );
        let h = handle_for_cb.clone();
        let vp = event.path.clone();
        let gid = event.game_id.clone();
        tauri::async_runtime::spawn(async move {
            let _ = execute_video_processing(h, vp, gid, None, None).await;
        });
    }) {
        Ok(new_watcher) => {
            if let Ok(mut guard) = watcher_handle().lock() {
                *guard = Some(new_watcher);
            }
            log::info!("Live recursive watcher active on {} folder(s)", folders.len());
        }
        Err(e) => log::warn!("File watcher failed to start: {}", e),
    }
}

// --- Hardware & Process ---

#[tauri::command]
async fn get_hardware_info() -> Result<hardware::HardwareInfo, String> {
    tokio::task::spawn_blocking(hardware::collect_hardware_info)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn get_process_info(
    state: tauri::State<'_, AppState>,
) -> Result<Vec<hardware::ProcessInfo>, String> {
    let ignore_patterns: Vec<String> = {
        
        let conn = state.db.conn()?;
        let mut stmt = conn
            .prepare("SELECT pattern FROM ignore_rules WHERE rule_type = 'process'")
            .map_err(|e| format!("DB error: {}", e))?;
        let results: Vec<String> = stmt
            .query_map([], |row| row.get(0))
            .map_err(|e| format!("Query error: {}", e))?
            .filter_map(|r| r.ok())
            .collect();
        results
    };
    tokio::task::spawn_blocking(move || hardware::collect_process_info(&ignore_patterns))
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn get_telemetry_sample() -> Result<hardware::TelemetrySample, String> {
    if governor::current_mode() == governor::GovernorMode::Paused {
        return Err("Telemetry paused by performance governor".to_string());
    }
    tokio::task::spawn_blocking(hardware::collect_telemetry_sample)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn get_self_metrics() -> Result<hardware::SelfMetrics, String> {
    tokio::task::spawn_blocking(hardware::collect_self_metrics)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn is_game_running(process_name: String) -> Result<bool, String> {
    tokio::task::spawn_blocking(move || hardware::is_process_running(&process_name))
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn analyze_disk_for_instance(
    instance_path: String,
    xmx_mb: u32,
) -> Result<system::disk_advisor::DiskAdvice, String> {
    tokio::task::spawn_blocking(move || {
        Ok(system::disk_advisor::analyze_disk_for_instance(
            &instance_path,
            xmx_mb,
        ))
    })
    .await
    .map_err(|e| e.to_string())?
}

// --- Governor ---

#[tauri::command]
async fn get_governor_status() -> Result<governor::GovernorStatus, String> {
    tokio::task::spawn_blocking(|| {
        let metrics = hardware::collect_self_metrics();
        let game_running = vision::game_detect::detect_running_game().is_some()
            || hardware::is_process_running("java");
        let mode = governor::evaluate(metrics.cpu_percent, metrics.ram_mb, game_running);
        governor::GovernorStatus {
            mode: format!("{:?}", mode),
            self_cpu: metrics.cpu_percent,
            self_ram_mb: metrics.ram_mb,
            telemetry_interval_ms: governor::telemetry_interval_ms(),
            game_running,
            vision_mode: format!("{:?}", governor::current_vision_mode()),
            capture_interval_ms: governor::capture_interval_ms(),
        }
    })
    .await
    .map_err(|e| e.to_string())
}

// --- Minecraft Discovery ---

#[tauri::command]
async fn discover_launchers() -> Result<Vec<minecraft::discovery::DiscoveredLauncher>, String> {
    tokio::task::spawn_blocking(minecraft::discovery::discover_launchers)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn discover_all_instances() -> Result<Vec<minecraft::discovery::DiscoveredInstance>, String> {
    tokio::task::spawn_blocking(minecraft::discovery::discover_all_instances)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn scan_instance(path: String, launcher: String) -> Result<minecraft::instance::MinecraftInstance, String> {
    tokio::task::spawn_blocking(move || {
        minecraft::instance::parse_instance(std::path::Path::new(&path), &launcher)
    })
    .await
    .map_err(|e| e.to_string())
}

#[tauri::command]
async fn analyze_mods(
    mods_path: String,
    loader: Option<String>,
) -> Result<minecraft::mods::ModAnalysis, String> {
    tokio::task::spawn_blocking(move || {
        minecraft::mods::analyze_mods(
            std::path::Path::new(&mods_path),
            loader.as_deref(),
        )
    })
    .await
    .map_err(|e| e.to_string())
}

#[tauri::command]
async fn analyze_configs(
    instance_path: String,
    mod_count: usize,
) -> Result<minecraft::config::ConfigAnalysis, String> {
    tokio::task::spawn_blocking(move || {
        minecraft::config::analyze_configs(
            std::path::Path::new(&instance_path),
            mod_count,
        )
    })
    .await
    .map_err(|e| e.to_string())
}

#[tauri::command]
async fn analyze_crashes(instance_path: String) -> Result<minecraft::crash::CrashDiagnosis, String> {
    tokio::task::spawn_blocking(move || {
        Ok(minecraft::crash::analyze_crashes(std::path::Path::new(&instance_path)))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn get_modpack_health(
    mods_path: String,
    loader: Option<String>,
    has_config_issues: bool,
) -> Result<minecraft::health::ModpackHealth, String> {
    tokio::task::spawn_blocking(move || {
        let analysis = minecraft::mods::analyze_mods(
            std::path::Path::new(&mods_path),
            loader.as_deref(),
        );
        minecraft::health::score_modpack_health(&analysis, has_config_issues)
    })
    .await
    .map_err(|e| e.to_string())
}

// --- League of Legends ---

#[tauri::command]
async fn check_league_game_active() -> Result<bool, String> {
    Ok(games::league::is_game_active().await)
}

#[tauri::command]
async fn get_league_live_data() -> Result<serde_json::Value, String> {
    games::league::get_all_game_data().await
}

// --- Path of Exile ---

#[tauri::command]
async fn get_poe_currency_prices(
    league: String,
) -> Result<Vec<games::poe::CurrencyPrice>, String> {
    games::poe::fetch_currency_prices(&league).await
}

#[tauri::command]
async fn discover_poe_instances() -> Result<Vec<gamemodule::GameInstance>, String> {
    tokio::task::spawn_blocking(|| {
        use gamemodule::GameModule;
        let poe = games::poe::PoeModule;
        poe.discover_instances()
    })
    .await
    .map_err(|e| e.to_string())
}

// --- RuneScape ---

#[tauri::command]
async fn lookup_runescape_player(
    username: String,
    game: String,
) -> Result<games::runescape::PlayerStats, String> {
    games::runescape::lookup_player(&username, &game).await
}

#[tauri::command]
async fn lookup_ge_price(item_id: u32) -> Result<games::runescape::GrandExchangeItem, String> {
    games::runescape::lookup_ge_price(item_id).await
}

#[tauri::command]
async fn discover_runescape_instances() -> Result<Vec<gamemodule::GameInstance>, String> {
    tokio::task::spawn_blocking(|| {
        use gamemodule::GameModule;
        let osrs = games::runescape::OsrsModule;
        let rs3 = games::runescape::Rs3Module;
        let mut instances = osrs.discover_instances();
        instances.extend(rs3.discover_instances());
        instances
    })
    .await
    .map_err(|e| e.to_string())
}

// --- Game Library ---

#[tauri::command]
async fn discover_all_games() -> Result<Vec<gamemodule::GameInfo>, String> {
    tokio::task::spawn_blocking(|| {
        use gamemodule::GameModule;
        let steam = games::steam::SteamModule;
        let league = games::league::LeagueModule;
        let poe = games::poe::PoeModule;
        let tarkov = games::tarkov::TarkovModule;
        let osrs = games::runescape::OsrsModule;
        let rs3 = games::runescape::Rs3Module;
        let mc_launchers = minecraft::discovery::discover_launchers();
        let mc_installed = !mc_launchers.is_empty();
        let mc_path = mc_launchers.first().map(|l| l.path.to_string_lossy().to_string());
        let mut infos = vec![steam.game_info(), league.game_info(), poe.game_info(), tarkov.game_info(), osrs.game_info(), rs3.game_info()];
        infos.insert(
            0,
            gamemodule::GameInfo {
                id: "minecraft".to_string(),
                name: "Minecraft".to_string(),
                icon: "\u{25A3}".to_string(),
                installed: mc_installed,
                install_path: mc_path,
            },
        );
        infos
    })
    .await
    .map_err(|e| e.to_string())
}

#[tauri::command]
async fn discover_steam_games() -> Result<Vec<gamemodule::GameInstance>, String> {
    tokio::task::spawn_blocking(|| {
        use gamemodule::GameModule;
        let steam = games::steam::SteamModule;
        steam.discover_instances()
    })
    .await
    .map_err(|e| e.to_string())
}

// --- Tarkov ---

#[tauri::command]
async fn get_tarkov_ammo_data() -> Result<Vec<games::tarkov::AmmoData>, String> {
    games::tarkov::fetch_ammo_data().await
}

#[tauri::command]
async fn search_tarkov_item(name: String) -> Result<Vec<games::tarkov::ItemPrice>, String> {
    games::tarkov::search_items(&name).await
}

// --- Recommendations ---

#[tauri::command]
async fn get_recommendations(
    instance_json: String,
    state: tauri::State<'_, AppState>,
) -> Result<Vec<minecraft::rules::Recommendation>, String> {
    let (instance_path, recs) = tokio::task::spawn_blocking(move || {
        let instance: minecraft::instance::MinecraftInstance =
            serde_json::from_str(&instance_json).unwrap_or_else(|_| {
                minecraft::instance::parse_instance(std::path::Path::new(""), "unknown")
            });

        let hw = hardware::collect_hardware_info();

        let mod_analysis = instance
            .mods_path
            .as_ref()
            .map(|p| minecraft::mods::analyze_mods(p, instance.loader_type.as_deref()));

        let path_str = instance.path.to_string_lossy().to_string();
        let generated = minecraft::rules::generate_recommendations(&hw, &instance, mod_analysis.as_ref());
        (path_str, generated)
    })
    .await
    .map_err(|e| e.to_string())?;

    let instance_id = compute_instance_id(&instance_path);
    let mut ignored_titles: Vec<String> = Vec::new();
    if let Ok(conn) = state.db.conn() {
        if let Ok(mut stmt) = conn.prepare("SELECT pattern FROM ignore_rules WHERE rule_type = 'recommendation'") {
            if let Ok(rows) = stmt.query_map([], |r| r.get::<_, String>(0)) {
                ignored_titles = rows.flatten().map(|s| s.to_lowercase()).collect();
            }
        }
        for rec in &recs {
            conn.execute(
                "INSERT OR IGNORE INTO recommendations \
                 (id, instance_id, category, severity, confidence, title, description, evidence, \
                  expected_impact, risk_level, action_type, action_data, status) \
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, 'new')",
                rusqlite::params![
                    rec.id, instance_id, rec.category, rec.severity, rec.confidence,
                    rec.title, rec.description, rec.evidence, rec.expected_impact,
                    rec.risk_level, rec.action_type, rec.action_data,
                ],
            ).ok();
        }
    }

    let filtered = recs
        .into_iter()
        .filter(|r| !ignored_titles.iter().any(|pat| r.title.to_lowercase().contains(pat)))
        .collect();
    Ok(filtered)
}

#[tauri::command]
fn update_recommendation_status(
    recommendation_id: String,
    status: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    let valid_statuses = ["new", "accepted", "applied", "ignored_once", "ignored_always", "deferred", "rolled_back", "failed"];
    if !valid_statuses.contains(&status.as_str()) {
        return Err(format!("Invalid status: {}", status));
    }
    
    let conn = state.db.conn()?;

    let old_status: String = conn
        .query_row(
            "SELECT status FROM recommendations WHERE id = ?1",
            rusqlite::params![recommendation_id],
            |row| row.get(0),
        )
        .map_err(|_| "Recommendation not found".to_string())?;

    let rows = conn.execute(
        "UPDATE recommendations SET status = ?1, updated_at = datetime('now') WHERE id = ?2",
        rusqlite::params![status, recommendation_id],
    )
    .map_err(|e| format!("Failed to update recommendation: {}", e))?;
    if rows == 0 {
        return Err("Recommendation not found".to_string());
    }

    events::emit(&state.app_handle, &events::GamePilotEvent::RecommendationStatusChanged {
        recommendation_id,
        old_status,
        new_status: status,
    });

    Ok(())
}

#[tauri::command]
fn save_recommendation(
    rec_json: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    let rec: minecraft::rules::Recommendation =
        serde_json::from_str(&rec_json).map_err(|e| e.to_string())?;

    
    let conn = state.db.conn()?;
    conn.execute(
        "INSERT OR REPLACE INTO recommendations \
         (id, category, severity, confidence, title, description, evidence, \
          expected_impact, risk_level, action_type, action_data, status) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, 'new')",
        rusqlite::params![
            rec.id, rec.category, rec.severity, rec.confidence,
            rec.title, rec.description, rec.evidence, rec.expected_impact,
            rec.risk_level, rec.action_type, rec.action_data,
        ],
    )
    .map_err(|e| format!("Failed to save recommendation: {}", e))?;
    Ok(())
}

// --- Java ---

#[tauri::command]
async fn detect_java() -> Result<Vec<platform::JavaInstallation>, String> {
    tokio::task::spawn_blocking(platform::detect_java_installations)
        .await
        .map_err(|e| e.to_string())
}

// --- Launch & Sessions ---

#[tauri::command]
fn launch_instance(
    instance_id: String,
    launcher: String,
    instance_path: String,
    state: tauri::State<'_, AppState>,
) -> launch::LaunchResult {
    let (saved_java_path, saved_jvm_args) = state.db.conn()
        .ok()
        .and_then(|conn| {
            conn.query_row(
                "SELECT java_path, jvm_args FROM launch_profiles WHERE instance_id = ?1 ORDER BY updated_at DESC LIMIT 1",
                rusqlite::params![instance_id],
                |row| Ok((row.get::<_, Option<String>>(0)?, row.get::<_, Option<String>>(1)?)),
            ).ok()
        })
        .unwrap_or((None, None));

    let profile = launch::LaunchProfile {
        instance_id: instance_id.clone(),
        launcher,
        instance_path,
        java_path: saved_java_path,
        jvm_args: saved_jvm_args,
    };

    let mut result = launch::launch_instance(&profile);

    if result.success {
        match sessions::create_session(&state.db, &instance_id, &result.method) {
            Ok(session) => {
                result.session_id = Some(session.id.clone());
                log::info!("Session created: {}", session.id);
                events::emit(&state.app_handle, &events::GamePilotEvent::GameLaunched {
                    instance_id,
                    session_id: session.id,
                    method: result.method.clone(),
                });
            }
            Err(e) => log::error!("Failed to create session: {}", e),
        }
    }

    result
}

#[tauri::command]
fn auto_detect_and_manage_session(
    state: tauri::State<'_, AppState>,
) -> Result<Option<serde_json::Value>, String> {
    let mut sys = sysinfo::System::new();
    sys.refresh_processes();

    let known_games: &[(&str, &str)] = &[
        ("java", "minecraft"),
        ("javaw", "minecraft"),
        ("LeagueClient", "league"),
        ("League of Legends", "league"),
        ("EscapeFromTarkov", "tarkov"),
        ("PathOfExile", "poe"),
        ("rs2client", "runescape"),
        ("runelite", "runescape"),
    ];

    let detected_game = sys.processes().values().find_map(|p| {
        let name = p.name().to_lowercase();
        known_games.iter().find_map(|(pattern, game_id)| {
            if name.contains(&pattern.to_lowercase()) {
                Some((game_id.to_string(), p.name().to_string()))
            } else {
                None
            }
        })
    });

    
    let conn = state.db.conn()?;

    let active_session: Option<String> = conn
        .query_row(
            "SELECT id FROM sessions WHERE status = 'active' LIMIT 1",
            [],
            |row| row.get(0),
        )
        .ok();

    match (active_session, detected_game) {
        (None, Some((game_id, process_name))) => {
            let session = sessions::create_session(
                &state.db,
                &format!("auto-{}", game_id),
                &format!("Auto-detected: {}", process_name),
            )
            .map_err(|e| format!("Session create failed: {}", e))?;

            events::emit(
                &state.app_handle,
                &events::GamePilotEvent::GameLaunched {
                    instance_id: format!("auto-{}", game_id),
                    session_id: session.id.clone(),
                    method: "auto-detected".to_string(),
                },
            );

            Ok(Some(serde_json::json!({
                "action": "session_started",
                "session_id": session.id,
                "game": game_id,
                "process": process_name,
            })))
        }
        (Some(session_id), None) => {
            let session = sessions::end_session(&state.db, &session_id)
                .map_err(|e| format!("Session end failed: {}", e))?;

            events::emit(
                &state.app_handle,
                &events::GamePilotEvent::GameExited {
                    instance_id: session.instance_id.clone(),
                    session_id: session.id.clone(),
                },
            );

            if let Ok(session_start) = chrono::DateTime::parse_from_rfc3339(&session.started_at) {
                let session_start_system = std::time::SystemTime::UNIX_EPOCH
                    + std::time::Duration::from_secs(session_start.timestamp() as u64);

                let conn_for_folders = state.db.conn().ok();
                let watch_folders_json: String = conn_for_folders
                    .and_then(|c| c.query_row(
                        "SELECT watch_folders FROM recording_config WHERE id = 'default'",
                        [], |row| row.get(0),
                    ).ok())
                    .unwrap_or_else(|| "[]".to_string());

                let folders: Vec<String> = serde_json::from_str::<Vec<serde_json::Value>>(&watch_folders_json)
                    .unwrap_or_default()
                    .iter()
                    .filter_map(|v| v.get("path").and_then(|p| p.as_str()).map(String::from))
                    .collect();

                let game_id_for_clips = session.instance_id.strip_prefix("auto-").unwrap_or(&session.instance_id).to_string();

                for folder in &folders {
                    let dir = std::path::Path::new(folder);
                    if !dir.exists() { continue; }
                    let entries = match std::fs::read_dir(dir) {
                        Ok(e) => e,
                        Err(_) => continue,
                    };
                    for entry in entries.flatten() {
                        let path = entry.path();
                        if !clipper::watcher::is_video_file(&path) { continue; }
                        let modified = entry.metadata()
                            .ok()
                            .and_then(|m| m.modified().ok());
                        if let Some(mod_time) = modified {
                            if mod_time >= session_start_system {
                                log::info!("Post-session processing: {}", path.display());
                                let video_str = path.to_string_lossy().to_string();
                                let gid = Some(game_id_for_clips.clone());
                                let sidecar_opt = SIDECAR_STATE.get().cloned();
                                let db_ref = &state.db;
                                if let Some(sidecar) = sidecar_opt {
                                    let body = serde_json::json!({
                                        "video_path": video_str,
                                        "game_id": gid,
                                        "signals": ["audio", "scene", "whisper"],
                                    });
                                    let rt_result = tauri::async_runtime::block_on(async {
                                        clipper::sidecar::sidecar_request(&sidecar, "POST", "/detect", Some(body)).await
                                    });
                                    if let Ok(detect_result) = rt_result {
                                        let cands = detect_result.get("candidates").and_then(|c| c.as_array()).cloned().unwrap_or_default();
                                        for c in &cands {
                                            let ts = c.get("timestamp_ms").and_then(|v| v.as_i64()).unwrap_or(0);
                                            let label = c.get("label").and_then(|v| v.as_str()).unwrap_or("unknown");
                                            let confidence = c.get("confidence").and_then(|v| v.as_f64());
                                            let clip = clipper::clips::Clip {
                                                id: uuid::Uuid::new_v4().to_string(),
                                                session_id: Some(session_id.clone()),
                                                game_id: gid.clone(),
                                                source_video: video_str.clone(),
                                                clip_path: None,
                                                edited_clip_path: None,
                                                start_time_ms: (ts - 3000).max(0),
                                                end_time_ms: ts + 5000,
                                                duration_ms: Some((ts + 5000) - (ts - 3000).max(0)),
                                                status: "detected".to_string(),
                                                composite_score: None,
                                                decima_confidence: confidence,
                                                thumbnail_path: None,
                                                title: Some(label.to_string()),
                                                transcript: None,
                                                transcript_segments: None,
                                                rationale: None,
                                                mood_scores: None,
                                                format_recommendation: None,
                                                collection_theme: None,
                                                created_at: chrono::Utc::now().to_rfc3339(),
                                                medal_event_count: None,
                                            };
                                            clipper::clips::create_clip(db_ref, &clip).ok();
                                        }
                                        log::info!("Post-session: found {} candidates in {}", cands.len(), video_str);
                                    }
                                }
                            }
                        }
                    }
                }
            }

            Ok(Some(serde_json::json!({
                "action": "session_ended",
                "session_id": session.id,
            })))
        }
        (Some(session_id), Some((game_id, _))) => Ok(Some(serde_json::json!({
            "action": "active",
            "session_id": session_id,
            "game": game_id,
        }))),
        (None, None) => Ok(None),
    }
}

#[tauri::command]
fn store_session_telemetry(
    session_id: String,
    cpu_avg: f64,
    ram_avg: f64,
    ram_peak: f64,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    
    sessions::store_session_telemetry(&state.db, &session_id, cpu_avg, ram_avg, ram_peak)
}

#[tauri::command]
async fn get_recommendations_for_path(
    instance_path: String,
    launcher: String,
    state: tauri::State<'_, AppState>,
) -> Result<Vec<minecraft::rules::Recommendation>, String> {
    let path_clone = instance_path.clone();
    let recs = tokio::task::spawn_blocking(move || {
        let instance = minecraft::instance::parse_instance(
            std::path::Path::new(&path_clone),
            &launcher,
        );
        let hw = hardware::collect_hardware_info();
        let mod_analysis = instance
            .mods_path
            .as_ref()
            .map(|p| minecraft::mods::analyze_mods(p, instance.loader_type.as_deref()));
        minecraft::rules::generate_recommendations(&hw, &instance, mod_analysis.as_ref())
    })
    .await
    .map_err(|e| e.to_string())?;

    let instance_id = compute_instance_id(&instance_path);

    let mut ignored_titles: Vec<String> = Vec::new();
    {
        let conn = state.db.conn()?;
        if let Ok(mut stmt) = conn.prepare("SELECT pattern FROM ignore_rules WHERE rule_type = 'recommendation'") {
            if let Ok(rows) = stmt.query_map([], |r| r.get::<_, String>(0)) {
                ignored_titles = rows.flatten().map(|s| s.to_lowercase()).collect();
            }
        }
        for rec in &recs {
            conn.execute(
                "INSERT OR IGNORE INTO recommendations \
                 (id, instance_id, category, severity, confidence, title, description, evidence, \
                  expected_impact, risk_level, action_type, action_data, status) \
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, 'new')",
                rusqlite::params![
                    rec.id, instance_id, rec.category, rec.severity, rec.confidence,
                    rec.title, rec.description, rec.evidence, rec.expected_impact,
                    rec.risk_level, rec.action_type, rec.action_data,
                ],
            ).ok();
        }
    }

    let filtered = recs
        .into_iter()
        .filter(|r| !ignored_titles.iter().any(|pat| r.title.to_lowercase().contains(pat)))
        .collect();
    Ok(filtered)
}

#[tauri::command]
fn get_recommendation_statuses(
    instance_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<std::collections::HashMap<String, String>, String> {
    
    let conn = state.db.conn()?;
    let mut stmt = conn.prepare(
        "SELECT id, status FROM recommendations WHERE instance_id = ?1 AND status != 'new'"
    ).map_err(|e| format!("DB error: {}", e))?;
    let mut map = std::collections::HashMap::new();
    let rows = stmt.query_map(rusqlite::params![instance_id], |row| {
        Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
    }).map_err(|e| format!("Query error: {}", e))?;
    for row in rows.flatten() {
        map.insert(row.0, row.1);
    }
    Ok(map)
}

#[tauri::command]
fn end_session(
    session_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<sessions::Session, String> {
    
    sessions::end_session(&state.db, &session_id)
}

#[tauri::command]
fn get_sessions(
    instance_id: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<Vec<sessions::Session>, String> {
    
    sessions::list_sessions(&state.db, instance_id.as_deref())
}

#[tauri::command]
fn get_session_report(
    session_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<sessions::SessionReport, String> {
    
    sessions::generate_report(&state.db, &session_id)
}

// --- Mod Metadata ---

#[tauri::command]
fn get_mod_metadata_version() -> String {
    minecraft::mods::get_metadata_version()
}

// --- Mod Store (Modrinth) ---

#[tauri::command]
async fn search_modrinth_mods(
    query: String,
    mc_version: Option<String>,
    loader: Option<String>,
    limit: Option<u32>,
) -> Result<Vec<minecraft::modstore::ModSearchResult>, String> {
    minecraft::modstore::search_mods(
        &query,
        mc_version.as_deref(),
        loader.as_deref(),
        limit.unwrap_or(20),
    )
    .await
}

#[tauri::command]
async fn get_modrinth_mod_versions(
    project_id: String,
    mc_version: Option<String>,
    loader: Option<String>,
) -> Result<Vec<minecraft::modstore::ModVersion>, String> {
    minecraft::modstore::get_mod_versions(
        &project_id,
        mc_version.as_deref(),
        loader.as_deref(),
    )
    .await
}

#[tauri::command]
async fn install_modrinth_mod(
    download_url: String,
    filename: String,
    mods_dir: String,
    state: tauri::State<'_, AppState>,
) -> Result<minecraft::modstore::InstallResult, String> {
    let app_handle = {
        
        state.app_handle.clone()
    };

    let result = minecraft::modstore::install_mod(
        &download_url,
        &filename,
        std::path::Path::new(&mods_dir),
    )
    .await?;

    if result.success {
        let instance_path = std::path::Path::new(&mods_dir)
            .parent()
            .unwrap_or(std::path::Path::new(""))
            .to_string_lossy();
        let instance_id = compute_instance_id(&instance_path);
        let mod_name = std::path::Path::new(&filename)
            .file_stem()
            .unwrap_or_default()
            .to_string_lossy()
            .to_string();

        events::emit(&app_handle, &events::GamePilotEvent::ModInstalled {
            instance_id,
            mod_name,
            filename: filename.clone(),
        });
    }

    Ok(result)
}

#[tauri::command]
async fn remove_mod(mods_dir: String, filename: String) -> Result<String, String> {
    tokio::task::spawn_blocking(move || {
        minecraft::modstore::remove_mod(std::path::Path::new(&mods_dir), &filename)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn enable_mod(mods_dir: String, filename: String) -> Result<String, String> {
    tokio::task::spawn_blocking(move || {
        minecraft::modstore::enable_mod(std::path::Path::new(&mods_dir), &filename)
    })
    .await
    .map_err(|e| e.to_string())?
}

// --- JVM Settings ---

#[tauri::command]
fn apply_jvm_settings(
    instance_path: String,
    xmx_mb: Option<u32>,
    xms_mb: Option<u32>,
    jvm_args: Option<String>,
    java_path: Option<String>,
    recommendation_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<recommendations::RollbackPoint, String> {
    let path = std::path::Path::new(&instance_path);

    let (cfg_path, format) = if path.join("instance.cfg").exists() {
        (path.join("instance.cfg"), "prism")
    } else if path.join("minecraftinstance.json").exists() {
        (path.join("minecraftinstance.json"), "curseforge")
    } else if path.join("instance.json").exists() {
        (path.join("instance.json"), "atlauncher")
    } else if path.join("profile.json").exists() {
        (path.join("profile.json"), "modrinth")
    } else {
        return Err("No recognized launcher config found. Supported: Prism/MultiMC (instance.cfg), CurseForge (minecraftinstance.json), ATLauncher (instance.json), Modrinth (profile.json)".to_string());
    };

    
    let rp = recommendations::backup_file(&cfg_path, &recommendation_id)?;
    recommendations::save_rollback_point(&state.db, &rp)?;

    let content = std::fs::read_to_string(&cfg_path)
        .map_err(|e| format!("Failed to read config: {}", e))?;

    let mut changes: Vec<(String, Option<String>, String)> = Vec::new();

    match format {
        "prism" => {
            let mut lines: Vec<String> = content.lines().map(|l| l.to_string()).collect();
            let read_val = |lines: &[String], key: &str| -> Option<String> {
                let prefix = format!("{}=", key);
                lines.iter().find_map(|l| {
                    if l.starts_with(&prefix) { Some(l[prefix.len()..].to_string()) } else { None }
                })
            };
            if let Some(xmx) = xmx_mb {
                changes.push(("MaxMemAlloc".into(), read_val(&lines, "MaxMemAlloc"), xmx.to_string()));
                upsert_cfg_value(&mut lines, "MaxMemAlloc", &xmx.to_string());
            }
            if let Some(xms) = xms_mb {
                changes.push(("MinMemAlloc".into(), read_val(&lines, "MinMemAlloc"), xms.to_string()));
                upsert_cfg_value(&mut lines, "MinMemAlloc", &xms.to_string());
            }
            if let Some(ref args) = jvm_args {
                changes.push(("JvmArgs".into(), read_val(&lines, "JvmArgs"), args.clone()));
                upsert_cfg_value(&mut lines, "JvmArgs", args);
            }
            if let Some(ref java) = java_path {
                changes.push(("JavaPath".into(), read_val(&lines, "JavaPath"), java.clone()));
                upsert_cfg_value(&mut lines, "JavaPath", java);
            }
            std::fs::write(&cfg_path, lines.join("\n") + "\n")
                .map_err(|e| format!("Failed to write config: {}", e))?;
        }
        "curseforge" => {
            let mut json: serde_json::Value = serde_json::from_str(&content)
                .map_err(|e| format!("Failed to parse CurseForge config: {}", e))?;
            if let Some(xmx) = xmx_mb {
                let old = json.get("allocatedMemory").and_then(|v| v.as_u64()).map(|v| v.to_string());
                json["allocatedMemory"] = serde_json::json!(xmx);
                changes.push(("allocatedMemory".into(), old, xmx.to_string()));
            }
            if let Some(ref args) = jvm_args {
                let old = json.get("javaArgsOverride").and_then(|v| v.as_str()).map(String::from);
                json["javaArgsOverride"] = serde_json::json!(args);
                json["isCustomJavaArgs"] = serde_json::json!(true);
                changes.push(("javaArgsOverride".into(), old, args.clone()));
            }
            if let Some(ref java) = java_path {
                let old = json.get("javaPath").and_then(|v| v.as_str()).map(String::from);
                json["javaPath"] = serde_json::json!(java);
                json["isCustomJavaPath"] = serde_json::json!(true);
                changes.push(("javaPath".into(), old, java.clone()));
            }
            let output = serde_json::to_string_pretty(&json)
                .map_err(|e| format!("Failed to serialize config: {}", e))?;
            std::fs::write(&cfg_path, output)
                .map_err(|e| format!("Failed to write config: {}", e))?;
        }
        "atlauncher" | "modrinth" => {
            let mut json: serde_json::Value = serde_json::from_str(&content)
                .map_err(|e| format!("Failed to parse config: {}", e))?;
            if let Some(xmx) = xmx_mb {
                let old = json.get("memory").or(json.get("maximumMemory"))
                    .and_then(|v| v.as_u64()).map(|v| v.to_string());
                json["maximumMemory"] = serde_json::json!(xmx);
                changes.push(("maximumMemory".into(), old, xmx.to_string()));
            }
            if let Some(ref args) = jvm_args {
                let old = json.get("javaArguments").or(json.get("extraArguments"))
                    .and_then(|v| v.as_str()).map(String::from);
                json["javaArguments"] = serde_json::json!(args);
                changes.push(("javaArguments".into(), old, args.clone()));
            }
            let output = serde_json::to_string_pretty(&json)
                .map_err(|e| format!("Failed to serialize config: {}", e))?;
            std::fs::write(&cfg_path, output)
                .map_err(|e| format!("Failed to write config: {}", e))?;
        }
        _ => return Err("Unsupported launcher format".to_string()),
    }

    let instance_id = compute_instance_id(&instance_path);
    let conn = state.db.conn()?;
    for (key, old, new_val) in &changes {
        conn.execute(
            "INSERT INTO optimization_actions (id, recommendation_id, instance_id, action_type, description, file_path, old_value, new_value) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
            rusqlite::params![
                uuid::Uuid::new_v4().to_string(),
                recommendation_id,
                instance_id,
                "jvm_settings",
                format!("Set {} to {}", key, new_val),
                cfg_path.to_string_lossy().to_string(),
                old.as_deref(),
                new_val,
            ],
        ).ok();
    }

    Ok(rp)
}

fn compute_instance_id(instance_path: &str) -> String {
    use sha2::Digest;
    let mut hasher = sha2::Sha256::new();
    hasher.update(instance_path.as_bytes());
    let hash = hasher.finalize();
    format!("inst-{}", hex::encode(&hash[..12]))
}

fn upsert_cfg_value(lines: &mut Vec<String>, key: &str, value: &str) {
    let prefix = format!("{}=", key);
    if let Some(line) = lines.iter_mut().find(|l| l.starts_with(&prefix)) {
        *line = format!("{}{}", prefix, value);
    } else {
        lines.push(format!("{}{}", prefix, value));
    }
}

// --- Backup / Rollback ---

#[tauri::command]
fn backup_file(
    file_path: String,
    recommendation_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<recommendations::RollbackPoint, String> {
    let rp = recommendations::backup_file(
        std::path::Path::new(&file_path),
        &recommendation_id,
    )?;
    
    recommendations::save_rollback_point(&state.db, &rp)?;
    Ok(rp)
}

#[tauri::command]
fn rollback_file(
    rollback_point_json: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    let rp: recommendations::RollbackPoint =
        serde_json::from_str(&rollback_point_json).map_err(|e| e.to_string())?;
    recommendations::rollback_file(&rp)?;

    {
        let conn = state.db.conn()?;
        conn.execute(
            "UPDATE optimization_actions SET status = 'rolled_back', rolled_back_at = datetime('now') \
             WHERE file_path = ?1 AND status = 'applied'",
            rusqlite::params![rp.file_path],
        ).ok();

        events::emit(&state.app_handle, &events::GamePilotEvent::OptimizationRolledBack {
            recommendation_id: rp.recommendation_id.clone(),
            file_path: rp.file_path.clone(),
        });
    }
    Ok(())
}

// --- Instance Persistence ---

#[tauri::command]
fn delete_instance(
    instance_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    
    let conn = state.db.conn()?;
    conn.execute(
        "DELETE FROM game_instances WHERE id = ?1",
        rusqlite::params![instance_id],
    )
    .map_err(|e| format!("Failed to delete instance: {}", e))?;

    events::emit(&state.app_handle, &events::GamePilotEvent::InstanceRemoved {
        instance_id,
    });

    Ok(())
}

#[tauri::command]
fn save_instance(
    instance_json: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    let instance: minecraft::instance::MinecraftInstance =
        serde_json::from_str(&instance_json).map_err(|e| e.to_string())?;

    
    let conn = state.db.conn()?;
    conn.execute(
        "INSERT OR REPLACE INTO game_instances \
         (id, game_type, name, path, launcher, minecraft_version, loader_type, loader_version, \
          java_path, jvm_args, xmx_mb, xms_mb, mod_count, updated_at) \
         VALUES (?1, 'minecraft', ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, datetime('now'))",
        rusqlite::params![
            instance.id,
            instance.name,
            instance.path.to_string_lossy(),
            instance.launcher,
            instance.minecraft_version,
            instance.loader_type,
            instance.loader_version,
            instance.java_path,
            instance.jvm_args,
            instance.xmx_mb,
            instance.xms_mb,
            instance.mod_count as i64,
        ],
    )
    .map_err(|e| format!("Failed to save instance: {}", e))?;

    events::emit(&state.app_handle, &events::GamePilotEvent::InstanceAdded {
        instance_id: instance.id,
        name: instance.name,
    });

    Ok(())
}

#[tauri::command]
fn get_saved_instances(
    state: tauri::State<'_, AppState>,
) -> Result<Vec<serde_json::Value>, String> {
    
    let conn = state.db.conn()?;
    let mut stmt = conn
        .prepare(
            "SELECT id, name, path, launcher, minecraft_version, loader_type, loader_version, \
             mod_count, last_played_at FROM game_instances ORDER BY updated_at DESC",
        )
        .map_err(|e| format!("DB error: {}", e))?;

    let instances = stmt.query_map([], |row| {
        Ok(serde_json::json!({
            "id": row.get::<_, String>(0)?,
            "name": row.get::<_, String>(1)?,
            "path": row.get::<_, String>(2)?,
            "launcher": row.get::<_, Option<String>>(3)?,
            "minecraft_version": row.get::<_, Option<String>>(4)?,
            "loader_type": row.get::<_, Option<String>>(5)?,
            "loader_version": row.get::<_, Option<String>>(6)?,
            "mod_count": row.get::<_, Option<i64>>(7)?,
            "last_played_at": row.get::<_, Option<String>>(8)?,
        }))
    })
    .map_err(|e| format!("DB query error: {}", e))?
    .filter_map(|r| r.ok())
    .collect();

    Ok(instances)
}

// --- Ignore Rules ---

#[tauri::command]
fn add_ignore_rule(
    rule_type: String,
    pattern: String,
    reason: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    
    let conn = state.db.conn()?;
    conn.execute(
        "INSERT INTO ignore_rules (id, rule_type, pattern, reason) VALUES (?1, ?2, ?3, ?4)",
        rusqlite::params![uuid::Uuid::new_v4().to_string(), rule_type, pattern, reason],
    )
    .map_err(|e| format!("Failed to add ignore rule: {}", e))?;
    Ok(())
}

#[tauri::command]
fn get_ignore_rules(
    state: tauri::State<'_, AppState>,
) -> Result<Vec<serde_json::Value>, String> {
    
    let conn = state.db.conn()?;
    let mut stmt = conn
        .prepare("SELECT id, rule_type, pattern, reason, created_at FROM ignore_rules ORDER BY created_at DESC")
        .map_err(|e| format!("DB error: {}", e))?;

    let rules = stmt.query_map([], |row| {
        Ok(serde_json::json!({
            "id": row.get::<_, String>(0)?,
            "rule_type": row.get::<_, String>(1)?,
            "pattern": row.get::<_, String>(2)?,
            "reason": row.get::<_, Option<String>>(3)?,
            "created_at": row.get::<_, String>(4)?,
        }))
    })
    .map_err(|e| format!("DB query error: {}", e))?
    .filter_map(|r| r.ok())
    .collect();

    Ok(rules)
}

#[tauri::command]
fn remove_ignore_rule(
    rule_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    
    let conn = state.db.conn()?;
    conn.execute("DELETE FROM ignore_rules WHERE id = ?1", rusqlite::params![rule_id])
        .map_err(|e| format!("Failed to remove ignore rule: {}", e))?;
    Ok(())
}

// --- Telemetry ---

#[tauri::command]
async fn tail_game_log(
    instance_path: String,
    from_pos: u64,
) -> Result<(Vec<telemetry::LogEvent>, u64), String> {
    tokio::task::spawn_blocking(move || {
        let log_path = telemetry::find_log_path(std::path::Path::new(&instance_path));
        match log_path {
            Some(p) => Ok(telemetry::tail_minecraft_log(&p, from_pos)),
            None => Ok((Vec::new(), 0)),
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
fn store_telemetry_summary(
    session_id: String,
    cpu_avg: f64,
    ram_avg: f64,
    ram_peak: f64,
    hog_count: i32,
    fps_avg: Option<f32>,
    fps_low_1pct: Option<f32>,
    tps_avg: Option<f32>,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    
    telemetry::store_summary(
        &state.db, &session_id, cpu_avg, ram_avg, ram_peak, hog_count,
        fps_avg, fps_low_1pct, tps_avg,
    )
}

#[tauri::command]
fn store_fps_observation(
    session_id: String,
    fps_avg: Option<f32>,
    fps_low: Option<f32>,
    tps_avg: Option<f32>,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    
    telemetry::store_summary(
        &state.db, &session_id, 0.0, 0.0, 0.0, 0,
        fps_avg, fps_low, tps_avg,
    )
}

#[tauri::command]
fn get_telemetry_summaries(
    session_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<Vec<telemetry::TelemetrySummary>, String> {
    
    telemetry::get_summaries(&state.db, &session_id)
}

// --- Optimization History ---

#[tauri::command]
fn get_optimization_history(
    instance_id: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<Vec<serde_json::Value>, String> {
    
    let conn = state.db.conn()?;
    let (query, params): (&str, Vec<Box<dyn rusqlite::types::ToSql>>) = match &instance_id {
        Some(id) => (
            "SELECT id, recommendation_id, instance_id, action_type, description, file_path, old_value, new_value, status, applied_at, rolled_back_at \
             FROM optimization_actions WHERE instance_id = ?1 ORDER BY applied_at DESC LIMIT 100",
            vec![Box::new(id.clone()) as Box<dyn rusqlite::types::ToSql>],
        ),
        None => (
            "SELECT id, recommendation_id, instance_id, action_type, description, file_path, old_value, new_value, status, applied_at, rolled_back_at \
             FROM optimization_actions ORDER BY applied_at DESC LIMIT 100",
            vec![],
        ),
    };

    let mut stmt = conn.prepare(query).map_err(|e| format!("DB error: {}", e))?;
    let rows = stmt.query_map(rusqlite::params_from_iter(params.iter()), |row| {
        Ok(serde_json::json!({
            "id": row.get::<_, String>(0)?,
            "recommendation_id": row.get::<_, Option<String>>(1)?,
            "instance_id": row.get::<_, Option<String>>(2)?,
            "action_type": row.get::<_, String>(3)?,
            "description": row.get::<_, String>(4)?,
            "file_path": row.get::<_, Option<String>>(5)?,
            "old_value": row.get::<_, Option<String>>(6)?,
            "new_value": row.get::<_, Option<String>>(7)?,
            "status": row.get::<_, String>(8)?,
            "applied_at": row.get::<_, String>(9)?,
            "rolled_back_at": row.get::<_, Option<String>>(10)?,
        }))
    })
    .map_err(|e| format!("Query error: {}", e))?
    .filter_map(|r| r.ok())
    .collect();

    Ok(rows)
}

// --- Recommendation Outcomes ---

#[tauri::command]
fn evaluate_recommendation_outcomes(
    session_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<Vec<serde_json::Value>, String> {
    
    let conn = state.db.conn()?;

    let session = sessions::get_session(&state.db, &session_id)?;

    let prev_session: Option<sessions::Session> = conn
        .query_row(
            "SELECT id, instance_id, started_at, ended_at, duration_secs, launch_method, \
             cpu_avg_percent, ram_avg_mb, ram_peak_mb, status, notes \
             FROM sessions WHERE instance_id = ?1 AND id != ?2 AND status = 'completed' \
             ORDER BY started_at DESC LIMIT 1",
            rusqlite::params![session.instance_id, session_id],
            |row| {
                Ok(sessions::Session {
                    id: row.get(0)?,
                    instance_id: row.get(1)?,
                    started_at: row.get(2)?,
                    ended_at: row.get(3)?,
                    duration_secs: row.get(4)?,
                    launch_method: row.get(5)?,
                    cpu_avg_percent: row.get(6)?,
                    ram_avg_mb: row.get(7)?,
                    ram_peak_mb: row.get(8)?,
                    status: row.get(9)?,
                    notes: row.get(10)?,
                })
            },
        )
        .ok();

    let prev = match prev_session {
        Some(p) => p,
        None => return Ok(vec![]),
    };

    let mut stmt = conn
        .prepare(
            "SELECT id, title, category FROM recommendations \
             WHERE instance_id = ?1 AND status = 'applied'",
        )
        .map_err(|e| format!("DB error: {}", e))?;

    let applied_recs: Vec<(String, String, String)> = stmt
        .query_map(rusqlite::params![session.instance_id], |row| {
            Ok((row.get(0)?, row.get(1)?, row.get(2)?))
        })
        .map_err(|e| format!("Query error: {}", e))?
        .filter_map(|r| r.ok())
        .collect();

    if applied_recs.is_empty() {
        return Ok(vec![]);
    }

    let metrics: Vec<(&str, Option<f64>, Option<f64>)> = vec![
        ("cpu_avg_percent", prev.cpu_avg_percent, session.cpu_avg_percent),
        ("ram_avg_mb", prev.ram_avg_mb, session.ram_avg_mb),
        ("ram_peak_mb", prev.ram_peak_mb, session.ram_peak_mb),
    ];

    let mut outcomes = Vec::new();

    for (rec_id, _title, _category) in &applied_recs {
        for (metric_name, before, after) in &metrics {
            let (val_before, val_after) = match (before, after) {
                (Some(b), Some(a)) => (*b, *a),
                _ => continue,
            };

            // Lower is better for all three metrics
            let improvement_pct = if val_before > 0.0 {
                ((val_before - val_after) / val_before) * 100.0
            } else {
                0.0
            };

            let outcome = if improvement_pct > 5.0 {
                "positive"
            } else if improvement_pct < -5.0 {
                "negative"
            } else {
                "neutral"
            };

            let outcome_id = uuid::Uuid::new_v4().to_string();
            conn.execute(
                "INSERT OR IGNORE INTO recommendation_outcomes \
                 (id, recommendation_id, session_before_id, session_after_id, \
                  metric_name, value_before, value_after, improvement_percent, outcome) \
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
                rusqlite::params![
                    outcome_id,
                    rec_id,
                    prev.id,
                    session.id,
                    metric_name,
                    val_before,
                    val_after,
                    improvement_pct,
                    outcome,
                ],
            )
            .ok();

            outcomes.push(serde_json::json!({
                "id": outcome_id,
                "recommendation_id": rec_id,
                "metric_name": metric_name,
                "value_before": val_before,
                "value_after": val_after,
                "improvement_percent": improvement_pct,
                "outcome": outcome,
            }));
        }
    }

    Ok(outcomes)
}

#[tauri::command]
fn get_recommendation_outcomes(
    instance_id: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<Vec<serde_json::Value>, String> {
    
    let conn = state.db.conn()?;

    let (query, params): (&str, Vec<Box<dyn rusqlite::types::ToSql>>) = match &instance_id {
        Some(id) => (
            "SELECT ro.recommendation_id, ro.metric_name, ro.improvement_percent, ro.outcome, \
             r.title, r.category \
             FROM recommendation_outcomes ro \
             JOIN recommendations r ON r.id = ro.recommendation_id \
             WHERE r.instance_id = ?1 \
             ORDER BY ro.recorded_at DESC",
            vec![Box::new(id.clone()) as Box<dyn rusqlite::types::ToSql>],
        ),
        None => (
            "SELECT ro.recommendation_id, ro.metric_name, ro.improvement_percent, ro.outcome, \
             r.title, r.category \
             FROM recommendation_outcomes ro \
             JOIN recommendations r ON r.id = ro.recommendation_id \
             ORDER BY ro.recorded_at DESC",
            vec![],
        ),
    };

    let mut stmt = conn.prepare(query).map_err(|e| format!("DB error: {}", e))?;
    let rows = stmt
        .query_map(rusqlite::params_from_iter(params.iter()), |row| {
            Ok(serde_json::json!({
                "recommendation_id": row.get::<_, String>(0)?,
                "metric_name": row.get::<_, String>(1)?,
                "improvement_percent": row.get::<_, Option<f64>>(2)?,
                "outcome": row.get::<_, String>(3)?,
                "title": row.get::<_, String>(4)?,
                "category": row.get::<_, String>(5)?,
            }))
        })
        .map_err(|e| format!("Query error: {}", e))?
        .filter_map(|r| r.ok())
        .collect();

    Ok(rows)
}

// --- Data Export ---

#[tauri::command]
fn export_user_data(
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    
    let conn = state.db.conn()?;

    let query_json_array = |sql: &str| -> Vec<serde_json::Value> {
        let mut stmt = match conn.prepare(sql) {
            Ok(s) => s,
            Err(_) => return vec![],
        };
        let col_count = stmt.column_count();
        let col_names: Vec<String> = (0..col_count)
            .map(|i| stmt.column_name(i).unwrap_or("").to_string())
            .collect();
        let result = stmt.query_map([], |row| {
            let mut map = serde_json::Map::new();
            for (i, name) in col_names.iter().enumerate() {
                let val: rusqlite::Result<Option<String>> = row.get(i);
                map.insert(
                    name.clone(),
                    match val {
                        Ok(Some(s)) => serde_json::Value::String(s),
                        _ => serde_json::Value::Null,
                    },
                );
            }
            Ok(serde_json::Value::Object(map))
        });
        match result {
            Ok(rows) => rows.filter_map(|r| r.ok()).collect(),
            Err(_) => vec![],
        }
    };

    Ok(serde_json::json!({
        "exported_at": chrono::Utc::now().to_rfc3339(),
        "version": env!("CARGO_PKG_VERSION"),
        "instances": query_json_array("SELECT * FROM game_instances"),
        "sessions": query_json_array("SELECT * FROM sessions"),
        "recommendations": query_json_array("SELECT * FROM recommendations"),
        "optimization_actions": query_json_array("SELECT * FROM optimization_actions"),
        "preferences": query_json_array("SELECT * FROM user_preferences"),
    }))
}

// --- Launch Profiles ---

#[tauri::command]
fn save_launch_profile(
    instance_id: String,
    name: String,
    java_path: Option<String>,
    jvm_args: Option<String>,
    xmx_mb: Option<i64>,
    xms_mb: Option<i64>,
    pre_launch_actions: Option<String>,
    auto_apply: Option<bool>,
    state: tauri::State<'_, AppState>,
) -> Result<String, String> {
    
    let conn = state.db.conn()?;

    let existing_id: Option<String> = conn
        .query_row(
            "SELECT id FROM launch_profiles WHERE instance_id = ?1 AND name = ?2",
            rusqlite::params![instance_id, name],
            |row| row.get(0),
        )
        .ok();

    let profile_id = existing_id.unwrap_or_else(|| uuid::Uuid::new_v4().to_string());
    let auto_apply_int: i64 = if auto_apply.unwrap_or(false) { 1 } else { 0 };

    conn.execute(
        "INSERT OR REPLACE INTO launch_profiles (id, instance_id, name, java_path, jvm_args, xmx_mb, xms_mb, pre_launch_actions, auto_apply, updated_at) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, datetime('now'))",
        rusqlite::params![profile_id, instance_id, name, java_path, jvm_args, xmx_mb, xms_mb, pre_launch_actions, auto_apply_int],
    ).map_err(|e| format!("Failed to save launch profile: {}", e))?;

    Ok(profile_id)
}

#[tauri::command]
fn get_launch_profile(
    instance_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<Option<serde_json::Value>, String> {
    
    let conn = state.db.conn()?;

    let result = conn.query_row(
        "SELECT id, instance_id, name, java_path, jvm_args, xmx_mb, xms_mb, pre_launch_actions, auto_apply, created_at, updated_at \
         FROM launch_profiles WHERE instance_id = ?1 ORDER BY updated_at DESC LIMIT 1",
        rusqlite::params![instance_id],
        |row| {
            Ok(serde_json::json!({
                "id": row.get::<_, String>(0)?,
                "instance_id": row.get::<_, String>(1)?,
                "name": row.get::<_, String>(2)?,
                "java_path": row.get::<_, Option<String>>(3)?,
                "jvm_args": row.get::<_, Option<String>>(4)?,
                "xmx_mb": row.get::<_, Option<i64>>(5)?,
                "xms_mb": row.get::<_, Option<i64>>(6)?,
                "pre_launch_actions": row.get::<_, Option<String>>(7)?,
                "auto_apply": row.get::<_, i64>(8)? != 0,
                "created_at": row.get::<_, String>(9)?,
                "updated_at": row.get::<_, String>(10)?,
            }))
        },
    );

    match result {
        Ok(profile) => Ok(Some(profile)),
        Err(rusqlite::Error::QueryReturnedNoRows) => Ok(None),
        Err(e) => Err(format!("Failed to get launch profile: {}", e)),
    }
}

#[tauri::command]
fn delete_launch_profile(
    profile_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    
    let conn = state.db.conn()?;
    conn.execute(
        "DELETE FROM launch_profiles WHERE id = ?1",
        rusqlite::params![profile_id],
    ).map_err(|e| format!("Failed to delete launch profile: {}", e))?;
    Ok(())
}

// --- Process Observations ---

#[tauri::command]
fn record_process_observation(
    session_id: String,
    processes_json: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    let processes: Vec<serde_json::Value> =
        serde_json::from_str(&processes_json).map_err(|e| e.to_string())?;

    
    let conn = state.db.conn()?;

    for p in &processes {
        let cpu = p.get("cpu_percent").and_then(|v| v.as_f64()).unwrap_or(0.0);
        let ram = p.get("ram_mb").and_then(|v| v.as_f64()).unwrap_or(0.0);
        let is_hog = cpu > 15.0 || ram > 500.0;
        if !is_hog {
            continue;
        }
        conn.execute(
            "INSERT INTO process_observations (id, session_id, name, pid, cpu_percent, ram_mb, category, is_resource_hog) \
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, 1)",
            rusqlite::params![
                uuid::Uuid::new_v4().to_string(),
                session_id,
                p.get("name").and_then(|v| v.as_str()).unwrap_or("unknown"),
                p.get("pid").and_then(|v| v.as_u64()).unwrap_or(0) as i64,
                cpu,
                ram,
                p.get("category").and_then(|v| v.as_str()).unwrap_or("unknown"),
            ],
        ).ok();
    }

    Ok(())
}

// --- Data Management ---

#[tauri::command]
fn delete_all_data(
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    
    let conn = state.db.conn()?;
    conn.execute_batch(
        "DELETE FROM recommendation_outcomes; \
         DELETE FROM optimization_actions; \
         DELETE FROM telemetry_summaries; \
         DELETE FROM process_observations; \
         DELETE FROM rollback_points; \
         DELETE FROM recommendations; \
         DELETE FROM launch_profiles; \
         DELETE FROM hardware_snapshots; \
         DELETE FROM sessions; \
         DELETE FROM game_instances; \
         DELETE FROM ignore_rules; \
         DELETE FROM user_preferences;"
    )
    .map_err(|e| format!("Failed to delete data: {}", e))?;
    Ok(())
}

#[tauri::command]
fn get_preference(
    key: String,
    state: tauri::State<'_, AppState>,
) -> Option<String> {
    let conn = state.db.conn().ok()?;
    conn.query_row(
        "SELECT value FROM user_preferences WHERE key = ?1",
        rusqlite::params![key],
        |row| row.get(0),
    )
    .ok()
}

#[tauri::command]
fn set_preference(
    key: String,
    value: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    
    let conn = state.db.conn()?;
    conn.execute(
        "INSERT OR REPLACE INTO user_preferences (key, value, updated_at) VALUES (?1, ?2, datetime('now'))",
        rusqlite::params![key, value],
    )
    .map_err(|e| format!("Failed to set preference: {}", e))?;
    Ok(())
}

#[tauri::command]
fn preview_config_change(
    instance_path: String,
    filename: String,
    key: String,
    new_value: String,
) -> Result<serde_json::Value, String> {
    let resolved = recommendations::resolve_config_path(
        std::path::Path::new(&instance_path),
        &filename,
    );
    let content = std::fs::read_to_string(&resolved)
        .map_err(|e| format!("Cannot read file: {}", e))?;

    let mut before_lines = Vec::new();
    let mut after_lines = Vec::new();
    let mut old_value_line: Option<String> = None;

    for line in content.lines() {
        let trimmed = line.trim();
        before_lines.push(line.to_string());

        if let Some((k, _)) = trimmed.split_once('=').or_else(|| trimmed.split_once(':')) {
            if k.trim() == key {
                old_value_line = Some(line.to_string());
                let sep = if trimmed.contains('=') { "=" } else { ":" };
                after_lines.push(format!("{}{}{}", key, sep, new_value));
                continue;
            }
        }
        after_lines.push(line.to_string());
    }

    Ok(serde_json::json!({
        "file": filename,
        "before": before_lines.join("\n"),
        "after": after_lines.join("\n"),
        "key": key,
        "old_value": old_value_line.unwrap_or_default(),
        "new_value": new_value,
    }))
}

#[tauri::command]
fn apply_config_change(
    file_path: String,
    key: String,
    new_value: String,
    recommendation_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<recommendations::RollbackPoint, String> {
    
    let rp = recommendations::apply_config_change(
        std::path::Path::new(&file_path),
        &key,
        &new_value,
        &recommendation_id,
        &state.db,
    )?;

    events::emit(&state.app_handle, &events::GamePilotEvent::OptimizationApplied {
        recommendation_id,
        file_path,
    });

    Ok(rp)
}

#[tauri::command]
fn apply_config_change_auto(
    instance_path: String,
    filename: String,
    key: String,
    new_value: String,
    recommendation_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<recommendations::RollbackPoint, String> {
    let resolved = recommendations::resolve_config_path(
        std::path::Path::new(&instance_path),
        &filename,
    );

    let old_value = std::fs::read_to_string(&resolved)
        .ok()
        .and_then(|content| {
            content.lines().find_map(|line| {
                let trimmed = line.trim();
                if let Some((k, v)) = trimmed.split_once('=').or_else(|| trimmed.split_once(':')) {
                    if k.trim() == key { Some(v.trim().to_string()) } else { None }
                } else {
                    None
                }
            })
        });

    
    let rp = recommendations::apply_config_change(&resolved, &key, &new_value, &recommendation_id, &state.db)?;

    let instance_id = compute_instance_id(&instance_path);
    let conn = state.db.conn()?;
    conn.execute(
        "INSERT INTO optimization_actions (id, recommendation_id, instance_id, action_type, description, file_path, old_value, new_value) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8)",
        rusqlite::params![
            uuid::Uuid::new_v4().to_string(),
            recommendation_id,
            instance_id,
            "config_change",
            format!("Changed {} from {} to {}", key, old_value.as_deref().unwrap_or("(unset)"), new_value),
            resolved.to_string_lossy().to_string(),
            old_value,
            new_value,
        ],
    ).ok();

    let file_path_str = resolved.to_string_lossy().to_string();
    events::emit(&state.app_handle, &events::GamePilotEvent::OptimizationApplied {
        recommendation_id,
        file_path: file_path_str,
    });

    Ok(rp)
}

// --- Sharing ---

#[tauri::command]
async fn export_optimization_profile(
    instance_path: String,
    launcher: String,
) -> Result<String, String> {
    let path_clone = instance_path.clone();
    let launcher_clone = launcher.clone();
    tokio::task::spawn_blocking(move || {
        let instance = minecraft::instance::parse_instance(
            std::path::Path::new(&path_clone),
            &launcher_clone,
        );
        let hw = hardware::collect_hardware_info();
        let mod_analysis = instance
            .mods_path
            .as_ref()
            .map(|p| minecraft::mods::analyze_mods(p, instance.loader_type.as_deref()));
        let recs =
            minecraft::rules::generate_recommendations(&hw, &instance, mod_analysis.as_ref());

        let health = instance
            .mods_path
            .as_ref()
            .map(|p| {
                let analysis =
                    minecraft::mods::analyze_mods(p, instance.loader_type.as_deref());
                minecraft::health::score_modpack_health(&analysis, false)
            });

        let profile = sharing::generate_profile(
            &instance,
            &recs,
            health.map(|h| h.overall_score),
        );
        sharing::export_profile(&profile)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn import_optimization_profile(
    json: String,
) -> Result<sharing::OptimizationProfile, String> {
    sharing::import_profile(&json)
}

#[tauri::command]
async fn share_to_discord(
    webhook_url: String,
    instance_path: String,
    launcher: String,
) -> Result<(), String> {
    let path_clone = instance_path.clone();
    let launcher_clone = launcher.clone();
    let profile = tokio::task::spawn_blocking(move || {
        let instance = minecraft::instance::parse_instance(
            std::path::Path::new(&path_clone),
            &launcher_clone,
        );
        let hw = hardware::collect_hardware_info();
        let mod_analysis = instance
            .mods_path
            .as_ref()
            .map(|p| minecraft::mods::analyze_mods(p, instance.loader_type.as_deref()));
        let recs =
            minecraft::rules::generate_recommendations(&hw, &instance, mod_analysis.as_ref());

        let health = instance
            .mods_path
            .as_ref()
            .map(|p| {
                let analysis =
                    minecraft::mods::analyze_mods(p, instance.loader_type.as_deref());
                minecraft::health::score_modpack_health(&analysis, false)
            });

        sharing::generate_profile(&instance, &recs, health.map(|h| h.overall_score))
    })
    .await
    .map_err(|e| e.to_string())?;

    sharing::send_to_discord(&webhook_url, &profile).await
}

#[tauri::command]
async fn test_discord_webhook(webhook_url: String) -> Result<(), String> {
    sharing::send_test_to_discord(&webhook_url).await
}

// --- System: Migration & Bloatware ---

#[tauri::command]
async fn migrate_instance_to_drive(
    source_path: String,
    target_dir: String,
) -> Result<system::migration::MigrationResult, String> {
    tokio::task::spawn_blocking(move || {
        system::migration::migrate_instance(
            std::path::Path::new(&source_path),
            std::path::Path::new(&target_dir),
        )
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn delete_migrated_instance(path: String) -> Result<(), String> {
    tokio::task::spawn_blocking(move || {
        system::migration::delete_old_instance(std::path::Path::new(&path))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn scan_bloatware() -> Result<system::bloatware::BloatwareReport, String> {
    tokio::task::spawn_blocking(system::bloatware::scan_bloatware)
        .await
        .map_err(|e| e.to_string())
}

// --- Vision ---

#[tauri::command]
async fn capture_screen() -> Result<vision::capture::CaptureResult, String> {
    tokio::task::spawn_blocking(|| {
        let (result, _bytes) = vision::capture::capture_screen()?;
        Ok(result)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn detect_running_game() -> Result<Option<vision::game_detect::DetectedGame>, String> {
    tokio::task::spawn_blocking(vision::game_detect::detect_running_game)
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn detect_all_running_games() -> Result<Vec<vision::game_detect::DetectedGame>, String> {
    tokio::task::spawn_blocking(vision::game_detect::detect_all_running_games)
        .await
        .map_err(|e| e.to_string())
}

// --- Overlay ---

#[tauri::command]
fn toggle_overlay(state: tauri::State<'_, AppState>) -> Result<(), String> {
    
    overlay::toggle_overlay(&state.app_handle)
}

#[tauri::command]
fn show_overlay(state: tauri::State<'_, AppState>) -> Result<(), String> {
    
    overlay::show_overlay(&state.app_handle)
}

#[tauri::command]
fn hide_overlay(state: tauri::State<'_, AppState>) -> Result<(), String> {
    
    overlay::hide_overlay(&state.app_handle)
}

// --- Clipper ---

#[tauri::command]
fn list_clips(
    game_id: Option<String>,
    status: Option<String>,
    limit: Option<u32>,
    state: tauri::State<'_, AppState>,
) -> Result<Vec<clipper::clips::Clip>, String> {
    
    clipper::clips::list_clips(&state.db, game_id.as_deref(), status.as_deref(), limit.unwrap_or(50))
}

#[tauri::command]
fn get_clip_status_counts(
    state: tauri::State<'_, AppState>,
) -> Result<clipper::clips::ClipStatusCounts, String> {
    clipper::clips::get_clip_status_counts(&state.db)
}

#[tauri::command]
fn list_pending_review_clips(
    game_id: Option<String>,
    limit: Option<i64>,
    state: tauri::State<'_, AppState>,
) -> Result<Vec<clipper::clips::Clip>, String> {
    clipper::clips::list_pending_review_clips(&state.db, game_id.as_deref(), limit.unwrap_or(200))
}

#[tauri::command]
fn get_pending_counts_by_game(
    state: tauri::State<'_, AppState>,
) -> Result<Vec<clipper::clips::GamePendingCount>, String> {
    clipper::clips::get_pending_counts_by_game(&state.db)
}

struct ClearPendingQueueResult {
    cleared_clips: usize,
    source_videos: Vec<String>,
}

fn normalize_path_key(path: &str) -> String {
    let normalized = path.trim().replace('\\', "/");
    let stripped = normalized.strip_prefix("//?/").unwrap_or(&normalized);
    stripped.to_lowercase()
}

fn clear_pending_review_queue_in_db(
    db: &Database,
    app_data_dir: &std::path::Path,
    game_id: Option<&str>,
) -> Result<ClearPendingQueueResult, String> {
    let filtered_game = game_id
        .map(str::trim)
        .filter(|g| !g.is_empty());

    struct PendingRow {
        id: String,
        source_video: String,
        clip_path: Option<String>,
        edited_clip_path: Option<String>,
        thumbnail_path: Option<String>,
    }

    let pending_rows: Vec<PendingRow> = {
        let conn = db.conn()?;
        if let Some(gid) = filtered_game {
            let mut stmt = conn
                .prepare(
                    "SELECT id, source_video, clip_path, edited_clip_path, thumbnail_path \
                     FROM clips \
                     WHERE status IN ('detected', 'scored') AND LOWER(game_id) = LOWER(?1)",
                )
                .map_err(|e| format!("DB error: {}", e))?;
            let rows = stmt
                .query_map(rusqlite::params![gid], |row| {
                    Ok(PendingRow {
                        id: row.get(0)?,
                        source_video: row.get(1)?,
                        clip_path: row.get(2)?,
                        edited_clip_path: row.get(3)?,
                        thumbnail_path: row.get(4)?,
                    })
                })
                .map_err(|e| format!("Query error: {}", e))?;
            rows.filter_map(|r| r.ok()).collect()
        } else {
            let mut stmt = conn
                .prepare(
                    "SELECT id, source_video, clip_path, edited_clip_path, thumbnail_path \
                     FROM clips \
                     WHERE status IN ('detected', 'scored')",
                )
                .map_err(|e| format!("DB error: {}", e))?;
            let rows = stmt
                .query_map([], |row| {
                    Ok(PendingRow {
                        id: row.get(0)?,
                        source_video: row.get(1)?,
                        clip_path: row.get(2)?,
                        edited_clip_path: row.get(3)?,
                        thumbnail_path: row.get(4)?,
                    })
                })
                .map_err(|e| format!("Query error: {}", e))?;
            rows.filter_map(|r| r.ok()).collect()
        }
    };

    if pending_rows.is_empty() {
        return Ok(ClearPendingQueueResult {
            cleared_clips: 0,
            source_videos: Vec::new(),
        });
    }

    let mut source_videos: Vec<String> = Vec::new();
    let mut seen_existing: std::collections::HashSet<String> = std::collections::HashSet::new();
    let mut checkpoint_match_keys: std::collections::HashSet<String> =
        std::collections::HashSet::new();
    let mut files_to_remove: Vec<PathBuf> = Vec::new();

    for row in &pending_rows {
        let sv_trimmed = row.source_video.trim();
        if !sv_trimmed.is_empty() {
            let key = normalize_path_key(sv_trimmed);
            checkpoint_match_keys.insert(key.clone());
            if let Ok(canon) = std::fs::canonicalize(sv_trimmed) {
                checkpoint_match_keys.insert(normalize_path_key(&canon.to_string_lossy()));
            }
            if std::path::Path::new(sv_trimmed).exists() && seen_existing.insert(key) {
                source_videos.push(sv_trimmed.to_string());
            }
        }

        if let Some(ref cp) = row.clip_path {
            let t = cp.trim();
            if !t.is_empty() {
                files_to_remove.push(PathBuf::from(t));
                if t.len() > 4 && t[t.len() - 4..].eq_ignore_ascii_case(".mp4") {
                    let ai_edit = format!("{}_ai_edit.mp4", &t[..t.len() - 4]);
                    files_to_remove.push(PathBuf::from(ai_edit));
                }
            }
        }
        if let Some(ref ep) = row.edited_clip_path {
            let t = ep.trim();
            if !t.is_empty() {
                files_to_remove.push(PathBuf::from(t));
            }
        }
        if let Some(ref tp) = row.thumbnail_path {
            let t = tp.trim();
            if !t.is_empty() {
                files_to_remove.push(PathBuf::from(t));
            }
        }
    }

    // Delete ONLY the collected pending clip IDs and their child rows — never approved/rejected/posted!
    {
        let conn = db.conn()?;
        for row in &pending_rows {
            let cid = &row.id;
            conn.execute(
                "DELETE FROM clip_signals WHERE clip_id = ?1",
                rusqlite::params![cid],
            )
            .map_err(|e| format!("Failed to delete clip_signals: {}", e))?;
            conn.execute(
                "DELETE FROM clip_scores WHERE clip_id = ?1",
                rusqlite::params![cid],
            )
            .map_err(|e| format!("Failed to delete clip_scores: {}", e))?;
            conn.execute(
                "DELETE FROM clip_feedback WHERE clip_id = ?1",
                rusqlite::params![cid],
            )
            .map_err(|e| format!("Failed to delete clip_feedback: {}", e))?;
            conn.execute(
                "DELETE FROM distribution_log WHERE clip_id = ?1",
                rusqlite::params![cid],
            )
            .map_err(|e| format!("Failed to delete distribution_log: {}", e))?;
            conn.execute(
                "DELETE FROM compositions WHERE clip_id = ?1",
                rusqlite::params![cid],
            )
            .map_err(|e| format!("Failed to delete compositions: {}", e))?;
            let _ = conn.execute(
                "DELETE FROM clip_feature_snapshots WHERE clip_id = ?1",
                rusqlite::params![cid],
            );
            conn.execute(
                "DELETE FROM clips WHERE id = ?1",
                rusqlite::params![cid],
            )
            .map_err(|e| format!("Failed to delete pending clip: {}", e))?;
        }
    }

    // Best-effort removal of deleted pending clip artifacts from disk
    let mut seen_files: std::collections::HashSet<String> = std::collections::HashSet::new();
    for path in files_to_remove {
        let key = normalize_path_key(&path.to_string_lossy());
        if seen_files.insert(key) && path.is_file() {
            let _ = std::fs::remove_file(&path);
        }
    }

    // Delete stale checkpoint JSON files matching cleared source videos so reprocessing runs fresh
    let checkpoint_dir = app_data_dir.join("checkpoints");
    if checkpoint_dir.is_dir() && !checkpoint_match_keys.is_empty() {
        if let Ok(entries) = std::fs::read_dir(&checkpoint_dir) {
            for entry in entries.flatten() {
                let path = entry.path();
                if path.extension().and_then(|e| e.to_str()) != Some("json") {
                    continue;
                }
                let Ok(raw) = std::fs::read_to_string(&path) else {
                    continue;
                };
                let Ok(parsed) = serde_json::from_str::<serde_json::Value>(&raw) else {
                    continue;
                };
                if let Some(vp) = parsed.get("video_path").and_then(|v| v.as_str()) {
                    let vp_key = normalize_path_key(vp);
                    let canon_key = std::fs::canonicalize(vp)
                        .ok()
                        .map(|c| normalize_path_key(&c.to_string_lossy()));
                    if checkpoint_match_keys.contains(&vp_key)
                        || canon_key
                            .as_ref()
                            .is_some_and(|ck| checkpoint_match_keys.contains(ck))
                    {
                        let _ = std::fs::remove_file(&path);
                    }
                }
            }
        }
    }

    Ok(ClearPendingQueueResult {
        cleared_clips: pending_rows.len(),
        source_videos,
    })
}

#[tauri::command]
async fn clear_pending_review_queue(
    game_id: Option<String>,
    reprocess: bool,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));

    let cleared = clear_pending_review_queue_in_db(&state.db, &app_data_dir, game_id.as_deref())?;

    let (requeued, queued_count) = if reprocess && !cleared.source_videos.is_empty() {
        let batch_res =
            process_batch_videos(cleared.source_videos.clone(), None, None, state).await?;
        let count = batch_res
            .get("queued")
            .and_then(|v| v.as_u64())
            .unwrap_or(0) as usize;
        (count > 0, count)
    } else {
        (false, 0)
    };

    Ok(serde_json::json!({
        "cleared_clips": cleared.cleared_clips,
        "source_videos": cleared.source_videos,
        "requeued": requeued,
        "queued_count": queued_count,
    }))
}

#[tauri::command]
async fn suggest_review_note(
    clip_id: String,
    verdict: String,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let clip = clipper::clips::get_clip(&state.db, &clip_id)?;
    let ollama_url = {
        let v = read_string_pref(&state.db, "ollama_url", "http://localhost:11434");
        if v.trim().is_empty() {
            "http://localhost:11434".to_string()
        } else {
            v
        }
    };
    let ollama_model = read_ollama_model_pref(&state.db);

    let sidecar = SIDECAR_STATE
        .get()
        .ok_or_else(|| "Sidecar is not running; cannot suggest review note.".to_string())?;

    let body = serde_json::json!({
        "clip_id": &clip.id,
        "verdict": &verdict,
        "title": &clip.title,
        "game_id": &clip.game_id,
        "composite_score": clip.composite_score,
        "transcript": &clip.transcript,
        "rationale": &clip.rationale,
        "duration_ms": clip.duration_ms,
        "ollama_url": &ollama_url,
        "ollama_model": &ollama_model,
    });

    clipper::sidecar::sidecar_request(sidecar, "POST", "/clips/suggest-review-note", Some(body))
        .await
}

#[tauri::command]
async fn analyze_montage_music(music_path: String) -> Result<serde_json::Value, String> {
    let trimmed = music_path.trim();
    if trimmed.is_empty() {
        return Err("music_path is required".to_string());
    }
    let sidecar = SIDECAR_STATE
        .get()
        .ok_or_else(|| "Sidecar is not running; cannot analyze montage music.".to_string())?;

    let body = serde_json::json!({
        "music_path": trimmed,
    });

    clipper::sidecar::sidecar_request(sidecar, "POST", "/audio/analyze-music", Some(body)).await
}

#[tauri::command]
fn save_clip_edited_path(
    clip_id: String,
    edited_clip_path: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    clipper::clips::update_clip_edited_path(&state.db, &clip_id, &edited_clip_path)
}

#[tauri::command]
fn get_clip(
    clip_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<clipper::clips::Clip, String> {
    
    clipper::clips::get_clip(&state.db, &clip_id)
}

#[tauri::command]
fn update_clip_status(
    clip_id: String,
    new_status: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    
    clipper::clips::update_clip_status(&state.db, &clip_id, &new_status)
}

#[tauri::command]
fn update_clip_metadata(
    clip_id: String,
    title: Option<String>,
    game_id: Option<String>,
    collection_theme: Option<String>,
    status: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<clipper::clips::Clip, String> {
    clipper::clips::update_clip_metadata(
        &state.db,
        &clip_id,
        title,
        game_id,
        collection_theme,
        status,
    )
}

#[tauri::command]
fn delete_clips_bulk(
    clip_ids: Vec<String>,
    delete_files: Option<bool>,
    state: tauri::State<'_, AppState>,
) -> Result<usize, String> {
    clipper::clips::delete_clips_bulk(&state.db, &clip_ids, delete_files.unwrap_or(false))
}

#[tauri::command]
fn delete_clips_by_source_video(
    source_video: String,
    keep_approved: Option<bool>,
    state: tauri::State<'_, AppState>,
) -> Result<usize, String> {
    clipper::clips::delete_clips_by_source_video(
        &state.db,
        &source_video,
        keep_approved.unwrap_or(true),
    )
}

#[tauri::command]
fn submit_clip_feedback(
    feedback_json: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    let feedback: clipper::teaching::ClipFeedback =
        serde_json::from_str(&feedback_json).map_err(|e| e.to_string())?;
    clipper::teaching::store_feedback(&state.db, &feedback)?;

    // Auto-evolve Game Skill every 5 new feedback items for that game when enabled
    if read_bool_pref(&state.db, "auto_evolve_skills", true) {
        if let Ok(clip) = clipper::clips::get_clip(&state.db, &feedback.clip_id) {
            if let Some(gid) = clip.game_id.filter(|s| !s.trim().is_empty()) {
                let app_data_dir = state
                    .app_handle
                    .path()
                    .app_data_dir()
                    .unwrap_or_else(|_| PathBuf::from("."));
                let since = clipper::skills::load_game_skill(&app_data_dir, &gid)
                    .map(|sk| sk.updated_at);
                let new_fb = clipper::teaching::count_feedback_since(
                    &state.db,
                    &gid,
                    since.as_deref(),
                );
                if new_fb >= 5 {
                    let h = state.app_handle.clone();
                    let gid_clone = gid.clone();
                    tauri::async_runtime::spawn(async move {
                        if let Err(e) = evolve_game_skill_internal(h, gid_clone.clone()).await {
                            log::warn!("Auto-evolve skill skipped for {}: {}", gid_clone, e);
                        }
                    });
                }
            }
        }
    }

    Ok(())
}

#[tauri::command]
fn get_feedback_summary(
    game_id: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    Ok(clipper::teaching::get_feedback_summary(
        &state.db,
        game_id.as_deref(),
        20,
    ))
}

fn read_ollama_model_pref(db: &Database) -> String {
    let m = read_string_pref(db, "ollama_model", "qwen3:8b");
    let trimmed = m.trim();
    if trimmed.is_empty() {
        "qwen3:8b".to_string()
    } else {
        trimmed.to_string()
    }
}

fn build_ai_feedback_dashboard(
    db: &Database,
    cleaned_game: Option<&str>,
) -> Result<serde_json::Value, String> {
    let conn = db.conn()?;

    type DashRow = (
        String,
        Option<String>,
        Option<String>,
        String,
        Option<i64>,
        Option<String>,
        String,
    );

    let map_row = |row: &rusqlite::Row<'_>| -> rusqlite::Result<DashRow> {
        Ok((
            row.get(0)?,
            row.get(1)?,
            row.get(2)?,
            row.get(3)?,
            row.get(4)?,
            row.get(5)?,
            row.get(6)?,
        ))
    };

    let rows: Vec<DashRow> = if let Some(gid) = cleaned_game {
        let mut stmt = conn
            .prepare(
                "SELECT f.clip_id, c.title, c.game_id, f.action, f.rationale_agreed, f.written_reason, COALESCE(f.feedback_at, '') \
                 FROM ( \
                     SELECT clip_id, action, rationale_agreed, written_reason, feedback_at, rowid, \
                            ROW_NUMBER() OVER (PARTITION BY clip_id ORDER BY feedback_at DESC, rowid DESC) AS rn \
                     FROM clip_feedback \
                 ) f \
                 LEFT JOIN clips c ON c.id = f.clip_id \
                 WHERE f.rn = 1 AND LOWER(c.game_id) = LOWER(?1) \
                 ORDER BY f.feedback_at ASC, f.rowid ASC",
            )
            .map_err(|e| format!("DB error: {}", e))?;
        let collected = stmt
            .query_map(rusqlite::params![gid], map_row)
            .map_err(|e| format!("Query error: {}", e))?
            .filter_map(|r| r.ok())
            .collect();
        collected
    } else {
        let mut stmt = conn
            .prepare(
                "SELECT f.clip_id, c.title, c.game_id, f.action, f.rationale_agreed, f.written_reason, COALESCE(f.feedback_at, '') \
                 FROM ( \
                     SELECT clip_id, action, rationale_agreed, written_reason, feedback_at, rowid, \
                            ROW_NUMBER() OVER (PARTITION BY clip_id ORDER BY feedback_at DESC, rowid DESC) AS rn \
                     FROM clip_feedback \
                 ) f \
                 LEFT JOIN clips c ON c.id = f.clip_id \
                 WHERE f.rn = 1 \
                 ORDER BY f.feedback_at ASC, f.rowid ASC",
            )
            .map_err(|e| format!("DB error: {}", e))?;
        let collected = stmt
            .query_map([], map_row)
            .map_err(|e| format!("Query error: {}", e))?
            .filter_map(|r| r.ok())
            .collect();
        collected
    };

    let mut total_feedback: i64 = 0;
    let mut approved_count: i64 = 0;
    let mut rejected_count: i64 = 0;
    let mut agreed_count: i64 = 0;
    let mut disagreed_count: i64 = 0;

    // Pre-classify each chronological item: (is_approved, is_rejected, agreed_opt)
    let mut flags: Vec<(bool, bool, Option<bool>)> = Vec::with_capacity(rows.len());
    for (_, _, _, action, agreed_raw, _, _) in &rows {
        let agreed_opt = agreed_raw.map(|v| v != 0);
        if agreed_opt == Some(true) {
            agreed_count += 1;
        } else if agreed_opt == Some(false) {
            disagreed_count += 1;
        }
        let is_rejected = action == "reject" || agreed_opt == Some(false);
        let is_approved =
            !is_rejected && (action == "approve" || action == "favorite" || agreed_opt == Some(true));
        total_feedback += 1;
        if is_approved {
            approved_count += 1;
        } else if is_rejected {
            rejected_count += 1;
        }
        flags.push((is_approved, is_rejected, agreed_opt));
    }

    let pct = |num: i64, den: i64| -> f64 {
        if den <= 0 {
            0.0
        } else {
            ((num as f64 / den as f64) * 1000.0).round() / 10.0
        }
    };

    let approval_rate = pct(approved_count, total_feedback);
    let agreement_rate = pct(agreed_count, agreed_count + disagreed_count);

    // Build chronological rolling-window trend_points (up to 16 points)
    let mut trend_points: Vec<serde_json::Value> = Vec::new();
    let n = flags.len();
    if n > 0 {
        let point_count = n.min(16);
        let window_size = (n / 4).clamp(3, 10);
        for p in 0..point_count {
            let end_idx = if point_count == 1 {
                n - 1
            } else {
                (p * (n - 1)) / (point_count - 1)
            };
            let start_idx = end_idx.saturating_sub(window_size - 1);
            let slice = &flags[start_idx..=end_idx];
            let mut w_app = 0i64;
            let mut w_tot = 0i64;
            let mut w_agr = 0i64;
            let mut w_agr_tot = 0i64;
            for &(is_app, _, agr) in slice {
                w_tot += 1;
                if is_app {
                    w_app += 1;
                }
                if let Some(a) = agr {
                    w_agr_tot += 1;
                    if a {
                        w_agr += 1;
                    }
                }
            }
            trend_points.push(serde_json::json!({
                "index": p + 1,
                "label": format!("#{}", end_idx + 1),
                "approval_rate": pct(w_app, w_tot),
                "agreement_rate": pct(w_agr, w_agr_tot),
            }));
        }
    }

    // Recent critiques (last 15 rows, newest first)
    let recent_critiques: Vec<serde_json::Value> = rows
        .iter()
        .rev()
        .take(15)
        .map(
            |(clip_id, title, gid, action, agreed_raw, written_reason, feedback_at)| {
                serde_json::json!({
                    "clip_id": clip_id,
                    "title": title,
                    "game_id": gid,
                    "action": action,
                    "rationale_agreed": agreed_raw.map(|v| v != 0),
                    "written_reason": written_reason,
                    "feedback_at": feedback_at,
                })
            },
        )
        .collect();

    // Per-signal breakdown (approved_count, rejected_count, approval_rate)
    let mut sig_map: HashMap<String, (i64, i64)> = HashMap::new();
    let sig_rows: Vec<(String, String, Option<i64>)> = if let Some(gid) = cleaned_game {
        conn.prepare(
            "SELECT s.signal_type, f.action, f.rationale_agreed \
             FROM clip_signals s \
             JOIN clips c ON c.id = s.clip_id \
             JOIN ( \
                 SELECT clip_id, action, rationale_agreed, \
                        ROW_NUMBER() OVER (PARTITION BY clip_id ORDER BY feedback_at DESC, rowid DESC) AS rn \
                 FROM clip_feedback \
             ) f ON f.clip_id = c.id AND f.rn = 1 \
             WHERE LOWER(c.game_id) = LOWER(?1)",
        )
        .ok()
        .and_then(|mut stmt| {
            stmt.query_map(rusqlite::params![gid], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))
                .ok()
                .map(|it| it.filter_map(|r| r.ok()).collect())
        })
        .unwrap_or_default()
    } else {
        conn.prepare(
            "SELECT s.signal_type, f.action, f.rationale_agreed \
             FROM clip_signals s \
             JOIN clips c ON c.id = s.clip_id \
             JOIN ( \
                 SELECT clip_id, action, rationale_agreed, \
                        ROW_NUMBER() OVER (PARTITION BY clip_id ORDER BY feedback_at DESC, rowid DESC) AS rn \
                 FROM clip_feedback \
             ) f ON f.clip_id = c.id AND f.rn = 1",
        )
        .ok()
        .and_then(|mut stmt| {
            stmt.query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))
                .ok()
                .map(|it| it.filter_map(|r| r.ok()).collect())
        })
        .unwrap_or_default()
    };

    for (sig_type, action, agreed_raw) in sig_rows {
        let is_rejected = action == "reject" || agreed_raw == Some(0);
        let is_approved = !is_rejected
            && (action == "approve" || action == "favorite" || agreed_raw == Some(1));
        if !is_approved && !is_rejected {
            continue;
        }
        let entry = sig_map.entry(sig_type).or_insert((0, 0));
        if is_approved {
            entry.0 += 1;
        } else {
            entry.1 += 1;
        }
    }

    let mut signal_breakdown_vec: Vec<(String, i64, i64)> = sig_map
        .into_iter()
        .map(|(k, (app, rej))| (k, app, rej))
        .collect();
    signal_breakdown_vec.sort_by(|a, b| (b.1 + b.2).cmp(&(a.1 + a.2)).then_with(|| a.0.cmp(&b.0)));

    let signal_breakdown: Vec<serde_json::Value> = signal_breakdown_vec
        .into_iter()
        .map(|(signal_type, app, rej)| {
            serde_json::json!({
                "signal_type": signal_type,
                "approved_count": app,
                "rejected_count": rej,
                "approval_rate": pct(app, app + rej),
            })
        })
        .collect();

    drop(conn);

    let summary = clipper::teaching::get_feedback_summary(db, cleaned_game, 40);
    let signal_weights = summary
        .get("signal_weights")
        .cloned()
        .unwrap_or_else(|| serde_json::json!({}));

    Ok(serde_json::json!({
        "game_id": cleaned_game,
        "total_feedback": total_feedback,
        "approved_count": approved_count,
        "rejected_count": rejected_count,
        "agreed_count": agreed_count,
        "disagreed_count": disagreed_count,
        "approval_rate": approval_rate,
        "agreement_rate": agreement_rate,
        "trend_points": trend_points,
        "recent_critiques": recent_critiques,
        "signal_weights": signal_weights,
        "signal_breakdown": signal_breakdown,
    }))
}

#[tauri::command]
fn get_ai_feedback_dashboard(
    game_id: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let cleaned_game = game_id
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty());
    build_ai_feedback_dashboard(&state.db, cleaned_game)
}

#[tauri::command]
fn get_mood_profiles() -> Vec<clipper::scoring::MoodProfile> {
    clipper::scoring::MoodProfile::defaults()
}

#[tauri::command]
async fn get_sidecar_status() -> Result<clipper::sidecar::SidecarStatus, String> {
    let state = SIDECAR_STATE.get().ok_or("Clip processing is initializing. Try again in a moment.")?;
    Ok(state.status().await)
}

#[tauri::command]
async fn process_video_file(
    video_path: String,
    game_id: Option<String>,
    skill_id: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    execute_video_processing(state.app_handle.clone(), video_path, game_id, skill_id, None).await
}

async fn execute_video_processing(
    app_handle: tauri::AppHandle,
    video_path: String,
    game_id: Option<String>,
    skill_id: Option<String>,
    existing_job_id: Option<String>,
) -> Result<serde_json::Value, String> {
    let state = app_handle.state::<AppState>();
    let sidecar = SIDECAR_STATE.get().ok_or("Clip processing is starting up. Try again in a moment, or check Settings if the issue persists.")?;

    if let Some(ref jid) = existing_job_id {
        if is_job_cancelled(&state.db, jid) {
            mark_job_cancelled_in_db(&state.db, jid);
            return Err("Cancelled by user".to_string());
        }
    }

    // Prevent duplicate concurrent jobs for the exact same video file
    {
        if let Ok(map) = active_detect_tasks().lock() {
            if map.values().any(|(_, vp)| vp.eq_ignore_ascii_case(&video_path)) {
                return Err("This video is already being processed.".to_string());
            }
        }
    }

    let resolved_game_id = game_id
        .filter(|g| !g.trim().is_empty())
        .or_else(|| clipper::clips::infer_game_from_path(&video_path));

    let ollama_url = {
        let v = read_string_pref(&state.db, "ollama_url", "http://localhost:11434");
        if v.trim().is_empty() { "http://localhost:11434".to_string() } else { v }
    };
    let preferred_skill = {
        let v = read_string_pref(&state.db, "active_skill", "");
        if v.trim().is_empty() { None } else { Some(v) }
    };
    let vision_model = {
        let v = read_string_pref(&state.db, "vision_model", "");
        if v.trim().is_empty() { None } else { Some(v) }
    };
    let giphy_api_key = {
        let v = read_string_pref(&state.db, "giphy_api_key", "");
        if v.trim().is_empty() { None } else { Some(v) }
    };
    let auto_stickers_sfx = read_bool_pref(&state.db, "auto_stickers_sfx", true);
    let brand_preset = load_active_brand_preset(&state.db);

    let app_data_dir = app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let clip_output_dir = app_data_dir.join("clips");
    let _ = std::fs::create_dir_all(&clip_output_dir);
    let checkpoint_dir = app_data_dir.join("checkpoints");
    let _ = std::fs::create_dir_all(&checkpoint_dir);
    let smart_whisper = read_bool_pref(&state.db, "smart_whisper", true);

    let chosen_skill_id = skill_id
        .filter(|s| !s.trim().is_empty())
        .or(preferred_skill);
    let loaded_skill = clipper::skills::load_skill(&app_data_dir, chosen_skill_id.as_deref());

    // Register job row & active duplicate-guard IMMEDIATELY before any slow skill generation or HTTP calls
    let job_id = match existing_job_id {
        Some(existing_id) => {
            let conn = state.db.conn()?;
            let updated = conn.execute(
                "UPDATE processing_jobs \
                 SET status = 'detecting', progress = 0.0, game_id = COALESCE(?1, game_id), \
                     stage_detail = 'Starting highlight detection...', started_at = datetime('now') \
                 WHERE id = ?2",
                rusqlite::params![resolved_game_id, &existing_id],
            ).map_err(|e| format!("DB error: {}", e))?;
            if updated == 0 {
                conn.execute(
                    "INSERT INTO processing_jobs (id, source_video, game_id, status, progress, stage_detail, started_at) \
                     VALUES (?1, ?2, ?3, 'detecting', 0.0, 'Starting highlight detection...', datetime('now'))",
                    rusqlite::params![&existing_id, video_path, resolved_game_id],
                ).map_err(|e| format!("DB error: {}", e))?;
            }
            existing_id
        }
        None => {
            let new_id = uuid::Uuid::new_v4().to_string();
            let conn = state.db.conn()?;
            conn.execute(
                "INSERT INTO processing_jobs (id, source_video, game_id, status, progress, stage_detail, started_at) \
                 VALUES (?1, ?2, ?3, 'detecting', 0.0, 'Starting highlight detection...', datetime('now'))",
                rusqlite::params![new_id, video_path, resolved_game_id],
            ).map_err(|e| format!("DB error: {}", e))?;
            new_id
        }
    };

    if let Ok(mut map) = active_detect_tasks().lock() {
        map.insert(job_id.clone(), (String::new(), video_path.clone()));
    }

    let _ = app_handle.emit(
        "processing-progress",
        serde_json::json!({
            "id": &job_id,
            "source_video": &video_path,
            "game_id": &resolved_game_id,
            "status": "detecting",
            "stage": "starting",
            "progress": 0.0,
            "clips_found": 0,
            "stage_detail": "Starting highlight detection...",
            "device": serde_json::Value::Null,
            "elapsed_s": 0.0,
            "error": serde_json::Value::Null,
        }),
    );

    // Auto-generate per-game Skill on first encounter (job is already visible & cancellable!)
    let game_skill = if let Some(ref gid) = resolved_game_id {
        if let Some(existing) = clipper::skills::load_game_skill(&app_data_dir, gid) {
            Some(existing)
        } else {
            let detail = format!("Generating {} game skill...", gid);
            if let Ok(conn) = state.db.conn() {
                let _ = conn.execute(
                    "UPDATE processing_jobs SET stage_detail = ?1 WHERE id = ?2",
                    rusqlite::params![&detail, &job_id],
                );
            }
            let _ = app_handle.emit(
                "processing-progress",
                serde_json::json!({
                    "id": &job_id,
                    "source_video": &video_path,
                    "game_id": &resolved_game_id,
                    "status": "detecting",
                    "stage": "starting",
                    "progress": 0.01,
                    "stage_detail": &detail,
                }),
            );
            let ollama_model = read_ollama_model_pref(&state.db);
            let gen_body = serde_json::json!({
                "game_id": gid,
                "ollama_url": &ollama_url,
                "ollama_model": &ollama_model,
            });
            match clipper::sidecar::sidecar_request(sidecar, "POST", "/skills/generate", Some(gen_body)).await {
                Ok(val) => {
                    let md = val
                        .get("markdown")
                        .or_else(|| val.get("content"))
                        .or_else(|| val.get("skill_md"))
                        .and_then(|v| v.as_str())
                        .map(|s| s.to_string())
                        .unwrap_or_else(|| default_game_skill_template(gid));
                    clipper::skills::save_game_skill(&app_data_dir, gid, &md).ok()
                }
                Err(e) => {
                    log::info!("Sidecar skill auto-gen fallback for {}: {}", gid, e);
                    clipper::skills::save_game_skill(&app_data_dir, gid, &default_game_skill_template(gid)).ok()
                }
            }
        }
    } else {
        None
    };

    // Honor cancellation if user clicked Cancel while game skill was being generated
    let cancelled_early = cancelled_detect_jobs()
        .lock()
        .ok()
        .map(|m| m.contains_key(&job_id))
        .unwrap_or(false);
    if cancelled_early {
        if let Ok(mut map) = active_detect_tasks().lock() {
            map.remove(&job_id);
        }
        if let Ok(mut cmap) = cancelled_detect_jobs().lock() {
            cmap.remove(&job_id);
        }
        mark_job_cancelled_in_db(&state.db, &job_id);
        let _ = state.app_handle.emit(
            "processing-progress",
            serde_json::json!({
                "id": &job_id,
                "status": "failed",
                "stage": "failed",
                "stage_detail": "Cancelled by user",
                "error": "Cancelled by user",
            }),
        );
        return Err("Cancelled by user".to_string());
    }

    let feedback_context = clipper::teaching::get_feedback_summary(
        &state.db,
        resolved_game_id.as_deref(),
        15,
    );

    let vp_for_probe = video_path.clone();
    let est_duration_ms = tokio::task::spawn_blocking(move || probe_video_duration_ms(&vp_for_probe))
        .await
        .unwrap_or(600_000);
    let mut telemetry_events = clipper::telemetry::match_events_for_video(
        &state.db,
        resolved_game_id.as_deref(),
        &video_path,
        est_duration_ms,
    );

    // Optional Medal bookmarks & APM spikes (zero overhead when Medal is absent or disabled)
    if read_bool_pref(&state.db, "medal_telemetry_enabled", true) {
        let vp_medal = video_path.clone();
        let medal_match = tokio::task::spawn_blocking(move || {
            clipper::telemetry::read_medal_events_for_video_with_alignment(
                &vp_medal,
                est_duration_ms,
                None,
            )
        })
        .await
        .unwrap_or(clipper::telemetry::MedalClipMatch {
            events: Vec::new(),
            medal_duration_ms: None,
            duration_drift_ms: 0,
            alignment_ok: true,
        });
        for ev in medal_match.events {
            telemetry_events.push(serde_json::json!({
                "timestamp_ms": ev.timestamp_ms,
                "event_type": ev.event_type,
                "label": ev.label,
                "importance": ev.confidence,
                "confidence": ev.confidence,
                "source": ev.source,
                "duration_drift_ms": medal_match.duration_drift_ms,
                "alignment_ok": medal_match.alignment_ok,
            }));
        }
    }

    let viral_benchmark = resolved_game_id.as_deref().map(|gid| {
        clipper::viral::load_cached_viral_benchmark(&state.db, gid)
            .unwrap_or_else(|| clipper::viral::builtin_viral_benchmark(gid))
    });

    let voiceprint_path = {
        let p = voiceprint_file_path(&app_data_dir);
        if p.exists() {
            Some(p.to_string_lossy().to_string())
        } else {
            None
        }
    };
    let caption_color_mode = {
        let v = read_string_pref(&state.db, "caption_color_mode", "simple");
        let trimmed = v.trim();
        if trimmed.is_empty() {
            "simple".to_string()
        } else {
            trimmed.to_string()
        }
    };
    let custom_glossary = read_string_pref(&state.db, "custom_glossary", "");
    let ollama_model = read_ollama_model_pref(&state.db);

    let mut body = serde_json::json!({
        "video_path": video_path,
        "game_id": resolved_game_id,
        "signals": ["audio", "scene", "whisper"],
        "ollama_url": ollama_url,
        "ollama_model": ollama_model,
        "clip_output_dir": clip_output_dir.to_string_lossy().to_string(),
        "checkpoint_dir": checkpoint_dir.to_string_lossy().to_string(),
        "smart_whisper": smart_whisper,
        "feedback_context": feedback_context,
        "skill_name": loaded_skill.as_ref().map(|s| s.name.clone()),
        "skill_prompt": loaded_skill.as_ref().map(|s| s.content.clone()),
        "game_skill_md": game_skill.as_ref().map(|s| s.content.clone()),
        "telemetry_events": telemetry_events,
        "viral_benchmark": viral_benchmark,
        "vision_model": vision_model,
        "auto_stickers_sfx": auto_stickers_sfx,
        "giphy_api_key": giphy_api_key,
        "brand_preset": brand_preset,
        "speaker_profiles": load_speaker_profiles(&state.db),
        "caption_color_mode": caption_color_mode,
        "custom_glossary": custom_glossary,
        "ai_provider": read_ai_provider_pref(&state.db),
        "gemini_api_key": read_string_pref(&state.db, "gemini_api_key", ""),
        "gemini_model": read_gemini_model_pref(&state.db),
    });
    if let (Some(vp), Some(obj)) = (voiceprint_path, body.as_object_mut()) {
        obj.insert("voiceprint_path".to_string(), serde_json::json!(vp));
    }

    let start_res = clipper::sidecar::sidecar_request(sidecar, "POST", "/detect/start", Some(body)).await;
    let task_id = match start_res.and_then(|v| {
        v.get("task_id")
            .and_then(|t| t.as_str())
            .map(|s| s.to_string())
            .ok_or_else(|| "Sidecar did not return a task_id".to_string())
    }) {
        Ok(tid) => tid,
        Err(e) => {
            if let Ok(mut map) = active_detect_tasks().lock() {
                map.remove(&job_id);
            }
            if let Ok(conn) = state.db.conn() {
                let _ = conn.execute(
                    "UPDATE processing_jobs SET status = 'failed', error = ?1, stage_detail = ?1, completed_at = datetime('now') WHERE id = ?2",
                    rusqlite::params![&e, &job_id],
                );
            }
            let _ = state.app_handle.emit(
                "processing-progress",
                serde_json::json!({
                    "id": &job_id,
                    "status": "failed",
                    "progress": 0.0,
                    "stage_detail": &e,
                    "error": &e,
                }),
            );
            return Err(e);
        }
    };

    if let Ok(mut map) = active_detect_tasks().lock() {
        map.insert(job_id.clone(), (task_id.clone(), video_path.clone()));
    }

    let status_path = format!("/detect/status/{}", task_id);
    let mut final_result: Option<serde_json::Value> = None;
    let mut final_device: Option<String> = None;
    let mut final_err: Option<String> = None;
    let mut consecutive_poll_errors: u32 = 0;

    loop {
        tokio::time::sleep(std::time::Duration::from_millis(500)).await;
        let cancel_requested_at = cancelled_detect_jobs()
            .lock()
            .ok()
            .and_then(|map| map.get(&job_id).copied());
        if let Some(t0) = cancel_requested_at {
            if t0.elapsed() >= std::time::Duration::from_secs(12) {
                final_err = Some("Cancelled by user".to_string());
                break;
            }
        }
        match clipper::sidecar::sidecar_request(sidecar, "GET", &status_path, None).await {
            Ok(poll) => {
                consecutive_poll_errors = 0;
                let task_status = poll.get("status").and_then(|v| v.as_str()).unwrap_or("running");
                let stage = poll.get("stage").and_then(|v| v.as_str()).unwrap_or("detecting");
                let progress = poll.get("progress").and_then(|v| v.as_f64()).unwrap_or(0.0);
                let raw_detail = poll.get("detail").and_then(|v| v.as_str()).unwrap_or("");
                let detail = if cancel_requested_at.is_some() && task_status == "running" {
                    "Cancelling..."
                } else {
                    raw_detail
                };
                let device = poll.get("device").and_then(|v| v.as_str()).map(|s| s.to_string());
                let cands_so_far = poll.get("candidates_found").and_then(|v| v.as_i64()).unwrap_or(0);
                let elapsed_s = poll.get("elapsed_s").and_then(|v| v.as_f64()).unwrap_or(0.0);

                if device.is_some() {
                    final_device = device.clone();
                }

                let db_status = match stage {
                    "scoring" => "scoring",
                    "processing" => "processing",
                    _ => "detecting",
                };

                if task_status == "done" {
                    final_result = poll.get("result").cloned();
                    break;
                } else if task_status == "cancelled" || task_status == "failed" {
                    let msg = poll
                        .get("error")
                        .and_then(|v| v.as_str())
                        .unwrap_or(if task_status == "cancelled" { "Cancelled by user" } else { "Detection failed" })
                        .to_string();
                    final_err = Some(msg);
                    break;
                } else {
                    if let Ok(conn) = state.db.conn() {
                        let _ = conn.execute(
                            "UPDATE processing_jobs SET status = ?1, progress = ?2, clips_found = ?3, stage_detail = ?4, device = COALESCE(?5, device) WHERE id = ?6",
                            rusqlite::params![db_status, progress, cands_so_far, detail, device.as_deref(), &job_id],
                        );
                    }
                    let _ = state.app_handle.emit(
                        "processing-progress",
                        serde_json::json!({
                            "id": &job_id,
                            "source_video": &video_path,
                            "game_id": &resolved_game_id,
                            "status": db_status,
                            "stage": stage,
                            "progress": progress,
                            "clips_found": cands_so_far,
                            "stage_detail": detail,
                            "device": final_device,
                            "elapsed_s": elapsed_s,
                            "error": serde_json::Value::Null,
                        }),
                    );
                }
            }
            Err(e) => {
                if cancel_requested_at.is_some() {
                    final_err = Some("Cancelled by user".to_string());
                    break;
                }
                consecutive_poll_errors += 1;
                if consecutive_poll_errors >= 6 {
                    final_err = Some(format!("Lost connection to clip processing engine: {}", e));
                    break;
                }
            }
        }
    }

    if let Ok(mut map) = active_detect_tasks().lock() {
        map.remove(&job_id);
    }
    if let Ok(mut cmap) = cancelled_detect_jobs().lock() {
        cmap.remove(&job_id);
    }

    if let Some(err_msg) = final_err {
        if let Ok(conn) = state.db.conn() {
            let _ = conn.execute(
                "UPDATE processing_jobs SET status = 'failed', error = ?1, stage_detail = ?1, completed_at = datetime('now') WHERE id = ?2",
                rusqlite::params![&err_msg, &job_id],
            );
        }
        let _ = state.app_handle.emit(
            "processing-progress",
            serde_json::json!({
                "id": &job_id,
                "status": "failed",
                "stage": "failed",
                "stage_detail": &err_msg,
                "device": final_device,
                "error": &err_msg,
            }),
        );
        return Err(err_msg);
    }

    let result = final_result.ok_or_else(|| "Sidecar completed without a detection result".to_string())?;
    let candidate_array = result.get("candidates").and_then(|c| c.as_array()).cloned().unwrap_or_default();
    let candidates = candidate_array.len();
    let device_str = result
        .get("device")
        .and_then(|v| v.as_str())
        .map(|s| s.to_string())
        .or(final_device);

    // Replace stale unreviewed clips from an earlier run on the same recording
    let _ = clipper::clips::delete_unreviewed_clips_for_source(&state.db, &video_path);

    for c in &candidate_array {
        let clip_id = c
            .get("id")
            .and_then(|v| v.as_str())
            .map(|s| s.to_string())
            .unwrap_or_else(|| uuid::Uuid::new_v4().to_string());
        let timestamp_ms = c.get("timestamp_ms").and_then(|v| v.as_i64()).unwrap_or(0);
        let start_time_ms = c
            .get("start_time_ms")
            .and_then(|v| v.as_i64())
            .unwrap_or_else(|| (timestamp_ms - 5000).max(0));
        let end_time_ms = c
            .get("end_time_ms")
            .and_then(|v| v.as_i64())
            .unwrap_or(timestamp_ms + 5000);
        let duration_ms = c
            .get("duration_ms")
            .and_then(|v| v.as_i64())
            .unwrap_or_else(|| (end_time_ms - start_time_ms).max(1000));
        let title = c
            .get("title")
            .or_else(|| c.get("label"))
            .and_then(|v| v.as_str())
            .unwrap_or("Highlight");
        let confidence = c.get("confidence").and_then(|v| v.as_f64());
        let composite_score = c.get("composite_score").and_then(|v| v.as_f64());
        let clip_path = c.get("clip_path").and_then(|v| v.as_str()).map(|s| s.to_string());
        let edited_clip_path = c.get("edited_clip_path").and_then(|v| v.as_str()).map(|s| s.to_string());
        let transcript = c.get("transcript").and_then(|v| v.as_str()).map(|s| s.to_string());
        let transcript_segments = c.get("transcript_segments").and_then(|v| {
            if v.is_string() {
                v.as_str().map(|s| s.to_string())
            } else if v.is_array() {
                serde_json::to_string(v).ok()
            } else {
                None
            }
        });
        let rationale = c.get("rationale").and_then(|v| v.as_str()).map(|s| s.to_string());
        let format_recommendation = c.get("format_recommendation").and_then(|v| v.as_str()).map(|s| s.to_string());
        let collection_theme = c.get("collection_theme").and_then(|v| v.as_str()).map(|s| s.to_string());
        let mood_scores = c.get("mood_scores").and_then(|v| {
            if v.is_string() {
                v.as_str().map(|s| s.to_string())
            } else if v.is_object() {
                serde_json::to_string(v).ok()
            } else {
                None
            }
        });
        let clip_status = if composite_score.is_some() { "scored" } else { "detected" };

        let clip = clipper::clips::Clip {
            id: clip_id.clone(),
            session_id: None,
            game_id: resolved_game_id.clone(),
            source_video: video_path.clone(),
            clip_path,
            edited_clip_path,
            start_time_ms,
            end_time_ms,
            duration_ms: Some(duration_ms),
            status: clip_status.to_string(),
            composite_score,
            decima_confidence: confidence,
            thumbnail_path: None,
            title: Some(title.to_string()),
            transcript,
            transcript_segments,
            rationale,
            mood_scores,
            format_recommendation,
            collection_theme,
            created_at: chrono::Utc::now().to_rfc3339(),
            medal_event_count: None,
        };
        if let Err(e) = clipper::clips::create_clip(&state.db, &clip) {
            log::warn!("Failed to create clip for candidate at {}ms: {}", timestamp_ms, e);
            continue;
        }

        if let Some(sigs) = c.get("signals").and_then(|v| v.as_array()) {
            for sig in sigs {
                let cs = clipper::clips::ClipSignal {
                    id: uuid::Uuid::new_v4().to_string(),
                    clip_id: clip_id.clone(),
                    signal_type: sig.get("signal_type").and_then(|v| v.as_str()).unwrap_or("event").to_string(),
                    signal_value: sig.get("signal_value").and_then(|v| v.as_f64()).unwrap_or(0.5),
                    signal_data: sig.get("signal_data").and_then(|v| v.as_str()).map(|s| s.to_string()),
                    timestamp_ms: sig.get("timestamp_ms").and_then(|v| v.as_i64()).unwrap_or(timestamp_ms),
                };
                let _ = clipper::clips::store_clip_signal(&state.db, &cs);
            }
        }
    }

    {
        let conn = state.db.conn()?;
        conn.execute(
            "UPDATE processing_jobs SET status = 'done', progress = 1.0, clips_found = ?1, stage_detail = 'Complete', device = COALESCE(?2, device), completed_at = datetime('now') WHERE id = ?3",
            rusqlite::params![candidates as i64, device_str.as_deref(), &job_id],
        ).map_err(|e| format!("DB error: {}", e))?;
    }

    let _ = state.app_handle.emit(
        "processing-progress",
        serde_json::json!({
            "id": &job_id,
            "source_video": &video_path,
            "game_id": &resolved_game_id,
            "status": "done",
            "stage": "done",
            "progress": 1.0,
            "clips_found": candidates,
            "stage_detail": "Complete",
            "device": device_str,
            "error": serde_json::Value::Null,
        }),
    );

    Ok(serde_json::json!({
        "job_id": job_id,
        "game_id": resolved_game_id,
        "candidates": candidates,
        "device": device_str,
        "result": result,
    }))
}

#[tauri::command]
async fn cancel_processing_job(
    job_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    if let Ok(mut cmap) = cancelled_detect_jobs().lock() {
        cmap.insert(job_id.clone(), std::time::Instant::now());
    }

    let task_id = active_detect_tasks()
        .lock()
        .ok()
        .and_then(|map| map.get(&job_id).map(|(tid, _)| tid.clone()))
        .filter(|tid| !tid.is_empty());

    let mut sidecar_signalled = false;
    if let (Some(tid), Some(sidecar)) = (task_id, SIDECAR_STATE.get()) {
        let cancel_path = format!("/detect/cancel/{}", tid);
        if clipper::sidecar::sidecar_request(sidecar, "POST", &cancel_path, None)
            .await
            .is_ok()
        {
            sidecar_signalled = true;
        }
    }

    if sidecar_signalled {
        if let Ok(conn) = state.db.conn() {
            let _ = conn.execute(
                "UPDATE processing_jobs SET stage_detail = 'Cancelling...' WHERE id = ?1 AND status NOT IN ('done', 'failed')",
                rusqlite::params![&job_id],
            );
        }
        let _ = state.app_handle.emit(
            "processing-progress",
            serde_json::json!({
                "id": &job_id,
                "status": "detecting",
                "stage_detail": "Cancelling...",
            }),
        );
    } else {
        // Job is not running on the sidecar (queued / orphaned / restarted) — finalize immediately.
        // Keep `job_id` in `cancelled_detect_jobs` so any queued batch task waiting on the semaphore skips it!
        if let Ok(mut map) = active_detect_tasks().lock() {
            map.remove(&job_id);
        }
        mark_job_cancelled_in_db(&state.db, &job_id);
        let _ = state.app_handle.emit(
            "processing-progress",
            serde_json::json!({
                "id": &job_id,
                "status": "failed",
                "stage": "failed",
                "stage_detail": "Cancelled by user",
                "error": "Cancelled by user",
            }),
        );
    }
    Ok(())
}

#[tauri::command]
async fn get_processing_jobs(
    state: tauri::State<'_, AppState>,
) -> Result<Vec<serde_json::Value>, String> {
    let conn = state.db.conn()?;
    let mut stmt = conn.prepare(
        "SELECT id, source_video, game_id, status, progress, clips_found, clips_approved, error, stage_detail, device, started_at, completed_at, created_at \
         FROM processing_jobs ORDER BY created_at DESC LIMIT 200"
    ).map_err(|e| format!("DB error: {}", e))?;

    let jobs = stmt.query_map([], |row| {
        Ok(serde_json::json!({
            "id": row.get::<_, String>(0)?,
            "source_video": row.get::<_, String>(1)?,
            "game_id": row.get::<_, Option<String>>(2)?,
            "status": row.get::<_, String>(3)?,
            "progress": row.get::<_, f64>(4)?,
            "clips_found": row.get::<_, i64>(5)?,
            "clips_approved": row.get::<_, i64>(6)?,
            "error": row.get::<_, Option<String>>(7)?,
            "stage_detail": row.get::<_, Option<String>>(8)?,
            "device": row.get::<_, Option<String>>(9)?,
            "started_at": row.get::<_, Option<String>>(10)?,
            "completed_at": row.get::<_, Option<String>>(11)?,
            "created_at": row.get::<_, String>(12)?,
        }))
    }).map_err(|e| format!("Query error: {}", e))?
    .filter_map(|r| r.ok())
    .collect();

    Ok(jobs)
}

#[tauri::command]
fn get_clipper_config(
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let ollama_url = read_string_pref(&state.db, "ollama_url", "http://localhost:11434");
    let postiz_url = read_string_pref(&state.db, "postiz_url", "https://api.postiz.com");
    let postiz_api_key = read_string_pref(&state.db, "postiz_api_key", "");
    let giphy_api_key = read_string_pref(&state.db, "giphy_api_key", "");
    let scrapebadger_api_key = read_string_pref(&state.db, "scrapebadger_api_key", "");
    let scrapebadger_base_url = {
        let v = read_string_pref(&state.db, "scrapebadger_base_url", "https://scrapebadger.com");
        if v.trim().is_empty() { "https://scrapebadger.com".to_string() } else { v }
    };
    let freesound_api_key = read_string_pref(&state.db, "freesound_api_key", "");
    let active_skill = read_string_pref(&state.db, "active_skill", "default-gaming");
    let vision_model = read_string_pref(&state.db, "vision_model", "");
    let parallel_workers = default_parallel_workers(&state.db);
    let watch_folders = load_watch_folders(&state.db);
    let smart_whisper = read_bool_pref(&state.db, "smart_whisper", true);
    let auto_pause_while_gaming = read_bool_pref(&state.db, "auto_pause_while_gaming", false);
    let auto_evolve_skills = read_bool_pref(&state.db, "auto_evolve_skills", true);
    let auto_stickers_sfx = read_bool_pref(&state.db, "auto_stickers_sfx", true);
    let queue_paused = QUEUE_PAUSED.load(std::sync::atomic::Ordering::SeqCst);

    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let (local_stickers_dir, local_sfx_dir, local_music_dir, local_vfx_dir) =
        ensure_native_asset_dirs(&app_data_dir);

    Ok(serde_json::json!({
        "ollama_url": ollama_url,
        "postiz_url": postiz_url,
        "postiz_api_key": postiz_api_key,
        "giphy_api_key": giphy_api_key,
        "scrapebadger_api_key": scrapebadger_api_key,
        "scrapebadger_base_url": scrapebadger_base_url,
        "freesound_api_key": freesound_api_key,
        "active_skill": active_skill,
        "parallel_workers": parallel_workers,
        "smart_whisper": smart_whisper,
        "auto_pause_while_gaming": auto_pause_while_gaming,
        "auto_evolve_skills": auto_evolve_skills,
        "auto_stickers_sfx": auto_stickers_sfx,
        "vision_model": vision_model,
        "local_stickers_dir": local_stickers_dir.to_string_lossy().to_string(),
        "local_sfx_dir": local_sfx_dir.to_string_lossy().to_string(),
        "local_music_dir": local_music_dir.to_string_lossy().to_string(),
        "local_vfx_dir": local_vfx_dir.to_string_lossy().to_string(),
        "queue_paused": queue_paused,
        "watch_folders": watch_folders,
        "ai_provider": read_ai_provider_pref(&state.db),
        "gemini_api_key": read_string_pref(&state.db, "gemini_api_key", ""),
        "gemini_model": read_gemini_model_pref(&state.db),
        "whop_api_key": read_string_pref(&state.db, "whop_api_key", ""),
        "whop_company_id": read_string_pref(&state.db, "whop_company_id", ""),
    }))
}

#[tauri::command]
fn set_clipper_config(
    key: String,
    value: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    let value = if key == "ai_provider" {
        normalize_ai_provider(&value)
            .ok_or_else(|| format!("ai_provider must be one of {:?}, got '{}'", AI_PROVIDERS, value))?
    } else {
        value
    };
    {
        let conn = state.db.conn()?;
        conn.execute(
            "INSERT OR REPLACE INTO user_preferences (key, value, updated_at) VALUES (?1, ?2, datetime('now'))",
            rusqlite::params![&key, &value],
        )
        .map_err(|e| format!("DB error: {}", e))?;

        if key == "watch_folders" {
            let _ = conn.execute(
                "INSERT INTO recording_config (id, watch_folders) VALUES ('default', ?1) \
                 ON CONFLICT(id) DO UPDATE SET watch_folders = excluded.watch_folders",
                rusqlite::params![&value],
            );
        }
    }

    if key == "watch_folders" {
        reload_file_watcher(state.app_handle.clone());
    }
    Ok(())
}

#[tauri::command]
async fn scan_watch_folders(
    state: tauri::State<'_, AppState>,
) -> Result<Vec<clipper::watcher::ScannedVideo>, String> {
    let folders = load_watch_folders(&state.db);
    let processed_paths: std::collections::HashSet<String> = {
        let conn = state.db.conn()?;
        let mut stmt = conn
            .prepare("SELECT DISTINCT source_video FROM clips UNION SELECT DISTINCT source_video FROM processing_jobs WHERE status = 'done'")
            .map_err(|e| format!("DB error: {}", e))?;
        let rows = stmt
            .query_map([], |r| r.get::<_, String>(0))
            .map_err(|e| format!("Query error: {}", e))?;
        rows.flatten().map(|s| s.to_lowercase()).collect()
    };

    let mut videos = tokio::task::spawn_blocking(move || {
        clipper::watcher::scan_folders_recursive(&folders, 4)
    })
    .await
    .map_err(|e| e.to_string())?;

    for v in &mut videos {
        v.already_processed = processed_paths.contains(&v.path.to_lowercase());
    }
    Ok(videos)
}

#[tauri::command]
async fn process_batch_videos(
    video_paths: Vec<String>,
    max_concurrency: Option<usize>,
    skill_id: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let default_workers = default_parallel_workers(&state.db);
    let concurrency = max_concurrency.unwrap_or(default_workers).clamp(1, 4);

    let mut unique_paths: Vec<String> = Vec::new();
    let mut seen: std::collections::HashSet<String> = std::collections::HashSet::new();
    for p in video_paths {
        let trimmed = p.trim().to_string();
        if !trimmed.is_empty() && std::path::Path::new(&trimmed).exists() && seen.insert(trimmed.to_lowercase()) {
            unique_paths.push(trimmed);
        }
    }

    sort_video_paths_shortest_first(&mut unique_paths);

    // Immediately insert EVERY video into `processing_jobs` as `queued` in SJF order so the Processing UI
    // displays the entire queue right away instead of hiding videos waiting for a worker slot.
    let mut queued_entries: Vec<(String, String, Option<String>)> = Vec::with_capacity(unique_paths.len());
    {
        let conn = state.db.conn()?;
        for vp in &unique_paths {
            let jid = uuid::Uuid::new_v4().to_string();
            let resolved_gid = clipper::clips::infer_game_from_path(vp);
            conn.execute(
                "INSERT INTO processing_jobs (id, source_video, game_id, status, progress, stage_detail) \
                 VALUES (?1, ?2, ?3, 'queued', 0.0, 'Queued (waiting for worker slot)')",
                rusqlite::params![&jid, vp, &resolved_gid],
            )
            .map_err(|e| format!("DB error: {}", e))?;
            queued_entries.push((jid, vp.clone(), resolved_gid));
        }
    }

    for (jid, vp, gid) in &queued_entries {
        let _ = state.app_handle.emit(
            "processing-progress",
            serde_json::json!({
                "id": jid,
                "source_video": vp,
                "game_id": gid,
                "status": "queued",
                "stage": "queued",
                "progress": 0.0,
                "clips_found": 0,
                "stage_detail": "Queued (waiting for worker slot)",
                "device": serde_json::Value::Null,
                "elapsed_s": 0.0,
                "error": serde_json::Value::Null,
            }),
        );
    }

    let queued = queued_entries.len();
    let job_ids: Vec<String> = queued_entries.iter().map(|(id, _, _)| id.clone()).collect();
    let sem = std::sync::Arc::new(tokio::sync::Semaphore::new(concurrency));
    let app_handle = state.app_handle.clone();

    for (job_id, vp, gid) in queued_entries {
        let permit_sem = sem.clone();
        let h = app_handle.clone();
        let sk = skill_id.clone();
        tauri::async_runtime::spawn(async move {
            let Ok(_permit) = permit_sem.acquire_owned().await else {
                return;
            };
            // Check cancellation before pause loop
            {
                let st = h.state::<AppState>();
                if is_job_cancelled(&st.db, &job_id) {
                    if let Ok(mut cmap) = cancelled_detect_jobs().lock() {
                        cmap.remove(&job_id);
                    }
                    mark_job_cancelled_in_db(&st.db, &job_id);
                    return;
                }
            }
            // Respect manual Queue Pause and optional Auto-Pause While Gaming before starting each video
            loop {
                {
                    let st = h.state::<AppState>();
                    if is_job_cancelled(&st.db, &job_id) {
                        if let Ok(mut cmap) = cancelled_detect_jobs().lock() {
                            cmap.remove(&job_id);
                        }
                        mark_job_cancelled_in_db(&st.db, &job_id);
                        return;
                    }
                }
                let manual_paused = QUEUE_PAUSED.load(std::sync::atomic::Ordering::SeqCst);
                let auto_pause_enabled = {
                    let st = h.state::<AppState>();
                    read_bool_pref(&st.db, "auto_pause_while_gaming", false)
                };
                let game_active = if !manual_paused && auto_pause_enabled {
                    tokio::task::spawn_blocking(|| vision::game_detect::detect_running_game().is_some())
                        .await
                        .unwrap_or(false)
                } else {
                    false
                };
                if !manual_paused && !game_active {
                    break;
                }
                tokio::time::sleep(std::time::Duration::from_secs(1)).await;
            }
            if let Err(e) = execute_video_processing(h, vp.clone(), gid, sk, Some(job_id)).await {
                log::warn!("Batch processing skipped/failed for {}: {}", vp, e);
            }
        });
    }

    Ok(serde_json::json!({
        "queued": queued,
        "job_ids": job_ids,
        "concurrency": concurrency,
        "ordered": "shortest_first",
    }))
}

#[tauri::command]
async fn pause_processing_queue(state: tauri::State<'_, AppState>) -> Result<serde_json::Value, String> {
    QUEUE_PAUSED.store(true, std::sync::atomic::Ordering::SeqCst);
    let status = get_queue_control_status(state.clone()).await?;
    let _ = state.app_handle.emit("queue-control-changed", &status);
    Ok(status)
}

#[tauri::command]
async fn resume_processing_queue(state: tauri::State<'_, AppState>) -> Result<serde_json::Value, String> {
    QUEUE_PAUSED.store(false, std::sync::atomic::Ordering::SeqCst);
    let status = get_queue_control_status(state.clone()).await?;
    let _ = state.app_handle.emit("queue-control-changed", &status);
    Ok(status)
}

#[tauri::command]
async fn get_queue_control_status(state: tauri::State<'_, AppState>) -> Result<serde_json::Value, String> {
    let paused = QUEUE_PAUSED.load(std::sync::atomic::Ordering::SeqCst);
    let auto_pause_while_gaming = read_bool_pref(&state.db, "auto_pause_while_gaming", false);
    let game_running = if auto_pause_while_gaming {
        tokio::task::spawn_blocking(|| vision::game_detect::detect_running_game().is_some())
            .await
            .unwrap_or(false)
    } else {
        false
    };
    Ok(serde_json::json!({
        "paused": paused,
        "auto_pause_while_gaming": auto_pause_while_gaming,
        "game_running": game_running,
        "effectively_paused": paused || (auto_pause_while_gaming && game_running),
    }))
}

#[tauri::command]
async fn scan_and_process_watch_folders(
    max_concurrency: Option<usize>,
    skill_id: Option<String>,
    include_processed: Option<bool>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let scanned = scan_watch_folders(state.clone()).await?;
    let inc = include_processed.unwrap_or(false);
    let to_process: Vec<String> = scanned
        .into_iter()
        .filter(|v| inc || !v.already_processed)
        .map(|v| v.path)
        .collect();
    if to_process.is_empty() {
        return Ok(serde_json::json!({
            "queued": 0,
            "concurrency": max_concurrency.unwrap_or_else(|| default_parallel_workers(&state.db)).clamp(1, 4),
        }));
    }
    process_batch_videos(to_process, max_concurrency, skill_id, state).await
}

#[tauri::command]
fn list_processing_skills(state: tauri::State<'_, AppState>) -> Result<Vec<clipper::skills::ProcessingSkill>, String> {
    let dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    Ok(clipper::skills::list_skills(&dir))
}

#[tauri::command]
fn save_processing_skill(
    id: String,
    content: String,
    state: tauri::State<'_, AppState>,
) -> Result<clipper::skills::ProcessingSkill, String> {
    let dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    clipper::skills::save_skill(&dir, &id, &content)
}

#[tauri::command]
fn delete_processing_skill(id: String, state: tauri::State<'_, AppState>) -> Result<(), String> {
    let dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    clipper::skills::delete_skill(&dir, &id)
}

#[tauri::command]
fn shell_open(path: String) -> Result<(), String> {
    let target = path.trim();
    if target.eq_ignore_ascii_case("cleanmgr") {
        #[cfg(target_os = "windows")]
        {
            std::process::Command::new("cleanmgr.exe")
                .spawn()
                .map_err(|e| format!("Failed to open Disk Cleanup: {}", e))?;
            return Ok(());
        }
        #[cfg(not(target_os = "windows"))]
        return Err("Disk Cleanup is only available on Windows".to_string());
    }
    let p = std::path::Path::new(target);
    if !p.exists() {
        return Err(format!("Path does not exist: {}", target));
    }
    #[cfg(target_os = "windows")]
    {
        std::process::Command::new("explorer.exe")
            .arg(target)
            .spawn()
            .map_err(|e| format!("Failed to open path: {}", e))?;
        Ok(())
    }
    #[cfg(not(target_os = "windows"))]
    {
        Err("Open path only supported on Windows".to_string())
    }
}

#[tauri::command]
async fn proxy_freesound(query: String, api_key: String) -> Result<serde_json::Value, String> {
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(10))
        .build()
        .map_err(|e| e.to_string())?;
    let url = format!(
        "https://freesound.org/apiv2/search/text/?query={}&fields=id,name,username,duration,previews&page_size=20&token={}",
        urlencoding::encode(if query.trim().is_empty() { "gaming sfx" } else { query.trim() }),
        urlencoding::encode(&api_key),
    );
    let resp = client
        .get(&url)
        .send()
        .await
        .map_err(|e| format!("Freesound error: {}", e))?;
    if !resp.status().is_success() {
        let status = resp.status();
        let text = resp.text().await.unwrap_or_default();
        return Err(format!("Freesound returned {}: {}", status, text));
    }
    resp.json::<serde_json::Value>()
        .await
        .map_err(|e| format!("Parse error: {}", e))
}

#[tauri::command]
async fn unload_ai_resources(state: tauri::State<'_, AppState>) -> Result<serde_json::Value, String> {
    let ollama_url = state
        .db
        .conn()
        .ok()
        .and_then(|conn| {
            conn.query_row(
                "SELECT value FROM user_preferences WHERE key = 'ollama_url'",
                [],
                |row| row.get::<_, String>(0),
            )
            .ok()
        })
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| "http://localhost:11434".to_string());

    let mut sidecar_result = serde_json::json!({"status": "skipped"});
    if let Some(sidecar) = SIDECAR_STATE.get() {
        if let Ok(res) = clipper::sidecar::sidecar_request(
            sidecar,
            "POST",
            "/cleanup",
            Some(serde_json::json!({ "ollama_url": ollama_url })),
        )
        .await
        {
            sidecar_result = res;
        }
    }
    Ok(sidecar_result)
}

#[tauri::command]
fn get_log_path(state: tauri::State<'_, AppState>) -> Result<String, String> {
    let dir = state.app_handle.path().app_data_dir()
        .map_err(|e| format!("Path error: {}", e))?;
    let log_path = dir.join("gamepilot.log");
    Ok(log_path.to_string_lossy().to_string())
}

#[tauri::command]
fn delete_processing_job(job_id: String, state: tauri::State<'_, AppState>) -> Result<(), String> {
    let conn = state.db.conn()?;
    conn.execute("DELETE FROM processing_jobs WHERE id = ?1", rusqlite::params![job_id])
        .map_err(|e| format!("DB error: {}", e))?;
    Ok(())
}

#[tauri::command]
fn clear_completed_jobs(state: tauri::State<'_, AppState>) -> Result<u64, String> {
    let conn = state.db.conn()?;
    let count = conn.execute("DELETE FROM processing_jobs WHERE status IN ('done', 'failed')", [])
        .map_err(|e| format!("DB error: {}", e))?;
    Ok(count as u64)
}

fn clear_processing_queue_inner(db: &db::Database, scope: &str) -> Result<usize, String> {
    let conn = db.conn()?;
    let count = match scope.trim().to_lowercase().as_str() {
        "queued" => conn.execute("DELETE FROM processing_jobs WHERE status = 'queued'", []),
        "completed" => conn.execute(
            "DELETE FROM processing_jobs WHERE status IN ('done', 'completed')",
            [],
        ),
        "failed" => conn.execute("DELETE FROM processing_jobs WHERE status = 'failed'", []),
        "all" => conn.execute("DELETE FROM processing_jobs", []),
        other => {
            return Err(format!(
                "Invalid processing queue scope '{}'. Expected 'queued', 'completed', 'failed', or 'all'.",
                other
            ));
        }
    }
    .map_err(|e| format!("DB error: {}", e))?;
    Ok(count)
}

#[tauri::command]
fn clear_processing_queue(
    scope: String,
    state: tauri::State<'_, AppState>,
) -> Result<usize, String> {
    clear_processing_queue_inner(&state.db, &scope)
}

#[tauri::command]
async fn restart_sidecar_cmd() -> Result<(), String> {
    let state = SIDECAR_STATE.get().ok_or("Clip processing is initializing. Try again in a moment.")?;
    clipper::sidecar::restart_sidecar(state).await
}

#[tauri::command]
async fn connect_sidecar(port: u16) -> Result<(), String> {
    let state = SIDECAR_STATE.get().ok_or("Clip processing is initializing. Try again in a moment.")?;
    let url = format!("http://127.0.0.1:{}/health", port);
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(3))
        .build().map_err(|e| e.to_string())?;
    let resp = client.get(&url).send().await
        .map_err(|_| format!("Cannot reach sidecar on port {}", port))?;
    if !resp.status().is_success() {
        return Err(format!("Sidecar on port {} returned {}", port, resp.status()));
    }
    let handshake = clipper::sidecar::SidecarHandshake {
        port,
        token: String::new(),
        pid: 0,
        version: "manual".to_string(),
    };
    *state.handshake.lock().await = Some(handshake);
    *state.last_error.lock().await = None;
    log::info!("Manually connected to sidecar on port {}", port);
    Ok(())
}

#[tauri::command]
fn save_composition(clip_id: String, composition_json: String, recipe_id: Option<String>, state: tauri::State<'_, AppState>) -> Result<String, String> {
    let conn = state.db.conn()?;
    let id = uuid::Uuid::new_v4().to_string();
    conn.execute(
        "INSERT OR REPLACE INTO compositions (id, clip_id, recipe_id, composition_json, updated_at) VALUES (?1, ?2, ?3, ?4, datetime('now'))",
        rusqlite::params![id, clip_id, recipe_id, composition_json],
    ).map_err(|e| format!("DB error: {}", e))?;
    Ok(id)
}

#[tauri::command]
fn load_composition(clip_id: String, state: tauri::State<'_, AppState>) -> Result<Option<serde_json::Value>, String> {
    let conn = state.db.conn()?;
    let result = conn.query_row(
        "SELECT id, clip_id, recipe_id, composition_json, created_at, updated_at FROM compositions WHERE clip_id = ?1 ORDER BY updated_at DESC LIMIT 1",
        rusqlite::params![clip_id],
        |row| {
            Ok(serde_json::json!({
                "id": row.get::<_, String>(0)?,
                "clip_id": row.get::<_, String>(1)?,
                "recipe_id": row.get::<_, Option<String>>(2)?,
                "composition_json": row.get::<_, String>(3)?,
                "created_at": row.get::<_, String>(4)?,
                "updated_at": row.get::<_, String>(5)?,
            }))
        },
    );
    match result {
        Ok(v) => Ok(Some(v)),
        Err(rusqlite::Error::QueryReturnedNoRows) => Ok(None),
        Err(e) => Err(format!("DB error: {}", e)),
    }
}

#[tauri::command]
fn get_clip_signals(clip_id: String, state: tauri::State<'_, AppState>) -> Result<Vec<serde_json::Value>, String> {
    let conn = state.db.conn()?;
    let mut stmt = conn.prepare(
        "SELECT id, signal_type, signal_value, signal_data, timestamp_ms FROM clip_signals WHERE clip_id = ?1 ORDER BY timestamp_ms"
    ).map_err(|e| format!("DB error: {}", e))?;
    let signals = stmt.query_map(rusqlite::params![clip_id], |row| {
        Ok(serde_json::json!({
            "id": row.get::<_, String>(0)?,
            "signal_type": row.get::<_, String>(1)?,
            "signal_value": row.get::<_, f64>(2)?,
            "signal_data": row.get::<_, Option<String>>(3)?,
            "timestamp_ms": row.get::<_, i64>(4)?,
        }))
    }).map_err(|e| format!("Query error: {}", e))?
    .filter_map(|r| r.ok())
    .collect();
    Ok(signals)
}

#[tauri::command]
fn get_distribution_history(state: tauri::State<'_, AppState>) -> Result<Vec<serde_json::Value>, String> {
    let conn = state.db.conn()?;
    let mut stmt = conn.prepare(
        "SELECT dl.id, dl.clip_id, dl.platform, dl.status, dl.scheduled_at, dl.posted_at, dl.engagement_data, c.title, dl.postiz_post_id \
         FROM distribution_log dl LEFT JOIN clips c ON c.id = dl.clip_id \
         ORDER BY COALESCE(dl.posted_at, dl.scheduled_at) DESC LIMIT 100"
    ).map_err(|e| format!("DB error: {}", e))?;
    let entries = stmt.query_map([], |row| {
        Ok(serde_json::json!({
            "id": row.get::<_, String>(0)?,
            "clip_id": row.get::<_, String>(1)?,
            "platform": row.get::<_, String>(2)?,
            "status": row.get::<_, String>(3)?,
            "scheduled_at": row.get::<_, Option<String>>(4)?,
            "posted_at": row.get::<_, Option<String>>(5)?,
            "engagement_data": row.get::<_, Option<String>>(6)?,
            "clip_title": row.get::<_, Option<String>>(7)?,
            "postiz_post_id": row.get::<_, Option<String>>(8)?,
        }))
    }).map_err(|e| format!("Query error: {}", e))?
    .filter_map(|r| r.ok())
    .collect();
    Ok(entries)
}

#[tauri::command]
async fn schedule_post(
    clip_id: String,
    platform: String,
    scheduled_at: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<String, String> {
    let id = uuid::Uuid::new_v4().to_string();
    let status = if scheduled_at.is_some() { "scheduled" } else { "pending" };
    let conn = state.db.conn()?;
    conn.execute(
        "INSERT INTO distribution_log (id, clip_id, platform, status, scheduled_at) VALUES (?1, ?2, ?3, ?4, ?5)",
        rusqlite::params![id, clip_id, platform, status, scheduled_at],
    ).map_err(|e| format!("DB error: {}", e))?;
    Ok(id)
}

#[tauri::command]
async fn delete_distribution_entry(
    entry_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let existing = {
        let conn = state.db.conn()?;
        clipper::distribution::get_distribution_entry(&conn, &entry_id)?
    };
    let mut postiz_deleted = false;
    if let Some(ref entry) = existing {
        if let Some(ref pid) = entry.postiz_post_id {
            let api_key = read_string_pref(&state.db, "postiz_api_key", "");
            if !api_key.trim().is_empty() && !pid.trim().is_empty() {
                let postiz_url =
                    read_string_pref(&state.db, "postiz_url", "https://api.postiz.com");
                match clipper::distribution::delete_postiz_post(&postiz_url, &api_key, pid).await {
                    Ok(()) => postiz_deleted = true,
                    Err(e) => {
                        log::warn!(
                            "Best-effort Postiz DELETE failed for entry {} (postiz_post_id={}): {}",
                            entry_id,
                            pid,
                            e
                        );
                    }
                }
            }
        }
    }
    let deleted = {
        let conn = state.db.conn()?;
        clipper::distribution::delete_distribution_entry(&conn, &entry_id)?
    };
    Ok(serde_json::json!({
        "deleted": deleted,
        "postiz_deleted": postiz_deleted,
    }))
}

#[tauri::command]
fn update_distribution_entry(
    entry_id: String,
    scheduled_at: Option<String>,
    status: Option<String>,
    platform: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<clipper::distribution::DistributionEntry, String> {
    let conn = state.db.conn()?;
    clipper::distribution::update_distribution_entry(
        &conn,
        &entry_id,
        scheduled_at,
        status,
        platform,
    )
}

#[tauri::command]
fn clear_distribution_queue(
    scope: String,
    state: tauri::State<'_, AppState>,
) -> Result<usize, String> {
    let conn = state.db.conn()?;
    clipper::distribution::clear_distribution_queue(&conn, &scope)
}

#[tauri::command]
async fn export_clip(
    video_path: String,
    start_ms: i64,
    end_ms: i64,
    output_path: String,
    vertical_crop: bool,
    burn_captions: bool,
    extra_options: Option<serde_json::Value>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let sidecar = SIDECAR_STATE.get().ok_or("Clip processing unavailable. Check Settings for status.")?;
    let mut body = serde_json::json!({
        "video_path": video_path,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "output_path": output_path,
        "vertical_crop": vertical_crop,
        "burn_captions": burn_captions,
    });
    if let (Some(obj), Some(extra)) = (body.as_object_mut(), extra_options.as_ref().and_then(|v| v.as_object())) {
        for (k, v) in extra {
            obj.insert(k.clone(), v.clone());
        }
    }
    inject_speaker_profiles_if_missing(&mut body, &state.db);
    let sidecar_clone = sidecar.clone();
    tokio::task::spawn(async move {
        clipper::sidecar::sidecar_request(&sidecar_clone, "POST", "/process", Some(body)).await
    }).await.map_err(|e| format!("Task error: {}", e))?
}

#[tauri::command]
async fn get_clip_audio_tracks(
    clip_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let sidecar = SIDECAR_STATE.get().ok_or("Clip processing unavailable. Check Settings for status.")?;
    let clip = clipper::clips::get_clip(&state.db, &clip_id)?;
    let tracks_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."))
        .join("clips")
        .join("tracks");
    let _ = std::fs::create_dir_all(&tracks_dir);

    let body = serde_json::json!({
        "video_path": clip.source_video,
        "start_ms": clip.start_time_ms,
        "end_ms": clip.end_time_ms,
        "output_dir": tracks_dir.to_string_lossy().to_string(),
        "clip_id": clip.id,
    });
    let sidecar_clone = sidecar.clone();
    tokio::task::spawn(async move {
        clipper::sidecar::sidecar_request(&sidecar_clone, "POST", "/audio-tracks", Some(body)).await
    }).await.map_err(|e| format!("Task error: {}", e))?
}

#[tauri::command]
async fn render_clip_preview(
    mut options: serde_json::Value,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let sidecar = SIDECAR_STATE.get().ok_or("Clip processing unavailable. Check Settings for status.")?;
    inject_speaker_profiles_if_missing(&mut options, &state.db);
    let sidecar_clone = sidecar.clone();
    tokio::task::spawn(async move {
        clipper::sidecar::sidecar_request(&sidecar_clone, "POST", "/render-preview", Some(options)).await
    }).await.map_err(|e| format!("Task error: {}", e))?
}

#[tauri::command]
async fn generate_ai_edit(
    clip_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let sidecar = SIDECAR_STATE.get().ok_or("Clip processing unavailable. Check Settings for status.")?;
    let clip = clipper::clips::get_clip(&state.db, &clip_id)?;
    let out_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."))
        .join("clips");
    let _ = std::fs::create_dir_all(&out_dir);
    let out_path = out_dir.join(format!("{}_ai_edit.mp4", clip.id));

    let plan = clip
        .rationale
        .as_deref()
        .and_then(|r| serde_json::from_str::<serde_json::Value>(r).ok())
        .and_then(|v| v.get("edit_plan").cloned())
        .unwrap_or_else(|| serde_json::json!({}));

    let segments = clip
        .transcript_segments
        .as_deref()
        .and_then(|s| serde_json::from_str::<serde_json::Value>(s).ok())
        .unwrap_or_else(|| serde_json::json!([]));

    let dur_s = ((clip.end_time_ms - clip.start_time_ms).max(1000) as f64) / 1000.0;
    let body = serde_json::json!({
        "video_path": clip.source_video,
        "start_ms": clip.start_time_ms,
        "end_ms": clip.end_time_ms,
        "output_path": out_path.to_string_lossy().to_string(),
        "vertical_crop": plan.get("vertical_crop").and_then(|v| v.as_bool()).unwrap_or(false),
        "burn_captions": plan.get("captions_on").and_then(|v| v.as_bool()).unwrap_or(true),
        "caption_style": plan.get("caption_style").and_then(|v| v.as_str()).unwrap_or("bold"),
        "caption_segments": segments,
        "speaker_profiles": load_speaker_profiles(&state.db),
        "voice_mod": plan.get("voice_mod").and_then(|v| v.as_str()).unwrap_or("none"),
        "transition": plan.get("transition").and_then(|v| v.as_str()).unwrap_or("fade"),
        "zoom_peak_s": if plan.get("zoom_peak").and_then(|v| v.as_bool()).unwrap_or(true) { Some(dur_s * 0.45) } else { None },
        "normalize_audio": true,
    });

    let sidecar_clone = sidecar.clone();
    let res = tokio::task::spawn(async move {
        clipper::sidecar::sidecar_request(&sidecar_clone, "POST", "/render-preview", Some(body)).await
    })
    .await
    .map_err(|e| format!("Task error: {}", e))??;

    let edited_path = res
        .get("preview_path")
        .and_then(|v| v.as_str())
        .ok_or("Sidecar did not return preview_path")?
        .to_string();
    clipper::clips::update_edited_clip_path(&state.db, &clip.id, &edited_path)?;

    Ok(serde_json::json!({
        "clip_id": clip.id,
        "edited_clip_path": edited_path,
    }))
}

#[tauri::command]
async fn generate_thumbnails(video_path: String) -> Result<serde_json::Value, String> {
    let sidecar = SIDECAR_STATE.get().ok_or("Clip processing unavailable. Check Settings for status.")?;
    let body = serde_json::json!({ "video_path": video_path });
    let sidecar_clone = sidecar.clone();
    tokio::task::spawn(async move {
        clipper::sidecar::sidecar_request(&sidecar_clone, "POST", "/thumbnail-strip", Some(body)).await
    }).await.map_err(|e| format!("Task error: {}", e))?
}

#[tauri::command]
async fn generate_viral_thumbnails(
    clip_id: String,
    hook_text: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let sidecar = SIDECAR_STATE.get().ok_or("Clip processing unavailable. Check Settings for status.")?;
    let clip = clipper::clips::get_clip(&state.db, &clip_id)?;

    let (video_path, start_ms, end_ms) = if std::path::Path::new(&clip.source_video).exists() {
        (clip.source_video.clone(), clip.start_time_ms, clip.end_time_ms)
    } else if let Some(p) = clip
        .edited_clip_path
        .as_deref()
        .filter(|p| std::path::Path::new(p).exists())
        .or_else(|| clip.clip_path.as_deref().filter(|p| std::path::Path::new(p).exists()))
    {
        let dur = clip
            .duration_ms
            .unwrap_or((clip.end_time_ms - clip.start_time_ms).max(1000));
        (p.to_string(), 0, dur)
    } else {
        (clip.source_video.clone(), clip.start_time_ms, clip.end_time_ms)
    };

    let thumb_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."))
        .join("clips")
        .join("thumbnails")
        .join(&clip.id);
    let _ = std::fs::create_dir_all(&thumb_dir);

    let ollama_url = {
        let v = read_string_pref(&state.db, "ollama_url", "http://localhost:11434");
        if v.trim().is_empty() {
            "http://localhost:11434".to_string()
        } else {
            v
        }
    };
    let clean_hook = hook_text
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());
    let game_label = format_game_label(clip.game_id.as_deref());

    let ollama_model = read_ollama_model_pref(&state.db);
    let body = serde_json::json!({
        "video_path": video_path,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "output_dir": thumb_dir.to_string_lossy().to_string(),
        "hook_text": clean_hook,
        "game_label": game_label,
        "ollama_url": ollama_url,
        "ollama_model": ollama_model,
        "clip_title": clip.title,
        "transcript": clip.transcript,
    });

    let sidecar_clone = sidecar.clone();
    let res = tokio::task::spawn(async move {
        clipper::sidecar::sidecar_request(&sidecar_clone, "POST", "/thumbnail/viral", Some(body)).await
    })
    .await
    .map_err(|e| format!("Task error: {}", e))??;

    let first_variant_path = res
        .get("variants")
        .and_then(|v| v.as_array())
        .and_then(|arr| arr.first())
        .and_then(|item| {
            item.get("path")
                .and_then(|p| p.as_str())
                .or_else(|| item.get("thumbnail_path").and_then(|p| p.as_str()))
                .or_else(|| item.as_str())
        })
        .map(|s| s.to_string());

    if let Some(ref thumb_path) = first_variant_path {
        if !thumb_path.trim().is_empty() {
            let _ = set_clip_thumbnail_in_db(&state.db, &clip.id, thumb_path);
        }
    }

    Ok(res)
}

#[tauri::command]
fn set_clip_thumbnail(
    clip_id: String,
    thumbnail_path: String,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    set_clip_thumbnail_in_db(&state.db, &clip_id, &thumbnail_path)
}

#[tauri::command]
async fn preview_effect(video_path: String, effect_type: String, preset: String) -> Result<serde_json::Value, String> {
    let sidecar = SIDECAR_STATE.get().ok_or("Clip processing unavailable. Check Settings for status.")?;
    let body = serde_json::json!({ "video_path": video_path, "effect_type": effect_type, "preset": preset });
    let sidecar_clone = sidecar.clone();
    tokio::task::spawn(async move {
        clipper::sidecar::sidecar_request(&sidecar_clone, "POST", "/preview-effect", Some(body)).await
    }).await.map_err(|e| format!("Task error: {}", e))?
}

#[tauri::command]
async fn get_model_status() -> Result<serde_json::Value, String> {
    let sidecar = SIDECAR_STATE.get().ok_or("Clip processing unavailable. Check Settings for status.")?;
    let sidecar_clone = sidecar.clone();
    tokio::task::spawn(async move {
        clipper::sidecar::sidecar_request(&sidecar_clone, "GET", "/models", None).await
    }).await.map_err(|e| format!("Task error: {}", e))?
}

#[tauri::command]
async fn download_model(model_name: String) -> Result<serde_json::Value, String> {
    let sidecar = SIDECAR_STATE.get().ok_or("Clip processing unavailable. Check Settings for status.")?;
    let body = serde_json::json!({ "model_name": model_name });
    let sidecar_clone = sidecar.clone();
    tokio::task::spawn(async move {
        clipper::sidecar::sidecar_request(&sidecar_clone, "POST", "/models/download", Some(body)).await
    }).await.map_err(|e| format!("Task error: {}", e))?
}

#[tauri::command]
async fn test_ollama(url: String) -> Result<serde_json::Value, String> {
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(5))
        .build().map_err(|e| e.to_string())?;
    let resp = client.get(format!("{}/api/tags", url))
        .send().await
        .map_err(|e| format!("Cannot reach Ollama: {}", e))?;
    resp.json::<serde_json::Value>().await
        .map_err(|e| format!("Invalid response: {}", e))
}

#[tauri::command]
async fn get_sfx_list() -> Result<serde_json::Value, String> {
    let sidecar = SIDECAR_STATE.get().ok_or("Clip processing is initializing. Try again in a moment.")?;
    let sidecar_clone = sidecar.clone();
    tokio::task::spawn(async move {
        clipper::sidecar::sidecar_request(&sidecar_clone, "GET", "/sfx", None).await
    }).await.map_err(|e| format!("Task error: {}", e))?
}

#[tauri::command]
async fn proxy_trending_sounds(api_key: String) -> Result<serde_json::Value, String> {
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(10))
        .build().map_err(|e| e.to_string())?;
    let resp = client.get("https://scrapebadger.com/v1/tiktok/trending/songs")
        .header("x-api-key", &api_key)
        .query(&[("limit", "20")])
        .send().await
        .map_err(|e| format!("ScrapeBadger error: {}", e))?;
    if !resp.status().is_success() {
        let status = resp.status();
        let text = resp.text().await.unwrap_or_default();
        return Err(format!("ScrapeBadger returned {}: {}", status, text));
    }
    resp.json::<serde_json::Value>().await
        .map_err(|e| format!("Parse error: {}", e))
}

#[tauri::command]
async fn check_postiz_status(
    postiz_url: String,
    api_key: String,
    state: tauri::State<'_, AppState>,
) -> Result<clipper::distribution::PostizSystemStatus, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let compose_dir = clipper::distribution::default_postiz_dir(&app_data_dir);
    let compose_exists = compose_dir.join("docker-compose.yml").exists();
    let api_base = clipper::distribution::normalize_postiz_api_base(&postiz_url);

    let (docker_installed, docker_running, local_container_running) =
        tokio::task::spawn_blocking(clipper::distribution::probe_docker_postiz)
            .await
            .unwrap_or((false, false, false));

    let (api_reachable, integrations, error) = if !api_key.trim().is_empty() {
        match clipper::distribution::fetch_integrations(&postiz_url, &api_key).await {
            Ok(list) => (true, list, None),
            Err(e) => (false, Vec::new(), Some(e)),
        }
    } else {
        (false, Vec::new(), None)
    };

    Ok(clipper::distribution::PostizSystemStatus {
        docker_installed,
        docker_running,
        local_container_running,
        compose_dir: compose_dir.to_string_lossy().to_string(),
        compose_exists,
        api_reachable,
        api_base,
        integrations,
        error,
    })
}

#[tauri::command]
fn generate_postiz_compose(state: tauri::State<'_, AppState>) -> Result<serde_json::Value, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let dir = clipper::distribution::default_postiz_dir(&app_data_dir);
    let compose_path = clipper::distribution::generate_self_hosted_compose(&dir)?;
    Ok(serde_json::json!({
        "dir": dir.to_string_lossy().to_string(),
        "compose_path": compose_path.to_string_lossy().to_string(),
        "url": "http://localhost:4007",
    }))
}

#[tauri::command]
async fn start_local_postiz(state: tauri::State<'_, AppState>) -> Result<serde_json::Value, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let out = tokio::task::spawn_blocking(move || {
        clipper::distribution::start_local_postiz_stack(&app_data_dir)
    })
    .await
    .map_err(|e| e.to_string())??;
    Ok(serde_json::json!({
        "status": "started",
        "url": "http://localhost:4007",
        "output": out,
    }))
}

#[tauri::command]
async fn stop_local_postiz(state: tauri::State<'_, AppState>) -> Result<serde_json::Value, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let out = tokio::task::spawn_blocking(move || {
        clipper::distribution::stop_local_postiz_stack(&app_data_dir)
    })
    .await
    .map_err(|e| e.to_string())??;
    Ok(serde_json::json!({
        "status": "stopped",
        "output": out,
    }))
}

#[tauri::command]
async fn fetch_postiz_integrations(
    postiz_url: String,
    api_key: String,
) -> Result<Vec<clipper::distribution::PostizIntegration>, String> {
    clipper::distribution::fetch_integrations(&postiz_url, &api_key).await
}

#[tauri::command]
async fn publish_clip_to_postiz(
    clip_id: String,
    use_ai_edit: bool,
    postiz_url: String,
    api_key: String,
    targets: Vec<clipper::distribution::PostizTarget>,
    title: String,
    content: String,
    post_type: String,
    schedule_date: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let clip = clipper::clips::get_clip(&state.db, &clip_id)?;
    let chosen_path = if use_ai_edit {
        clip.edited_clip_path
            .as_deref()
            .filter(|p| std::path::Path::new(p).exists())
            .or_else(|| clip.clip_path.as_deref().filter(|p| std::path::Path::new(p).exists()))
    } else {
        clip.clip_path
            .as_deref()
            .filter(|p| std::path::Path::new(p).exists())
            .or_else(|| clip.edited_clip_path.as_deref().filter(|p| std::path::Path::new(p).exists()))
    };

    let uploaded = match chosen_path {
        Some(p) => Some(
            clipper::distribution::upload_media_file(
                &postiz_url,
                &api_key,
                std::path::Path::new(p),
            )
            .await?,
        ),
        None => return Err("No rendered MP4 clip file found for this clip. Export or re-process it first.".to_string()),
    };

    let post_result = clipper::distribution::create_multi_platform_post(
        &postiz_url,
        &api_key,
        &targets,
        &title,
        &content,
        uploaded.as_ref(),
        &post_type,
        schedule_date.as_deref(),
    )
    .await?;

    let status_str = match post_type.as_str() {
        "now" => "posted",
        "draft" => "draft",
        _ => "scheduled",
    };
    let posted_at = if status_str == "posted" {
        Some(chrono::Utc::now().to_rfc3339())
    } else {
        None
    };

    if let Ok(conn) = state.db.conn() {
        for (idx, target) in targets.iter().enumerate() {
            let entry_id = uuid::Uuid::new_v4().to_string();
            let pz_id = clipper::distribution::extract_postiz_post_id(&post_result, idx);
            let _ = conn.execute(
                "INSERT INTO distribution_log (id, clip_id, platform, status, scheduled_at, posted_at, postiz_post_id) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
                rusqlite::params![
                    entry_id,
                    &clip.id,
                    &target.identifier,
                    status_str,
                    schedule_date,
                    posted_at,
                    pz_id,
                ],
            );
        }
        if status_str == "posted" {
            let _ = conn.execute(
                "UPDATE clips SET status = 'posted' WHERE id = ?1",
                rusqlite::params![&clip.id],
            );
        }
    }

    Ok(serde_json::json!({
        "uploaded": uploaded,
        "post_result": post_result,
        "channels_count": targets.len(),
        "status": status_str,
    }))
}

#[tauri::command]
async fn share_clip_to_discord(
    clip_id: String,
    use_ai_edit: bool,
    webhook_url: String,
    caption: String,
    auto_fit_discord: Option<bool>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let clip = clipper::clips::get_clip(&state.db, &clip_id)?;
    let chosen_path = if use_ai_edit {
        clip.edited_clip_path
            .as_deref()
            .filter(|p| std::path::Path::new(p).exists())
            .or_else(|| clip.clip_path.as_deref().filter(|p| std::path::Path::new(p).exists()))
    } else {
        clip.clip_path
            .as_deref()
            .filter(|p| std::path::Path::new(p).exists())
            .or_else(|| clip.edited_clip_path.as_deref().filter(|p| std::path::Path::new(p).exists()))
    }
    .map(PathBuf::from);

    // Optional Discord Auto-Fit (< 9.5 MB) re-encode via sidecar `/process`
    let mut temp_compressed: Option<PathBuf> = None;
    let upload_path = if auto_fit_discord.unwrap_or(true) {
        if let Some(ref p) = chosen_path {
            let size_bytes = std::fs::metadata(p).map(|m| m.len()).unwrap_or(0);
            if size_bytes > 9_500_000 {
                if let Some(sidecar) = SIDECAR_STATE.get() {
                    let tmp_out = std::env::temp_dir().join(format!(
                        "gamepilot_discord_fit_{}.mp4",
                        uuid::Uuid::new_v4()
                    ));
                    let dur_ms = clip.duration_ms.unwrap_or((clip.end_time_ms - clip.start_time_ms).max(5_000));
                    let body = serde_json::json!({
                        "video_path": p.to_string_lossy().to_string(),
                        "start_ms": 0,
                        "end_ms": dur_ms,
                        "output_path": tmp_out.to_string_lossy().to_string(),
                        "vertical_crop": false,
                        "burn_captions": false,
                        "discord_fit": true,
                        "normalize_audio": true,
                    });
                    if clipper::sidecar::sidecar_request(sidecar, "POST", "/process", Some(body))
                        .await
                        .is_ok()
                        && tmp_out.exists()
                    {
                        temp_compressed = Some(tmp_out.clone());
                        Some(tmp_out)
                    } else {
                        chosen_path.clone()
                    }
                } else {
                    chosen_path.clone()
                }
            } else {
                chosen_path.clone()
            }
        } else {
            None
        }
    } else {
        chosen_path.clone()
    };

    let title = clip.title.clone().unwrap_or_else(|| "Gaming Highlight".to_string());
    let res = clipper::distribution::share_clip_via_discord_webhook(
        &webhook_url,
        upload_path.as_deref(),
        &title,
        &caption,
    )
    .await;

    if let Some(tmp) = temp_compressed {
        let _ = std::fs::remove_file(tmp);
    }

    let mut res_val = res?;
    if let Some(obj) = res_val.as_object_mut() {
        obj.insert(
            "auto_fit_applied".to_string(),
            serde_json::json!(upload_path != chosen_path),
        );
    }

    if let Ok(conn) = state.db.conn() {
        let entry_id = uuid::Uuid::new_v4().to_string();
        let _ = conn.execute(
            "INSERT INTO distribution_log (id, clip_id, platform, status, posted_at) VALUES (?1, ?2, 'discord', 'posted', ?3)",
            rusqlite::params![entry_id, &clip.id, chrono::Utc::now().to_rfc3339()],
        );
    }
    Ok(res_val)
}

#[tauri::command]
async fn post_to_postiz(
    postiz_url: String,
    api_key: String,
    platform: String,
    clip_title: String,
    content: String,
    post_type: String,
    schedule_date: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(30))
        .build().map_err(|e| e.to_string())?;

    let body = serde_json::json!({
        "type": post_type,
        "date": schedule_date,
        "shortLink": false,
        "tags": [],
        "posts": [{
            "value": [{ "content": content, "image": [] }],
            "settings": { "__type": platform }
        }]
    });

    let resp = client.post(format!("{}/api/public/v1/posts", postiz_url))
        .header("Authorization", &api_key)
        .json(&body)
        .send().await
        .map_err(|e| format!("Postiz error: {}", e))?;

    if !resp.status().is_success() {
        let status = resp.status();
        let text = resp.text().await.unwrap_or_default();
        return Err(format!("Postiz returned {}: {}", status, text));
    }

    let result = resp.json::<serde_json::Value>().await
        .map_err(|e| format!("Parse error: {}", e))?;

    // Log to distribution_log
    let entry_id = uuid::Uuid::new_v4().to_string();
    let status_str = if post_type == "now" { "posted" } else { "scheduled" };
    let pz_id = clipper::distribution::extract_postiz_post_id(&result, 0);
    if let Ok(conn) = state.db.conn() {
        conn.execute(
            "INSERT INTO distribution_log (id, clip_id, platform, status, scheduled_at, posted_at, postiz_post_id) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
            rusqlite::params![entry_id, clip_title, platform, status_str, schedule_date,
                if post_type == "now" { Some(chrono::Utc::now().to_rfc3339()) } else { None }, pz_id],
        ).ok();
    }

    Ok(result)
}

#[tauri::command]
async fn proxy_giphy(
    endpoint: String,
    query: String,
    api_key: String,
    offset: Option<u32>,
) -> Result<serde_json::Value, String> {
    let safe_endpoint = match endpoint.as_str() {
        "gifs/search" | "gifs/trending" | "stickers/search" | "stickers/trending" => endpoint.as_str(),
        _ => "gifs/trending",
    };
    let off = offset.unwrap_or(0);
    let url = format!(
        "https://api.giphy.com/v1/{}?api_key={}&q={}&limit=20&offset={}&rating=pg-13",
        safe_endpoint,
        urlencoding::encode(&api_key),
        urlencoding::encode(&query),
        off
    );
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(10))
        .build()
        .map_err(|e| e.to_string())?;
    let resp = client.get(&url).send().await.map_err(|e| format!("GIPHY error: {}", e))?;
    if !resp.status().is_success() {
        let status = resp.status();
        let text = resp.text().await.unwrap_or_default();
        return Err(format!("GIPHY returned {}: {}", status, text));
    }
    resp.json::<serde_json::Value>().await.map_err(|e| format!("Parse error: {}", e))
}

#[tauri::command]
async fn proxy_giphy_text(
    query: String,
    api_key: String,
    offset: Option<u32>,
) -> Result<serde_json::Value, String> {
    let off = offset.unwrap_or(0);
    let q = query.trim();
    let url = if q.is_empty() {
        format!(
            "https://api.giphy.com/v1/text/trending?api_key={}&limit=20&offset={}&rating=pg-13",
            urlencoding::encode(&api_key),
            off
        )
    } else {
        format!(
            "https://api.giphy.com/v1/text/search?api_key={}&q={}&limit=20&offset={}&rating=pg-13",
            urlencoding::encode(&api_key),
            urlencoding::encode(q),
            off
        )
    };
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(10))
        .build()
        .map_err(|e| e.to_string())?;
    let resp = client.get(&url).send().await.map_err(|e| format!("GIPHY Text error: {}", e))?;
    if !resp.status().is_success() {
        let status = resp.status();
        let text = resp.text().await.unwrap_or_default();
        return Err(format!("GIPHY Text returned {}: {}", status, text));
    }
    resp.json::<serde_json::Value>().await.map_err(|e| format!("Parse error: {}", e))
}

// ── Per-Game Skills & Self-Improving Calibration ─────────────────────────────

#[tauri::command]
fn list_game_skills(state: tauri::State<'_, AppState>) -> Result<Vec<clipper::skills::GameSkillInfo>, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let mut skills = clipper::skills::list_game_skills(&app_data_dir);
    for sk in &mut skills {
        sk.feedback_since_evolution = clipper::teaching::count_feedback_since(
            &state.db,
            &sk.game_id,
            Some(&sk.updated_at),
        );
    }
    Ok(skills)
}

#[tauri::command]
async fn generate_game_skill(
    game_id: String,
    game_name: Option<String>,
    force: Option<bool>,
    state: tauri::State<'_, AppState>,
) -> Result<clipper::skills::GameSkillInfo, String> {
    let safe_id = clipper::skills::sanitize_game_id(&game_id);
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    if !force.unwrap_or(false) {
        if let Some(mut existing) = clipper::skills::load_game_skill(&app_data_dir, &safe_id) {
            existing.feedback_since_evolution = clipper::teaching::count_feedback_since(
                &state.db,
                &safe_id,
                Some(&existing.updated_at),
            );
            return Ok(existing);
        }
    }

    let ollama_url = read_string_pref(&state.db, "ollama_url", "http://localhost:11434");
    let ollama_model = read_ollama_model_pref(&state.db);
    let generated_md = if let Some(sidecar) = SIDECAR_STATE.get() {
        let body = serde_json::json!({
            "game_id": &safe_id,
            "game_name": game_name.as_deref().unwrap_or(&safe_id),
            "ollama_url": ollama_url,
            "ollama_model": ollama_model,
        });
        match clipper::sidecar::sidecar_request(sidecar, "POST", "/skills/generate", Some(body)).await {
            Ok(val) => val
                .get("markdown")
                .or_else(|| val.get("content"))
                .or_else(|| val.get("skill_md"))
                .and_then(|v| v.as_str())
                .map(|s| s.to_string())
                .unwrap_or_else(|| default_game_skill_template(&safe_id)),
            Err(_) => default_game_skill_template(&safe_id),
        }
    } else {
        default_game_skill_template(&safe_id)
    };

    let mut saved = clipper::skills::save_game_skill(&app_data_dir, &safe_id, &generated_md)?;
    saved.feedback_since_evolution = 0;
    Ok(saved)
}

#[tauri::command]
fn save_game_skill(
    game_id: String,
    content: String,
    state: tauri::State<'_, AppState>,
) -> Result<clipper::skills::GameSkillInfo, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    clipper::skills::save_game_skill(&app_data_dir, &game_id, &content)
}

async fn evolve_game_skill_internal(
    app_handle: tauri::AppHandle,
    game_id: String,
) -> Result<serde_json::Value, String> {
    let safe_id = clipper::skills::sanitize_game_id(&game_id);
    let app_data_dir = app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let state = app_handle.state::<AppState>();

    let current_md = clipper::skills::load_game_skill(&app_data_dir, &safe_id)
        .map(|s| s.content)
        .unwrap_or_else(|| default_game_skill_template(&safe_id));
    let feedback_summary = clipper::teaching::get_feedback_summary(&state.db, Some(&safe_id), 25);
    let ollama_url = read_string_pref(&state.db, "ollama_url", "http://localhost:11434");
    let ollama_model = read_ollama_model_pref(&state.db);

    let mut changes_summary = String::new();
    let evolved_md = if let Some(sidecar) = SIDECAR_STATE.get() {
        let body = serde_json::json!({
            "game_id": &safe_id,
            "current_markdown": &current_md,
            "current_skill_md": &current_md,
            "feedback_context": &feedback_summary,
            "feedback_summary": &feedback_summary,
            "ollama_url": &ollama_url,
            "ollama_model": &ollama_model,
        });
        match clipper::sidecar::sidecar_request(sidecar, "POST", "/skills/evolve", Some(body)).await {
            Ok(val) => {
                if let Some(cs) = val.get("changes_summary").and_then(|v| v.as_str()) {
                    changes_summary = cs.to_string();
                }
                val.get("markdown")
                    .or_else(|| val.get("content"))
                    .or_else(|| val.get("skill_md"))
                    .and_then(|v| v.as_str())
                    .map(|s| s.to_string())
            }
            Err(e) => {
                log::warn!("Sidecar /skills/evolve unavailable ({}); applying local fallback evolution", e);
                None
            }
        }
    } else {
        None
    };

    let final_md = evolved_md.unwrap_or_else(|| {
        let cur_ver = clipper::skills::extract_game_skill_version(&current_md);
        let next_ver = cur_ver + 1;
        let bumped = current_md.replacen(
            &format!("version: {}", cur_ver),
            &format!("version: {}", next_ver),
            1,
        );
        let sw = &feedback_summary["signal_weights"];
        let note = format!(
            "\n## Learned Creator Preferences (v{})\n\
             - Audio multiplier: {:.2}x, Motion multiplier: {:.2}x, Scene multiplier: {:.2}x, Reaction multiplier: {:.2}x\n\
             - Score bias: {:+.1}, Standalone threshold shift: {:+.1}\n",
            next_ver,
            sw["audio_scale"].as_f64().unwrap_or(1.0),
            sw["motion_scale"].as_f64().unwrap_or(1.0),
            sw["scene_scale"].as_f64().unwrap_or(1.0),
            sw["reaction_scale"].as_f64().unwrap_or(1.0),
            sw["score_bias"].as_f64().unwrap_or(0.0),
            sw["standalone_bar_shift"].as_f64().unwrap_or(0.0),
        );
        changes_summary = format!("Updated weights and preferences to v{}", next_ver);
        format!("{}{}", bumped.trim_end(), note)
    });

    let mut saved = clipper::skills::save_game_skill(&app_data_dir, &safe_id, &final_md)?;
    saved.feedback_since_evolution = 0;
    if changes_summary.is_empty() {
        changes_summary = format!("Evolved {} skill to v{}", saved.game_name, saved.version);
    }
    Ok(serde_json::json!({
        "skill": saved,
        "changes_summary": changes_summary,
        "game_id": saved.game_id,
        "game_name": saved.game_name,
        "version": saved.version,
        "content": saved.content,
        "history_count": saved.history_count,
    }))
}

#[tauri::command]
async fn evolve_game_skill(
    game_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    evolve_game_skill_internal(state.app_handle.clone(), game_id).await
}

fn load_deduped_graded_clips_for_game(
    db: &Database,
    safe_id: &str,
    limit: i64,
) -> Result<Vec<serde_json::Value>, String> {
    let conn = db.conn()?;
    type GradedRow = (
        String,
        Option<String>,
        Option<f64>,
        Option<String>,
        Option<String>,
        String,
        i64,
        i64,
        String,
        Option<i64>,
        Option<String>,
    );
    let mut stmt = conn
        .prepare(
            "SELECT c.id, c.title, c.composite_score, c.transcript, c.rationale, \
                    c.source_video, c.start_time_ms, c.end_time_ms, \
                    f.action, f.rationale_agreed, f.written_reason \
             FROM ( \
                 SELECT clip_id, action, rationale_agreed, written_reason, feedback_at, rowid, \
                        ROW_NUMBER() OVER (PARTITION BY clip_id ORDER BY feedback_at DESC, rowid DESC) AS rn \
                 FROM clip_feedback \
             ) f \
             JOIN clips c ON c.id = f.clip_id \
             WHERE f.rn = 1 AND LOWER(c.game_id) = LOWER(?1) \
             ORDER BY f.feedback_at DESC, f.rowid DESC \
             LIMIT ?2",
        )
        .map_err(|e| format!("DB error: {}", e))?;

    let rows: Vec<GradedRow> = stmt
        .query_map(rusqlite::params![safe_id, limit.max(1)], |r| {
            Ok((
                r.get(0)?,
                r.get(1)?,
                r.get(2)?,
                r.get(3)?,
                r.get(4)?,
                r.get(5)?,
                r.get(6)?,
                r.get(7)?,
                r.get(8)?,
                r.get(9)?,
                r.get(10)?,
            ))
        })
        .map_err(|e| format!("Query error: {}", e))?
        .filter_map(|r| r.ok())
        .collect();
    drop(stmt);

    let mut sig_stmt = conn
        .prepare(
            "SELECT signal_type, signal_value FROM clip_signals WHERE clip_id = ?1 ORDER BY signal_value DESC LIMIT 12",
        )
        .ok();

    Ok(rows
        .into_iter()
        .map(
            |(
                id,
                title,
                composite_score,
                transcript,
                rationale,
                source_video,
                start_time_ms,
                end_time_ms,
                action,
                agreed_raw,
                written_reason,
            )| {
                let mut signals_json: Vec<serde_json::Value> = Vec::new();
                let mut motion_score: Option<f64> = None;
                if let Some(ref mut s_stmt) = sig_stmt {
                    if let Ok(s_rows) = s_stmt.query_map(rusqlite::params![&id], |sr| {
                        Ok((sr.get::<_, String>(0)?, sr.get::<_, f64>(1)?))
                    }) {
                        for (stype, sval) in s_rows.flatten() {
                            if motion_score.is_none() && stype.to_lowercase().contains("motion") {
                                motion_score = Some(sval);
                            }
                            signals_json.push(serde_json::json!({
                                "signal_type": stype,
                                "signal_value": sval,
                            }));
                        }
                    }
                }
                let rationale_val: serde_json::Value = match rationale {
                    Some(ref raw) => serde_json::from_str::<serde_json::Value>(raw)
                        .unwrap_or_else(|_| serde_json::Value::String(raw.clone())),
                    None => serde_json::Value::Null,
                };
                serde_json::json!({
                    "id": id,
                    "title": title,
                    "composite_score": composite_score,
                    "motion_score": motion_score,
                    "signals": signals_json,
                    "transcript": transcript,
                    "rationale": rationale_val,
                    "source_video": source_video,
                    "start_time_ms": start_time_ms,
                    "end_time_ms": end_time_ms,
                    "action": action,
                    "rationale_agreed": agreed_raw.map(|v| v != 0),
                    "written_reason": written_reason,
                })
            },
        )
        .collect())
}

#[tauri::command]
async fn run_agentic_skill_revision(
    game_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let safe_id = clipper::skills::sanitize_game_id(&game_id);
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));

    let current_md = clipper::skills::load_game_skill(&app_data_dir, &safe_id)
        .map(|s| s.content)
        .unwrap_or_else(|| default_game_skill_template(&safe_id));

    let feedback_summary = clipper::teaching::get_feedback_summary(&state.db, Some(&safe_id), 25);

    // Load up to 250 deduplicated human-graded clips for this game (with rationale, OCR/Medal, & source_video context)
    let graded_clips = load_deduped_graded_clips_for_game(&state.db, &safe_id, 250)?;

    let ollama_url = read_string_pref(&state.db, "ollama_url", "http://localhost:11434");
    let ollama_model = read_ollama_model_pref(&state.db);

    let sidecar = SIDECAR_STATE
        .get()
        .ok_or_else(|| "Sidecar is not running; cannot run agentic skill revision.".to_string())?;

    let body = serde_json::json!({
        "game_id": &safe_id,
        "current_markdown": &current_md,
        "feedback_summary": &feedback_summary,
        "graded_clips": &graded_clips,
        "ollama_url": &ollama_url,
        "ollama_model": &ollama_model,
    });

    clipper::sidecar::sidecar_request(sidecar, "POST", "/skills/agentic-revise", Some(body)).await
}

#[tauri::command]
fn apply_agentic_skill_proposal(
    game_id: String,
    proposed_markdown: String,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let trimmed = proposed_markdown.trim();
    if trimmed.is_empty() {
        return Err("Proposed skill markdown cannot be empty.".to_string());
    }
    let safe_id = clipper::skills::sanitize_game_id(&game_id);
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));

    let existing_ver = clipper::skills::load_game_skill(&app_data_dir, &safe_id)
        .map(|s| s.version)
        .unwrap_or(0);
    let proposed_ver = clipper::skills::extract_game_skill_version(trimmed);
    let final_md = if existing_ver > 0 && proposed_ver <= existing_ver {
        let next_ver = existing_ver + 1;
        let needle = format!("version: {}", proposed_ver);
        if trimmed.contains(&needle) {
            trimmed.replacen(&needle, &format!("version: {}", next_ver), 1)
        } else {
            trimmed.to_string()
        }
    } else {
        trimmed.to_string()
    };

    let mut saved = clipper::skills::save_game_skill(&app_data_dir, &safe_id, &final_md)?;
    saved.feedback_since_evolution = 0;

    Ok(serde_json::json!({
        "skill": &saved,
        "game_id": &saved.game_id,
        "game_name": &saved.game_name,
        "version": saved.version,
        "content": &saved.content,
        "path": &saved.path,
        "history_count": saved.history_count,
        "updated_at": &saved.updated_at,
    }))
}

#[tauri::command]
fn revert_game_skill(
    game_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<clipper::skills::GameSkillInfo, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let mut reverted = clipper::skills::revert_game_skill(&app_data_dir, &game_id)?;
    reverted.feedback_since_evolution = clipper::teaching::count_feedback_since(
        &state.db,
        &reverted.game_id,
        Some(&reverted.updated_at),
    );
    Ok(reverted)
}

fn load_game_skill_history(app_data_dir: &std::path::Path, game_id: &str) -> Vec<serde_json::Value> {
    let safe_id = clipper::skills::sanitize_game_id(game_id);
    let hist_dir = clipper::skills::game_skills_history_dir(app_data_dir);
    let prefix = format!("{}_v", safe_id);

    let mut entries_raw: Vec<(u32, bool, String, String, String)> = Vec::new();

    if let Ok(read_dir) = std::fs::read_dir(&hist_dir) {
        for entry in read_dir.flatten() {
            let p = entry.path();
            if !p.is_file() {
                continue;
            }
            if p.extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("md"))
                != Some(true)
            {
                continue;
            }
            let Some(stem) = p.file_stem().and_then(|s| s.to_str()) else {
                continue;
            };
            let Some(rest) = stem.strip_prefix(&prefix) else {
                continue;
            };
            let Ok(content) = std::fs::read_to_string(&p) else {
                continue;
            };
            let ver = rest
                .split('_')
                .next()
                .and_then(|v| v.parse::<u32>().ok())
                .filter(|&v| v > 0)
                .unwrap_or_else(|| clipper::skills::extract_game_skill_version(&content));
            let filename = p
                .file_name()
                .and_then(|n| n.to_str())
                .unwrap_or("")
                .to_string();
            let updated_at = entry
                .metadata()
                .ok()
                .and_then(|m| m.modified().ok())
                .map(|t| {
                    let dt: chrono::DateTime<chrono::Utc> = t.into();
                    dt.to_rfc3339()
                })
                .unwrap_or_else(|| chrono::Utc::now().to_rfc3339());
            entries_raw.push((ver, false, updated_at, filename, content));
        }
    }

    let active_path = clipper::skills::game_skills_dir(app_data_dir).join(format!("{}.md", safe_id));
    if active_path.is_file() {
        if let Ok(content) = std::fs::read_to_string(&active_path) {
            let ver = clipper::skills::extract_game_skill_version(&content);
            let updated_at = std::fs::metadata(&active_path)
                .ok()
                .and_then(|m| m.modified().ok())
                .map(|t| {
                    let dt: chrono::DateTime<chrono::Utc> = t.into();
                    dt.to_rfc3339()
                })
                .unwrap_or_else(|| chrono::Utc::now().to_rfc3339());
            entries_raw.push((ver, true, updated_at, format!("{}.md", safe_id), content));
        }
    }

    entries_raw.sort_by(|a, b| {
        a.0.cmp(&b.0)
            .then_with(|| a.1.cmp(&b.1))
            .then_with(|| a.2.cmp(&b.2))
    });

    entries_raw
        .into_iter()
        .map(|(version, is_active, updated_at, filename, content)| {
            serde_json::json!({
                "version": version,
                "filename": filename,
                "updated_at": updated_at,
                "content": content,
                "is_active": is_active,
            })
        })
        .collect()
}

#[tauri::command]
fn get_game_skill_history(
    game_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<Vec<serde_json::Value>, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    Ok(load_game_skill_history(&app_data_dir, &game_id))
}

fn persist_eval_run(
    db: &Database,
    game_id: Option<&str>,
    result: &serde_json::Value,
) -> Result<String, String> {
    let run_id = result
        .get("run_id")
        .or_else(|| result.get("id"))
        .and_then(|v| v.as_str())
        .filter(|s| !s.trim().is_empty())
        .map(str::to_string)
        .unwrap_or_else(|| uuid::Uuid::new_v4().to_string());
    let pipeline_version = result
        .get("pipeline_version")
        .and_then(|v| v.as_str())
        .filter(|s| !s.trim().is_empty())
        .unwrap_or("v1")
        .to_string();
    let sample_count = result
        .get("sample_count")
        .or_else(|| result.get("total_clips"))
        .or_else(|| result.get("n_samples"))
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
    let promoted = if result
        .get("promoted")
        .and_then(|v| v.as_bool())
        .unwrap_or(false)
    {
        1i64
    } else {
        0i64
    };
    let metrics_json = serde_json::to_string(result).unwrap_or_else(|_| "{}".to_string());

    let conn = db.conn()?;
    conn.execute(
        "INSERT OR REPLACE INTO eval_runs (id, pipeline_version, game_id, sample_count, metrics_json, promoted) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
        rusqlite::params![
            &run_id,
            &pipeline_version,
            game_id,
            sample_count,
            &metrics_json,
            promoted,
        ],
    )
    .map_err(|e| format!("Failed to persist eval run: {}", e))?;
    Ok(run_id)
}

#[tauri::command]
async fn run_offline_eval_harness(
    game_id: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let cleaned_game = game_id
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(clipper::skills::sanitize_game_id);

    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let db_path = app_data_dir.join("gamepilot.db");

    let sidecar = SIDECAR_STATE
        .get()
        .ok_or_else(|| "Sidecar is not running; cannot run offline eval harness.".to_string())?;

    let body = serde_json::json!({
        "db_path": db_path.to_string_lossy().to_string(),
        "game_id": cleaned_game,
    });

    let mut res =
        clipper::sidecar::sidecar_request(sidecar, "POST", "/eval/backtest", Some(body)).await?;
    let run_id = persist_eval_run(&state.db, cleaned_game.as_deref(), &res)?;
    if let Some(obj) = res.as_object_mut() {
        obj.entry("run_id".to_string())
            .or_insert_with(|| serde_json::json!(run_id));
    }
    Ok(res)
}

#[tauri::command]
async fn run_vod_benchmark(
    game_id: Option<String>,
    creator_handles: Option<Vec<String>>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let cleaned_game = game_id
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(clipper::skills::sanitize_game_id);

    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let db_path = app_data_dir.join("gamepilot.db");

    let sidecar = SIDECAR_STATE
        .get()
        .ok_or_else(|| "Sidecar is not running; cannot run VOD benchmark.".to_string())?;

    let body = serde_json::json!({
        "db_path": db_path.to_string_lossy().to_string(),
        "game_id": cleaned_game,
        "creator_handles": creator_handles,
    });

    clipper::sidecar::sidecar_request(sidecar, "POST", "/eval/vod-benchmark", Some(body)).await
}

#[tauri::command]
async fn run_vod_optimize(
    game_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let safe_id = clipper::skills::sanitize_game_id(&game_id);
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let db_path = app_data_dir.join("gamepilot.db");

    let sidecar = SIDECAR_STATE
        .get()
        .ok_or_else(|| "Sidecar is not running; cannot run VOD optimizer.".to_string())?;

    let body = serde_json::json!({
        "db_path": db_path.to_string_lossy().to_string(),
        "game_id": safe_id,
    });

    clipper::sidecar::sidecar_request(sidecar, "POST", "/eval/vod-optimize", Some(body)).await
}

#[tauri::command]
fn get_game_calibration(
    game_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let safe_id = clipper::skills::sanitize_game_id(&game_id);
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let mut skill = clipper::skills::load_game_skill(&app_data_dir, &safe_id);
    let since = skill.as_ref().map(|s| s.updated_at.clone());
    let fb_since = clipper::teaching::count_feedback_since(&state.db, &safe_id, since.as_deref());
    if let Some(ref mut sk) = skill {
        sk.feedback_since_evolution = fb_since;
    }
    let summary = clipper::teaching::get_feedback_summary(&state.db, Some(&safe_id), 25);
    let viral = clipper::viral::load_cached_viral_benchmark(&state.db, &safe_id)
        .unwrap_or_else(|| clipper::viral::builtin_viral_benchmark(&safe_id));

    Ok(serde_json::json!({
        "game_id": safe_id,
        "skill": skill,
        "signal_weights": summary.get("signal_weights").cloned().unwrap_or_else(|| serde_json::json!({})),
        "stats": summary.get("stats").cloned().unwrap_or_else(|| serde_json::json!({})),
        "feedback_since_evolution": fb_since,
        "evolve_threshold": 5,
        "viral_benchmark": viral,
    }))
}

// ── Viral Benchmark Sync (Zero-Key Reddit + Optional ScrapeBadger) ───────────

#[tauri::command]
async fn sync_game_viral_benchmarks(
    game_id: String,
    force: Option<bool>,
    state: tauri::State<'_, AppState>,
) -> Result<clipper::viral::ViralBenchmark, String> {
    let api_key = read_string_pref(&state.db, "scrapebadger_api_key", "");
    let base_url = read_string_pref(&state.db, "scrapebadger_base_url", "");
    let key_opt = if api_key.trim().is_empty() { None } else { Some(api_key.as_str()) };
    let base_opt = if base_url.trim().is_empty() { None } else { Some(base_url.as_str()) };

    let bm = clipper::viral::sync_viral_benchmark(
        &state.db,
        &game_id,
        key_opt,
        base_opt,
        force.unwrap_or(false),
    )
    .await?;

    // Sync into `skills/games/<game_id>.md` if a Game Skill exists
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    if let Some(existing) = clipper::skills::load_game_skill(&app_data_dir, &bm.game_id) {
        let updated_md = clipper::skills::inject_viral_pulse_into_skill(&existing.content, &bm);
        let _ = clipper::skills::save_game_skill(&app_data_dir, &bm.game_id, &updated_md);
    }

    Ok(bm)
}

// ── Anti-Cheat-Safe Game Telemetry Commands ──────────────────────────────────

#[tauri::command]
fn get_telemetry_status(state: tauri::State<'_, AppState>) -> Result<serde_json::Value, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let mut status = clipper::telemetry::get_telemetry_status(&state.db, &app_data_dir);
    let medal_enabled = read_bool_pref(&state.db, "medal_telemetry_enabled", true);
    let (medal_installed, medal_clips_indexed) = clipper::telemetry::get_medal_status(None);

    if let Some(obj) = status.as_object_mut() {
        obj.insert("medal_installed".to_string(), serde_json::json!(medal_installed));
        obj.insert("medal_detected".to_string(), serde_json::json!(medal_installed));
        obj.insert("medal_enabled".to_string(), serde_json::json!(medal_enabled));
        obj.insert(
            "medal_clips_indexed".to_string(),
            serde_json::json!(medal_clips_indexed),
        );
        if medal_installed && medal_enabled {
            if let Some(arr) = obj.get_mut("active_collectors").and_then(|v| v.as_array_mut()) {
                arr.push(serde_json::json!("Medal Bookmarks (Optional)"));
            }
        }
        if let Some(collectors) = obj.get_mut("collectors").and_then(|v| v.as_object_mut()) {
            collectors.insert(
                "medal".to_string(),
                serde_json::json!({
                    "installed": medal_installed,
                    "detected": medal_installed,
                    "enabled": medal_enabled,
                    "clips_indexed": medal_clips_indexed,
                    "optional": true,
                    "safe_with": "Read-only Medal clips.json bookmarks & APM"
                }),
            );
        }
    }
    Ok(status)
}

#[tauri::command]
fn get_telemetry_events(
    game_id: Option<String>,
    limit: Option<usize>,
    state: tauri::State<'_, AppState>,
) -> Result<Vec<clipper::telemetry::GameTelemetryEvent>, String> {
    Ok(clipper::telemetry::list_telemetry_events(
        &state.db,
        game_id.as_deref(),
        limit.unwrap_or(50),
    ))
}

#[tauri::command]
fn generate_cs2_gsi_config(state: tauri::State<'_, AppState>) -> Result<serde_json::Value, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let (path, port) = clipper::telemetry::generate_cs2_gsi_config(&app_data_dir)?;
    Ok(serde_json::json!({
        "path": path.to_string_lossy().to_string(),
        "port": port,
    }))
}

// ── One-Click Themed Montage / Compilation Builder ───────────────────────────

fn validate_single_game_montage(clips: &[clipper::clips::Clip]) -> Result<Option<String>, String> {
    let mut distinct_games: Vec<String> = Vec::new();
    for clip in clips {
        let normalized = clip
            .game_id
            .as_deref()
            .map(|g| g.trim().to_lowercase())
            .filter(|g| !g.is_empty())
            .unwrap_or_else(|| "unknown".to_string());
        if !distinct_games.contains(&normalized) {
            distinct_games.push(normalized);
        }
    }
    if distinct_games.len() > 1 {
        return Err(format!(
            "Montages must contain clips from a single game (found: {}). Select clips from one game only.",
            distinct_games.join(", ")
        ));
    }
    Ok(distinct_games
        .into_iter()
        .next()
        .filter(|g| g != "unknown"))
}

#[tauri::command]
async fn build_themed_compilation(
    theme: Option<String>,
    game_id: Option<String>,
    clip_ids: Option<Vec<String>>,
    title: Option<String>,
    title_card: Option<String>,
    include_title_card: Option<bool>,
    title_card_duration_s: Option<f64>,
    title_card_style: Option<String>,
    transition: Option<String>,
    music_path: Option<String>,
    beat_sync: Option<bool>,
    speed_ramp: Option<bool>,
    spring_fx: Option<bool>,
    synth_audio_fx: Option<bool>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let sidecar = SIDECAR_STATE.get().ok_or("Clip processing unavailable. Check Settings for status.")?;
    let mut selected_clips: Vec<clipper::clips::Clip> = Vec::new();
    let requested_game = game_id
        .as_deref()
        .map(|g| g.trim().to_lowercase())
        .filter(|g| !g.is_empty());

    if let Some(ids) = clip_ids {
        for cid in ids {
            if let Ok(c) = clipper::clips::get_clip(&state.db, &cid) {
                selected_clips.push(c);
            }
        }
    } else if let Some(ref th) = theme {
        let all = clipper::clips::list_clips(&state.db, None, None, 200)?;
        let th_low = th.trim().to_lowercase();
        let mut by_game: std::collections::BTreeMap<String, Vec<clipper::clips::Clip>> =
            std::collections::BTreeMap::new();
        for c in all {
            if c.collection_theme
                .as_deref()
                .is_some_and(|t| t.trim().to_lowercase() == th_low)
                && matches!(c.status.as_str(), "approved" | "scored" | "favorite")
            {
                let cg = c
                    .game_id
                    .as_deref()
                    .map(|g| g.trim().to_lowercase())
                    .filter(|g| !g.is_empty());
                if let Some(ref req_g) = requested_game {
                    if cg.as_deref() == Some(req_g.as_str()) {
                        selected_clips.push(c);
                    }
                } else if let Some(g) = cg {
                    by_game.entry(g).or_default().push(c);
                }
            }
        }
        if requested_game.is_none() {
            if let Some((_, best_bucket)) = by_game.into_iter().max_by_key(|(_, v)| v.len()) {
                selected_clips = best_bucket;
            }
        }
    }

    let verified_game_id = validate_single_game_montage(&selected_clips)?;
    if let (Some(req_g), Some(actual_g)) = (requested_game.as_deref(), verified_game_id.as_deref()) {
        if req_g != actual_g {
            return Err(format!(
                "Montage clips belong to '{}' instead of requested game '{}'.",
                actual_g, req_g
            ));
        }
    }

    // Order by composite_score descending (highest energy first)
    selected_clips.sort_by(|a, b| {
        b.composite_score
            .unwrap_or(0.0)
            .partial_cmp(&a.composite_score.unwrap_or(0.0))
            .unwrap_or(std::cmp::Ordering::Equal)
    });

    let mut clip_paths: Vec<String> = Vec::new();
    let mut clip_impacts_ms: Vec<i64> = Vec::new();
    for c in &selected_clips {
        let resolved_path = c
            .edited_clip_path
            .as_deref()
            .filter(|p| std::path::Path::new(p).exists())
            .or_else(|| c.clip_path.as_deref().filter(|p| std::path::Path::new(p).exists()))
            .map(|s| s.to_string());
        if let Some(path) = resolved_path {
            clip_paths.push(path);
            clip_impacts_ms.push(compute_clip_impact_ms(&state.db, c));
        }
    }

    if clip_paths.len() < 2 {
        return Err("At least 2 rendered clips are required to build a montage compilation.".to_string());
    }

    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let comp_dir = app_data_dir.join("clips").join("compilations");
    let _ = std::fs::create_dir_all(&comp_dir);

    let comp_id = uuid::Uuid::new_v4().to_string();
    let comp_title = title
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .or_else(|| {
            title_card
                .as_deref()
                .map(str::trim)
                .filter(|s| !s.is_empty())
        })
        .map(str::to_string)
        .or_else(|| theme.as_ref().map(|t| format!("{} Montage", t)))
        .unwrap_or_else(|| "Highlight Montage".to_string());
    let output_path = comp_dir.join(format!("montage_{}.mp4", &comp_id[..8]));

    let beat_sync_enabled = beat_sync.unwrap_or(false);
    let speed_ramp_enabled = speed_ramp.unwrap_or(false);
    let clean_music_path = music_path
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());
    let resolved_title_card =
        resolve_montage_title_card(include_title_card, title_card.as_deref(), &comp_title);
    let clean_title_card_style = title_card_style
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty());

    let mut body = serde_json::json!({
        "clip_paths": clip_paths,
        "output_path": output_path.to_string_lossy().to_string(),
        "transition": transition.unwrap_or_else(|| "fade".to_string()),
        "transition_duration": 0.35,
        "title_card": resolved_title_card,
        "normalize_lufs": true,
        "music_path": clean_music_path,
        "beat_sync": beat_sync_enabled,
        "speed_ramp": speed_ramp_enabled,
        "spring_fx": spring_fx.unwrap_or(false),
        "synth_audio_fx": synth_audio_fx.unwrap_or(false),
        "clip_impacts_ms": clip_impacts_ms,
    });
    if let Some(obj) = body.as_object_mut() {
        if let Some(dur) = title_card_duration_s {
            obj.insert("title_card_duration_s".to_string(), serde_json::json!(dur));
        }
        if let Some(style) = clean_title_card_style {
            obj.insert("title_card_style".to_string(), serde_json::json!(style));
        }
    }

    let sidecar_clone = sidecar.clone();
    let res = tokio::task::spawn(async move {
        clipper::sidecar::sidecar_request(&sidecar_clone, "POST", "/compile", Some(body)).await
    })
    .await
    .map_err(|e| format!("Task error: {}", e))??;

    let final_path = res
        .get("output_path")
        .and_then(|v| v.as_str())
        .map(|s| s.to_string())
        .unwrap_or_else(|| output_path.to_string_lossy().to_string());

    let beat_synced = res
        .get("beat_synced")
        .and_then(|v| v.as_bool())
        .unwrap_or(beat_sync_enabled && clean_music_path.is_some());
    let bpm = res.get("bpm").and_then(|v| v.as_f64());
    let speed_ramped = res
        .get("speed_ramped")
        .and_then(|v| v.as_bool())
        .unwrap_or(speed_ramp_enabled);

    let total_dur_ms: i64 = selected_clips
        .iter()
        .map(|c| c.duration_ms.unwrap_or((c.end_time_ms - c.start_time_ms).max(1000)))
        .sum();
    let game_id = verified_game_id.or_else(|| selected_clips.first().and_then(|c| c.game_id.clone()));

    let new_clip = clipper::clips::Clip {
        id: comp_id.clone(),
        session_id: None,
        game_id,
        source_video: final_path.clone(),
        clip_path: Some(final_path.clone()),
        edited_clip_path: Some(final_path.clone()),
        start_time_ms: 0,
        end_time_ms: total_dur_ms,
        duration_ms: Some(total_dur_ms),
        status: "approved".to_string(),
        composite_score: Some(88.0),
        decima_confidence: Some(0.92),
        thumbnail_path: None,
        title: Some(comp_title.clone()),
        transcript: None,
        transcript_segments: None,
        rationale: Some(
            serde_json::json!({
                "summary": format!("Compiled montage of {} clips", clip_paths.len()),
                "source_clip_count": clip_paths.len(),
                "beat_synced": beat_synced,
                "bpm": bpm,
                "speed_ramped": speed_ramped,
            })
            .to_string(),
        ),
        mood_scores: Some(serde_json::json!({"montage": 92, "viral": 86}).to_string()),
        format_recommendation: Some("compilation".to_string()),
        collection_theme: theme.clone(),
        created_at: chrono::Utc::now().to_rfc3339(),
        medal_event_count: None,
    };
    let _ = clipper::clips::create_clip(&state.db, &new_clip);

    Ok(serde_json::json!({
        "clip_id": comp_id,
        "output_path": final_path,
        "clip_count": clip_paths.len(),
        "title": comp_title,
        "theme": theme,
        "beat_synced": beat_synced,
        "bpm": bpm,
        "speed_ramped": speed_ramped,
    }))
}

// ── Zero-Key Native Assets, Brand Kit Presets & Ready-to-Post Pack ───────────

fn list_files_with_exts(dir: &std::path::Path, exts: &[&str]) -> Vec<serde_json::Value> {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut items: Vec<serde_json::Value> = entries
        .flatten()
        .filter_map(|e| {
            let p = e.path();
            if !p.is_file() {
                return None;
            }
            let ext = p.extension()?.to_str()?.to_lowercase();
            if !exts.iter().any(|allowed| *allowed == ext) {
                return None;
            }
            let name = p.file_stem()?.to_str()?.replace(['_', '-'], " ");
            let size_kb = e.metadata().ok().map(|m| (m.len() as f64) / 1024.0).unwrap_or(0.0);
            Some(serde_json::json!({
                "name": name,
                "filename": p.file_name()?.to_string_lossy().to_string(),
                "path": p.to_string_lossy().to_string(),
                "ext": ext,
                "size_kb": (size_kb * 10.0).round() / 10.0,
            }))
        })
        .collect();
    items.sort_by(|a, b| {
        a["name"]
            .as_str()
            .unwrap_or("")
            .cmp(b["name"].as_str().unwrap_or(""))
    });
    items
}

#[tauri::command]
async fn list_native_assets(state: tauri::State<'_, AppState>) -> Result<serde_json::Value, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let (stickers_dir, sfx_dir, music_dir, vfx_dir) = ensure_native_asset_dirs(&app_data_dir);

    let stickers_dir_str = stickers_dir.to_string_lossy().to_string();
    let sfx_dir_str = sfx_dir.to_string_lossy().to_string();
    let music_dir_str = music_dir.to_string_lossy().to_string();
    let vfx_dir_str = vfx_dir.to_string_lossy().to_string();

    let builtin_meme_texts = serde_json::json!([
        { "id": "wait_for_it", "text": "WAIT FOR IT", "color": "#FFD700", "style": "pop" },
        { "id": "cooked", "text": "COOKED", "color": "#FF4757", "style": "shake" },
        { "id": "clutch", "text": "CLUTCH!", "color": "#2ED573", "style": "pop" },
        { "id": "no_way", "text": "NO WAY", "color": "#00D2D3", "style": "bounce" },
        { "id": "rip", "text": "RIP", "color": "#FF6B81", "style": "fade" },
        { "id": "insane", "text": "INSANE", "color": "#FFA502", "style": "pop" },
        { "id": "skill_issue", "text": "SKILL ISSUE", "color": "#A29BFE", "style": "shake" },
        { "id": "gg", "text": "GG EZ", "color": "#7BED9F", "style": "bounce" },
    ]);

    if let Some(sidecar) = SIDECAR_STATE.get().cloned() {
        let query_path = format!(
            "/assets/native?stickers_dir={}&sfx_dir={}&music_dir={}&vfx_dir={}",
            urlencoding::encode(&stickers_dir_str),
            urlencoding::encode(&sfx_dir_str),
            urlencoding::encode(&music_dir_str),
            urlencoding::encode(&vfx_dir_str),
        );
        if let Ok(mut res) =
            clipper::sidecar::sidecar_request(&sidecar, "GET", &query_path, None).await
        {
            if let Some(obj) = res.as_object_mut() {
                obj.insert("stickers_dir".to_string(), serde_json::json!(&stickers_dir_str));
                obj.insert("sfx_dir".to_string(), serde_json::json!(&sfx_dir_str));
                obj.insert("music_dir".to_string(), serde_json::json!(&music_dir_str));
                obj.insert("vfx_dir".to_string(), serde_json::json!(&vfx_dir_str));
                if !obj.contains_key("builtin_meme_texts") {
                    obj.insert("builtin_meme_texts".to_string(), builtin_meme_texts.clone());
                }
                if !obj.contains_key("local_vfx") {
                    let local_vfx = list_files_with_exts(
                        &vfx_dir,
                        &["mp4", "webm", "mov", "gif", "png", "webp"],
                    );
                    obj.insert("local_vfx".to_string(), serde_json::json!(local_vfx));
                }
            }
            return Ok(res);
        }
    }

    let local_stickers = list_files_with_exts(&stickers_dir, &["png", "gif", "webp", "jpg", "jpeg"]);
    let local_sfx = list_files_with_exts(&sfx_dir, &["wav", "mp3", "ogg", "flac"]);
    let local_music = list_files_with_exts(&music_dir, &["mp3", "wav", "ogg", "m4a", "flac"]);
    let local_vfx = list_files_with_exts(&vfx_dir, &["mp4", "webm", "mov", "gif", "png", "webp"]);

    Ok(serde_json::json!({
        "stickers_dir": stickers_dir_str,
        "sfx_dir": sfx_dir_str,
        "music_dir": music_dir_str,
        "vfx_dir": vfx_dir_str,
        "local_stickers": local_stickers,
        "local_sfx": local_sfx,
        "local_music": local_music,
        "local_vfx": local_vfx,
        "builtin_meme_texts": builtin_meme_texts,
    }))
}

#[tauri::command]
fn list_brand_presets(state: tauri::State<'_, AppState>) -> Result<Vec<serde_json::Value>, String> {
    let conn = state.db.conn()?;
    let mut stmt = conn
        .prepare(
            "SELECT id, name, watermark_text, watermark_pos, caption_style, vertical_layout, normalize_lufs, auto_duck_music, discord_fit, updated_at \
             FROM brand_presets ORDER BY updated_at DESC",
        )
        .map_err(|e| format!("DB error: {}", e))?;

    let rows = stmt
        .query_map([], |row| {
            Ok(serde_json::json!({
                "id": row.get::<_, String>(0)?,
                "name": row.get::<_, String>(1)?,
                "watermark_text": row.get::<_, String>(2)?,
                "watermark_pos": row.get::<_, String>(3)?,
                "caption_style": row.get::<_, String>(4)?,
                "vertical_layout": row.get::<_, String>(5)?,
                "normalize_lufs": row.get::<_, i64>(6)? != 0,
                "auto_duck_music": row.get::<_, i64>(7)? != 0,
                "discord_fit": row.get::<_, i64>(8)? != 0,
                "updated_at": row.get::<_, Option<String>>(9)?,
            }))
        })
        .map_err(|e| format!("Query error: {}", e))?
        .filter_map(|r| r.ok())
        .collect();
    Ok(rows)
}

#[tauri::command]
fn save_brand_preset(
    preset: serde_json::Value,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let id = preset
        .get("id")
        .and_then(|v| v.as_str())
        .filter(|s| !s.trim().is_empty())
        .map(|s| s.to_string())
        .unwrap_or_else(|| uuid::Uuid::new_v4().to_string());
    let name = preset
        .get("name")
        .and_then(|v| v.as_str())
        .filter(|s| !s.trim().is_empty())
        .unwrap_or("My Creator Preset")
        .to_string();
    let watermark_text = preset
        .get("watermark_text")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    let watermark_pos = preset
        .get("watermark_pos")
        .and_then(|v| v.as_str())
        .unwrap_or("bottom_right")
        .to_string();
    let caption_style = preset
        .get("caption_style")
        .and_then(|v| v.as_str())
        .unwrap_or("bold")
        .to_string();
    let vertical_layout = preset
        .get("vertical_layout")
        .and_then(|v| v.as_str())
        .unwrap_or("center")
        .to_string();
    let normalize_lufs = preset
        .get("normalize_lufs")
        .and_then(|v| v.as_bool())
        .unwrap_or(true);
    let auto_duck_music = preset
        .get("auto_duck_music")
        .and_then(|v| v.as_bool())
        .unwrap_or(true);
    let discord_fit = preset
        .get("discord_fit")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);

    let conn = state.db.conn()?;
    conn.execute(
        "INSERT OR REPLACE INTO brand_presets \
         (id, name, watermark_text, watermark_pos, caption_style, vertical_layout, normalize_lufs, auto_duck_music, discord_fit, updated_at) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, datetime('now'))",
        rusqlite::params![
            &id,
            &name,
            &watermark_text,
            &watermark_pos,
            &caption_style,
            &vertical_layout,
            if normalize_lufs { 1i64 } else { 0i64 },
            if auto_duck_music { 1i64 } else { 0i64 },
            if discord_fit { 1i64 } else { 0i64 },
        ],
    )
    .map_err(|e| format!("Failed to save brand preset: {}", e))?;

    Ok(serde_json::json!({
        "id": id,
        "name": name,
        "watermark_text": watermark_text,
        "watermark_pos": watermark_pos,
        "caption_style": caption_style,
        "vertical_layout": vertical_layout,
        "normalize_lufs": normalize_lufs,
        "auto_duck_music": auto_duck_music,
        "discord_fit": discord_fit,
    }))
}

#[tauri::command]
fn delete_brand_preset(id: String, state: tauri::State<'_, AppState>) -> Result<(), String> {
    let conn = state.db.conn()?;
    conn.execute("DELETE FROM brand_presets WHERE id = ?1", rusqlite::params![id])
        .map_err(|e| format!("Failed to delete brand preset: {}", e))?;
    Ok(())
}

#[tauri::command]
fn list_speaker_profiles(
    state: tauri::State<'_, AppState>,
) -> Result<Vec<serde_json::Value>, String> {
    Ok(load_speaker_profiles(&state.db))
}

#[tauri::command]
fn save_speaker_profile(
    speaker_id: String,
    name: String,
    color: String,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    save_speaker_profile_in_db(&state.db, &speaker_id, &name, &color)
}

#[tauri::command]
fn delete_speaker_profile(
    speaker_id: String,
    state: tauri::State<'_, AppState>,
) -> Result<(), String> {
    delete_speaker_profile_in_db(&state.db, &speaker_id)
}

#[tauri::command]
async fn enroll_user_voice(
    audio_path: Option<String>,
    audio_base64: Option<String>,
    start_ms: Option<i64>,
    end_ms: Option<i64>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let sidecar = SIDECAR_STATE
        .get()
        .ok_or("Clip processing unavailable. Check Settings for status.")?;
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let _ = std::fs::create_dir_all(&app_data_dir);
    let vp_path = voiceprint_file_path(&app_data_dir);
    let vp_path_str = vp_path.to_string_lossy().to_string();

    let body = serde_json::json!({
        "audio_path": audio_path,
        "audio_base64": audio_base64,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "save_path": &vp_path_str,
    });

    let sidecar_clone = sidecar.clone();
    let res = tokio::task::spawn(async move {
        clipper::sidecar::sidecar_request(&sidecar_clone, "POST", "/voice/enroll", Some(body)).await
    })
    .await
    .map_err(|e| format!("Task error: {}", e))??;

    let sample_duration_s = res.get("sample_duration_s").and_then(|v| v.as_f64());
    let updated_at = res
        .get("updated_at")
        .or_else(|| res.get("created_at"))
        .and_then(|v| v.as_str())
        .map(str::to_string)
        .unwrap_or_else(|| chrono::Utc::now().to_rfc3339());
    let returned_path = res
        .get("path")
        .or_else(|| res.get("save_path"))
        .and_then(|v| v.as_str())
        .map(str::to_string)
        .unwrap_or(vp_path_str);

    Ok(serde_json::json!({
        "enrolled": true,
        "sample_duration_s": sample_duration_s,
        "updated_at": updated_at,
        "path": returned_path,
    }))
}

#[tauri::command]
fn get_voice_enrollment_status(
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    Ok(read_voice_enrollment_status(&app_data_dir, &state.db))
}

#[tauri::command]
fn clear_user_voice(state: tauri::State<'_, AppState>) -> Result<serde_json::Value, String> {
    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));
    let vp_path = voiceprint_file_path(&app_data_dir);
    if vp_path.exists() {
        std::fs::remove_file(&vp_path)
            .map_err(|e| format!("Failed to remove voiceprint: {}", e))?;
    }
    Ok(read_voice_enrollment_status(&app_data_dir, &state.db))
}

async fn export_ready_pack_inner(
    app_handle: &tauri::AppHandle,
    db: &Database,
    clip_id: &str,
    output_dir: Option<&str>,
    preset_id: Option<&str>,
) -> Result<serde_json::Value, String> {
    let clip = clipper::clips::get_clip(db, clip_id)?;
    let app_data_dir = app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));

    let title = clip.title.clone().unwrap_or_else(|| "Gaming Highlight".to_string());
    let slug: String = title
        .to_lowercase()
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() { c } else { '_' })
        .collect::<String>()
        .trim_matches('_')
        .chars()
        .take(36)
        .collect();
    let folder_name = format!(
        "{}_{}",
        if slug.is_empty() { "clip" } else { &slug },
        &clip.id.chars().take(6).collect::<String>()
    );
    let pack_dir = match output_dir.filter(|s| !s.trim().is_empty()) {
        Some(dir) => PathBuf::from(dir).join(&folder_name),
        None => app_data_dir.join("exports").join(&folder_name),
    };
    std::fs::create_dir_all(&pack_dir)
        .map_err(|e| format!("Failed to create export pack dir: {}", e))?;

    let mut files: Vec<String> = Vec::new();
    let source_mp4 = clip
        .edited_clip_path
        .as_deref()
        .filter(|p| std::path::Path::new(p).exists())
        .or_else(|| clip.clip_path.as_deref().filter(|p| std::path::Path::new(p).exists()))
        .map(PathBuf::from);

    if let Some(ref mp4) = source_mp4 {
        let dest_16x9 = pack_dir.join("clip_16x9.mp4");
        if std::fs::copy(mp4, &dest_16x9).is_ok() {
            files.push(dest_16x9.to_string_lossy().to_string());
        }
    }

    // Load brand preset if requested or active
    let preset = preset_id
        .and_then(|pid| {
            let conn = db.conn().ok()?;
            conn.query_row(
                "SELECT vertical_layout, caption_style, watermark_text, watermark_pos, normalize_lufs, discord_fit FROM brand_presets WHERE id = ?1",
                rusqlite::params![pid],
                |r| {
                    Ok(serde_json::json!({
                        "vertical_layout": r.get::<_, String>(0)?,
                        "caption_style": r.get::<_, String>(1)?,
                        "watermark_text": r.get::<_, String>(2)?,
                        "watermark_pos": r.get::<_, String>(3)?,
                        "normalize_lufs": r.get::<_, i64>(4)? != 0,
                        "discord_fit": r.get::<_, i64>(5)? != 0,
                    }))
                },
            )
            .ok()
        })
        .or_else(|| load_active_brand_preset(db));

    // Render 9:16 vertical version + peak-frame cover via sidecar if available
    if let Some(sidecar) = SIDECAR_STATE.get() {
        let dest_9x16 = pack_dir.join("clip_9x16.mp4");
        if std::path::Path::new(&clip.source_video).exists() {
            let mut body = serde_json::json!({
                "video_path": &clip.source_video,
                "start_ms": clip.start_time_ms,
                "end_ms": clip.end_time_ms,
                "output_path": dest_9x16.to_string_lossy().to_string(),
                "vertical_crop": true,
                "vertical_layout": preset.as_ref().and_then(|p| p["vertical_layout"].as_str()).unwrap_or("blur_canvas"),
                "burn_captions": clip.transcript_segments.is_some(),
                "caption_style": preset.as_ref().and_then(|p| p["caption_style"].as_str()).unwrap_or("bold"),
                "normalize_audio": preset.as_ref().and_then(|p| p["normalize_lufs"].as_bool()).unwrap_or(true),
                "discord_fit": preset.as_ref().and_then(|p| p["discord_fit"].as_bool()).unwrap_or(false),
            });
            if let Some(wm) = preset
                .as_ref()
                .and_then(|p| p["watermark_text"].as_str())
                .filter(|s| !s.trim().is_empty())
            {
                body["watermark_text"] = serde_json::json!(wm);
                body["watermark_pos"] = serde_json::json!(
                    preset.as_ref().and_then(|p| p["watermark_pos"].as_str()).unwrap_or("bottom_right")
                );
            }
            if clipper::sidecar::sidecar_request(sidecar, "POST", "/process", Some(body))
                .await
                .is_ok()
                && dest_9x16.exists()
            {
                files.push(dest_9x16.to_string_lossy().to_string());
            }
        }
    }

    let dest_thumb = pack_dir.join("cover.jpg");
    let mut thumb_ok = false;
    if let Some(ref thumb) = clip.thumbnail_path {
        let tp = std::path::Path::new(thumb);
        if tp.exists() && std::fs::copy(tp, &dest_thumb).is_ok() {
            files.push(dest_thumb.to_string_lossy().to_string());
            thumb_ok = true;
        }
    }
    if !thumb_ok {
        if let Some(sidecar) = SIDECAR_STATE.get() {
            if std::path::Path::new(&clip.source_video).exists() {
                let thumb_body = serde_json::json!({
                    "video_path": &clip.source_video,
                    "start_ms": clip.start_time_ms,
                    "end_ms": clip.end_time_ms,
                    "output_path": dest_thumb.to_string_lossy().to_string(),
                });
                if clipper::sidecar::sidecar_request(sidecar, "POST", "/thumbnail/peak", Some(thumb_body))
                    .await
                    .is_ok()
                    && dest_thumb.exists()
                {
                    files.push(dest_thumb.to_string_lossy().to_string());
                }
            }
        }
    }

    let viral = clip
        .game_id
        .as_deref()
        .map(|gid| {
            clipper::viral::load_cached_viral_benchmark(db, gid)
                .unwrap_or_else(|| clipper::viral::builtin_viral_benchmark(gid))
        })
        .unwrap_or_else(|| clipper::viral::builtin_viral_benchmark("generic"));

    let hashtags_str = viral.hashtags.join(" ");
    let caption = format!(
        "{}\n\n{}\n\n{}",
        title,
        clip.transcript.as_deref().unwrap_or("").trim(),
        hashtags_str
    )
    .trim()
    .to_string();

    let caption_path = pack_dir.join("caption.txt");
    let _ = std::fs::write(&caption_path, &caption);
    files.push(caption_path.to_string_lossy().to_string());

    Ok(serde_json::json!({
        "clip_id": clip.id,
        "pack_dir": pack_dir.to_string_lossy().to_string(),
        "files": files,
        "caption": caption,
        "hashtags": viral.hashtags,
    }))
}

#[tauri::command]
async fn export_ready_pack(
    clip_id: String,
    output_dir: Option<String>,
    preset_id: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    export_ready_pack_inner(
        &state.app_handle,
        &state.db,
        &clip_id,
        output_dir.as_deref(),
        preset_id.as_deref(),
    )
    .await
}

#[tauri::command]
async fn batch_schedule_approved(
    mode: String,
    platform: Option<String>,
    cadence_hours: Option<u32>,
    postiz_url: Option<String>,
    api_key: Option<String>,
    targets: Option<Vec<clipper::distribution::PostizTarget>>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let approved = clipper::clips::list_clips(&state.db, None, Some("approved"), 100)?;
    if approved.is_empty() {
        return Ok(serde_json::json!({
            "mode": mode,
            "processed": 0,
            "items": [],
            "message": "No approved clips waiting to schedule.",
        }));
    }

    let app_data_dir = state
        .app_handle
        .path()
        .app_data_dir()
        .unwrap_or_else(|_| PathBuf::from("."));

    if mode == "export_pack" {
        let batch_dir = app_data_dir.join("exports").join(format!(
            "batch_{}",
            chrono::Utc::now().format("%Y%m%d_%H%M%S")
        ));
        let batch_dir_str = batch_dir.to_string_lossy().to_string();
        let mut packs = Vec::new();
        for clip in &approved {
            if let Ok(pack) = export_ready_pack_inner(
                &state.app_handle,
                &state.db,
                &clip.id,
                Some(&batch_dir_str),
                None,
            )
            .await
            {
                packs.push(pack);
            }
        }
        return Ok(serde_json::json!({
            "mode": "export_pack",
            "processed": packs.len(),
            "batch_dir": batch_dir_str,
            "items": packs,
        }));
    }

    let step_hours = cadence_hours.unwrap_or(6).clamp(1, 168) as i64;
    let plat = platform.unwrap_or_else(|| "tiktok".to_string());
    let mut items = Vec::new();
    let use_postiz = api_key.as_deref().is_some_and(|k| !k.trim().is_empty())
        && targets.as_ref().is_some_and(|t| !t.is_empty());
    let p_url = postiz_url.unwrap_or_else(|| read_string_pref(&state.db, "postiz_url", "https://api.postiz.com"));

    for (idx, clip) in approved.iter().enumerate() {
        let sched_dt = chrono::Utc::now() + chrono::Duration::hours(1 + (idx as i64) * step_hours);
        let sched_iso = sched_dt.to_rfc3339();
        let title = clip.title.clone().unwrap_or_else(|| "Gaming Highlight".to_string());

        if use_postiz {
            let key = api_key.as_deref().unwrap_or("");
            let tgts = targets.as_deref().unwrap_or(&[]);
            let mp4 = clip
                .edited_clip_path
                .as_deref()
                .filter(|p| std::path::Path::new(p).exists())
                .or_else(|| clip.clip_path.as_deref().filter(|p| std::path::Path::new(p).exists()));
            let uploaded = if let Some(p) = mp4 {
                clipper::distribution::upload_media_file(&p_url, key, std::path::Path::new(p))
                    .await
                    .ok()
            } else {
                None
            };
            let post_res = clipper::distribution::create_multi_platform_post(
                &p_url,
                key,
                tgts,
                &title,
                &title,
                uploaded.as_ref(),
                "schedule",
                Some(&sched_iso),
            )
            .await;

            if let Ok(ref post_val) = post_res {
                if let Ok(conn) = state.db.conn() {
                    for (idx, t) in tgts.iter().enumerate() {
                        let pz_id = clipper::distribution::extract_postiz_post_id(post_val, idx);
                        let _ = conn.execute(
                            "INSERT INTO distribution_log (id, clip_id, platform, status, scheduled_at, postiz_post_id) VALUES (?1, ?2, ?3, 'scheduled', ?4, ?5)",
                            rusqlite::params![uuid::Uuid::new_v4().to_string(), &clip.id, &t.identifier, &sched_iso, pz_id],
                        );
                    }
                }
                items.push(serde_json::json!({
                    "clip_id": clip.id,
                    "title": title,
                    "scheduled_at": sched_iso,
                    "status": "scheduled",
                }));
            }
        } else if let Ok(conn) = state.db.conn() {
            let entry_id = uuid::Uuid::new_v4().to_string();
            let _ = conn.execute(
                "INSERT INTO distribution_log (id, clip_id, platform, status, scheduled_at) VALUES (?1, ?2, ?3, 'scheduled', ?4)",
                rusqlite::params![entry_id, &clip.id, &plat, &sched_iso],
            );
            items.push(serde_json::json!({
                "clip_id": clip.id,
                "title": title,
                "platform": plat,
                "scheduled_at": sched_iso,
                "status": "scheduled",
            }));
        }
    }

    Ok(serde_json::json!({
        "mode": mode,
        "processed": items.len(),
        "cadence_hours": step_hours,
        "items": items,
    }))
}

fn setup_file_logger(log_dir: &std::path::Path) {
    use std::fs::OpenOptions;
    use std::io::Write;

    let log_path = log_dir.join("gamepilot.log");

    let file = match OpenOptions::new().create(true).append(true).open(&log_path) {
        Ok(f) => f,
        Err(e) => {
            eprintln!("Cannot open log file {}: {}. Logging to stderr.", log_path.display(), e);
            return;
        }
    };
    let target = Box::new(file);

    env_logger::Builder::from_default_env()
        .filter_level(log::LevelFilter::Info)
        .format(|buf, record| {
            writeln!(
                buf,
                "{} [{}] {} — {}",
                chrono::Local::now().format("%Y-%m-%d %H:%M:%S"),
                record.level(),
                record.target(),
                record.args()
            )
        })
        .target(env_logger::Target::Pipe(target))
        .init();

    log::info!("GamePilot v{} started. Log: {}", env!("CARGO_PKG_VERSION"), log_path.display());
}

// ---------------------------------------------------------------------------
// AI provider (Local / Gemini / Hybrid) + Whop settings persistence
// ---------------------------------------------------------------------------

pub(crate) const AI_PROVIDERS: &[&str] = &["local", "gemini", "hybrid"];
pub(crate) const DEFAULT_GEMINI_MODEL: &str = "gemini-helium";

fn write_string_pref(db: &Database, key: &str, value: &str) -> Result<(), String> {
    let conn = db.conn()?;
    conn.execute(
        "INSERT OR REPLACE INTO user_preferences (key, value, updated_at) VALUES (?1, ?2, datetime('now'))",
        rusqlite::params![key, value],
    )
    .map_err(|e| format!("DB error: {}", e))?;
    Ok(())
}

fn normalize_ai_provider(v: &str) -> Option<String> {
    let low = v.trim().to_lowercase();
    AI_PROVIDERS.contains(&low.as_str()).then_some(low)
}

fn read_ai_provider_pref(db: &Database) -> String {
    normalize_ai_provider(&read_string_pref(db, "ai_provider", "local")).unwrap_or_else(|| "local".to_string())
}

fn read_gemini_model_pref(db: &Database) -> String {
    let m = read_string_pref(db, "gemini_model", DEFAULT_GEMINI_MODEL);
    if m.trim().is_empty() {
        DEFAULT_GEMINI_MODEL.to_string()
    } else {
        m.trim().to_string()
    }
}

fn build_ai_provider_settings(db: &Database) -> serde_json::Value {
    let provider = read_ai_provider_pref(db);
    let gemini_api_key = read_string_pref(db, "gemini_api_key", "");
    let whop_api_key = read_string_pref(db, "whop_api_key", "");
    let whop_company_id = read_string_pref(db, "whop_company_id", "");
    serde_json::json!({
        "ai_provider": provider,
        "mode": provider,
        "local_model": read_ollama_model_pref(db),
        "ollama_url": read_string_pref(db, "ollama_url", "http://localhost:11434"),
        "gemini_api_key": gemini_api_key,
        "gemini_model": read_gemini_model_pref(db),
        "gemini_configured": !gemini_api_key.trim().is_empty(),
        "whop_api_key": whop_api_key,
        "whop_company_id": whop_company_id,
        "whop_configured": !whop_api_key.trim().is_empty(),
    })
}

/// Apply a partial settings update. Accepts `ai_provider` or `mode`, `local_model`
/// (alias `ollama_model`), `gemini_api_key`, `gemini_model`, `whop_api_key`, `whop_company_id`.
fn apply_ai_provider_settings(db: &Database, settings: &serde_json::Value) -> Result<(), String> {
    let obj = settings.as_object().ok_or("settings must be an object")?;
    let get = |k: &str| obj.get(k).and_then(|v| v.as_str()).map(|s| s.trim().to_string());

    if let Some(p) = get("ai_provider").or_else(|| get("mode")) {
        let norm = normalize_ai_provider(&p)
            .ok_or_else(|| format!("ai_provider must be one of {:?}, got '{}'", AI_PROVIDERS, p))?;
        write_string_pref(db, "ai_provider", &norm)?;
    }
    if let Some(m) = get("local_model").or_else(|| get("ollama_model")).filter(|m| !m.is_empty()) {
        write_string_pref(db, "ollama_model", &m)?;
    }
    if let Some(m) = get("gemini_model") {
        let m = if m.is_empty() { DEFAULT_GEMINI_MODEL.to_string() } else { m };
        write_string_pref(db, "gemini_model", &m)?;
    }
    for key in ["gemini_api_key", "whop_api_key", "whop_company_id"] {
        if let Some(v) = get(key) {
            write_string_pref(db, key, &v)?;
        }
    }
    Ok(())
}

#[tauri::command]
fn get_ai_provider_settings(state: tauri::State<'_, AppState>) -> Result<serde_json::Value, String> {
    Ok(build_ai_provider_settings(&state.db))
}

#[tauri::command]
fn save_ai_provider_settings(
    settings: serde_json::Value,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    apply_ai_provider_settings(&state.db, &settings)?;
    Ok(build_ai_provider_settings(&state.db))
}

fn require_sidecar(feature: &str) -> Result<std::sync::Arc<clipper::sidecar::SidecarState>, String> {
    SIDECAR_STATE
        .get()
        .cloned()
        .ok_or_else(|| format!("Clip processing sidecar is not running; cannot {}. Restart it from Settings.", feature))
}

#[tauri::command]
async fn test_gemini_connection(
    api_key: Option<String>,
    model: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let key = api_key
        .map(|k| k.trim().to_string())
        .filter(|k| !k.is_empty())
        .unwrap_or_else(|| read_string_pref(&state.db, "gemini_api_key", "").trim().to_string());
    if key.is_empty() {
        return Err("Gemini API key is required. Paste it in Settings → AI Brain Provider.".to_string());
    }
    let model = model
        .map(|m| m.trim().to_string())
        .filter(|m| !m.is_empty())
        .unwrap_or_else(|| read_gemini_model_pref(&state.db));
    let sidecar = require_sidecar("test Gemini")?;
    let body = serde_json::json!({ "api_key": key, "model": model });
    clipper::sidecar::sidecar_request(&sidecar, "POST", "/ai/test-gemini", Some(body)).await
}

#[tauri::command]
async fn detect_best_local_model(state: tauri::State<'_, AppState>) -> Result<serde_json::Value, String> {
    let ollama_url = {
        let v = read_string_pref(&state.db, "ollama_url", "http://localhost:11434");
        if v.trim().is_empty() { "http://localhost:11434".to_string() } else { v.trim().to_string() }
    };
    let sidecar = require_sidecar("detect the best local model")?;
    let path = format!("/ai/best-local-model?ollama_url={}", urlencoding::encode(&ollama_url));
    clipper::sidecar::sidecar_request(&sidecar, "GET", &path, None).await
}

// ---------------------------------------------------------------------------
// Auto-Meme & Soundboard Studio + Trending calibration (sidecar proxies)
// ---------------------------------------------------------------------------

fn merge_json_options(body: &mut serde_json::Value, options: Option<serde_json::Value>) {
    if let (Some(serde_json::Value::Object(opts)), Some(obj)) = (options, body.as_object_mut()) {
        for (k, v) in opts {
            obj.entry(k).or_insert(v);
        }
    }
}

/// Snake_case sidecar body for a stored clip: `video_path`, `start_ms`, `end_ms`,
/// `game_id`, `transcript`, `caption_segments`, `mood`.
fn clip_meme_context(db: &Database, clip_id: &str) -> Result<serde_json::Map<String, serde_json::Value>, String> {
    let clip = clipper::clips::get_clip(db, clip_id)?;
    let has_clip_file = clip
        .clip_path
        .as_deref()
        .map(|p| !p.trim().is_empty() && std::path::Path::new(p).exists())
        .unwrap_or(false);
    // Prefer the extracted clip file (times relative to 0); fall back to the source VOD window.
    let (video_path, start_ms, end_ms) = if has_clip_file {
        let dur = clip.duration_ms.unwrap_or(clip.end_time_ms - clip.start_time_ms).max(0);
        (clip.clip_path.clone().unwrap_or_default(), 0, dur)
    } else {
        (clip.source_video.clone(), clip.start_time_ms, clip.end_time_ms)
    };
    let mood = clip
        .mood_scores
        .as_deref()
        .and_then(|s| serde_json::from_str::<serde_json::Map<String, serde_json::Value>>(s).ok())
        .and_then(|m| {
            m.into_iter()
                .filter_map(|(k, v)| v.as_f64().map(|f| (k, f)))
                .max_by(|a, b| a.1.partial_cmp(&b.1).unwrap_or(std::cmp::Ordering::Equal))
                .map(|(k, _)| k)
        })
        .unwrap_or_else(|| "auto".to_string());
    let mut m = serde_json::Map::new();
    m.insert("clip_id".into(), serde_json::json!(clip.id));
    m.insert("video_path".into(), serde_json::json!(video_path));
    m.insert("start_ms".into(), serde_json::json!(start_ms));
    m.insert("end_ms".into(), serde_json::json!(end_ms));
    m.insert("game_id".into(), serde_json::json!(clip.game_id.unwrap_or_else(|| "generic".to_string())));
    m.insert("transcript".into(), serde_json::json!(clip.transcript.unwrap_or_default()));
    m.insert("mood".into(), serde_json::json!(mood));
    if let Some(segs) = clip
        .transcript_segments
        .as_deref()
        .and_then(|s| serde_json::from_str::<serde_json::Value>(s).ok())
    {
        m.insert("caption_segments".into(), segs);
    }
    Ok(m)
}

fn put_opt<T: serde::Serialize>(m: &mut serde_json::Map<String, serde_json::Value>, key: &str, v: Option<T>) {
    if let Some(v) = v {
        m.insert(key.to_string(), serde_json::json!(v));
    }
}

fn non_empty(v: Option<String>) -> Option<String> {
    v.map(|s| s.trim().to_string()).filter(|s| !s.is_empty())
}

#[tauri::command]
async fn get_trending_meme_catalog(
    giphy_api_key: Option<String>,
    scrapebadger_api_key: Option<String>,
    game_id: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let giphy = non_empty(giphy_api_key).unwrap_or_else(|| read_string_pref(&state.db, "giphy_api_key", ""));
    let scrape =
        non_empty(scrapebadger_api_key).unwrap_or_else(|| read_string_pref(&state.db, "scrapebadger_api_key", ""));
    let mut query: Vec<String> = Vec::new();
    for (k, v) in [("giphy_api_key", giphy), ("scrapebadger_api_key", scrape)] {
        if !v.trim().is_empty() {
            query.push(format!("{}={}", k, urlencoding::encode(v.trim())));
        }
    }
    if let Some(g) = non_empty(game_id) {
        query.push(format!("game_id={}", urlencoding::encode(&g)));
    }
    let path = if query.is_empty() {
        "/memes/catalog".to_string()
    } else {
        format!("/memes/catalog?{}", query.join("&"))
    };
    let sidecar = require_sidecar("load the meme catalog")?;
    clipper::sidecar::sidecar_request(&sidecar, "GET", &path, None).await
}

/// Plan meme overlays + SFX cues. Pass either `clip_id` (stored clip) or `video_path`;
/// explicit arguments override values inferred from the stored clip.
#[allow(clippy::too_many_arguments)]
#[tauri::command]
async fn auto_plan_clip_memes(
    clip_id: Option<String>,
    video_path: Option<String>,
    start_ms: Option<i64>,
    end_ms: Option<i64>,
    mood: Option<String>,
    game_id: Option<String>,
    transcript: Option<String>,
    preset: Option<String>,
    whop_mode: Option<bool>,
    options: Option<serde_json::Value>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let mut m = match non_empty(clip_id) {
        Some(cid) => clip_meme_context(&state.db, &cid)?,
        None => serde_json::Map::new(),
    };
    put_opt(&mut m, "video_path", non_empty(video_path));
    put_opt(&mut m, "start_ms", start_ms);
    put_opt(&mut m, "end_ms", end_ms);
    put_opt(&mut m, "mood", non_empty(mood));
    put_opt(&mut m, "game_id", non_empty(game_id));
    put_opt(&mut m, "transcript", transcript);
    m.insert("preset".into(), serde_json::json!(non_empty(preset).unwrap_or_else(|| "viral_meme".to_string())));
    m.insert("whop_mode".into(), serde_json::json!(whop_mode.unwrap_or(false)));
    m.remove("caption_segments");
    if !m.get("video_path").and_then(|v| v.as_str()).map(|s| !s.is_empty()).unwrap_or(false) {
        return Err("clip_id or video_path is required to plan memes.".to_string());
    }
    let mut body = serde_json::Value::Object(m);
    merge_json_options(&mut body, options);
    let sidecar = require_sidecar("plan memes")?;
    clipper::sidecar::sidecar_request(&sidecar, "POST", "/memes/auto-plan", Some(body)).await
}

/// Render a planned meme clip to MP4. Pass either `clip_id` or `video_path`.
/// `output_path` defaults to `<app_data>/clips/auto_memes/<name>_meme_<ts>.mp4`.
#[allow(clippy::too_many_arguments)]
#[tauri::command]
async fn render_auto_meme_clip(
    plan: serde_json::Value,
    clip_id: Option<String>,
    video_path: Option<String>,
    output_path: Option<String>,
    burn_captions: Option<bool>,
    caption_segments: Option<serde_json::Value>,
    vertical_9x16: Option<bool>,
    normalize_lufs: Option<bool>,
    options: Option<serde_json::Value>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let mut m = match non_empty(clip_id) {
        Some(cid) => clip_meme_context(&state.db, &cid)?,
        None => serde_json::Map::new(),
    };
    let explicit_video = non_empty(video_path);
    if explicit_video.is_none() && m.get("start_ms").and_then(|v| v.as_i64()).unwrap_or(0) > 0 {
        return Err("This clip has not been extracted to its own file yet; export it first or pass video_path.".to_string());
    }
    put_opt(&mut m, "video_path", explicit_video);
    let video = m
        .get("video_path")
        .and_then(|v| v.as_str())
        .map(str::to_string)
        .filter(|s| !s.is_empty())
        .ok_or("clip_id or video_path is required to render a meme clip.")?;
    let output = match non_empty(output_path) {
        Some(p) => p,
        None => {
            let app_data_dir = state.app_handle.path().app_data_dir().unwrap_or_else(|_| PathBuf::from("."));
            let dir = app_data_dir.join("clips").join("auto_memes");
            let _ = std::fs::create_dir_all(&dir);
            let stem = std::path::Path::new(&video)
                .file_stem()
                .map(|s| s.to_string_lossy().to_string())
                .unwrap_or_else(|| "clip".to_string());
            dir.join(format!("{}_meme_{}.mp4", stem, chrono::Utc::now().format("%Y%m%d_%H%M%S")))
                .to_string_lossy()
                .to_string()
        }
    };
    m.insert("output_path".into(), serde_json::json!(output));
    m.insert("plan".into(), plan);
    m.insert("burn_captions".into(), serde_json::json!(burn_captions.unwrap_or(true)));
    m.insert("vertical_9x16".into(), serde_json::json!(vertical_9x16.unwrap_or(false)));
    m.insert("normalize_lufs".into(), serde_json::json!(normalize_lufs.unwrap_or(true)));
    if let Some(segs) = caption_segments {
        m.insert("caption_segments".into(), segs);
    }
    for k in ["mood", "transcript", "game_id", "start_ms", "end_ms"] {
        m.remove(k);
    }
    let mut body = serde_json::Value::Object(m);
    merge_json_options(&mut body, options);
    let sidecar = require_sidecar("render the meme clip")?;
    clipper::sidecar::sidecar_request(&sidecar, "POST", "/memes/render", Some(body)).await
}

#[tauri::command]
async fn run_trending_calibration(
    game_id: Option<String>,
    channels: Option<Vec<String>>,
    options: Option<serde_json::Value>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let app_data_dir = state.app_handle.path().app_data_dir().unwrap_or_else(|_| PathBuf::from("."));
    let mut body = serde_json::json!({
        "db_path": app_data_dir.join("gamepilot.db").to_string_lossy(),
        "game_id": game_id.map(|g| g.trim().to_string()).filter(|g| !g.is_empty()),
        "channels": channels,
    });
    merge_json_options(&mut body, options);
    let sidecar = require_sidecar("run trending calibration")?;
    clipper::sidecar::sidecar_request(&sidecar, "POST", "/eval/trending-calibration", Some(body)).await
}

// ---------------------------------------------------------------------------
// Whop Content Rewards commands
// ---------------------------------------------------------------------------

#[tauri::command]
fn list_whop_campaigns(state: tauri::State<'_, AppState>) -> Result<Vec<clipper::whop::WhopCampaign>, String> {
    let conn = state.db.conn()?;
    clipper::whop::list_whop_campaigns(&conn)
}

#[tauri::command]
fn upsert_whop_campaign(
    campaign: clipper::whop::WhopCampaign,
    state: tauri::State<'_, AppState>,
) -> Result<clipper::whop::WhopCampaign, String> {
    let conn = state.db.conn()?;
    clipper::whop::upsert_whop_campaign(&conn, &campaign)
}

#[tauri::command]
fn delete_whop_campaign(id: String, state: tauri::State<'_, AppState>) -> Result<bool, String> {
    let conn = state.db.conn()?;
    clipper::whop::delete_whop_campaign(&conn, id.trim())
}

#[tauri::command]
fn list_whop_submissions(
    campaign_id: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<Vec<clipper::whop::WhopSubmission>, String> {
    let conn = state.db.conn()?;
    clipper::whop::list_whop_submissions(&conn, campaign_id.as_deref())
}

#[tauri::command]
fn create_whop_submission(
    submission: clipper::whop::WhopSubmission,
    state: tauri::State<'_, AppState>,
) -> Result<clipper::whop::WhopSubmission, String> {
    let conn = state.db.conn()?;
    clipper::whop::create_whop_submission(&conn, &submission)
}

#[allow(clippy::too_many_arguments)]
#[tauri::command]
fn update_whop_submission(
    id: String,
    status: Option<String>,
    post_url: Option<String>,
    posted_url: Option<String>,
    platform: Option<String>,
    views: Option<i64>,
    notes: Option<String>,
    submitted_at: Option<String>,
    estimated_payout: Option<f64>,
    state: tauri::State<'_, AppState>,
) -> Result<clipper::whop::WhopSubmission, String> {
    let patch = clipper::whop::WhopSubmissionPatch {
        status,
        post_url: post_url.or(posted_url),
        platform,
        views,
        notes,
        submitted_at,
        estimated_payout,
    };
    let conn = state.db.conn()?;
    clipper::whop::update_whop_submission(&conn, id.trim(), &patch)
}

#[tauri::command]
fn delete_whop_submission(id: String, state: tauri::State<'_, AppState>) -> Result<bool, String> {
    let conn = state.db.conn()?;
    clipper::whop::delete_whop_submission(&conn, id.trim())
}

/// Validate a clip against a Whop campaign. Clip facts are inferred from the stored
/// clip (`clip_id`) when available; explicit arguments override the inference.
#[allow(clippy::too_many_arguments)]
#[tauri::command]
fn validate_clip_for_whop(
    campaign_id: String,
    clip_id: Option<String>,
    clip_duration_s: Option<f64>,
    has_captions: Option<bool>,
    has_meme_or_sfx: Option<bool>,
    is_vertical_9x16: Option<bool>,
    caption_text: Option<String>,
    posted_at: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<clipper::whop::WhopComplianceReport, String> {
    let campaign = {
        let conn = state.db.conn()?;
        clipper::whop::get_whop_campaign(&conn, campaign_id.trim())?
            .ok_or_else(|| format!("Whop campaign '{}' not found", campaign_id))?
    };
    let clip = match clip_id.as_deref().map(str::trim).filter(|c| !c.is_empty()) {
        Some(cid) => match clipper::clips::get_clip(&state.db, cid) {
            Ok(c) => Some(c),
            // Allow demo/in-memory clips when explicit clip_duration_s is provided.
            Err(_) if clip_duration_s.is_some() => None,
            Err(e) => return Err(e),
        },
        None => None,
    };
    let inferred_duration = clip.as_ref().map(|c| {
        c.duration_ms.unwrap_or(c.end_time_ms - c.start_time_ms).max(0) as f64 / 1000.0
    });
    let duration = clip_duration_s
        .or(inferred_duration)
        .ok_or("clip_duration_s or clip_id is required")?;
    let has_edit = clip
        .as_ref()
        .and_then(|c| c.edited_clip_path.as_deref())
        .map(|p| !p.trim().is_empty())
        .unwrap_or(false);
    let inferred_vertical = has_edit
        || clip
            .as_ref()
            .and_then(|c| c.format_recommendation.as_deref())
            .map(|f| {
                let low = f.to_lowercase();
                low.contains("vertical")
                    || low.contains("9x16")
                    || low.contains("9:16")
                    || low.contains("shorts")
                    || low.contains("tiktok")
            })
            .unwrap_or(false);
    let inferred_captions = clip
        .as_ref()
        .map(|c| c.transcript.as_deref().map(|t| !t.trim().is_empty()).unwrap_or(false))
        .unwrap_or(false);
    let auto_fx = read_bool_pref(&state.db, "auto_stickers_sfx", true);
    // Treat a forwarded clip title (no `#` or `@`) as advisory rather than a post caption.
    let explicit_caption = caption_text
        .as_deref()
        .map(str::trim)
        .filter(|c| !c.is_empty() && (c.contains('#') || c.contains('@')));
    let ctx = clipper::whop::WhopComplianceContext {
        caption_text: explicit_caption,
        posted_at: posted_at.as_deref().and_then(clipper::whop::parse_timestamp),
        now: None,
    };
    Ok(clipper::whop::validate_clip_for_whop_campaign_with(
        duration,
        has_captions.unwrap_or(inferred_captions),
        has_meme_or_sfx.unwrap_or(has_edit && auto_fx),
        is_vertical_9x16.unwrap_or(inferred_vertical),
        &campaign,
        &ctx,
    ))
}

#[tauri::command]
async fn test_whop_connection(
    api_key: Option<String>,
    company_id: Option<String>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let key = api_key
        .filter(|k| !k.trim().is_empty())
        .unwrap_or_else(|| read_string_pref(&state.db, "whop_api_key", ""));
    let company = company_id
        .filter(|c| !c.trim().is_empty())
        .unwrap_or_else(|| read_string_pref(&state.db, "whop_company_id", ""));
    clipper::whop::test_whop_connection_at(clipper::whop::WHOP_API_BASE, &key, Some(&company)).await
}

#[tauri::command]
async fn sync_whop_exports(
    resources: Option<Vec<String>>,
    state: tauri::State<'_, AppState>,
) -> Result<serde_json::Value, String> {
    let key = read_string_pref(&state.db, "whop_api_key", "");
    let company = read_string_pref(&state.db, "whop_company_id", "");
    if key.trim().is_empty() {
        return Err("Whop API key is required. Add it in Settings → Integrations.".to_string());
    }
    if company.trim().is_empty() {
        return Err("Whop company/account ID (biz_...) is required to sync exports.".to_string());
    }
    let wanted: Vec<String> = resources
        .filter(|r| !r.is_empty())
        .unwrap_or_else(|| clipper::whop::SUPPORTED_EXPORT_RESOURCES.iter().map(|s| s.to_string()).collect());
    let mut results = Vec::new();
    for resource in wanted {
        match clipper::whop::create_whop_export(&key, resource.trim(), &company).await {
            Ok(export) => results.push(serde_json::json!({ "resource": resource, "ok": true, "export": export })),
            Err(e) => results.push(serde_json::json!({ "resource": resource, "ok": false, "error": e })),
        }
    }
    let ok_count = results.iter().filter(|r| r["ok"] == true).count();
    Ok(serde_json::json!({
        "results": results,
        "ok_count": ok_count,
        "synced_at": chrono::Utc::now().to_rfc3339(),
    }))
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let fallback_dir = dirs::data_dir()
        .unwrap_or_else(|| PathBuf::from("."))
        .join("com.gamepilot.app");
    std::fs::create_dir_all(&fallback_dir).ok();
    setup_file_logger(&fallback_dir);

    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_fs::init())
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .setup(|app| {
            let app_data_dir = app
                .path()
                .app_data_dir()
                .unwrap_or_else(|_| PathBuf::from("."));
            std::fs::create_dir_all(&app_data_dir).ok();
            let db_path = app_data_dir.join("gamepilot.db");

            let db = Database::open(&db_path).expect("Failed to open database");
            let cleaned = cleanup_stale_processing_jobs(&db);
            if cleaned > 0 {
                log::info!("Marked {} interrupted processing job(s) from previous session as failed", cleaned);
            }
            let handle = app.handle().clone();

            app.manage(AppState { db, app_handle: handle.clone() });

            // Hardware registration runs off the main thread so the window renders immediately
            let db_for_hw = Database::open(&db_path).ok();
            std::thread::spawn(move || {
                let hw = hardware::collect_hardware_info();
                let device_id = {
                    use sha2::Digest;
                    let mut hasher = sha2::Sha256::new();
                    hasher.update(hw.hostname.as_bytes());
                    hasher.update(hw.cpu_model.as_bytes());
                    format!("dev-{}", hex::encode(&hasher.finalize()[..8]))
                };
                if let Some(db) = db_for_hw {
                    if let Ok(conn) = db.conn() {
                        conn.execute(
                            "INSERT OR REPLACE INTO devices (id, hostname, os_name, os_version, cpu_model, cpu_cores, cpu_threads, gpu_model, gpu_vram_mb, ram_total_mb, updated_at) \
                             VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, datetime('now'))",
                            rusqlite::params![device_id, hw.hostname, hw.os_name, hw.os_version, hw.cpu_model, hw.cpu_cores, hw.cpu_threads, hw.gpu_model, hw.gpu_vram_mb, hw.ram_total_mb],
                        ).ok();
                    }
                }
            });

            let sidecar = std::sync::Arc::new(clipper::sidecar::SidecarState::new());
            SIDECAR_STATE.set(sidecar.clone()).ok();
            tauri::async_runtime::spawn(async move {
                match clipper::sidecar::spawn_sidecar_with_retry(&sidecar).await {
                    Ok(()) => log::info!("Clipper sidecar started"),
                    Err(e) => log::warn!("Clipper sidecar failed to start: {} (clipper features unavailable until manually restarted from Settings)", e),
                }
            });

            reload_file_watcher(app.handle().clone());
            clipper::telemetry::start_telemetry_recorder(app.handle().clone());

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_hardware_info,
            get_process_info,
            get_telemetry_sample,
            get_self_metrics,
            is_game_running,
            analyze_disk_for_instance,
            get_governor_status,
            discover_all_games,
            discover_steam_games,
            check_league_game_active,
            get_league_live_data,
            get_poe_currency_prices,
            discover_poe_instances,
            lookup_runescape_player,
            lookup_ge_price,
            discover_runescape_instances,
            discover_launchers,
            discover_all_instances,
            scan_instance,
            analyze_mods,
            get_mod_metadata_version,
            analyze_configs,
            analyze_crashes,
            get_modpack_health,
            get_recommendations,
            get_recommendations_for_path,
            update_recommendation_status,
            save_recommendation,
            evaluate_recommendation_outcomes,
            get_recommendation_outcomes,
            get_recommendation_statuses,
            detect_java,
            launch_instance,
            store_session_telemetry,
            auto_detect_and_manage_session,
            end_session,
            get_sessions,
            get_session_report,
            apply_jvm_settings,
            backup_file,
            rollback_file,
            delete_instance,
            save_instance,
            get_saved_instances,
            add_ignore_rule,
            get_ignore_rules,
            remove_ignore_rule,
            delete_all_data,
            get_preference,
            set_preference,
            preview_config_change,
            apply_config_change,
            apply_config_change_auto,
            get_optimization_history,
            export_user_data,
            tail_game_log,
            store_telemetry_summary,
            store_fps_observation,
            get_telemetry_summaries,
            search_modrinth_mods,
            get_modrinth_mod_versions,
            install_modrinth_mod,
            remove_mod,
            enable_mod,
            save_launch_profile,
            get_launch_profile,
            delete_launch_profile,
            record_process_observation,
            get_tarkov_ammo_data,
            search_tarkov_item,
            export_optimization_profile,
            import_optimization_profile,
            share_to_discord,
            test_discord_webhook,
            capture_screen,
            detect_running_game,
            detect_all_running_games,
            toggle_overlay,
            show_overlay,
            hide_overlay,
            migrate_instance_to_drive,
            delete_migrated_instance,
            scan_bloatware,
            shell_open,
            list_clips,
            get_clip_status_counts,
            list_pending_review_clips,
            get_pending_counts_by_game,
            clear_pending_review_queue,
            suggest_review_note,
            analyze_montage_music,
            save_clip_edited_path,
            get_clip,
            update_clip_status,
            update_clip_metadata,
            delete_clips_bulk,
            delete_clips_by_source_video,
            submit_clip_feedback,
            get_feedback_summary,
            get_ai_feedback_dashboard,
            get_mood_profiles,
            get_sidecar_status,
            get_log_path,
            process_video_file,
            process_batch_videos,
            pause_processing_queue,
            resume_processing_queue,
            get_queue_control_status,
            scan_watch_folders,
            scan_and_process_watch_folders,
            list_processing_skills,
            save_processing_skill,
            delete_processing_skill,
            list_game_skills,
            generate_game_skill,
            save_game_skill,
            evolve_game_skill,
            run_agentic_skill_revision,
            apply_agentic_skill_proposal,
            revert_game_skill,
            get_game_skill_history,
            run_offline_eval_harness,
            run_vod_benchmark,
            run_vod_optimize,
            get_game_calibration,
            sync_game_viral_benchmarks,
            get_telemetry_status,
            get_telemetry_events,
            generate_cs2_gsi_config,
            build_themed_compilation,
            list_native_assets,
            list_brand_presets,
            save_brand_preset,
            delete_brand_preset,
            list_speaker_profiles,
            save_speaker_profile,
            delete_speaker_profile,
            enroll_user_voice,
            get_voice_enrollment_status,
            clear_user_voice,
            export_ready_pack,
            proxy_giphy_text,
            batch_schedule_approved,
            unload_ai_resources,
            cancel_processing_job,
            get_processing_jobs,
            get_clipper_config,
            set_clipper_config,
            delete_processing_job,
            clear_completed_jobs,
            clear_processing_queue,
            restart_sidecar_cmd,
            connect_sidecar,
            save_composition,
            load_composition,
            get_clip_signals,
            get_distribution_history,
            schedule_post,
            delete_distribution_entry,
            update_distribution_entry,
            clear_distribution_queue,
            export_clip,
            get_clip_audio_tracks,
            render_clip_preview,
            generate_ai_edit,
            generate_thumbnails,
            generate_viral_thumbnails,
            set_clip_thumbnail,
            preview_effect,
            get_model_status,
            download_model,
            test_ollama,
            proxy_giphy,
            proxy_freesound,
            get_sfx_list,
            proxy_trending_sounds,
            check_postiz_status,
            generate_postiz_compose,
            start_local_postiz,
            stop_local_postiz,
            fetch_postiz_integrations,
            publish_clip_to_postiz,
            share_clip_to_discord,
            post_to_postiz,
            list_whop_campaigns,
            upsert_whop_campaign,
            delete_whop_campaign,
            list_whop_submissions,
            create_whop_submission,
            update_whop_submission,
            delete_whop_submission,
            validate_clip_for_whop,
            test_whop_connection,
            sync_whop_exports,
            get_ai_provider_settings,
            save_ai_provider_settings,
            test_gemini_connection,
            detect_best_local_model,
            get_trending_meme_catalog,
            auto_plan_clip_memes,
            render_auto_meme_clip,
            run_trending_calibration,
        ])
        .on_window_event(|window, event| {
            if window.label() == "main" {
                if let tauri::WindowEvent::CloseRequested { .. } = event {
                    if let Some(sidecar) = SIDECAR_STATE.get() {
                        clipper::sidecar::stop_sidecar_sync(sidecar);
                    }
                    window.app_handle().exit(0);
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|_app_handle, event| {
            if let tauri::RunEvent::Exit = event {
                if let Some(sidecar) = SIDECAR_STATE.get() {
                    clipper::sidecar::stop_sidecar_sync(sidecar);
                }
            }
        });
}

#[cfg(test)]
mod job_lifecycle_tests {
    use super::*;

    #[test]
    fn sort_video_paths_shortest_first_orders_by_file_size() {
        let dir = std::env::temp_dir().join(format!("gp_sjf_{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let big = dir.join("long_vod.mp4");
        let small = dir.join("short_clip.mp4");
        let mid = dir.join("medium.mp4");
        std::fs::write(&big, vec![0u8; 4096]).unwrap();
        std::fs::write(&small, vec![0u8; 64]).unwrap();
        std::fs::write(&mid, vec![0u8; 512]).unwrap();

        let mut list = vec![
            big.to_string_lossy().to_string(),
            mid.to_string_lossy().to_string(),
            small.to_string_lossy().to_string(),
        ];
        sort_video_paths_shortest_first(&mut list);
        assert_eq!(list[0], small.to_string_lossy().to_string());
        assert_eq!(list[1], mid.to_string_lossy().to_string());
        assert_eq!(list[2], big.to_string_lossy().to_string());

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn cleanup_stale_jobs_marks_non_terminal_jobs_failed_and_preserves_done() {
        let tmp = std::env::temp_dir().join(format!("gp_job_cleanup_{}.db", uuid::Uuid::new_v4()));
        let db = Database::open(&tmp).expect("open temp db");
        {
            let conn = db.conn().unwrap();
            conn.execute(
                "INSERT INTO processing_jobs (id, source_video, status, progress, stage_detail) VALUES ('j-stale', 'pubg.mp4', 'scoring', 0.4, 'Cancelling...')",
                [],
            ).unwrap();
            conn.execute(
                "INSERT INTO processing_jobs (id, source_video, status, progress, stage_detail) VALUES ('j-done', 'lol.mp4', 'done', 1.0, 'Complete')",
                [],
            ).unwrap();
        }

        let cleaned = cleanup_stale_processing_jobs(&db);
        assert_eq!(cleaned, 1);

        let conn = db.conn().unwrap();
        let (st_stale, err_stale): (String, Option<String>) = conn
            .query_row("SELECT status, error FROM processing_jobs WHERE id = 'j-stale'", [], |r| Ok((r.get(0)?, r.get(1)?)))
            .unwrap();
        assert_eq!(st_stale, "failed");
        assert_eq!(err_stale.as_deref(), Some("Interrupted when app closed"));

        let st_done: String = conn
            .query_row("SELECT status FROM processing_jobs WHERE id = 'j-done'", [], |r| r.get(0))
            .unwrap();
        assert_eq!(st_done, "done");

        drop(conn);
        drop(db);
        let _ = std::fs::remove_file(&tmp);
    }

    #[test]
    fn mark_job_cancelled_immediately_transitions_orphaned_job() {
        let tmp = std::env::temp_dir().join(format!("gp_job_cancel_{}.db", uuid::Uuid::new_v4()));
        let db = Database::open(&tmp).expect("open temp db");
        {
            let conn = db.conn().unwrap();
            conn.execute(
                "INSERT INTO processing_jobs (id, source_video, status, progress, stage_detail) VALUES ('j-orphan', 'pubg2.mp4', 'detecting', 0.1, 'Transcribing...')",
                [],
            ).unwrap();
        }

        assert!(mark_job_cancelled_in_db(&db, "j-orphan"));
        assert!(!mark_job_cancelled_in_db(&db, "j-orphan"));

        let conn = db.conn().unwrap();
        let (status, err): (String, Option<String>) = conn
            .query_row("SELECT status, error FROM processing_jobs WHERE id = 'j-orphan'", [], |r| Ok((r.get(0)?, r.get(1)?)))
            .unwrap();
        assert_eq!(status, "failed");
        assert_eq!(err.as_deref(), Some("Cancelled by user"));

        drop(conn);
        drop(db);
        let _ = std::fs::remove_file(&tmp);
    }

    #[test]
    fn vram_aware_default_parallel_workers_respects_12gb_threshold_and_user_override() {
        assert_eq!(recommended_workers_for_vram(8_192), 1);
        assert_eq!(recommended_workers_for_vram(12_288), 1);
        assert_eq!(recommended_workers_for_vram(12_500), 1);
        assert_eq!(recommended_workers_for_vram(16_384), 2);
        assert_eq!(recommended_workers_for_vram(24_576), 2);

        let db = Database::open_in_memory().unwrap();
        {
            let conn = db.conn().unwrap();
            conn.execute(
                "INSERT INTO devices (id, gpu_vram_mb) VALUES ('dev-12g', 12288)",
                [],
            ).unwrap();
        }
        assert_eq!(default_parallel_workers(&db), 1);

        {
            let conn = db.conn().unwrap();
            conn.execute(
                "UPDATE devices SET gpu_vram_mb = 24576 WHERE id = 'dev-12g'",
                [],
            ).unwrap();
        }
        assert_eq!(default_parallel_workers(&db), 2);

        // Explicit user preference overrides VRAM default
        {
            let conn = db.conn().unwrap();
            conn.execute(
                "INSERT INTO user_preferences (key, value) VALUES ('parallel_workers', '3')",
                [],
            ).unwrap();
        }
        assert_eq!(default_parallel_workers(&db), 3);
    }

    #[test]
    fn db_migrations_create_game_events_viral_benchmarks_and_brand_presets() {
        let db = Database::open_in_memory().unwrap();
        let conn = db.conn().unwrap();
        for tbl in ["game_events", "viral_benchmarks", "brand_presets", "speaker_profiles"] {
            let count: i64 = conn
                .query_row(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name=?1",
                    rusqlite::params![tbl],
                    |r| r.get(0),
                )
                .unwrap();
            assert_eq!(count, 1, "missing table {}", tbl);
        }
    }

    #[test]
    fn speaker_profiles_defaults_save_override_and_delete_back_to_default() {
        let db = Database::open_in_memory().unwrap();

        let defaults = load_speaker_profiles(&db);
        assert_eq!(defaults.len(), 4);
        assert_eq!(defaults[0]["speaker_id"], "speaker_1");
        assert_eq!(defaults[0]["name"], "You");
        assert_eq!(defaults[0]["color"], "#22d3ee");
        assert_eq!(defaults[1]["speaker_id"], "speaker_2");
        assert_eq!(defaults[1]["name"], "Squadmate 1");
        assert_eq!(defaults[1]["color"], "#facc15");
        assert_eq!(defaults[2]["speaker_id"], "speaker_3");
        assert_eq!(defaults[2]["name"], "Squadmate 2");
        assert_eq!(defaults[2]["color"], "#4ade80");
        assert_eq!(defaults[3]["speaker_id"], "speaker_4");
        assert_eq!(defaults[3]["name"], "Squadmate 3");
        assert_eq!(defaults[3]["color"], "#fb7185");

        // Save override for a default speaker + add a custom speaker
        let saved = save_speaker_profile_in_db(&db, "speaker_1", "Astro", "#ff00ff").unwrap();
        assert_eq!(saved["speaker_id"], "speaker_1");
        assert_eq!(saved["name"], "Astro");
        assert_eq!(saved["color"], "#ff00ff");

        save_speaker_profile_in_db(&db, "speaker_5", "Coach", "aabbcc").unwrap();

        let after_save = load_speaker_profiles(&db);
        assert_eq!(after_save.len(), 5);
        assert_eq!(after_save[0]["speaker_id"], "speaker_1");
        assert_eq!(after_save[0]["name"], "Astro");
        assert_eq!(after_save[0]["color"], "#ff00ff");
        assert_eq!(after_save[4]["speaker_id"], "speaker_5");
        assert_eq!(after_save[4]["name"], "Coach");
        assert_eq!(after_save[4]["color"], "#aabbcc");

        // Deleting a built-in speaker falls back to its built-in default
        delete_speaker_profile_in_db(&db, "speaker_1").unwrap();
        delete_speaker_profile_in_db(&db, "speaker_5").unwrap();

        let after_delete = load_speaker_profiles(&db);
        assert_eq!(after_delete.len(), 4);
        assert_eq!(after_delete[0]["speaker_id"], "speaker_1");
        assert_eq!(after_delete[0]["name"], "You");
        assert_eq!(after_delete[0]["color"], "#22d3ee");
    }

    #[test]
    fn speaker_profiles_injection_and_thumbnail_and_impact_helpers() {
        let db = Database::open_in_memory().unwrap();
        save_speaker_profile_in_db(&db, "speaker_2", "Duo", "#ffaa00").unwrap();

        // Injects when missing
        let mut payload = serde_json::json!({ "video_path": "match.mp4" });
        inject_speaker_profiles_if_missing(&mut payload, &db);
        let injected = payload["speaker_profiles"].as_array().unwrap();
        assert_eq!(injected.len(), 4);
        assert_eq!(injected[1]["name"], "Duo");

        // Preserves caller-supplied speaker_profiles
        let mut custom = serde_json::json!({
            "video_path": "match.mp4",
            "speaker_profiles": [{ "speaker_id": "speaker_1", "name": "Custom", "color": "#111111" }]
        });
        inject_speaker_profiles_if_missing(&mut custom, &db);
        assert_eq!(custom["speaker_profiles"].as_array().unwrap().len(), 1);
        assert_eq!(custom["speaker_profiles"][0]["name"], "Custom");

        // Thumbnail update + clip impact calculation
        let clip = clipper::clips::Clip {
            id: "clip-thumb-test".to_string(),
            session_id: None,
            game_id: Some("arc-raiders".to_string()),
            source_video: "vod.mp4".to_string(),
            clip_path: None,
            edited_clip_path: None,
            start_time_ms: 10_000,
            end_time_ms: 22_000,
            duration_ms: Some(12_000),
            status: "scored".to_string(),
            composite_score: Some(85.0),
            decima_confidence: Some(0.9),
            thumbnail_path: None,
            title: Some("Insane Clutch".to_string()),
            transcript: Some("Let's go!".to_string()),
            transcript_segments: None,
            rationale: Some(serde_json::json!({ "impact_ms": 4200 }).to_string()),
            mood_scores: None,
            format_recommendation: None,
            collection_theme: None,
            created_at: chrono::Utc::now().to_rfc3339(),
            medal_event_count: None,
        };
        clipper::clips::create_clip(&db, &clip).unwrap();

        let thumb_res = set_clip_thumbnail_in_db(&db, "clip-thumb-test", "C:/thumbs/v1.jpg").unwrap();
        assert_eq!(thumb_res["clip_id"], "clip-thumb-test");
        assert_eq!(thumb_res["thumbnail_path"], "C:/thumbs/v1.jpg");
        let reloaded = clipper::clips::get_clip(&db, "clip-thumb-test").unwrap();
        assert_eq!(reloaded.thumbnail_path.as_deref(), Some("C:/thumbs/v1.jpg"));

        assert_eq!(compute_clip_impact_ms(&db, &clip), 4200);
        let mut fallback_clip = clip.clone();
        fallback_clip.id = "clip-midpoint".to_string();
        fallback_clip.rationale = None;
        assert_eq!(compute_clip_impact_ms(&db, &fallback_clip), 6000);
    }

    #[test]
    fn single_game_montage_validation_blocks_mixed_games() {
        let make_clip = |id: &str, game: Option<&str>| clipper::clips::Clip {
            id: id.to_string(),
            session_id: None,
            game_id: game.map(|s| s.to_string()),
            source_video: "vod.mp4".to_string(),
            clip_path: None,
            edited_clip_path: None,
            start_time_ms: 0,
            end_time_ms: 10_000,
            duration_ms: Some(10_000),
            status: "approved".to_string(),
            composite_score: Some(85.0),
            decima_confidence: Some(0.9),
            thumbnail_path: None,
            title: Some("Clip".to_string()),
            transcript: None,
            transcript_segments: None,
            rationale: None,
            mood_scores: None,
            format_recommendation: None,
            collection_theme: Some("Funny Comms".to_string()),
            created_at: chrono::Utc::now().to_rfc3339(),
            medal_event_count: None,
        };

        let same_game = vec![make_clip("c1", Some("league")), make_clip("c2", Some("League"))];
        assert_eq!(validate_single_game_montage(&same_game).unwrap(), Some("league".to_string()));

        let mixed = vec![make_clip("c1", Some("league")), make_clip("c2", Some("pubg"))];
        let err = validate_single_game_montage(&mixed).unwrap_err();
        assert!(err.contains("single game"), "unexpected error: {}", err);
        assert!(err.contains("league") && err.contains("pubg"), "unexpected error: {}", err);
    }

    #[test]
    fn resolve_montage_title_card_honors_explicit_flag_and_omits_by_default() {
        assert_eq!(
            resolve_montage_title_card(Some(false), Some("Explicit Title"), "Fallback Title"),
            None
        );
        assert_eq!(
            resolve_montage_title_card(Some(false), None, "Fallback Title"),
            None
        );
        assert_eq!(
            resolve_montage_title_card(None, None, "Fallback Title"),
            None
        );
        assert_eq!(
            resolve_montage_title_card(None, Some("   "), "Fallback Title"),
            None
        );
        assert_eq!(
            resolve_montage_title_card(None, Some("E2E Montage"), "Fallback Title"),
            Some("E2E Montage".to_string())
        );
        assert_eq!(
            resolve_montage_title_card(Some(true), None, "Fallback Title"),
            Some("Fallback Title".to_string())
        );
        assert_eq!(
            resolve_montage_title_card(Some(true), Some("Custom Intro"), "Fallback Title"),
            Some("Custom Intro".to_string())
        );
    }

    #[test]
    fn voice_enrollment_status_and_vfx_dir_behave_as_expected() {
        let dir = std::env::temp_dir().join(format!("gp_vp_vfx_{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let db = Database::open_in_memory().unwrap();

        let (_stickers, _sfx, _music, vfx) = ensure_native_asset_dirs(&dir);
        assert!(vfx.is_dir(), "vfx dir should be created");

        let before = read_voice_enrollment_status(&dir, &db);
        assert_eq!(before["enrolled"], false);
        assert_eq!(before["caption_color_mode"], "simple");
        assert_eq!(before["custom_glossary"], "");

        {
            let conn = db.conn().unwrap();
            conn.execute(
                "INSERT OR REPLACE INTO user_preferences (key, value) VALUES ('caption_color_mode', 'squad')",
                [],
            )
            .unwrap();
            conn.execute(
                "INSERT OR REPLACE INTO user_preferences (key, value) VALUES ('custom_glossary', 'pentakill, baron, one-tap')",
                [],
            )
            .unwrap();
        }
        std::fs::write(
            voiceprint_file_path(&dir),
            serde_json::json!({
                "sample_duration_s": 8.5,
                "updated_at": "2026-12-01T18:00:00Z"
            })
            .to_string(),
        )
        .unwrap();

        let after = read_voice_enrollment_status(&dir, &db);
        assert_eq!(after["enrolled"], true);
        assert_eq!(after["sample_duration_s"], 8.5);
        assert_eq!(after["updated_at"], "2026-12-01T18:00:00Z");
        assert_eq!(after["caption_color_mode"], "squad");
        assert_eq!(after["custom_glossary"], "pentakill, baron, one-tap");

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn accuracy_schema_migrations_and_eval_run_persistence() {
        let db = Database::open_in_memory().unwrap();
        {
            let conn = db.conn().unwrap();
            for tbl in ["clip_feature_snapshots", "ranker_models", "eval_runs"] {
                let count: i64 = conn
                    .query_row(
                        "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name=?1",
                        rusqlite::params![tbl],
                        |r| r.get(0),
                    )
                    .unwrap();
                assert_eq!(count, 1, "missing table {}", tbl);
            }
            let idx_count: i64 = conn
                .query_row(
                    "SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND name='idx_clip_feedback_clip_time'",
                    [],
                    |r| r.get(0),
                )
                .unwrap();
            assert_eq!(idx_count, 1, "missing idx_clip_feedback_clip_time");
        }

        let metrics = serde_json::json!({
            "pipeline_version": "v2-test",
            "sample_count": 42,
            "oof_auc": 0.84,
            "brier_score": 0.16,
            "promoted": true,
        });
        let run_id = persist_eval_run(&db, Some("league"), &metrics).unwrap();
        assert!(!run_id.is_empty());

        let conn = db.conn().unwrap();
        let (ver, gid, cnt, promoted): (String, Option<String>, i64, i64) = conn
            .query_row(
                "SELECT pipeline_version, game_id, sample_count, promoted FROM eval_runs WHERE id = ?1",
                rusqlite::params![&run_id],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
            )
            .unwrap();
        assert_eq!(ver, "v2-test");
        assert_eq!(gid.as_deref(), Some("league"));
        assert_eq!(cnt, 42);
        assert_eq!(promoted, 1);
    }

    #[test]
    fn ollama_model_pref_and_feedback_deduplication_work() {
        let db = Database::open_in_memory().unwrap();
        assert_eq!(read_ollama_model_pref(&db), "qwen3:8b");

        {
            let conn = db.conn().unwrap();
            conn.execute(
                "INSERT OR REPLACE INTO user_preferences (key, value) VALUES ('ollama_model', 'qwen3:14b')",
                [],
            )
            .unwrap();
        }
        assert_eq!(read_ollama_model_pref(&db), "qwen3:14b");

        // Create 18 clips in league; give clip-0 two duplicate feedback rows (reject then approve)
        for i in 0..18 {
            let clip = clipper::clips::Clip {
                id: format!("clip-{}", i),
                session_id: None,
                game_id: Some("league".to_string()),
                source_video: format!("vod_{}.mp4", i / 6),
                clip_path: None,
                edited_clip_path: None,
                start_time_ms: i * 1000,
                end_time_ms: (i + 10) * 1000,
                duration_ms: Some(10_000),
                status: "approved".to_string(),
                composite_score: Some(75.0),
                decima_confidence: Some(0.8),
                thumbnail_path: None,
                title: Some(format!("Clip {}", i)),
                transcript: Some("nice play".to_string()),
                transcript_segments: None,
                rationale: Some(serde_json::json!({ "ocr_flags": { "kill": true } }).to_string()),
                mood_scores: None,
                format_recommendation: None,
                collection_theme: None,
                created_at: chrono::Utc::now().to_rfc3339(),
                medal_event_count: None,
            };
            clipper::clips::create_clip(&db, &clip).unwrap();
            let conn = db.conn().unwrap();
            conn.execute(
                "INSERT INTO clip_feedback (id, clip_id, action, rationale_agreed, written_reason, feedback_at) \
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
                rusqlite::params![
                    format!("fb-{}", i),
                    format!("clip-{}", i),
                    if i == 0 { "reject" } else { "approve" },
                    if i == 0 { 0i64 } else { 1i64 },
                    "initial",
                    format!("2026-12-01 10:{:02}:00", i),
                ],
            )
            .unwrap();
        }
        // Newer duplicate feedback row on clip-0 flipping it from reject -> approve
        {
            let conn = db.conn().unwrap();
            conn.execute(
                "INSERT INTO clip_feedback (id, clip_id, action, rationale_agreed, written_reason, feedback_at) \
                 VALUES ('fb-0-latest', 'clip-0', 'approve', 1, 'actually good', '2026-12-01 12:00:00')",
                [],
            )
            .unwrap();
        }

        let dash = build_ai_feedback_dashboard(&db, Some("league")).unwrap();
        assert_eq!(dash["total_feedback"], 18, "duplicate feedback rows must not double-count");
        assert_eq!(dash["approved_count"], 18);
        assert_eq!(dash["rejected_count"], 0);

        let graded = load_deduped_graded_clips_for_game(&db, "league", 250).unwrap();
        assert_eq!(graded.len(), 18, "must exceed old LIMIT 15 cap and stay deduplicated");
        assert_eq!(graded[0]["id"], "clip-0");
        assert_eq!(graded[0]["action"], "approve");
        assert_eq!(graded[0]["source_video"], "vod_0.mp4");
        assert_eq!(graded[0]["start_time_ms"], 0);
        assert_eq!(graded[0]["end_time_ms"], 10_000);
        assert_eq!(graded[0]["rationale"]["ocr_flags"]["kill"], true);
    }

    #[test]
    fn loads_game_skill_history_sorted_v1_to_active() {
        let dir = std::env::temp_dir().join(format!("gp_skill_hist_{}", uuid::Uuid::new_v4()));
        let games_dir = clipper::skills::game_skills_dir(&dir);
        let hist_dir = clipper::skills::game_skills_history_dir(&dir);
        std::fs::create_dir_all(&hist_dir).unwrap();

        std::fs::write(
            hist_dir.join("league_v2_1730000200.md"),
            "---\ngame_id: league\nversion: 2\n---\n# League v2\n",
        )
        .unwrap();
        std::fs::write(
            hist_dir.join("league_v1_1730000100.md"),
            "---\ngame_id: league\nversion: 1\n---\n# League v1\n",
        )
        .unwrap();
        std::fs::write(
            games_dir.join("league.md"),
            "---\ngame_id: league\nversion: 3\n---\n# League v3\n",
        )
        .unwrap();

        let history = load_game_skill_history(&dir, "league");
        assert_eq!(history.len(), 3);
        assert_eq!(history[0]["version"], 1);
        assert_eq!(history[0]["filename"], "league_v1_1730000100.md");
        assert_eq!(history[1]["version"], 2);
        assert_eq!(history[2]["version"], 3);
        assert_eq!(history[2]["filename"], "league.md");
        assert!(history[2]["content"].as_str().unwrap().contains("League v3"));

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn clear_pending_review_queue_deletes_only_filtered_pending_clips_and_preserves_reviewed() {
        let dir = std::env::temp_dir().join(format!("gp_clear_queue_{}", uuid::Uuid::new_v4()));
        let ckpt_dir = dir.join("checkpoints");
        std::fs::create_dir_all(&ckpt_dir).unwrap();
        let db = Database::open_in_memory().unwrap();

        let lol_vod = dir.join("league_match.mp4");
        let pubg_vod = dir.join("pubg_match.mp4");
        let missing_vod = dir.join("deleted_match.mp4");
        std::fs::write(&lol_vod, b"fake lol vod").unwrap();
        std::fs::write(&pubg_vod, b"fake pubg vod").unwrap();

        let lol_clip_file = dir.join("lol_pending_1.mp4");
        let lol_edit_file = dir.join("lol_pending_1_ai_edit.mp4");
        let lol_thumb_file = dir.join("lol_pending_1.jpg");
        let lol_approved_file = dir.join("lol_approved.mp4");
        std::fs::write(&lol_clip_file, b"clip").unwrap();
        std::fs::write(&lol_edit_file, b"edit").unwrap();
        std::fs::write(&lol_thumb_file, b"thumb").unwrap();
        std::fs::write(&lol_approved_file, b"keep").unwrap();

        let lol_ckpt = ckpt_dir.join("aaa111.json");
        let pubg_ckpt = ckpt_dir.join("bbb222.json");
        std::fs::write(
            &lol_ckpt,
            serde_json::json!({ "video_path": lol_vod.to_string_lossy().to_string() }).to_string(),
        )
        .unwrap();
        std::fs::write(
            &pubg_ckpt,
            serde_json::json!({ "video_path": pubg_vod.to_string_lossy().to_string() }).to_string(),
        )
        .unwrap();

        let make_clip = |id: &str,
                         game: &str,
                         status: &str,
                         source: &std::path::Path,
                         clip_path: Option<&std::path::Path>,
                         thumb_path: Option<&std::path::Path>| {
            clipper::clips::Clip {
                id: id.to_string(),
                session_id: None,
                game_id: Some(game.to_string()),
                source_video: source.to_string_lossy().to_string(),
                clip_path: clip_path.map(|p| p.to_string_lossy().to_string()),
                edited_clip_path: None,
                start_time_ms: 0,
                end_time_ms: 10_000,
                duration_ms: Some(10_000),
                status: status.to_string(),
                composite_score: Some(72.0),
                decima_confidence: Some(0.8),
                thumbnail_path: thumb_path.map(|p| p.to_string_lossy().to_string()),
                title: Some(id.to_string()),
                transcript: None,
                transcript_segments: None,
                rationale: None,
                mood_scores: None,
                format_recommendation: None,
                collection_theme: None,
                created_at: chrono::Utc::now().to_rfc3339(),
                medal_event_count: None,
            }
        };

        // 3 pending League clips (2 referencing existing lol_vod, 1 referencing missing_vod)
        clipper::clips::create_clip(
            &db,
            &make_clip(
                "lol-p1",
                "league",
                "detected",
                &lol_vod,
                Some(&lol_clip_file),
                Some(&lol_thumb_file),
            ),
        )
        .unwrap();
        clipper::clips::create_clip(
            &db,
            &make_clip("lol-p2", "League", "scored", &lol_vod, None, None),
        )
        .unwrap();
        clipper::clips::create_clip(
            &db,
            &make_clip("lol-p3", "league", "scored", &missing_vod, None, None),
        )
        .unwrap();

        // Approved & rejected League clips that MUST survive
        clipper::clips::create_clip(
            &db,
            &make_clip(
                "lol-app",
                "league",
                "approved",
                &lol_vod,
                Some(&lol_approved_file),
                None,
            ),
        )
        .unwrap();
        clipper::clips::create_clip(
            &db,
            &make_clip("lol-rej", "league", "rejected", &lol_vod, None, None),
        )
        .unwrap();

        // Pending PUBG clip that MUST survive when filtering by league
        clipper::clips::create_clip(
            &db,
            &make_clip("pubg-p1", "pubg", "scored", &pubg_vod, None, None),
        )
        .unwrap();

        // Attach signals & feedback to verify pending child rows are cleaned and reviewed feedback survives
        {
            let conn = db.conn().unwrap();
            conn.execute(
                "INSERT INTO clip_signals (id, clip_id, signal_type, signal_value, timestamp_ms) VALUES ('sig-1', 'lol-p1', 'audio', 0.9, 5000)",
                [],
            )
            .unwrap();
            conn.execute(
                "INSERT INTO clip_feedback (id, clip_id, action, rationale_agreed, written_reason) VALUES ('fb-app', 'lol-app', 'approve', 1, 'great play')",
                [],
            )
            .unwrap();
            conn.execute(
                "INSERT INTO clip_feedback (id, clip_id, action, rationale_agreed, written_reason) VALUES ('fb-rej', 'lol-rej', 'reject', 0, 'too quiet')",
                [],
            )
            .unwrap();
        }

        let res = clear_pending_review_queue_in_db(&db, &dir, Some("league")).unwrap();
        assert_eq!(res.cleared_clips, 3);
        assert_eq!(
            res.source_videos,
            vec![lol_vod.to_string_lossy().to_string()],
            "should return deduplicated existing source videos only"
        );

        // Pending clip files & matching checkpoint deleted
        assert!(!lol_clip_file.exists());
        assert!(!lol_edit_file.exists());
        assert!(!lol_thumb_file.exists());
        assert!(!lol_ckpt.exists());

        // Approved clip file & unrelated PUBG checkpoint preserved
        assert!(lol_approved_file.exists());
        assert!(pubg_ckpt.exists());

        // DB state: pending League clips deleted, approved/rejected League & pending PUBG preserved
        assert!(clipper::clips::get_clip(&db, "lol-p1").is_err());
        assert!(clipper::clips::get_clip(&db, "lol-p2").is_err());
        assert!(clipper::clips::get_clip(&db, "lol-p3").is_err());
        assert_eq!(clipper::clips::get_clip(&db, "lol-app").unwrap().status, "approved");
        assert_eq!(clipper::clips::get_clip(&db, "lol-rej").unwrap().status, "rejected");
        assert_eq!(clipper::clips::get_clip(&db, "pubg-p1").unwrap().status, "scored");

        let conn = db.conn().unwrap();
        let fb_count: i64 = conn
            .query_row("SELECT COUNT(*) FROM clip_feedback", [], |r| r.get(0))
            .unwrap();
        assert_eq!(fb_count, 2, "approved & rejected feedback must be preserved");

        let sig_count: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM clip_signals WHERE clip_id = 'lol-p1'",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(sig_count, 0, "deleted pending clip signals must be removed");

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn clear_processing_queue_respects_all_scopes() {
        let db = db::Database::open_in_memory().expect("in-memory db");
        {
            let conn = db.conn().unwrap();
            conn.execute(
                "INSERT INTO processing_jobs (id, source_video, status) VALUES ('j1', 'a.mp4', 'queued')",
                [],
            ).unwrap();
            conn.execute(
                "INSERT INTO processing_jobs (id, source_video, status) VALUES ('j2', 'b.mp4', 'done')",
                [],
            ).unwrap();
            conn.execute(
                "INSERT INTO processing_jobs (id, source_video, status) VALUES ('j3', 'c.mp4', 'failed')",
                [],
            ).unwrap();
            conn.execute(
                "INSERT INTO processing_jobs (id, source_video, status) VALUES ('j4', 'd.mp4', 'detecting')",
                [],
            ).unwrap();
        }

        assert_eq!(clear_processing_queue_inner(&db, "queued").unwrap(), 1);
        assert_eq!(clear_processing_queue_inner(&db, "completed").unwrap(), 1);
        assert_eq!(clear_processing_queue_inner(&db, "failed").unwrap(), 1);
        assert!(clear_processing_queue_inner(&db, "invalid").is_err());

        // Only 'detecting' remains; "all" clears it
        assert_eq!(clear_processing_queue_inner(&db, "all").unwrap(), 1);
    }
}

#[cfg(test)]
mod ai_provider_settings_tests {
    use super::*;

    #[test]
    fn defaults_when_unset() {
        let db = Database::open_in_memory().unwrap();
        let s = build_ai_provider_settings(&db);
        assert_eq!(s["ai_provider"], "local");
        assert_eq!(s["mode"], "local");
        assert_eq!(s["gemini_model"], "gemini-helium");
        assert_eq!(s["gemini_api_key"], "");
        assert_eq!(s["gemini_configured"], false);
        assert_eq!(s["whop_configured"], false);
    }

    #[test]
    fn partial_save_roundtrip_and_validation() {
        let db = Database::open_in_memory().unwrap();
        apply_ai_provider_settings(
            &db,
            &serde_json::json!({
                "mode": "Hybrid",
                "gemini_api_key": " AIza-test ",
                "whop_api_key": "whop_key",
                "whop_company_id": "biz_123",
                "local_model": "qwen3.5:9b"
            }),
        )
        .unwrap();
        let s = build_ai_provider_settings(&db);
        assert_eq!(s["ai_provider"], "hybrid");
        assert_eq!(s["gemini_api_key"], "AIza-test");
        assert_eq!(s["gemini_configured"], true);
        assert_eq!(s["whop_company_id"], "biz_123");
        assert_eq!(s["local_model"], "qwen3.5:9b");
        assert_eq!(s["gemini_model"], "gemini-helium");

        // Partial update leaves other keys intact; blank model resets to default.
        apply_ai_provider_settings(&db, &serde_json::json!({ "ai_provider": "gemini", "gemini_model": "gemini-4-neon" })).unwrap();
        let s = build_ai_provider_settings(&db);
        assert_eq!(s["ai_provider"], "gemini");
        assert_eq!(s["gemini_model"], "gemini-4-neon");
        assert_eq!(s["whop_api_key"], "whop_key");
        apply_ai_provider_settings(&db, &serde_json::json!({ "gemini_model": "" })).unwrap();
        assert_eq!(build_ai_provider_settings(&db)["gemini_model"], "gemini-helium");

        assert!(apply_ai_provider_settings(&db, &serde_json::json!({ "ai_provider": "openai" })).is_err());
        assert!(apply_ai_provider_settings(&db, &serde_json::json!("nope")).is_err());
        assert_eq!(build_ai_provider_settings(&db)["ai_provider"], "gemini");
    }

    #[test]
    fn invalid_stored_provider_falls_back_to_local() {
        let db = Database::open_in_memory().unwrap();
        write_string_pref(&db, "ai_provider", "garbage").unwrap();
        assert_eq!(read_ai_provider_pref(&db), "local");
    }

    #[test]
    fn merge_json_options_does_not_override_existing_keys() {
        let mut body = serde_json::json!({ "clip_id": "c1" });
        merge_json_options(&mut body, Some(serde_json::json!({ "clip_id": "evil", "max_memes": 3 })));
        assert_eq!(body["clip_id"], "c1");
        assert_eq!(body["max_memes"], 3);
        merge_json_options(&mut body, None);
        assert_eq!(body["max_memes"], 3);
    }
}
