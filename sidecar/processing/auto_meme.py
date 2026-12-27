"""Top-Down Auto-Meme Timeline Planner & Sample-Accurate FFmpeg Meme/Soundboard Renderer."""
from __future__ import annotations

import os
import re
import sys
import tempfile
import wave
from pathlib import Path
from typing import Optional

import numpy as np

from processing.audio_synth import DEFAULT_SR, MAX_SAFE_PEAK, _mix_into, _write_stereo_wav
from processing.clip import (
    _build_vertical_filter,
    _escape_ffmpeg_filter_path,
    _probe_video_dimensions,
    _run_ffmpeg_drained,
    _video_encoder_candidates,
    _write_ass_subtitles,
    probe_audio_streams,
)
from processing.meme_pack import (
    TRENDING_MEME_TEMPLATES,
    get_meme_template,
    get_sfx_preset,
    synthesize_meme_sfx_array,
)

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")

_FAIL_KEYWORDS = (
    "dead", "died", "wasted", "cooked", "rip", "throw", "threw", "int", "inted",
    "choke", "choked", "whiff", "missed", "nooo", "disaster", "emotional damage",
)
_HYPE_KEYWORDS = (
    "clutch", "ace", "1v", "penta", "pentakill", "quadra", "let's go", "lets go",
    "insane", "god", "win", "won", "clean", "clipped", "outplay", "diff",
)
_COMEDY_KEYWORDS = (
    "cook", "cooking", "skibidi", "brainrot", "sigma", "funny", "laugh", "lmao",
    "cinema", "record", "wtf",
)
_REACTION_KEYWORDS = (
    "what", "no way", "how", "bruh", "bro", "wait", "huh", "omg", "yo",
)


def _probe_video_duration_s(video_path: str) -> float:
    """Probe media duration in seconds via OpenCV with FFmpeg stderr fallback."""
    try:
        import cv2
        cap = cv2.VideoCapture(video_path)
        try:
            if cap.isOpened():
                fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
                frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
                if fps > 0.1 and frames > 0:
                    return max(0.5, frames / fps)
        finally:
            cap.release()
    except Exception:
        pass

    _, stderr = _run_ffmpeg_drained(["ffmpeg", "-nostdin", "-hide_banner", "-i", video_path])
    m = _DURATION_RE.search(stderr or "")
    if m:
        hrs, mins, secs = int(m.group(1)), int(m.group(2)), float(m.group(3))
        return max(0.5, hrs * 3600.0 + mins * 60.0 + secs)
    return 10.0


def _analyze_clip_audio_energy(
    video_path: str,
    start_s: float,
    duration_s: float,
    sample_rate: int = 16000,
) -> dict:
    """Extract clip window mono audio and compute short-time RMS energy curve + exact peak reaction timestamp."""
    tmp_wav = Path(tempfile.mktemp(suffix=".wav", prefix="gp_am_energy_"))
    try:
        rc, _ = _run_ffmpeg_drained([
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{max(0.0, start_s):.3f}",
            "-t", f"{max(0.25, duration_s):.3f}",
            "-i", video_path,
            "-vn", "-acodec", "pcm_s16le",
            "-ar", str(sample_rate), "-ac", "1",
            str(tmp_wav),
        ])
        if rc != 0 or not tmp_wav.is_file() or tmp_wav.stat().st_size <= 64:
            raise RuntimeError("No audio extracted")

        with wave.open(str(tmp_wav), "rb") as wf:
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if samples.size < 64 or float(np.max(np.abs(samples))) < 1e-4:
            raise RuntimeError("Silent audio")

        actual_dur_s = float(samples.size) / float(sr)
        win = max(64, int(round(0.050 * sr)))  # 50 ms RMS window
        hop = max(32, int(round(0.025 * sr)))  # 25 ms hop
        if samples.size <= win:
            rms_vals = np.array([float(np.sqrt(np.mean(samples * samples)))], dtype=np.float32)
            times = np.array([min(duration_s * 0.5, actual_dur_s * 0.5)], dtype=np.float32)
        else:
            sq = samples * samples
            csum = np.concatenate(([0.0], np.cumsum(sq, dtype=np.float64)))
            starts = np.arange(0, samples.size - win + 1, hop, dtype=np.int64)
            mean_sq = (csum[starts + win] - csum[starts]) / float(win)
            rms_vals = np.sqrt(np.maximum(0.0, mean_sq)).astype(np.float32)
            times = ((starts + 0.5 * win) / float(sr)).astype(np.float32)

        # Smooth with a ~125 ms symmetric kernel so real reaction bursts win over 1-sample clicks
        if rms_vals.size >= 5:
            k_weights = np.array([0.12, 0.23, 0.30, 0.23, 0.12], dtype=np.float32)
            smoothed = np.convolve(rms_vals, k_weights, mode="same").astype(np.float32)
        else:
            smoothed = rms_vals.copy()

        # Gently taper extreme 60ms start/end boundary clicks when clip is > 0.6s
        weighted = smoothed.copy()
        if actual_dur_s > 0.6 and weighted.size >= 6:
            edge_mask = (times < 0.06) | (times > actual_dur_s - 0.06)
            weighted[edge_mask] *= np.float32(0.88)

        peak_idx = int(np.argmax(weighted))
        peak_s = float(np.clip(times[peak_idx], 0.0, duration_s))
        peak_rms = float(smoothed[peak_idx])
        median_rms = max(1e-5, float(np.median(smoothed)))
        mean_rms = max(1e-5, float(np.mean(smoothed)))
        prominence = float(peak_rms / median_rms)
        peak_db = float(20.0 * np.log10(max(1e-5, peak_rms)))

        hook_end = min(2.5, duration_s)
        hook_mask = times <= hook_end
        hook_rms = float(np.mean(smoothed[hook_mask])) if np.any(hook_mask) else mean_rms
        hook_energy_ratio = round(float(hook_rms / mean_rms), 3)

        # Downsample energy curve to <= 48 points for UI timeline visualization
        max_pts = 48
        step = max(1, int(np.ceil(smoothed.size / float(max_pts))))
        max_r = max(1e-5, float(np.max(smoothed)))
        curve = [
            {
                "t_s": round(float(times[i]), 3),
                "rms": round(float(smoothed[i]), 5),
                "norm": round(float(smoothed[i] / max_r), 4),
            }
            for i in range(0, smoothed.size, step)
        ]

        return {
            "has_audio": True,
            "peak_s": round(peak_s, 3),
            "peak_db": round(peak_db, 2),
            "peak_prominence": round(prominence, 3),
            "hook_energy_ratio": hook_energy_ratio,
            "energy_curve": curve,
        }
    except Exception:
        fallback_peak = round(min(max(0.25, duration_s * 0.58), max(0.0, duration_s - 0.25)), 3)
        return {
            "has_audio": False,
            "peak_s": fallback_peak,
            "peak_db": -32.0,
            "peak_prominence": 1.0,
            "hook_energy_ratio": 1.0,
            "energy_curve": [
                {"t_s": round(duration_s * frac, 3), "rms": 0.0, "norm": round(0.35 + 0.65 * np.exp(-((frac - 0.58) / 0.18) ** 2), 4)}
                for frac in np.linspace(0.0, 1.0, 16)
            ],
        }
    finally:
        tmp_wav.unlink(missing_ok=True)


def _infer_mood(mood: str, transcript: str, preset: str, prominence: float) -> str:
    raw_mood = str(mood or "auto").strip().lower()
    mood_aliases = {
        "viral": "hype",
        "skill": "hype",
        "clutch": "hype",
        "funny": "fail",
        "montage": "cinematic",
        "cinema": "cinematic",
    }
    if raw_mood and raw_mood != "auto":
        return mood_aliases.get(raw_mood, raw_mood)

    low_txt = str(transcript or "").strip().lower()
    low_preset = str(preset or "viral_meme").strip().lower()

    if "chaos" in low_preset or "brainrot" in low_preset:
        return "chaos"
    if "cinematic" in low_preset:
        return "cinematic"

    if low_txt:
        if any(k in low_txt for k in _FAIL_KEYWORDS):
            return "fail"
        if any(k in low_txt for k in _HYPE_KEYWORDS):
            return "hype"
        if any(k in low_txt for k in _COMEDY_KEYWORDS):
            return "comedy"
        if any(k in low_txt for k in _REACTION_KEYWORDS):
            return "reaction"

    if prominence >= 2.2:
        return "hype"
    return "reaction"


def _select_templates_for_mood(resolved_mood: str, preset: str) -> tuple[dict, Optional[dict], Optional[dict]]:
    """Return (peak_template, start_template, end_template) tuned to mood and preset."""
    low_preset = str(preset or "viral_meme").strip().lower()

    peak_map = {
        "hype": "clutch_god",
        "skill": "clutch_god",
        "clutch": "clutch_god",
        "fail": "emotional_damage",
        "death": "gta_wasted",
        "comedy": "bruh_moment",
        "chaos": "skibidi_brainrot_zoom",
        "cinematic": "sigma_freeze",
        "cliffhanger": "vine_boom",
        "reaction": "vine_boom",
    }
    start_map = {
        "hype": "let_him_cook",
        "skill": "nah_id_win",
        "clutch": "nah_id_win",
        "fail": "record_scratch",
        "comedy": "record_scratch",
        "chaos": "wait_for_it_drop",
        "cinematic": "let_him_cook",
        "reaction": "wait_for_it_drop",
    }
    end_map = {
        "hype": "cinema_absolute",
        "skill": "mission_passed_respect",
        "clutch": "cinema_absolute",
        "fail": "gta_wasted",
        "comedy": "to_be_continued",
        "cliffhanger": "to_be_continued",
        "cinematic": "cinema_absolute",
        "chaos": "cinema_absolute",
        "reaction": "cinema_absolute",
    }

    if low_preset == "clean":
        peak_id = "clutch_god" if resolved_mood in ("hype", "skill", "clutch") else "vine_boom"
        return get_meme_template(peak_id) or dict(TRENDING_MEME_TEMPLATES[0]), None, None

    peak_tpl = get_meme_template(peak_map.get(resolved_mood, "vine_boom")) or dict(TRENDING_MEME_TEMPLATES[0])
    start_tpl = get_meme_template(start_map.get(resolved_mood, "wait_for_it_drop"))
    end_tpl = get_meme_template(end_map.get(resolved_mood, "cinema_absolute"))
    return peak_tpl, start_tpl, end_tpl


def _compute_whop_footprint(
    has_hook_banner: bool,
    meme_overlays: list[dict],
    sfx_cues: list[dict],
    caption_style: Optional[str],
    vertical_9x16: bool,
    zoom_enabled: bool,
) -> tuple[float, dict]:
    """Score transformative editing footprint (0–100) for Whop Content Rewards compliance."""
    has_captions = bool(caption_style and str(caption_style).lower() != "none")
    has_memes = len(meme_overlays) > 0
    has_sfx = len(sfx_cues) > 0
    has_dynamic_pacing = bool(zoom_enabled or len(meme_overlays) >= 2 or len(sfx_cues) >= 2)

    score = 0.0
    if has_captions:
        score += 28.0
    if has_hook_banner:
        score += 18.0
    if has_memes:
        score += min(22.0, 16.0 + 6.0 * (len(meme_overlays) - 1))
    if has_sfx:
        score += min(16.0, 11.0 + 2.5 * max(0, len(sfx_cues) - 1))
    if has_dynamic_pacing:
        score += 8.0
    if vertical_9x16:
        score += 8.0

    score = round(min(100.0, max(0.0, score)), 1)
    breakdown = {
        "has_captions": has_captions,
        "has_hook_banner": has_hook_banner,
        "has_meme_overlay": has_memes,
        "has_sfx_cues": has_sfx,
        "has_dynamic_pacing": has_dynamic_pacing,
        "vertical_9x16": vertical_9x16,
        "compliant": score >= 70.0,
    }
    return score, breakdown


def auto_plan_clip_memes(
    video_path: str,
    start_ms: int = 0,
    end_ms: Optional[int] = None,
    mood: str = "auto",
    game_id: str = "generic",
    transcript: str = "",
    preset: str = "viral_meme",
    whop_mode: bool = False,
) -> dict:
    """Analyze clip audio energy peak & hook window and return a structured Top-Down Meme/Soundboard plan."""
    path_obj = Path(video_path)
    if not path_obj.exists():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    s_ms = max(0, int(start_ms or 0))
    if end_ms is not None and int(end_ms) > s_ms:
        e_ms = int(end_ms)
    else:
        total_dur_s = _probe_video_duration_s(str(path_obj))
        e_ms = max(s_ms + 1000, int(round(total_dur_s * 1000.0)))

    clip_duration_s = max(0.5, (e_ms - s_ms) / 1000.0)
    start_s = s_ms / 1000.0

    energy = _analyze_clip_audio_energy(str(path_obj), start_s=start_s, duration_s=clip_duration_s)
    peak_s = float(energy["peak_s"])
    hook_end_s = round(min(2.5, max(0.6, clip_duration_s * 0.45 if clip_duration_s < 4.0 else 2.5)), 3)
    hook_window = {"start_s": 0.0, "end_s": hook_end_s}

    resolved_mood = _infer_mood(
        mood=mood,
        transcript=transcript,
        preset=preset,
        prominence=float(energy["peak_prominence"]),
    )
    peak_tpl, start_tpl, end_tpl = _select_templates_for_mood(resolved_mood, preset=preset)

    low_preset = str(preset or "viral_meme").strip().lower()
    is_raw = (low_preset == "raw") and not whop_mode

    game_tag = str(game_id or "generic").strip().replace("_", " ").replace("-", " ").upper()
    hook_prefix = f"[{game_tag}] " if game_tag and game_tag not in ("GENERIC", "UNKNOWN", "ALL") else ""
    hook_text = f"{hook_prefix}{peak_tpl['caption_hook']}"
    if start_tpl and peak_s > hook_end_s + 0.6:
        hook_text = f"{hook_prefix}{start_tpl['caption_hook']}"

    hook_banner: Optional[dict] = None if is_raw else {
        "enabled": True,
        "text": hook_text,
        "start_s": 0.0,
        "end_s": hook_end_s,
        "position": "top",
        "style": {
            "primary_hex": "#FACC15",
            "outline_hex": "#000000",
            "bg_hex": "#0F172A",
            "font_size": 52,
        },
    }

    meme_overlays: list[dict] = []
    sfx_cues: list[dict] = []

    if not is_raw:
        # 1. Primary peak reaction meme overlay + paired SFX anchored directly on peak_s
        peak_dur = min(float(peak_tpl.get("default_duration_s", 1.8)), max(0.6, clip_duration_s * 0.65))
        ov_start = round(max(0.0, min(max(0.0, clip_duration_s - peak_dur), peak_s - 0.12)), 3)
        ov_end = round(min(clip_duration_s, max(ov_start + 0.45, ov_start + peak_dur)), 3)
        peak_style = dict(peak_tpl.get("style") or {})
        meme_overlays.append({
            "id": f"ov_{peak_tpl['id']}_peak",
            "template_id": peak_tpl["id"],
            "text": peak_tpl["overlay_text"],
            "position": str(peak_tpl.get("position") or peak_style.get("position") or "top"),
            "start_s": ov_start,
            "end_s": ov_end,
            "style": peak_style,
        })

        # Opening scroll-stopper whoosh cue inside hook window
        sfx_cues.append({
            "id": "sfx_whoosh_open",
            "sfx_id": "whoosh_cut",
            "timestamp_s": round(min(0.08, clip_duration_s * 0.05), 3),
            "volume_db": -4.2,
            "label": "Whoosh Cut",
            "role": "hook_open",
        })

        # Riser leading into peak when enough runway exists
        if peak_s >= 1.45:
            riser_start = round(max(0.18, peak_s - 0.72), 3)
            sfx_cues.append({
                "id": "sfx_riser_prepeak",
                "sfx_id": "riser_drop",
                "timestamp_s": riser_start,
                "volume_db": -3.2,
                "label": "Riser Drop",
                "role": "pre_peak_buildup",
            })

        # Peak impact SFX synced to exact detected reaction timestamp
        rec_sfx_id = str(peak_tpl.get("recommended_sfx") or "vine_boom")
        rec_sfx_meta = get_sfx_preset(rec_sfx_id) or {"id": "vine_boom", "name": "Vine Boom", "default_volume_db": -2.0}
        sfx_cues.append({
            "id": f"sfx_{rec_sfx_meta['id']}_peak",
            "sfx_id": rec_sfx_meta["id"],
            "timestamp_s": round(max(0.0, min(clip_duration_s - 0.05, peak_s)), 3),
            "volume_db": float(rec_sfx_meta.get("default_volume_db", -2.0)),
            "label": str(rec_sfx_meta.get("name") or rec_sfx_meta.get("label") or rec_sfx_meta["id"]),
            "role": "peak_impact",
        })

        # Optional punchline closer overlay on longer clips (>= 5.2s) or whop_mode when non-overlapping
        if end_tpl and (clip_duration_s >= 5.2 or (whop_mode and clip_duration_s >= 4.0)):
            end_dur = min(1.8, clip_duration_s * 0.35)
            end_start = round(max(ov_end + 0.25, clip_duration_s - end_dur), 3)
            if end_start + 0.55 <= clip_duration_s:
                end_style = dict(end_tpl.get("style") or {})
                meme_overlays.append({
                    "id": f"ov_{end_tpl['id']}_outro",
                    "template_id": end_tpl["id"],
                    "text": end_tpl["overlay_text"],
                    "position": str(end_tpl.get("position") or end_style.get("position") or "bottom"),
                    "start_s": end_start,
                    "end_s": round(clip_duration_s, 3),
                    "style": end_style,
                })
                end_sfx_id = str(end_tpl.get("recommended_sfx") or "victory_chime")
                end_sfx_meta = get_sfx_preset(end_sfx_id)
                if end_sfx_meta and abs(end_start - peak_s) > 0.6:
                    sfx_cues.append({
                        "id": f"sfx_{end_sfx_meta['id']}_outro",
                        "sfx_id": end_sfx_meta["id"],
                        "timestamp_s": end_start,
                        "volume_db": float(end_sfx_meta.get("default_volume_db", -2.8)),
                        "label": str(end_sfx_meta.get("name") or end_sfx_meta.get("label") or end_sfx_meta["id"]),
                        "role": "outro_stinger",
                    })

    sfx_cues.sort(key=lambda c: float(c["timestamp_s"]))

    if is_raw:
        caption_style = "none"
    elif whop_mode or low_preset in (
        "viral_meme", "whop_transformative", "chaos_brainrot", "tiktok_9x16", "shorts_9x16", "whop_9x16"
    ):
        caption_style = "bold_hormozi"
    elif low_preset == "reaction":
        caption_style = "squad_color"
    else:
        caption_style = "clean_minimal"

    vertical_9x16 = bool(
        whop_mode
        or low_preset in (
            "viral_meme", "whop_transformative", "chaos_brainrot", "tiktok_9x16", "shorts_9x16", "whop_9x16", "9x16", "vertical"
        )
    )
    zoom_enabled = not is_raw
    whop_score, whop_breakdown = _compute_whop_footprint(
        has_hook_banner=bool(hook_banner),
        meme_overlays=meme_overlays,
        sfx_cues=sfx_cues,
        caption_style=None if caption_style == "none" else caption_style,
        vertical_9x16=vertical_9x16,
        zoom_enabled=zoom_enabled,
    )
    whop_checks = [k for k, v in whop_breakdown.items() if k != "compliant" and bool(v)]

    return {
        "video_path": str(path_obj),
        "start_ms": s_ms,
        "end_ms": e_ms,
        "duration_s": round(clip_duration_s, 3),
        "game_id": str(game_id or "generic"),
        "preset": str(preset or "viral_meme"),
        "mood": resolved_mood,
        "whop_mode": bool(whop_mode),
        "peak_s": peak_s,
        "peak_ms": int(round(s_ms + peak_s * 1000.0)),
        "peak_db": energy["peak_db"],
        "peak_prominence": energy["peak_prominence"],
        "hook_window": hook_window,
        "hook_energy_ratio": energy["hook_energy_ratio"],
        "energy_curve": energy["energy_curve"],
        "hook_banner": hook_banner,
        "meme_overlays": meme_overlays,
        "sfx_cues": sfx_cues,
        "caption_style": caption_style,
        "vertical_9x16": vertical_9x16,
        "vertical_layout": "blur_canvas" if vertical_9x16 else "16x9",
        "zoom_punch": {
            "enabled": zoom_enabled,
            "peak_s": peak_s,
            "scale": 1.18,
            "window_s": 1.35,
        },
        "whop_footprint_score": whop_score,
        "whop_footprint_ratio": round(whop_score / 100.0, 3),
        "whop_compliant": bool(whop_breakdown["compliant"]),
        "whop_breakdown": whop_breakdown,
        "whop_transformative_checks": whop_checks,
        "summary": f"Peak at {peak_s:.1f}s · {len(meme_overlays)} meme(s), {len(sfx_cues)} SFX cue(s) · Whop {whop_score:.0f}/100",
    }


# ── Sample-Accurate Procedural SFX Track & FFmpeg Auto-Meme Renderer ────────

def render_meme_sfx_track(
    duration_s: float,
    sfx_cues: list[dict],
    out_wav_path: str | Path,
    sr: int = DEFAULT_SR,
) -> dict:
    """Synthesize requested procedural SFX cues into a sample-accurate 48 kHz stereo WAV track (peak <= 0.95)."""
    dur = max(0.1, float(duration_s))
    sample_rate = max(8000, int(sr))
    n_samples = max(1, int(round(dur * sample_rate)))
    buf = np.zeros((n_samples, 2), dtype=np.float32)

    mixed_count = 0
    for cue in sfx_cues or []:
        if not isinstance(cue, dict):
            continue
        sfx_id = str(cue.get("sfx_id") or cue.get("id") or "vine_boom").strip()
        if not sfx_id or sfx_id.lower() == "none":
            continue
        ts_s = max(0.0, float(cue.get("timestamp_s", cue.get("start_s", 0.0)) or 0.0))
        if ts_s >= dur:
            continue
        vol_db = float(cue.get("volume_db", -2.0) if cue.get("volume_db") is not None else -2.0)
        gain = float(np.clip(10.0 ** (vol_db / 20.0), 0.05, 1.8))

        wave_arr, _, _ = synthesize_meme_sfx_array(sfx_id, sr=sample_rate)
        start_idx = int(round(ts_s * sample_rate))
        if _mix_into(buf, wave_arr, start_idx, gain=gain):
            mixed_count += 1

    peak = float(np.max(np.abs(buf))) if buf.size else 0.0
    if peak > MAX_SAFE_PEAK:
        buf *= np.float32(MAX_SAFE_PEAK / peak)
        peak = float(np.max(np.abs(buf)))

    out_p = Path(out_wav_path)
    _write_stereo_wav(out_p, buf, sr=sample_rate)
    return {
        "wav_path": str(out_p),
        "cues_mixed": mixed_count,
        "peak_amplitude": round(peak, 6),
        "sample_rate": sample_rate,
        "duration_s": round(float(n_samples) / float(sample_rate), 6),
    }


def _resolve_system_fontfile(prefer_impact: bool = True) -> Optional[Path]:
    """Locate a valid TrueType font on Windows/macOS/Linux so FFmpeg drawtext emits zero Fontconfig warnings."""
    candidates: list[Path] = []
    if sys.platform == "win32":
        windir = Path(os.environ.get("WINDIR", "C:/Windows"))
        fonts_dir = windir / "Fonts"
        if prefer_impact:
            candidates.append(fonts_dir / "impact.ttf")
        candidates.extend([
            fonts_dir / "arialbd.ttf",
            fonts_dir / "segoeui.ttf",
            fonts_dir / "arial.ttf",
        ])
    else:
        candidates.extend([
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            Path("/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"),
            Path("/System/Library/Fonts/Supplemental/Impact.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        ])
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _hex_to_ffmpeg_color(hex_str: Optional[str], default_hex: str = "FACC15", alpha: str = "") -> str:
    raw = str(hex_str or "").strip().lstrip("#")
    if len(raw) == 6 and all(c in "0123456789abcdefABCDEF" for c in raw):
        return f"0x{raw.upper()}{alpha}"
    return f"0x{default_hex}{alpha}"


def _clean_drawtext_ascii(text: str) -> str:
    """Keep printable characters rendered cleanly by Impact/Arial (stripping unsupported surrogate glyphs)."""
    cleaned = "".join(ch for ch in str(text or "") if 32 <= ord(ch) <= 126)
    return re.sub(r"\s+", " ", cleaned).strip() or "VIRAL MOMENT"


def _drawtext_xy_for_position(position: str, is_hook: bool = False, vertical: bool = False) -> tuple[str, str]:
    pos = str(position or "top").strip().lower()
    if is_hook:
        y_hook = "h*0.08" if vertical else "h*0.06"
        return "(w-text_w)/2", y_hook

    if pos == "center":
        return "(w-text_w)/2", "(h-text_h)/2"
    if pos in ("bottom", "bottom_center"):
        return "(w-text_w)/2", ("h*0.80-text_h" if vertical else "h*0.84-text_h")
    if pos == "bottom_left":
        return "w*0.06", ("h*0.80-text_h" if vertical else "h*0.84-text_h")
    if pos == "top_right":
        return "w*0.94-text_w", ("h*0.16" if vertical else "h*0.15")
    # Default top / top_center below hook banner lane
    return "(w-text_w)/2", ("h*0.17" if vertical else "h*0.18")


def _build_drawtext_filter(
    text: str,
    start_s: float,
    end_s: float,
    target_h: int,
    position: str,
    primary_hex: str,
    bg_hex: str,
    is_hook: bool,
    vertical: bool,
    tmp_dir: Path,
    idx: int,
    font_path: Optional[Path],
) -> str:
    """Build a bulletproof FFmpeg drawtext filter using a UTF-8 textfile and expansion=none."""
    txt_file = tmp_dir / f"dt_{idx}.txt"
    txt_file.write_text(_clean_drawtext_ascii(text), encoding="utf-8")

    scale_ratio = max(0.35, min(1.6, float(target_h) / (1920.0 if vertical else 1080.0)))
    base_px = (44 if vertical else 38) if is_hook else (70 if vertical else 58)
    fontsize = max(16, int(round(base_px * scale_ratio)))
    borderw = max(2, int(round(4 * scale_ratio)))
    boxborderw = max(6, int(round(12 * scale_ratio)))

    x_expr, y_expr = _drawtext_xy_for_position(position, is_hook=is_hook, vertical=vertical)
    fg_col = _hex_to_ffmpeg_color(primary_hex, default_hex="FACC15")
    bg_col = _hex_to_ffmpeg_color(bg_hex, default_hex="0F172A", alpha="CC")

    parts: list[str] = ["expansion=none"]
    if font_path is not None:
        parts.append(f"fontfile='{_escape_ffmpeg_filter_path(font_path)}'")
    parts.extend([
        f"textfile='{_escape_ffmpeg_filter_path(txt_file)}'",
        f"fontsize={fontsize}",
        f"fontcolor={fg_col}",
        f"borderw={borderw}",
        "bordercolor=black",
        "box=1",
        f"boxcolor={bg_col}",
        f"boxborderw={boxborderw}",
        f"x={x_expr}",
        f"y={y_expr}",
        f"enable='between(t,{max(0.0, start_s):.3f},{max(start_s + 0.15, end_s):.3f})'",
    ])
    return "drawtext=" + ":".join(parts)


def render_auto_meme_clip(
    video_path: str,
    output_path: Optional[str] = None,
    plan: Optional[dict] = None,
    burn_captions: bool = True,
    caption_segments: Optional[list[dict]] = None,
    vertical_9x16: bool = False,
    normalize_lufs: bool = True,
) -> dict:
    """Render an auto-planned meme clip with procedural stereo SFX mix, -14 LUFS normalization, drawtext badges, 9:16 framing, and captions."""
    src_path = Path(video_path)
    if not src_path.exists():
        raise FileNotFoundError(f"Video file not found: {video_path}")

    plan_dict = dict(plan or {})
    use_vertical = bool(vertical_9x16) if vertical_9x16 is not None else bool(plan_dict.get("vertical_9x16", False))

    if output_path and str(output_path).strip():
        dst = Path(str(output_path).strip())
    else:
        suffix_tag = "9x16" if use_vertical else "16x9"
        dst = src_path.parent / f"{src_path.stem}_auto_meme_{suffix_tag}.mp4"
    dst.parent.mkdir(parents=True, exist_ok=True)

    s_ms = max(0, int(plan_dict.get("start_ms", 0) or 0))
    raw_end_ms = plan_dict.get("end_ms")
    if raw_end_ms is not None and int(raw_end_ms) > s_ms:
        e_ms = int(raw_end_ms)
    elif plan_dict.get("duration_s"):
        e_ms = s_ms + max(500, int(round(float(plan_dict["duration_s"]) * 1000.0)))
    else:
        e_ms = s_ms + max(1000, int(round(_probe_video_duration_s(str(src_path)) * 1000.0)))

    start_s = s_ms / 1000.0
    duration_s = max(0.5, (e_ms - s_ms) / 1000.0)

    src_w, src_h = _probe_video_dimensions(str(src_path))
    target_w, target_h = (1080, 1920) if use_vertical else (max(64, (src_w // 2) * 2), max(64, (src_h // 2) * 2))

    with tempfile.TemporaryDirectory(prefix="gp_automeme_") as td:
        tmp_dir = Path(td)
        font_impact = _resolve_system_fontfile(prefer_impact=True)
        font_sans = _resolve_system_fontfile(prefer_impact=False)

        # 1. Synthesize sample-accurate procedural stereo SFX track
        sfx_cues = list(plan_dict.get("sfx_cues") or [])
        sfx_wav = tmp_dir / "meme_sfx_mix.wav"
        sfx_meta = render_meme_sfx_track(
            duration_s=duration_s,
            sfx_cues=sfx_cues,
            out_wav_path=sfx_wav,
            sr=DEFAULT_SR,
        )
        has_sfx_track = sfx_meta["cues_mixed"] > 0 and sfx_wav.is_file()

        # 2. Build Video Filtergraph: 9:16 vertical blur_canvas -> peak zoom punch -> drawtext hook & meme badges -> ASS captions
        v_layout_graph: Optional[str] = None
        vf_parts: list[str] = []

        if use_vertical:
            v_layout = str(plan_dict.get("vertical_layout") or "blur_canvas")
            if v_layout == "16x9":
                v_layout = "blur_canvas"
            v_filter = _build_vertical_filter(v_layout, crop_x=0.5)
            if ";" in v_filter:
                v_layout_graph = v_filter
            else:
                vf_parts.append(v_filter)

        zoom_cfg = plan_dict.get("zoom_punch") or {}
        if isinstance(zoom_cfg, dict) and zoom_cfg.get("enabled"):
            z_peak = float(zoom_cfg.get("peak_s", plan_dict.get("peak_s", duration_s * 0.5)))
            if 0.0 <= z_peak <= duration_s:
                z_scale = max(1.05, min(1.45, float(zoom_cfg.get("scale", 1.18))))
                z_half = 0.5 * max(0.4, float(zoom_cfg.get("window_s", 1.35)))
                z0 = max(0.0, z_peak - z_half * 0.45)
                z1 = min(duration_s, z_peak + z_half * 1.15)
                vf_parts.append(
                    f"crop=w='if(between(t,{z0:.2f},{z1:.2f}),trunc(iw/{z_scale:.2f}/2)*2,iw)'"
                    f":h='if(between(t,{z0:.2f},{z1:.2f}),trunc(ih/{z_scale:.2f}/2)*2,ih)'"
                    f":x='(iw-out_w)/2':y='(ih-out_h)/2',scale={target_w}:{target_h}"
                )

        dt_idx = 0
        overlays_applied = 0
        hook_cfg = plan_dict.get("hook_banner")
        if isinstance(hook_cfg, dict) and hook_cfg.get("enabled", True) and str(hook_cfg.get("text") or "").strip():
            h_style = hook_cfg.get("style") if isinstance(hook_cfg.get("style"), dict) else {}
            vf_parts.append(
                _build_drawtext_filter(
                    text=str(hook_cfg["text"]),
                    start_s=float(hook_cfg.get("start_s", 0.0)),
                    end_s=min(duration_s, float(hook_cfg.get("end_s", min(2.5, duration_s)))),
                    target_h=target_h,
                    position=str(hook_cfg.get("position") or "top_center"),
                    primary_hex=str(h_style.get("primary_hex") or "#FACC15"),
                    bg_hex=str(h_style.get("bg_hex") or "#0F172A"),
                    is_hook=True,
                    vertical=use_vertical,
                    tmp_dir=tmp_dir,
                    idx=dt_idx,
                    font_path=font_sans or font_impact,
                )
            )
            dt_idx += 1

        for ov in plan_dict.get("meme_overlays") or []:
            if not isinstance(ov, dict):
                continue
            tpl = get_meme_template(str(ov["template_id"])) if ov.get("template_id") else None
            ov_text = str(ov.get("text") or "").strip()
            if not ov_text and tpl:
                ov_text = str(tpl.get("overlay_text") or "")
            if not ov_text:
                continue
            if isinstance(ov.get("style"), dict):
                ov_style = ov["style"]
            elif tpl and isinstance(tpl.get("style"), dict):
                ov_style = tpl["style"]
            else:
                ov_style = {}
            st_s = max(0.0, float(ov.get("start_s", 0.0)))
            en_s = min(duration_s, max(st_s + 0.3, float(ov.get("end_s", st_s + 1.8))))
            vf_parts.append(
                _build_drawtext_filter(
                    text=ov_text,
                    start_s=st_s,
                    end_s=en_s,
                    target_h=target_h,
                    position=str(ov.get("position") or ov_style.get("position") or "top"),
                    primary_hex=str(ov_style.get("primary_hex") or "#FACC15"),
                    bg_hex=str(ov_style.get("bg_hex") or "#0F172A"),
                    is_hook=False,
                    vertical=use_vertical,
                    tmp_dir=tmp_dir,
                    idx=dt_idx,
                    font_path=font_impact,
                )
            )
            dt_idx += 1
            overlays_applied += 1

        # 3. Optional burned captions via styled ASS subtitles
        captions_burned = False
        segs_to_burn = list(caption_segments or plan_dict.get("caption_segments") or [])
        raw_cap_style = str(plan_dict.get("caption_style") or "bold_hormozi").strip().lower()
        cap_style_map = {
            "bold_hormozi": "hormozi",
            "hormozi": "hormozi",
            "pop_impact": "hormozi",
            "squad_color": "karaoke",
            "karaoke": "karaoke",
            "clean_minimal": "bar",
            "bar": "bar",
            "bold": "bold",
        }
        if burn_captions and segs_to_burn and raw_cap_style != "none":
            ass_file = tmp_dir / "captions.ass"
            resolved_ass_style = cap_style_map.get(raw_cap_style, "hormozi")
            if _write_ass_subtitles(
                segments=segs_to_burn,
                clip_start_ms=s_ms,
                clip_end_ms=e_ms,
                style=resolved_ass_style,
                ass_path=ass_file,
            ):
                vf_parts.append(f"ass='{_escape_ffmpeg_filter_path(ass_file)}'")
                captions_burned = True

        # 4. Audio mixing (source audio + procedural stereo SFX track) + -14 LUFS loudness normalization
        src_has_audio = len(probe_audio_streams(str(src_path))) > 0
        last_err: Optional[Exception] = None

        for enc_args in _video_encoder_candidates("h264", high_quality=True):
            cmd = [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
                "-ss", f"{start_s:.3f}",
                "-t", f"{duration_s:.3f}",
                "-i", str(src_path),
            ]
            if has_sfx_track:
                cmd.extend(["-i", str(sfx_wav)])

            fc_lines: list[str] = []
            cur_v = "[0:v:0]"
            if v_layout_graph is not None:
                fc_lines.append(f"{cur_v}{v_layout_graph}[vlay]")
                cur_v = "[vlay]"
            if vf_parts:
                fc_lines.append(f"{cur_v}{','.join(vf_parts)}[vout]")
                cur_v = "[vout]"

            audio_out_label: Optional[str] = None
            if src_has_audio and has_sfx_track:
                fc_lines.append("[0:a:0]aformat=sample_rates=48000:channel_layouts=stereo[asrc]")
                fc_lines.append("[1:a:0]aformat=sample_rates=48000:channel_layouts=stereo[asfx]")
                fc_lines.append(
                    "[asrc][asfx]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[amixed]"
                )
                audio_out_label = "[amixed]"
            elif src_has_audio:
                fc_lines.append("[0:a:0]aformat=sample_rates=48000:channel_layouts=stereo[asrc]")
                audio_out_label = "[asrc]"
            elif has_sfx_track:
                fc_lines.append("[1:a:0]aformat=sample_rates=48000:channel_layouts=stereo[asfx]")
                audio_out_label = "[asfx]"

            if audio_out_label and normalize_lufs:
                fc_lines.append(f"{audio_out_label}loudnorm=I=-14:TP=-1.5:LRA=11[anorm]")
                audio_out_label = "[anorm]"

            if fc_lines:
                cmd.extend(["-filter_complex", ";".join(fc_lines)])
                cmd.extend(["-map", "0:v:0" if cur_v == "[0:v:0]" else cur_v])
                if audio_out_label:
                    cmd.extend(["-map", audio_out_label])
            else:
                cmd.extend(["-map", "0:v:0", "-map", "0:a:0?"])

            cmd.extend([
                *enc_args,
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart",
                str(dst),
            ])

            rc, stderr_out = _run_ffmpeg_drained(cmd)
            if rc == 0 and dst.exists() and dst.stat().st_size > 1000:
                size_bytes = int(dst.stat().st_size)
                cues_n = int(sfx_meta["cues_mixed"])
                return {
                    "ok": True,
                    "output_path": str(dst),
                    "duration_ms": int(round(duration_s * 1000.0)),
                    "duration_s": round(duration_s, 3),
                    "format": "mp4",
                    "vertical_9x16": use_vertical,
                    "normalize_lufs": bool(normalize_lufs),
                    "lufs_normalized": bool(normalize_lufs),
                    "sfx_cues_mixed": cues_n,
                    "sfx_applied": cues_n,
                    "meme_overlays_applied": overlays_applied,
                    "overlays_applied": overlays_applied,
                    "captions_burned": captions_burned,
                    "file_size_bytes": size_bytes,
                    "whop_footprint_score": float(plan_dict.get("whop_footprint_score", 0.0)),
                    "message": f"Rendered {'9:16 vertical' if use_vertical else '16:9'} Auto-Meme MP4 ({overlays_applied} meme(s), {cues_n} SFX cue(s)).",
                }
            last_err = RuntimeError(f"ffmpeg ({enc_args[1]}) rc={rc}: {stderr_out[-350:]}")

        raise RuntimeError(f"Auto-meme clip render failed: {last_err}")
