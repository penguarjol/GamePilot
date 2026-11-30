use serde::{Deserialize, Serialize};
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use tokio::sync::Mutex;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SidecarHandshake {
    pub port: u16,
    pub token: String,
    pub pid: u32,
    pub version: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SidecarStatus {
    pub running: bool,
    pub port: Option<u16>,
    pub pid: Option<u32>,
    pub version: Option<String>,
    pub uptime_s: Option<f64>,
    pub last_error: Option<String>,
}

pub struct SidecarState {
    pub handshake: Mutex<Option<SidecarHandshake>>,
    shutting_down: AtomicBool,
    child_pid: AtomicU32,
    pub last_error: Mutex<Option<String>>,
}

impl SidecarState {
    pub fn new() -> Self {
        Self {
            handshake: Mutex::new(None),
            shutting_down: AtomicBool::new(false),
            child_pid: AtomicU32::new(0),
            last_error: Mutex::new(None),
        }
    }

    pub async fn base_url(&self) -> Option<String> {
        let hs = self.handshake.lock().await;
        hs.as_ref().map(|h| format!("http://127.0.0.1:{}", h.port))
    }

    pub async fn token(&self) -> Option<String> {
        let hs = self.handshake.lock().await;
        hs.as_ref().map(|h| h.token.clone())
    }

    pub async fn status(&self) -> SidecarStatus {
        let hs = self.handshake.lock().await;
        let err = self.last_error.lock().await;
        match hs.as_ref() {
            Some(h) => SidecarStatus {
                running: true,
                port: Some(h.port),
                pid: Some(h.pid),
                version: Some(h.version.clone()),
                uptime_s: None,
                last_error: None,
            },
            None => SidecarStatus {
                running: false,
                port: None,
                pid: None,
                version: None,
                uptime_s: None,
                last_error: err.clone(),
            },
        }
    }

    pub fn mark_shutdown(&self) {
        self.shutting_down.store(true, Ordering::SeqCst);
    }

    pub fn is_shutting_down(&self) -> bool {
        self.shutting_down.load(Ordering::SeqCst)
    }
}

pub async fn spawn_sidecar_with_retry(state: &SidecarState) -> Result<(), String> {
    // First: check if a sidecar is already running on common standalone ports
    if let Ok(client) = reqwest::Client::builder()
        .timeout(std::time::Duration::from_millis(500))
        .build()
    {
        let mut probes = tokio::task::JoinSet::new();
        for port in [8017, 8018, 8019, 8020] {
            probes.spawn(try_connect_existing(client.clone(), port));
        }

        while let Some(result) = probes.join_next().await {
            if let Ok(Ok(handshake)) = result {
                let port = handshake.port;
                *state.handshake.lock().await = Some(handshake);
                *state.last_error.lock().await = None;
                probes.abort_all();
                log::info!("Connected to existing sidecar on port {}", port);
                return Ok(());
            }
        }
    }

    let max_attempts = 2;
    let mut last_err = String::new();

    for attempt in 1..=max_attempts {
        log::info!("Sidecar spawn attempt {}/{}", attempt, max_attempts);
        match spawn_sidecar(state).await {
            Ok(()) => {
                *state.last_error.lock().await = None;
                return Ok(());
            }
            Err(e) => {
                last_err = e.clone();
                log::warn!("Sidecar attempt {} failed: {}", attempt, e);
                *state.last_error.lock().await = Some(e);
                if attempt < max_attempts {
                    tokio::time::sleep(std::time::Duration::from_secs(1)).await;
                }
            }
        }
    }

    let msg = format!("Sidecar not available: {}. Start it manually or check Settings > Clipper.", last_err);
    *state.last_error.lock().await = Some(msg.clone());
    Err(msg)
}

async fn try_connect_existing(client: reqwest::Client, port: u16) -> Result<SidecarHandshake, String> {
    let url = format!("http://127.0.0.1:{}/health", port);
    let resp = client.get(&url).send().await.map_err(|e| e.to_string())?;
    if !resp.status().is_success() {
        return Err("Health check failed".to_string());
    }

    Ok(SidecarHandshake {
        port,
        token: String::new(),
        pid: 0,
        version: "external".to_string(),
    })
}

async fn spawn_sidecar(state: &SidecarState) -> Result<(), String> {
    use std::process::Stdio;
    use tokio::io::AsyncBufReadExt;
    use tokio::process::Command;

    let token = uuid::Uuid::new_v4().to_string();
    let parent_pid = std::process::id();

    let (program, script_arg) = find_sidecar_binary()?;

    log::info!("Sidecar binary: {} {:?}", program, script_arg);

    let mut cmd = Command::new(&program);
    if let Some(script) = &script_arg {
        cmd.arg(script);
    }
    #[cfg(windows)]
    cmd.creation_flags(0x08000000);
    let mut child = cmd
        .args(["--port", "0", "--token", &token, "--parent-pid", &parent_pid.to_string()])
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true)
        .spawn()
        .map_err(|e| format!("Failed to spawn '{}': {}", program, e))?;

    let pid = child.id().unwrap_or(0);
    state.child_pid.store(pid, Ordering::SeqCst);

    // Capture stderr so sidecar crash messages appear in gamepilot.log
    if let Some(stderr) = child.stderr.take() {
        tokio::spawn(async move {
            let mut reader = tokio::io::BufReader::new(stderr).lines();
            while let Ok(Some(line)) = reader.next_line().await {
                log::warn!("[sidecar stderr] {}", line);
            }
        });
    }

    let stdout = child.stdout.take().ok_or("No stdout from sidecar")?;
    let mut reader = tokio::io::BufReader::new(stdout).lines();

    // 60s timeout: PyInstaller exe can take 30-45s to unpack on first run
    let handshake_line = tokio::time::timeout(
        std::time::Duration::from_secs(60),
        reader.next_line(),
    )
    .await
    .map_err(|_| "Sidecar handshake timed out after 60s".to_string())?
    .map_err(|e| format!("Failed to read handshake: {}", e))?
    .ok_or("Sidecar closed stdout before handshake")?;

    let handshake: SidecarHandshake = serde_json::from_str(&handshake_line)
        .map_err(|e| format!("Invalid handshake JSON: {} (got: {})", e, &handshake_line[..handshake_line.len().min(200)]))?;

    log::info!("Sidecar started: port={}, pid={}, version={}", handshake.port, handshake.pid, handshake.version);

    poll_health(&handshake, 10).await?;

    *state.handshake.lock().await = Some(handshake);

    tokio::spawn(async move {
        let status = child.wait().await;
        log::warn!("Sidecar process exited: {:?}", status);
    });

    Ok(())
}

async fn poll_health(handshake: &SidecarHandshake, max_attempts: u32) -> Result<(), String> {
    let url = format!("http://127.0.0.1:{}/health", handshake.port);
    let client = reqwest::Client::new();

    for attempt in 1..=max_attempts {
        match client.get(&url).timeout(std::time::Duration::from_secs(3)).send().await {
            Ok(resp) if resp.status().is_success() => {
                log::info!("Sidecar health OK on attempt {}", attempt);
                return Ok(());
            }
            _ => {
                tokio::time::sleep(std::time::Duration::from_millis(500)).await;
            }
        }
    }

    Err(format!("Sidecar health check failed after {} attempts on port {}", max_attempts, handshake.port))
}

pub fn stop_sidecar_sync(state: &SidecarState) {
    state.mark_shutdown();
    let pid = state.child_pid.swap(0, Ordering::SeqCst);
    if pid != 0 {
        #[cfg(unix)]
        {
            let _ = std::process::Command::new("kill").args(["-TERM", &pid.to_string()]).output();
            std::thread::sleep(std::time::Duration::from_millis(500));
            let _ = std::process::Command::new("kill").args(["-9", &pid.to_string()]).output();
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            let _ = std::process::Command::new("taskkill")
                .args(["/T", "/F", "/PID", &pid.to_string()])
                .creation_flags(0x08000000)
                .output();
        }
    }
}

pub async fn stop_sidecar(state: &SidecarState) {
    stop_sidecar_sync(state);
    *state.handshake.lock().await = None;
    state.shutting_down.store(false, Ordering::SeqCst);
}

pub async fn restart_sidecar(state: &SidecarState) -> Result<(), String> {
    log::info!("Restarting sidecar...");
    stop_sidecar(state).await;
    tokio::time::sleep(std::time::Duration::from_millis(500)).await;
    spawn_sidecar_with_retry(state).await
}

fn bundled_sidecar_names() -> [&'static str; 2] {
    #[cfg(windows)]
    {
        [
            "clipper-sidecar.exe",
            "clipper-sidecar-x86_64-pc-windows-msvc.exe",
        ]
    }
    #[cfg(all(target_os = "macos", target_arch = "aarch64"))]
    {
        [
            "clipper-sidecar",
            "clipper-sidecar-aarch64-apple-darwin",
        ]
    }
    #[cfg(all(target_os = "macos", target_arch = "x86_64"))]
    {
        [
            "clipper-sidecar",
            "clipper-sidecar-x86_64-apple-darwin",
        ]
    }
    #[cfg(target_os = "linux")]
    {
        [
            "clipper-sidecar",
            "clipper-sidecar-x86_64-unknown-linux-gnu",
        ]
    }
    #[cfg(not(any(
        windows,
        all(target_os = "macos", target_arch = "aarch64"),
        all(target_os = "macos", target_arch = "x86_64"),
        target_os = "linux"
    )))]
    {
        ["clipper-sidecar", "clipper-sidecar"]
    }
}

fn find_sidecar_binary() -> Result<(String, Option<String>), String> {
    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_path_buf()));

    find_sidecar_binary_in(exe_dir.as_deref(), &["sidecar/api.py", "../sidecar/api.py"])
}

fn find_sidecar_binary_in(
    exe_dir: Option<&std::path::Path>,
    dev_candidates: &[&str],
) -> Result<(String, Option<String>), String> {
    if let Some(dir) = exe_dir {
        for name in bundled_sidecar_names() {
            let bundled = dir.join(name);
            log::info!("Checking for bundled sidecar at: {}", bundled.display());
            if bundled.exists() {
                let size = std::fs::metadata(&bundled).map(|m| m.len()).unwrap_or(0);
                log::info!("Found bundled sidecar: {} ({} bytes)", bundled.display(), size);
                if size < 1000 {
                    log::warn!("Sidecar binary is suspiciously small ({} bytes) — may be a placeholder", size);
                }
                return Ok((bundled.to_string_lossy().to_string(), None));
            }
        }
    }

    for candidate in dev_candidates {
        let path = std::path::Path::new(candidate);
        if path.exists() {
            let python_bin = path
                .parent()
                .map(|parent| {
                    if cfg!(windows) {
                        parent.join(".venv").join("Scripts").join("python.exe")
                    } else {
                        parent.join(".venv").join("bin").join("python3")
                    }
                })
                .filter(|venv_py| venv_py.exists())
                .map(|venv_py| venv_py.to_string_lossy().to_string())
                .unwrap_or_else(|| {
                    if cfg!(windows) {
                        "python".to_string()
                    } else {
                        "python3".to_string()
                    }
                });
            return Ok((python_bin, Some(path.to_string_lossy().to_string())));
        }
    }

    Err("Clipper sidecar not found. In dev: run from project root with Python deps installed. In production: the sidecar binary should be bundled.".to_string())
}

pub async fn sidecar_request(
    state: &SidecarState,
    method: &str,
    path: &str,
    body: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let base_url = state.base_url().await.ok_or("Sidecar not running")?;
    let token = state.token().await.unwrap_or_default();
    let url = format!("{}{}", base_url, path);

    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(300))
        .build()
        .map_err(|e| format!("HTTP client error: {}", e))?;

    let req = match method {
        "GET" => client.get(&url),
        "POST" => client.post(&url),
        _ => return Err(format!("Unsupported method: {}", method)),
    };

    let req = req.header("Authorization", &token);
    let req = if let Some(b) = body { req.json(&b) } else { req };

    let resp = req.send().await.map_err(|e| format!("Sidecar request failed: {}", e))?;

    if !resp.status().is_success() {
        let status = resp.status();
        let text = resp.text().await.unwrap_or_default();
        return Err(format!("Sidecar returned {}: {}", status, text));
    }

    resp.json::<serde_json::Value>().await
        .map_err(|e| format!("Failed to parse sidecar response: {}", e))
}

#[cfg(test)]
mod tests {
    use super::find_sidecar_binary_in;

    fn expected_stripped_name() -> &'static str {
        if cfg!(windows) {
            "clipper-sidecar.exe"
        } else {
            "clipper-sidecar"
        }
    }

    fn expected_triple_name() -> &'static str {
        #[cfg(windows)]
        {
            "clipper-sidecar-x86_64-pc-windows-msvc.exe"
        }
        #[cfg(all(target_os = "macos", target_arch = "aarch64"))]
        {
            "clipper-sidecar-aarch64-apple-darwin"
        }
        #[cfg(all(target_os = "macos", target_arch = "x86_64"))]
        {
            "clipper-sidecar-x86_64-apple-darwin"
        }
        #[cfg(target_os = "linux")]
        {
            "clipper-sidecar-x86_64-unknown-linux-gnu"
        }
        #[cfg(not(any(
            windows,
            all(target_os = "macos", target_arch = "aarch64"),
            all(target_os = "macos", target_arch = "x86_64"),
            target_os = "linux"
        )))]
        {
            "clipper-sidecar"
        }
    }

    #[test]
    fn prefers_stripped_bundled_name_over_triple_suffixed_name() {
        let dir = tempfile::tempdir().unwrap();
        let stripped = dir.path().join(expected_stripped_name());
        let triple = dir.path().join(expected_triple_name());
        std::fs::write(&stripped, b"stripped").unwrap();
        std::fs::write(&triple, b"triple").unwrap();

        let (program, script_arg) = find_sidecar_binary_in(Some(dir.path()), &[]).unwrap();
        assert_eq!(program, stripped.to_string_lossy().as_ref());
        assert!(script_arg.is_none());
    }

    #[test]
    fn falls_back_to_triple_suffixed_name_when_stripped_missing() {
        let dir = tempfile::tempdir().unwrap();
        let triple = dir.path().join(expected_triple_name());
        std::fs::write(&triple, b"triple").unwrap();

        let (program, script_arg) = find_sidecar_binary_in(Some(dir.path()), &[]).unwrap();
        assert_eq!(program, triple.to_string_lossy().as_ref());
        assert!(script_arg.is_none());
    }

    #[test]
    fn falls_back_to_dev_api_py_when_no_bundled_binary_exists() {
        let dir = tempfile::tempdir().unwrap();
        let exe_dir = dir.path().join("bin");
        let sidecar_dir = dir.path().join("sidecar");
        std::fs::create_dir_all(&exe_dir).unwrap();
        std::fs::create_dir_all(&sidecar_dir).unwrap();

        let api_py = sidecar_dir.join("api.py");
        std::fs::write(&api_py, b"# sidecar").unwrap();
        let api_py_str = api_py.to_string_lossy().to_string();

        let (program, script_arg) =
            find_sidecar_binary_in(Some(&exe_dir), &[api_py_str.as_str()]).unwrap();
        let expected_python = if cfg!(windows) { "python" } else { "python3" };
        assert_eq!(program, expected_python);
        assert_eq!(script_arg.as_deref(), Some(api_py_str.as_str()));

        let venv_python = if cfg!(windows) {
            sidecar_dir.join(".venv").join("Scripts").join("python.exe")
        } else {
            sidecar_dir.join(".venv").join("bin").join("python3")
        };
        std::fs::create_dir_all(venv_python.parent().unwrap()).unwrap();
        std::fs::write(&venv_python, b"").unwrap();

        let (program, script_arg) =
            find_sidecar_binary_in(Some(&exe_dir), &[api_py_str.as_str()]).unwrap();
        assert_eq!(program, venv_python.to_string_lossy().as_ref());
        assert_eq!(script_arg.as_deref(), Some(api_py_str.as_str()));
    }
}
