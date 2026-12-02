"""Vocal prosody and burst excitement analyzer (zero new dependencies).

Uses already-bundled numpy, scipy, and soundfile to extract pitch contour (F0),
spectral flux, zero-crossing rate, speech rate, and burst-energy ratio so scoring
can separate genuine laughter/pop-offs from flat yelling or sustained gunfire.
Optionally runs a local YAMNet INT8 ONNX model if present in %APPDATA%.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Optional

import numpy as np

_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['-][A-Za-z0-9]+)?")
_YAMNET_LAUGHTER_INDICES = (13, 14, 15, 16, 17, 18)
_YAMNET_CHEERING_INDEX = 66
_YAMNET_SESSION_CACHE: dict[str, Any] = {}


def _empty_prosody() -> dict[str, Any]:
    return {
        "f0_median_hz": 0.0,
        "f0_iqr_hz": 0.0,
        "spectral_flux_p95": 0.0,
        "zcr_mean": 0.0,
        "speech_rate_wps": 0.0,
        "burst_energy_ratio": 0.0,
        "excitement_score": 0.0,
        "laughter_prob": 0.0,
        "cheering_prob": 0.0,
    }


def _default_yamnet_path() -> Path:
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        return Path(appdata) / "com.gamepilot.app" / "models" / "yamnet_int8.onnx"
    return Path.home() / ".gamepilot" / "models" / "yamnet_int8.onnx"


def _estimate_f0_contour(mono: np.ndarray, sr: int) -> np.ndarray:
    """Estimate frame-level fundamental frequency (Hz) via normalized autocorrelation."""
    frame_len = max(128, int(round(sr * 0.040)))
    hop_len = max(64, int(round(sr * 0.020)))
    if len(mono) < frame_len:
        return np.array([], dtype=np.float32)

    min_lag = max(1, int(sr / 500.0))
    max_lag = min(frame_len - 1, int(sr / 75.0))
    if max_lag <= min_lag:
        return np.array([], dtype=np.float32)

    rms_all = float(np.sqrt(np.mean(mono ** 2) + 1e-12))
    energy_gate = max(1e-4, rms_all * 0.20)
    window = np.hanning(frame_len).astype(np.float32)

    f0s: list[float] = []
    for start in range(0, len(mono) - frame_len + 1, hop_len):
        frame = mono[start : start + frame_len]
        frame_rms = float(np.sqrt(np.mean(frame ** 2) + 1e-12))
        if frame_rms < energy_gate:
            continue

        centered = (frame - float(np.mean(frame))) * window
        spec = np.fft.rfft(centered, n=2 * frame_len)
        acf = np.fft.irfft(spec * np.conj(spec))[:frame_len]
        if acf[0] <= 1e-9:
            continue
        acf_norm = acf / acf[0]

        search = acf_norm[min_lag : max_lag + 1]
        if search.size == 0:
            continue
        peak_rel = int(np.argmax(search))
        peak_val = float(search[peak_rel])
        if peak_val >= 0.35:
            lag = min_lag + peak_rel
            f0s.append(float(sr) / float(lag))

    return np.array(f0s, dtype=np.float32)


def _compute_spectral_flux_p95(mono: np.ndarray, sr: int) -> float:
    """Compute 95th percentile normalized positive spectral flux."""
    n_fft = max(256, min(1024, 1 << int(np.ceil(np.log2(max(256, int(sr * 0.025)))))))
    hop = n_fft // 2
    if len(mono) < n_fft:
        return 0.0

    window = np.hanning(n_fft).astype(np.float32)
    mags: list[np.ndarray] = []
    for start in range(0, len(mono) - n_fft + 1, hop):
        frame = mono[start : start + n_fft] * window
        mag = np.abs(np.fft.rfft(frame)).astype(np.float32)
        norm = float(np.linalg.norm(mag))
        if norm > 1e-7:
            mag = mag / norm
        mags.append(mag)

    if len(mags) < 2:
        return 0.0

    flux_vals = []
    for i in range(1, len(mags)):
        diff = np.maximum(0.0, mags[i] - mags[i - 1])
        flux_vals.append(float(np.sqrt(np.sum(diff ** 2))))

    return float(np.percentile(np.array(flux_vals, dtype=np.float32), 95))


def _compute_burst_energy_ratio(mono: np.ndarray, sr: int) -> float:
    """Distinguish bursty laughter/pop-offs (high modulation) from flat tones/yelling."""
    win = max(64, int(round(sr * 0.050)))
    hop = max(32, int(round(sr * 0.025)))
    if len(mono) < win:
        return 0.0

    rms_vals: list[float] = []
    for start in range(0, len(mono) - win + 1, hop):
        seg = mono[start : start + win]
        rms_vals.append(float(np.sqrt(np.mean(seg ** 2) + 1e-12)))

    if len(rms_vals) < 3:
        return 0.0

    arr = np.array(rms_vals, dtype=np.float32)
    mean_rms = float(np.mean(arr))
    if mean_rms < 1e-5:
        return 0.0

    std_rms = float(np.std(arr))
    med_rms = float(np.median(arr))
    p95_rms = float(np.percentile(arr, 95))

    cv = std_rms / (mean_rms + 1e-6)
    peak_contrast = max(0.0, p95_rms - med_rms) / (p95_rms + 1e-6)
    ratio = 0.55 * min(1.0, cv / 1.15) + 0.45 * min(1.0, peak_contrast)
    return float(max(0.0, min(1.0, ratio)))


def _run_yamnet_onnx(
    mono: np.ndarray,
    sr: int,
    model_path: Optional[Path] = None,
) -> tuple[float, float]:
    """Optional YAMNet INT8 ONNX hook returning (laughter_prob, cheering_prob)."""
    path = Path(model_path) if model_path is not None else _default_yamnet_path()
    if not path.is_file():
        return 0.0, 0.0

    try:
        import onnxruntime as ort
        from scipy import signal as scipy_signal
    except Exception:
        return 0.0, 0.0

    try:
        key = str(path.resolve())
        sess = _YAMNET_SESSION_CACHE.get(key)
        if sess is None:
            sess = ort.InferenceSession(key, providers=["CPUExecutionProvider"])
            _YAMNET_SESSION_CACHE[key] = sess

        wav_16k = mono.astype(np.float32)
        if sr != 16000 and len(wav_16k) > 0:
            target_len = max(1, int(round(len(wav_16k) * 16000.0 / float(sr))))
            wav_16k = scipy_signal.resample(wav_16k, target_len).astype(np.float32)

        inp = sess.get_inputs()[0]
        if len(inp.shape) == 2:
            feed = wav_16k.reshape(1, -1)
        else:
            feed = wav_16k
        outputs = sess.run(None, {inp.name: feed})
        scores = np.asarray(outputs[0], dtype=np.float32)
        if scores.ndim == 2:
            mean_scores = np.mean(scores, axis=0)
        elif scores.ndim == 1:
            mean_scores = scores
        else:
            mean_scores = scores.reshape(-1)

        n_classes = mean_scores.shape[0]
        laughter_vals = [float(mean_scores[i]) for i in _YAMNET_LAUGHTER_INDICES if i < n_classes]
        laughter_prob = max(laughter_vals) if laughter_vals else 0.0
        cheering_prob = float(mean_scores[_YAMNET_CHEERING_INDEX]) if _YAMNET_CHEERING_INDEX < n_classes else 0.0
        return (
            round(max(0.0, min(1.0, laughter_prob)), 4),
            round(max(0.0, min(1.0, cheering_prob)), 4),
        )
    except Exception:
        return 0.0, 0.0


def compute_prosody_from_samples(
    samples: np.ndarray,
    sr: int,
    transcript: str = "",
    yamnet_model_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Compute vocal prosody features directly from audio samples."""
    arr = np.asarray(samples, dtype=np.float32)
    if arr.size == 0 or sr <= 0:
        return _empty_prosody()

    if arr.ndim > 1:
        mono = np.mean(arr, axis=1).astype(np.float32)
    else:
        mono = arr.astype(np.float32)

    peak_abs = float(np.max(np.abs(mono))) if mono.size else 0.0
    if peak_abs > 1.5:
        mono = mono / peak_abs

    duration_s = float(len(mono)) / float(sr)
    words = _WORD_RE.findall(str(transcript or ""))
    speech_rate_wps = round(len(words) / duration_s, 3) if duration_s > 0.05 and words else 0.0

    f0s = _estimate_f0_contour(mono, sr)
    if f0s.size > 0:
        f0_median_hz = round(float(np.median(f0s)), 2)
        f0_iqr_hz = round(float(np.percentile(f0s, 75) - np.percentile(f0s, 25)), 2)
    else:
        f0_median_hz = 0.0
        f0_iqr_hz = 0.0

    spectral_flux_p95 = round(_compute_spectral_flux_p95(mono, sr), 4)

    if mono.size >= 2:
        signs = np.signbit(mono)
        zcr_mean = round(float(np.mean(signs[1:] != signs[:-1])), 4)
    else:
        zcr_mean = 0.0

    burst_energy_ratio = round(_compute_burst_energy_ratio(mono, sr), 4)
    laughter_prob, cheering_prob = _run_yamnet_onnx(mono, sr, model_path=yamnet_model_path)

    # Combine normalized vocal excitement cues into [0.0, 1.0]
    f0_norm = min(1.0, f0_iqr_hz / 90.0)
    flux_norm = min(1.0, spectral_flux_p95 / 0.85)
    speech_norm = min(1.0, speech_rate_wps / 4.5)
    yamnet_boost = max(laughter_prob, cheering_prob)

    excitement_raw = (
        0.38 * burst_energy_ratio
        + 0.24 * f0_norm
        + 0.18 * flux_norm
        + 0.12 * speech_norm
        + 0.08 * yamnet_boost
    )
    if yamnet_boost > 0.3:
        excitement_raw = max(excitement_raw, 0.55 + 0.45 * yamnet_boost)
    excitement_score = round(max(0.0, min(1.0, excitement_raw)), 4)

    return {
        "f0_median_hz": f0_median_hz,
        "f0_iqr_hz": f0_iqr_hz,
        "spectral_flux_p95": spectral_flux_p95,
        "zcr_mean": zcr_mean,
        "speech_rate_wps": speech_rate_wps,
        "burst_energy_ratio": burst_energy_ratio,
        "excitement_score": excitement_score,
        "laughter_prob": laughter_prob,
        "cheering_prob": cheering_prob,
    }


def extract_clip_prosody(
    wav_path: str,
    start_ms: int,
    end_ms: int,
    transcript: str = "",
) -> dict[str, Any]:
    """Read `[start_ms, end_ms]` from a WAV file and compute prosody metrics."""
    if not wav_path or not os.path.exists(wav_path):
        return _empty_prosody()

    try:
        import soundfile as sf
    except Exception:
        return _empty_prosody()

    try:
        with sf.SoundFile(wav_path) as f:
            sr = int(f.samplerate)
            if sr <= 0:
                return _empty_prosody()
            start_frame = max(0, int(round((max(0, start_ms) / 1000.0) * sr)))
            end_frame = max(start_frame, int(round((max(0, end_ms) / 1000.0) * sr)))
            start_frame = min(start_frame, len(f))
            end_frame = min(end_frame, len(f))
            n_frames = max(0, end_frame - start_frame)
            if n_frames == 0:
                return _empty_prosody()
            f.seek(start_frame)
            samples = f.read(n_frames, dtype="float32", always_2d=False)
        return compute_prosody_from_samples(samples, sr, transcript=transcript)
    except Exception:
        return _empty_prosody()
