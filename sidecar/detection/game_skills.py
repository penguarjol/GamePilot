"""Per-game auto-generated detection skills: YAML-like frontmatter parser,
deterministic genre presets, local Qwen3 generation, and feedback-driven evolution."""
from __future__ import annotations

import json
import re
import threading
import urllib.request
from typing import Any, Optional

# Strict safe operating bounds for YAML frontmatter numeric parameters
_BOUNDS: dict[str, tuple[float, float]] = {
    "audio_threshold_db": (-24.0, -8.0),
    "audio_min_gap_s": (3.0, 12.0),
    "max_raw_peaks_per_10m": (8.0, 35.0),
    "clip_pre_pad_s": (2.0, 14.0),
    "clip_post_pad_s": (2.0, 10.0),
    "max_clips_per_30m": (4.0, 24.0),
}

_DEFAULT_PARAMS: dict[str, Any] = {
    "game_id": "generic",
    "game_name": "Gaming",
    "genre": "generic",
    "version": 1,
    "audio_threshold_db": -17.0,
    "audio_min_gap_s": 5.0,
    "max_raw_peaks_per_10m": 20,
    "audio_weight": 0.25,
    "motion_weight": 0.30,
    "scene_weight": 0.15,
    "reaction_weight": 0.30,
    "clip_pre_pad_s": 6.0,
    "clip_post_pad_s": 5.0,
    "max_clips_per_30m": 14,
    "kill_keywords": [
        "double kill", "triple kill", "quadra", "penta", "ace",
        "clutch", "outplayed", "headshot", "snipe", "wipe", "win",
    ],
    "fail_keywords": [
        "missed", "throw", "died", "dead", "choked", "whiff", "unlucky", "karma",
    ],
    "hype_keywords": [
        "oh my god", "insane", "no way", "clip that", "let's go", "huge", "holy",
    ],
}

_WEIGHT_KEYS = ("audio_weight", "motion_weight", "scene_weight", "reaction_weight")
_INT_KEYS = ("version", "max_raw_peaks_per_10m", "max_clips_per_30m")
_LIST_KEYS = ("kill_keywords", "fail_keywords", "hype_keywords")

_GAME_DISPLAY_NAMES: dict[str, str] = {
    "league": "League of Legends",
    "tft": "Teamfight Tactics",
    "pubg": "PUBG: Battlegrounds",
    "warzone": "Call of Duty: Warzone",
    "apex": "Apex Legends",
    "fortnite": "Fortnite",
    "tarkov": "Escape from Tarkov",
    "arc-raiders": "ARC Raiders",
    "cs2": "Counter-Strike 2",
    "valorant": "Valorant",
    "overwatch": "Overwatch 2",
    "minecraft": "Minecraft",
    "project-zomboid": "Project Zomboid",
    "peak": "PEAK",
    "roblox": "Roblox",
    "cod": "Call of Duty",
    "poe": "Path of Exile",
    "runescape": "RuneScape",
}

_GAME_GENRE_ALIASES: dict[str, str] = {
    "league": "moba",
    "lol": "moba",
    "league-of-legends": "moba",
    "league_of_legends": "moba",
    "dota2": "moba",
    "dota": "moba",
    "tft": "auto_battler",
    "teamfight-tactics": "auto_battler",
    "teamfight_tactics": "auto_battler",
    "pubg": "battle_royale",
    "warzone": "battle_royale",
    "apex": "battle_royale",
    "fortnite": "battle_royale",
    "cod": "battle_royale",
    "tarkov": "extraction",
    "escape-from-tarkov": "extraction",
    "arc-raiders": "extraction",
    "arc_raiders": "extraction",
    "hunt": "extraction",
    "cs2": "fps",
    "csgo": "fps",
    "valorant": "fps",
    "overwatch": "fps",
    "overwatch2": "fps",
    "r6": "fps",
    "siege": "fps",
    "minecraft": "sandbox_coop",
    "project-zomboid": "sandbox_coop",
    "project_zomboid": "sandbox_coop",
    "peak": "sandbox_coop",
    "roblox": "sandbox_coop",
    "lethal-company": "sandbox_coop",
    "phasmophobia": "sandbox_coop",
}

_GENRE_PRESETS: dict[str, dict[str, Any]] = {
    "moba": {
        "genre": "moba",
        "audio_threshold_db": -13.5,
        "audio_min_gap_s": 6.0,
        "max_raw_peaks_per_10m": 16,
        "audio_weight": 0.18,
        "motion_weight": 0.40,
        "scene_weight": 0.14,
        "reaction_weight": 0.28,
        "clip_pre_pad_s": 7.0,
        "clip_post_pad_s": 5.0,
        "max_clips_per_30m": 12,
        "kill_keywords": [
            "pentakill", "penta", "quadra", "triple kill", "double kill", "ace",
            "baron", "elder", "dragon steal", "smite", "solo kill", "outplayed",
            "1v3", "1v4", "1v5", "flash", "slain", "backdoor",
        ],
        "fail_keywords": [
            "missed smite", "throw", "int", "inting", "fed", "grey screen",
            "died", "dead", "banning", "not balanced", "unlucky", "diff",
        ],
        "hype_keywords": [
            "oh my god", "insane", "no way", "clip that", "huge", "clean",
            "let's go", "broken", "diff", "holy",
        ],
        "rubric": (
            "Focus on decisive teamfights, mechanical outplays, Baron/Dragon steals, multi-kills, "
            "and dramatic macro turns. Penalize routine laning CS or shouting during grey-screen deaths "
            "unless the misplay is genuinely comedic."
        ),
    },
    "auto_battler": {
        "genre": "auto_battler",
        "audio_threshold_db": -18.0,
        "audio_min_gap_s": 5.0,
        "max_raw_peaks_per_10m": 18,
        "audio_weight": 0.30,
        "motion_weight": 0.05,
        "scene_weight": 0.10,
        "reaction_weight": 0.55,
        "clip_pre_pad_s": 9.0,
        "clip_post_pad_s": 6.0,
        "max_clips_per_30m": 10,
        "kill_keywords": [
            "3-star", "three star", "cashout", "1 hp", "first place", "highroll",
            "mr 100", "5-cost", "five cost", "win streak", "prismatic", "exodia",
        ],
        "fail_keywords": [
            "eighth", "8th", "mortdogged", "lowroll", "missed", "sold",
            "bot 4", "bled out", "contested", "dizzy",
        ],
        "hype_keywords": [
            "hit", "we hit", "no way", "insane", "pivot", "spats", "prismatic",
            "oh my god", "let's go", "roll down",
        ],
        "rubric": (
            "Auto-battlers have low camera motion; NEVER penalize low visual motion. Prioritize "
            "3-star 4/5-cost hits, 1 HP comebacks, massive cashouts, insane rolldowns, prismatic traits, "
            "and hilarious lowroll/Mortdogged moments driven by voice reactions."
        ),
    },
    "battle_royale": {
        "genre": "battle_royale",
        "audio_threshold_db": -14.5,
        "audio_min_gap_s": 5.5,
        "max_raw_peaks_per_10m": 18,
        "audio_weight": 0.32,
        "motion_weight": 0.30,
        "scene_weight": 0.13,
        "reaction_weight": 0.25,
        "clip_pre_pad_s": 8.0,
        "clip_post_pad_s": 5.0,
        "max_clips_per_30m": 12,
        "kill_keywords": [
            "snipe", "headshot", "squad wipe", "team wipe", "chicken dinner",
            "victory royale", "knocked", "1v4", "1v3", "clutch", "beamed",
            "pan kill", "kar98", "kraber", "full squad",
        ],
        "fail_keywords": [
            "third partied", "zone", "no ammo", "fell", "exploded", "thirsted",
            "knocked", "died", "whiffed", "flashed",
        ],
        "hype_keywords": [
            "insane", "no way", "clip that", "let's go", "clean", "cracked",
            "oh my god", "sheesh", "holy",
        ],
        "rubric": (
            "Prioritize long-range snipes, squad wipes, final-circle clutches, vehicle chaos, "
            "and Chicken Dinner / Victory finishes. Ignore routine looting or ambient gunfire "
            "with no knock, wipe, or comedic payoff."
        ),
    },
    "extraction": {
        "genre": "extraction",
        "audio_threshold_db": -19.5,
        "audio_min_gap_s": 5.0,
        "max_raw_peaks_per_10m": 16,
        "audio_weight": 0.28,
        "motion_weight": 0.26,
        "scene_weight": 0.14,
        "reaction_weight": 0.32,
        "clip_pre_pad_s": 8.0,
        "clip_post_pad_s": 6.0,
        "max_clips_per_30m": 10,
        "kill_keywords": [
            "headshot", "one tap", "extract", "extracted", "loot", "ledx",
            "gpu", "juiced", "chad", "boss", "squad wipe", "clutch", "ambush",
        ],
        "fail_keywords": [
            "head eyes", "extract camped", "rat", "scav", "dead", "lost everything",
            "bled out", "missed", "jumped", "betrayed",
        ],
        "hype_keywords": [
            "shaking", "heart rate", "insane", "no way", "rich", "we're out",
            "oh my god", "run", "holy",
        ],
        "rubric": (
            "Extraction shooters are tense and quiet before sudden lethal spikes. Value quiet-to-explosive "
            "headshots, last-second extracts, massive loot pulls, boss kills, and brutal jump-scare/rat deaths."
        ),
    },
    "fps": {
        "genre": "fps",
        "audio_threshold_db": -15.0,
        "audio_min_gap_s": 5.0,
        "max_raw_peaks_per_10m": 18,
        "audio_weight": 0.25,
        "motion_weight": 0.35,
        "scene_weight": 0.15,
        "reaction_weight": 0.25,
        "clip_pre_pad_s": 6.0,
        "clip_post_pad_s": 4.5,
        "max_clips_per_30m": 14,
        "kill_keywords": [
            "clutch", "ace", "headshot", "one tap", "flick", "wallbang",
            "no scope", "1v3", "1v4", "1v5", "4k", "5k", "defuse", "team kill",
        ],
        "fail_keywords": [
            "whiff", "whiffed", "team flash", "flashed", "choked", "c9",
            "throw", "died", "missed",
        ],
        "hype_keywords": [
            "insane", "clip that", "cracked", "let's go", "sheesh", "nice",
            "oh my god", "holy", "clean",
        ],
        "rubric": (
            "Prioritize crisp flick headshots, 1vX clutches, Aces/4Ks, ninja defuses, wallbangs, "
            "and hilarious whiffs or team-flash disasters. Keep clips tight around the decisive duels."
        ),
    },
    "sandbox_coop": {
        "genre": "sandbox_coop",
        "audio_threshold_db": -17.5,
        "audio_min_gap_s": 4.5,
        "max_raw_peaks_per_10m": 20,
        "audio_weight": 0.25,
        "motion_weight": 0.15,
        "scene_weight": 0.15,
        "reaction_weight": 0.45,
        "clip_pre_pad_s": 7.0,
        "clip_post_pad_s": 5.5,
        "max_clips_per_30m": 14,
        "kill_keywords": [
            "clutch", "mlg", "water bucket", "survived", "escaped", "saved",
            "diamonds", "boss", "win",
        ],
        "fail_keywords": [
            "funny", "scream", "karma", "creeper", "fell", "lava", "bitten",
            "died", "betrayed", "scared", "exploded", "trapped", "prank",
        ],
        "hype_keywords": [
            "funny", "scream", "karma", "no way", "wait", "watch this",
            "behind you", "run", "oh no", "oh my god",
        ],
        "rubric": (
            "Co-op and sandbox games shine on comedic timing, sudden screams, instant karma, "
            "betrayals, jump-scares, and absurd physics saves. Favor vocal reaction bursts and "
            "group banter over pure mechanical intensity."
        ),
    },
    "generic": {
        "genre": "generic",
        "audio_threshold_db": -17.0,
        "audio_min_gap_s": 5.0,
        "max_raw_peaks_per_10m": 20,
        "audio_weight": 0.25,
        "motion_weight": 0.30,
        "scene_weight": 0.15,
        "reaction_weight": 0.30,
        "clip_pre_pad_s": 6.0,
        "clip_post_pad_s": 5.0,
        "max_clips_per_30m": 14,
        "kill_keywords": list(_DEFAULT_PARAMS["kill_keywords"]),
        "fail_keywords": list(_DEFAULT_PARAMS["fail_keywords"]),
        "hype_keywords": list(_DEFAULT_PARAMS["hype_keywords"]),
        "rubric": (
            "Balance mechanical gameplay highlights, decisive visual action, and genuine voice "
            "reactions. Standalone clips need clear payoff; quick laughs or isolated loud shouts "
            "belong in compilations."
        ),
    },
}


def _slugify_game_id(game_id: Optional[str]) -> str:
    raw = (game_id or "generic").strip().lower()
    slug = re.sub(r"[^a-z0-9_-]+", "-", raw).strip("-")
    return slug or "generic"


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


_KEYWORD_ALLOWED_RE = re.compile(r"^[a-z0-9][a-z0-9' -]*[a-z0-9]$")

_BANNED_KEYWORD_TOKENS = frozenset({
    "checkpointed",
    "e2e",
    "placeholder",
    "untitled",
    "localhost",
    "http",
    "https",
    "json",
    "null",
    "none",
    "undefined",
    "error",
    "exception",
    "debug",
    "todo",
    "lorem",
    "ipsum",
    "test",
    "sample",
    "fuck",
    "fucking",
    "fucked",
    "shit",
    "shitting",
    "bitch",
    "asshole",
})

_BANNED_KEYWORD_EXACT = frozenset({
    "clip",
    "clips",
    "highlight",
    "highlights",
    "video",
    "game",
    "gaming",
    "the",
    "and",
    "this",
    "that",
    "what",
    "who",
    "why",
    "how",
    "when",
    "where",
    "yeah",
    "okay",
    "like",
    "just",
    "really",
    "actually",
    "literally",
    "bro",
    "dude",
    "man",
})


def sanitize_keyword(raw: Any) -> Optional[str]:
    """Enforce strict keyword hygiene: <= 3 words, <= 24 chars, lowercase, no punctuation/sentence fragments."""
    if raw is None or isinstance(raw, bool):
        return None
    s = str(raw).strip().strip("\"'`").lower()
    s = " ".join(s.split())
    if not s or len(s) < 2 or len(s) > 24:
        return None
    if not _KEYWORD_ALLOWED_RE.match(s):
        return None
    if s.count("'") > 1 or "--" in s or "''" in s:
        return None
    if not any("a" <= ch <= "z" for ch in s):
        return None
    words = s.split()
    if not words or len(words) > 3:
        return None
    if s in _BANNED_KEYWORD_EXACT:
        return None
    for w in words:
        token = w.strip("'-")
        if not token or token in _BANNED_KEYWORD_TOKENS:
            return None
    return s


def _normalize_keywords(items: Any, fallback: list[str]) -> list[str]:
    if not isinstance(items, (list, tuple)):
        return list(fallback)
    out: list[str] = []
    seen: set[str] = set()
    for x in items:
        s = sanitize_keyword(x)
        if s and s not in seen:
            seen.add(s)
            out.append(s)
            if len(out) >= 40:
                break
    return out if out else list(fallback)


def _normalize_weights(parsed: dict[str, Any]) -> None:
    raw_vals: list[float] = []
    for k in _WEIGHT_KEYS:
        try:
            v = float(parsed.get(k, _DEFAULT_PARAMS[k]))
            if v < 0.0 or v != v:  # negative or NaN
                v = 0.0
        except (TypeError, ValueError):
            v = float(_DEFAULT_PARAMS[k])
        raw_vals.append(v)

    total = sum(raw_vals)
    if total <= 1e-9:
        raw_vals = [float(_DEFAULT_PARAMS[k]) for k in _WEIGHT_KEYS]
        total = sum(raw_vals)

    normed = [round(v / total, 4) for v in raw_vals]
    diff = round(1.0 - sum(normed), 4)
    if abs(diff) > 0:
        max_idx = max(range(len(normed)), key=lambda i: normed[i])
        normed[max_idx] = round(max(0.0, normed[max_idx] + diff), 4)

    for k, val in zip(_WEIGHT_KEYS, normed):
        parsed[k] = val


def _clamp_and_finalize(data: dict[str, Any], body: str, raw_markdown: str = "") -> dict[str, Any]:
    out: dict[str, Any] = dict(_DEFAULT_PARAMS)
    out["kill_keywords"] = list(_DEFAULT_PARAMS["kill_keywords"])
    out["fail_keywords"] = list(_DEFAULT_PARAMS["fail_keywords"])
    out["hype_keywords"] = list(_DEFAULT_PARAMS["hype_keywords"])

    for key, val in data.items():
        if val is not None:
            out[key] = val

    out["game_id"] = _slugify_game_id(str(out.get("game_id") or "generic"))
    if not str(out.get("game_name") or "").strip():
        out["game_name"] = _GAME_DISPLAY_NAMES.get(out["game_id"], out["game_id"].replace("-", " ").title())
    else:
        out["game_name"] = str(out["game_name"]).strip()
    out["genre"] = str(out.get("genre") or _GAME_GENRE_ALIASES.get(out["game_id"], "generic")).strip().lower() or "generic"

    try:
        out["version"] = max(1, int(float(out.get("version", 1))))
    except (TypeError, ValueError):
        out["version"] = 1

    for key, (lo, hi) in _BOUNDS.items():
        try:
            num = float(out.get(key, _DEFAULT_PARAMS[key]))
            if num != num:  # NaN
                num = float(_DEFAULT_PARAMS[key])
        except (TypeError, ValueError):
            num = float(_DEFAULT_PARAMS[key])
        clamped = _clamp(num, lo, hi)
        if key in _INT_KEYS:
            out[key] = int(round(clamped))
        else:
            out[key] = round(clamped, 2)

    _normalize_weights(out)

    for lk in _LIST_KEYS:
        out[lk] = _normalize_keywords(out.get(lk), _DEFAULT_PARAMS[lk])

    out["body"] = body.strip()
    out["raw_markdown"] = raw_markdown
    return out


def _strip_inline_comment(val: str) -> str:
    in_quote: Optional[str] = None
    for i, ch in enumerate(val):
        if ch in ('"', "'") and (i == 0 or val[i - 1] != "\\"):
            if in_quote is None:
                in_quote = ch
            elif in_quote == ch:
                in_quote = None
        elif ch == "#" and in_quote is None:
            return val[:i].strip()
    return val.strip()


def _parse_scalar_or_list(raw_val: str) -> Any:
    val = _strip_inline_comment(raw_val)
    if not val:
        return ""
    # JSON list: ["a", "b"]
    if val.startswith("[") and val.endswith("]"):
        try:
            loaded = json.loads(val)
            if isinstance(loaded, list):
                return loaded
        except Exception:
            # Handle single-quoted lists like ['a', 'b']
            inner = val[1:-1].strip()
            if not inner:
                return []
            return [part.strip().strip("\"'") for part in inner.split(",") if part.strip().strip("\"'")]

    # Quoted string
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return val[1:-1]

    low = val.lower()
    if low == "true":
        return True
    if low == "false":
        return False

    try:
        if "." not in val and "e" not in low:
            return int(val)
        return float(val)
    except ValueError:
        return val


def parse_game_skill(markdown: str) -> dict[str, Any]:
    """Parse YAML-like frontmatter + Markdown body without requiring PyYAML, clamping all parameters."""
    text = (markdown or "").lstrip("\ufeff")
    stripped = text.lstrip()

    # Unwrap accidental ```markdown ... ``` fences if an LLM wrapped the document
    fence_m = re.match(r"^```(?:markdown|md|yaml)?\s*\r?\n(.*?)\r?\n```\s*$", stripped, flags=re.DOTALL | re.IGNORECASE)
    if fence_m:
        stripped = fence_m.group(1).lstrip()

    front_data: dict[str, Any] = {}
    body = stripped

    if stripped.startswith("---"):
        lines = stripped.splitlines()
        end_idx = None
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                end_idx = i
                break
        if end_idx is not None:
            fm_lines = lines[1:end_idx]
            body = "\n".join(lines[end_idx + 1:]).strip()
            current_list_key: Optional[str] = None
            for line in fm_lines:
                raw_line = line.strip()
                if not raw_line or raw_line.startswith("#"):
                    continue
                if raw_line.startswith("- ") and current_list_key is not None:
                    item_val = _parse_scalar_or_list(raw_line[2:].strip())
                    front_data.setdefault(current_list_key, [])
                    if isinstance(front_data[current_list_key], list):
                        front_data[current_list_key].append(item_val)
                    continue
                if ":" in raw_line:
                    key_part, val_part = raw_line.split(":", 1)
                    key = key_part.strip().lower()
                    val_str = val_part.strip()
                    if not val_str:
                        current_list_key = key
                        front_data[key] = []
                    else:
                        current_list_key = None
                        front_data[key] = _parse_scalar_or_list(val_str)

    return _clamp_and_finalize(front_data, body=body, raw_markdown=markdown or "")


def render_game_skill_markdown(parsed: dict[str, Any], body: Optional[str] = None) -> str:
    """Serialize a clamped game skill dict + Markdown body back to clean frontmatter Markdown."""
    finalized = _clamp_and_finalize(parsed, body=body if body is not None else str(parsed.get("body") or ""))
    fm_lines = [
        "---",
        f"game_id: {finalized['game_id']}",
        f"game_name: {finalized['game_name']}",
        f"genre: {finalized['genre']}",
        f"version: {finalized['version']}",
        f"audio_threshold_db: {finalized['audio_threshold_db']}",
        f"audio_min_gap_s: {finalized['audio_min_gap_s']}",
        f"max_raw_peaks_per_10m: {finalized['max_raw_peaks_per_10m']}",
        f"audio_weight: {finalized['audio_weight']}",
        f"motion_weight: {finalized['motion_weight']}",
        f"scene_weight: {finalized['scene_weight']}",
        f"reaction_weight: {finalized['reaction_weight']}",
        f"clip_pre_pad_s: {finalized['clip_pre_pad_s']}",
        f"clip_post_pad_s: {finalized['clip_post_pad_s']}",
        f"max_clips_per_30m: {finalized['max_clips_per_30m']}",
        f"kill_keywords: {json.dumps(finalized['kill_keywords'])}",
        f"fail_keywords: {json.dumps(finalized['fail_keywords'])}",
        f"hype_keywords: {json.dumps(finalized['hype_keywords'])}",
        "---",
    ]
    body_txt = finalized["body"] or f"# {finalized['game_name']} Clip Skill"
    return "\n".join(fm_lines) + "\n\n" + body_txt.strip() + "\n"


def _format_viral_pulse_section(viral_benchmark: Optional[dict]) -> str:
    if not viral_benchmark or not isinstance(viral_benchmark, dict):
        return ""
    lines = ["## Live Viral Pulse"]
    median_dur = viral_benchmark.get("median_duration_s")
    if median_dur:
        lines.append(f"- Target winning clip duration: ~{float(median_dur):.0f}s")
    hooks = viral_benchmark.get("top_hooks") or viral_benchmark.get("opening_hooks") or []
    if hooks:
        lines.append("- Proven opening hooks: " + "; ".join(str(h).strip() for h in hooks[:5] if str(h).strip()))
    hashtags = viral_benchmark.get("hashtags") or viral_benchmark.get("trending_hashtags") or []
    if hashtags:
        lines.append("- Active community tags: " + ", ".join(str(h).strip() for h in hashtags[:8] if str(h).strip()))
    summary = str(viral_benchmark.get("summary") or "").strip()
    if summary:
        lines.append(f"- Community trend note: {summary[:300]}")
    return "\n".join(lines) if len(lines) > 1 else ""


def _upsert_markdown_section(body: str, heading: str, section_md: str) -> str:
    """Replace an existing `## Heading` section or append it cleanly at the bottom."""
    if not section_md.strip():
        return body.strip()
    pattern = re.compile(
        rf"(^|\n){re.escape(heading)}\s*\n.*?(?=\n##\s|\Z)",
        flags=re.DOTALL,
    )
    if pattern.search(body):
        return pattern.sub(lambda m: (m.group(1) or "") + section_md.strip(), body, count=1).strip()
    base = body.strip()
    return (base + "\n\n" + section_md.strip()).strip() if base else section_md.strip()


def get_preset_game_skill(
    game_id: str,
    game_name: Optional[str] = None,
    viral_benchmark: Optional[dict] = None,
) -> dict[str, Any]:
    """Return deterministic genre preset skill (`markdown`, `parsed`, `source`)."""
    slug = _slugify_game_id(game_id)
    genre = _GAME_GENRE_ALIASES.get(slug, "generic")
    preset = _GENRE_PRESETS.get(genre, _GENRE_PRESETS["generic"])
    display = (game_name or "").strip() or _GAME_DISPLAY_NAMES.get(slug) or slug.replace("-", " ").title()

    params: dict[str, Any] = {
        "game_id": slug,
        "game_name": display,
        "genre": preset["genre"],
        "version": 1,
        "audio_threshold_db": preset["audio_threshold_db"],
        "audio_min_gap_s": preset["audio_min_gap_s"],
        "max_raw_peaks_per_10m": preset["max_raw_peaks_per_10m"],
        "audio_weight": preset["audio_weight"],
        "motion_weight": preset["motion_weight"],
        "scene_weight": preset["scene_weight"],
        "reaction_weight": preset["reaction_weight"],
        "clip_pre_pad_s": preset["clip_pre_pad_s"],
        "clip_post_pad_s": preset["clip_post_pad_s"],
        "max_clips_per_30m": preset["max_clips_per_30m"],
        "kill_keywords": list(preset["kill_keywords"]),
        "fail_keywords": list(preset["fail_keywords"]),
        "hype_keywords": list(preset["hype_keywords"]),
    }

    body_lines = [
        f"# {display} Clip Skill",
        "",
        "## Scoring Rubric",
        preset["rubric"],
        "",
        "## What Makes a Standalone Clip",
        f"- Clear {display} payoff combining decisive gameplay moments and authentic reaction.",
        "- Opens fast within 2 seconds without long lobby, queue, or dead-air buildup.",
        "- Avoid inflating isolated volume spikes or routine downtime.",
    ]
    body = "\n".join(body_lines)
    pulse_md = _format_viral_pulse_section(viral_benchmark)
    if pulse_md:
        body = _upsert_markdown_section(body, "## Live Viral Pulse", pulse_md)

    markdown = render_game_skill_markdown(params, body=body)
    parsed = parse_game_skill(markdown)
    return {
        "markdown": markdown,
        "parsed": parsed,
        "source": "preset",
    }


def _call_ollama_text(
    ollama_url: str,
    model_name: str,
    system_prompt: str,
    user_prompt: str,
    json_mode: bool = False,
    timeout_s: int = 60,
    cancel_event: Optional[threading.Event] = None,
) -> str:
    from .llm_scorer import _urlopen_cancellable

    base = ollama_url.rstrip("/")
    req_body: dict[str, Any] = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
        "think": False,
        "keep_alive": "2m",
        "options": {
            "num_ctx": 4096,
            "temperature": 0.25,
            "num_predict": 1100,
        },
    }
    if json_mode:
        req_body["format"] = "json"

    req = urllib.request.Request(
        f"{base}/api/chat",
        data=json.dumps(req_body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    raw = _urlopen_cancellable(req, timeout_s=timeout_s, cancel_event=cancel_event)
    data = json.loads(raw.decode("utf-8"))
    return str(data.get("message", {}).get("content") or "").strip()


def generate_game_skill(
    game_id: str,
    game_name: Optional[str] = None,
    ollama_url: Optional[str] = None,
    ollama_model: str = "qwen3:8b",
    viral_benchmark: Optional[dict] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """Generate a tailored Game Skill via local Ollama (Qwen3), falling back cleanly to preset."""
    preset = get_preset_game_skill(game_id, game_name, viral_benchmark=viral_benchmark)
    if not ollama_url:
        return preset

    from .gpu_gate import acquire_gpu_stage
    from .llm_scorer import _check_ollama_model

    model_name = _check_ollama_model(ollama_url, ollama_model)
    if not model_name:
        return preset

    slug = preset["parsed"]["game_id"]
    display = preset["parsed"]["game_name"]
    pulse_md = _format_viral_pulse_section(viral_benchmark)

    sys_prompt = (
        "You are an expert gaming video editor and clip-detection engineer. "
        "Generate a concise Game Skill Markdown document with YAML frontmatter between `---` markers "
        "followed by a clear scoring rubric tailored specifically to the game's mechanics and pacing."
    )
    user_prompt = (
        f"Create a Game Skill for {display} (game_id: {slug}).\n"
        f"Use this baseline as structural reference:\n\n{preset['markdown']}\n\n"
        "Requirements:\n"
        "- Output valid YAML frontmatter between `---` lines with all keys shown above.\n"
        "- Tune audio_threshold_db (-24..-8), audio_min_gap_s (3..12), max_raw_peaks_per_10m (8..35), "
        "audio_weight, motion_weight, scene_weight, reaction_weight (sum to 1.0), clip_pre_pad_s (2..14), "
        "clip_post_pad_s (2..10), max_clips_per_30m (4..24), and game-specific kill_keywords, fail_keywords, hype_keywords.\n"
        "- Keep version: 1.\n"
        "- Write a crisp Markdown body with `## Scoring Rubric` and `## What Makes a Standalone Clip`."
    )
    if pulse_md:
        user_prompt += f"\n- Incorporate these live community viral benchmarks:\n{pulse_md}\n"

    try:
        with acquire_gpu_stage("ollama", ollama_url=ollama_url, cancel_event=cancel_event):
            content = _call_ollama_text(
                ollama_url,
                model_name,
                sys_prompt,
                user_prompt,
                json_mode=False,
                timeout_s=75,
                cancel_event=cancel_event,
            )
    except InterruptedError:
        raise
    except Exception:
        return preset

    if not content or "---" not in content:
        return preset

    parsed = parse_game_skill(content)
    if len(parsed.get("body", "")) < 20:
        return preset

    parsed["game_id"] = slug
    parsed["game_name"] = display
    parsed["version"] = 1
    body = parsed["body"]
    if pulse_md:
        body = _upsert_markdown_section(body, "## Live Viral Pulse", pulse_md)

    markdown = render_game_skill_markdown(parsed, body=body)
    final_parsed = parse_game_skill(markdown)
    return {
        "markdown": markdown,
        "parsed": final_parsed,
        "source": "ollama",
    }


def _heuristic_evolve_skill(
    parsed: dict[str, Any],
    feedback_context: Optional[dict],
    new_version: int,
) -> tuple[dict[str, Any], str, str]:
    """Deterministically adjust weights/thresholds and summarize learned creator preferences."""
    updated = dict(parsed)
    updated["version"] = new_version
    fc = feedback_context or {}
    sw = fc.get("signal_weights") if isinstance(fc.get("signal_weights"), dict) else {}
    rejected = fc.get("rejected_examples") or []
    approved = fc.get("approved_examples") or []

    changes: list[str] = []

    weight_map = [
        ("audio_weight", "audio_scale", "audio"),
        ("motion_weight", "motion_scale", "motion"),
        ("scene_weight", "scene_scale", "scene"),
        ("reaction_weight", "reaction_scale", "reaction"),
    ]
    for w_key, s_key, label in weight_map:
        if s_key in sw:
            try:
                scale = _clamp(float(sw[s_key]), 0.55, 1.45)
                if abs(scale - 1.0) >= 0.05:
                    # Blend gently (50% step toward learned multiplier) to avoid oscillation
                    eff_scale = 1.0 + (scale - 1.0) * 0.5
                    updated[w_key] = max(0.02, float(updated.get(w_key, 0.25)) * eff_scale)
                    direction = "boosted" if scale > 1.0 else "reduced"
                    changes.append(f"{direction} {label} weight ({scale:.2f}x)")
            except (TypeError, ValueError):
                pass

    # Inspect rejection critiques for loud-noise or pacing issues
    rej_reasons = " ".join(str(r.get("written_reason") or "").lower() for r in rejected if isinstance(r, dict))
    audio_scale_val = float(sw.get("audio_scale", 1.0)) if isinstance(sw.get("audio_scale"), (int, float)) else 1.0
    if audio_scale_val < 0.85 or "loud noise" in rej_reasons or "just loud" in rej_reasons:
        updated["audio_threshold_db"] = _clamp(float(updated.get("audio_threshold_db", -17.0)) + 1.0, -24.0, -8.0)
        updated["audio_min_gap_s"] = _clamp(float(updated.get("audio_min_gap_s", 5.0)) + 0.5, 3.0, 12.0)
        changes.append("tightened audio peak threshold against loud-only noise")

    if "too long" in rej_reasons or "slow" in rej_reasons:
        updated["clip_pre_pad_s"] = _clamp(float(updated.get("clip_pre_pad_s", 6.0)) - 1.0, 2.0, 14.0)
        changes.append("shortened clip pre-padding for snappier hooks")

    _normalize_weights(updated)

    pref_lines = ["## Learned Creator Preferences", f"_Updated automatically in v{new_version}_"]
    if sw:
        parts = []
        for s_key, lbl in (("audio_scale", "Audio"), ("motion_scale", "Motion"), ("scene_scale", "Scene"), ("reaction_scale", "Reaction")):
            if s_key in sw:
                parts.append(f"{lbl} {float(sw[s_key]):.2f}x")
        if parts:
            pref_lines.append("- Learned signal calibration: " + ", ".join(parts))
    if rejected:
        pref_lines.append("- Avoid patterns from rejected clips:")
        for item in rejected[:5]:
            if isinstance(item, dict):
                reason = str(item.get("written_reason") or "Rejected by creator").strip()
                title = str(item.get("title") or "Clip").strip()
                pref_lines.append(f"  - Avoid: {title} ({reason})")
    if approved:
        pref_lines.append("- Favor patterns from approved clips:")
        for item in approved[:4]:
            if isinstance(item, dict):
                reason = str(item.get("written_reason") or "Approved by creator").strip()
                title = str(item.get("title") or "Clip").strip()
                pref_lines.append(f"  - Favor: {title} ({reason})")
    if len(pref_lines) == 2:
        pref_lines.append("- Calibrated from creator review feedback.")

    new_body = _upsert_markdown_section(
        str(updated.get("body") or ""),
        "## Learned Creator Preferences",
        "\n".join(pref_lines),
    )
    summary = (
        f"v{new_version}: " + "; ".join(changes)
        if changes
        else f"v{new_version}: Updated Learned Creator Preferences from {len(approved)} approved and {len(rejected)} rejected reviews."
    )
    return updated, new_body, summary


def evolve_game_skill(
    game_id: str,
    current_markdown: str,
    feedback_context: Optional[dict] = None,
    ollama_url: Optional[str] = None,
    ollama_model: str = "qwen3:8b",
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """Evolve a Game Skill from creator feedback via Qwen3 with deterministic heuristic fallback."""
    base_parsed = parse_game_skill(current_markdown) if (current_markdown or "").strip() else get_preset_game_skill(game_id)["parsed"]
    slug = _slugify_game_id(game_id or base_parsed.get("game_id"))
    base_parsed["game_id"] = slug
    new_version = int(base_parsed.get("version", 1)) + 1

    heur_params, heur_body, heur_summary = _heuristic_evolve_skill(base_parsed, feedback_context, new_version)

    if ollama_url:
        from .gpu_gate import acquire_gpu_stage
        from .llm_scorer import _check_ollama_model

        model_name = _check_ollama_model(ollama_url, ollama_model)
        if model_name:
            fc = feedback_context or {}
            sys_prompt = (
                "You refine per-game clip detection skills using real creator approval/rejection feedback. "
                "Respond ONLY with valid JSON containing keys: `frontmatter` (object with updated numeric "
                "weights/thresholds/keywords), `learned_preferences_md` (Markdown bullet points without heading), "
                "and `changes_summary` (1 concise sentence)."
            )
            user_prompt = (
                f"Current Game Skill for {base_parsed['game_name']} (v{base_parsed['version']}):\n"
                f"{current_markdown}\n\n"
                f"Creator Feedback Context:\n{json.dumps(fc, indent=2)[:3500]}\n\n"
                f"Target version: {new_version}. Adjust weights/thresholds conservatively within safe bounds, "
                "add useful game keywords if implied by approved clips, and summarize creator taste."
            )
            try:
                with acquire_gpu_stage("ollama", ollama_url=ollama_url, cancel_event=cancel_event):
                    content = _call_ollama_text(
                        ollama_url,
                        model_name,
                        sys_prompt,
                        user_prompt,
                        json_mode=True,
                        timeout_s=75,
                        cancel_event=cancel_event,
                    )
                if content:
                    merged_params = dict(heur_params)
                    body_out = heur_body
                    changes_summary = heur_summary
                    used_ollama = False

                    if content.lstrip().startswith("---"):
                        llm_parsed = parse_game_skill(content)
                        merged_params.update({k: v for k, v in llm_parsed.items() if k not in ("body", "raw_markdown")})
                        body_out = llm_parsed.get("body") or heur_body
                        if "## Learned Creator Preferences" not in body_out:
                            body_out = _upsert_markdown_section(
                                body_out,
                                "## Learned Creator Preferences",
                                heur_body.split("## Learned Creator Preferences", 1)[-1].strip()
                                if "## Learned Creator Preferences" in heur_body
                                else "## Learned Creator Preferences\n- Evolved from creator feedback.",
                            )
                        changes_summary = f"v{new_version}: Refined {base_parsed['game_name']} skill via {model_name}."
                        used_ollama = True
                    else:
                        obj = json.loads(content)
                        if isinstance(obj, dict):
                            fm_updates = obj.get("frontmatter")
                            if isinstance(fm_updates, dict):
                                for k, v in fm_updates.items():
                                    if k in _DEFAULT_PARAMS and k not in ("game_id", "game_name", "version"):
                                        merged_params[k] = v
                            pref_md = str(obj.get("learned_preferences_md") or "").strip()
                            if pref_md:
                                if not pref_md.startswith("## Learned Creator Preferences"):
                                    pref_md = f"## Learned Creator Preferences\n_Updated in v{new_version} via {model_name}_\n\n{pref_md}"
                                body_out = _upsert_markdown_section(base_parsed.get("body") or "", "## Learned Creator Preferences", pref_md)
                            summary_raw = str(obj.get("changes_summary") or "").strip()
                            if summary_raw:
                                changes_summary = summary_raw
                            used_ollama = True

                    if used_ollama:
                        merged_params["game_id"] = slug
                        merged_params["game_name"] = base_parsed["game_name"]
                        merged_params["version"] = new_version
                        markdown = render_game_skill_markdown(merged_params, body=body_out)
                        final_parsed = parse_game_skill(markdown)
                        return {
                            "markdown": markdown,
                            "parsed": final_parsed,
                            "version": final_parsed["version"],
                            "changes_summary": changes_summary,
                            "source": "ollama",
                        }
            except InterruptedError:
                raise
            except Exception:
                pass

    markdown = render_game_skill_markdown(heur_params, body=heur_body)
    final_parsed = parse_game_skill(markdown)
    return {
        "markdown": markdown,
        "parsed": final_parsed,
        "version": final_parsed["version"],
        "changes_summary": heur_summary,
        "source": "heuristic",
    }


# ── 4-Agent Circular Skill Revision Loop ─────────────────────────────────────

_APPROVED_GRADES = frozenset({
    "approved", "approve", "keep", "kept", "agree", "agreed",
    "good", "positive", "like", "liked", "up", "thumbs_up",
})
_REJECTED_GRADES = frozenset({
    "rejected", "reject", "skip", "skipped", "disagree", "disagreed",
    "bad", "negative", "dislike", "disliked", "down", "thumbs_down", "dismissed",
})

_SIGNAL_DIMENSIONS = ("audio", "motion", "scene", "reaction", "telemetry", "ocr")

_ACTION_KILL_HINTS = (
    "double kill", "triple kill", "quadra", "pentakill", "penta kill", "ace",
    "clutch", "headshot", "snipe", "squad wipe", "team wipe", "one tap",
    "baron", "dragon steal", "outplayed", "eliminated", "knocked", "victory",
    "chicken dinner", "wallbang", "flick", "1v3", "1v4", "1v5", "4k", "5k",
)
_ACTION_FAIL_HINTS = (
    "whiff", "whiffed", "choked", "throw", "int", "inting", "missed smite",
    "team flash", "third partied", "head eyes", "extract camped", "karma",
    "grey screen", "bled out", "mortdogged", "lowroll",
)
_ACTION_HYPE_HINTS = (
    "oh my god", "no way", "clip that", "let's go", "insane", "cracked",
    "sheesh", "clean", "huge", "holy", "we hit", "watch this",
)


def _classify_clip_grade(clip: dict[str, Any]) -> Optional[str]:
    if not isinstance(clip, dict):
        return None
    for key in ("decision", "user_decision", "status", "grade", "feedback_type", "verdict", "label_grade"):
        val = clip.get(key)
        if isinstance(val, str):
            low = val.strip().lower()
            if low in _APPROVED_GRADES:
                return "approved"
            if low in _REJECTED_GRADES:
                return "rejected"
    for bkey in ("approved", "is_approved"):
        if isinstance(clip.get(bkey), bool):
            return "approved" if clip[bkey] else "rejected"
    return None


def _unit_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
        if num != num or abs(num) == float("inf"):
            return None
        if num > 1.0 and num <= 100.0:
            num = num / 100.0
        return _clamp(num, 0.0, 1.0)
    except (TypeError, ValueError):
        return None


def _extract_clip_signal_vector(clip: dict[str, Any]) -> dict[str, float]:
    """Extract normalized [0.0, 1.0] signal strengths for audio, motion, scene, reaction, telemetry, ocr."""
    vec: dict[str, Optional[float]] = {k: None for k in _SIGNAL_DIMENSIONS}

    for container_key in ("signal_scores", "signal_profile"):
        prof = clip.get(container_key)
        if isinstance(prof, dict):
            for k in _SIGNAL_DIMENSIONS:
                if vec[k] is None and k in prof:
                    vec[k] = _unit_float(prof.get(k))
            if vec["telemetry"] is None and "medal" in prof:
                vec["telemetry"] = _unit_float(prof.get("medal"))
            if vec["reaction"] is None and "whisper" in prof:
                vec["reaction"] = _unit_float(prof.get("whisper"))

    for k in _SIGNAL_DIMENSIONS:
        if vec[k] is None:
            for alt in (f"{k}_score", f"{k}_strength", k):
                if alt in clip and not isinstance(clip[alt], (list, dict, str)):
                    val = _unit_float(clip.get(alt))
                    if val is not None:
                        vec[k] = val
                        break

    raw_signals = clip.get("signals")
    sig_set = {str(s).strip().lower() for s in raw_signals if str(s).strip()} if isinstance(raw_signals, (list, tuple)) else set()
    sig_summary = str(clip.get("signal_summary") or "").lower()

    if vec["audio"] is None:
        if "audio" in sig_set or "audio" in sig_summary or "loud" in sig_summary or "db" in sig_summary:
            vec["audio"] = 0.82
        else:
            vec["audio"] = 0.15

    if vec["motion"] is None:
        if "motion" in sig_set or "high motion" in sig_summary or "motion" in sig_summary:
            vec["motion"] = 0.82
        else:
            vec["motion"] = 0.15

    if vec["scene"] is None:
        if "scene" in sig_set or "scene" in sig_summary or "cut" in sig_summary:
            vec["scene"] = 0.80
        else:
            vec["scene"] = 0.15

    transcript = str(clip.get("transcript") or "").strip()
    if vec["reaction"] is None:
        if "reaction" in sig_set or "whisper" in sig_set or "reaction" in sig_summary:
            vec["reaction"] = 0.82
        elif len(transcript.split()) >= 3:
            vec["reaction"] = 0.65
        else:
            vec["reaction"] = 0.12

    if vec["telemetry"] is None:
        has_tel = (
            bool(clip.get("telemetry_events"))
            or bool(clip.get("medal_events"))
            or "telemetry" in sig_set
            or "medal" in sig_set
            or "telemetry" in sig_summary
            or "medal" in sig_summary
        )
        vec["telemetry"] = 1.0 if has_tel else 0.0

    ocr_flags = clip.get("ocr_flags") if isinstance(clip.get("ocr_flags"), dict) else {}
    ocr_text = str(clip.get("ocr_text") or "").strip()
    if vec["ocr"] is None:
        if ocr_flags.get("is_highlight_banner") or "ocr" in sig_set:
            vec["ocr"] = 1.0
        elif ocr_flags.get("is_non_gameplay"):
            vec["ocr"] = 0.0
        elif ocr_text:
            vec["ocr"] = 0.45
        else:
            vec["ocr"] = 0.0

    return {k: round(float(vec[k] if vec[k] is not None else 0.0), 4) for k in _SIGNAL_DIMENSIONS}


def _score_clip_with_skill(clip: dict[str, Any], params: dict[str, Any]) -> float:
    """Deterministic clip quality score in [0.0, 1.0] under a given Game Skill frontmatter."""
    vec = _extract_clip_signal_vector(clip)
    score = (
        float(params.get("audio_weight", 0.25)) * vec["audio"]
        + float(params.get("motion_weight", 0.30)) * vec["motion"]
        + float(params.get("scene_weight", 0.15)) * vec["scene"]
        + float(params.get("reaction_weight", 0.30)) * vec["reaction"]
    )

    text_blob = f"{clip.get('transcript') or ''} {clip.get('ocr_text') or ''}".lower()
    if text_blob.strip():
        kw_hit = False
        for lk in _LIST_KEYS:
            for kw in (params.get(lk) or []):
                if kw and kw in text_blob:
                    kw_hit = True
                    break
            if kw_hit:
                break
        if kw_hit:
            score += 0.08

    if vec["telemetry"] >= 0.5:
        score += 0.10

    ocr_flags = clip.get("ocr_flags") if isinstance(clip.get("ocr_flags"), dict) else {}
    if ocr_flags.get("is_highlight_banner"):
        score += 0.10
    elif ocr_flags.get("is_non_gameplay") and vec["telemetry"] < 0.5:
        score -= 0.25

    return round(_clamp(score, 0.0, 1.0), 4)


def _extract_json_object(raw: str) -> Optional[dict[str, Any]]:
    txt = (raw or "").strip()
    if not txt:
        return None
    fence_m = re.match(r"^```(?:json)?\s*\r?\n(.*?)\r?\n```\s*$", txt, flags=re.DOTALL | re.IGNORECASE)
    if fence_m:
        txt = fence_m.group(1).strip()
    try:
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else None
    except Exception:
        start = txt.find("{")
        end = txt.rfind("}")
        if start >= 0 and end > start:
            try:
                obj = json.loads(txt[start:end + 1])
                return obj if isinstance(obj, dict) else None
            except Exception:
                return None
        return None


def _run_agent_1_signal_auditor(
    current_parsed: dict[str, Any],
    feedback_summary: dict[str, Any],
    graded_clips: list[dict[str, Any]],
    ollama_url: Optional[str],
    model_name: Optional[str],
    cancel_event: Optional[threading.Event],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Agent 1: Analyze signal lift across approved vs rejected clips and propose clamped weights."""
    approved_vecs: list[dict[str, float]] = []
    rejected_vecs: list[dict[str, float]] = []
    rejected_reasons: list[str] = []

    for clip in graded_clips:
        grade = _classify_clip_grade(clip)
        if grade is None:
            continue
        vec = _extract_clip_signal_vector(clip)
        if grade == "approved":
            approved_vecs.append(vec)
        else:
            rejected_vecs.append(vec)
            reason = str(clip.get("written_reason") or clip.get("reason") or clip.get("feedback_reason") or "").strip()
            if reason:
                rejected_reasons.append(reason.lower())

    for ex in (feedback_summary.get("rejected_examples") or []):
        if isinstance(ex, dict):
            reason = str(ex.get("written_reason") or ex.get("reason") or "").strip()
            if reason:
                rejected_reasons.append(reason.lower())

    signal_lift: dict[str, dict[str, float]] = {}
    for sig in _SIGNAL_DIMENSIONS:
        app_mean = sum(v[sig] for v in approved_vecs) / len(approved_vecs) if approved_vecs else 0.0
        rej_mean = sum(v[sig] for v in rejected_vecs) / len(rejected_vecs) if rejected_vecs else 0.0
        lift = (app_mean - rej_mean) if (approved_vecs and rejected_vecs) else 0.0
        signal_lift[sig] = {
            "approved_mean": round(app_mean, 4),
            "rejected_mean": round(rej_mean, 4),
            "lift": round(lift, 4),
        }

    sw = feedback_summary.get("signal_weights") if isinstance(feedback_summary.get("signal_weights"), dict) else {}
    proposed: dict[str, Any] = {
        k: float(current_parsed.get(k, _DEFAULT_PARAMS[k]))
        for k in _WEIGHT_KEYS
    }
    proposed["audio_threshold_db"] = float(current_parsed.get("audio_threshold_db", _DEFAULT_PARAMS["audio_threshold_db"]))
    proposed["audio_min_gap_s"] = float(current_parsed.get("audio_min_gap_s", _DEFAULT_PARAMS["audio_min_gap_s"]))
    proposed["clip_pre_pad_s"] = float(current_parsed.get("clip_pre_pad_s", _DEFAULT_PARAMS["clip_pre_pad_s"]))

    weight_specs = (
        ("audio_weight", "audio", "audio_scale"),
        ("motion_weight", "motion", "motion_scale"),
        ("scene_weight", "scene", "scene_scale"),
        ("reaction_weight", "reaction", "reaction_scale"),
    )
    findings: list[str] = []
    for w_key, sig_key, scale_key in weight_specs:
        factor = 1.0
        lift_val = signal_lift[sig_key]["lift"]
        if approved_vecs and rejected_vecs and abs(lift_val) >= 0.05:
            factor *= _clamp(1.0 + lift_val * 1.15, 0.45, 1.75)
            direction = "positive" if lift_val > 0 else "negative"
            findings.append(f"{sig_key} shows {direction} lift ({lift_val:+.2f})")
        if scale_key in sw:
            try:
                sc = _clamp(float(sw[scale_key]), 0.55, 1.45)
                if abs(sc - 1.0) >= 0.05:
                    factor *= 1.0 + (sc - 1.0) * 0.55
            except (TypeError, ValueError):
                pass
        proposed[w_key] = _clamp(proposed[w_key] * factor, 0.05, 0.70)

    reasons_blob = " ".join(rejected_reasons)
    if (signal_lift["audio"]["lift"] < -0.15) or ("loud" in reasons_blob) or ("scream" in reasons_blob):
        proposed["audio_threshold_db"] = round(_clamp(proposed["audio_threshold_db"] + 1.0, -24.0, -8.0), 2)
        proposed["audio_min_gap_s"] = round(_clamp(proposed["audio_min_gap_s"] + 0.5, 3.0, 12.0), 2)
        findings.append("Tightened audio peak threshold to suppress loud-only false positives")
    if "too long" in reasons_blob or "slow" in reasons_blob or "dead air" in reasons_blob:
        proposed["clip_pre_pad_s"] = round(_clamp(proposed["clip_pre_pad_s"] - 1.0, 2.0, 14.0), 2)
        findings.append("Trimmed clip pre-padding for tighter hooks")

    _normalize_weights(proposed)

    used_llm = False
    summary = (
        f"Audited {len(approved_vecs)} approved and {len(rejected_vecs)} rejected clips; "
        + ("; ".join(findings[:3]) if findings else "maintained balanced signal weights.")
    )

    if ollama_url and model_name:
        sys_prompt = (
            "You are Agent 1 (Signal Auditor) in a 4-agent clip-detection skill revision loop. "
            "Given current YAML weights and approved-vs-rejected signal lift, propose refined weights "
            "that sum to 1.0 and concise audit findings. Respond ONLY with valid JSON: "
            '{"audio_weight": float, "motion_weight": float, "scene_weight": float, "reaction_weight": float, '
            '"audio_threshold_db": float, "findings": [str], "summary": str}'
        )
        user_prompt = json.dumps({
            "game_name": current_parsed["game_name"],
            "current_weights": {k: current_parsed[k] for k in _WEIGHT_KEYS},
            "deterministic_proposal": {k: proposed[k] for k in _WEIGHT_KEYS},
            "signal_lift": signal_lift,
            "approved_count": len(approved_vecs),
            "rejected_count": len(rejected_vecs),
            "feedback_signal_weights": sw,
        }, indent=2)
        try:
            raw = _call_ollama_text(
                ollama_url, model_name, sys_prompt, user_prompt,
                json_mode=True, timeout_s=45, cancel_event=cancel_event,
            )
            obj = _extract_json_object(raw)
            if obj:
                llm_weights_ok = False
                for w_key in _WEIGHT_KEYS:
                    if w_key in obj and not isinstance(obj[w_key], bool):
                        try:
                            val = float(obj[w_key])
                            if val == val and val >= 0.0:
                                proposed[w_key] = _clamp(val, 0.05, 0.75)
                                llm_weights_ok = True
                        except (TypeError, ValueError):
                            pass
                if llm_weights_ok:
                    _normalize_weights(proposed)
                if "audio_threshold_db" in obj and not isinstance(obj["audio_threshold_db"], bool):
                    try:
                        proposed["audio_threshold_db"] = round(_clamp(float(obj["audio_threshold_db"]), -24.0, -8.0), 2)
                    except (TypeError, ValueError):
                        pass
                if isinstance(obj.get("findings"), list):
                    llm_findings = [str(x).strip() for x in obj["findings"][:5] if str(x).strip()]
                    if llm_findings:
                        findings = llm_findings
                llm_sum = str(obj.get("summary") or "").strip()
                if llm_sum:
                    summary = llm_sum
                used_llm = True
        except InterruptedError:
            raise
        except Exception:
            pass

    agent_record = {
        "id": "signal_auditor",
        "name": "Signal Auditor",
        "status": "completed",
        "used_llm": used_llm,
        "summary": summary,
        "output": {
            "approved_count": len(approved_vecs),
            "rejected_count": len(rejected_vecs),
            "signal_lift": signal_lift,
            "proposed_weights": {k: proposed[k] for k in _WEIGHT_KEYS},
            "audio_threshold_db": proposed["audio_threshold_db"],
            "audio_min_gap_s": proposed["audio_min_gap_s"],
            "clip_pre_pad_s": proposed["clip_pre_pad_s"],
            "findings": findings,
        },
    }
    return proposed, agent_record


def _run_agent_2_context_critic(
    current_parsed: dict[str, Any],
    feedback_summary: dict[str, Any],
    graded_clips: list[dict[str, Any]],
    ollama_url: Optional[str],
    model_name: Optional[str],
    cancel_event: Optional[threading.Event],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Agent 2: Review transcripts, OCR text, and rejection reasons to propose clean keywords & FP rules."""
    kill_kws = _normalize_keywords(current_parsed.get("kill_keywords"), _DEFAULT_PARAMS["kill_keywords"])
    fail_kws = _normalize_keywords(current_parsed.get("fail_keywords"), _DEFAULT_PARAMS["fail_keywords"])
    hype_kws = _normalize_keywords(current_parsed.get("hype_keywords"), _DEFAULT_PARAMS["hype_keywords"])

    approved_texts: list[str] = []
    rejected_texts: list[str] = []
    reject_reasons: list[str] = []
    ocr_positive_hits: list[str] = []
    ocr_negative_hits: list[str] = []

    for clip in graded_clips:
        grade = _classify_clip_grade(clip)
        transcript = str(clip.get("transcript") or "").strip()
        ocr_text = str(clip.get("ocr_text") or "").strip()
        ocr_flags = clip.get("ocr_flags") if isinstance(clip.get("ocr_flags"), dict) else {}
        reason = str(clip.get("written_reason") or clip.get("reason") or clip.get("feedback_reason") or "").strip()

        if grade == "approved":
            if transcript:
                approved_texts.append(transcript)
            if ocr_text:
                approved_texts.append(ocr_text)
            for hit in (ocr_flags.get("positive_hits") or []):
                ocr_positive_hits.append(str(hit))
        elif grade == "rejected":
            if transcript:
                rejected_texts.append(transcript)
            if ocr_text:
                rejected_texts.append(ocr_text)
            if reason:
                reject_reasons.append(reason)
            for hit in (ocr_flags.get("negative_hits") or []):
                ocr_negative_hits.append(str(hit))

    for ex in (feedback_summary.get("rejected_examples") or []):
        if isinstance(ex, dict):
            r = str(ex.get("written_reason") or ex.get("reason") or "").strip()
            if r:
                reject_reasons.append(r)

    def _append_clean(target: list[str], candidates: list[str]) -> list[str]:
        existing = set(target)
        added: list[str] = []
        for raw in candidates:
            clean = sanitize_keyword(raw)
            if clean and clean not in existing and len(target) < 40:
                existing.add(clean)
                target.append(clean)
                added.append(clean)
        return added

    approved_blob = " ".join(approved_texts).lower()
    add_kill_cands = list(ocr_positive_hits) + [kw for kw in _ACTION_KILL_HINTS if kw in approved_blob]
    add_fail_cands = [kw for kw in _ACTION_FAIL_HINTS if kw in approved_blob]
    add_hype_cands = [kw for kw in _ACTION_HYPE_HINTS if kw in approved_blob]

    false_positive_rules: list[str] = []
    reasons_blob = (" ".join(reject_reasons) + " " + " ".join(rejected_texts) + " " + " ".join(ocr_negative_hits)).lower()
    fp_rule_checks = (
        (("killcam", "spectating", "replay"), "Suppress killcam, replay, and spectating HUD banners."),
        (("loading", "lobby", "matchmaking", "queue", "main menu"), "Skip loading screens, lobbies, queues, and menu downtime."),
        (("loud", "scream", "noise", "mic peak"), "Do not promote loud audio spikes without gameplay or comedic payoff."),
        (("dead air", "quiet", "nothing happened", "boring", "no speech"), "Downrank clips with dead air or no meaningful speech/action."),
        (("too long", "slow", "cut late", "rambling"), "Tighten clip start/end bounds around the decisive moment."),
        (("grey screen", "death screen", "respawn"), "Penalize post-death grey-screen ranting unless genuinely comedic."),
    )
    for triggers, rule in fp_rule_checks:
        if any(t in reasons_blob for t in triggers):
            false_positive_rules.append(rule)

    used_llm = False
    summary = ""

    if ollama_url and model_name:
        sys_prompt = (
            "You are Agent 2 (Context & Transcript Critic) in a 4-agent skill revision loop. "
            "Review approved/rejected transcripts, HUD OCR text, and creator reject reasons. "
            "Propose ONLY clean, short gaming keywords (STRICTLY <= 3 words, <= 24 chars, lowercase, "
            "no punctuation, no sentence fragments) and concise false-positive rules. "
            "Respond ONLY with valid JSON: "
            '{"add_kill_keywords": [str], "add_fail_keywords": [str], "add_hype_keywords": [str], '
            '"remove_keywords": [str], "false_positive_rules": [str], "summary": str}'
        )
        user_prompt = json.dumps({
            "game_name": current_parsed["game_name"],
            "current_keywords": {
                "kill_keywords": kill_kws[:20],
                "fail_keywords": fail_kws[:20],
                "hype_keywords": hype_kws[:20],
            },
            "approved_snippets": approved_texts[:8],
            "rejected_snippets": rejected_texts[:8],
            "reject_reasons": reject_reasons[:10],
            "ocr_positive_hits": ocr_positive_hits[:10],
            "ocr_negative_hits": ocr_negative_hits[:10],
        }, indent=2)
        try:
            raw = _call_ollama_text(
                ollama_url, model_name, sys_prompt, user_prompt,
                json_mode=True, timeout_s=45, cancel_event=cancel_event,
            )
            obj = _extract_json_object(raw)
            if obj:
                if isinstance(obj.get("add_kill_keywords"), list):
                    add_kill_cands.extend(str(x) for x in obj["add_kill_keywords"])
                if isinstance(obj.get("add_fail_keywords"), list):
                    add_fail_cands.extend(str(x) for x in obj["add_fail_keywords"])
                if isinstance(obj.get("add_hype_keywords"), list):
                    add_hype_cands.extend(str(x) for x in obj["add_hype_keywords"])
                if isinstance(obj.get("remove_keywords"), list):
                    remove_set = {str(x).strip().lower() for x in obj["remove_keywords"] if str(x).strip()}
                    if remove_set:
                        kill_kws = [k for k in kill_kws if k not in remove_set] or list(_DEFAULT_PARAMS["kill_keywords"])
                        fail_kws = [k for k in fail_kws if k not in remove_set] or list(_DEFAULT_PARAMS["fail_keywords"])
                        hype_kws = [k for k in hype_kws if k not in remove_set] or list(_DEFAULT_PARAMS["hype_keywords"])
                if isinstance(obj.get("false_positive_rules"), list):
                    for r in obj["false_positive_rules"][:6]:
                        rs = " ".join(str(r or "").split()).strip()
                        if rs and rs not in false_positive_rules:
                            false_positive_rules.append(rs[:180])
                summary = str(obj.get("summary") or "").strip()
                used_llm = True
        except InterruptedError:
            raise
        except Exception:
            pass

    added_kill = _append_clean(kill_kws, add_kill_cands)
    added_fail = _append_clean(fail_kws, add_fail_cands)
    added_hype = _append_clean(hype_kws, add_hype_cands)

    if not summary:
        total_added = len(added_kill) + len(added_fail) + len(added_hype)
        summary = (
            f"Sanitized keywords (+{total_added} clean terms) and distilled "
            f"{len(false_positive_rules)} false-positive guardrail(s) from {len(reject_reasons)} critique(s)."
        )

    payload = {
        "kill_keywords": kill_kws,
        "fail_keywords": fail_kws,
        "hype_keywords": hype_kws,
        "false_positive_rules": false_positive_rules,
    }
    agent_record = {
        "id": "context_critic",
        "name": "Context & Transcript Critic",
        "status": "completed",
        "used_llm": used_llm,
        "summary": summary,
        "output": {
            "added_kill_keywords": added_kill,
            "added_fail_keywords": added_fail,
            "added_hype_keywords": added_hype,
            "false_positive_rules": false_positive_rules,
            "reject_reasons_reviewed": len(reject_reasons),
        },
    }
    return payload, agent_record


def _run_agent_3_rubric_architect(
    current_parsed: dict[str, Any],
    new_version: int,
    agent1_params: dict[str, Any],
    agent2_payload: dict[str, Any],
    agent1_record: dict[str, Any],
    agent2_record: dict[str, Any],
    ollama_url: Optional[str],
    model_name: Optional[str],
    cancel_event: Optional[threading.Event],
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Agent 3: Synthesize Agents 1 & 2 into a complete clamped proposed_markdown skill."""
    proposed_params = dict(current_parsed)
    proposed_params["version"] = new_version
    for k in _WEIGHT_KEYS:
        proposed_params[k] = agent1_params[k]
    for k in ("audio_threshold_db", "audio_min_gap_s", "clip_pre_pad_s"):
        if k in agent1_params:
            proposed_params[k] = agent1_params[k]
    for lk in _LIST_KEYS:
        proposed_params[lk] = list(agent2_payload[lk])

    pref_lines = [
        "## Learned Creator Preferences",
        f"_Revised in v{new_version} via 4-Agent Skill Revision Loop_",
        (
            f"- Signal weights: audio {proposed_params['audio_weight']:.2f}, "
            f"motion {proposed_params['motion_weight']:.2f}, "
            f"scene {proposed_params['scene_weight']:.2f}, "
            f"reaction {proposed_params['reaction_weight']:.2f}."
        ),
    ]
    for finding in (agent1_record["output"].get("findings") or [])[:4]:
        pref_lines.append(f"- Signal audit: {finding}")
    for rule in (agent2_payload.get("false_positive_rules") or [])[:5]:
        pref_lines.append(f"- False-positive rule: {rule}")

    learned_section = "\n".join(pref_lines)
    used_llm = False
    summary = f"Synthesized v{new_version} skill frontmatter and Learned Creator Preferences rubric."

    if ollama_url and model_name:
        sys_prompt = (
            "You are Agent 3 (Rubric Architect) in a 4-agent skill revision loop. "
            "Write crisp Markdown bullet points (no heading) for the `## Learned Creator Preferences` "
            "section synthesizing Agent 1's weight changes and Agent 2's false-positive rules. "
            'Respond ONLY with valid JSON: {"learned_preferences_md": str, "summary": str}'
        )
        user_prompt = json.dumps({
            "game_name": current_parsed["game_name"],
            "new_version": new_version,
            "agent1_summary": agent1_record["summary"],
            "agent1_weights": agent1_record["output"]["proposed_weights"],
            "agent2_summary": agent2_record["summary"],
            "false_positive_rules": agent2_payload["false_positive_rules"],
        }, indent=2)
        try:
            raw = _call_ollama_text(
                ollama_url, model_name, sys_prompt, user_prompt,
                json_mode=True, timeout_s=45, cancel_event=cancel_event,
            )
            obj = _extract_json_object(raw)
            if obj:
                pref_md = str(obj.get("learned_preferences_md") or "").strip()
                if pref_md:
                    if not pref_md.startswith("## Learned Creator Preferences"):
                        learned_section = (
                            f"## Learned Creator Preferences\n"
                            f"_Revised in v{new_version} via 4-Agent Skill Revision Loop ({model_name})_\n\n"
                            f"{pref_md}"
                        )
                    else:
                        learned_section = pref_md
                llm_sum = str(obj.get("summary") or "").strip()
                if llm_sum:
                    summary = llm_sum
                used_llm = True
        except InterruptedError:
            raise
        except Exception:
            pass

    new_body = _upsert_markdown_section(
        str(current_parsed.get("body") or ""),
        "## Learned Creator Preferences",
        learned_section,
    )
    proposed_markdown = render_game_skill_markdown(proposed_params, body=new_body)
    proposed_parsed = parse_game_skill(proposed_markdown)

    agent_record = {
        "id": "rubric_architect",
        "name": "Rubric Architect",
        "status": "completed",
        "used_llm": used_llm,
        "summary": summary,
        "output": {
            "proposed_version": proposed_parsed["version"],
            "body_length": len(proposed_parsed.get("body") or ""),
            "has_learned_preferences": "## Learned Creator Preferences" in proposed_markdown,
        },
    }
    return proposed_markdown, proposed_parsed, agent_record


def _is_death_or_lobby_clip(clip: dict[str, Any]) -> bool:
    ocr_flags = clip.get("ocr_flags") if isinstance(clip.get("ocr_flags"), dict) else {}
    vs = clip.get("visual_state") if isinstance(clip.get("visual_state"), dict) else {}
    if ocr_flags.get("is_death_screen") or ocr_flags.get("is_non_gameplay"):
        return True
    if vs.get("is_death_screen") or vs.get("is_static_lobby"):
        return True
    try:
        if float(vs.get("gray_death_ratio", 0.0)) >= 0.55:
            return True
    except (TypeError, ValueError):
        pass
    return False


def _oof_calibrate_scores(
    raw_scores: list[float],
    labels: list[int],
    groups: list[str],
) -> tuple[list[float], str]:
    """Compute out-of-fold calibrated probabilities using Grouped CV (by source_video) or Stratified fallback."""
    import numpy as np
    from scipy.optimize import minimize
    from sklearn.model_selection import StratifiedGroupKFold, StratifiedKFold

    n = len(labels)
    y = np.asarray(labels, dtype=np.float64)
    s = np.asarray(raw_scores, dtype=np.float64)
    if n < 4 or len(np.unique(y)) < 2:
        return [float(x) for x in s], "in_sample_small_n"

    splits: list[tuple[np.ndarray, np.ndarray]] = []
    strategy = "in_sample_small_n"

    unique_groups = {g for g in groups if g}
    if len(unique_groups) >= 2 and all(bool(g) for g in groups):
        n_splits = min(5, len(unique_groups))
        try:
            sgkf = StratifiedGroupKFold(n_splits=n_splits)
            cand_splits = list(sgkf.split(s[:, None], y.astype(int), groups))
            valid = [(tr, va) for tr, va in cand_splits if len(np.unique(y[tr])) >= 2 and len(va) > 0]
            if len(valid) >= 2:
                splits = valid
                strategy = "grouped_cv"
        except Exception:
            splits = []

    if not splits:
        min_cls = int(min(np.sum(y == 0), np.sum(y == 1)))
        if min_cls >= 2:
            n_splits = min(5, min_cls)
            skf = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=42)
            splits = list(skf.split(s[:, None], y.astype(int)))
            strategy = "stratified_cv"

    if not splits:
        return [float(x) for x in s], "in_sample_small_n"

    oof = np.copy(s)
    for tr, va in splits:
        if len(np.unique(y[tr])) < 2 or float(np.std(s[tr])) < 1e-8:
            oof[va] = np.clip(s[va], 0.0, 1.0)
            continue

        s_tr, y_tr = s[tr], y[tr]

        def _loss(ab: np.ndarray) -> float:
            z = np.clip(ab[0] * s_tr + ab[1], -25.0, 25.0)
            return float(np.mean(np.logaddexp(0.0, z) - y_tr * z)) + 0.05 * ((ab[0] - 4.0) ** 2 + (ab[1] + 2.0) ** 2)

        res = minimize(_loss, np.array([4.0, -2.0]), method="L-BFGS-B", bounds=[(0.1, 15.0), (-10.0, 10.0)])
        z_va = np.clip(res.x[0] * s[va] + res.x[1], -25.0, 25.0)
        oof[va] = 1.0 / (1.0 + np.exp(-z_va))

    return [round(float(x), 6) for x in oof], strategy


def _run_agent_4_accuracy_judge(
    current_parsed: dict[str, Any],
    proposed_parsed: dict[str, Any],
    graded_clips: list[dict[str, Any]],
    ollama_url: Optional[str],
    model_name: Optional[str],
    cancel_event: Optional[threading.Event],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Agent 4: Grouped-CV backtest of current vs proposed YAML weights with hard Go/No-Go gate."""
    from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

    threshold = 0.50
    evaluated = 0
    before_correct = 0
    after_correct = 0
    before_scores: list[float] = []
    after_scores: list[float] = []
    labels: list[int] = []
    groups: list[str] = []
    death_flags: list[bool] = []

    for clip in graded_clips:
        grade = _classify_clip_grade(clip)
        if grade is None:
            continue
        evaluated += 1
        want_approved = grade == "approved"
        s_before = _score_clip_with_skill(clip, current_parsed)
        s_after = _score_clip_with_skill(clip, proposed_parsed)
        before_scores.append(s_before)
        after_scores.append(s_after)
        labels.append(1 if want_approved else 0)
        groups.append(str(clip.get("source_video") or clip.get("video_path") or "").strip())
        death_flags.append(_is_death_or_lobby_clip(clip))
        if (s_before >= threshold) == want_approved:
            before_correct += 1
        if (s_after >= threshold) == want_approved:
            after_correct += 1

    before_oof_roc_auc: Optional[float] = None
    after_oof_roc_auc: Optional[float] = None
    roc_auc_delta: Optional[float] = None
    before_pr_auc: Optional[float] = None
    after_pr_auc: Optional[float] = None
    before_brier: Optional[float] = None
    after_brier: Optional[float] = None
    before_death_fpr = 0.0
    after_death_fpr = 0.0
    cv_strategy = "no_data"

    if evaluated > 0:
        before_pct = round((before_correct / evaluated) * 100.0, 1)
        after_pct = round((after_correct / evaluated) * 100.0, 1)
        delta_pct = round(after_pct - before_pct, 1)

        oof_before, cv_strategy = _oof_calibrate_scores(before_scores, labels, groups)
        oof_after, _ = _oof_calibrate_scores(after_scores, labels, groups)

        if len(set(labels)) >= 2:
            before_oof_roc_auc = round(float(roc_auc_score(labels, oof_before)), 4)
            after_oof_roc_auc = round(float(roc_auc_score(labels, oof_after)), 4)
            roc_auc_delta = round(after_oof_roc_auc - before_oof_roc_auc, 4)
            before_pr_auc = round(float(average_precision_score(labels, oof_before)), 4)
            after_pr_auc = round(float(average_precision_score(labels, oof_after)), 4)

        before_brier = round(float(brier_score_loss(labels, oof_before)), 4)
        after_brier = round(float(brier_score_loss(labels, oof_after)), 4)

        death_neg_indices = [i for i, (is_d, y_i) in enumerate(zip(death_flags, labels)) if is_d and y_i == 0]
        if death_neg_indices:
            before_death_fpr = round(
                sum(1 for i in death_neg_indices if before_scores[i] >= threshold) / float(len(death_neg_indices)),
                4,
            )
            after_death_fpr = round(
                sum(1 for i in death_neg_indices if after_scores[i] >= threshold) / float(len(death_neg_indices)),
                4,
            )

        gate_reasons: list[str] = []
        if (
            before_oof_roc_auc is not None
            and after_oof_roc_auc is not None
            and after_oof_roc_auc < before_oof_roc_auc - 0.005
        ):
            gate_reasons.append(
                f"OOF ROC-AUC regressed ({before_oof_roc_auc:.4f} -> {after_oof_roc_auc:.4f})"
            )
        if delta_pct < 0.0:
            gate_reasons.append(
                f"Accuracy regressed ({before_pct:.1f}% -> {after_pct:.1f}%)"
            )
        if (
            before_brier is not None
            and after_brier is not None
            and after_brier > before_brier + 0.025
        ):
            gate_reasons.append(
                f"Brier calibration regressed ({before_brier:.4f} -> {after_brier:.4f})"
            )
        if after_death_fpr > before_death_fpr + 0.01:
            gate_reasons.append(
                f"Death/lobby false-positive rate increased ({before_death_fpr:.2%} -> {after_death_fpr:.2%})"
            )

        gate_passed = len(gate_reasons) == 0
        if gate_passed:
            gate_reasons.append("Passed grouped-CV Go/No-Go regression gate")

        if not gate_passed:
            verdict = "regressed"
        elif (roc_auc_delta is not None and roc_auc_delta > 0.005) or delta_pct > 0.0:
            verdict = "improved"
        else:
            verdict = "neutral"
    else:
        before_pct = 0.0
        after_pct = 0.0
        delta_pct = 0.0
        verdict = "no_data"
        gate_passed = True
        gate_reasons = ["No graded clips supplied; passed static schema and hygiene checks"]

    backtest = {
        "before_accuracy_pct": before_pct,
        "after_accuracy_pct": after_pct,
        "delta_pct": delta_pct,
        "evaluated_clips": evaluated,
        "before_correct": before_correct,
        "after_correct": after_correct,
        "before_oof_roc_auc": before_oof_roc_auc,
        "after_oof_roc_auc": after_oof_roc_auc,
        "roc_auc_delta": roc_auc_delta,
        "before_pr_auc": before_pr_auc,
        "after_pr_auc": after_pr_auc,
        "before_brier": before_brier,
        "after_brier": after_brier,
        "before_death_fpr": before_death_fpr,
        "after_death_fpr": after_death_fpr,
        "cv_strategy": cv_strategy,
        "gate_passed": gate_passed,
        "gate_reasons": gate_reasons,
        "verdict": verdict,
    }

    used_llm = False
    if evaluated == 0:
        summary = "No graded clips supplied for backtest; proposed revision passed static schema and hygiene checks."
    else:
        auc_txt = (
            f", OOF ROC-AUC {before_oof_roc_auc:.3f}->{after_oof_roc_auc:.3f}"
            if (before_oof_roc_auc is not None and after_oof_roc_auc is not None)
            else ""
        )
        summary = (
            f"Backtested {evaluated} graded clip(s) ({cv_strategy}): accuracy {before_pct:.1f}% -> {after_pct:.1f}% "
            f"({delta_pct:+.1f}%){auc_txt}, gate_passed={gate_passed} (verdict: {verdict})."
        )

    if ollama_url and model_name and evaluated > 0:
        sys_prompt = (
            "You are Agent 4 (Backtest Accuracy Judge). Summarize the exact backtest metrics in 1 concise sentence "
            "without altering any numbers. Respond ONLY with valid JSON: {\"summary\": str}"
        )
        user_prompt = json.dumps({
            "game_name": proposed_parsed["game_name"],
            "backtest": backtest,
        }, indent=2)
        try:
            raw = _call_ollama_text(
                ollama_url, model_name, sys_prompt, user_prompt,
                json_mode=True, timeout_s=30, cancel_event=cancel_event,
            )
            obj = _extract_json_object(raw)
            if obj and str(obj.get("summary") or "").strip():
                summary = str(obj["summary"]).strip()
                used_llm = True
        except InterruptedError:
            raise
        except Exception:
            pass

    agent_record = {
        "id": "accuracy_judge",
        "name": "Backtest Accuracy Judge",
        "status": "completed",
        "used_llm": used_llm,
        "summary": summary,
        "output": dict(backtest),
    }
    return backtest, agent_record


def run_agentic_skill_revision(
    game_id: str,
    current_markdown: str,
    feedback_summary: Optional[dict] = None,
    graded_clips: Optional[list[dict]] = None,
    ollama_url: Optional[str] = None,
    ollama_model: str = "qwen3:8b",
    cancel_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """Run the 4-Agent Circular Skill Revision Loop (Signal Auditor -> Context Critic ->
    Rubric Architect -> Backtest Accuracy Judge) with local Ollama or deterministic fallback."""
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Cancelled by user")

    if (current_markdown or "").strip():
        current_parsed = parse_game_skill(current_markdown)
        slug = _slugify_game_id(game_id or current_parsed.get("game_id"))
        current_parsed["game_id"] = slug
        normalized_current_md = render_game_skill_markdown(current_parsed)
        current_parsed = parse_game_skill(normalized_current_md)
    else:
        preset = get_preset_game_skill(game_id)
        current_parsed = preset["parsed"]
        slug = current_parsed["game_id"]
        normalized_current_md = preset["markdown"]

    current_version = int(current_parsed.get("version", 1))
    proposed_version = current_version + 1
    fb = dict(feedback_summary) if isinstance(feedback_summary, dict) else {}
    clips_list = [c for c in (graded_clips or []) if isinstance(c, dict)]

    resolved_model: Optional[str] = None
    if ollama_url:
        from .llm_scorer import _check_ollama_model
        resolved_model = _check_ollama_model(ollama_url, ollama_model)

    def _run_pipeline() -> dict[str, Any]:
        agent1_params, agent1_rec = _run_agent_1_signal_auditor(
            current_parsed, fb, clips_list, ollama_url, resolved_model, cancel_event,
        )
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")

        agent2_payload, agent2_rec = _run_agent_2_context_critic(
            current_parsed, fb, clips_list, ollama_url, resolved_model, cancel_event,
        )
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")

        proposed_md, proposed_parsed, agent3_rec = _run_agent_3_rubric_architect(
            current_parsed, proposed_version, agent1_params, agent2_payload,
            agent1_rec, agent2_rec, ollama_url, resolved_model, cancel_event,
        )
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")

        backtest, agent4_rec = _run_agent_4_accuracy_judge(
            current_parsed, proposed_parsed, clips_list, ollama_url, resolved_model, cancel_event,
        )

        weight_diff: dict[str, dict[str, float]] = {}
        for wk in _WEIGHT_KEYS:
            b = round(float(current_parsed.get(wk, 0.0)), 4)
            a = round(float(proposed_parsed.get(wk, 0.0)), 4)
            weight_diff[wk] = {"before": b, "after": a, "delta": round(a - b, 4)}

        keyword_diff: dict[str, dict[str, list[str]]] = {}
        for lk in _LIST_KEYS:
            before_set = set(current_parsed.get(lk) or [])
            after_set = set(proposed_parsed.get(lk) or [])
            keyword_diff[lk] = {
                "added": sorted(after_set - before_set),
                "removed": sorted(before_set - after_set),
            }

        agents = [agent1_rec, agent2_rec, agent3_rec, agent4_rec]
        used_llm = any(bool(a.get("used_llm")) for a in agents)

        return {
            "game_id": slug,
            "current_version": current_version,
            "proposed_version": int(proposed_parsed.get("version", proposed_version)),
            "current_markdown": normalized_current_md,
            "proposed_markdown": proposed_md,
            "weight_diff": weight_diff,
            "keyword_diff": keyword_diff,
            "agents": agents,
            "backtest": backtest,
            "used_llm": used_llm,
        }

    if ollama_url and resolved_model:
        from .gpu_gate import acquire_gpu_stage
        with acquire_gpu_stage("ollama", ollama_url=ollama_url, cancel_event=cancel_event):
            return _run_pipeline()
    return _run_pipeline()
