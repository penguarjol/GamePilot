"""Zero-key native meme texts, reaction badges, and local media asset discovery."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

_STICKER_EXTS = {".gif", ".webp", ".png"}
_AUDIO_EXTS = {".mp3", ".wav", ".ogg"}
_VFX_EXTS = {".mov", ".webm", ".mp4", ".gif"}


NATIVE_MEME_TEXTS: list[dict] = [
    {
        "id": "wait_for_it",
        "text": "WAIT FOR IT",
        "primary_hex": "#FACC15",
        "outline_hex": "#000000",
        "ass_primary": "&H0015CCFA",
        "ass_outline": "&H00000000",
        "font_size": 72,
        "animation": "pop",
        "default_duration_s": 1.8,
        "category": "buildup",
    },
    {
        "id": "cooked",
        "text": "COOKED",
        "primary_hex": "#FF4D4F",
        "outline_hex": "#000000",
        "ass_primary": "&H004F4DFF",
        "ass_outline": "&H00000000",
        "font_size": 84,
        "animation": "slam",
        "default_duration_s": 1.8,
        "category": "fail",
    },
    {
        "id": "clutch",
        "text": "CLUTCH",
        "primary_hex": "#22C55E",
        "outline_hex": "#000000",
        "ass_primary": "&H005EC522",
        "ass_outline": "&H00000000",
        "font_size": 84,
        "animation": "pop",
        "default_duration_s": 1.8,
        "category": "hype",
    },
    {
        "id": "no_way",
        "text": "NO WAY",
        "primary_hex": "#38BDF8",
        "outline_hex": "#000000",
        "ass_primary": "&H00F8BD38",
        "ass_outline": "&H00000000",
        "font_size": 82,
        "animation": "pop",
        "default_duration_s": 1.8,
        "category": "reaction",
    },
    {
        "id": "rip",
        "text": "RIP",
        "primary_hex": "#E2E8F0",
        "outline_hex": "#1E293B",
        "ass_primary": "&H00F0E8E2",
        "ass_outline": "&H003B291E",
        "font_size": 88,
        "animation": "slam",
        "default_duration_s": 1.8,
        "category": "fail",
    },
    {
        "id": "1v9",
        "text": "1V9",
        "primary_hex": "#F97316",
        "outline_hex": "#000000",
        "ass_primary": "&H001673F9",
        "ass_outline": "&H00000000",
        "font_size": 90,
        "animation": "slam",
        "default_duration_s": 1.8,
        "category": "hype",
    },
    {
        "id": "instant_karma",
        "text": "INSTANT KARMA",
        "primary_hex": "#FB7185",
        "outline_hex": "#000000",
        "ass_primary": "&H008571FB",
        "ass_outline": "&H00000000",
        "font_size": 68,
        "animation": "pop",
        "default_duration_s": 1.8,
        "category": "comedy",
    },
    {
        "id": "bro_really_thought",
        "text": "BRO REALLY THOUGHT",
        "primary_hex": "#FFFFFF",
        "outline_hex": "#000000",
        "ass_primary": "&H00FFFFFF",
        "ass_outline": "&H00000000",
        "font_size": 62,
        "animation": "pop",
        "default_duration_s": 1.8,
        "category": "comedy",
    },
    {
        "id": "gg_ez",
        "text": "GG EZ",
        "primary_hex": "#A855F7",
        "outline_hex": "#000000",
        "ass_primary": "&H00F755A8",
        "ass_outline": "&H00000000",
        "font_size": 84,
        "animation": "pop",
        "default_duration_s": 1.8,
        "category": "hype",
    },
    {
        "id": "what",
        "text": "WHAT?!",
        "primary_hex": "#FDE047",
        "outline_hex": "#000000",
        "ass_primary": "&H0047E0FD",
        "ass_outline": "&H00000000",
        "font_size": 86,
        "animation": "slam",
        "default_duration_s": 1.8,
        "category": "reaction",
    },
]


NATIVE_BADGES: list[dict] = [
    {
        "id": "skull",
        "name": "SKULL",
        "label": "SKULL",
        "display_text": "[X_X] SKULL",
        "primary_hex": "#F8FAFC",
        "bg_hex": "#1E293B",
        "ass_primary": "&H00FCFAF8",
        "ass_back": "&H503B291E",
        "category": "fail",
    },
    {
        "id": "crown",
        "name": "CROWN",
        "label": "CROWN",
        "display_text": "★ CROWN ★",
        "primary_hex": "#FACC15",
        "bg_hex": "#422006",
        "ass_primary": "&H0015CCFA",
        "ass_back": "&H50062042",
        "category": "hype",
    },
    {
        "id": "fire",
        "name": "FIRE",
        "label": "FIRE",
        "display_text": "▲ ON FIRE ▲",
        "primary_hex": "#FB923C",
        "bg_hex": "#431407",
        "ass_primary": "&H003C92FB",
        "ass_back": "&H50071443",
        "category": "hype",
    },
    {
        "id": "100",
        "name": "100",
        "label": "100",
        "display_text": "100%",
        "primary_hex": "#EF4444",
        "bg_hex": "#450A0A",
        "ass_primary": "&H004444EF",
        "ass_back": "&H500A0A45",
        "category": "reaction",
    },
    {
        "id": "rip",
        "name": "RIP",
        "label": "RIP",
        "display_text": "† RIP †",
        "primary_hex": "#CBD5E1",
        "bg_hex": "#0F172A",
        "ass_primary": "&H00E1D5CB",
        "ass_back": "&H502A170F",
        "category": "fail",
    },
    {
        "id": "clutch",
        "name": "CLUTCH",
        "label": "CLUTCH",
        "display_text": "◆ CLUTCH ◆",
        "primary_hex": "#4ADE80",
        "bg_hex": "#052E16",
        "ass_primary": "&H0080DE4A",
        "ass_back": "&H50162E05",
        "category": "hype",
    },
]


def _normalize_key(value: str) -> str:
    return "".join(ch for ch in value.strip().lower() if ch.isalnum())


def get_meme_text_preset(text_or_id: str) -> dict:
    """Resolve a preset by id or text; fall back to crisp bold styling for custom text."""
    raw = str(text_or_id or "").strip()
    key = _normalize_key(raw)
    for preset in NATIVE_MEME_TEXTS:
        if _normalize_key(preset["id"]) == key or _normalize_key(preset["text"]) == key:
            return dict(preset)
    return {
        "id": key or "custom",
        "text": raw.upper() if raw else "CLUTCH",
        "primary_hex": "#FACC15",
        "outline_hex": "#000000",
        "ass_primary": "&H0015CCFA",
        "ass_outline": "&H00000000",
        "font_size": 74,
        "animation": "pop",
        "default_duration_s": 1.8,
        "category": "custom",
    }


def get_badge_preset(badge_id: str) -> Optional[dict]:
    """Resolve a native reaction badge by id or label."""
    key = _normalize_key(str(badge_id or ""))
    for badge in NATIVE_BADGES:
        if _normalize_key(badge["id"]) == key or _normalize_key(badge["label"]) == key:
            return dict(badge)
    return None


def _bundled_sfx_dir() -> Path:
    try:
        from runtime import resource_dir
        cand = resource_dir(__file__).parent / "sfx"
        if cand.exists():
            return cand
        cand_meipass = resource_dir(__file__) / "sfx"
        if cand_meipass.exists():
            return cand_meipass
    except Exception:
        pass
    return Path(__file__).resolve().parent.parent / "sfx"


def _scan_dir(
    folder: Optional[str | Path],
    allowed_exts: set[str],
    source: str,
) -> list[dict]:
    if not folder:
        return []
    root = Path(folder)
    if not root.exists() or not root.is_dir():
        return []
    items: list[dict] = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file():
            continue
        ext = entry.suffix.lower()
        if ext not in allowed_exts:
            continue
        try:
            size_kb = round(entry.stat().st_size / 1024.0, 1)
        except OSError:
            size_kb = 0.0
        items.append({
            "id": entry.stem,
            "name": entry.stem.replace("_", " ").replace("-", " ").title(),
            "filename": entry.name,
            "path": str(entry),
            "ext": ext.lstrip("."),
            "size_kb": size_kb,
            "source": source,
        })
    return items


def list_native_assets(
    stickers_dir: Optional[str] = None,
    sfx_dir: Optional[str] = None,
    music_dir: Optional[str] = None,
    vfx_dir: Optional[str] = None,
) -> dict:
    """Return zero-key built-in meme texts, badges, VFX presets, bundled SFX, and user local media assets."""
    local_stickers = _scan_dir(stickers_dir, _STICKER_EXTS, source="local")

    sfx_items = _scan_dir(_bundled_sfx_dir(), _AUDIO_EXTS, source="bundled")
    seen_sfx = {str(Path(item["path"]).resolve()).lower() for item in sfx_items}
    for item in _scan_dir(sfx_dir, _AUDIO_EXTS, source="local"):
        resolved = str(Path(item["path"]).resolve()).lower()
        if resolved not in seen_sfx:
            seen_sfx.add(resolved)
            sfx_items.append(item)

    local_music = _scan_dir(music_dir, _AUDIO_EXTS, source="local")
    local_vfx = _scan_dir(vfx_dir, _VFX_EXTS, source="local")

    from processing.vfx import BUILTIN_VFX_PRESETS

    return {
        "meme_texts": [dict(m) for m in NATIVE_MEME_TEXTS],
        "badges": [dict(b) for b in NATIVE_BADGES],
        "vfx_presets": [
            {**dict(v), "label": str(v.get("label") or v.get("name") or v.get("id") or "")}
            for v in BUILTIN_VFX_PRESETS
        ],
        "local_stickers": local_stickers,
        "local_sfx": sfx_items,
        "local_music": local_music,
        "local_vfx": local_vfx,
    }
