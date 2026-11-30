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


def _normalize_keywords(items: Any, fallback: list[str]) -> list[str]:
    if not isinstance(items, (list, tuple)):
        return list(fallback)
    out: list[str] = []
    seen: set[str] = set()
    for x in items:
        s = str(x).strip().strip("\"'").lower()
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
