"""Local multi-speaker voice clustering, voiceprint enrollment, and multi-track speaker attribution."""
from __future__ import annotations

import base64
import json
import math
import os
import subprocess
import sys
import tempfile
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Sequence

import numpy as np

DEFAULT_SPEAKER_PROFILES: dict[str, dict[str, str]] = {
    "speaker_1": {"speaker_id": "speaker_1", "name": "You", "color": "#22d3ee"},
    "speaker_2": {"speaker_id": "speaker_2", "name": "Squadmate 1", "color": "#facc15"},
    "speaker_3": {"speaker_id": "speaker_3", "name": "Squadmate 2", "color": "#4ade80"},
    "speaker_4": {"speaker_id": "speaker_4", "name": "Squadmate 3", "color": "#fb7185"},
}

_WIN_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
_SILENCE_RMS_FLOOR = 1e-4
_VOICE_BAND_LO_HZ = 85.0
_VOICE_BAND_HI_HZ = 3400.0
_BAND_EDGES_HZ = (80.0, 160.0, 280.0, 460.0, 740.0, 1150.0, 1750.0, 2550.0, 3600.0)
_SINGLE_TRACK_SPLIT_THRESHOLD = 0.85
_VOICEPRINT_SEG_THRESHOLD = 0.78
_VOICEPRINT_TRACK_THRESHOLD = 0.72
_VOICEPRINT_VECTOR_DIM = 13


def _load_mono_pcm16(wav_path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = int(wf.getframerate())
        ch = int(wf.getnchannels())
        sw = int(wf.getsampwidth())
        raw = wf.readframes(wf.getnframes())
    if sw != 2 or sr <= 0 or not raw:
        return np.zeros(0, dtype=np.float32), max(1, sr)
    pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        pcm = pcm.reshape(-1, ch).mean(axis=1)
    return pcm, sr


def _slice_segment(samples: np.ndarray, sr: int, start_s: float, end_s: float) -> np.ndarray:
    if len(samples) == 0 or sr <= 0:
        return np.zeros(0, dtype=np.float32)
    i0 = max(0, min(len(samples), int(round(max(0.0, start_s) * sr))))
    i1 = max(i0, min(len(samples), int(round(max(start_s, end_s) * sr))))
    if i1 <= i0:
        i1 = min(len(samples), i0 + max(1, int(0.1 * sr)))
    return samples[i0:i1]


def _voice_band_rms(chunk: np.ndarray, sr: int) -> float:
    """Compute RMS energy within the human voice frequency band (85-3400 Hz)."""
    n = len(chunk)
    if n == 0:
        return 0.0
    x = chunk.astype(np.float64) - float(np.mean(chunk))
    if n < 32:
        return float(np.sqrt(np.mean(x * x)))
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sr))
    mask = (freqs >= _VOICE_BAND_LO_HZ) & (freqs <= _VOICE_BAND_HI_HZ)
    if not np.any(mask):
        return float(np.sqrt(np.mean(x * x)))
    # Parseval scaling for one-sided rFFT power -> time-domain mean square
    power = (spec.real * spec.real + spec.imag * spec.imag)
    weights = np.full(len(spec), 2.0, dtype=np.float64)
    weights[0] = 1.0
    if n % 2 == 0:
        weights[-1] = 1.0
    band_ms = float(np.sum(power[mask] * weights[mask])) / float(n * n)
    return math.sqrt(max(0.0, band_ms))


def _track_energy_baseline(samples: np.ndarray, sr: int) -> tuple[float, float]:
    """Return (floor_rms, active_rms) across 100ms frames so quiet mics and loud Discord compare fairly."""
    frame_len = max(160, int(round(0.10 * sr)))
    n_frames = len(samples) // frame_len
    if n_frames <= 0:
        v = _voice_band_rms(samples, sr)
        return v * 0.5, v
    # Cap frame sampling for very long tracks (>1h) to stay fast while keeping accurate quantiles
    step = max(1, n_frames // 2400)
    vals = [
        _voice_band_rms(samples[i * frame_len:(i + 1) * frame_len], sr)
        for i in range(0, n_frames, step)
    ]
    arr = np.asarray(vals, dtype=np.float64)
    floor_rms = float(np.percentile(arr, 20))
    active_rms = float(np.percentile(arr, 90))
    return floor_rms, active_rms


def _choose_multitrack_indices(
    segments: list[dict],
    track_wavs: Sequence[Path],
) -> Optional[tuple[list[int], dict[int, tuple[np.ndarray, int]]]]:
    """Attribute each segment to the track index with highest voice-band energy above baseline."""
    loaded_tracks: list[tuple[int, np.ndarray, int, float, float]] = []
    for idx, wav_path in enumerate(track_wavs):
        if not wav_path.exists() or wav_path.stat().st_size <= 44:
            continue
        try:
            samples, sr = _load_mono_pcm16(wav_path)
        except Exception:
            continue
        if len(samples) == 0:
            continue
        floor_rms, active_rms = _track_energy_baseline(samples, sr)
        if active_rms < _SILENCE_RMS_FLOOR and float(np.max(np.abs(samples))) < _SILENCE_RMS_FLOOR * 4.0:
            continue
        loaded_tracks.append((idx, samples, sr, floor_rms, max(active_rms, _SILENCE_RMS_FLOOR)))

    if len(loaded_tracks) < 2:
        return None

    chosen_tracks: list[int] = []
    for seg in segments:
        start_s = float(seg.get("start", 0.0))
        end_s = float(seg.get("end", start_s + 0.5))
        best_track = loaded_tracks[0][0]
        best_score = -1.0
        for idx, samples, sr, floor_rms, active_rms in loaded_tracks:
            sl = _slice_segment(samples, sr, start_s, end_s)
            seg_rms = _voice_band_rms(sl, sr)
            if seg_rms < _SILENCE_RMS_FLOOR:
                score = 0.0
            else:
                score = max(0.0, seg_rms - 0.85 * floor_rms) / active_rms
            if score > best_score:
                best_score = score
                best_track = idx
        chosen_tracks.append(best_track)

    track_audio = {idx: (samples, sr) for idx, samples, sr, _, _ in loaded_tracks}
    return chosen_tracks, track_audio


def _attribute_multitrack(
    segments: list[dict],
    track_wavs: Sequence[Path],
    max_speakers: int,
    enrolled_vec: Optional[np.ndarray] = None,
    simple_mode: bool = False,
) -> Optional[list[str]]:
    """Attribute each segment to a speaker using multi-track voice-band energy and optional voiceprint."""
    chosen_res = _choose_multitrack_indices(segments, track_wavs)
    if chosen_res is None:
        return None
    chosen_tracks, track_audio = chosen_res

    counts: dict[int, int] = {}
    for t in chosen_tracks:
        counts[t] = counts.get(t, 0) + 1

    if enrolled_vec is not None:
        track_sims: dict[int, list[float]] = {}
        seg_sims: list[float] = []
        for seg, t in zip(segments, chosen_tracks):
            samples, sr = track_audio[t]
            sl = _slice_segment(samples, sr, float(seg.get("start", 0.0)), float(seg.get("end", 0.5)))
            stats = _extract_voiceprint_stats(sl, sr, max_frames=48)
            sim = _cosine_similarity(stats["unit_vec"], enrolled_vec) if stats is not None else 0.0
            seg_sims.append(sim)
            if stats is not None:
                track_sims.setdefault(t, []).append(sim)

        best_user_track: Optional[int] = None
        best_track_sim = -1.0
        for t, sims in track_sims.items():
            avg_sim = float(np.mean(sims))
            if avg_sim > best_track_sim:
                best_track_sim = avg_sim
                best_user_track = t

        if best_user_track is not None and best_track_sim >= _VOICEPRINT_TRACK_THRESHOLD:
            other_tracks = sorted(
                t for t in counts.keys() if t != best_user_track
            )
            if simple_mode or max_speakers <= 2:
                return [
                    "speaker_1" if t == best_user_track else "speaker_2"
                    for t in chosen_tracks
                ]
            ranked_others = sorted(other_tracks, key=lambda t: (-counts[t], t))[:max(0, max_speakers - 1)]
            ordered_others = sorted(ranked_others)
            other_map = {t: f"speaker_{i + 2}" for i, t in enumerate(ordered_others)}
            fallback_other = f"speaker_{len(ordered_others) + 1}" if ordered_others else "speaker_2"
            return [
                "speaker_1" if t == best_user_track else other_map.get(t, fallback_other)
                for t in chosen_tracks
            ]

        # No track matched as a whole; check per-segment similarity and reserve speaker_1 for user matches
        other_tracks = sorted(counts.keys())
        if simple_mode or max_speakers <= 2:
            return [
                "speaker_1" if sim >= _VOICEPRINT_SEG_THRESHOLD else "speaker_2"
                for sim in seg_sims
            ]
        ranked_others = sorted(other_tracks, key=lambda t: (-counts[t], t))[:max(1, max_speakers - 1)]
        ordered_others = sorted(ranked_others)
        other_map = {t: f"speaker_{i + 2}" for i, t in enumerate(ordered_others)}
        fallback_other = f"speaker_{len(ordered_others) + 1}" if ordered_others else "speaker_2"
        return [
            "speaker_1" if sim >= _VOICEPRINT_SEG_THRESHOLD else other_map.get(t, fallback_other)
            for t, sim in zip(chosen_tracks, seg_sims)
        ]

    # Map active attributed track indices in ascending track order so Track 1 -> speaker_1, Track 2 -> speaker_2
    ranked_tracks = sorted(counts.keys(), key=lambda t: (-counts[t], t))[:max_speakers]
    ordered_tracks = sorted(ranked_tracks)
    track_to_speaker = {t: f"speaker_{i + 1}" for i, t in enumerate(ordered_tracks)}
    fallback_speaker = f"speaker_{len(ordered_tracks)}" if ordered_tracks else "speaker_1"
    mapped = [track_to_speaker.get(t, fallback_speaker) for t in chosen_tracks]
    if simple_mode:
        return ["speaker_1" if s == "speaker_1" else "speaker_2" for s in mapped]
    return mapped


def _estimate_frame_f0_hz(frame: np.ndarray, sr: int) -> Optional[float]:
    """Estimate fundamental frequency (70-500 Hz) via normalized autocorrelation."""
    n = len(frame)
    if n < 256:
        return None
    x = frame.astype(np.float64) - float(np.mean(frame))
    energy = float(np.dot(x, x))
    if energy <= 1e-10:
        return None
    min_lag = max(2, int(sr / 500.0))
    max_lag = min(n - 2, int(sr / 70.0))
    if max_lag <= min_lag:
        return None

    fft_len = 1 << int(math.ceil(math.log2(2 * n)))
    spec = np.fft.rfft(x, n=fft_len)
    acf = np.fft.irfft(spec * np.conj(spec), n=fft_len)[:max_lag + 1]
    acf_norm = acf[min_lag:max_lag + 1] / energy
    peak_offset = int(np.argmax(acf_norm))
    peak_val = float(acf_norm[peak_offset])
    if peak_val < 0.30:
        return None
    best_lag = min_lag + peak_offset
    return float(sr) / float(best_lag)


def _extract_segment_voice_features(chunk: np.ndarray, sr: int) -> Optional[np.ndarray]:
    """Extract a loudness-invariant compact voice feature vector from a mono audio slice."""
    if len(chunk) < 128 or sr <= 0:
        return None

    frame_len = min(1024, max(256, 1 << int(math.floor(math.log2(len(chunk))))))
    hop = max(128, frame_len // 2)
    if len(chunk) < frame_len:
        padded = np.zeros(frame_len, dtype=np.float32)
        padded[:len(chunk)] = chunk
        frames = [padded]
    else:
        starts = range(0, len(chunk) - frame_len + 1, hop)
        # Cap frames per segment to keep long monologue segments fast
        step = max(1, len(starts) // 48)
        frames = [chunk[s:s + frame_len] for s in list(starts)[::step]]

    rms_vals = np.array([float(np.sqrt(np.mean(f.astype(np.float64) ** 2))) for f in frames])
    max_rms = float(np.max(rms_vals)) if len(rms_vals) > 0 else 0.0
    if max_rms < _SILENCE_RMS_FLOOR:
        return None

    active_thresh = max(_SILENCE_RMS_FLOOR, 0.25 * max_rms)
    active_frames = [f for f, r in zip(frames, rms_vals) if r >= active_thresh]
    if not active_frames:
        return None

    win = np.hanning(frame_len)
    freqs = np.fft.rfftfreq(frame_len, d=1.0 / float(sr))
    voice_mask = (freqs >= 60.0) & (freqs <= 4000.0)
    voice_freqs = freqs[voice_mask]

    band_masks = [
        (freqs >= _BAND_EDGES_HZ[b]) & (freqs < _BAND_EDGES_HZ[b + 1])
        for b in range(len(_BAND_EDGES_HZ) - 1)
    ]

    f0_vals: list[float] = []
    centroids: list[float] = []
    zcr_freqs: list[float] = []
    band_profiles: list[np.ndarray] = []

    for f in active_frames:
        x = f.astype(np.float64) - float(np.mean(f))
        norm = math.sqrt(float(np.mean(x * x)))
        if norm < _SILENCE_RMS_FLOOR:
            continue
        x = x / norm

        f0 = _estimate_frame_f0_hz(x, sr)
        if f0 is not None:
            f0_vals.append(f0)

        spec_pow = np.abs(np.fft.rfft(x * win)) ** 2
        v_pow = spec_pow[voice_mask]
        v_sum = float(np.sum(v_pow))
        if v_sum > 1e-12:
            centroid = float(np.sum(voice_freqs * v_pow) / v_sum)
            centroids.append(max(60.0, centroid))

        crossings = float(np.sum((x[:-1] >= 0.0) != (x[1:] >= 0.0)))
        zcr_hz = 0.5 * float(sr) * (crossings / float(max(1, len(x) - 1)))
        zcr_freqs.append(max(60.0, zcr_hz))

        b_e = np.array([float(np.sum(spec_pow[m])) for m in band_masks], dtype=np.float64)
        b_total = float(np.sum(b_e))
        if b_total > 1e-12:
            band_profiles.append(np.log1p(10.0 * (b_e / b_total)))

    if not centroids or not band_profiles:
        return None

    med_centroid = float(np.median(centroids))
    med_zcr = float(np.median(zcr_freqs)) if zcr_freqs else med_centroid
    med_f0 = float(np.median(f0_vals)) if f0_vals else min(450.0, med_centroid)
    mean_bands = np.mean(np.vstack(band_profiles), axis=0)

    return np.concatenate([
        np.array([
            1.2 * math.log2(max(60.0, med_f0) / 100.0),
            1.0 * math.log2(max(60.0, med_centroid) / 100.0),
            0.8 * math.log2(max(60.0, med_zcr) / 100.0),
        ], dtype=np.float64),
        0.5 * mean_bands,
    ])


def _extract_voiceprint_stats(
    chunk: np.ndarray,
    sr: int,
    max_frames: int = 120,
) -> Optional[dict]:
    """Extract normalized 8-band voice energy, centroid, rolloff, ZCR, and F0 median/IQR."""
    if len(chunk) < 128 or sr <= 0:
        return None

    frame_len = min(1024, max(256, 1 << int(math.floor(math.log2(len(chunk))))))
    hop = max(128, frame_len // 2)
    if len(chunk) < frame_len:
        padded = np.zeros(frame_len, dtype=np.float32)
        padded[:len(chunk)] = chunk
        frames = [padded]
    else:
        starts = range(0, len(chunk) - frame_len + 1, hop)
        step = max(1, len(starts) // max(1, int(max_frames)))
        frames = [chunk[s:s + frame_len] for s in list(starts)[::step]]

    rms_vals = np.array([float(np.sqrt(np.mean(f.astype(np.float64) ** 2))) for f in frames])
    max_rms = float(np.max(rms_vals)) if len(rms_vals) > 0 else 0.0
    if max_rms < _SILENCE_RMS_FLOOR:
        return None

    active_thresh = max(_SILENCE_RMS_FLOOR, 0.25 * max_rms)
    active_frames = [f for f, r in zip(frames, rms_vals) if r >= active_thresh]
    if not active_frames:
        return None

    win = np.hanning(frame_len)
    freqs = np.fft.rfftfreq(frame_len, d=1.0 / float(sr))
    voice_mask = (freqs >= 60.0) & (freqs <= 4000.0)
    voice_freqs = freqs[voice_mask]
    band_masks = [
        (freqs >= _BAND_EDGES_HZ[b]) & (freqs < _BAND_EDGES_HZ[b + 1])
        for b in range(len(_BAND_EDGES_HZ) - 1)
    ]

    f0_vals: list[float] = []
    centroids: list[float] = []
    rolloffs: list[float] = []
    zcr_freqs: list[float] = []
    band_profiles: list[np.ndarray] = []

    for f in active_frames:
        x = f.astype(np.float64) - float(np.mean(f))
        norm = math.sqrt(float(np.mean(x * x)))
        if norm < _SILENCE_RMS_FLOOR:
            continue
        x = x / norm

        f0 = _estimate_frame_f0_hz(x, sr)
        if f0 is not None:
            f0_vals.append(f0)

        spec_pow = np.abs(np.fft.rfft(x * win)) ** 2
        v_pow = spec_pow[voice_mask]
        v_sum = float(np.sum(v_pow))
        if v_sum > 1e-12:
            centroid = float(np.sum(voice_freqs * v_pow) / v_sum)
            centroids.append(max(60.0, centroid))
            cdf = np.cumsum(v_pow)
            ro_idx = int(np.searchsorted(cdf, 0.85 * v_sum))
            ro_idx = min(ro_idx, len(voice_freqs) - 1)
            rolloffs.append(max(80.0, float(voice_freqs[ro_idx])))

        crossings = float(np.sum((x[:-1] >= 0.0) != (x[1:] >= 0.0)))
        zcr_hz = 0.5 * float(sr) * (crossings / float(max(1, len(x) - 1)))
        zcr_freqs.append(max(60.0, zcr_hz))

        b_e = np.array([float(np.sum(spec_pow[m])) for m in band_masks], dtype=np.float64)
        b_total = float(np.sum(b_e))
        if b_total > 1e-12:
            band_profiles.append(np.log1p(10.0 * (b_e / b_total)))

    if not centroids or not band_profiles:
        return None

    med_centroid = float(np.median(centroids))
    med_rolloff = float(np.median(rolloffs)) if rolloffs else med_centroid
    med_zcr = float(np.median(zcr_freqs)) if zcr_freqs else med_centroid
    med_f0 = float(np.median(f0_vals)) if f0_vals else min(450.0, med_centroid)
    iqr_f0 = (
        float(np.percentile(f0_vals, 75) - np.percentile(f0_vals, 25))
        if len(f0_vals) >= 4
        else 0.0
    )

    mean_bands = np.mean(np.vstack(band_profiles), axis=0)
    band_norm = float(np.linalg.norm(mean_bands))
    bands_unit = mean_bands / band_norm if band_norm > 1e-12 else mean_bands

    raw_vec = np.concatenate([
        1.2 * bands_unit,
        np.array([
            1.1 * math.log2(max(60.0, med_f0) / 180.0),
            0.35 * math.log1p(max(0.0, iqr_f0) / 25.0),
            0.9 * math.log2(max(60.0, med_centroid) / 600.0),
            0.7 * math.log2(max(80.0, med_rolloff) / 1200.0),
            0.7 * math.log2(max(60.0, med_zcr) / 500.0),
        ], dtype=np.float64),
    ])
    vec_norm = float(np.linalg.norm(raw_vec))
    if vec_norm <= 1e-12:
        return None
    unit_vec = raw_vec / vec_norm

    return {
        "unit_vec": unit_vec,
        "bands": bands_unit,
        "spectral_centroid_hz": med_centroid,
        "spectral_rolloff_hz": med_rolloff,
        "zcr_hz": med_zcr,
        "f0_median_hz": med_f0,
        "f0_iqr_hz": iqr_f0,
    }


def _cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    if a.shape != b.shape or a.ndim != 1 or len(a) == 0:
        return 0.0
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-12:
        return 0.0
    return float(np.dot(a, b) / denom)


def _load_voiceprint_vector(voiceprint_path: Optional[str | Path]) -> Optional[np.ndarray]:
    if not voiceprint_path:
        return None
    p = Path(voiceprint_path)
    if not p.exists() or not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        raw = data.get("vector") if isinstance(data, dict) else None
        if not isinstance(raw, list) or len(raw) != _VOICEPRINT_VECTOR_DIM:
            return None
        vec = np.asarray([float(v) for v in raw], dtype=np.float64)
        if not np.all(np.isfinite(vec)):
            return None
        norm = float(np.linalg.norm(vec))
        if norm <= 1e-12:
            return None
        return vec / norm
    except Exception:
        return None


def _try_load_16k_wav_sliced(
    wav_path: Path,
    start_ms: Optional[int],
    end_ms: Optional[int],
) -> Optional[tuple[np.ndarray, int]]:
    try:
        samples, sr = _load_mono_pcm16(wav_path)
    except Exception:
        return None
    if sr != 16000 or len(samples) == 0:
        return None
    if start_ms is not None or end_ms is not None:
        s_s = max(0.0, float(start_ms or 0) / 1000.0)
        e_s = (float(end_ms) / 1000.0) if end_ms is not None else (len(samples) / float(sr))
        samples = _slice_segment(samples, sr, s_s, e_s)
    return samples, sr


def _resolve_ffmpeg_bin() -> str:
    try:
        from processing.clip import _ffmpeg_bin
        return _ffmpeg_bin()
    except Exception:
        return "ffmpeg"


def _decode_with_ffmpeg_mono_16k(
    src_path: Path,
    dst_wav: Path,
    start_ms: Optional[int],
    end_ms: Optional[int],
) -> tuple[np.ndarray, int]:
    cmd = [_resolve_ffmpeg_bin(), "-nostdin", "-y"]
    if start_ms is not None and start_ms > 0:
        cmd.extend(["-ss", f"{start_ms / 1000.0:.3f}"])
    cmd.extend(["-i", str(src_path)])
    if end_ms is not None:
        dur_ms = end_ms - max(0, start_ms or 0)
        if dur_ms > 0:
            cmd.extend(["-t", f"{dur_ms / 1000.0:.3f}"])
    cmd.extend([
        "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1",
        str(dst_wav),
    ])
    res = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=60,
        creationflags=_WIN_NO_WINDOW,
    )
    if res.returncode != 0 or not dst_wav.exists() or dst_wav.stat().st_size <= 44:
        err_tail = res.stderr.decode("utf-8", errors="ignore")[-300:]
        raise RuntimeError(f"FFmpeg audio decode failed: {err_tail}")
    return _load_mono_pcm16(dst_wav)


def extract_voiceprint(
    audio_path: Optional[str] = None,
    audio_base64: Optional[str] = None,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
    save_path: Optional[str] = None,
) -> dict:
    """Extract a 100% local acoustic voiceprint from WAV/MP4/WebM/OGG or base64 audio.

    Optionally slices to `[start_ms, end_ms]` and writes the JSON voiceprint atomically to `save_path`.
    """
    if not audio_path and not audio_base64:
        raise ValueError("Provide either audio_path or audio_base64")
    if start_ms is not None and start_ms < 0:
        raise ValueError("start_ms must be >= 0")
    if start_ms is not None and end_ms is not None and end_ms <= start_ms:
        raise ValueError("end_ms must be greater than start_ms")

    with tempfile.TemporaryDirectory(prefix="gp_vp_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        samples: Optional[np.ndarray] = None
        sr = 16000

        if audio_base64:
            payload = audio_base64.strip()
            if payload.startswith("data:") and "," in payload[:100]:
                payload = payload.split(",", 1)[1]
            raw_bytes = base64.b64decode(payload)
            if not raw_bytes:
                raise ValueError("Decoded audio_base64 is empty")
            ext = ".wav" if raw_bytes[:4] == b"RIFF" else ".bin"
            in_file = tmp_root / f"input{ext}"
            in_file.write_bytes(raw_bytes)
            if ext == ".wav":
                direct = _try_load_16k_wav_sliced(in_file, start_ms, end_ms)
                if direct is not None:
                    samples, sr = direct
            if samples is None:
                samples, sr = _decode_with_ffmpeg_mono_16k(
                    in_file, tmp_root / "decoded.wav", start_ms, end_ms
                )
        else:
            src_path = Path(str(audio_path))
            if not src_path.exists() or not src_path.is_file():
                raise FileNotFoundError(f"Audio source not found: {audio_path}")
            if src_path.suffix.lower() == ".wav":
                direct = _try_load_16k_wav_sliced(src_path, start_ms, end_ms)
                if direct is not None:
                    samples, sr = direct
            if samples is None:
                samples, sr = _decode_with_ffmpeg_mono_16k(
                    src_path, tmp_root / "decoded.wav", start_ms, end_ms
                )

    if samples is None or len(samples) == 0 or sr <= 0:
        raise ValueError("No readable audio samples found")

    stats = _extract_voiceprint_stats(samples, sr, max_frames=160)
    if stats is None:
        raise ValueError("No active speech detected in audio sample")

    voiceprint = {
        "version": 1,
        "vector": [round(float(v), 6) for v in stats["unit_vec"]],
        "bands": [round(float(b), 6) for b in stats["bands"]],
        "spectral_centroid_hz": round(float(stats["spectral_centroid_hz"]), 2),
        "spectral_rolloff_hz": round(float(stats["spectral_rolloff_hz"]), 2),
        "zcr_hz": round(float(stats["zcr_hz"]), 2),
        "f0_median_hz": round(float(stats["f0_median_hz"]), 2),
        "f0_iqr_hz": round(float(stats["f0_iqr_hz"]), 2),
        "sample_duration_s": round(float(len(samples)) / float(sr), 3),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

    if save_path:
        dst = Path(save_path)
        dst.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".vp_", suffix=".tmp", dir=str(dst.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(voiceprint, fh, indent=2)
                fh.flush()
            os.replace(tmp_name, dst)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    return voiceprint


def _deterministic_kmeans(features: np.ndarray, k: int, max_iter: int = 25) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic farthest-point k-means on feature rows."""
    n = features.shape[0]
    global_mean = np.mean(features, axis=0)
    first_idx = int(np.argmax(np.linalg.norm(features - global_mean, axis=1)))
    centers = [features[first_idx].copy()]

    for _ in range(1, k):
        dists = np.min(
            np.stack([np.linalg.norm(features - c, axis=1) for c in centers], axis=0),
            axis=0,
        )
        next_idx = int(np.argmax(dists))
        centers.append(features[next_idx].copy())

    centroids = np.vstack(centers)
    labels = np.zeros(n, dtype=np.int64)

    for _ in range(max_iter):
        dist_mat = np.linalg.norm(features[:, None, :] - centroids[None, :, :], axis=2)
        new_labels = np.argmin(dist_mat, axis=1)
        if np.array_equal(new_labels, labels) and _ > 0:
            break
        labels = new_labels
        for c_idx in range(k):
            members = features[labels == c_idx]
            if len(members) > 0:
                centroids[c_idx] = np.mean(members, axis=0)

    return labels, centroids


def _select_kmeans_labels(feat_mat: np.ndarray, max_clusters: int) -> np.ndarray:
    """Select 1..max_clusters labels when inter-cluster distance exceeds solo-voice variance."""
    n = feat_mat.shape[0]
    max_k = min(max(1, int(max_clusters)), n)
    best_labels = np.zeros(n, dtype=np.int64)
    for k in range(2, max_k + 1):
        labels, centroids = _deterministic_kmeans(feat_mat, k)
        unique_clusters = np.unique(labels)
        if len(unique_clusters) < k:
            break

        min_inter = float("inf")
        for i in range(k):
            for j in range(i + 1, k):
                d = float(np.linalg.norm(centroids[i] - centroids[j]))
                if d < min_inter:
                    min_inter = d

        intra_dists = np.linalg.norm(feat_mat - centroids[labels], axis=1)
        mean_intra = float(np.mean(intra_dists)) if len(intra_dists) > 0 else 0.0

        if min_inter >= _SINGLE_TRACK_SPLIT_THRESHOLD and min_inter >= 1.8 * max(mean_intra, 0.25):
            best_labels = labels
        else:
            break
    return best_labels


def _attribute_single_track_with_voiceprint(
    segments: list[dict],
    mix_wav_path: Path,
    enrolled_vec: np.ndarray,
    max_speakers: int,
    simple_mode: bool,
) -> Optional[list[str]]:
    """Identify enrolled main user (`speaker_1`) and classify all others (`speaker_2`..`speaker_N`)."""
    if not mix_wav_path.exists() or mix_wav_path.stat().st_size <= 44:
        return None
    try:
        samples, sr = _load_mono_pcm16(mix_wav_path)
    except Exception:
        return None
    if len(samples) == 0:
        return None

    assigned: list[Optional[str]] = [None] * len(segments)
    voiced_indices: list[int] = []
    other_indices: list[int] = []
    other_feats: list[np.ndarray] = []

    for idx, seg in enumerate(segments):
        start_s = float(seg.get("start", 0.0))
        end_s = float(seg.get("end", start_s + 0.5))
        sl = _slice_segment(samples, sr, start_s, end_s)
        stats = _extract_voiceprint_stats(sl, sr, max_frames=48)
        if stats is None:
            continue
        voiced_indices.append(idx)
        sim = _cosine_similarity(stats["unit_vec"], enrolled_vec)
        if sim >= _VOICEPRINT_SEG_THRESHOLD:
            assigned[idx] = "speaker_1"
        else:
            other_indices.append(idx)
            f = _extract_segment_voice_features(sl, sr)
            other_feats.append(f if f is not None else stats["unit_vec"])

    if not voiced_indices:
        return ["speaker_1"] * len(segments)

    if other_indices:
        if simple_mode or max_speakers <= 2 or len(other_indices) == 1:
            for idx in other_indices:
                assigned[idx] = "speaker_2"
        else:
            feat_mat = np.vstack(other_feats)
            other_labels = _select_kmeans_labels(feat_mat, max_speakers - 1)
            remap: dict[int, str] = {}
            for seg_idx, cid in zip(other_indices, other_labels):
                key = int(cid)
                if key not in remap:
                    remap[key] = f"speaker_{len(remap) + 2}"
                assigned[seg_idx] = remap[key]

    # Fill any unvoiced/silent segments from nearest voiced neighbor
    out: list[str] = []
    for idx in range(len(segments)):
        if assigned[idx] is not None:
            out.append(assigned[idx] or "speaker_2")
        else:
            nearest_spk = "speaker_2"
            nearest_dist = float("inf")
            for v_idx in voiced_indices:
                d = abs(v_idx - idx)
                if d < nearest_dist:
                    nearest_dist = d
                    nearest_spk = assigned[v_idx] or "speaker_2"
            out.append(nearest_spk)
    return out


def _cluster_single_track(
    segments: list[dict],
    mix_wav_path: Path,
    max_speakers: int,
    simple_mode: bool = False,
) -> Optional[list[str]]:
    """Cluster single-track segments into 1..max_speakers distinct voices."""
    if not mix_wav_path.exists() or mix_wav_path.stat().st_size <= 44:
        return None
    try:
        samples, sr = _load_mono_pcm16(mix_wav_path)
    except Exception:
        return None
    if len(samples) == 0:
        return None

    feats: list[Optional[np.ndarray]] = []
    valid_indices: list[int] = []
    for idx, seg in enumerate(segments):
        start_s = float(seg.get("start", 0.0))
        end_s = float(seg.get("end", start_s + 0.5))
        sl = _slice_segment(samples, sr, start_s, end_s)
        f = _extract_segment_voice_features(sl, sr)
        feats.append(f)
        if f is not None:
            valid_indices.append(idx)

    if len(valid_indices) <= 1 or max_speakers <= 1:
        return ["speaker_1"] * len(segments)

    feat_mat = np.vstack([feats[i] for i in valid_indices if feats[i] is not None])
    best_labels = _select_kmeans_labels(feat_mat, max_speakers)

    raw_assigned: list[Optional[int]] = [None] * len(segments)
    for pos, seg_idx in enumerate(valid_indices):
        raw_assigned[seg_idx] = int(best_labels[pos])

    # Fill any unvoiced/silent segments from the nearest voiced neighbor
    for idx in range(len(segments)):
        if raw_assigned[idx] is None:
            nearest_label = 0
            nearest_dist = float("inf")
            for v_idx in valid_indices:
                d = abs(v_idx - idx)
                if d < nearest_dist:
                    nearest_dist = d
                    nearest_label = raw_assigned[v_idx] or 0
            raw_assigned[idx] = nearest_label

    # Remap cluster IDs deterministically in order of first appearance -> speaker_1..speaker_N
    remap: dict[int, str] = {}
    out: list[str] = []
    for cid in raw_assigned:
        key = 0 if cid is None else cid
        if key not in remap:
            remap[key] = f"speaker_{len(remap) + 1}"
        spk = remap[key]
        out.append(("speaker_1" if spk == "speaker_1" else "speaker_2") if simple_mode else spk)
    return out


def assign_speakers_to_segments(
    transcript_segments: list[dict],
    mix_wav_path: Optional[Path] = None,
    track_wavs: Optional[list[Path]] = None,
    max_speakers: int = 4,
    voiceprint_path: Optional[str | Path] = None,
    caption_color_mode: str = "squad",
) -> list[dict]:
    """Attach deterministic `speaker_id` (`speaker_1`..`speaker_4`) to every transcript segment.

    Path 1 (Multi-track): attributes segments by relative voice-band RMS across extracted tracks,
    optionally pinning the track matching `voiceprint_path` to `speaker_1`.
    Path 2 (Single-track): matches `voiceprint_path` when provided or clusters compact voice
    features from `mix_wav_path`.
    When `caption_color_mode == "simple"`, all non-`speaker_1` voices collapse cleanly to `speaker_2`.
    """
    if not transcript_segments:
        return []

    eff_max = max(1, min(4, int(max_speakers)))
    simple_mode = str(caption_color_mode or "squad").strip().lower() == "simple"
    valid_ids = {"speaker_1", "speaker_2"} if simple_mode else {f"speaker_{i}" for i in range(1, eff_max + 1)}
    enrolled_vec = _load_voiceprint_vector(voiceprint_path)

    normalized_tracks = [Path(p) for p in (track_wavs or []) if p]
    existing_tracks = [p for p in normalized_tracks if p.exists() and p.stat().st_size > 44]

    speaker_ids: Optional[list[str]] = None
    if len(existing_tracks) >= 2:
        speaker_ids = _attribute_multitrack(
            transcript_segments,
            existing_tracks,
            eff_max,
            enrolled_vec=enrolled_vec,
            simple_mode=simple_mode,
        )

    if speaker_ids is None:
        mix_path = Path(mix_wav_path) if mix_wav_path is not None else (
            existing_tracks[0] if len(existing_tracks) == 1 else None
        )
        if mix_path is not None:
            if enrolled_vec is not None:
                speaker_ids = _attribute_single_track_with_voiceprint(
                    transcript_segments,
                    mix_path,
                    enrolled_vec,
                    eff_max,
                    simple_mode=simple_mode,
                )
            else:
                speaker_ids = _cluster_single_track(
                    transcript_segments,
                    mix_path,
                    eff_max,
                    simple_mode=simple_mode,
                )

    result: list[dict] = []
    for idx, seg in enumerate(transcript_segments):
        copy = dict(seg)
        if speaker_ids is not None:
            spk = speaker_ids[idx]
            copy["speaker_id"] = ("speaker_1" if spk == "speaker_1" else "speaker_2") if simple_mode else spk
        else:
            existing_id = str(copy.get("speaker_id") or "").strip()
            if simple_mode and existing_id in {"speaker_2", "speaker_3", "speaker_4"}:
                copy["speaker_id"] = "speaker_2"
            else:
                copy["speaker_id"] = existing_id if existing_id in valid_ids else "speaker_1"
        result.append(copy)
    return result
