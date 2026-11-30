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
