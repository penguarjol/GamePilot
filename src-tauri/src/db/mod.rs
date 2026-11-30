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
        Ok(())
    }

    pub fn conn(&self) -> Result<std::sync::MutexGuard<'_, Connection>, String> {
        self.conn
            .lock()
            .map_err(|_| "Database connection unavailable (mutex poisoned)".to_string())
    }
}
