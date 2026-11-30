use crate::clipper::clips::infer_game_from_path;
use notify::{Config, Event, EventKind, RecommendedWatcher, RecursiveMode, Watcher};
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use std::sync::mpsc;
use std::time::{Duration, Instant, UNIX_EPOCH};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WatchFolder {
    pub path: String,
    pub source: String,
    pub active: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WatcherConfig {
    pub folders: Vec<WatchFolder>,
}

impl Default for WatcherConfig {
    fn default() -> Self {
        Self { folders: Vec::new() }
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct NewRecordingEvent {
    pub path: String,
    pub source: String,
    pub game_id: Option<String>,
    pub size_bytes: u64,
    pub detected_at: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct ScannedVideo {
    pub path: String,
    pub filename: String,
    pub game_id: Option<String>,
    pub folder_root: String,
    pub size_bytes: u64,
    pub modified_unix: u64,
    pub already_processed: bool,
}

const VIDEO_EXTENSIONS: &[&str] = &["mp4", "mkv", "mov", "avi", "webm", "flv", "ts"];
const SKIP_DIRS: &[&str] = &[".git", "node_modules", "__pycache__", ".venv", "$recycle.bin"];

pub fn is_video_file(path: &Path) -> bool {
    path.extension()
        .and_then(|ext| ext.to_str())
        .map(|ext| VIDEO_EXTENSIONS.contains(&ext.to_lowercase().as_str()))
        .unwrap_or(false)
}

fn walk_videos_recursive(
    root: &Path,
    current: &Path,
    depth: usize,
    max_depth: usize,
    out: &mut Vec<ScannedVideo>,
) {
    if depth > max_depth {
        return;
    }
    let Ok(entries) = std::fs::read_dir(current) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            if let Some(name) = path.file_name().and_then(|n| n.to_str()) {
                if SKIP_DIRS.contains(&name.to_lowercase().as_str()) {
                    continue;
                }
            }
            walk_videos_recursive(root, &path, depth + 1, max_depth, out);
            continue;
        }
        if !is_video_file(&path) {
            continue;
        }
        let Ok(meta) = std::fs::metadata(&path) else {
            continue;
        };
        let size_bytes = meta.len();
        if size_bytes < 10_000 {
            continue;
        }
        let modified_unix = meta
            .modified()
            .ok()
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
            .map(|d| d.as_secs())
            .unwrap_or(0);
        let path_str = path.to_string_lossy().to_string();
        let filename = path
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("video.mp4")
            .to_string();
        let game_id = infer_game_from_path(&path_str);
        out.push(ScannedVideo {
            path: path_str,
            filename,
            game_id,
            folder_root: root.to_string_lossy().to_string(),
            size_bytes,
            modified_unix,
            already_processed: false,
        });
    }
}

/// Recursively scan one or more watch folders (supports multi-game folder trees like Medal/Clips/<Game>/).
pub fn scan_folders_recursive(folders: &[String], max_depth: usize) -> Vec<ScannedVideo> {
    let mut results: Vec<ScannedVideo> = Vec::new();
    let mut seen: std::collections::HashSet<String> = std::collections::HashSet::new();
    for folder in folders {
        let root = Path::new(folder);
        if !root.exists() {
            continue;
        }
        let mut found = Vec::new();
        walk_videos_recursive(root, root, 0, max_depth, &mut found);
        for item in found {
            let key = item.path.to_lowercase();
            if seen.insert(key) {
                results.push(item);
            }
        }
    }
    // Newest recordings first
    results.sort_by(|a, b| b.modified_unix.cmp(&a.modified_unix));
    results
}

fn file_is_stable(path: &Path, wait_secs: u64) -> bool {
    let Ok(meta1) = std::fs::metadata(path) else { return false };
    let size1 = meta1.len();
    if size1 < 10_000 {
        return false;
    }
    std::thread::sleep(Duration::from_secs(wait_secs));
    let Ok(meta2) = std::fs::metadata(path) else { return false };
    meta2.len() == size1
}

pub fn start_watcher(
    config: WatcherConfig,
    on_new_recording: impl Fn(NewRecordingEvent) + Send + 'static,
) -> Result<RecommendedWatcher, String> {
    let (tx, rx) = mpsc::channel::<notify::Result<Event>>();

    let mut watcher = RecommendedWatcher::new(
        move |res| {
            let _ = tx.send(res);
        },
        Config::default().with_poll_interval(Duration::from_secs(5)),
    )
    .map_err(|e| format!("Failed to create watcher: {}", e))?;

    let active_folders: Vec<WatchFolder> = config
        .folders
        .into_iter()
        .filter(|f| f.active && !f.path.trim().is_empty())
        .collect();

    for folder in &active_folders {
        let path = Path::new(&folder.path);
        if path.exists() {
            if let Err(e) = watcher.watch(path, RecursiveMode::Recursive) {
                log::warn!("Failed to watch {}: {}", folder.path, e);
            } else {
                log::info!("Watching folder recursively: {} ({})", folder.path, folder.source);
            }
        } else {
            log::warn!("Watch folder does not exist: {}", folder.path);
        }
    }

    let watched_roots: Vec<(PathBuf, String)> = active_folders
        .iter()
        .map(|f| (PathBuf::from(&f.path), f.source.clone()))
        .collect();

    std::thread::spawn(move || {
        let mut recently_seen: std::collections::HashSet<PathBuf> = std::collections::HashSet::new();
        let mut last_cleanup = Instant::now();

        for event in rx {
            let Ok(event) = event else { continue };

            if !matches!(event.kind, EventKind::Create(_) | EventKind::Modify(_)) {
                continue;
            }

            for path in event.paths {
                if !is_video_file(&path) || recently_seen.contains(&path) {
                    continue;
                }

                if !file_is_stable(&path, 3) {
                    continue;
                }

                recently_seen.insert(path.clone());

                let source = watched_roots
                    .iter()
                    .find(|(root, _)| path.starts_with(root))
                    .map(|(_, src)| src.clone())
                    .unwrap_or_else(|| "Watch Folder".to_string());

                let size = std::fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
                let path_str = path.to_string_lossy().to_string();
                let game_id = infer_game_from_path(&path_str);

                log::info!(
                    "New recording detected: {} (source={}, game={:?})",
                    path.display(),
                    source,
                    game_id
                );

                on_new_recording(NewRecordingEvent {
                    path: path_str,
                    source,
                    game_id,
                    size_bytes: size,
                    detected_at: chrono::Utc::now().to_rfc3339(),
                });
            }

            if last_cleanup.elapsed() > Duration::from_secs(300) {
                recently_seen.clear();
                last_cleanup = Instant::now();
            }
        }
    });

    Ok(watcher)
}

#[cfg(test)]
mod tests {
    use super::scan_folders_recursive;

    #[test]
    fn scans_multi_game_folder_tree_recursively() {
        let dir = std::env::temp_dir().join(format!("gp_watch_test_{}", uuid::Uuid::new_v4()));
        let lol_dir = dir.join("League of Legends");
        let arc_dir = dir.join("ARC Raiders");
        std::fs::create_dir_all(&lol_dir).unwrap();
        std::fs::create_dir_all(&arc_dir).unwrap();
        std::fs::write(lol_dir.join("game1.mp4"), vec![0u8; 20_000]).unwrap();
        std::fs::write(arc_dir.join("raid1.mp4"), vec![0u8; 20_000]).unwrap();
        std::fs::write(arc_dir.join("notes.txt"), b"ignore me").unwrap();

        let found = scan_folders_recursive(&[dir.to_string_lossy().to_string()], 3);
        let _ = std::fs::remove_dir_all(&dir);

        assert_eq!(found.len(), 2);
        let games: Vec<Option<String>> = found.iter().map(|v| v.game_id.clone()).collect();
        assert!(games.contains(&Some("league".to_string())));
        assert!(games.contains(&Some("arc-raiders".to_string())));
    }
}
