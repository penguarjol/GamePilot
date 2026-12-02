"""Procedural beat-locked audio synthesizer (48 kHz stereo float32) using pure NumPy + SciPy."""
from __future__ import annotations

import wave
from pathlib import Path
from typing import Optional, Sequence

import numpy as np
from scipy import signal

DEFAULT_SR = 48000
MAX_SAFE_PEAK = 0.95


def _fade_edges(buf: np.ndarray, fade_in_samples: int, fade_out_samples: int) -> np.ndarray:
    """Apply smooth raised-cosine fade-in and fade-out in place to prevent clicks."""
    n = buf.shape[0]
    fi = min(max(0, fade_in_samples), n // 2)
    fo = min(max(0, fade_out_samples), n // 2)
    if fi > 0:
        ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fi, dtype=np.float32)))
        buf[:fi] *= ramp[:, None]
    if fo > 0:
        ramp = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fo, dtype=np.float32)))
        buf[n - fo :] *= ramp[:, None]
    return buf


def _safe_sosfiltfilt(sos: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Zero-phase SOS filtering with graceful fallback for very short buffers."""
    padlen = 3 * (2 * len(sos) + 1 - min((sos[:, 2] == 0).sum(), (sos[:, 5] == 0).sum()))
    if x.shape[0] > padlen:
        return signal.sosfiltfilt(sos, x, axis=0).astype(np.float32)
    return signal.sosfilt(sos, x, axis=0).astype(np.float32)


def synth_riser(duration_s: float, sr: int = DEFAULT_SR) -> np.ndarray:
    """Synthesize a rising filtered-noise + harmonic pitch-sweep riser (48 kHz stereo float32).

    Designed to lead directly into a beat drop with an exponential crescendo.
    """
    dur = max(0.05, float(duration_s))
    n_samples = max(1, int(round(dur * sr)))
    t = np.linspace(0.0, dur, n_samples, endpoint=False, dtype=np.float64)
    u = t / dur  # normalized progress [0, 1)

    rng = np.random.default_rng(202601)
    noise = rng.standard_normal((n_samples, 2)).astype(np.float32)

    # Multi-band zero-phase filtered noise sweep (smoothly crossfaded low -> high)
    nyq = 0.5 * sr
    bands = [
        (140.0, min(600.0, nyq * 0.85)),
        (450.0, min(1800.0, nyq * 0.85)),
        (1400.0, min(5200.0, nyq * 0.85)),
        (3600.0, min(11000.0, nyq * 0.90)),
    ]
    centers = np.array([0.15, 0.42, 0.72, 0.96], dtype=np.float32)
    width = 0.32
    swept_noise = np.zeros((n_samples, 2), dtype=np.float32)
    u32 = u.astype(np.float32)
    for (lo, hi), c in zip(bands, centers):
        if lo < hi < nyq:
            sos = signal.butter(3, [lo, hi], btype="bandpass", fs=sr, output="sos")
            filtered = _safe_sosfiltfilt(sos, noise)
            w = np.exp(-0.5 * ((u32 - c) / width) ** 2).astype(np.float32)
            swept_noise += filtered * w[:, None]

    # Exponential harmonic pitch sweep (110 Hz -> 1320 Hz) with subtle stereo detune
    freq_l = 110.0 * (12.0 ** u)
    freq_r = 112.5 * (12.0 ** u)
    phase_l = 2.0 * np.pi * np.cumsum(freq_l) / float(sr)
    phase_r = 2.0 * np.pi * np.cumsum(freq_r) / float(sr)
    tone_l = (0.65 * np.sin(phase_l) + 0.25 * np.sin(2.0 * phase_l)).astype(np.float32)
    tone_r = (0.65 * np.sin(phase_r) + 0.25 * np.sin(2.0 * phase_r)).astype(np.float32)
    tone = np.stack([tone_l, tone_r], axis=1)

    # Crescendo amplitude envelope
    env = (0.06 + 0.94 * (u32 ** 2.3)).astype(np.float32)
    out = (0.55 * swept_noise + 0.45 * tone) * env[:, None]

    peak = float(np.max(np.abs(out))) if out.size else 0.0
    if peak > 1e-6:
        out = out * (0.72 / peak)

    _fade_edges(out, int(0.012 * sr), int(0.008 * sr))
    return out.astype(np.float32)


def synth_808_impact(duration_s: float = 0.65, sr: int = DEFAULT_SR) -> np.ndarray:
    """Synthesize a punchy sub-bass 808 pitch-drop impact (110 Hz -> 38 Hz) with click transient."""
    dur = max(0.05, float(duration_s))
    n_samples = max(1, int(round(dur * sr)))
    t = np.linspace(0.0, dur, n_samples, endpoint=False, dtype=np.float64)

    # Exponential pitch drop: 110 Hz -> 38 Hz
    f_inst = 38.0 + (110.0 - 38.0) * np.exp(-t / 0.055)
    phase = 2.0 * np.pi * np.cumsum(f_inst) / float(sr)

    # Warm saturated sub-bass body
    sub_env = (1.0 - np.exp(-t / 0.0025)) * np.exp(-t / max(0.16, dur * 0.42))
    sub = np.tanh(1.45 * np.sin(phase)) * sub_env

    # Subtle 2nd harmonic for translation on small speakers
    harm = 0.16 * np.sin(2.0 * phase) * np.exp(-t / 0.085)

    # Crisp click transient at t=0
    rng = np.random.default_rng(202602)
    click_noise = rng.standard_normal((n_samples, 2)).astype(np.float64)
    click_env = np.exp(-t / 0.0035)
    click_ping = np.sin(2.0 * np.pi * 1850.0 * t) * np.exp(-t / 0.004)
    click = (0.35 * click_noise + 0.25 * click_ping[:, None]) * click_env[:, None]

    # Mono-centered sub + slightly wide transient
    body = (sub + harm)[:, None]
    out = (body + click).astype(np.float32)

    peak = float(np.max(np.abs(out))) if out.size else 0.0
    if peak > 1e-6:
        out = out * (0.90 / peak)

    _fade_edges(out, int(0.001 * sr), int(0.015 * sr))
    return out.astype(np.float32)


def synth_whoosh(duration_s: float = 0.35, sr: int = DEFAULT_SR) -> np.ndarray:
    """Synthesize a zero-phase sosfiltfilt bandpass sweep whoosh for beat-aligned clip transitions."""
    dur = max(0.04, float(duration_s))
    n_samples = max(1, int(round(dur * sr)))
    u = np.linspace(0.0, 1.0, n_samples, endpoint=False, dtype=np.float32)

    rng = np.random.default_rng(202603)
    noise = rng.standard_normal((n_samples, 2)).astype(np.float32)

    nyq = 0.5 * sr
    # Three zero-phase bandpass stages swept up into the center cut and back down
    band_defs = [
        (220.0, min(850.0, nyq * 0.85), 0.22),
        (650.0, min(2600.0, nyq * 0.85), 0.50),
        (1900.0, min(6800.0, nyq * 0.90), 0.62),
    ]
    swept = np.zeros((n_samples, 2), dtype=np.float32)
    for lo, hi, center in band_defs:
        if lo < hi < nyq:
            sos = signal.butter(3, [lo, hi], btype="bandpass", fs=sr, output="sos")
            band_sig = _safe_sosfiltfilt(sos, noise)
            w = np.exp(-0.5 * ((u - center) / 0.22) ** 2).astype(np.float32)
            swept += band_sig * w[:, None]

    # Bell-shaped amplitude envelope peaking at the transition midpoint
    env = (np.sin(np.pi * u) ** 1.6).astype(np.float32)

    # Subtle L->R stereo pan sweep across the transition
    pan_l = np.cos(0.5 * np.pi * (0.25 + 0.5 * u)).astype(np.float32)
    pan_r = np.sin(0.5 * np.pi * (0.25 + 0.5 * u)).astype(np.float32)
    pan = np.stack([pan_l, pan_r], axis=1)

    out = (swept * env[:, None] * pan).astype(np.float32)
    peak = float(np.max(np.abs(out))) if out.size else 0.0
    if peak > 1e-6:
        out = out * (0.68 / peak)

    _fade_edges(out, int(0.008 * sr), int(0.008 * sr))
    return out.astype(np.float32)


def _mix_into(dst: np.ndarray, src: np.ndarray, start_idx: int, gain: float = 1.0) -> bool:
    """Add stereo src into dst at start_idx with bounds clamping. Returns True if any sample mixed."""
    n_dst = dst.shape[0]
    n_src = src.shape[0]
    src_start = max(0, -start_idx)
    dst_start = max(0, start_idx)
    copy_len = min(n_src - src_start, n_dst - dst_start)
    if copy_len <= 0:
        return False
    dst[dst_start : dst_start + copy_len] += src[src_start : src_start + copy_len] * np.float32(gain)
    return True


def _write_stereo_wav(path: Path, audio: np.ndarray, sr: int) -> None:
    """Write stereo float32 audio in [-1, 1] to a 16-bit PCM WAV file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(audio, -1.0, 1.0)
    pcm16 = np.round(clipped * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(int(sr))
        wf.writeframes(pcm16.tobytes())


def render_beat_synth_track(
    duration_s: float,
    beat_times_s: Sequence[float],
    drop_times_s: Sequence[float],
    cut_times_s: Optional[Sequence[float]] = None,
    sr: int = DEFAULT_SR,
    out_wav_path: Optional[str | Path] = None,
) -> dict:
    """Render a beat-locked procedural FX track (risers, 808 impacts, transition whooshes).

    Guarantees zero clipping (peak <= 0.95) and optionally writes a 48 kHz stereo WAV file.
    """
    dur = max(0.05, float(duration_s))
    n_samples = max(1, int(round(dur * sr)))
    buf = np.zeros((n_samples, 2), dtype=np.float32)

    clean_drops = sorted(
        float(t) for t in (drop_times_s or []) if 0.0 <= float(t) < dur
    )
    clean_beats = sorted(
        float(t) for t in (beat_times_s or []) if 0.0 <= float(t) < dur
    )

    # Pre-synthesize reusable 808 impact and whoosh
    impact_808 = synth_808_impact(duration_s=0.65, sr=sr)
    whoosh_fx = synth_whoosh(duration_s=0.35, sr=sr)

    n_risers = 0
    n_impacts = 0
    n_whooshes = 0

    # Place risers leading into drops and 808 impacts directly on drops
    prev_drop_t = 0.0
    for t_drop in clean_drops:
        # Riser leading into the drop if there is enough runway (>= 0.35s)
        runway = t_drop - prev_drop_t
        if t_drop >= 0.35 and runway >= 0.45:
            riser_dur = min(1.4, max(0.35, runway * 0.75))
            riser = synth_riser(duration_s=riser_dur, sr=sr)
            start_idx = int(round((t_drop - riser_dur) * sr))
            if _mix_into(buf, riser, start_idx, gain=0.72):
                n_risers += 1

        # 808 impact anchored squarely on t_drop
        impact_idx = int(round(t_drop * sr))
        if _mix_into(buf, impact_808, impact_idx, gain=0.92):
            n_impacts += 1

        prev_drop_t = t_drop

    # Place whooshes centered on cut transitions (or every 8th non-drop beat if cut_times_s is None)
    if cut_times_s is not None:
        whoosh_targets = [float(t) for t in cut_times_s if 0.0 < float(t) < dur]
    else:
        whoosh_targets = [
            b for idx, b in enumerate(clean_beats)
            if idx > 0 and idx % 8 == 0 and all(abs(b - d) > 0.15 for d in clean_drops)
        ]

    half_whoosh = whoosh_fx.shape[0] // 2
    for t_cut in whoosh_targets:
        start_idx = int(round(t_cut * sr)) - half_whoosh
        if _mix_into(buf, whoosh_fx, start_idx, gain=0.68):
            n_whooshes += 1

    # Strict anti-clipping headroom ceiling (peak <= 0.95)
    peak = float(np.max(np.abs(buf))) if buf.size else 0.0
    if peak > MAX_SAFE_PEAK:
        buf *= np.float32(MAX_SAFE_PEAK / peak)
        peak = float(np.max(np.abs(buf)))

    wav_str: Optional[str] = None
    if out_wav_path is not None:
        out_p = Path(out_wav_path)
        _write_stereo_wav(out_p, buf, sr=sr)
        wav_str = str(out_p)

    return {
        "peak_amplitude": round(peak, 6),
        "n_risers": n_risers,
        "n_impacts": n_impacts,
        "n_whooshes": n_whooshes,
        "wav_path": wav_str,
        "sample_rate": int(sr),
        "n_samples": int(n_samples),
        "duration_s": round(float(n_samples) / float(sr), 6),
    }
