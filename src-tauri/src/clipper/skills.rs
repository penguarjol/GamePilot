use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ProcessingSkill {
    pub id: String,
    pub name: String,
    pub description: String,
    pub content: String,
    pub path: String,
    pub builtin: bool,
}

struct BuiltinSkill {
    id: &'static str,
    name: &'static str,
    description: &'static str,
    content: &'static str,
}

const BUILTIN_SKILLS: &[BuiltinSkill] = &[
    BuiltinSkill {
        id: "default-gaming",
        name: "Default Gaming",
        description: "Balanced grading across mechanical skill, comedy, montage value, and standalone virality.",
        content: "# Default Gaming Clip Grader\n\n\
## Goal\n\
Grade gaming clips honestly across Skill, Funny, Montage, and Viral moods without inflating loud noise.\n\n\
## Rules\n\
- Require multiple converging signals (gameplay action + timing + reaction/payoff) before awarding 80+ standalone viral.\n\
- Distinguish Standalone clips (full beginning-middle-end payoff) from Montage/Compilation clips (short bursts, deaths, quick laughs, salt).\n\
- Prefer crisp captions when voice is clear and a subtle zoom punch-in at the peak moment.\n",
    },
    BuiltinSkill {
        id: "funny-comms",
        name: "Funny & Comms Chaos",
        description: "Prioritizes hilarious Discord banter, unexpected fails, rage-laughs, and comedic timing.",
        content: "# Funny & Comms Chaos Skill\n\n\
## Goal\n\
Find comedic gold: friend banter, instant karma, tragic misplays, and chaotic voice reactions.\n\n\
## Rules\n\
- Weight Funny and Viral scores higher when speech transcript contains a clear setup + punchline, banter between friends, or instant karma.\n\
- Recommend 'hormozi' or 'karaoke' caption styles so fast voice banter is immediately readable.\n\
- Tag short rage moments or one-liners as Compilation with themes like 'Funny Comms', 'Instant Karma', or 'Frustrating Moments'.\n\
- Never score empty yelling with no comedic payoff above 65.\n",
    },
    BuiltinSkill {
        id: "skill-montage",
        name: "Skill & Clutch Montage",
        description: "Focuses on high-motion mechanical outplays, multi-kills, clutch wins, and fast-paced montage cuts.",
        content: "# Skill & Clutch Montage Skill\n\n\
## Goal\n\
Surface clean mechanical plays, clutches, multi-kills, and high-tempo action sequences.\n\n\
## Rules\n\
- Prioritize high visual motion scores, kill signals, and intense teamfight or duel sequences.\n\
- Penalize clips that are mostly complaining or standing still.\n\
- Favor 'montage' or 'standalone' format recommendations with themes like 'Clutch Plays', 'Teamfight Chaos', or 'Mechanical Outplays'.\n\
- Prefer clean 'bold' captions (or off if no speech) and 'zoom' or 'fade' transitions.\n",
    },
    BuiltinSkill {
        id: "strict-viral",
        name: "Strict Viral Standalone",
        description: "Ultra-selective filter that reserves high scores strictly for short-form clips that stand alone.",
        content: "# Strict Viral Standalone Skill\n\n\
## Goal\n\
Act as a ruthless TikTok / YouTube Shorts / Reels editor. Only surface clips that hook a stranger in 2 seconds.\n\n\
## Rules\n\
- Default to 'skip' or 'compilation' unless the clip has an unmistakable hook, clear visual payoff, and strong ending.\n\
- Cap any clip lacking clear visual gameplay action at 62.\n\
- Reserve 85+ Viral strictly for top 5% standalone bangers.\n\
- Prefer 'hormozi' captions, vertical_crop: true when action is centered, and punchy 3-5 word titles.\n",
    },
];

pub fn skills_dir(app_data_dir: &Path) -> PathBuf {
    app_data_dir.join("skills")
}

pub fn ensure_builtin_skills(app_data_dir: &Path) -> PathBuf {
    let dir = skills_dir(app_data_dir);
    let _ = std::fs::create_dir_all(&dir);
    for b in BUILTIN_SKILLS {
        let p = dir.join(format!("{}.md", b.id));
        if !p.exists() {
            let _ = std::fs::write(&p, b.content);
        }
    }
    dir
}

fn sanitize_skill_id(raw: &str) -> String {
    let cleaned: String = raw
        .trim()
        .to_lowercase()
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() || c == '-' || c == '_' { c } else { '-' })
        .collect();
    let trimmed = cleaned.trim_matches('-').to_string();
    if trimmed.is_empty() {
        "custom-skill".to_string()
    } else {
        trimmed.chars().take(48).collect()
    }
}

fn extract_heading(content: &str, fallback: &str) -> String {
    for line in content.lines() {
        let t = line.trim();
        if let Some(h) = t.strip_prefix("# ") {
            let title = h.trim();
            if !title.is_empty() {
                return title.to_string();
            }
        }
    }
    fallback.to_string()
}

pub fn list_skills(app_data_dir: &Path) -> Vec<ProcessingSkill> {
    let dir = ensure_builtin_skills(app_data_dir);
    let mut out: Vec<ProcessingSkill> = Vec::new();
    let Ok(entries) = std::fs::read_dir(&dir) else {
        return out;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.extension().and_then(|e| e.to_str()).map(|e| e.eq_ignore_ascii_case("md")) != Some(true) {
            continue;
        }
        let Some(stem) = path.file_stem().and_then(|s| s.to_str()) else {
            continue;
        };
        let Ok(content) = std::fs::read_to_string(&path) else {
            continue;
        };
        let builtin_meta = BUILTIN_SKILLS.iter().find(|b| b.id == stem);
        let name = builtin_meta
            .map(|b| b.name.to_string())
            .unwrap_or_else(|| extract_heading(&content, stem));
        let description = builtin_meta
            .map(|b| b.description.to_string())
            .unwrap_or_else(|| "Custom user processing skill file (.md)".to_string());
        out.push(ProcessingSkill {
            id: stem.to_string(),
            name,
            description,
            content,
            path: path.to_string_lossy().to_string(),
            builtin: builtin_meta.is_some(),
        });
    }
    out.sort_by(|a, b| {
        let a_def = a.id == "default-gaming";
        let b_def = b.id == "default-gaming";
        b_def.cmp(&a_def).then_with(|| b.builtin.cmp(&a.builtin)).then_with(|| a.name.cmp(&b.name))
    });
    out
}

pub fn load_skill(app_data_dir: &Path, skill_id: Option<&str>) -> Option<ProcessingSkill> {
    let skills = list_skills(app_data_dir);
    let target = skill_id.unwrap_or("default-gaming");
    skills
        .iter()
        .find(|s| s.id == target)
        .or_else(|| skills.first())
        .cloned()
}

pub fn save_skill(app_data_dir: &Path, id: &str, content: &str) -> Result<ProcessingSkill, String> {
    let dir = ensure_builtin_skills(app_data_dir);
    let safe_id = sanitize_skill_id(id);
    let path = dir.join(format!("{}.md", safe_id));
    std::fs::write(&path, content).map_err(|e| format!("Failed to save skill: {}", e))?;
    load_skill(app_data_dir, Some(&safe_id)).ok_or_else(|| "Failed to reload saved skill".to_string())
}

pub fn delete_skill(app_data_dir: &Path, id: &str) -> Result<(), String> {
    if BUILTIN_SKILLS.iter().any(|b| b.id == id) {
        return Err("Built-in skills cannot be deleted (you can edit or reset them).".to_string());
    }
    let dir = ensure_builtin_skills(app_data_dir);
    let safe_id = sanitize_skill_id(id);
    let path = dir.join(format!("{}.md", safe_id));
    if path.exists() {
        std::fs::remove_file(&path).map_err(|e| format!("Failed to delete skill: {}", e))?;
    }
    Ok(())
}

// ── Per-Game Auto-Generated Skills (Layer 1) ─────────────────────────────────

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GameSkillInfo {
    pub game_id: String,
    pub game_name: String,
    pub genre: String,
    pub version: u32,
    pub path: String,
    pub content: String,
    pub history_count: usize,
    pub feedback_since_evolution: usize,
    pub updated_at: String,
}

pub fn game_skills_dir(app_data_dir: &Path) -> PathBuf {
    skills_dir(app_data_dir).join("games")
}

pub fn game_skills_history_dir(app_data_dir: &Path) -> PathBuf {
    game_skills_dir(app_data_dir).join("history")
}

pub fn sanitize_game_id(raw: &str) -> String {
    let cleaned: String = raw
        .trim()
        .to_lowercase()
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() || c == '-' || c == '_' { c } else { '-' })
        .collect();
    let trimmed = cleaned.trim_matches('-').to_string();
    if trimmed.is_empty() {
        "generic".to_string()
    } else {
        trimmed.chars().take(48).collect()
    }
}

fn parse_frontmatter_field(md: &str, key: &str) -> Option<String> {
    let mut lines = md.lines();
    if lines.next()?.trim() != "---" {
        return None;
    }
    let prefix = format!("{}:", key);
    for line in lines {
        let trimmed = line.trim();
        if trimmed == "---" {
            break;
        }
        if let Some(rest) = trimmed.strip_prefix(&prefix) {
            let val = rest.trim().trim_matches('"').trim_matches('\'').trim();
            if !val.is_empty() {
                return Some(val.to_string());
            }
        }
    }
    None
}

pub fn extract_game_skill_version(md: &str) -> u32 {
    parse_frontmatter_field(md, "version")
        .and_then(|v| v.parse::<u32>().ok())
        .filter(|&v| v > 0)
        .unwrap_or(1)
}

fn history_files_for_game(app_data_dir: &Path, safe_id: &str) -> Vec<(u32, u64, PathBuf)> {
    let hist_dir = game_skills_history_dir(app_data_dir);
    let Ok(entries) = std::fs::read_dir(&hist_dir) else {
        return Vec::new();
    };
    let prefix = format!("{}_v", safe_id);
    let mut found: Vec<(u32, u64, PathBuf)> = Vec::new();
    for entry in entries.flatten() {
        let p = entry.path();
        if p.extension().and_then(|e| e.to_str()).map(|e| e.eq_ignore_ascii_case("md")) != Some(true) {
            continue;
        }
        let Some(stem) = p.file_stem().and_then(|s| s.to_str()) else {
            continue;
        };
        let Some(rest) = stem.strip_prefix(&prefix) else {
            continue;
        };
        // rest may be "1" or "1_1730000000"
        let ver_part = rest.split('_').next().unwrap_or("0");
        let ver = ver_part.parse::<u32>().unwrap_or(0);
        let mtime = entry
            .metadata()
            .ok()
            .and_then(|m| m.modified().ok())
            .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
            .map(|d| d.as_millis() as u64)
            .unwrap_or(0);
        found.push((ver, mtime, p));
    }
    found.sort_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.cmp(&b.1)));
    found
}

fn build_game_skill_info(app_data_dir: &Path, safe_id: &str, path: &Path, content: String) -> GameSkillInfo {
    let version = extract_game_skill_version(&content);
    let game_name = parse_frontmatter_field(&content, "game_name")
        .unwrap_or_else(|| extract_heading(&content, safe_id));
    let genre = parse_frontmatter_field(&content, "genre").unwrap_or_else(|| "gaming".to_string());
    let updated_at = std::fs::metadata(path)
        .ok()
        .and_then(|m| m.modified().ok())
        .map(|t| {
            let dt: chrono::DateTime<chrono::Utc> = t.into();
            dt.to_rfc3339()
        })
        .unwrap_or_else(|| chrono::Utc::now().to_rfc3339());
    let history_count = history_files_for_game(app_data_dir, safe_id).len();

    GameSkillInfo {
        game_id: safe_id.to_string(),
        game_name,
        genre,
        version,
        path: path.to_string_lossy().to_string(),
        content,
        history_count,
        feedback_since_evolution: 0,
        updated_at,
    }
}

pub fn list_game_skills(app_data_dir: &Path) -> Vec<GameSkillInfo> {
    let dir = game_skills_dir(app_data_dir);
    let _ = std::fs::create_dir_all(&dir);
    let Ok(entries) = std::fs::read_dir(&dir) else {
        return Vec::new();
    };
    let mut out = Vec::new();
    for entry in entries.flatten() {
        let p = entry.path();
        if !p.is_file() {
            continue;
        }
        if p.extension().and_then(|e| e.to_str()).map(|e| e.eq_ignore_ascii_case("md")) != Some(true) {
            continue;
        }
        let Some(stem) = p.file_stem().and_then(|s| s.to_str()) else {
            continue;
        };
        let Ok(content) = std::fs::read_to_string(&p) else {
            continue;
        };
        out.push(build_game_skill_info(app_data_dir, stem, &p, content));
    }
    out.sort_by(|a, b| a.game_name.to_lowercase().cmp(&b.game_name.to_lowercase()));
    out
}

pub fn load_game_skill(app_data_dir: &Path, game_id: &str) -> Option<GameSkillInfo> {
    let safe_id = sanitize_game_id(game_id);
    let path = game_skills_dir(app_data_dir).join(format!("{}.md", safe_id));
    let content = std::fs::read_to_string(&path).ok()?;
    Some(build_game_skill_info(app_data_dir, &safe_id, &path, content))
}

pub fn save_game_skill(
    app_data_dir: &Path,
    game_id: &str,
    content: &str,
) -> Result<GameSkillInfo, String> {
    let safe_id = sanitize_game_id(game_id);
    let dir = game_skills_dir(app_data_dir);
    let hist_dir = game_skills_history_dir(app_data_dir);
    std::fs::create_dir_all(&dir).map_err(|e| format!("Failed to create game skills dir: {}", e))?;
    std::fs::create_dir_all(&hist_dir).map_err(|e| format!("Failed to create history dir: {}", e))?;

    let path = dir.join(format!("{}.md", safe_id));
    if path.exists() {
        if let Ok(existing) = std::fs::read_to_string(&path) {
            if existing != content {
                let old_ver = extract_game_skill_version(&existing);
                let mut archive_path = hist_dir.join(format!("{}_v{}.md", safe_id, old_ver));
                if archive_path.exists() {
                    let ts = chrono::Utc::now().timestamp_millis();
                    archive_path = hist_dir.join(format!("{}_v{}_{}.md", safe_id, old_ver, ts));
                }
                std::fs::write(&archive_path, existing)
                    .map_err(|e| format!("Failed to archive previous skill version: {}", e))?;
            }
        }
    }

    std::fs::write(&path, content).map_err(|e| format!("Failed to save game skill: {}", e))?;
    load_game_skill(app_data_dir, &safe_id)
        .ok_or_else(|| "Failed to reload saved game skill".to_string())
}

pub fn revert_game_skill(app_data_dir: &Path, game_id: &str) -> Result<GameSkillInfo, String> {
    let safe_id = sanitize_game_id(game_id);
    let mut history = history_files_for_game(app_data_dir, &safe_id);
    let Some((_, _, latest_hist)) = history.pop() else {
        return Err(format!("No previous revision found in history for '{}'.", safe_id));
    };
    let restored_content = std::fs::read_to_string(&latest_hist)
        .map_err(|e| format!("Failed to read history file: {}", e))?;

    let dir = game_skills_dir(app_data_dir);
    std::fs::create_dir_all(&dir).map_err(|e| format!("Failed to create game skills dir: {}", e))?;
    let path = dir.join(format!("{}.md", safe_id));
    std::fs::write(&path, &restored_content)
        .map_err(|e| format!("Failed to write reverted game skill: {}", e))?;
    let _ = std::fs::remove_file(&latest_hist);

    load_game_skill(app_data_dir, &safe_id)
        .ok_or_else(|| "Failed to reload reverted game skill".to_string())
}

/// Insert or replace the `## Live Viral Pulse` section inside a Game Skill Markdown document.
pub fn inject_viral_pulse_into_skill(
    md: &str,
    benchmark: &crate::clipper::viral::ViralBenchmark,
) -> String {
    let hooks_md = if benchmark.top_hooks.is_empty() {
        "- Strong 2-second opening hook".to_string()
    } else {
        benchmark
            .top_hooks
            .iter()
            .take(5)
            .map(|h| format!("- {}", h))
            .collect::<Vec<_>>()
            .join("\n")
    };
    let topics_md = benchmark.trending_topics.join(", ");
    let hashtags_md = benchmark.hashtags.join(" ");

    let section = format!(
        "## Live Viral Pulse\n\
         - Source: `{source}` ({samples} samples, synced {synced})\n\
         - Median Winning Clip Duration: **{dur:.1}s**\n\
         - Trending Topics: {topics}\n\
         - Top Hashtags: {tags}\n\
         - Breakout Hooks:\n{hooks}\n",
        source = benchmark.source,
        samples = benchmark.sample_count,
        synced = benchmark.fetched_at,
        dur = benchmark.median_duration_s,
        topics = topics_md,
        tags = hashtags_md,
        hooks = hooks_md,
    );

    let marker = "## Live Viral Pulse";
    if let Some(start_idx) = md.find(marker) {
        let after = &md[start_idx + marker.len()..];
        let next_heading_offset = after.find("\n## ").map(|i| start_idx + marker.len() + i + 1);
        match next_heading_offset {
            Some(end_idx) => format!("{}{}\n{}", &md[..start_idx], section.trim_end(), &md[end_idx..]),
            None => format!("{}{}", &md[..start_idx], section),
        }
    } else if md.ends_with('\n') {
        format!("{}\n{}", md, section)
    } else {
        format!("{}\n\n{}", md, section)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn saves_archives_and_reverts_game_skill_versions() {
        let tmp = std::env::temp_dir().join(format!("gp_skills_test_{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&tmp).unwrap();

        let v1 = "---\ngame_id: league\ngame_name: League of Legends\ngenre: moba\nversion: 1\n---\n# League Skill v1\n";
        let v2 = "---\ngame_id: league\ngame_name: League of Legends\ngenre: moba\nversion: 2\n---\n# League Skill v2\n";

        let saved1 = save_game_skill(&tmp, "league", v1).unwrap();
        assert_eq!(saved1.version, 1);
        assert_eq!(saved1.history_count, 0);
        assert_eq!(saved1.game_name, "League of Legends");
        assert_eq!(saved1.genre, "moba");

        let saved2 = save_game_skill(&tmp, "league", v2).unwrap();
        assert_eq!(saved2.version, 2);
        assert_eq!(saved2.history_count, 1);

        let all = list_game_skills(&tmp);
        assert_eq!(all.len(), 1);
        assert_eq!(all[0].version, 2);

        let reverted = revert_game_skill(&tmp, "league").unwrap();
        assert_eq!(reverted.version, 1);
        assert_eq!(reverted.history_count, 0);
        assert!(reverted.content.contains("League Skill v1"));

        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn injects_and_replaces_viral_pulse_section() {
        let base = "---\ngame_id: pubg\nversion: 1\n---\n# PUBG\n\n## Rules\n- Focus on clutches\n";
        let bm1 = crate::clipper::viral::builtin_viral_benchmark("pubg");
        let with_pulse = inject_viral_pulse_into_skill(base, &bm1);
        assert!(with_pulse.contains("## Live Viral Pulse"));
        assert!(with_pulse.contains("24.0s"));

        let mut bm2 = bm1;
        bm2.median_duration_s = 19.5;
        let replaced = inject_viral_pulse_into_skill(&with_pulse, &bm2);
        assert_eq!(replaced.matches("## Live Viral Pulse").count(), 1);
        assert!(replaced.contains("19.5s"));
    }
}
