"""Curated + live-fetchable trending gaming meme templates and 100% offline procedural SFX soundboard."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
import wave
from pathlib import Path
from typing import Optional

import numpy as np
from scipy import signal

from processing.audio_synth import (
    DEFAULT_SR,
    MAX_SAFE_PEAK,
    _fade_edges,
    _safe_sosfiltfilt,
    _write_stereo_wav,
    synth_808_impact,
    synth_riser,
    synth_whoosh,
)

# ── Curated Viral Gaming Meme Templates (14 templates) ──────────────────────

TRENDING_MEME_TEMPLATES: list[dict] = [
    {
        "id": "vine_boom",
        "name": "Vine Boom",
        "label": "Vine Boom",
        "category": "reaction",
        "moods": ["reaction", "shock", "comedy", "hype"],
        "default_timing": "peak",
        "default_duration_s": 1.6,
        "duration_s": 1.6,
        "caption_hook": "WAIT FOR THAT REACTION...",
        "hook_text": "WAIT FOR THAT REACTION...",
        "overlay_text": "VINE BOOM",
        "default_text": "VINE BOOM",
        "position": "top",
        "accent": "amber",
        "description": "Heavy 808 Vine Boom reaction slam on peak moment",
        "recommended_sfx": "vine_boom",
        "trending_score": 0.99,
        "tags": ["reaction", "boom", "tiktok", "viral"],
        "style": {
            "primary_hex": "#FACC15",
            "outline_hex": "#000000",
            "bg_hex": "#0F172A",
            "ass_primary": "&H0015CCFA",
            "ass_outline": "&H00000000",
            "font_family": "Impact",
            "font_size": 84,
            "animation": "slam",
            "position": "top",
            "zoom_punch": True,
        },
    },
    {
        "id": "bruh_moment",
        "name": "Bruh Moment",
        "label": "Bruh Moment",
        "category": "funny",
        "moods": ["fail", "comedy", "reaction", "funny"],
        "default_timing": "peak",
        "default_duration_s": 1.8,
        "duration_s": 1.8,
        "caption_hook": "CERTIFIED BRUH MOMENT",
        "hook_text": "CERTIFIED BRUH MOMENT",
        "overlay_text": "BRUH...",
        "default_text": "BRUH...",
        "position": "top",
        "accent": "sky",
        "description": "Deadpan Bruh badge with descending vocal-formant bass",
        "recommended_sfx": "bruh_bass",
        "trending_score": 0.96,
        "tags": ["fail", "bruh", "comedy"],
        "style": {
            "primary_hex": "#E2E8F0",
            "outline_hex": "#0F172A",
            "bg_hex": "#1E293B",
            "ass_primary": "&H00F0E8E2",
            "ass_outline": "&H002A170F",
            "font_family": "Impact",
            "font_size": 86,
            "animation": "pop",
            "position": "top",
            "zoom_punch": False,
        },
    },
    {
        "id": "to_be_continued",
        "name": "To Be Continued",
        "label": "To Be Continued",
        "category": "cinema",
        "moods": ["cliffhanger", "fail", "comedy", "cinema"],
        "default_timing": "end",
        "default_duration_s": 2.2,
        "duration_s": 2.2,
        "caption_hook": "SECONDS BEFORE DISASTER...",
        "hook_text": "SECONDS BEFORE DISASTER...",
        "overlay_text": "TO BE CONTINUED ==>",
        "default_text": "TO BE CONTINUED ==>",
        "position": "bottom",
        "accent": "amber",
        "description": "Cliffhanger freeze arrow right before disaster strikes",
        "recommended_sfx": "record_scratch",
        "trending_score": 0.94,
        "tags": ["cliffhanger", "fail", "freeze"],
        "style": {
            "primary_hex": "#FDE68A",
            "outline_hex": "#451A03",
            "bg_hex": "#291505",
            "ass_primary": "&H008AE6FD",
            "ass_outline": "&H00031A45",
            "font_family": "Impact",
            "font_size": 70,
            "animation": "slide_arrow",
            "position": "bottom",
            "zoom_punch": False,
        },
    },
    {
        "id": "emotional_damage",
        "name": "Emotional Damage",
        "label": "Emotional Damage",
        "category": "funny",
        "moods": ["comedy", "fail", "reaction", "funny"],
        "default_timing": "peak",
        "default_duration_s": 2.0,
        "duration_s": 2.0,
        "caption_hook": "EMOTIONAL DAMAGE 100%",
        "hook_text": "EMOTIONAL DAMAGE 100%",
        "overlay_text": "EMOTIONAL DAMAGE!",
        "default_text": "EMOTIONAL DAMAGE!",
        "position": "top",
        "accent": "rose",
        "description": "Maximum roast / fail impact slam with punch zoom",
        "recommended_sfx": "vine_boom",
        "trending_score": 0.97,
        "tags": ["comedy", "fail", "roast", "viral"],
        "style": {
            "primary_hex": "#FF4D4F",
            "outline_hex": "#000000",
            "bg_hex": "#450A0A",
            "ass_primary": "&H004F4DFF",
            "ass_outline": "&H00000000",
            "font_family": "Impact",
            "font_size": 78,
            "animation": "shake",
            "position": "top",
            "zoom_punch": True,
        },
    },
    {
        "id": "clutch_god",
        "name": "Clutch God",
        "label": "Clutch God",
        "category": "hype",
        "moods": ["hype", "skill", "clutch"],
        "default_timing": "peak",
        "default_duration_s": 2.0,
        "duration_s": 2.0,
        "caption_hook": "HOW DID HE WIN THIS 1V9?!",
        "hook_text": "HOW DID HE WIN THIS 1V9?!",
        "overlay_text": "CLUTCH GOD",
        "default_text": "CLUTCH GOD",
        "position": "top",
        "accent": "emerald",
        "description": "1v9 esports hype badge paired with triple-stutter airhorn",
        "recommended_sfx": "airhorn_burst",
        "trending_score": 0.98,
        "tags": ["hype", "clutch", "1v9", "esports"],
        "style": {
            "primary_hex": "#4ADE80",
            "outline_hex": "#000000",
            "bg_hex": "#052E16",
            "ass_primary": "&H0080DE4A",
            "ass_outline": "&H00000000",
            "font_family": "Impact",
            "font_size": 86,
            "animation": "slam",
            "position": "top",
            "zoom_punch": True,
        },
    },
    {
        "id": "skibidi_brainrot_zoom",
        "name": "Skibidi Brainrot Zoom",
        "label": "Skibidi Brainrot Zoom",
        "category": "funny",
        "moods": ["chaos", "comedy", "reaction", "funny"],
        "default_timing": "peak",
        "default_duration_s": 1.5,
        "duration_s": 1.5,
        "caption_hook": "POV: 3AM RANKED BRAINROT",
        "hook_text": "POV: 3AM RANKED BRAINROT",
        "overlay_text": "MAX BRAINROT",
        "default_text": "MAX BRAINROT",
        "position": "center",
        "accent": "sky",
        "description": "Hyper-chaotic TikTok zoom punch for unhinged lobby moments",
        "recommended_sfx": "airhorn_burst",
        "trending_score": 0.93,
        "tags": ["chaos", "zoom", "genz", "tiktok"],
        "style": {
            "primary_hex": "#38BDF8",
            "outline_hex": "#000000",
            "bg_hex": "#082F49",
            "ass_primary": "&H00F8BD38",
            "ass_outline": "&H00000000",
            "font_family": "Impact",
            "font_size": 82,
            "animation": "zoom_punch",
            "position": "center",
            "zoom_punch": True,
        },
    },
    {
        "id": "record_scratch",
        "name": "Record Scratch",
        "label": "Record Scratch",
        "category": "funny",
        "moods": ["comedy", "fail", "reaction", "funny"],
        "default_timing": "start",
        "default_duration_s": 1.9,
        "duration_s": 1.9,
        "caption_hook": "YEP, THAT'S ME. YOU'RE WONDERING HOW...",
        "hook_text": "YEP, THAT'S ME. YOU'RE WONDERING HOW...",
        "overlay_text": "*RECORD SCRATCH*",
        "default_text": "*RECORD SCRATCH*",
        "position": "top",
        "accent": "amber",
        "description": "Vinyl backspin intro hook for instant comedic setup",
        "recommended_sfx": "record_scratch",
        "trending_score": 0.92,
        "tags": ["comedy", "intro", "hook"],
        "style": {
            "primary_hex": "#FDE047",
            "outline_hex": "#000000",
            "bg_hex": "#18181B",
            "ass_primary": "&H0047E0FD",
            "ass_outline": "&H00000000",
            "font_family": "Impact",
            "font_size": 74,
            "animation": "pop",
            "position": "top",
            "zoom_punch": False,
        },
    },
    {
        "id": "sigma_freeze",
        "name": "Sigma Freeze",
        "label": "Sigma Freeze",
        "category": "cinema",
        "moods": ["cinematic", "hype", "skill", "montage"],
        "default_timing": "peak",
        "default_duration_s": 2.1,
        "duration_s": 2.1,
        "caption_hook": "LOCKED IN. ZERO HESITATION.",
        "hook_text": "LOCKED IN. ZERO HESITATION.",
        "overlay_text": "SIGMA FOCUS",
        "default_text": "SIGMA FOCUS",
        "position": "center",
        "accent": "violet",
        "description": "Cold locked-in riser drop edit for icy mechanical plays",
        "recommended_sfx": "riser_drop",
        "trending_score": 0.95,
        "tags": ["sigma", "edit", "phonk", "cold"],
        "style": {
            "primary_hex": "#F8FAFC",
            "outline_hex": "#000000",
            "bg_hex": "#09090B",
            "ass_primary": "&H00FCFAF8",
            "ass_outline": "&H00000000",
            "font_family": "Impact",
            "font_size": 80,
            "animation": "freeze_tint",
            "position": "center",
            "zoom_punch": True,
        },
    },
    {
        "id": "gta_wasted",
        "name": "GTA Wasted",
        "label": "GTA Wasted",
        "category": "funny",
        "moods": ["fail", "death", "comedy", "funny"],
        "default_timing": "end",
        "default_duration_s": 2.2,
        "duration_s": 2.2,
        "caption_hook": "INSTANT REGRET IN 4K",
        "hook_text": "INSTANT REGRET IN 4K",
        "overlay_text": "WASTED",
        "default_text": "WASTED",
        "position": "center",
        "accent": "rose",
        "description": "Classic crimson WASTED death stamp on instant-karma fails",
        "recommended_sfx": "bruh_bass",
        "trending_score": 0.97,
        "tags": ["fail", "gta", "death", "classic"],
        "style": {
            "primary_hex": "#EF4444",
            "outline_hex": "#000000",
            "bg_hex": "#18181B",
            "ass_primary": "&H004444EF",
            "ass_outline": "&H00000000",
            "font_family": "Impact",
            "font_size": 96,
            "animation": "slam",
            "position": "center",
            "zoom_punch": False,
        },
    },
    {
        "id": "let_him_cook",
        "name": "Let Him Cook",
        "label": "Let Him Cook",
        "category": "hype",
        "moods": ["hype", "buildup", "skill"],
        "default_timing": "start",
        "default_duration_s": 2.0,
        "duration_s": 2.0,
        "caption_hook": "HOLD ON... LET HIM COOK",
        "hook_text": "HOLD ON... LET HIM COOK",
        "overlay_text": "LET HIM COOK",
        "default_text": "LET HIM COOK",
        "position": "top",
        "accent": "amber",
        "description": "High-retention buildup opener before a big brain outplay",
        "recommended_sfx": "whoosh_cut",
        "trending_score": 0.98,
        "tags": ["hook", "buildup", "hype", "cook"],
        "style": {
            "primary_hex": "#FB923C",
            "outline_hex": "#000000",
            "bg_hex": "#431407",
            "ass_primary": "&H003C92FB",
            "ass_outline": "&H00000000",
            "font_family": "Impact",
            "font_size": 78,
            "animation": "pop",
            "position": "top",
            "zoom_punch": False,
        },
    },
    {
        "id": "nah_id_win",
        "name": "Nah, I'd Win",
        "label": "Nah, I'd Win",
        "category": "hype",
        "moods": ["hype", "clutch", "comedy", "skill"],
        "default_timing": "start",
        "default_duration_s": 1.9,
        "duration_s": 1.9,
        "caption_hook": "TEAM DOWN 1V5? NAH, I'D WIN.",
        "hook_text": "TEAM DOWN 1V5? NAH, I'D WIN.",
        "overlay_text": "NAH, I'D WIN",
        "default_text": "NAH, I'D WIN",
        "position": "top",
        "accent": "violet",
        "description": "Ego-challenge confidence callout with crisp FPS hitmarker",
        "recommended_sfx": "hitmarker_click",
        "trending_score": 0.96,
        "tags": ["anime", "clutch", "confidence", "viral"],
        "style": {
            "primary_hex": "#A855F7",
            "outline_hex": "#000000",
            "bg_hex": "#2E1065",
            "ass_primary": "&H00F755A8",
            "ass_outline": "&H00000000",
            "font_family": "Impact",
            "font_size": 80,
            "animation": "slam",
            "position": "top",
            "zoom_punch": True,
        },
    },
    {
        "id": "cinema_absolute",
        "name": "Absolute Cinema",
        "label": "Absolute Cinema",
        "category": "cinema",
        "moods": ["cinematic", "hype", "reaction", "montage"],
        "default_timing": "end",
        "default_duration_s": 2.2,
        "duration_s": 2.2,
        "caption_hook": "PEAK GAMING CINEMA",
        "hook_text": "PEAK GAMING CINEMA",
        "overlay_text": "ABSOLUTE CINEMA",
        "default_text": "ABSOLUTE CINEMA",
        "position": "bottom",
        "accent": "sky",
        "description": "Masterpiece outro stamp with stereo bell victory shimmer",
        "recommended_sfx": "victory_chime",
        "trending_score": 0.98,
        "tags": ["cinema", "outro", "masterpiece", "viral"],
        "style": {
            "primary_hex": "#F8FAFC",
            "outline_hex": "#000000",
            "bg_hex": "#0F172A",
            "ass_primary": "&H00FCFAF8",
            "ass_outline": "&H00000000",
            "font_family": "Impact",
            "font_size": 78,
            "animation": "pop",
            "position": "bottom",
            "zoom_punch": False,
        },
    },
    {
        "id": "mission_passed_respect",
        "name": "Mission Passed +Respect",
        "label": "Mission Passed +Respect",
        "category": "hype",
        "moods": ["hype", "skill", "cinematic"],
        "default_timing": "end",
        "default_duration_s": 2.3,
        "duration_s": 2.3,
        "caption_hook": "CLEANEST OUTPLAY OF THE WEEK",
        "hook_text": "CLEANEST OUTPLAY OF THE WEEK",
        "overlay_text": "MISSION PASSED +RESPECT",
        "default_text": "MISSION PASSED +RESPECT",
        "position": "center",
        "accent": "emerald",
        "description": "Golden +Respect victory finisher for clutch plays",
        "recommended_sfx": "victory_chime",
        "trending_score": 0.95,
        "tags": ["gta", "victory", "respect", "outro"],
        "style": {
            "primary_hex": "#F59E0B",
            "outline_hex": "#000000",
            "bg_hex": "#1C1917",
            "ass_primary": "&H000B9EF5",
            "ass_outline": "&H00000000",
            "font_family": "Impact",
            "font_size": 72,
            "animation": "pop",
            "position": "center",
            "zoom_punch": False,
        },
    },
    {
        "id": "wait_for_it_drop",
        "name": "Wait For It Drop",
        "label": "Wait For It...",
        "category": "reaction",
        "moods": ["reaction", "buildup", "hype"],
        "default_timing": "start",
        "default_duration_s": 2.0,
        "duration_s": 2.0,
        "caption_hook": "DON'T BLINK AT 0:03...",
        "hook_text": "DON'T BLINK AT 0:03...",
        "overlay_text": "WAIT FOR IT...",
        "default_text": "WAIT FOR IT...",
        "position": "top",
        "accent": "sky",
        "description": "Day-0 scroll-stopping retention hook for Shorts & Whop",
        "recommended_sfx": "riser_drop",
        "trending_score": 0.94,
        "tags": ["hook", "retention", "whop", "shorts"],
        "style": {
            "primary_hex": "#22D3EE",
            "outline_hex": "#000000",
            "bg_hex": "#083344",
            "ass_primary": "&H00EED322",
            "ass_outline": "&H00000000",
            "font_family": "Impact",
            "font_size": 76,
            "animation": "pop",
            "position": "top",
            "zoom_punch": False,
        },
    },
]


# ── Procedural + Bundled Trending Soundboard Pack (8 canonical SFX) ─────────

TRENDING_SFX_PACK: list[dict] = [
    {
        "id": "vine_boom",
        "name": "Vine Boom",
        "label": "Vine Boom",
        "category": "impact",
        "duration_s": 0.85,
        "default_volume_db": -1.8,
        "bundled_filename": "vine_boom.wav",
        "procedural": True,
        "description": "Saturated 808 sub-bass boom drop with punchy transient",
    },
    {
        "id": "riser_drop",
        "name": "Riser Drop",
        "label": "Riser Drop",
        "category": "buildup",
        "duration_s": 1.20,
        "default_volume_db": -2.5,
        "bundled_filename": "suspense_hit.wav",
        "procedural": True,
        "description": "Exponential swept-noise crescendo locking into a sub-bass impact drop",
    },
    {
        "id": "whoosh_cut",
        "name": "Whoosh Cut",
        "label": "Whoosh",
        "category": "transition",
        "duration_s": 0.38,
        "default_volume_db": -4.0,
        "bundled_filename": "whoosh_fast.wav",
        "procedural": True,
        "description": "Zero-phase stereo bandpass transition whoosh",
    },
    {
        "id": "airhorn_burst",
        "name": "Airhorn Burst",
        "label": "Airhorn",
        "category": "hype",
        "duration_s": 0.95,
        "default_volume_db": -3.0,
        "bundled_filename": "airhorn.wav",
        "procedural": True,
        "description": "Triple-stutter detuned stadium MLG brass horn burst",
    },
    {
        "id": "record_scratch",
        "name": "Record Scratch",
        "label": "Record Scratch",
        "category": "comedy",
        "duration_s": 0.48,
        "default_volume_db": -2.5,
        "bundled_filename": "buzzer_wrong.wav",
        "procedural": True,
        "description": "Rapid vinyl backspin pitch-warble chirp with surface friction",
    },
    {
        "id": "hitmarker_click",
        "name": "Hitmarker Click",
        "label": "Hitmarker",
        "category": "gaming",
        "duration_s": 0.14,
        "default_volume_db": -2.2,
        "bundled_filename": "mlg_hitmarker.wav",
        "procedural": True,
        "description": "Crisp FPS double-tick metallic hitmarker transient",
    },
    {
        "id": "bruh_bass",
        "name": "Bruh Bass",
        "label": "Bruh Bass",
        "category": "comedy",
        "duration_s": 0.65,
        "default_volume_db": -2.0,
        "bundled_filename": "impact_hit.wav",
        "procedural": True,
        "description": "Descending vocal-formant low-end bass groan",
    },
    {
        "id": "victory_chime",
        "name": "Victory Chime",
        "label": "Victory Chime",
        "category": "hype",
        "duration_s": 1.10,
        "default_volume_db": -2.8,
        "bundled_filename": "ding_notification.wav",
        "procedural": True,
        "description": "Triumphant stereo harmonic bell arpeggio shimmer",
    },
]

_SFX_ID_ALIASES: dict[str, str] = {
    "boom": "vine_boom",
    "vineboom": "vine_boom",
    "riser": "riser_drop",
    "drop": "riser_drop",
    "suspense_hit": "riser_drop",
    "whoosh": "whoosh_cut",
    "whoosh_fast": "whoosh_cut",
    "airhorn": "airhorn_burst",
    "horn": "airhorn_burst",
    "scratch": "record_scratch",
    "vinyl_scratch": "record_scratch",
    "hitmarker": "hitmarker_click",
    "mlg_hitmarker": "hitmarker_click",
    "bruh": "bruh_bass",
    "bruh_moment": "bruh_bass",
    "victory": "victory_chime",
    "chime": "victory_chime",
    "ding": "victory_chime",
}

_CURATED_TRENDING_SOUNDS_FALLBACK: list[dict] = [
    {
        "id": "tiktok_phonk_clutch_drift",
        "title": "Sigma Phonk Clutch Drop (128 BPM)",
        "author": "GamePilot Soundboard",
        "category": "hype",
        "recommended_sfx": "riser_drop",
        "source": "curated_offline",
    },
    {
        "id": "tiktok_vine_boom_reverb",
        "title": "Ultra Reverb Vine Boom Reaction",
        "author": "GamePilot Soundboard",
        "category": "reaction",
        "recommended_sfx": "vine_boom",
        "source": "curated_offline",
    },
    {
        "id": "tiktok_freeze_scratch_intro",
        "title": "Record Scratch Freeze-Frame Hook",
        "author": "GamePilot Soundboard",
        "category": "comedy",
        "recommended_sfx": "record_scratch",
        "source": "curated_offline",
    },
    {
        "id": "tiktok_cinema_chime_outro",
        "title": "Absolute Cinema Shimmer Outro",
        "author": "GamePilot Soundboard",
        "category": "cinematic",
        "recommended_sfx": "victory_chime",
        "source": "curated_offline",
    },
]


def _bundled_sfx_dir() -> Path:
    try:
        from runtime import resource_dir
        cand = resource_dir(__file__).parent / "sfx"
        if cand.exists():
            return cand
        cand2 = resource_dir(__file__) / "sfx"
        if cand2.exists():
            return cand2
    except Exception:
        pass
    return Path(__file__).resolve().parent.parent / "sfx"


def _normalize_id(raw: str) -> str:
    return str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")


def get_meme_template(template_id: str) -> Optional[dict]:
    """Look up a curated meme template by id or label."""
    key = _normalize_id(template_id)
    for tpl in TRENDING_MEME_TEMPLATES:
        if _normalize_id(tpl["id"]) == key or _normalize_id(tpl["name"]) == key:
            return {**tpl, "style": dict(tpl.get("style") or {})}
    return None


def get_sfx_preset(sfx_id: str) -> Optional[dict]:
    """Look up a trending SFX metadata entry by id or alias."""
    key = _normalize_id(sfx_id)
    canonical = _SFX_ID_ALIASES.get(key, key)
    for item in TRENDING_SFX_PACK:
        if item["id"] == canonical:
            return dict(item)
    return None


def _clamp_headroom(buf: np.ndarray, target_peak: float = 0.88) -> np.ndarray:
    """Normalize stereo buffer safely to target_peak (strictly <= MAX_SAFE_PEAK = 0.95)."""
    target = min(float(target_peak), MAX_SAFE_PEAK - 0.01)
    peak = float(np.max(np.abs(buf))) if buf.size else 0.0
    if peak > 1e-6:
        buf = buf * np.float32(target / peak)
    if buf.size:
        cur_peak = float(np.max(np.abs(buf)))
        if cur_peak > MAX_SAFE_PEAK:
            buf = buf * np.float32(MAX_SAFE_PEAK / cur_peak)
    return np.clip(buf, -MAX_SAFE_PEAK, MAX_SAFE_PEAK).astype(np.float32)


# ── Pure NumPy / SciPy Procedural Meme SFX Generators ───────────────────────

def _synth_vine_boom(sr: int) -> np.ndarray:
    dur = 0.85
    n = max(1, int(round(dur * sr)))
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float64)

    # Iconic heavy 808 pitch-drop boom (104 Hz -> 31 Hz) with warm harmonic saturation
    f_inst = 31.0 + (104.0 - 31.0) * np.exp(-t / 0.065)
    phase = 2.0 * np.pi * np.cumsum(f_inst) / float(sr)
    env = (1.0 - np.exp(-t / 0.003)) * np.exp(-t / 0.27)
    sub = np.tanh(1.85 * np.sin(phase)) * env
    harm2 = 0.24 * np.sin(2.0 * phase) * np.exp(-t / 0.14)

    # Subtle room rumble tail + crisp stereo transient thump
    rng = np.random.default_rng(202611)
    noise = rng.standard_normal((n, 2)).astype(np.float32)
    nyq = 0.5 * sr
    if 180.0 < nyq * 0.85:
        sos = signal.butter(3, min(180.0, nyq * 0.8), btype="lowpass", fs=sr, output="sos")
        rumble = _safe_sosfiltfilt(sos, noise) * (np.exp(-t / 0.22).astype(np.float32)[:, None]) * 0.28
    else:
        rumble = np.zeros((n, 2), dtype=np.float32)

    thump = (noise * (np.exp(-t / 0.006).astype(np.float32)[:, None])) * 0.30
    body = (sub + harm2).astype(np.float32)[:, None]
    out = body + rumble + thump
    _fade_edges(out, int(0.002 * sr), int(0.025 * sr))
    return _clamp_headroom(out, target_peak=0.90)


def _synth_riser_drop(sr: int) -> np.ndarray:
    riser_dur = 0.72
    drop_dur = 0.52
    total_dur = riser_dur + drop_dur - 0.04
    n_total = max(1, int(round(total_dur * sr)))
    out = np.zeros((n_total, 2), dtype=np.float32)

    riser = synth_riser(duration_s=riser_dur, sr=sr)
    drop = synth_808_impact(duration_s=drop_dur, sr=sr)

    r_len = min(n_total, riser.shape[0])
    out[:r_len] += riser[:r_len] * np.float32(0.82)

    drop_start = max(0, int(round((riser_dur - 0.04) * sr)))
    d_len = min(n_total - drop_start, drop.shape[0])
    if d_len > 0:
        out[drop_start : drop_start + d_len] += drop[:d_len] * np.float32(0.95)

    _fade_edges(out, int(0.010 * sr), int(0.020 * sr))
    return _clamp_headroom(out, target_peak=0.90)


def _synth_whoosh_cut(sr: int) -> np.ndarray:
    out = synth_whoosh(duration_s=0.38, sr=sr)
    return _clamp_headroom(out, target_peak=0.84)


def _synth_airhorn_burst(sr: int) -> np.ndarray:
    dur = 0.95
    n = max(1, int(round(dur * sr)))
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float64)

    # Classic triple-stutter stadium airhorn gate: [0.00..0.11], [0.14..0.25], [0.28..0.92]
    stutter = (
        np.exp(-np.maximum(0.0, t - 0.09) * 55.0) * (t < 0.125)
        + np.exp(-np.maximum(0.0, t - 0.23) * 55.0) * ((t >= 0.135) & (t < 0.265))
        + np.exp(-np.maximum(0.0, t - 0.62) * 5.5) * (t >= 0.275)
    )
    # Smooth 4 ms attack edges on stutter gates
    win = max(3, int(0.004 * sr))
    kernel = np.ones(win, dtype=np.float64) / float(win)
    gate = np.convolve(stutter, kernel, mode="same")

    # Detuned discordant brass horn cluster (F#4 / A#4 / C#5 + odd/even saw harmonics)
    freqs_l = [370.0, 466.16, 554.37, 740.0]
    freqs_r = [373.2, 463.50, 558.10, 744.5]
    gains = [0.44, 0.36, 0.28, 0.18]
    vib = 1.0 + 0.008 * np.sin(2.0 * np.pi * 14.0 * t)

    ch_l = np.zeros(n, dtype=np.float64)
    ch_r = np.zeros(n, dtype=np.float64)
    for fl, fr, g in zip(freqs_l, freqs_r, gains):
        ph_l = 2.0 * np.pi * np.cumsum(fl * vib) / float(sr)
        ph_r = 2.0 * np.pi * np.cumsum(fr * vib) / float(sr)
        ch_l += g * (np.sin(ph_l) + 0.45 * np.sin(2.0 * ph_l) + 0.25 * np.sin(3.0 * ph_l))
        ch_r += g * (np.sin(ph_r) + 0.45 * np.sin(2.0 * ph_r) + 0.25 * np.sin(3.0 * ph_r))

    horn = np.tanh(1.55 * np.stack([ch_l, ch_r], axis=1) * gate[:, None]).astype(np.float32)
    nyq = 0.5 * sr
    if 320.0 < min(5200.0, nyq * 0.88):
        sos = signal.butter(2, [320.0, min(5200.0, nyq * 0.88)], btype="bandpass", fs=sr, output="sos")
        horn = _safe_sosfiltfilt(sos, horn)

    _fade_edges(horn, int(0.004 * sr), int(0.025 * sr))
    return _clamp_headroom(horn, target_peak=0.88)


def _synth_record_scratch(sr: int) -> np.ndarray:
    dur = 0.48
    n = max(1, int(round(dur * sr)))
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float64)
    u = t / dur

    # Two rapid vinyl backspin scrub arcs (forward zip -> sharp pull-back)
    f_scrub = (
        210.0
        + 1550.0 * np.exp(-((u - 0.24) / 0.11) ** 2)
        + 1850.0 * np.exp(-((u - 0.68) / 0.13) ** 2)
    )
    phase = 2.0 * np.pi * np.cumsum(f_scrub) / float(sr)
    chirp = np.tanh(1.7 * (0.7 * np.sin(phase) + 0.35 * np.sin(2.1 * phase)))

    rng = np.random.default_rng(202615)
    friction = rng.standard_normal((n, 2)).astype(np.float32)
    nyq = 0.5 * sr
    if 650.0 < min(6200.0, nyq * 0.88):
        sos = signal.butter(3, [650.0, min(6200.0, nyq * 0.88)], btype="bandpass", fs=sr, output="sos")
        friction = _safe_sosfiltfilt(sos, friction)

    gate = (
        np.exp(-((u - 0.24) / 0.16) ** 2)
        + 0.95 * np.exp(-((u - 0.68) / 0.18) ** 2)
    ).astype(np.float32)
    out = (0.62 * chirp.astype(np.float32)[:, None] + 0.48 * friction) * gate[:, None]
    _fade_edges(out, int(0.004 * sr), int(0.012 * sr))
    return _clamp_headroom(out, target_peak=0.88)


def _synth_hitmarker_click(sr: int) -> np.ndarray:
    dur = 0.14
    n = max(1, int(round(dur * sr)))
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float64)

    # Crisp double-tick FPS hitmarker snap (primary tick at t=0, micro echo at t=22ms)
    rng = np.random.default_rng(202616)
    snap_noise = rng.standard_normal((n, 2)).astype(np.float32)
    nyq = 0.5 * sr
    if 1400.0 < min(9500.0, nyq * 0.90):
        sos = signal.butter(3, [1400.0, min(9500.0, nyq * 0.90)], btype="bandpass", fs=sr, output="sos")
        snap_noise = _safe_sosfiltfilt(sos, snap_noise)

    t2 = np.maximum(0.0, t - 0.022)
    env1 = np.exp(-t * 85.0)
    env2 = 0.52 * np.exp(-t2 * 95.0) * (t >= 0.022)

    ping = (
        (np.sin(2.0 * np.pi * 1920.0 * t) + 0.55 * np.sin(2.0 * np.pi * 3840.0 * t)) * env1
        + (np.sin(2.0 * np.pi * 2150.0 * t2) + 0.45 * np.sin(2.0 * np.pi * 4300.0 * t2)) * env2
    ).astype(np.float32)

    noise_env = (np.exp(-t * 145.0) + 0.45 * np.exp(-t2 * 155.0) * (t >= 0.022)).astype(np.float32)
    out = 0.58 * ping[:, None] + 0.62 * snap_noise * noise_env[:, None]
    _fade_edges(out, int(0.001 * sr), int(0.008 * sr))
    return _clamp_headroom(out, target_peak=0.90)


def _synth_bruh_bass(sr: int) -> np.ndarray:
    dur = 0.65
    n = max(1, int(round(dur * sr)))
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float64)

    # Descending vocal-formant chest groan (138 Hz -> 74 Hz) + sub-bass floor
    f0 = 74.0 + (138.0 - 74.0) * np.exp(-t / 0.28)
    phase = 2.0 * np.pi * np.cumsum(f0) / float(sr)
    glottal = np.zeros(n, dtype=np.float64)
    for k in range(1, 9):
        glottal += (1.0 / (k ** 1.15)) * np.sin(k * phase)

    stereo_raw = np.stack(
        [glottal.astype(np.float32), np.roll(glottal.astype(np.float32), max(1, int(0.0006 * sr)))],
        axis=1,
    )
    nyq = 0.5 * sr
    # Vowel "uh" formants (~520 Hz and ~1120 Hz) + warm low body
    formant = np.zeros_like(stereo_raw)
    for f_lo, f_hi, w in ((380.0, 680.0, 0.70), (920.0, 1360.0, 0.35)):
        if f_lo < min(f_hi, nyq * 0.85):
            sos = signal.butter(2, [f_lo, min(f_hi, nyq * 0.85)], btype="bandpass", fs=sr, output="sos")
            formant += _safe_sosfiltfilt(sos, stereo_raw) * np.float32(w)

    env = (np.minimum(1.0, t / 0.025) * np.exp(-np.maximum(0.0, t - 0.16) * 4.4)).astype(np.float32)
    sub = (0.65 * np.sin(phase)).astype(np.float32)[:, None]
    out = np.tanh(1.35 * (sub + formant)) * env[:, None]
    _fade_edges(out, int(0.005 * sr), int(0.022 * sr))
    return _clamp_headroom(out, target_peak=0.88)


def _synth_victory_chime(sr: int) -> np.ndarray:
    dur = 1.10
    n = max(1, int(round(dur * sr)))
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float64)

    # Triumphant major bell arpeggio (C5, E5, G5, C6) with stereo shimmer
    notes = [
        (0.00, 523.25, 0.55, -0.25),
        (0.09, 659.25, 0.58, 0.20),
        (0.18, 783.99, 0.65, -0.15),
        (0.28, 1046.50, 0.85, 0.18),
    ]
    ch_l = np.zeros(n, dtype=np.float64)
    ch_r = np.zeros(n, dtype=np.float64)

    for onset_s, freq, amp, pan in notes:
        dt = np.maximum(0.0, t - onset_s)
        mask = (t >= onset_s).astype(np.float64)
        attack = 1.0 - np.exp(-dt / 0.004)
        decay = np.exp(-dt / 0.42)
        bell = (
            np.sin(2.0 * np.pi * freq * dt)
            + 0.32 * np.sin(2.0 * np.pi * (freq * 2.0) * dt) * np.exp(-dt / 0.22)
            + 0.14 * np.sin(2.0 * np.pi * (freq * 3.01) * dt) * np.exp(-dt / 0.14)
        ) * attack * decay * mask * amp
        gain_l = np.sqrt(0.5 * (1.0 - pan))
        gain_r = np.sqrt(0.5 * (1.0 + pan))
        ch_l += bell * gain_l
        ch_r += bell * gain_r

    out = np.stack([ch_l, ch_r], axis=1).astype(np.float32)
    _fade_edges(out, int(0.003 * sr), int(0.030 * sr))
    return _clamp_headroom(out, target_peak=0.86)


_PROCEDURAL_GENERATORS = {
    "vine_boom": _synth_vine_boom,
    "riser_drop": _synth_riser_drop,
    "whoosh_cut": _synth_whoosh_cut,
    "airhorn_burst": _synth_airhorn_burst,
    "record_scratch": _synth_record_scratch,
    "hitmarker_click": _synth_hitmarker_click,
    "bruh_bass": _synth_bruh_bass,
    "victory_chime": _synth_victory_chime,
}


def synthesize_meme_sfx_array(sfx_id: str, sr: int = DEFAULT_SR) -> tuple[np.ndarray, str, bool]:
    """Generate a 100% offline stereo float32 waveform (N, 2) with peak <= 0.95."""
    sample_rate = max(8000, int(sr))
    key = _normalize_id(sfx_id)
    canonical = _SFX_ID_ALIASES.get(key, key)
    used_fallback = False
    if canonical not in _PROCEDURAL_GENERATORS:
        canonical = "vine_boom"
        used_fallback = True

    buf = _PROCEDURAL_GENERATORS[canonical](sample_rate)
    buf = _clamp_headroom(buf, target_peak=min(0.90, MAX_SAFE_PEAK - 0.01))
    return buf, canonical, used_fallback


def synthesize_meme_sfx(
    sfx_id: str,
    out_wav_path: Optional[str | Path] = None,
    sr: int = DEFAULT_SR,
) -> dict:
    """Synthesize a procedural 16-bit PCM stereo WAV meme SFX offline with zero clipping (peak <= 0.95)."""
    sample_rate = max(8000, int(sr))
    buf, canonical, used_fallback = synthesize_meme_sfx_array(sfx_id, sr=sample_rate)

    wav_str: Optional[str] = None
    if out_wav_path is not None:
        out_p = Path(out_wav_path)
        _write_stereo_wav(out_p, buf, sr=sample_rate)
        wav_str = str(out_p)
        # Measure exact quantized 16-bit peak to guarantee <= 0.95 on disk too
        with wave.open(str(out_p), "rb") as wf:
            raw = wf.readframes(wf.getnframes())
        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32767.0
        peak = float(np.max(np.abs(pcm))) if pcm.size else 0.0
        rms = float(np.sqrt(np.mean(pcm * pcm))) if pcm.size else 0.0
    else:
        peak = float(np.max(np.abs(buf))) if buf.size else 0.0
        rms = float(np.sqrt(np.mean(buf * buf))) if buf.size else 0.0

    return {
        "sfx_id": canonical,
        "requested_sfx_id": str(sfx_id),
        "fallback": used_fallback,
        "wav_path": wav_str,
        "path": wav_str,
        "sample_rate": sample_rate,
        "channels": 2,
        "n_samples": int(buf.shape[0]),
        "duration_s": round(float(buf.shape[0]) / float(sample_rate), 6),
        "peak_amplitude": round(peak, 6),
        "rms_amplitude": round(rms, 6),
    }


# ── Optional Live Fetchers (GIPHY Reactions + ScrapeBadger TikTok Sounds) ───

def _fetch_giphy_trending_gaming_gifs(api_key: str, timeout_s: float = 4.0) -> tuple[list[dict], bool]:
    key = str(api_key or "").strip()
    if not key:
        return [], False
    params = urllib.parse.urlencode({
        "api_key": key,
        "q": "gaming reaction meme",
        "limit": 12,
        "rating": "pg-13",
        "lang": "en",
    })
    url = f"https://api.giphy.com/v1/gifs/search?{params}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "GamePilot/3.7.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=max(0.5, float(timeout_s))) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        items = payload.get("data") if isinstance(payload, dict) else []
        gifs: list[dict] = []
        for entry in items or []:
            if not isinstance(entry, dict):
                continue
            images = entry.get("images") or {}
            medium = images.get("downsized_medium") or images.get("original") or {}
            preview = images.get("fixed_height_small") or medium
            gif_url = str(medium.get("url") or "").strip()
            if not gif_url:
                continue
            gifs.append({
                "id": str(entry.get("id") or ""),
                "title": str(entry.get("title") or "Gaming Reaction GIF").strip(),
                "url": gif_url,
                "preview_url": str(preview.get("url") or gif_url).strip(),
                "width": int(medium.get("width") or 480),
                "height": int(medium.get("height") or 270),
                "source": "giphy",
            })
        return gifs, True
    except Exception:
        return [], False


def _fetch_scrapebadger_trending_sounds(api_key: str, timeout_s: float = 4.0) -> tuple[list[dict], bool]:
    key = str(api_key or "").strip()
    if not key:
        return list(_CURATED_TRENDING_SOUNDS_FALLBACK), False
    params = urllib.parse.urlencode({"q": "gaming meme clip", "region": "US"})
    url = f"https://scrapebadger.com/v1/tiktok/search/videos?{params}"
    try:
        req = urllib.request.Request(
            url,
            headers={
                "x-api-key": key,
                "User-Agent": "GamePilot/3.7.0",
                "Accept": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=max(0.5, float(timeout_s))) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        rows = payload.get("data") if isinstance(payload, dict) else []
        if isinstance(rows, dict):
            rows = rows.get("videos") or rows.get("items") or []
        sounds: list[dict] = []
        seen_titles: set[str] = set()
        for idx, item in enumerate(rows or []):
            if not isinstance(item, dict):
                continue
            music = item.get("music") or item.get("sound") or {}
            title = str(
                (music.get("title") if isinstance(music, dict) else "")
                or item.get("desc")
                or ""
            ).strip()
            if not title:
                continue
            short_title = title[:72]
            norm_t = short_title.lower()
            if norm_t in seen_titles:
                continue
            seen_titles.add(norm_t)
            author_obj = music.get("authorName") if isinstance(music, dict) else None
            if not author_obj and isinstance(item.get("author"), dict):
                author_obj = item["author"].get("nickname") or item["author"].get("uniqueId")
            stats = item.get("stats") if isinstance(item.get("stats"), dict) else {}
            sounds.append({
                "id": str((music.get("id") if isinstance(music, dict) else None) or item.get("id") or f"sb_{idx}"),
                "title": short_title,
                "author": str(author_obj or "TikTok Trending"),
                "play_count": int(stats.get("playCount") or 0),
                "recommended_sfx": "vine_boom" if "boom" in norm_t else "riser_drop",
                "source": "scrapebadger",
            })
            if len(sounds) >= 10:
                break
        if sounds:
            return sounds, True
    except Exception:
        pass
    return list(_CURATED_TRENDING_SOUNDS_FALLBACK), False


def get_trending_meme_catalog(
    giphy_api_key: Optional[str] = None,
    scrapebadger_api_key: Optional[str] = None,
    game_id: Optional[str] = None,
    timeout_s: float = 4.0,
) -> dict:
    """Return bundled trending meme templates, 100% offline procedural SFX pack, and optional live GIFs/sounds."""
    sfx_dir = _bundled_sfx_dir()
    templates = [{**tpl, "style": dict(tpl.get("style") or {})} for tpl in TRENDING_MEME_TEMPLATES]

    sfx_entries: list[dict] = []
    for sfx in TRENDING_SFX_PACK:
        entry = dict(sfx)
        bundled_name = entry.get("bundled_filename")
        cand = (sfx_dir / bundled_name) if bundled_name else None
        entry["bundled_path"] = str(cand) if (cand is not None and cand.is_file()) else None
        entry["offline_ready"] = True
        sfx_entries.append(entry)

    live_gifs, giphy_ok = _fetch_giphy_trending_gaming_gifs(giphy_api_key or "", timeout_s=timeout_s)
    trending_sounds, sb_ok = _fetch_scrapebadger_trending_sounds(scrapebadger_api_key or "", timeout_s=timeout_s)
    for snd in trending_sounds:
        if "artist" not in snd and "author" in snd:
            snd["artist"] = snd["author"]

    categories = ["all"] + sorted({str(t["category"]) for t in templates})
    source_label = "live_hybrid" if (giphy_ok or sb_ok) else "bundled_procedural"
    return {
        "templates": templates,
        "meme_templates": templates,
        "sfx_pack": sfx_entries,
        "sfx": sfx_entries,
        "categories": categories,
        "game_id": game_id,
        "live_gifs": live_gifs,
        "trending_gifs": live_gifs,
        "trending_sounds": trending_sounds,
        "offline_ready": True,
        "source": source_label,
        "sources": {
            "bundled_templates": len(templates),
            "procedural_sfx": len(sfx_entries),
            "giphy": "live" if giphy_ok else ("offline_fallback" if (giphy_api_key and str(giphy_api_key).strip()) else "not_configured"),
            "scrapebadger": "live" if sb_ok else ("offline_fallback" if (scrapebadger_api_key and str(scrapebadger_api_key).strip()) else "curated_offline"),
        },
    }
