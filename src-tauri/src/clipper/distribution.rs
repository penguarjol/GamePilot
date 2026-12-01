use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PostizConfig {
    pub instance_url: String,
    pub api_key: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DistributionEntry {
    pub id: String,
    pub clip_id: String,
    pub platform: String,
    pub post_id: Option<String>,
    pub status: String,
    pub scheduled_at: Option<String>,
    pub posted_at: Option<String>,
    pub postiz_post_id: Option<String>,
    pub engagement_data: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PostizIntegration {
    pub id: String,
    pub name: String,
    pub identifier: String,
    #[serde(default)]
    pub picture: Option<String>,
    #[serde(default)]
    pub disabled: bool,
    #[serde(default)]
    pub profile: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PostizTarget {
    pub integration_id: String,
    pub identifier: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PostizUploadedMedia {
    pub id: String,
    pub path: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct PostizSystemStatus {
    pub docker_installed: bool,
    pub docker_running: bool,
    pub local_container_running: bool,
    pub compose_dir: String,
    pub compose_exists: bool,
    pub api_reachable: bool,
    pub api_base: String,
    pub integrations: Vec<PostizIntegration>,
    pub error: Option<String>,
}

/// Normalize a user-provided Postiz base URL into the Public API v1 root.
/// - Cloud (`https://api.postiz.com`) -> `https://api.postiz.com/public/v1`
/// - Self-hosted (`http://localhost:4007`) -> `http://localhost:4007/api/public/v1`
/// - Already ending in `/api` -> `<base>/public/v1`
/// - Already ending in `/public/v1` -> unchanged
pub fn normalize_postiz_api_base(raw_url: &str) -> String {
    let trimmed = raw_url.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return "https://api.postiz.com/public/v1".to_string();
    }
    let lower = trimmed.to_lowercase();
    if lower.ends_with("/public/v1") {
        return trimmed.to_string();
    }
    if lower.ends_with("/api") {
        return format!("{}/public/v1", trimmed);
    }
    if lower.contains("api.postiz.com") {
        return format!("{}/public/v1", trimmed);
    }
    format!("{}/api/public/v1", trimmed)
}

/// Build platform-specific Postiz `settings` payload for video posts.
pub fn build_platform_settings(identifier: &str, title: &str) -> serde_json::Value {
    let id_lower = identifier.to_lowercase();
    match id_lower.as_str() {
        "youtube" => serde_json::json!({
            "__type": "youtube",
            "title": if title.trim().is_empty() { "Gaming Highlight" } else { title.trim() },
            "type": "public",
            "selfDeclaredMadeForKids": "no"
        }),
        "tiktok" => serde_json::json!({
            "__type": "tiktok",
            "privacy_level": "PUBLIC_TO_EVERYONE",
            "duet": false,
            "stitch": false,
            "comment": true,
            "autoAddMusic": "no",
            "brand_content_toggle": false,
            "brand_organic_toggle": false,
            "content_posting_method": "DIRECT_POST"
        }),
        "instagram" | "instagram-standalone" => serde_json::json!({
            "__type": id_lower,
            "post_type": "post"
        }),
        "x" | "twitter" => serde_json::json!({
            "__type": "x",
            "who_can_reply_post": "everyone"
        }),
        other => serde_json::json!({
            "__type": other
        }),
    }
}

pub fn default_postiz_dir(app_data_dir: &Path) -> PathBuf {
    app_data_dir.join("postiz")
}

const COMPOSE_HEADER: &str = "# GamePilot Self-Hosted Postiz Stack";

fn extract_jwt_secret(yaml: &str) -> Option<String> {
    for line in yaml.lines() {
        let trimmed = line.trim();
        if let Some(rest) = trimmed.strip_prefix("JWT_SECRET:") {
            let val = rest.trim().trim_matches('"').trim_matches('\'').trim();
            if !val.is_empty() {
                return Some(val.to_string());
            }
        }
    }
    None
}

fn render_self_hosted_compose(secret: &str) -> String {
    format!(
        r#"{header} (Free / Open Source AGPL-3.0)
# Access Postiz in your browser at: http://localhost:4007
# Start: docker compose up -d
# Stop:  docker compose down

services:
  postiz:
    image: ghcr.io/gitroomhq/postiz-app:latest
    container_name: gamepilot-postiz
    restart: unless-stopped
    environment:
      MAIN_URL: "http://localhost:4007"
      FRONTEND_URL: "http://localhost:4007"
      NEXT_PUBLIC_BACKEND_URL: "http://localhost:4007/api"
      JWT_SECRET: "{secret}"
      DATABASE_URL: "postgresql://postiz-user:postiz-password@postiz-postgres:5432/postiz-db-local"
      REDIS_URL: "redis://postiz-redis:6379"
      BACKEND_INTERNAL_URL: "http://localhost:3000"
      IS_GENERAL: "true"
      DISABLE_REGISTRATION: "false"
      STORAGE_PROVIDER: "local"
      UPLOAD_DIRECTORY: "/uploads"
      NEXT_PUBLIC_UPLOAD_DIRECTORY: "/uploads"
      TEMPORAL_ADDRESS: "postiz-temporal:7233"
    volumes:
      - postiz-config:/config
      - postiz-uploads:/uploads
    ports:
      - "4007:5000"
    networks:
      - postiz-network
    depends_on:
      postiz-postgres:
        condition: service_healthy
      postiz-redis:
        condition: service_healthy
      postiz-temporal:
        condition: service_healthy

  postiz-postgres:
    image: postgres:17-alpine
    container_name: gamepilot-postiz-postgres
    restart: unless-stopped
    environment:
      POSTGRES_PASSWORD: postiz-password
      POSTGRES_USER: postiz-user
      POSTGRES_DB: postiz-db-local
    volumes:
      - postiz-postgres-data:/var/lib/postgresql/data
    networks:
      - postiz-network
    healthcheck:
      test: pg_isready -U postiz-user -d postiz-db-local
      interval: 10s
      timeout: 3s
      retries: 5

  postiz-redis:
    image: redis:7.2-alpine
    container_name: gamepilot-postiz-redis
    restart: unless-stopped
    healthcheck:
      test: redis-cli ping
      interval: 10s
      timeout: 3s
      retries: 5
    volumes:
      - postiz-redis-data:/data
    networks:
      - postiz-network

  postiz-temporal:
    image: temporalio/auto-setup:1.27
    container_name: gamepilot-postiz-temporal
    restart: unless-stopped
    environment:
      DB: postgres12
      DB_PORT: 5432
      POSTGRES_USER: postiz-user
      POSTGRES_PWD: postiz-password
      POSTGRES_SEEDS: postiz-postgres
      SKIP_ADD_CUSTOM_SEARCH_ATTRIBUTES: "true"
    networks:
      - postiz-network
    depends_on:
      postiz-postgres:
        condition: service_healthy
    healthcheck:
      test: ["CMD", "temporal", "operator", "namespace", "describe", "--address", "postiz-temporal:7233", "-n", "default"]
      interval: 10s
      timeout: 5s
      retries: 15

volumes:
  postiz-postgres-data:
  postiz-redis-data:
  postiz-config:
  postiz-uploads:

networks:
  postiz-network:
    driver: bridge
"#,
        header = COMPOSE_HEADER,
        secret = secret
    )
}

/// Generate a complete, zero-subscription self-hosted Postiz Docker Compose stack
/// (Postiz + PostgreSQL + Redis + Temporal) listening on http://localhost:4007.
/// Also migrates older GamePilot-generated compose files missing Temporal search-attribute config.
pub fn generate_self_hosted_compose(target_dir: &Path) -> Result<PathBuf, String> {
    std::fs::create_dir_all(target_dir)
        .map_err(|e| format!("Failed to create Postiz directory: {}", e))?;

    let compose_path = target_dir.join("docker-compose.yml");
    let needs_write = if !compose_path.exists() {
        Some(format!(
            "{}{}",
            uuid::Uuid::new_v4().simple(),
            uuid::Uuid::new_v4().simple()
        ))
    } else if let Ok(existing) = std::fs::read_to_string(&compose_path) {
        if existing.starts_with(COMPOSE_HEADER)
            && !existing.contains("SKIP_ADD_CUSTOM_SEARCH_ATTRIBUTES")
        {
            Some(extract_jwt_secret(&existing).unwrap_or_else(|| {
                format!(
                    "{}{}",
                    uuid::Uuid::new_v4().simple(),
                    uuid::Uuid::new_v4().simple()
                )
            }))
        } else {
            None
        }
    } else {
        None
    };

    if let Some(secret) = needs_write {
        let yaml = render_self_hosted_compose(&secret);
        std::fs::write(&compose_path, yaml)
            .map_err(|e| format!("Failed to write docker-compose.yml: {}", e))?;
    }

    let readme_path = target_dir.join("README.txt");
    let _ = std::fs::write(
        &readme_path,
        "GamePilot Self-Hosted Postiz\n\n\
         1. Make sure Docker Desktop is running.\n\
         2. Click 'Start Local Postiz' in GamePilot (or run: docker compose up -d).\n\
         3. Open http://localhost:4007 and create your local Postiz account.\n\
         4. Connect TikTok / YouTube / Instagram / X / Discord channels in Postiz.\n\
         5. Open Postiz Settings -> Developers -> Copy API Key.\n\
         6. Paste http://localhost:4007 and your API key into GamePilot Posting or Settings.\n",
    );

    Ok(compose_path)
}

fn run_docker_cmd(args: &[&str], cwd: Option<&Path>) -> Result<String, String> {
    let mut cmd = std::process::Command::new("docker");
    cmd.args(args);
    if let Some(dir) = cwd {
        cmd.current_dir(dir);
    }
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    let output = cmd
        .output()
        .map_err(|e| format!("Docker is not installed or not on PATH: {}", e))?;
    let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
    let stderr = String::from_utf8_lossy(&output.stderr).trim().to_string();
    if output.status.success() {
        Ok(if stdout.is_empty() { stderr } else { stdout })
    } else {
        Err(if stderr.is_empty() { stdout } else { stderr })
    }
}

pub fn probe_docker_postiz() -> (bool, bool, bool) {
    let installed = run_docker_cmd(&["--version"], None).is_ok();
    if !installed {
        return (false, false, false);
    }
    let running = run_docker_cmd(&["info", "--format", "{{.ServerVersion}}"], None).is_ok();
    if !running {
        return (true, false, false);
    }
    let container_up = run_docker_cmd(
        &["ps", "--filter", "name=postiz", "--format", "{{.Names}}"],
        None,
    )
    .map(|out| !out.trim().is_empty())
    .unwrap_or(false);
    (true, true, container_up)
}

fn find_conflicting_temporal_text_attributes(list_output: &str) -> Vec<&'static str> {
    let mut found = Vec::new();
    for line in list_output.lines() {
        let name = line.split_whitespace().next().unwrap_or("");
        if name == "CustomTextField" && !found.contains(&"CustomTextField") {
            found.push("CustomTextField");
        } else if name == "CustomStringField" && !found.contains(&"CustomStringField") {
            found.push("CustomStringField");
        }
    }
    found
}

/// Remove default Temporal SQL `Text` search attributes (`CustomTextField`, `CustomStringField`)
/// left behind by prior runs before `SKIP_ADD_CUSTOM_SEARCH_ATTRIBUTES=true` was set.
/// Temporal's postgres12 visibility store allows at most 3 `Text` attributes and Postiz needs 2.
fn cleanup_conflicting_temporal_text_attributes() -> bool {
    let Ok(list_out) = run_docker_cmd(
        &[
            "exec",
            "gamepilot-postiz-temporal",
            "temporal",
            "operator",
            "search-attribute",
            "list",
            "--address",
            "postiz-temporal:7233",
            "-n",
            "default",
        ],
        None,
    ) else {
        return false;
    };

    let conflicting = find_conflicting_temporal_text_attributes(&list_out);
    if conflicting.is_empty() {
        return false;
    }

    let mut args = vec![
        "exec",
        "gamepilot-postiz-temporal",
        "temporal",
        "operator",
        "search-attribute",
        "remove",
        "--address",
        "postiz-temporal:7233",
        "-n",
        "default",
    ];
    for attr in &conflicting {
        args.push("--name");
        args.push(attr);
    }
    args.push("--yes");

    run_docker_cmd(&args, None).is_ok()
}

pub fn start_local_postiz_stack(app_data_dir: &Path) -> Result<String, String> {
    let dir = default_postiz_dir(app_data_dir);
    generate_self_hosted_compose(&dir)?;
    let (installed, running, _) = probe_docker_postiz();
    if !installed {
        return Err(
            "Docker Desktop is not installed. Install Docker Desktop from docker.com, or copy the generated docker-compose.yml to a home server / VPS.".to_string(),
        );
    }
    if !running {
        return Err(
            "Docker Desktop is installed but not running. Start Docker Desktop and try again.".to_string(),
        );
    }
    let has_temporal = std::fs::read_to_string(dir.join("docker-compose.yml"))
        .map(|s| s.contains("postiz-temporal:"))
        .unwrap_or(false);
    let mut removed_stale = false;
    if has_temporal {
        run_docker_cmd(&["compose", "up", "-d", "--wait", "postiz-temporal"], Some(&dir))?;
        removed_stale = cleanup_conflicting_temporal_text_attributes();
    }
    let out = run_docker_cmd(&["compose", "up", "-d"], Some(&dir))?;
    if removed_stale {
        let _ = run_docker_cmd(&["compose", "restart", "postiz"], Some(&dir));
    }
    Ok(out)
}

pub fn stop_local_postiz_stack(app_data_dir: &Path) -> Result<String, String> {
    let dir = default_postiz_dir(app_data_dir);
    if !dir.join("docker-compose.yml").exists() {
        return Ok("No local Postiz stack found.".to_string());
    }
    run_docker_cmd(&["compose", "down"], Some(&dir))
}

pub async fn fetch_integrations(
    postiz_url: &str,
    api_key: &str,
) -> Result<Vec<PostizIntegration>, String> {
    if api_key.trim().is_empty() {
        return Err("Postiz API key is required.".to_string());
    }
    let api_base = normalize_postiz_api_base(postiz_url);
    let url = format!("{}/integrations", api_base);
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(12))
        .build()
        .map_err(|e| e.to_string())?;

    let resp = client
        .get(&url)
        .header("Authorization", api_key.trim())
        .send()
        .await
        .map_err(|e| format!("Cannot reach Postiz at {}: {}", url, e))?;

    if !resp.status().is_success() {
        let status = resp.status();
        let text = resp.text().await.unwrap_or_default();
        return Err(format!("Postiz returned {}: {}", status, text));
    }

    let body: serde_json::Value = resp
        .json()
        .await
        .map_err(|e| format!("Invalid Postiz integrations JSON: {}", e))?;

    let list_val = if body.is_array() {
        body
    } else if let Some(arr) = body.get("integrations") {
        arr.clone()
    } else {
        serde_json::json!([])
    };

    serde_json::from_value::<Vec<PostizIntegration>>(list_val)
        .map_err(|e| format!("Failed to parse Postiz integrations: {}", e))
}

pub async fn upload_media_file(
    postiz_url: &str,
    api_key: &str,
    video_path: &Path,
) -> Result<PostizUploadedMedia, String> {
    if !video_path.exists() {
        return Err(format!("Clip file not found: {}", video_path.display()));
    }
    let bytes = tokio::fs::read(video_path)
        .await
        .map_err(|e| format!("Failed to read clip file: {}", e))?;
    let filename = video_path
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("clip.mp4")
        .to_string();

    let file_part = reqwest::multipart::Part::bytes(bytes)
        .file_name(filename)
        .mime_str("video/mp4")
        .map_err(|e| format!("MIME error: {}", e))?;

    let form = reqwest::multipart::Form::new()
        .part("file", file_part)
        .text("adjust", "true");

    let api_base = normalize_postiz_api_base(postiz_url);
    let url = format!("{}/upload", api_base);
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(180))
        .build()
        .map_err(|e| e.to_string())?;

    let resp = client
        .post(&url)
        .header("Authorization", api_key.trim())
        .multipart(form)
        .send()
        .await
        .map_err(|e| format!("Postiz upload failed ({}): {}", url, e))?;

    if !resp.status().is_success() {
        let status = resp.status();
        let text = resp.text().await.unwrap_or_default();
        return Err(format!("Postiz upload returned {}: {}", status, text));
    }

    let val: serde_json::Value = resp
        .json()
        .await
        .map_err(|e| format!("Invalid upload response JSON: {}", e))?;

    let id = val
        .get("id")
        .and_then(|v| v.as_str())
        .unwrap_or_default()
        .to_string();
    let path = val
        .get("path")
        .and_then(|v| v.as_str())
        .unwrap_or_default()
        .to_string();
    if path.is_empty() {
        return Err(format!("Postiz upload did not return a media path: {}", val));
    }
    Ok(PostizUploadedMedia { id, path })
}

pub async fn create_multi_platform_post(
    postiz_url: &str,
    api_key: &str,
    targets: &[PostizTarget],
    title: &str,
    content: &str,
    media: Option<&PostizUploadedMedia>,
    post_type: &str,
    schedule_date: Option<&str>,
) -> Result<serde_json::Value, String> {
    if targets.is_empty() {
        return Err("Select at least one connected Postiz channel.".to_string());
    }
    let normalized_type = match post_type {
        "now" | "schedule" | "draft" => post_type,
        _ => "now",
    };
    let effective_date = match (normalized_type, schedule_date) {
        ("schedule", Some(d)) if !d.trim().is_empty() => d.trim().to_string(),
        _ => chrono::Utc::now().to_rfc3339(),
    };

    let media_arr = match media {
        Some(m) => serde_json::json!([{ "id": m.id, "path": m.path }]),
        None => serde_json::json!([]),
    };

    let posts_payload: Vec<serde_json::Value> = targets
        .iter()
        .map(|t| {
            serde_json::json!({
                "integration": { "id": t.integration_id },
                "value": [{
                    "content": content,
                    "image": media_arr
                }],
                "settings": build_platform_settings(&t.identifier, title)
            })
        })
        .collect();

    let body = serde_json::json!({
        "type": normalized_type,
        "date": effective_date,
        "shortLink": false,
        "tags": [],
        "posts": posts_payload
    });

    let api_base = normalize_postiz_api_base(postiz_url);
    let url = format!("{}/posts", api_base);
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(45))
        .build()
        .map_err(|e| e.to_string())?;

    let resp = client
        .post(&url)
        .header("Authorization", api_key.trim())
        .json(&body)
        .send()
        .await
        .map_err(|e| format!("Postiz publish failed ({}): {}", url, e))?;

    if !resp.status().is_success() {
        let status = resp.status();
        let text = resp.text().await.unwrap_or_default();
        return Err(format!("Postiz returned {}: {}", status, text));
    }

    resp.json::<serde_json::Value>()
        .await
        .map_err(|e| format!("Invalid Postiz post response: {}", e))
}

/// Share a clip directly to a Discord Webhook (attaches MP4 when <= 24 MB, otherwise sends metadata card).
pub async fn share_clip_via_discord_webhook(
    webhook_url: &str,
    video_path: Option<&Path>,
    title: &str,
    caption: &str,
) -> Result<serde_json::Value, String> {
    let url = webhook_url.trim();
    if !url.starts_with("https://discord.com/api/webhooks/")
        && !url.starts_with("https://discordapp.com/api/webhooks/")
        && !url.starts_with("http://127.0.0.1:")
    {
        return Err("Enter a valid Discord Webhook URL in Settings first.".to_string());
    }

    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(90))
        .build()
        .map_err(|e| e.to_string())?;

    let payload_json = serde_json::json!({
        "content": format!("**{}**\n{}", title, caption).trim().to_string()
    });

    if let Some(vp) = video_path {
        if let Ok(meta) = tokio::fs::metadata(vp).await {
            if meta.len() > 0 && meta.len() <= 24 * 1024 * 1024 {
                let bytes = tokio::fs::read(vp)
                    .await
                    .map_err(|e| format!("Failed to read clip: {}", e))?;
                let fname = vp
                    .file_name()
                    .and_then(|n| n.to_str())
                    .unwrap_or("clip.mp4")
                    .to_string();
                let part = reqwest::multipart::Part::bytes(bytes)
                    .file_name(fname)
                    .mime_str("video/mp4")
                    .map_err(|e| e.to_string())?;
                let form = reqwest::multipart::Form::new()
                    .text("payload_json", payload_json.to_string())
                    .part("files[0]", part);

                let resp = client
                    .post(url)
                    .multipart(form)
                    .send()
                    .await
                    .map_err(|e| format!("Discord webhook upload failed: {}", e))?;
                if !resp.status().is_success() {
                    let st = resp.status();
                    let txt = resp.text().await.unwrap_or_default();
                    return Err(format!("Discord returned {}: {}", st, txt));
                }
                return Ok(serde_json::json!({ "attached_video": true, "size_bytes": meta.len() }));
            }
        }
    }

    let resp = client
        .post(url)
        .json(&payload_json)
        .send()
        .await
        .map_err(|e| format!("Discord webhook failed: {}", e))?;
    if !resp.status().is_success() {
        let st = resp.status();
        let txt = resp.text().await.unwrap_or_default();
        return Err(format!("Discord returned {}: {}", st, txt));
    }
    Ok(serde_json::json!({ "attached_video": false }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes_cloud_and_self_hosted_postiz_urls() {
        assert_eq!(
            normalize_postiz_api_base("https://api.postiz.com"),
            "https://api.postiz.com/public/v1"
        );
        assert_eq!(
            normalize_postiz_api_base("https://api.postiz.com/"),
            "https://api.postiz.com/public/v1"
        );
        assert_eq!(
            normalize_postiz_api_base("http://localhost:4007"),
            "http://localhost:4007/api/public/v1"
        );
        assert_eq!(
            normalize_postiz_api_base("http://localhost:4007/api"),
            "http://localhost:4007/api/public/v1"
        );
        assert_eq!(
            normalize_postiz_api_base("http://127.0.0.1:9999/public/v1"),
            "http://127.0.0.1:9999/public/v1"
        );
    }

    #[test]
    fn builds_platform_specific_settings() {
        let yt = build_platform_settings("youtube", "Shaco Clutch");
        assert_eq!(yt["__type"], "youtube");
        assert_eq!(yt["title"], "Shaco Clutch");
        assert_eq!(yt["type"], "public");

        let tt = build_platform_settings("tiktok", "Clip");
        assert_eq!(tt["__type"], "tiktok");
        assert_eq!(tt["content_posting_method"], "DIRECT_POST");

        let ig = build_platform_settings("instagram", "Clip");
        assert_eq!(ig["__type"], "instagram");
        assert_eq!(ig["post_type"], "post");
    }

    #[test]
    fn generates_valid_self_hosted_docker_compose() {
        let dir = std::env::temp_dir().join(format!("gp_postiz_test_{}", uuid::Uuid::new_v4()));
        let path = generate_self_hosted_compose(&dir).unwrap();
        let text = std::fs::read_to_string(&path).unwrap();
        let _ = std::fs::remove_dir_all(&dir);

        assert!(text.contains("ghcr.io/gitroomhq/postiz-app:latest"));
        assert!(text.contains("postiz-postgres"));
        assert!(text.contains("postiz-redis"));
        assert!(text.contains("postiz-temporal"));
        assert!(text.contains("4007:5000"));
        assert!(text.contains("SKIP_ADD_CUSTOM_SEARCH_ATTRIBUTES: \"true\""));
        assert!(text.contains("postiz-temporal:\n        condition: service_healthy"));
        assert!(text.contains("temporal\", \"operator\", \"namespace\", \"describe\""));
        assert!(!text.contains("REPLACE_WITH_RANDOM_SECURE_STRING"));
    }

    #[test]
    fn upgrades_legacy_compose_preserving_jwt_secret() {
        let dir = std::env::temp_dir().join(format!("gp_postiz_upgrade_{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let compose_path = dir.join("docker-compose.yml");
        let legacy = "# GamePilot Self-Hosted Postiz Stack (Free / Open Source AGPL-3.0)\n\
services:\n  postiz:\n    environment:\n      JWT_SECRET: \"keep-this-secret-123\"\n";
        std::fs::write(&compose_path, legacy).unwrap();

        generate_self_hosted_compose(&dir).unwrap();
        let upgraded = std::fs::read_to_string(&compose_path).unwrap();
        let _ = std::fs::remove_dir_all(&dir);

        assert!(upgraded.contains("JWT_SECRET: \"keep-this-secret-123\""));
        assert!(upgraded.contains("SKIP_ADD_CUSTOM_SEARCH_ATTRIBUTES: \"true\""));
    }

    #[test]
    fn leaves_custom_user_compose_untouched() {
        let dir = std::env::temp_dir().join(format!("gp_postiz_custom_{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&dir).unwrap();
        let compose_path = dir.join("docker-compose.yml");
        let custom = "# My Custom Compose\nservices:\n  postiz:\n    image: custom\n";
        std::fs::write(&compose_path, custom).unwrap();

        generate_self_hosted_compose(&dir).unwrap();
        let after = std::fs::read_to_string(&compose_path).unwrap();
        let _ = std::fs::remove_dir_all(&dir);

        assert_eq!(after, custom);
    }

    #[test]
    fn detects_conflicting_temporal_text_attributes() {
        let sample = "                 Name                    Type    \n\
  CustomKeywordField                  Keyword    \n\
  CustomTextField                     Text       \n\
  CustomStringField                   Text       \n";
        assert_eq!(
            find_conflicting_temporal_text_attributes(sample),
            vec!["CustomTextField", "CustomStringField"]
        );

        let clean = "                 Name                    Type    \n\
  organizationId                      Text       \n\
  postId                              Text       \n";
        assert!(find_conflicting_temporal_text_attributes(clean).is_empty());
    }
}
