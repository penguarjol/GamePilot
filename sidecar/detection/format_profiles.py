"""Format-Profiled Tri-Scale 1 Hz Highlight Detector (GamePilot v3.6.0).

Implements the proven Iter 15 Causal Asymmetric + Format-Profiled Tri-Scale
1 Hz audio detector supporting TikTok (9:16), YouTube Shorts (9:16),
Medium Highlight/Compilation (16:9), and Long-Form VOD (16:9) profiles.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import numpy as np
import soundfile as sf

# ==============================================================================
# FORMAT-SPECIFIC PROFILES (Window Geometry + Virality Scoring Weights)
# ==============================================================================
FORMAT_PROFILES: dict[str, dict[str, Any]] = {
    "tiktok_9x16": {
        "label": "TikTok (9:16 Fast Hook)",
        "aspect_ratio": "9:16",
        "target_dur_s": (14, 34),
        "pre_pad_s": 14,          # Causal pre-heavy (play precedes reaction)
        "post_pad_s": 5,          # Tight cutoff right after punchline
        "max_expand_pre": 6,
        "max_expand_post": 4,
        "weights": {
            "vocal_burst": 0.38,  # Instant vocal reaction / laugh / scream
            "flux_impact": 0.27,  # Sharp audio transient / kill SFX
            "hook_front": 0.20,   # Energy in first 3s (prevents scroll-past)
            "sustained": 0.10,
            "rms_peak": 0.05,
        },
    },
    "yt_short_9x16": {
        "label": "YouTube Shorts (9:16 Micro-Arc)",
        "aspect_ratio": "9:16",
        "target_dur_s": (26, 58),
        "pre_pad_s": 22,          # Full play setup -> climax
        "post_pad_s": 8,          # Reaction + resolution
        "max_expand_pre": 10,
        "max_expand_post": 6,
        "weights": {
            "vocal_burst": 0.28,
            "sustained": 0.28,    # Sustained action arc across the Short
            "buildup_slope": 0.20,  # Rising energy from setup -> climax
            "flux_impact": 0.14,
            "rms_peak": 0.10,
        },
    },
    "medium_16x9": {
        "label": "Medium Highlight / Compilation (16:9)",
        "aspect_ratio": "16:9",
        "target_dur_s": (18, 50),
        "pre_pad_s": 16,
        "post_pad_s": 7,
        "max_expand_pre": 8,
        "max_expand_post": 6,
        "weights": {
            "vocal_burst": 0.30,
            "sustained": 0.25,
            "flux_impact": 0.25,
            "rms_peak": 0.15,
            "buildup_slope": 0.05,
        },
    },
    "long_16x9": {
        "label": "Long-Form VOD Chapter / Full Play (16:9)",
        "aspect_ratio": "16:9",
        "target_dur_s": (24, 75),
        "pre_pad_s": 21,          # Causal reaction latency: play precedes scream
        "post_pad_s": 8,          # Avoid bloated aftermath padding
        "max_expand_pre": 10,
        "max_expand_post": 6,
        "weights": {
            "sustained": 0.35,    # Full teamfight / round longevity
            "vocal_burst": 0.25,
            "rms_peak": 0.20,
            "flux_impact": 0.12,
            "buildup_slope": 0.08,
        },
    },
}

DEFAULT_PROFILE_FORMATS: tuple[str, ...] = (
    "tiktok_9x16",
    "yt_short_9x16",
    "long_16x9",
)


def extract_1hz_audio_features(wav_path: str | Path) -> dict[str, Any]:
    """Vectorized 1 Hz audio RMS, vocal-band (300-3400 Hz) RMS, and spectral flux."""
    y, sr = sf.read(str(wav_path), dtype="float32")
    if y.ndim > 1:
        y = np.mean(y, axis=1, dtype=np.float32)

    sr = int(sr)
    if sr <= 0 or len(y) == 0:
        return {
            "duration_s": 0,
            "sample_rate": sr,
            "rms_1hz": [],
            "vocal_1hz": [],
            "flux_1hz": [],
        }

    n_sec = len(y) // sr
    if n_sec == 0:
        # Sub-second audio: pad to 1 second so callers still get a valid 1-element array
        padded = np.zeros(sr, dtype=np.float32)
        padded[: len(y)] = y
        trimmed = padded.reshape(1, sr)
        n_sec = 1
    else:
        trimmed = y[: n_sec * sr].reshape(n_sec, sr)

    rms = np.sqrt(np.mean(trimmed * trimmed, axis=1) + 1e-12)

    win = np.hanning(sr).astype(np.float32)
    spec = np.abs(np.fft.rfft(trimmed * win, axis=1))
    freqs = np.fft.rfftfreq(sr, 1.0 / float(sr))
    v_mask = (freqs >= 300.0) & (freqs <= 3400.0)
    if np.any(v_mask):
        vocal_rms = np.sqrt(np.mean(spec[:, v_mask] ** 2, axis=1) + 1e-12)
    else:
        vocal_rms = np.zeros(n_sec, dtype=np.float32)

    flux = np.zeros(n_sec, dtype=np.float32)
    if n_sec > 1:
        flux[1:] = np.mean(np.maximum(0.0, spec[1:] - spec[:-1]), axis=1)

    return {
        "duration_s": int(n_sec),
        "sample_rate": sr,
        "rms_1hz": np.round(rms, 5).tolist(),
        "vocal_1hz": np.round(vocal_rms, 3).tolist(),
        "flux_1hz": np.round(flux, 3).tolist(),
    }


def zscore_global_robust(arr: np.ndarray) -> np.ndarray:
    """Global median/MAD robust z-score over a 1D signal array."""
    a = np.asarray(arr, dtype=np.float32)
    if len(a) < 3:
        return np.zeros_like(a, dtype=np.float32)
    med = float(np.median(a))
    mad = float(np.median(np.abs(a - med))) * 1.4826
    std = max(mad, float(np.std(a)) * 0.5, 1e-6)
    return ((a - med) / std).astype(np.float32)


def zscore_rolling(arr: np.ndarray, win: int = 45) -> np.ndarray:
    """Local symmetric rolling robust z-score over a 1 Hz signal array."""
    a = np.asarray(arr, dtype=np.float32)
    n = len(a)
    if n < 5:
        return np.zeros_like(a, dtype=np.float32)
    out = np.zeros(n, dtype=np.float32)
    half = max(1, int(win) // 2)
    for i in range(n):
        lo = max(0, i - half)
        hi = min(n, i + half + 1)
        seg = a[lo:hi]
        med = float(np.median(seg))
        mad = float(np.median(np.abs(seg - med))) * 1.4826
        std = max(mad, float(np.std(seg)) * 0.5, 1e-6)
        out[i] = (a[i] - med) / std
    return out


def compute_format_virality_score(
    profile_name: str,
    lo: int,
    hi: int,
    z_rms: np.ndarray,
    z_voc: np.ndarray,
    z_flx: np.ndarray,
    sal: np.ndarray,
) -> dict[str, float]:
    """Compute format-weighted virality score (20-99) + sub-metrics for [lo, hi)."""
    prof = FORMAT_PROFILES.get(profile_name, FORMAT_PROFILES["long_16x9"])
    w = prof["weights"]
    n = len(sal)
    lo_c = max(0, min(int(lo), max(0, n - 1)))
    hi_c = max(lo_c + 1, min(int(hi), n)) if n > 0 else 0

    if n == 0 or hi_c <= lo_c:
        return {
            "score": 20.0,
            "dur_fit": 0.75,
            "hook_front": 0.0,
            "buildup": 0.0,
            "sustained": 0.0,
            "vocal_burst": 0.0,
            "flux_impact": 0.0,
            "rms_peak": 0.0,
        }

    seg_rms = z_rms[lo_c:hi_c]
    seg_voc = z_voc[lo_c:hi_c]
    seg_flx = z_flx[lo_c:hi_c]
    seg_sal = sal[lo_c:hi_c]
    dur = max(1, hi_c - lo_c)

    f_vocal_burst = float(np.clip(np.max(seg_voc) / 4.5, 0.0, 1.0))
    f_flux_impact = float(np.clip(np.max(seg_flx) / 4.5, 0.0, 1.0))
    f_rms_peak = float(np.clip(np.max(seg_rms) / 4.5, 0.0, 1.0))
    f_sustained = float(np.clip(np.mean(np.maximum(0.0, seg_sal)) / 2.2, 0.0, 1.0))

    # Hook frontload: energy in first 2-4 seconds (prevents TikTok scroll-past)
    hook_end = min(dur, max(2, min(4, dur // 3)))
    f_hook_front = float(np.clip(np.max(seg_sal[:hook_end]) / 3.0, 0.0, 1.0))

    # Buildup slope: second half hotter than first half (setup -> climax arc)
    mid = max(1, dur // 2)
    first_half = float(np.mean(seg_sal[:mid]))
    second_half = float(np.mean(seg_sal[mid:])) if mid < dur else first_half
    slope = second_half - first_half
    f_buildup = float(np.clip((slope + 0.5) / 2.5, 0.0, 1.0))

    # Duration fit multiplier: soft penalty outside target format window
    t_lo, t_hi = prof["target_dur_s"]
    if t_lo <= dur <= t_hi:
        dur_fit = 1.0
    elif dur < t_lo:
        dur_fit = max(0.75, 1.0 - 0.015 * (t_lo - dur))
    else:
        dur_fit = max(0.75, 1.0 - 0.008 * (dur - t_hi))

    raw = (
        w.get("vocal_burst", 0.0) * f_vocal_burst
        + w.get("flux_impact", 0.0) * f_flux_impact
        + w.get("rms_peak", 0.0) * f_rms_peak
        + w.get("sustained", 0.0) * f_sustained
        + w.get("hook_front", 0.0) * f_hook_front
        + w.get("buildup_slope", 0.0) * f_buildup
    ) * dur_fit

    score = float(np.clip(35.0 + raw * 64.0, 20.0, 99.0))
    return {
        "score": round(score, 2),
        "dur_fit": round(dur_fit, 3),
        "hook_front": round(f_hook_front, 3),
        "buildup": round(f_buildup, 3),
        "sustained": round(f_sustained, 3),
        "vocal_burst": round(f_vocal_burst, 3),
        "flux_impact": round(f_flux_impact, 3),
        "rms_peak": round(f_rms_peak, 3),
    }


def resolve_format_profile(
    duration_s: float,
    target_format: Optional[str] = None,
    width: int = 1280,
    height: int = 720,
) -> str:
    """Resolve a target format profile key from explicit override or input geometry."""
    if target_format and target_format in FORMAT_PROFILES:
        return target_format
    if duration_s < 42.0:
        return "tiktok_9x16"
    if duration_s < 90.0:
        return "yt_short_9x16"
    if duration_s < 600.0:
        return "medium_16x9"
    return "long_16x9"


def detect_format_candidates(
    audio_1hz: dict[str, Any],
    duration_s: float,
    audio_peaks: Optional[list[dict[str, Any]]] = None,
    scene_cuts: Optional[list[dict[str, Any]]] = None,
    target_format: Optional[str] = None,
    game_skill: Optional[dict[str, Any]] = None,
    width: int = 1280,
    height: int = 720,
    *,
    rate_per_30m: int = 48,
    min_per_5m: int = 7,
    nms_sigma: float = 0.65,
    score_threshold: float = 10.0,
) -> list[dict[str, Any]]:
    """Iter 15 Causal Asymmetric + Format-Profiled Tri-Scale 1 Hz Detector.

    Computes Tri-Scale z-scores (45% global + 35% rolling + 20% micro-burst),
    applies 5-minute temporal stratification on long VODs, builds energy-guided
    causal asymmetric windows (pre=21, post=8, shifting to pre=18, post=14 when
    post_e > 1.35 * pre_e), snaps medium-form compilations to scene cuts, emits
    a short-form energy core candidate, and deduplicates via soft_nms_clips.
    """
    from detection.clustering import soft_nms_clips

    aud = audio_1hz or {}
    rms = np.asarray(aud.get("rms_1hz") or [], dtype=np.float32)
    vocal = np.asarray(aud.get("vocal_1hz") or [], dtype=np.float32)
    flux = np.asarray(aud.get("flux_1hz") or [], dtype=np.float32)

    n = min(len(rms), len(vocal), len(flux))
    if n < 5:
        return []
    rms = rms[:n]
    vocal = vocal[:n]
    flux = flux[:n]

    dur_s = float(duration_s) if duration_s and duration_s > 0 else float(n)
    dur_ms = int(round(dur_s * 1000.0))

    fmt = resolve_format_profile(dur_s, target_format=target_format, width=width, height=height)
    prof = FORMAT_PROFILES[fmt]

    eff_rate_per_30m = int(rate_per_30m)
    if game_skill and game_skill.get("max_clips_per_30m") is not None:
        try:
            eff_rate_per_30m = max(eff_rate_per_30m, int(round(float(game_skill["max_clips_per_30m"]))))
        except (TypeError, ValueError):
            pass

    if dur_s < 90.0:
        input_regime = "short"
        roll_win = int(np.clip(round(dur_s * 0.30), 6, 20))
        micro_win = int(np.clip(round(dur_s * 0.15), 5, 12))
        min_gap = int(np.clip(round(dur_s * 0.16), 4, 9))
        base_pre = int(np.clip(round(dur_s * 0.22), 4, prof["pre_pad_s"]))
        base_post = int(np.clip(round(dur_s * 0.12), 3, prof["post_pad_s"]))
        edge_margin = 1
        pool = int(np.clip(round(dur_s / 7.0), 4, 10))
    elif dur_s < 600.0:
        input_regime = "medium"
        roll_win = int(np.clip(round(dur_s * 0.22), 20, 45))
        micro_win = 15
        min_gap = 10
        base_pre = int(prof["pre_pad_s"])
        base_post = int(prof["post_pad_s"])
        edge_margin = 2
        pool = int(np.clip(round(dur_s / 11.0), 10, 28))
    else:
        input_regime = "long"
        roll_win = 60
        micro_win = 20
        min_gap = 10
        base_pre = int(prof["pre_pad_s"])
        base_post = int(prof["post_pad_s"])
        edge_margin = 3
        pool = max(36, int(round(eff_rate_per_30m * max(1.0, dur_s / 1800.0))))

    def _tri_z(arr: np.ndarray) -> np.ndarray:
        zg = np.clip(zscore_global_robust(arr), -1.0, 6.0)
        zl = np.clip(zscore_rolling(arr, win=roll_win), -1.0, 6.0)
        zm = np.clip(zscore_rolling(arr, win=micro_win), -1.0, 6.0)
        return (0.45 * zg + 0.35 * zl + 0.20 * zm).astype(np.float32)

    z_rms = _tri_z(rms)
    z_voc = _tri_z(vocal)
    z_flx = _tri_z(flux)

    raw_comb = 0.28 * z_rms + 0.40 * z_voc + 0.32 * z_flx
    raw_burst = 0.50 * z_voc + 0.50 * z_flx

    k3 = np.array([0.25, 0.5, 0.25], dtype=np.float32)
    k7 = np.array([0.08, 0.14, 0.18, 0.20, 0.18, 0.14, 0.08], dtype=np.float32)
    sal_sustained = (
        0.55 * np.convolve(raw_comb, k3, mode="same")
        + 0.45 * np.convolve(np.maximum(0.0, raw_comb), k7, mode="same")
    )
    sal_burst = np.convolve(raw_burst, k3, mode="same")
    sal = np.maximum(sal_sustained, 0.92 * sal_burst).astype(np.float32)

    for pk in audio_peaks or []:
        sec = int(round(float(pk.get("timestamp_ms", 0)) / 1000.0))
        if 0 <= sec < n:
            sal[max(0, sec - 2) : min(n, sec + 3)] += 0.40 * float(pk.get("confidence", 0.7))

    cut_secs = sorted(
        {
            int(round(float(s.get("timestamp_ms", 0)) / 1000.0))
            for s in (scene_cuts or [])
            if s.get("timestamp_ms") is not None
        }
    )

    chosen: list[int] = []
    if input_regime == "long":
        bucket_s = 300
        n_b = max(1, (n + bucket_s - 1) // bucket_s)
        for b in range(n_b):
            b_lo, b_hi = b * bucket_s, min(n, (b + 1) * bucket_s)
            sub_order = np.argsort(sal[b_lo:b_hi])[::-1] + b_lo
            b_picked = 0
            for s in sub_order:
                si = int(s)
                if si < edge_margin or si > n - 1 - edge_margin:
                    continue
                if any(abs(si - c) < min_gap for c in chosen):
                    continue
                chosen.append(si)
                b_picked += 1
                if b_picked >= min_per_5m:
                    break
        for s in np.argsort(sal)[::-1]:
            if len(chosen) >= int(pool * 1.5):
                break
            si = int(s)
            if si < edge_margin or si > n - 1 - edge_margin:
                continue
            if any(abs(si - c) < min_gap for c in chosen):
                continue
            chosen.append(si)
    else:
        for s in np.argsort(sal)[::-1]:
            si = int(s)
            if si < edge_margin or si > n - 1 - edge_margin:
                continue
            if any(abs(si - c) < min_gap for c in chosen):
                continue
            chosen.append(si)
            if len(chosen) >= pool:
                break

    cands: list[dict[str, Any]] = []
    max_exp_pre = 4 if input_regime == "short" else int(prof["max_expand_pre"])
    max_exp_post = 3 if input_regime == "short" else int(prof["max_expand_post"])

    for si in chosen:
        # Energy-guided causal asymmetry:
        # Default pre-heavy (play precedes reaction, e.g. pre=21, post=8 for long_16x9).
        # If post-peak energy stays >1.35x hotter than pre-peak (early callout / fight starts at peak),
        # shift balance toward post_pad (pre=18, post=14 for long_16x9).
        pre_e = float(np.mean(np.maximum(0.0, sal[max(0, si - 16) : si]))) if si > 2 else 0.0
        post_e = float(np.mean(np.maximum(0.0, sal[si + 1 : min(n, si + 16)]))) if si < n - 2 else 0.0
        if input_regime != "short" and post_e > pre_e * 1.35:
            pre_pad = max(10, base_pre - 3)
            post_pad = base_post + 6
            asymmetry_mode = "post_shifted"
        else:
            pre_pad = base_pre
            post_pad = base_post
            asymmetry_mode = "causal_pre"

        lo = max(0, si - pre_pad)
        hi = min(n, si + post_pad)
        while lo > max(0, si - pre_pad - max_exp_pre) and sal[lo - 1] > 0.55:
            lo -= 1
        while hi < min(n, si + post_pad + max_exp_post) and sal[min(n - 1, hi)] > 0.55:
            hi += 1

        if cut_secs and input_regime == "medium":
            prev_cuts = [c for c in cut_secs if lo - 4 <= c < si - 3]
            next_cuts = [c for c in cut_secs if si + 3 < c <= hi + 4]
            if prev_cuts:
                lo = max(0, prev_cuts[-1])
            if next_cuts:
                hi = min(n, next_cuts[0])

        start_ms = lo * 1000
        end_ms = min(dur_ms, hi * 1000)
        if end_ms <= start_ms:
            end_ms = min(dur_ms, start_ms + 1000)

        vmeta = compute_format_virality_score(fmt, lo, hi, z_rms, z_voc, z_flx, sal)
        cands.append({
            "start_time_ms": int(start_ms),
            "end_time_ms": int(end_ms),
            "duration_ms": int(max(1000, end_ms - start_ms)),
            "timestamp_ms": int(si * 1000),
            "type": "highlight_cluster",
            "signal": "audio+vocal_prosody+flux",
            "composite_score": vmeta["score"],
            "confidence": round(min(0.99, max(0.3, vmeta["score"] / 100.0)), 3),
            "format_profile": fmt,
            "aspect_ratio": prof["aspect_ratio"],
            "asymmetry_mode": asymmetry_mode,
            "format_metrics": vmeta,
            "signals": [
                {"signal_type": "audio_peak", "signal_value": vmeta["rms_peak"], "signal_data": f"fmt:{fmt}", "timestamp_ms": int(si * 1000)},
                {"signal_type": "vocal_prosody", "signal_value": vmeta["vocal_burst"], "signal_data": f"asymmetry:{asymmetry_mode}", "timestamp_ms": int(si * 1000)},
                {"signal_type": "spectral_flux", "signal_value": vmeta["flux_impact"], "signal_data": f"hook:{vmeta['hook_front']}", "timestamp_ms": int(si * 1000)},
            ],
        })

    # Short-form energy core candidate covering the main active span
    if input_regime == "short":
        active = np.where(sal > float(np.percentile(sal, 30)))[0]
        if len(active) >= 4:
            c_lo = max(0, int(active[0]) - 2)
            c_hi = min(n, int(active[-1]) + 2)
            if (c_hi - c_lo) >= max(8, int(dur_s * 0.35)):
                peak_s = int(active[int(np.argmax(sal[active]))])
                vmeta = compute_format_virality_score(fmt, c_lo, c_hi, z_rms, z_voc, z_flx, sal)
                start_ms = c_lo * 1000
                end_ms = min(dur_ms, c_hi * 1000)
                cands.append({
                    "start_time_ms": int(start_ms),
                    "end_time_ms": int(end_ms),
                    "duration_ms": int(max(1000, end_ms - start_ms)),
                    "timestamp_ms": int(peak_s * 1000),
                    "type": "highlight_cluster",
                    "signal": "short_form_core",
                    "composite_score": vmeta["score"],
                    "confidence": 0.85,
                    "format_profile": fmt,
                    "aspect_ratio": prof["aspect_ratio"],
                    "asymmetry_mode": "short_core",
                    "format_metrics": vmeta,
                    "signals": [
                        {"signal_type": "short_form_core", "signal_value": vmeta["sustained"], "signal_data": f"fmt:{fmt}", "timestamp_ms": int(peak_s * 1000)},
                    ],
                })

    all_c = soft_nms_clips(cands, sigma=nms_sigma, score_threshold=score_threshold)

    if input_regime == "long":
        bucket_ms = 300_000
        n_buckets = max(1, (dur_ms + bucket_ms - 1) // bucket_ms)
        selected: list[dict[str, Any]] = []
        used_idx: set[int] = set()
        for b in range(n_buckets):
            b_lo, b_hi = b * bucket_ms, (b + 1) * bucket_ms
            b_cands = [
                (i, c) for i, c in enumerate(all_c)
                if b_lo <= int(c["timestamp_ms"]) < b_hi
            ]
            b_cands.sort(key=lambda x: float(x[1]["composite_score"]), reverse=True)
            for i, c in b_cands[:min_per_5m]:
                selected.append(c)
                used_idx.add(i)
        for i, c in enumerate(all_c):
            if len(selected) >= pool:
                break
            if i not in used_idx:
                selected.append(c)
        selected.sort(key=lambda c: float(c["composite_score"]), reverse=True)
        return selected[:pool]

    return all_c[:pool]


def profile_vod_all_formats(
    audio_1hz: dict[str, Any],
    duration_s: float,
    audio_peaks: Optional[list[dict[str, Any]]] = None,
    scene_cuts: Optional[list[dict[str, Any]]] = None,
    game_skill: Optional[dict[str, Any]] = None,
    width: int = 1280,
    height: int = 720,
    formats: Optional[list[str]] = None,
    top_k: int = 10,
) -> dict[str, Any]:
    """Score the same VOD across multiple target formats and return per-format top candidates + metadata."""
    target_formats = list(formats) if formats else list(DEFAULT_PROFILE_FORMATS)
    per_format: dict[str, Any] = {}

    for fmt in target_formats:
        if fmt not in FORMAT_PROFILES:
            continue
        cands = detect_format_candidates(
            audio_1hz=audio_1hz,
            duration_s=duration_s,
            audio_peaks=audio_peaks,
            scene_cuts=scene_cuts,
            target_format=fmt,
            game_skill=game_skill,
            width=width,
            height=height,
        )
        cands_sorted = sorted(cands, key=lambda c: float(c.get("composite_score", 0.0)), reverse=True)
        durs_s = [
            max(0.0, (int(c["end_time_ms"]) - int(c["start_time_ms"])) / 1000.0)
            for c in cands_sorted
        ]
        per_format[fmt] = {
            "profile": FORMAT_PROFILES[fmt],
            "candidate_count": len(cands_sorted),
            "avg_duration_s": round(float(np.mean(durs_s)), 2) if durs_s else 0.0,
            "top_score": float(cands_sorted[0]["composite_score"]) if cands_sorted else 0.0,
            "top_candidates": cands_sorted[: max(1, int(top_k))],
        }

    return {
        "duration_s": round(float(duration_s), 2),
        "width": int(width),
        "height": int(height),
        "recommended_format": resolve_format_profile(duration_s, width=width, height=height),
        "formats": per_format,
    }
