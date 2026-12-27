//! Whop Content Rewards & clipping-campaign integration.
//!
//! * SQLite CRUD for `whop_campaigns` / `whop_submissions`.
//! * Compliance validation of a clip against a campaign's rules (duration, 9:16,
//!   transformative footprint, hashtags, payout estimate, submission window).
//! * Minimal Whop REST API v1 client (`https://api.whop.com/api/v1`).

use chrono::{DateTime, Utc};
use rusqlite::{params, Connection, OptionalExtension, Row};
use serde::{Deserialize, Deserializer, Serialize};

pub const WHOP_API_BASE: &str = "https://api.whop.com/api/v1";

/// Export resources GamePilot syncs from Whop.
pub const SUPPORTED_EXPORT_RESOURCES: &[&str] =
    &["bounties", "bounty_submissions", "payouts", "financial-activity"];

pub const SUBMISSION_STATUSES: &[&str] = &[
    "pending_submit",
    "submitted",
    "verified",
    "approved",
    "rejected",
    "paid",
];

pub const CAMPAIGN_STATUSES: &[&str] = &["active", "paused", "ended", "draft"];

/// View milestones used for payout estimates.
pub const PAYOUT_VIEW_TIERS: &[i64] = &[10_000, 100_000, 1_000_000];

fn default_platforms() -> Vec<String> {
    vec![
        "tiktok".to_string(),
        "youtube_shorts".to_string(),
        "instagram_reels".to_string(),
    ]
}
fn default_currency() -> String {
    "USD".to_string()
}
fn default_max_payout() -> f64 {
    500.0
}
fn default_min_duration() -> i64 {
    15
}
fn default_max_duration() -> i64 {
    60
}
fn default_window() -> i64 {
    30
}
fn default_true() -> bool {
    true
}
fn default_campaign_status() -> String {
    "active".to_string()
}
fn default_submission_status() -> String {
    "pending_submit".to_string()
}

/// Accepts `["#a", "#b"]`, `"#a #b"` or `"#a, #b"` (or null).
fn de_string_list<'de, D>(deserializer: D) -> Result<Vec<String>, D::Error>
where
    D: Deserializer<'de>,
{
    let v = Option::<serde_json::Value>::deserialize(deserializer)?;
    Ok(match v {
        None | Some(serde_json::Value::Null) => Vec::new(),
        Some(serde_json::Value::String(s)) => split_list(&s),
        Some(serde_json::Value::Array(items)) => items
            .into_iter()
            .filter_map(|i| i.as_str().map(|s| s.trim().to_string()))
            .filter(|s| !s.is_empty())
            .collect(),
        Some(other) => return Err(serde::de::Error::custom(format!("expected string or array, got {}", other))),
    })
}

fn de_platforms<'de, D>(deserializer: D) -> Result<Vec<String>, D::Error>
where
    D: Deserializer<'de>,
{
    let list = de_string_list(deserializer)?;
    Ok(if list.is_empty() { default_platforms() } else { list })
}

/// Accepts bools, 0/1 numbers, or "true"/"1" strings.
fn de_flex_bool<'de, D>(deserializer: D) -> Result<bool, D::Error>
where
    D: Deserializer<'de>,
{
    let v = Option::<serde_json::Value>::deserialize(deserializer)?;
    Ok(match v {
        None | Some(serde_json::Value::Null) => true,
        Some(serde_json::Value::Bool(b)) => b,
        Some(serde_json::Value::Number(n)) => n.as_f64().unwrap_or(1.0) != 0.0,
        Some(serde_json::Value::String(s)) => {
            matches!(s.trim().to_lowercase().as_str(), "1" | "true" | "yes" | "on")
        }
        Some(_) => true,
    })
}

fn split_list(s: &str) -> Vec<String> {
    s.split(|c: char| c == ',' || c.is_whitespace())
        .map(|t| t.trim().to_string())
        .filter(|t| !t.is_empty())
        .collect()
}

fn de_null_string<'de, D: Deserializer<'de>>(d: D) -> Result<String, D::Error> {
    Ok(Option::<String>::deserialize(d)?.unwrap_or_default())
}
fn de_null_currency<'de, D: Deserializer<'de>>(d: D) -> Result<String, D::Error> {
    Ok(Option::<String>::deserialize(d)?
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(default_currency))
}
fn de_null_campaign_status<'de, D: Deserializer<'de>>(d: D) -> Result<String, D::Error> {
    Ok(Option::<String>::deserialize(d)?
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(default_campaign_status))
}
fn de_null_submission_status<'de, D: Deserializer<'de>>(d: D) -> Result<String, D::Error> {
    Ok(Option::<String>::deserialize(d)?
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(default_submission_status))
}
fn de_null_f64<'de, D: Deserializer<'de>>(d: D) -> Result<f64, D::Error> {
    Ok(Option::<f64>::deserialize(d)?.unwrap_or(0.0))
}
fn de_null_max_payout<'de, D: Deserializer<'de>>(d: D) -> Result<f64, D::Error> {
    Ok(Option::<f64>::deserialize(d)?.unwrap_or_else(default_max_payout))
}
fn de_null_i64<'de, D: Deserializer<'de>>(d: D) -> Result<i64, D::Error> {
    Ok(Option::<i64>::deserialize(d)?.unwrap_or(0))
}
fn de_null_min_duration<'de, D: Deserializer<'de>>(d: D) -> Result<i64, D::Error> {
    Ok(Option::<i64>::deserialize(d)?.unwrap_or_else(default_min_duration))
}
fn de_null_max_duration<'de, D: Deserializer<'de>>(d: D) -> Result<i64, D::Error> {
    Ok(Option::<i64>::deserialize(d)?.unwrap_or_else(default_max_duration))
}
fn de_null_window<'de, D: Deserializer<'de>>(d: D) -> Result<i64, D::Error> {
    Ok(Option::<i64>::deserialize(d)?.unwrap_or_else(default_window))
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct WhopCampaign {
    #[serde(default, deserialize_with = "de_null_string")]
    pub id: String,
    pub brand_name: String,
    pub campaign_name: String,
    pub cpm_rate: f64,
    #[serde(default = "default_currency", deserialize_with = "de_null_currency")]
    pub currency: String,
    #[serde(default, deserialize_with = "de_null_f64")]
    pub budget_total: f64,
    #[serde(default, deserialize_with = "de_null_f64")]
    pub budget_remaining: f64,
    #[serde(default = "default_max_payout", deserialize_with = "de_null_max_payout")]
    pub max_payout_per_clip: f64,
    #[serde(default = "default_platforms", deserialize_with = "de_platforms")]
    pub platforms: Vec<String>,
    #[serde(default, deserialize_with = "de_string_list")]
    pub required_hashtags: Vec<String>,
    #[serde(default, deserialize_with = "de_null_string")]
    pub required_tag: String,
    #[serde(default = "default_min_duration", deserialize_with = "de_null_min_duration")]
    pub min_duration_s: i64,
    #[serde(default = "default_max_duration", deserialize_with = "de_null_max_duration")]
    pub max_duration_s: i64,
    #[serde(default = "default_window", deserialize_with = "de_null_window")]
    pub submission_window_min: i64,
    #[serde(default = "default_true", deserialize_with = "de_flex_bool")]
    pub require_transformative: bool,
    #[serde(default = "default_campaign_status", deserialize_with = "de_null_campaign_status")]
    pub status: String,
    #[serde(default, deserialize_with = "de_null_string")]
    pub whop_url: String,
    #[serde(default, deserialize_with = "de_null_string")]
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct WhopSubmission {
    #[serde(default, deserialize_with = "de_null_string")]
    pub id: String,
    pub campaign_id: String,
    #[serde(default)]
    pub clip_id: Option<String>,
    pub platform: String,
    #[serde(alias = "posted_url")]
    pub post_url: String,
    #[serde(default, deserialize_with = "de_null_string")]
    pub posted_at: String,
    #[serde(default)]
    pub submitted_at: Option<String>,
    #[serde(default = "default_submission_status", deserialize_with = "de_null_submission_status")]
    pub status: String,
    #[serde(default, deserialize_with = "de_null_i64")]
    pub views: i64,
    #[serde(default, deserialize_with = "de_null_f64")]
    pub estimated_payout: f64,
    #[serde(default, deserialize_with = "de_null_string")]
    pub notes: String,
}

/// Partial update for a submission. `None` fields are left unchanged.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct WhopSubmissionPatch {
    pub status: Option<String>,
    pub post_url: Option<String>,
    pub platform: Option<String>,
    pub views: Option<i64>,
    pub notes: Option<String>,
    pub submitted_at: Option<String>,
    pub estimated_payout: Option<f64>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct WhopComplianceCheck {
    pub key: String,
    pub label: String,
    pub passed: bool,
    /// `error` blocks eligibility; `warning`/`info` are advisory.
    pub severity: String,
    pub detail: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct WhopPayoutEstimate {
    pub views: i64,
    pub gross_payout: f64,
    pub payout: f64,
    pub capped: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct WhopComplianceReport {
    pub campaign_id: String,
    pub eligible: bool,
    /// Alias of `eligible` for UI convenience.
    pub passed: bool,
    /// 0-100: share of checks passed.
    pub score: u8,
    pub checks: Vec<WhopComplianceCheck>,
    pub payout_estimates: Vec<WhopPayoutEstimate>,
    pub required_hashtags: Vec<String>,
    pub missing_hashtags: Vec<String>,
    pub submission_window_min: i64,
    pub submission_deadline: Option<String>,
    pub deadline_seconds_remaining: Option<i64>,
    pub deadline_expired: bool,
}

/// Extra, optional context for compliance validation.
#[derive(Debug, Clone, Default)]
pub struct WhopComplianceContext<'a> {
    /// Post caption / description; used for hashtag + tag checks.
    pub caption_text: Option<&'a str>,
    /// When the clip was posted publicly (starts the submission window).
    pub posted_at: Option<DateTime<Utc>>,
    /// Reference "now" (injectable for tests).
    pub now: Option<DateTime<Utc>>,
}

// ---------------------------------------------------------------------------
// Payout math
// ---------------------------------------------------------------------------

fn round2(v: f64) -> f64 {
    (v * 100.0).round() / 100.0
}

/// CPM payout for `views`, capped by `max_payout_per_clip` (cap ignored when <= 0).
pub fn estimate_payout(views: i64, cpm_rate: f64, max_payout_per_clip: f64) -> WhopPayoutEstimate {
    let views = views.max(0);
    let gross = round2((views as f64 / 1000.0) * cpm_rate.max(0.0));
    let (payout, capped) = if max_payout_per_clip > 0.0 && gross > max_payout_per_clip {
        (round2(max_payout_per_clip), true)
    } else {
        (gross, false)
    };
    WhopPayoutEstimate { views, gross_payout: gross, payout, capped }
}

pub fn normalize_hashtag(tag: &str) -> String {
    let t = tag.trim().trim_start_matches('#').to_lowercase();
    if t.is_empty() {
        String::new()
    } else {
        format!("#{}", t)
    }
}

fn parse_ts(s: &str) -> Option<DateTime<Utc>> {
    let s = s.trim();
    if s.is_empty() {
        return None;
    }
    if let Ok(dt) = DateTime::parse_from_rfc3339(s) {
        return Some(dt.with_timezone(&Utc));
    }
    chrono::NaiveDateTime::parse_from_str(s, "%Y-%m-%d %H:%M:%S")
        .ok()
        .map(|n| DateTime::<Utc>::from_naive_utc_and_offset(n, Utc))
}

pub fn parse_timestamp(s: &str) -> Option<DateTime<Utc>> {
    parse_ts(s)
}

// ---------------------------------------------------------------------------
// Compliance
// ---------------------------------------------------------------------------

/// Validate a clip against a campaign using "now" and no caption/posting context.
pub fn validate_clip_for_whop_campaign(
    clip_duration_s: f64,
    has_captions: bool,
    has_meme_or_sfx: bool,
    is_vertical_9x16: bool,
    campaign: &WhopCampaign,
) -> WhopComplianceReport {
    validate_clip_for_whop_campaign_with(
        clip_duration_s,
        has_captions,
        has_meme_or_sfx,
        is_vertical_9x16,
        campaign,
        &WhopComplianceContext::default(),
    )
}

pub fn validate_clip_for_whop_campaign_with(
    clip_duration_s: f64,
    has_captions: bool,
    has_meme_or_sfx: bool,
    is_vertical_9x16: bool,
    campaign: &WhopCampaign,
    ctx: &WhopComplianceContext<'_>,
) -> WhopComplianceReport {
    let mut checks: Vec<WhopComplianceCheck> = Vec::new();
    let mut push = |key: &str, label: &str, passed: bool, severity: &str, detail: String| {
        checks.push(WhopComplianceCheck {
            key: key.to_string(),
            label: label.to_string(),
            passed,
            severity: severity.to_string(),
            detail,
        });
    };

    // Campaign status / budget
    let active = campaign.status.eq_ignore_ascii_case("active");
    push(
        "campaign_active",
        "Campaign is active",
        active,
        "error",
        if active {
            "Campaign is accepting submissions.".to_string()
        } else {
            format!("Campaign status is '{}' — submissions are not accepted.", campaign.status)
        },
    );
    let budget_ok = !(campaign.budget_total > 0.0 && campaign.budget_remaining <= 0.0);
    push(
        "budget_remaining",
        "Campaign budget remaining",
        budget_ok,
        "error",
        if budget_ok {
            if campaign.budget_total > 0.0 {
                format!("{:.2} {} of {:.2} remaining.", campaign.budget_remaining, campaign.currency, campaign.budget_total)
            } else {
                "No budget cap configured.".to_string()
            }
        } else {
            "Campaign budget is exhausted.".to_string()
        },
    );

    // Duration
    let min_d = campaign.min_duration_s.max(0) as f64;
    let max_d = if campaign.max_duration_s > 0 { campaign.max_duration_s as f64 } else { f64::MAX };
    let dur_ok = clip_duration_s.is_finite() && clip_duration_s >= min_d && clip_duration_s <= max_d;
    push(
        "duration",
        "Duration within campaign bounds",
        dur_ok,
        "error",
        if dur_ok {
            format!("{:.1}s is within {}–{}s.", clip_duration_s, campaign.min_duration_s, campaign.max_duration_s)
        } else if clip_duration_s < min_d {
            format!(
                "{:.1}s is too short — needs at least {}s (add {:.1}s).",
                clip_duration_s, campaign.min_duration_s, min_d - clip_duration_s
            )
        } else {
            format!(
                "{:.1}s is too long — max {}s (trim {:.1}s).",
                clip_duration_s, campaign.max_duration_s, clip_duration_s - max_d
            )
        },
    );

    // Aspect ratio
    push(
        "vertical_9x16",
        "Vertical 9:16 format",
        is_vertical_9x16,
        "error",
        if is_vertical_9x16 {
            "Clip is rendered vertically (9:16).".to_string()
        } else {
            "Render a vertical 9:16 export (1080x1920) for Shorts/Reels/TikTok.".to_string()
        },
    );

    // Transformative footprint
    let footprint = (has_captions as u8) + (has_meme_or_sfx as u8);
    let (t_pass, t_sev, t_detail) = match (campaign.require_transformative, footprint) {
        (_, 2) => (true, "info", "Captions + meme/SFX overlays give a strong transformative footprint.".to_string()),
        (true, 1) => (
            true,
            "warning",
            format!(
                "Only {} present — add {} to reduce rejection risk.",
                if has_captions { "captions" } else { "meme/SFX overlays" },
                if has_captions { "meme/SFX overlays" } else { "captions" }
            ),
        ),
        (true, _) => (
            false,
            "error",
            "Campaign requires transformative edits — add captions and meme/SFX overlays (raw re-uploads are rejected).".to_string(),
        ),
        (false, _) => (true, "info", "Transformative edits not required by this campaign.".to_string()),
    };
    push("transformative", "Transformative edit footprint", t_pass, t_sev, t_detail);

    // Hashtags & required tag
    let required: Vec<String> = campaign
        .required_hashtags
        .iter()
        .map(|t| normalize_hashtag(t))
        .filter(|t| !t.is_empty())
        .collect();
    let mut missing: Vec<String> = Vec::new();
    if !required.is_empty() {
        match ctx.caption_text {
            Some(caption) => {
                let present: std::collections::HashSet<String> = caption
                    .split(|c: char| c.is_whitespace() || c == ',')
                    .filter(|w| w.starts_with('#'))
                    .map(|w| normalize_hashtag(w.trim_end_matches(|c: char| !c.is_alphanumeric() && c != '_')))
                    .collect();
                missing = required.iter().filter(|t| !present.contains(*t)).cloned().collect();
                let ok = missing.is_empty();
                push(
                    "hashtags",
                    "Required hashtags",
                    ok,
                    "error",
                    if ok {
                        format!("All required hashtags present: {}", required.join(" "))
                    } else {
                        format!("Missing hashtags: {}", missing.join(" "))
                    },
                );
            }
            None => {
                missing = required.clone();
                push(
                    "hashtags",
                    "Required hashtags",
                    true,
                    "warning",
                    format!("Include in your post caption: {}", required.join(" ")),
                );
            }
        }
    }
    let tag = campaign.required_tag.trim();
    if !tag.is_empty() {
        match ctx.caption_text {
            Some(caption) => {
                let ok = caption.to_lowercase().contains(&tag.to_lowercase());
                push(
                    "required_tag",
                    "Required tag / mention",
                    ok,
                    "error",
                    if ok { format!("Caption includes {}.", tag) } else { format!("Caption must include {}.", tag) },
                );
            }
            None => push(
                "required_tag",
                "Required tag / mention",
                true,
                "warning",
                format!("Remember to tag {} in your post.", tag),
            ),
        }
    }

    // Submission window countdown
    let window = campaign.submission_window_min.max(0);
    let now = ctx.now.unwrap_or_else(Utc::now);
    let (deadline, remaining, expired) = match ctx.posted_at {
        Some(posted) => {
            let deadline = posted + chrono::Duration::minutes(window);
            let remaining = (deadline - now).num_seconds();
            (Some(deadline.to_rfc3339()), Some(remaining), remaining < 0)
        }
        None => (None, None, false),
    };
    match remaining {
        Some(r) if r >= 0 => push(
            "submission_window",
            "Submission window",
            true,
            if r < 300 { "warning" } else { "info" },
            format!("{}m {:02}s left to submit on Whop.", r / 60, r % 60),
        ),
        Some(r) => push(
            "submission_window",
            "Submission window",
            false,
            "error",
            format!("Submission window closed {}m ago ({} min window).", (-r) / 60, window),
        ),
        None => push(
            "submission_window",
            "Submission window",
            true,
            "info",
            format!("Submit on Whop within {} min of posting.", window),
        ),
    }

    let total = checks.len().max(1);
    let passed_n = checks.iter().filter(|c| c.passed).count();
    let eligible = checks.iter().all(|c| c.passed || c.severity != "error");
    let score = ((passed_n as f64 / total as f64) * 100.0).round() as u8;

    let payout_estimates = PAYOUT_VIEW_TIERS
        .iter()
        .map(|v| estimate_payout(*v, campaign.cpm_rate, campaign.max_payout_per_clip))
        .collect();

    WhopComplianceReport {
        campaign_id: campaign.id.clone(),
        eligible,
        passed: eligible,
        score,
        checks,
        payout_estimates,
        required_hashtags: required,
        missing_hashtags: missing,
        submission_window_min: window,
        submission_deadline: deadline,
        deadline_seconds_remaining: remaining,
        deadline_expired: expired,
    }
}

// ---------------------------------------------------------------------------
// SQLite CRUD
// ---------------------------------------------------------------------------

const CAMPAIGN_COLS: &str = "id, brand_name, campaign_name, cpm_rate, currency, budget_total, budget_remaining, \
     max_payout_per_clip, platforms_json, required_hashtags, required_tag, min_duration_s, max_duration_s, \
     submission_window_min, require_transformative, status, whop_url, created_at";

fn row_to_campaign(row: &Row<'_>) -> rusqlite::Result<WhopCampaign> {
    let platforms_json: Option<String> = row.get(8)?;
    let platforms = platforms_json
        .and_then(|s| serde_json::from_str::<Vec<String>>(&s).ok())
        .filter(|v| !v.is_empty())
        .unwrap_or_else(default_platforms);
    let hashtags: Option<String> = row.get(9)?;
    Ok(WhopCampaign {
        id: row.get(0)?,
        brand_name: row.get(1)?,
        campaign_name: row.get(2)?,
        cpm_rate: row.get(3)?,
        currency: row.get::<_, Option<String>>(4)?.unwrap_or_else(default_currency),
        budget_total: row.get::<_, Option<f64>>(5)?.unwrap_or(0.0),
        budget_remaining: row.get::<_, Option<f64>>(6)?.unwrap_or(0.0),
        max_payout_per_clip: row.get::<_, Option<f64>>(7)?.unwrap_or(500.0),
        platforms,
        required_hashtags: split_list(&hashtags.unwrap_or_default()),
        required_tag: row.get::<_, Option<String>>(10)?.unwrap_or_default(),
        min_duration_s: row.get::<_, Option<i64>>(11)?.unwrap_or(15),
        max_duration_s: row.get::<_, Option<i64>>(12)?.unwrap_or(60),
        submission_window_min: row.get::<_, Option<i64>>(13)?.unwrap_or(30),
        require_transformative: row.get::<_, Option<i64>>(14)?.unwrap_or(1) != 0,
        status: row.get::<_, Option<String>>(15)?.unwrap_or_else(default_campaign_status),
        whop_url: row.get::<_, Option<String>>(16)?.unwrap_or_default(),
        created_at: row.get(17)?,
    })
}

pub fn list_whop_campaigns(conn: &Connection) -> Result<Vec<WhopCampaign>, String> {
    let sql = format!("SELECT {} FROM whop_campaigns ORDER BY created_at DESC, id", CAMPAIGN_COLS);
    let mut stmt = conn.prepare(&sql).map_err(|e| format!("DB error: {}", e))?;
    let rows = stmt
        .query_map([], row_to_campaign)
        .map_err(|e| format!("DB error: {}", e))?;
    rows.collect::<rusqlite::Result<Vec<_>>>().map_err(|e| format!("DB error: {}", e))
}

pub fn get_whop_campaign(conn: &Connection, id: &str) -> Result<Option<WhopCampaign>, String> {
    let sql = format!("SELECT {} FROM whop_campaigns WHERE id = ?1", CAMPAIGN_COLS);
    conn.query_row(&sql, params![id], row_to_campaign)
        .optional()
        .map_err(|e| format!("DB error: {}", e))
}

fn validate_campaign(c: &WhopCampaign) -> Result<(), String> {
    if c.brand_name.trim().is_empty() {
        return Err("brand_name is required".to_string());
    }
    if c.campaign_name.trim().is_empty() {
        return Err("campaign_name is required".to_string());
    }
    if !c.cpm_rate.is_finite() || c.cpm_rate < 0.0 {
        return Err("cpm_rate must be a non-negative number".to_string());
    }
    if c.max_payout_per_clip < 0.0 || c.budget_total < 0.0 || c.budget_remaining < 0.0 {
        return Err("budget and payout values must be non-negative".to_string());
    }
    if c.min_duration_s < 0 || (c.max_duration_s > 0 && c.max_duration_s < c.min_duration_s) {
        return Err("max_duration_s must be >= min_duration_s".to_string());
    }
    if c.submission_window_min < 0 {
        return Err("submission_window_min must be non-negative".to_string());
    }
    if !CAMPAIGN_STATUSES.contains(&c.status.as_str()) {
        return Err(format!("status must be one of {:?}", CAMPAIGN_STATUSES));
    }
    Ok(())
}

/// Insert or update a campaign. Generates an id / created_at when absent.
pub fn upsert_whop_campaign(conn: &Connection, campaign: &WhopCampaign) -> Result<WhopCampaign, String> {
    let mut c = campaign.clone();
    c.brand_name = c.brand_name.trim().to_string();
    c.campaign_name = c.campaign_name.trim().to_string();
    c.status = c.status.trim().to_lowercase();
    if c.status.is_empty() {
        c.status = default_campaign_status();
    }
    if c.currency.trim().is_empty() {
        c.currency = default_currency();
    }
    if c.platforms.is_empty() {
        c.platforms = default_platforms();
    }
    c.required_hashtags = c
        .required_hashtags
        .iter()
        .map(|t| normalize_hashtag(t))
        .filter(|t| !t.is_empty())
        .collect();
    validate_campaign(&c)?;
    if c.id.trim().is_empty() {
        c.id = format!("whopc_{}", uuid::Uuid::new_v4().simple());
    }
    if c.created_at.trim().is_empty() {
        c.created_at = get_whop_campaign(conn, &c.id)?
            .map(|existing| existing.created_at)
            .unwrap_or_else(|| Utc::now().to_rfc3339());
    }
    let platforms_json = serde_json::to_string(&c.platforms).map_err(|e| e.to_string())?;
    conn.execute(
        "INSERT INTO whop_campaigns (id, brand_name, campaign_name, cpm_rate, currency, budget_total, budget_remaining, \
            max_payout_per_clip, platforms_json, required_hashtags, required_tag, min_duration_s, max_duration_s, \
            submission_window_min, require_transformative, status, whop_url, created_at) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18) \
         ON CONFLICT(id) DO UPDATE SET brand_name = excluded.brand_name, campaign_name = excluded.campaign_name, \
            cpm_rate = excluded.cpm_rate, currency = excluded.currency, budget_total = excluded.budget_total, \
            budget_remaining = excluded.budget_remaining, max_payout_per_clip = excluded.max_payout_per_clip, \
            platforms_json = excluded.platforms_json, required_hashtags = excluded.required_hashtags, \
            required_tag = excluded.required_tag, min_duration_s = excluded.min_duration_s, \
            max_duration_s = excluded.max_duration_s, submission_window_min = excluded.submission_window_min, \
            require_transformative = excluded.require_transformative, status = excluded.status, \
            whop_url = excluded.whop_url",
        params![
            c.id,
            c.brand_name,
            c.campaign_name,
            c.cpm_rate,
            c.currency,
            c.budget_total,
            c.budget_remaining,
            c.max_payout_per_clip,
            platforms_json,
            c.required_hashtags.join(" "),
            c.required_tag.trim(),
            c.min_duration_s,
            c.max_duration_s,
            c.submission_window_min,
            c.require_transformative as i64,
            c.status,
            c.whop_url.trim(),
            c.created_at,
        ],
    )
    .map_err(|e| format!("DB error: {}", e))?;
    get_whop_campaign(conn, &c.id)?.ok_or_else(|| "Campaign vanished after upsert".to_string())
}

/// Delete a campaign and its submissions. Returns true if a campaign was removed.
pub fn delete_whop_campaign(conn: &Connection, id: &str) -> Result<bool, String> {
    conn.execute("DELETE FROM whop_submissions WHERE campaign_id = ?1", params![id])
        .map_err(|e| format!("DB error: {}", e))?;
    let n = conn
        .execute("DELETE FROM whop_campaigns WHERE id = ?1", params![id])
        .map_err(|e| format!("DB error: {}", e))?;
    Ok(n > 0)
}

const SUBMISSION_COLS: &str =
    "id, campaign_id, clip_id, platform, post_url, posted_at, submitted_at, status, views, estimated_payout, notes";

fn row_to_submission(row: &Row<'_>) -> rusqlite::Result<WhopSubmission> {
    Ok(WhopSubmission {
        id: row.get(0)?,
        campaign_id: row.get(1)?,
        clip_id: row.get(2)?,
        platform: row.get(3)?,
        post_url: row.get(4)?,
        posted_at: row.get(5)?,
        submitted_at: row.get(6)?,
        status: row.get::<_, Option<String>>(7)?.unwrap_or_else(default_submission_status),
        views: row.get::<_, Option<i64>>(8)?.unwrap_or(0),
        estimated_payout: row.get::<_, Option<f64>>(9)?.unwrap_or(0.0),
        notes: row.get::<_, Option<String>>(10)?.unwrap_or_default(),
    })
}

pub fn list_whop_submissions(conn: &Connection, campaign_id: Option<&str>) -> Result<Vec<WhopSubmission>, String> {
    let campaign_id = campaign_id.map(str::trim).filter(|s| !s.is_empty());
    let sql = format!(
        "SELECT {} FROM whop_submissions WHERE (?1 IS NULL OR campaign_id = ?1) ORDER BY posted_at DESC, id",
        SUBMISSION_COLS
    );
    let mut stmt = conn.prepare(&sql).map_err(|e| format!("DB error: {}", e))?;
    let rows = stmt
        .query_map(params![campaign_id], row_to_submission)
        .map_err(|e| format!("DB error: {}", e))?;
    rows.collect::<rusqlite::Result<Vec<_>>>().map_err(|e| format!("DB error: {}", e))
}

pub fn get_whop_submission(conn: &Connection, id: &str) -> Result<Option<WhopSubmission>, String> {
    let sql = format!("SELECT {} FROM whop_submissions WHERE id = ?1", SUBMISSION_COLS);
    conn.query_row(&sql, params![id], row_to_submission)
        .optional()
        .map_err(|e| format!("DB error: {}", e))
}

fn validate_status(status: &str) -> Result<(), String> {
    if SUBMISSION_STATUSES.contains(&status) {
        Ok(())
    } else {
        Err(format!("status must be one of {:?}", SUBMISSION_STATUSES))
    }
}

fn validate_post_url(url: &str) -> Result<(), String> {
    let u = url.trim();
    if u.starts_with("https://") || u.starts_with("http://") {
        Ok(())
    } else {
        Err("post_url must be an http(s) URL".to_string())
    }
}

pub fn create_whop_submission(conn: &Connection, submission: &WhopSubmission) -> Result<WhopSubmission, String> {
    let mut s = submission.clone();
    s.campaign_id = s.campaign_id.trim().to_string();
    s.platform = s.platform.trim().to_lowercase();
    s.post_url = s.post_url.trim().to_string();
    s.status = s.status.trim().to_lowercase();
    if s.status.is_empty() {
        s.status = default_submission_status();
    }
    if s.platform.is_empty() {
        return Err("platform is required".to_string());
    }
    validate_post_url(&s.post_url)?;
    validate_status(&s.status)?;
    let campaign = get_whop_campaign(conn, &s.campaign_id)?
        .ok_or_else(|| format!("Whop campaign '{}' not found", s.campaign_id))?;
    s.clip_id = s.clip_id.map(|c| c.trim().to_string()).filter(|c| !c.is_empty());
    if s.id.trim().is_empty() {
        s.id = format!("whops_{}", uuid::Uuid::new_v4().simple());
    }
    if parse_ts(&s.posted_at).is_none() {
        s.posted_at = Utc::now().to_rfc3339();
    }
    s.views = s.views.max(0);
    if s.estimated_payout <= 0.0 {
        s.estimated_payout = estimate_payout(s.views, campaign.cpm_rate, campaign.max_payout_per_clip).payout;
    }
    if s.status != "pending_submit" && s.submitted_at.as_deref().map(str::trim).unwrap_or("").is_empty() {
        s.submitted_at = Some(Utc::now().to_rfc3339());
    }
    conn.execute(
        "INSERT INTO whop_submissions (id, campaign_id, clip_id, platform, post_url, posted_at, submitted_at, status, views, estimated_payout, notes) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)",
        params![
            s.id,
            s.campaign_id,
            s.clip_id,
            s.platform,
            s.post_url,
            s.posted_at,
            s.submitted_at,
            s.status,
            s.views,
            s.estimated_payout,
            s.notes,
        ],
    )
    .map_err(|e| format!("DB error: {}", e))?;
    get_whop_submission(conn, &s.id)?.ok_or_else(|| "Submission vanished after insert".to_string())
}

pub fn update_whop_submission(
    conn: &Connection,
    id: &str,
    patch: &WhopSubmissionPatch,
) -> Result<WhopSubmission, String> {
    let mut s = get_whop_submission(conn, id)?.ok_or_else(|| format!("Whop submission '{}' not found", id))?;
    if let Some(status) = patch.status.as_deref().map(|v| v.trim().to_lowercase()) {
        validate_status(&status)?;
        if status != "pending_submit" && s.submitted_at.as_deref().map(str::trim).unwrap_or("").is_empty() {
            s.submitted_at = Some(Utc::now().to_rfc3339());
        }
        s.status = status;
    }
    if let Some(url) = patch.post_url.as_deref() {
        validate_post_url(url)?;
        s.post_url = url.trim().to_string();
    }
    if let Some(p) = patch.platform.as_deref().map(|v| v.trim().to_lowercase()).filter(|v| !v.is_empty()) {
        s.platform = p;
    }
    if let Some(notes) = patch.notes.as_ref() {
        s.notes = notes.clone();
    }
    if let Some(sa) = patch.submitted_at.as_ref() {
        s.submitted_at = Some(sa.clone()).filter(|v| !v.trim().is_empty());
    }
    if let Some(views) = patch.views {
        s.views = views.max(0);
        if patch.estimated_payout.is_none() {
            if let Some(c) = get_whop_campaign(conn, &s.campaign_id)? {
                s.estimated_payout = estimate_payout(s.views, c.cpm_rate, c.max_payout_per_clip).payout;
            }
        }
    }
    if let Some(p) = patch.estimated_payout {
        s.estimated_payout = round2(p.max(0.0));
    }
    conn.execute(
        "UPDATE whop_submissions SET platform = ?2, post_url = ?3, submitted_at = ?4, status = ?5, views = ?6, \
            estimated_payout = ?7, notes = ?8 WHERE id = ?1",
        params![s.id, s.platform, s.post_url, s.submitted_at, s.status, s.views, s.estimated_payout, s.notes],
    )
    .map_err(|e| format!("DB error: {}", e))?;
    Ok(s)
}

pub fn delete_whop_submission(conn: &Connection, id: &str) -> Result<bool, String> {
    conn.execute("DELETE FROM whop_submissions WHERE id = ?1", params![id])
        .map(|n| n > 0)
        .map_err(|e| format!("DB error: {}", e))
}

// ---------------------------------------------------------------------------
// Whop REST API v1 client
// ---------------------------------------------------------------------------

fn http_client() -> Result<reqwest::Client, String> {
    reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(20))
        .connect_timeout(std::time::Duration::from_secs(8))
        .build()
        .map_err(|e| format!("HTTP client error: {}", e))
}

fn clean_key(api_key: &str) -> Result<String, String> {
    let k = api_key.trim().trim_start_matches("Bearer ").trim();
    if k.is_empty() {
        Err("Whop API key is required. Add it in Settings → Integrations.".to_string())
    } else {
        Ok(k.to_string())
    }
}

fn describe_http_error(status: reqwest::StatusCode, body: &str) -> String {
    let snippet: String = body.chars().take(300).collect();
    match status.as_u16() {
        401 => "Whop API key is invalid or expired (HTTP 401).".to_string(),
        403 => format!("Whop API key lacks permission for this request (HTTP 403). {}", snippet),
        429 => "Whop API rate limit hit (HTTP 429). Try again in a minute.".to_string(),
        s if s >= 500 => format!("Whop API is having issues (HTTP {}). Try again later.", s),
        s => format!("Whop API returned HTTP {}: {}", s, snippet),
    }
}

fn describe_send_error(e: &reqwest::Error) -> String {
    if e.is_timeout() {
        "Whop API request timed out — check your internet connection.".to_string()
    } else if e.is_connect() {
        "Cannot reach api.whop.com — you appear to be offline.".to_string()
    } else {
        format!("Whop API request failed: {}", e)
    }
}

/// Verify a Whop API key. Tries `GET /me`, falling back to `GET /exports` for
/// company keys that have no user context.
pub async fn test_whop_connection(api_key: &str) -> Result<serde_json::Value, String> {
    test_whop_connection_at(WHOP_API_BASE, api_key, None).await
}

pub async fn test_whop_connection_at(
    base_url: &str,
    api_key: &str,
    account_id: Option<&str>,
) -> Result<serde_json::Value, String> {
    let key = clean_key(api_key)?;
    let client = http_client()?;
    let base = base_url.trim_end_matches('/');

    let resp = client
        .get(format!("{}/me", base))
        .bearer_auth(&key)
        .send()
        .await
        .map_err(|e| describe_send_error(&e))?;
    let status = resp.status();
    if status.is_success() {
        let body = resp.json::<serde_json::Value>().await.unwrap_or(serde_json::Value::Null);
        return Ok(serde_json::json!({ "ok": true, "endpoint": "/me", "identity": body }));
    }
    if status.as_u16() == 401 {
        let text = resp.text().await.unwrap_or_default();
        return Err(describe_http_error(status, &text));
    }

    // Company API keys may not resolve /me — probe /exports instead.
    let mut req = client.get(format!("{}/exports", base)).bearer_auth(&key);
    if let Some(acct) = account_id.map(str::trim).filter(|a| !a.is_empty()) {
        req = req.query(&[("account_id", acct)]);
    }
    let resp2 = req.send().await.map_err(|e| describe_send_error(&e))?;
    let status2 = resp2.status();
    if status2.is_success() {
        let body = resp2.json::<serde_json::Value>().await.unwrap_or(serde_json::Value::Null);
        return Ok(serde_json::json!({ "ok": true, "endpoint": "/exports", "identity": body }));
    }
    let text = resp2.text().await.unwrap_or_default();
    Err(describe_http_error(status2, &text))
}

pub fn validate_export_request(resource: &str, account_id: &str) -> Result<(), String> {
    if !SUPPORTED_EXPORT_RESOURCES.contains(&resource) {
        return Err(format!(
            "Unsupported Whop export resource '{}'. Use one of {:?}",
            resource, SUPPORTED_EXPORT_RESOURCES
        ));
    }
    if account_id.trim().is_empty() {
        return Err("Whop company/account ID (biz_...) is required for exports.".to_string());
    }
    Ok(())
}

/// Start an asynchronous Whop export (`POST /exports`) with an Idempotency-Key.
pub async fn create_whop_export(api_key: &str, resource: &str, account_id: &str) -> Result<serde_json::Value, String> {
    create_whop_export_at(WHOP_API_BASE, api_key, resource, account_id).await
}

pub async fn create_whop_export_at(
    base_url: &str,
    api_key: &str,
    resource: &str,
    account_id: &str,
) -> Result<serde_json::Value, String> {
    let key = clean_key(api_key)?;
    validate_export_request(resource, account_id)?;
    let client = http_client()?;
    let idempotency_key = format!("gamepilot-{}-{}", resource, uuid::Uuid::new_v4());
    let resp = client
        .post(format!("{}/exports", base_url.trim_end_matches('/')))
        .bearer_auth(&key)
        .header("Idempotency-Key", &idempotency_key)
        .json(&serde_json::json!({
            "resource": resource,
            "account_id": account_id.trim(),
            "send_email": false,
        }))
        .send()
        .await
        .map_err(|e| describe_send_error(&e))?;
    let status = resp.status();
    if !status.is_success() {
        let text = resp.text().await.unwrap_or_default();
        return Err(describe_http_error(status, &text));
    }
    resp.json::<serde_json::Value>()
        .await
        .map_err(|e| format!("Failed to parse Whop export response: {}", e))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::db::Database;

    fn sample_campaign() -> WhopCampaign {
        serde_json::from_value(serde_json::json!({
            "brand_name": "Riot Games",
            "campaign_name": "Worlds Hype Clips",
            "cpm_rate": 2.5,
            "budget_total": 10000.0,
            "budget_remaining": 8000.0,
            "max_payout_per_clip": 200.0,
            "required_hashtags": "#LeagueOfLegends, worlds",
            "required_tag": "@riotgames",
        }))
        .unwrap()
    }

    #[test]
    fn campaign_deserializes_with_defaults_and_flexible_lists() {
        let c = sample_campaign();
        assert_eq!(c.currency, "USD");
        assert_eq!(c.min_duration_s, 15);
        assert_eq!(c.max_duration_s, 60);
        assert_eq!(c.submission_window_min, 30);
        assert!(c.require_transformative);
        assert_eq!(c.status, "active");
        assert_eq!(c.platforms, default_platforms());
        assert_eq!(c.required_hashtags, vec!["#LeagueOfLegends", "worlds"]);

        let arr: WhopCampaign = serde_json::from_value(serde_json::json!({
            "brand_name": "B", "campaign_name": "C", "cpm_rate": 1,
            "required_hashtags": ["#a", "#b"], "platforms": ["tiktok"], "require_transformative": 0
        }))
        .unwrap();
        assert_eq!(arr.required_hashtags, vec!["#a", "#b"]);
        assert_eq!(arr.platforms, vec!["tiktok"]);
        assert!(!arr.require_transformative);

        // JS invoke payloads explicitly send null for optional fields (e.g. id: null, posted_at: null).
        let js_camp: WhopCampaign = serde_json::from_value(serde_json::json!({
            "id": null,
            "brand_name": "Rift Legends",
            "campaign_name": "Pentakill Clip Rewards",
            "cpm_rate": 2.5,
            "currency": null,
            "budget_total": null,
            "budget_remaining": 4200,
            "max_payout_per_clip": null,
            "platforms": null,
            "required_hashtags": null,
            "required_tag": null,
            "min_duration_s": null,
            "max_duration_s": null,
            "submission_window_min": null,
            "require_transformative": null,
            "status": null,
            "whop_url": null,
            "created_at": null,
        }))
        .unwrap();
        assert_eq!(js_camp.id, "");
        assert_eq!(js_camp.currency, "USD");
        assert_eq!(js_camp.max_payout_per_clip, 500.0);
        assert_eq!(js_camp.status, "active");

        let js_sub: WhopSubmission = serde_json::from_value(serde_json::json!({
            "id": null,
            "campaign_id": "camp_1",
            "clip_id": null,
            "platform": "tiktok",
            "post_url": "https://www.tiktok.com/@me/video/99",
            "posted_at": null,
            "submitted_at": null,
            "status": null,
            "views": null,
            "estimated_payout": null,
            "notes": null,
        }))
        .unwrap();
        assert_eq!(js_sub.id, "");
        assert_eq!(js_sub.status, "pending_submit");
        assert_eq!(js_sub.posted_at, "");
    }

    #[test]
    fn campaign_crud_roundtrip() {
        let db = Database::open_in_memory().unwrap();
        let conn = db.conn().unwrap();
        assert!(list_whop_campaigns(&conn).unwrap().is_empty());

        let saved = upsert_whop_campaign(&conn, &sample_campaign()).unwrap();
        assert!(saved.id.starts_with("whopc_"));
        assert!(!saved.created_at.is_empty());
        assert_eq!(saved.required_hashtags, vec!["#leagueoflegends", "#worlds"]);
        assert_eq!(saved.platforms.len(), 3);

        let mut edited = saved.clone();
        edited.cpm_rate = 3.0;
        edited.status = "paused".to_string();
        edited.created_at = String::new(); // must preserve original
        let updated = upsert_whop_campaign(&conn, &edited).unwrap();
        assert_eq!(updated.cpm_rate, 3.0);
        assert_eq!(updated.status, "paused");
        assert_eq!(updated.created_at, saved.created_at);

        let all = list_whop_campaigns(&conn).unwrap();
        assert_eq!(all.len(), 1);
        assert_eq!(all[0], updated);

        assert!(delete_whop_campaign(&conn, &saved.id).unwrap());
        assert!(!delete_whop_campaign(&conn, &saved.id).unwrap());
        assert!(list_whop_campaigns(&conn).unwrap().is_empty());
    }

    #[test]
    fn campaign_validation_rejects_bad_input() {
        let db = Database::open_in_memory().unwrap();
        let conn = db.conn().unwrap();
        let mut c = sample_campaign();
        c.brand_name = "  ".into();
        assert!(upsert_whop_campaign(&conn, &c).is_err());
        let mut c = sample_campaign();
        c.cpm_rate = -1.0;
        assert!(upsert_whop_campaign(&conn, &c).is_err());
        let mut c = sample_campaign();
        c.min_duration_s = 90;
        assert!(upsert_whop_campaign(&conn, &c).is_err());
        let mut c = sample_campaign();
        c.status = "bogus".into();
        assert!(upsert_whop_campaign(&conn, &c).is_err());
    }

    #[test]
    fn submission_crud_roundtrip_and_payout() {
        let db = Database::open_in_memory().unwrap();
        let conn = db.conn().unwrap();
        let camp = upsert_whop_campaign(&conn, &sample_campaign()).unwrap();

        let sub: WhopSubmission = serde_json::from_value(serde_json::json!({
            "campaign_id": camp.id,
            "clip_id": "clip-1",
            "platform": "TikTok",
            "posted_url": "https://www.tiktok.com/@me/video/1",
            "views": 40000
        }))
        .unwrap();
        let created = create_whop_submission(&conn, &sub).unwrap();
        assert!(created.id.starts_with("whops_"));
        assert_eq!(created.platform, "tiktok");
        assert_eq!(created.status, "pending_submit");
        assert_eq!(created.estimated_payout, 100.0); // 40k views * $2.5 CPM
        assert!(created.submitted_at.is_none());
        assert!(parse_timestamp(&created.posted_at).is_some());

        // views update recomputes payout and caps at max_payout_per_clip
        let upd = update_whop_submission(
            &conn,
            &created.id,
            &WhopSubmissionPatch { status: Some("submitted".into()), views: Some(1_000_000), ..Default::default() },
        )
        .unwrap();
        assert_eq!(upd.status, "submitted");
        assert_eq!(upd.views, 1_000_000);
        assert_eq!(upd.estimated_payout, 200.0);
        assert!(upd.submitted_at.is_some());

        let bad = update_whop_submission(
            &conn,
            &created.id,
            &WhopSubmissionPatch { status: Some("nope".into()), ..Default::default() },
        );
        assert!(bad.is_err());

        assert_eq!(list_whop_submissions(&conn, Some(&camp.id)).unwrap().len(), 1);
        assert_eq!(list_whop_submissions(&conn, None).unwrap().len(), 1);
        assert_eq!(list_whop_submissions(&conn, Some("other")).unwrap().len(), 0);

        assert!(delete_whop_submission(&conn, &created.id).unwrap());
        assert!(list_whop_submissions(&conn, None).unwrap().is_empty());

        // cascade delete with campaign
        create_whop_submission(&conn, &sub).unwrap();
        delete_whop_campaign(&conn, &camp.id).unwrap();
        assert!(list_whop_submissions(&conn, None).unwrap().is_empty());
    }

    #[test]
    fn submission_requires_known_campaign_and_valid_url() {
        let db = Database::open_in_memory().unwrap();
        let conn = db.conn().unwrap();
        let camp = upsert_whop_campaign(&conn, &sample_campaign()).unwrap();
        let mut sub = WhopSubmission {
            id: String::new(),
            campaign_id: "missing".into(),
            clip_id: None,
            platform: "tiktok".into(),
            post_url: "https://tiktok.com/x".into(),
            posted_at: String::new(),
            submitted_at: None,
            status: "pending_submit".into(),
            views: 0,
            estimated_payout: 0.0,
            notes: String::new(),
        };
        assert!(create_whop_submission(&conn, &sub).unwrap_err().contains("not found"));
        sub.campaign_id = camp.id.clone();
        sub.post_url = "not a url".into();
        assert!(create_whop_submission(&conn, &sub).is_err());
    }

    #[test]
    fn payout_calculation_caps_and_rounds() {
        let e = estimate_payout(10_000, 2.5, 500.0);
        assert_eq!((e.gross_payout, e.payout, e.capped), (25.0, 25.0, false));
        let e = estimate_payout(1_000_000, 2.5, 500.0);
        assert_eq!((e.gross_payout, e.payout, e.capped), (2500.0, 500.0, true));
        let e = estimate_payout(1_000_000, 2.5, 0.0); // no cap
        assert_eq!((e.payout, e.capped), (2500.0, false));
        let e = estimate_payout(-5, 2.5, 500.0);
        assert_eq!(e.payout, 0.0);
        let e = estimate_payout(12_345, 1.11, 500.0);
        assert_eq!(e.payout, 13.70);
    }

    #[test]
    fn compliance_passes_for_good_clip() {
        let mut c = sample_campaign();
        c.id = "camp".into();
        let now = Utc::now();
        let ctx = WhopComplianceContext {
            caption_text: Some("Insane baron steal! #LeagueOfLegends #Worlds @RiotGames"),
            posted_at: Some(now - chrono::Duration::minutes(10)),
            now: Some(now),
        };
        let r = validate_clip_for_whop_campaign_with(32.0, true, true, true, &c, &ctx);
        assert!(r.eligible, "{:?}", r.checks);
        assert!(r.passed);
        assert_eq!(r.score, 100);
        assert!(r.missing_hashtags.is_empty());
        assert_eq!(r.deadline_seconds_remaining, Some(20 * 60));
        assert!(!r.deadline_expired);
        assert!(r.submission_deadline.is_some());
        let payouts: Vec<f64> = r.payout_estimates.iter().map(|p| p.payout).collect();
        assert_eq!(payouts, vec![25.0, 200.0, 200.0]);
        assert!(r.payout_estimates[2].capped);
    }

    #[test]
    fn compliance_flags_every_failure() {
        let c = sample_campaign();
        let now = Utc::now();
        let ctx = WhopComplianceContext {
            caption_text: Some("no tags here #worlds"),
            posted_at: Some(now - chrono::Duration::minutes(45)),
            now: Some(now),
        };
        let r = validate_clip_for_whop_campaign_with(8.0, false, false, false, &c, &ctx);
        assert!(!r.eligible);
        let failed: Vec<&str> = r.checks.iter().filter(|c| !c.passed).map(|c| c.key.as_str()).collect();
        for key in ["duration", "vertical_9x16", "transformative", "hashtags", "required_tag", "submission_window"] {
            assert!(failed.contains(&key), "expected {} to fail: {:?}", key, failed);
        }
        assert_eq!(r.missing_hashtags, vec!["#leagueoflegends"]);
        assert!(r.deadline_expired);
        assert_eq!(r.deadline_seconds_remaining, Some(-15 * 60));
        assert!(r.score < 50);
    }

    #[test]
    fn compliance_warnings_do_not_block() {
        let c = sample_campaign();
        // No caption context: hashtag/tag become reminders; only captions present -> warning
        let r = validate_clip_for_whop_campaign(45.0, true, false, true, &c);
        assert!(r.eligible, "{:?}", r.checks);
        let t = r.checks.iter().find(|c| c.key == "transformative").unwrap();
        assert_eq!(t.severity, "warning");
        assert!(t.passed);
        assert_eq!(r.missing_hashtags.len(), 2);
        assert!(r.deadline_seconds_remaining.is_none());

        let mut too_long = c.clone();
        too_long.max_duration_s = 30;
        let r = validate_clip_for_whop_campaign(45.0, true, true, true, &too_long);
        assert!(!r.eligible);
        assert!(r.checks.iter().any(|c| c.key == "duration" && c.detail.contains("trim 15.0s")));

        let mut exhausted = c.clone();
        exhausted.budget_remaining = 0.0;
        assert!(!validate_clip_for_whop_campaign(30.0, true, true, true, &exhausted).eligible);

        let mut paused = c;
        paused.status = "paused".into();
        assert!(!validate_clip_for_whop_campaign(30.0, true, true, true, &paused).eligible);
    }

    #[test]
    fn export_request_validation() {
        assert!(validate_export_request("bounties", "biz_123").is_ok());
        assert!(validate_export_request("financial-activity", "biz_123").is_ok());
        assert!(validate_export_request("members", "biz_123").is_err());
        assert!(validate_export_request("payouts", "  ").is_err());
    }

    #[tokio::test]
    async fn api_client_reports_clean_errors_offline() {
        let err = test_whop_connection("   ").await.unwrap_err();
        assert!(err.contains("API key is required"));
        let err = create_whop_export("key", "members", "biz_1").await.unwrap_err();
        assert!(err.contains("Unsupported"));
        // Unroutable local port -> connect error, never a panic.
        let err = test_whop_connection_at("http://127.0.0.1:9", "key", None).await.unwrap_err();
        assert!(err.contains("offline") || err.contains("failed") || err.contains("timed out"), "{}", err);
    }

    #[test]
    fn schema_migration_is_idempotent() {
        let db = Database::open_in_memory().unwrap();
        let conn = db.conn().unwrap();
        conn.execute_batch(crate::db::schema::MIGRATIONS).unwrap();
        let n: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name IN ('whop_campaigns','whop_submissions')",
                [],
                |r| r.get(0),
            )
            .unwrap();
        assert_eq!(n, 2);
    }
}
