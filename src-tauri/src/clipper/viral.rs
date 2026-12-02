use crate::db::Database;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;

const MAX_AUDIENCE_FOLLOWERS: u64 = 5_000_000;
const CACHE_TTL_DAYS: i64 = 7;

fn default_montage_cut_len_s() -> f64 {
    3.5
}

fn default_montage_bpm_range() -> String {
    "120-140 BPM".to_string()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ViralBenchmark {
    pub game_id: String,
    pub source: String,
    pub median_duration_s: f64,
    pub top_hooks: Vec<String>,
    pub hashtags: Vec<String>,
    pub trending_topics: Vec<String>,
    pub sample_count: usize,
    pub fetched_at: String,
    #[serde(default = "default_montage_cut_len_s")]
    pub montage_cut_len_s: f64,
    #[serde(default = "default_montage_bpm_range")]
    pub montage_bpm_range: String,
    #[serde(default)]
    pub montage_patterns: Vec<String>,
}

fn normalize_game_key(game_id: &str) -> String {
    let low = game_id.trim().to_lowercase();
    match low.as_str() {
        "league-of-legends" | "leagueoflegends" | "lol" => "league".to_string(),
        "teamfighttactics" | "teamfight-tactics" => "tft".to_string(),
        "counter-strike-2" | "csgo" => "cs2".to_string(),
        "escape-from-tarkov" => "tarkov".to_string(),
        "arcraiders" => "arc-raiders".to_string(),
        other => other.to_string(),
    }
}

pub fn subreddit_for_game(game_id: &str) -> &'static str {
    match normalize_game_key(game_id).as_str() {
        "league" => "leagueoflegends",
        "pubg" => "PUBATTLEGROUNDS",
        "tft" => "TeamfightTactics",
        "tarkov" => "EscapefromTarkov",
        "cs2" => "GlobalOffensive",
        "valorant" => "VALORANT",
        "minecraft" => "Minecraft",
        "arc-raiders" => "ArcRaiders",
        "apex" => "apexlegends",
        "fortnite" => "FortNiteBR",
        "overwatch" => "Overwatch",
        "poe" => "pathofexile",
        "cod" => "CODWarzone",
        "rocket-league" => "RocketLeague",
        "runescape" => "2007scape",
        _ => "gaming",
    }
}

pub fn builtin_viral_benchmark(game_id: &str) -> ViralBenchmark {
    let key = normalize_game_key(game_id);
    let now = chrono::Utc::now().to_rfc3339();
    match key.as_str() {
        "league" => ViralBenchmark {
            game_id: key,
            source: "builtin".into(),
            median_duration_s: 22.0,
            top_hooks: vec![
                "Watch the minimap before the flash".into(),
                "1 HP outplay that broke their ankles".into(),
                "When the jungle steals Baron blind".into(),
            ],
            hashtags: vec![
                "#leagueoflegends".into(),
                "#lolclips".into(),
                "#pentakill".into(),
                "#outplay".into(),
                "#gamingclips".into(),
            ],
            trending_topics: vec![
                "1v3 mechanical outplays".into(),
                "Blind Baron / Elder steals".into(),
                "Chaotic Discord voice comms".into(),
            ],
            sample_count: 10,
            fetched_at: now,
            montage_cut_len_s: 3.2,
            montage_bpm_range: "128-145 BPM".into(),
            montage_patterns: vec![
                "Sync kill impact to bass drop".into(),
                "0.5s pre-kill anticipation ramp".into(),
                "Cut on beat every 2-4 bars".into(),
                "Flash/ult combo hard-cut into pentakill payoff".into(),
            ],
        },
        "pubg" => ViralBenchmark {
            game_id: key,
            source: "builtin".into(),
            median_duration_s: 24.0,
            top_hooks: vec![
                "No way that Kar98 shot connected".into(),
                "Final circle 1v4 clutch for the Chicken Dinner".into(),
                "Vehicle physics just ruined our whole squad".into(),
            ],
            hashtags: vec![
                "#pubg".into(),
                "#pubgclips".into(),
                "#chickendinner".into(),
                "#sniper".into(),
                "#gaming".into(),
            ],
            trending_topics: vec![
                "Long-range moving vehicle snipes".into(),
                "Final circle 1v3/1v4 clutches".into(),
                "Pan kills & chaotic car flips".into(),
            ],
            sample_count: 10,
            fetched_at: now,
            montage_cut_len_s: 3.8,
            montage_bpm_range: "120-138 BPM".into(),
            montage_patterns: vec![
                "Sync bolt-action shot & headshot knock to bass drop".into(),
                "0.6s scope-in anticipation ramp".into(),
                "Cut on beat between squad wipes and vehicle flips".into(),
            ],
        },
        "tft" => ViralBenchmark {
            game_id: key,
            source: "builtin".into(),
            median_duration_s: 26.0,
            top_hooks: vec![
                "1 HP rolldown hit the 3-star 5-cost".into(),
                "Biggest cashout of the entire set".into(),
                "Last-second board pivot stole first place".into(),
            ],
            hashtags: vec![
                "#tft".into(),
                "#teamfighttactics".into(),
                "#tftclips".into(),
                "#highroll".into(),
                "#riotgames".into(),
            ],
            trending_topics: vec![
                "3-star 5-cost boards".into(),
                "1 HP comeback cashouts".into(),
                "Prismatic trait highrolls".into(),
            ],
            sample_count: 10,
            fetched_at: now,
            montage_cut_len_s: 4.0,
            montage_bpm_range: "110-128 BPM".into(),
            montage_patterns: vec![
                "Sync 3-star 5-cost star-up flash to beat drop".into(),
                "Quick-cut rolldown shop hits on every bar".into(),
                "Hold 2s on board-wipe cast payoff".into(),
            ],
        },
        "tarkov" => ViralBenchmark {
            game_id: key,
            source: "builtin".into(),
            median_duration_s: 28.0,
            top_hooks: vec![
                "One-tapped a fully geared Chad with a pistol".into(),
                "Extraction camper got instant karma".into(),
                "Million-rouble raid survived with 2 seconds left".into(),
            ],
            hashtags: vec![
                "#escapefromtarkov".into(),
                "#tarkov".into(),
                "#eft".into(),
                "#tarkovclips".into(),
                "#fps".into(),
            ],
            trending_topics: vec![
                "Zero-to-hero head-eyes taps".into(),
                "Extract camper karma".into(),
                "High-value loot panic extracts".into(),
            ],
            sample_count: 10,
            fetched_at: now,
            montage_cut_len_s: 3.6,
            montage_bpm_range: "118-135 BPM".into(),
            montage_patterns: vec![
                "Sync head-eyes one-tap to heavy percussion hit".into(),
                "0.5s ADS/peek anticipation before drop".into(),
                "Cut on beat into loot-check or extract flex".into(),
            ],
        },
        "cs2" => ViralBenchmark {
            game_id: key,
            source: "builtin".into(),
            median_duration_s: 19.0,
            top_hooks: vec![
                "Cleanest 1v4 Deagle ace you will see today".into(),
                "Zero hesitation flick through smoke".into(),
                "Ninja defuse right in front of the whole team".into(),
            ],
            hashtags: vec![
                "#cs2".into(),
                "#counterstrike2".into(),
                "#cs2clips".into(),
                "#ace".into(),
                "#clutch".into(),
            ],
            trending_topics: vec![
                "One-tap Deagle / AWP flicks".into(),
                "1v4 bomb site clutches".into(),
                "Ninja defuses & funny comms".into(),
            ],
            sample_count: 10,
            fetched_at: now,
            montage_cut_len_s: 2.8,
            montage_bpm_range: "128-150 BPM".into(),
            montage_patterns: vec![
                "Sync Deagle/AWP one-tap impact to bass drop".into(),
                "0.4s flick anticipation ramp".into(),
                "Cut on beat every 2 bars across multi-kill chains".into(),
            ],
        },
        "valorant" => ViralBenchmark {
            game_id: key,
            source: "builtin".into(),
            median_duration_s: 20.0,
            top_hooks: vec![
                "1v5 clutch with 0.04 seconds left on spike".into(),
                "Wait until you hear team voice chat after this flick".into(),
                "Lineup won the round after I died".into(),
            ],
            hashtags: vec![
                "#valorant".into(),
                "#valorantclips".into(),
                "#valorantclutch".into(),
                "#ace".into(),
                "#gaming".into(),
            ],
            trending_topics: vec![
                "Crisp Sheriff / Vandal aces".into(),
                "0.0x second spike defuses".into(),
                "Funny lobby voice reactions".into(),
            ],
            sample_count: 10,
            fetched_at: now,
            montage_cut_len_s: 2.8,
            montage_bpm_range: "128-150 BPM".into(),
            montage_patterns: vec![
                "Sync kill banner sound & finisher to bass drop".into(),
                "0.4s pre-flick velocity ramp".into(),
                "Cut on beat every 2-4 bars with agent ult transitions".into(),
            ],
        },
        "minecraft" => ViralBenchmark {
            game_id: key,
            source: "builtin".into(),
            median_duration_s: 25.0,
            top_hooks: vec![
                "Never dig straight down in Hardcore".into(),
                "MLG water bucket clutch from build limit".into(),
                "Our SMP trap worked way too well".into(),
            ],
            hashtags: vec![
                "#minecraft".into(),
                "#minecraftclips".into(),
                "#hardcoreminecraft".into(),
                "#gaming".into(),
                "#smp".into(),
            ],
            trending_topics: vec![
                "Hardcore near-death clutches".into(),
                "SMP pranks & traps".into(),
                "Unexpected Creeper / lava fails".into(),
            ],
            sample_count: 10,
            fetched_at: now,
            montage_cut_len_s: 3.4,
            montage_bpm_range: "120-140 BPM".into(),
            montage_patterns: vec![
                "Sync MLG water bucket / clutch landing to beat drop".into(),
                "Quick-cut PvP combos on every 2 bars".into(),
                "Hold brief reaction beat after trap payoff".into(),
            ],
        },
        "arc-raiders" => ViralBenchmark {
            game_id: key,
            source: "builtin".into(),
            median_duration_s: 25.0,
            top_hooks: vec![
                "Last-second extraction under heavy ARC fire".into(),
                "Squad ambush turned into a clean wipe".into(),
                "Barely escaped with full raid loot".into(),
            ],
            hashtags: vec![
                "#arcraiders".into(),
                "#arcraidersclips".into(),
                "#extractionshooter".into(),
                "#gamingclips".into(),
            ],
            trending_topics: vec![
                "Clutch evac fights".into(),
                "ARC boss takedowns".into(),
                "Chaotic squad voice comms".into(),
            ],
            sample_count: 10,
            fetched_at: now,
            montage_cut_len_s: 3.5,
            montage_bpm_range: "124-142 BPM".into(),
            montage_patterns: vec![
                "Sync ARC boss break & squad wipe to synth drop".into(),
                "0.5s pre-breach anticipation ramp".into(),
                "Cut on beat between extraction firefights".into(),
            ],
        },
        _ => ViralBenchmark {
            game_id: if key.is_empty() { "generic".into() } else { key.clone() },
            source: "builtin".into(),
            median_duration_s: 23.0,
            top_hooks: vec![
                "Wait for the payoff at the end".into(),
                "How did we actually survive this".into(),
                "Instant karma in 3 seconds flat".into(),
            ],
            hashtags: vec![
                format!("#{}", key.replace('-', "")),
                "#gamingclips".into(),
                "#gaming".into(),
                "#clutch".into(),
                "#funnygaming".into(),
            ]
            .into_iter()
            .filter(|h| h.len() > 1)
            .collect(),
            trending_topics: vec![
                "High-skill clutch moments".into(),
                "Instant karma fails".into(),
                "Hilarious Discord comms".into(),
            ],
            sample_count: 10,
            fetched_at: now,
            montage_cut_len_s: 3.5,
            montage_bpm_range: "120-140 BPM".into(),
            montage_patterns: vec![
                "Sync kill impact to bass drop".into(),
                "0.5s pre-kill anticipation ramp".into(),
                "Cut on beat every 2-4 bars".into(),
            ],
        },
    }
}

fn compute_median(values: &mut [f64]) -> f64 {
    if values.is_empty() {
        return 22.0;
    }
    values.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let mid = values.len() / 2;
    if values.len() % 2 == 1 {
        values[mid]
    } else {
        (values[mid - 1] + values[mid]) / 2.0
    }
}

/// Pure parser for Reddit's public JSON listing (`https://www.reddit.com/r/<sub>/top.json`).
pub fn parse_reddit_listing(
    game_id: &str,
    subreddit: &str,
    json: &serde_json::Value,
) -> Result<ViralBenchmark, String> {
    let children = json
        .get("data")
        .and_then(|d| d.get("children"))
        .and_then(|c| c.as_array())
        .ok_or_else(|| "Reddit JSON missing data.children".to_string())?;

    if children.is_empty() {
        return Err("Reddit listing returned zero posts".to_string());
    }

    let mut posts: Vec<(i64, String, Option<f64>, Option<String>)> = Vec::new();
    let mut durations: Vec<f64> = Vec::new();
    let mut flair_counts: HashMap<String, usize> = HashMap::new();

    for child in children {
        let Some(data) = child.get("data") else {
            continue;
        };
        let title = data
            .get("title")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim()
            .to_string();
        if title.is_empty() {
            continue;
        }
        let score = data.get("score").and_then(|v| v.as_i64()).unwrap_or(0);
        let comments = data.get("num_comments").and_then(|v| v.as_i64()).unwrap_or(0);
        let engagement = score + comments * 3;
        let flair = data
            .get("link_flair_text")
            .and_then(|v| v.as_str())
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty());

        if let Some(ref f) = flair {
            *flair_counts.entry(f.clone()).or_insert(0) += 1;
        }

        let dur = data
            .get("media")
            .and_then(|m| m.get("reddit_video"))
            .and_then(|rv| rv.get("duration"))
            .and_then(|d| d.as_f64())
            .or_else(|| {
                data.get("secure_media")
                    .and_then(|m| m.get("reddit_video"))
                    .and_then(|rv| rv.get("duration"))
                    .and_then(|d| d.as_f64())
            });
        if let Some(d) = dur {
            if (4.0..=90.0).contains(&d) {
                durations.push(d);
            }
        }
        posts.push((engagement, title, dur, flair));
    }

    if posts.is_empty() {
        return Err("No valid posts in Reddit listing".to_string());
    }

    posts.sort_by(|a, b| b.0.cmp(&a.0));

    let top_hooks: Vec<String> = posts
        .iter()
        .take(5)
        .map(|(_, t, _, _)| t.chars().take(100).collect())
        .collect();

    let mut trending_topics: Vec<String> = flair_counts
        .into_iter()
        .collect::<Vec<_>>()
        .into_iter()
        .map(|(k, _)| k)
        .take(4)
        .collect();
    if trending_topics.len() < 3 {
        for (_, t, _, _) in posts.iter().take(4) {
            let short: String = t.chars().take(60).collect();
            if !trending_topics.contains(&short) {
                trending_topics.push(short);
            }
        }
    }

    let builtin = builtin_viral_benchmark(game_id);
    let mut hashtags = builtin.hashtags;
    let sub_tag = format!("#{}", subreddit.to_lowercase());
    if !hashtags.contains(&sub_tag) {
        hashtags.insert(0, sub_tag);
    }
    hashtags.truncate(8);

    let median_duration_s = if durations.is_empty() {
        builtin.median_duration_s
    } else {
        (compute_median(&mut durations) * 10.0).round() / 10.0
    };

    let mut montage_patterns = builtin.montage_patterns;
    let mut extracted_edits = 0usize;
    for (_, title, _, flair) in &posts {
        if extracted_edits >= 2 {
            break;
        }
        let title_low = title.to_lowercase();
        let flair_low = flair.as_deref().unwrap_or("").to_lowercase();
        let is_montage_post = [
            "montage",
            "fragmovie",
            "edit",
            "compilation",
            "beat sync",
            "synced",
        ]
        .iter()
        .any(|kw| title_low.contains(kw) || flair_low.contains(kw));
        if is_montage_post {
            let short: String = title.chars().take(72).collect();
            let note = format!("Trending edit: {}", short);
            if !montage_patterns.contains(&note) {
                montage_patterns.push(note);
                extracted_edits += 1;
            }
        }
    }

    Ok(ViralBenchmark {
        game_id: normalize_game_key(game_id),
        source: format!("reddit:r/{}", subreddit),
        median_duration_s,
        top_hooks,
        hashtags,
        trending_topics,
        sample_count: posts.len(),
        fetched_at: chrono::Utc::now().to_rfc3339(),
        montage_cut_len_s: builtin.montage_cut_len_s,
        montage_bpm_range: builtin.montage_bpm_range,
        montage_patterns,
    })
}

/// Zero-key public Reddit community pulse (`r/<subreddit>/top.json?t=week&limit=15`).
pub async fn fetch_reddit_viral_pulse(game_id: &str) -> Result<ViralBenchmark, String> {
    let subreddit = subreddit_for_game(game_id);
    let url = format!(
        "https://www.reddit.com/r/{}/top.json?t=week&limit=15",
        subreddit
    );
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(10))
        .user_agent("GamePilot/3.5.0 (local clip studio; read-only)")
        .build()
        .map_err(|e| e.to_string())?;

    let resp = client
        .get(&url)
        .send()
        .await
        .map_err(|e| format!("Reddit pulse request failed: {}", e))?;

    if !resp.status().is_success() {
        return Err(format!("Reddit returned HTTP {}", resp.status()));
    }

    let json: serde_json::Value = resp
        .json()
        .await
        .map_err(|e| format!("Invalid Reddit JSON: {}", e))?;

    parse_reddit_listing(game_id, subreddit, &json)
}

/// Pure parser for ScrapeBadger v1 TikTok video search / hashtag responses.
/// Applies audience-tier filtering (excludes mega-celebrity accounts > 5M followers)
/// so calibration reflects repeatable mid-size breakout clips.
pub fn parse_scrapebadger_videos(
    game_id: &str,
    json: &serde_json::Value,
) -> Result<ViralBenchmark, String> {
    let items = json
        .get("data")
        .and_then(|v| v.as_array())
        .or_else(|| json.get("videos").and_then(|v| v.as_array()))
        .or_else(|| json.get("items").and_then(|v| v.as_array()))
        .or_else(|| json.as_array())
        .ok_or_else(|| "ScrapeBadger response missing videos array".to_string())?;

    let mut scored: Vec<(f64, String, f64, Vec<String>)> = Vec::new();
    let mut all_durations: Vec<f64> = Vec::new();
    let mut tag_freq: HashMap<String, usize> = HashMap::new();

    for item in items {
        let followers = item
            .get("author")
            .and_then(|a| {
                a.get("follower_count")
                    .or_else(|| a.get("followerCount"))
                    .or_else(|| a.get("followers"))
            })
            .or_else(|| item.get("authorStats").and_then(|s| s.get("followerCount")))
            .or_else(|| item.get("follower_count"))
            .and_then(|v| v.as_u64())
            .unwrap_or(0);

        // Audience-tier filter: exclude mega-celebrity outliers (>5M followers)
        if followers > MAX_AUDIENCE_FOLLOWERS {
            continue;
        }

        let views = item
            .get("stats")
            .and_then(|s| s.get("playCount").or_else(|| s.get("views")))
            .or_else(|| item.get("play_count"))
            .or_else(|| item.get("views"))
            .and_then(|v| v.as_u64())
            .unwrap_or(1)
            .max(1);
        let shares = item
            .get("stats")
            .and_then(|s| s.get("shareCount").or_else(|| s.get("shares")))
            .or_else(|| item.get("share_count"))
            .or_else(|| item.get("shares"))
            .and_then(|v| v.as_u64())
            .unwrap_or(0);
        let comments = item
            .get("stats")
            .and_then(|s| s.get("commentCount").or_else(|| s.get("comments")))
            .or_else(|| item.get("comment_count"))
            .or_else(|| item.get("comments"))
            .and_then(|v| v.as_u64())
            .unwrap_or(0);

        let ratio = ((shares * 2 + comments) as f64) / (views as f64);

        let duration = item
            .get("video")
            .and_then(|v| v.get("duration"))
            .or_else(|| item.get("duration"))
            .or_else(|| item.get("duration_s"))
            .and_then(|v| v.as_f64())
            .unwrap_or(22.0);
        if (3.0..=120.0).contains(&duration) {
            all_durations.push(duration);
        }

        let desc = item
            .get("desc")
            .or_else(|| item.get("description"))
            .or_else(|| item.get("title"))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim()
            .to_string();

        let mut tags: Vec<String> = Vec::new();
        for word in desc.split_whitespace() {
            if word.starts_with('#') && word.len() > 1 {
                let clean: String = word
                    .chars()
                    .filter(|c| *c == '#' || c.is_ascii_alphanumeric() || *c == '_')
                    .collect::<String>()
                    .to_lowercase();
                if clean.len() > 2 {
                    *tag_freq.entry(clean.clone()).or_insert(0) += 1;
                    tags.push(clean);
                }
            }
        }
        if let Some(ht_arr) = item.get("hashtags").and_then(|v| v.as_array()) {
            for ht in ht_arr {
                let raw = ht
                    .as_str()
                    .or_else(|| ht.get("name").and_then(|v| v.as_str()))
                    .unwrap_or("");
                if !raw.is_empty() {
                    let clean = format!("#{}", raw.trim_start_matches('#').to_lowercase());
                    *tag_freq.entry(clean.clone()).or_insert(0) += 1;
                    tags.push(clean);
                }
            }
        }

        // Strip trailing hashtags for clean hook text
        let hook: String = desc
            .split('#')
            .next()
            .unwrap_or(&desc)
            .trim()
            .chars()
            .take(100)
            .collect();

        scored.push((ratio, hook, duration, tags));
    }

    if scored.is_empty() {
        return Err("No qualifying mid-tier videos found after audience filtering".to_string());
    }

    scored.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));

    let top_hooks: Vec<String> = scored
        .iter()
        .filter(|(_, h, _, _)| !h.is_empty())
        .take(5)
        .map(|(_, h, _, _)| h.clone())
        .collect();

    let mut ranked_tags: Vec<(String, usize)> = tag_freq.into_iter().collect();
    ranked_tags.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    let hashtags: Vec<String> = ranked_tags.into_iter().take(8).map(|(k, _)| k).collect();

    let median_duration_s = (compute_median(&mut all_durations) * 10.0).round() / 10.0;
    let trending_topics: Vec<String> = hashtags
        .iter()
        .take(4)
        .map(|h| h.trim_start_matches('#').to_string())
        .collect();

    let builtin = builtin_viral_benchmark(game_id);
    Ok(ViralBenchmark {
        game_id: normalize_game_key(game_id),
        source: "scrapebadger".into(),
        median_duration_s,
        top_hooks: if top_hooks.is_empty() {
            builtin.top_hooks
        } else {
            top_hooks
        },
        hashtags: if hashtags.is_empty() {
            builtin.hashtags
        } else {
            hashtags
        },
        trending_topics,
        sample_count: scored.len(),
        fetched_at: chrono::Utc::now().to_rfc3339(),
        montage_cut_len_s: builtin.montage_cut_len_s,
        montage_bpm_range: builtin.montage_bpm_range,
        montage_patterns: builtin.montage_patterns,
    })
}

pub async fn fetch_scrapebadger_viral_benchmark(
    game_id: &str,
    api_key: &str,
    base_url_override: Option<&str>,
) -> Result<ViralBenchmark, String> {
    if api_key.trim().is_empty() {
        return Err("ScrapeBadger API key is empty".to_string());
    }
    let base = base_url_override
        .map(|s| s.trim().trim_end_matches('/'))
        .filter(|s| !s.is_empty())
        .unwrap_or("https://scrapebadger.com");

    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(12))
        .build()
        .map_err(|e| e.to_string())?;

    let query = format!("{} clips", game_id.replace('-', " "));
    let search_url = format!("{}/v1/tiktok/search/videos", base);
    let primary = client
        .get(&search_url)
        .header("x-api-key", api_key.trim())
        .query(&[("q", query.as_str()), ("region", "US")])
        .send()
        .await;

    if let Ok(resp) = primary {
        if resp.status().is_success() {
            if let Ok(val) = resp.json::<serde_json::Value>().await {
                if let Ok(bm) = parse_scrapebadger_videos(game_id, &val) {
                    return Ok(bm);
                }
            }
        }
    }

    // Fallback: hashtag videos endpoint
    let tag = normalize_game_key(game_id).replace('-', "");
    let tag_url = format!(
        "{}/v1/tiktok/hashtags/{}/videos",
        base,
        urlencoding::encode(&tag)
    );
    let fallback = client
        .get(&tag_url)
        .header("x-api-key", api_key.trim())
        .send()
        .await
        .map_err(|e| format!("ScrapeBadger error: {}", e))?;

    if !fallback.status().is_success() {
        return Err(format!("ScrapeBadger returned HTTP {}", fallback.status()));
    }
    let val: serde_json::Value = fallback
        .json()
        .await
        .map_err(|e| format!("Invalid ScrapeBadger JSON: {}", e))?;
    parse_scrapebadger_videos(game_id, &val)
}

pub fn load_cached_viral_benchmark(db: &Database, game_id: &str) -> Option<ViralBenchmark> {
    let key = normalize_game_key(game_id);
    let builtin = builtin_viral_benchmark(&key);
    let conn = db.conn().ok()?;
    conn.query_row(
        "SELECT game_id, source, median_duration_s, top_hooks_json, hashtags_json, trending_topics_json, sample_count, fetched_at \
         FROM viral_benchmarks WHERE game_id = ?1",
        rusqlite::params![key],
        |row| {
            let hooks_raw: Option<String> = row.get(3)?;
            let tags_raw: Option<String> = row.get(4)?;
            let topics_raw: Option<String> = row.get(5)?;
            Ok(ViralBenchmark {
                game_id: row.get(0)?,
                source: row.get(1)?,
                median_duration_s: row.get::<_, Option<f64>>(2)?.unwrap_or(22.0),
                top_hooks: hooks_raw
                    .and_then(|s| serde_json::from_str(&s).ok())
                    .unwrap_or_default(),
                hashtags: tags_raw
                    .and_then(|s| serde_json::from_str(&s).ok())
                    .unwrap_or_default(),
                trending_topics: topics_raw
                    .and_then(|s| serde_json::from_str(&s).ok())
                    .unwrap_or_default(),
                sample_count: row.get::<_, Option<i64>>(6)?.unwrap_or(0).max(0) as usize,
                fetched_at: row.get::<_, Option<String>>(7)?.unwrap_or_default(),
                montage_cut_len_s: builtin.montage_cut_len_s,
                montage_bpm_range: builtin.montage_bpm_range.clone(),
                montage_patterns: builtin.montage_patterns.clone(),
            })
        },
    )
    .ok()
}

pub fn save_viral_benchmark(db: &Database, bm: &ViralBenchmark) -> Result<(), String> {
    let conn = db.conn()?;
    let hooks_json = serde_json::to_string(&bm.top_hooks).unwrap_or_else(|_| "[]".into());
    let tags_json = serde_json::to_string(&bm.hashtags).unwrap_or_else(|_| "[]".into());
    let topics_json = serde_json::to_string(&bm.trending_topics).unwrap_or_else(|_| "[]".into());
    let summary = format!(
        "{} ({} samples, median {:.1}s)",
        bm.source, bm.sample_count, bm.median_duration_s
    );
    conn.execute(
        "INSERT OR REPLACE INTO viral_benchmarks \
         (game_id, source, median_duration_s, top_hooks_json, hashtags_json, trending_topics_json, sample_count, raw_summary, fetched_at) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
        rusqlite::params![
            normalize_game_key(&bm.game_id),
            bm.source,
            bm.median_duration_s,
            hooks_json,
            tags_json,
            topics_json,
            bm.sample_count as i64,
            summary,
            bm.fetched_at,
        ],
    )
    .map_err(|e| format!("Failed to save viral benchmark: {}", e))?;
    Ok(())
}

fn is_cache_fresh(fetched_at: &str) -> bool {
    let parsed = chrono::DateTime::parse_from_rfc3339(fetched_at)
        .map(|dt| dt.with_timezone(&chrono::Utc))
        .or_else(|_| {
            chrono::NaiveDateTime::parse_from_str(fetched_at, "%Y-%m-%d %H:%M:%S")
                .map(|ndt| ndt.and_utc())
        });
    match parsed {
        Ok(dt) => (chrono::Utc::now() - dt) < chrono::Duration::days(CACHE_TTL_DAYS),
        Err(_) => false,
    }
}

/// Sync viral benchmark with 7-day SQLite caching.
/// Order: cached DB row (if `< 7 days` & `!force`) -> ScrapeBadger (if key present) -> Reddit public JSON -> builtin fallback.
pub async fn sync_viral_benchmark(
    db: &Database,
    game_id: &str,
    scrapebadger_key: Option<&str>,
    base_url_override: Option<&str>,
    force: bool,
) -> Result<ViralBenchmark, String> {
    if !force {
        if let Some(cached) = load_cached_viral_benchmark(db, game_id) {
            if is_cache_fresh(&cached.fetched_at) {
                return Ok(cached);
            }
        }
    }

    let fetched = if let Some(key) = scrapebadger_key.filter(|k| !k.trim().is_empty()) {
        match fetch_scrapebadger_viral_benchmark(game_id, key, base_url_override).await {
            Ok(bm) => bm,
            Err(e) => {
                log::warn!("ScrapeBadger sync failed for {} ({}); falling back to Reddit pulse", game_id, e);
                fetch_reddit_viral_pulse(game_id)
                    .await
                    .unwrap_or_else(|_| builtin_viral_benchmark(game_id))
            }
        }
    } else {
        fetch_reddit_viral_pulse(game_id)
            .await
            .unwrap_or_else(|_| builtin_viral_benchmark(game_id))
    };

    save_viral_benchmark(db, &fetched)?;
    Ok(fetched)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn filters_mega_celebrity_outliers_and_computes_median_duration() {
        let mock = serde_json::json!({
            "data": [
                {
                    "desc": "Mega streamer clip #league #viral",
                    "duration": 60.0,
                    "author": { "follower_count": 12_000_000 },
                    "stats": { "playCount": 5_000_000, "shareCount": 50_000, "commentCount": 10_000 }
                },
                {
                    "desc": "1 HP Shaco box outplay #leagueoflegends #shaco",
                    "duration": 18.0,
                    "author": { "follower_count": 45_000 },
                    "stats": { "playCount": 100_000, "shareCount": 6_000, "commentCount": 1_200 }
                },
                {
                    "desc": "Blind Baron steal on stream #leagueoflegends #baron",
                    "duration": 24.0,
                    "author": { "follower_count": 120_000 },
                    "stats": { "playCount": 80_000, "shareCount": 2_000, "commentCount": 400 }
                },
                {
                    "desc": "Insane flash predict #leagueoflegends #outplay",
                    "duration": 20.0,
                    "author": { "follower_count": 15_000 },
                    "stats": { "playCount": 50_000, "shareCount": 500, "commentCount": 100 }
                }
            ]
        });

        let bm = parse_scrapebadger_videos("league", &mock).unwrap();
        assert_eq!(bm.source, "scrapebadger");
        assert_eq!(bm.sample_count, 3); // Mega-celebrity (12M followers) filtered out!
        assert_eq!(bm.median_duration_s, 20.0); // median of [18, 20, 24]
        assert_eq!(bm.top_hooks[0], "1 HP Shaco box outplay"); // highest share+comment ratio
        assert!(bm.hashtags.contains(&"#leagueoflegends".to_string()));
    }

    #[test]
    fn parses_reddit_public_json_listing() {
        let listing = serde_json::json!({
            "data": {
                "children": [
                    {
                        "data": {
                            "title": "Faker-level 1v4 outplay in solo queue",
                            "score": 4200,
                            "num_comments": 310,
                            "link_flair_text": "Highlight",
                            "media": { "reddit_video": { "duration": 21.0 } }
                        }
                    },
                    {
                        "data": {
                            "title": "Funniest Baron steal I have ever witnessed",
                            "score": 2800,
                            "num_comments": 190,
                            "link_flair_text": "Clip",
                            "media": { "reddit_video": { "duration": 27.0 } }
                        }
                    }
                ]
            }
        });

        let bm = parse_reddit_listing("league", "leagueoflegends", &listing).unwrap();
        assert_eq!(bm.source, "reddit:r/leagueoflegends");
        assert_eq!(bm.sample_count, 2);
        assert_eq!(bm.median_duration_s, 24.0);
        assert_eq!(bm.top_hooks[0], "Faker-level 1v4 outplay in solo queue");
        assert!(bm.hashtags.contains(&"#leagueoflegends".to_string()));
    }

    #[tokio::test]
    async fn caches_viral_benchmark_in_sqlite_for_seven_days() {
        let db = Database::open_in_memory().unwrap();
        let initial = ViralBenchmark {
            game_id: "pubg".into(),
            source: "scrapebadger".into(),
            median_duration_s: 21.5,
            top_hooks: vec!["Kar98 headshot".into()],
            hashtags: vec!["#pubg".into()],
            trending_topics: vec!["snipes".into()],
            sample_count: 12,
            fetched_at: chrono::Utc::now().to_rfc3339(),
            montage_cut_len_s: 3.8,
            montage_bpm_range: "120-138 BPM".into(),
            montage_patterns: vec!["Sync bolt-action shot to drop".into()],
        };
        save_viral_benchmark(&db, &initial).unwrap();

        // Non-forced sync should return cached DB row without hitting network
        let cached = sync_viral_benchmark(&db, "pubg", None, None, false)
            .await
            .unwrap();
        assert_eq!(cached.source, "scrapebadger");
        assert_eq!(cached.median_duration_s, 21.5);
        assert_eq!(cached.sample_count, 12);
        assert_eq!(cached.montage_cut_len_s, 3.8);
        assert!(!cached.montage_patterns.is_empty());
    }

    #[test]
    fn montage_benchmarks_have_game_specific_defaults_and_serde_backcompat() {
        let league = builtin_viral_benchmark("league");
        assert_eq!(league.montage_cut_len_s, 3.2);
        assert!(!league.montage_bpm_range.is_empty());
        assert!(!league.montage_patterns.is_empty());

        let pubg = builtin_viral_benchmark("pubg");
        assert_eq!(pubg.montage_cut_len_s, 3.8);

        let valorant = builtin_viral_benchmark("valorant");
        let cs2 = builtin_viral_benchmark("cs2");
        assert_eq!(valorant.montage_cut_len_s, 2.8);
        assert_eq!(cs2.montage_cut_len_s, 2.8);
        assert_eq!(cs2.montage_bpm_range, "128-150 BPM");

        let tft = builtin_viral_benchmark("tft");
        assert_eq!(tft.montage_cut_len_s, 4.0);

        // Existing cached JSON without montage fields deserializes seamlessly via #[serde(default)]
        let legacy_json = serde_json::json!({
            "game_id": "league",
            "source": "builtin",
            "median_duration_s": 22.0,
            "top_hooks": ["Outplay"],
            "hashtags": ["#leagueoflegends"],
            "trending_topics": ["outplays"],
            "sample_count": 5,
            "fetched_at": "2026-12-01T00:00:00Z"
        });
        let deserialized: ViralBenchmark = serde_json::from_value(legacy_json).unwrap();
        assert_eq!(deserialized.montage_cut_len_s, 3.5);
        assert_eq!(deserialized.montage_bpm_range, "120-140 BPM");
        assert!(deserialized.montage_patterns.is_empty());

        // Reddit listing preserves montage defaults and extracts montage/edit posts
        let listing = serde_json::json!({
            "data": {
                "children": [
                    {
                        "data": {
                            "title": "Season 15 Lee Sin Beat Sync Montage Edit",
                            "score": 5200,
                            "num_comments": 240,
                            "link_flair_text": "Montage",
                            "media": { "reddit_video": { "duration": 30.0 } }
                        }
                    }
                ]
            }
        });
        let bm = parse_reddit_listing("league", "leagueoflegends", &listing).unwrap();
        assert_eq!(bm.montage_cut_len_s, 3.2);
        assert!(bm
            .montage_patterns
            .iter()
            .any(|p| p.contains("Trending edit: Season 15 Lee Sin Beat Sync Montage Edit")));
    }
}
