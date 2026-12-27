use rusqlite::{Connection, Result as SqliteResult};
use std::path::PathBuf;
use std::sync::Mutex;

pub mod schema;

pub struct Database {
    conn: Mutex<Connection>,
}

impl Database {
    pub fn open(path: &PathBuf) -> SqliteResult<Self> {
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent).ok();
        }
        let conn = Connection::open(path)?;
        conn.execute_batch(
            "PRAGMA journal_mode=WAL;\
             PRAGMA foreign_keys=ON;\
             PRAGMA busy_timeout=5000;\
             PRAGMA synchronous=NORMAL;"
        )?;
        let db = Self {
            conn: Mutex::new(conn),
        };
        db.migrate()?;
        Ok(db)
    }

    pub fn open_in_memory() -> SqliteResult<Self> {
        let conn = Connection::open_in_memory()?;
        conn.execute_batch("PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000;")?;
        let db = Self {
            conn: Mutex::new(conn),
        };
        db.migrate()?;
        Ok(db)
    }

    fn migrate(&self) -> SqliteResult<()> {
        let conn = self.conn.lock().map_err(|_| {
            rusqlite::Error::SqliteFailure(
                rusqlite::ffi::Error::new(rusqlite::ffi::SQLITE_BUSY),
                Some("Database mutex poisoned during migration".to_string()),
            )
        })?;
        conn.execute_batch(schema::MIGRATIONS)?;
        // Idempotent column additions for existing databases
        let _ = conn.execute("ALTER TABLE processing_jobs ADD COLUMN stage_detail TEXT", []);
        let _ = conn.execute("ALTER TABLE processing_jobs ADD COLUMN device TEXT", []);
        let _ = conn.execute("ALTER TABLE clips ADD COLUMN edited_clip_path TEXT", []);
        let _ = conn.execute("ALTER TABLE clips ADD COLUMN transcript_segments TEXT", []);
        let _ = conn.execute("ALTER TABLE clips ADD COLUMN format_recommendation TEXT", []);
        let _ = conn.execute("ALTER TABLE clips ADD COLUMN collection_theme TEXT", []);
        let _ = conn.execute("ALTER TABLE distribution_log ADD COLUMN postiz_post_id TEXT", []);

        conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS game_events (
                id TEXT PRIMARY KEY,
                game_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                label TEXT NOT NULL,
                importance REAL NOT NULL DEFAULT 0.9,
                occurred_at_ms INTEGER NOT NULL,
                source TEXT NOT NULL,
                raw_json TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            );
            CREATE INDEX IF NOT EXISTS idx_game_events_game_time
                ON game_events (game_id, occurred_at_ms);

            CREATE TABLE IF NOT EXISTS viral_benchmarks (
                game_id TEXT PRIMARY KEY,
                source TEXT NOT NULL,
                median_duration_s REAL,
                top_hooks_json TEXT,
                hashtags_json TEXT,
                trending_topics_json TEXT,
                sample_count INTEGER DEFAULT 0,
                raw_summary TEXT,
                fetched_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS brand_presets (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                watermark_text TEXT DEFAULT '',
                watermark_pos TEXT DEFAULT 'bottom_right',
                caption_style TEXT DEFAULT 'bold',
                vertical_layout TEXT DEFAULT 'center',
                normalize_lufs INTEGER DEFAULT 1,
                auto_duck_music INTEGER DEFAULT 1,
                discord_fit INTEGER DEFAULT 0,
                updated_at TEXT DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS speaker_profiles (
                speaker_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                color TEXT NOT NULL,
                updated_at TEXT DEFAULT (datetime('now'))
            );

            CREATE INDEX IF NOT EXISTS idx_whop_submissions_campaign
                ON whop_submissions (campaign_id, posted_at DESC);
            CREATE INDEX IF NOT EXISTS idx_whop_submissions_clip
                ON whop_submissions (clip_id);"
        )?;
        Ok(())
    }

    pub fn conn(&self) -> Result<std::sync::MutexGuard<'_, Connection>, String> {
        self.conn
            .lock()
            .map_err(|_| "Database connection unavailable (mutex poisoned)".to_string())
    }
}
