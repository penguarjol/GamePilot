"""Local multi-speaker voice clustering and multi-track speaker attribution."""
from __future__ import annotations

import math
import wave
from pathlib import Path
from typing import Optional, Sequence

import numpy as np

DEFAULT_SPEAKER_PROFILES: dict[str, dict[str, str]] = {
    "speaker_1": {"speaker_id": "speaker_1", "name": "You", "color": "#22d3ee"},
    "speaker_2": {"speaker_id": "speaker_2", "name": "Squadmate 1", "color": "#facc15"},
    "speaker_3": {"speaker_id": "speaker_3", "name": "Squadmate 2", "color": "#4ade80"},
    "speaker_4": {"speaker_id": "speaker_4", "name": "Squadmate 3", "color": "#fb7185"},
}

_SILENCE_RMS_FLOOR = 1e-4
_VOICE_BAND_LO_HZ = 85.0
_VOICE_BAND_HI_HZ = 3400.0
_BAND_EDGES_HZ = (80.0, 160.0, 280.0, 460.0, 740.0, 1150.0, 1750.0, 2550.0, 3600.0)
_SINGLE_TRACK_SPLIT_THRESHOLD = 0.85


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


def _attribute_multitrack(
    segments: list[dict],
    track_wavs: Sequence[Path],
    max_speakers: int,
) -> Optional[list[str]]:
    """Attribute each segment to the track with highest voice-band energy above its baseline."""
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

    # Map active attributed track indices in ascending track order so Track 1 -> speaker_1, Track 2 -> speaker_2
    counts: dict[int, int] = {}
    for t in chosen_tracks:
        counts[t] = counts.get(t, 0) + 1
    ranked_tracks = sorted(counts.keys(), key=lambda t: (-counts[t], t))[:max_speakers]
    ordered_tracks = sorted(ranked_tracks)
    track_to_speaker = {t: f"speaker_{i + 1}" for i, t in enumerate(ordered_tracks)}
    fallback_speaker = f"speaker_{len(ordered_tracks)}" if ordered_tracks else "speaker_1"
    return [track_to_speaker.get(t, fallback_speaker) for t in chosen_tracks]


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


def _cluster_single_track(
    segments: list[dict],
    mix_wav_path: Path,
    max_speakers: int,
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
    max_k = min(max_speakers, len(valid_indices))

    best_labels = np.zeros(len(valid_indices), dtype=np.int64)
    for k in range(2, max_k + 1):
        labels, centroids = _deterministic_kmeans(feat_mat, k)
        unique_clusters = np.unique(labels)
        if len(unique_clusters) < k:
            break

        # Minimum pairwise distance between distinct cluster centroids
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
        out.append(remap[key])
    return out


def assign_speakers_to_segments(
    transcript_segments: list[dict],
    mix_wav_path: Optional[Path] = None,
    track_wavs: Optional[list[Path]] = None,
    max_speakers: int = 4,
) -> list[dict]:
    """Attach deterministic `speaker_id` (`speaker_1`..`speaker_4`) to every transcript segment.

    Path 1 (Multi-track): attributes segments by relative voice-band RMS across extracted tracks.
    Path 2 (Single-track): clusters compact voice features from `mix_wav_path` when inter-speaker
    distance clearly exceeds solo-voice variance, remapping IDs in order of first appearance.
    """
    if not transcript_segments:
        return []

    eff_max = max(1, min(4, int(max_speakers)))
    valid_ids = {f"speaker_{i}" for i in range(1, eff_max + 1)}

    normalized_tracks = [Path(p) for p in (track_wavs or []) if p]
    existing_tracks = [p for p in normalized_tracks if p.exists() and p.stat().st_size > 44]

    speaker_ids: Optional[list[str]] = None
    if len(existing_tracks) >= 2:
        speaker_ids = _attribute_multitrack(transcript_segments, existing_tracks, eff_max)

    if speaker_ids is None:
        mix_path = Path(mix_wav_path) if mix_wav_path is not None else (
            existing_tracks[0] if len(existing_tracks) == 1 else None
        )
        if mix_path is not None:
            speaker_ids = _cluster_single_track(transcript_segments, mix_path, eff_max)

    result: list[dict] = []
    for idx, seg in enumerate(transcript_segments):
        copy = dict(seg)
        if speaker_ids is not None:
            copy["speaker_id"] = speaker_ids[idx]
        else:
            existing_id = str(copy.get("speaker_id") or "").strip()
            copy["speaker_id"] = existing_id if existing_id in valid_ids else "speaker_1"
        result.append(copy)
    return result
