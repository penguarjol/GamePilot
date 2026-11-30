"""Audio extraction, multi-track probing/mixing, and adaptive z-score peak detection."""
from __future__ import annotations

import math
import re
import subprocess
import sys
import tempfile
import threading
import wave
from pathlib import Path
from typing import Callable, Optional

import numpy as np

_WIN_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
_AUDIO_STREAM_RE = re.compile(r"Stream #0:\d+.*?:\s*Audio:")
_SILENCE_RMS_FLOOR = 1e-4


def _fmt_time(seconds: float) -> str:
    secs = max(0, int(seconds))
    mins, rem = divmod(secs, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs:d}:{mins:02d}:{rem:02d}"
    return f"{mins:02d}:{rem:02d}"


def probe_audio_stream_count(video_path: str) -> int:
    """Probe the number of audio streams in a media file via ffprobe (with ffmpeg fallback)."""
    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "a",
        "-show_entries", "stream=index",
        "-of", "csv=p=0",
        video_path,
    ]
    try:
        res = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            creationflags=_WIN_NO_WINDOW,
        )
        if res.returncode == 0:
            lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
            return len(lines)
    except Exception:
        pass

    # Fallback: parse ffmpeg -i stderr if ffprobe is unavailable
    try:
        res = subprocess.run(
            ["ffmpeg", "-nostdin", "-hide_banner", "-i", video_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            creationflags=_WIN_NO_WINDOW,
        )
        return len(_AUDIO_STREAM_RE.findall(res.stderr or ""))
    except Exception:
        return 0


def extract_audio_wav(
    video_path: str,
    wav_path: Path,
    sample_rate: int = 16000,
    duration_s: float = 0.0,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    audio_stream_idx: Optional[int] = None,
) -> Path:
    """Extract a mono 16-bit PCM WAV track via FFmpeg with live progress and cancellation."""
    cmd = [
        "ffmpeg", "-nostdin", "-y",
        "-i", video_path,
        "-vn",
    ]
    if audio_stream_idx is not None:
        cmd.extend(["-map", f"0:a:{int(audio_stream_idx)}"])
    cmd.extend([
        "-acodec", "pcm_s16le", "-ar", str(sample_rate), "-ac", "1",
        "-progress", "pipe:1", "-nostats",
        str(wav_path),
    ])
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=_WIN_NO_WINDOW,
    )

    stderr_chunks: list[str] = []

    def _drain_stderr():
        if proc.stderr is not None:
            stderr_chunks.append(proc.stderr.read())

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    err_thread.start()

    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if cancel_event and cancel_event.is_set():
                proc.kill()
                proc.wait(timeout=5)
                raise InterruptedError("Cancelled by user")
            line = line.strip()
            if line.startswith("out_time_us="):
                raw = line.split("=", 1)[1]
                if raw.isdigit() and duration_s > 0:
                    cur_s = int(raw) / 1_000_000.0
                    frac = min(0.99, cur_s / duration_s)
                    if progress_cb:
                        progress_cb(frac, f"Extracting audio ({_fmt_time(cur_s)} / {_fmt_time(duration_s)})...")
        rc = proc.wait()
        err_thread.join(timeout=2)
        if rc != 0:
            err_tail = "".join(stderr_chunks)[-400:]
            raise subprocess.CalledProcessError(rc, cmd, stderr=err_tail)
        if progress_cb:
            progress_cb(1.0, "Audio extracted")
        return wav_path
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def _load_mono_pcm16(wav_path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        if wf.getsampwidth() != 2 or wf.getnchannels() != 1:
            raise ValueError(f"Expected mono 16-bit PCM WAV, got {wf.getnchannels()}ch {wf.getsampwidth()*8}-bit")
        raw = wf.readframes(wf.getnframes())
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return samples, sr


def _write_mono_pcm16(wav_path: Path, samples: np.ndarray, sample_rate: int = 16000) -> Path:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return wav_path


def _rolling_mean_std(values: np.ndarray, window: int) -> tuple[np.ndarray, np.ndarray]:
    """Fast O(N) centered rolling mean and std using cumulative sums."""
    n = len(values)
    if n == 0:
        return np.array([], dtype=np.float64), np.array([], dtype=np.float64)
    w = max(1, min(int(window), n))
    if w <= 1:
        return values.astype(np.float64), np.ones(n, dtype=np.float64)

    half_l = w // 2
    half_r = w - half_l - 1
    padded = np.pad(values.astype(np.float64), (half_l, half_r), mode="edge")
    csum = np.concatenate(([0.0], np.cumsum(padded)))
    csum2 = np.concatenate(([0.0], np.cumsum(padded * padded)))
    mean = (csum[w:] - csum[:-w]) / float(w)
    var = np.maximum(0.0, (csum2[w:] - csum2[:-w]) / float(w) - mean * mean)
    return mean, np.sqrt(var)


def detect_audio_peaks(
    video_path: str,
    threshold_db: float = -17.0,
    wav_path: Optional[Path] = None,
    duration_s: float = 0.0,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    min_gap_s: float = 5.0,
    max_peaks_per_10m: int = 20,
    use_adaptive_zscore: bool = True,
) -> dict:
    """Detect standout audio peaks using adaptive rolling z-score prominence + dB floor."""
    owned_wav = False
    target_wav = wav_path
    if target_wav is None or not target_wav.exists():
        target_wav = Path(tempfile.mktemp(suffix=".wav"))
        owned_wav = True

    try:
        if owned_wav:
            extract_audio_wav(
                video_path,
                target_wav,
                sample_rate=16000,
                duration_s=duration_s,
                progress_cb=(lambda f, d: progress_cb(f * 0.7, d)) if progress_cb else None,
                cancel_event=cancel_event,
            )

        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")

        if progress_cb:
            progress_cb(0.75, "Analyzing audio energy peaks...")

        y, sr = _load_mono_pcm16(target_wav)
        duration_ms = int(len(y) / sr * 1000) if sr > 0 else 0
        if len(y) == 0:
            return {"peaks": [], "duration_ms": 0, "muted": True}

        frame_length = 2048
        hop_length = 512
        if len(y) < frame_length:
            rms = np.array([float(np.sqrt(np.mean(y * y)))], dtype=np.float32)
        else:
            num_frames = 1 + (len(y) - frame_length) // hop_length
            strides = (y.strides[0] * hop_length, y.strides[0])
            frames = np.lib.stride_tricks.as_strided(y, shape=(num_frames, frame_length), strides=strides)
            rms = np.sqrt(np.mean(frames * frames, axis=1))

        ref = float(np.max(rms)) if len(rms) > 0 else 0.0
        overall_rms = float(np.sqrt(np.mean(rms * rms))) if len(rms) > 0 else 0.0
        if ref <= _SILENCE_RMS_FLOOR or overall_rms < _SILENCE_RMS_FLOOR:
            if progress_cb:
                progress_cb(1.0, "Audio track is muted/silent (0 peaks)")
            return {"peaks": [], "duration_ms": duration_ms, "muted": True}

        rms_db = 20.0 * np.log10(np.maximum(rms, 1e-10) / ref)
        times = np.arange(len(rms_db), dtype=np.float64) * (hop_length / float(sr))
        effective_dur_s = max(duration_s, duration_ms / 1000.0, 1.0)

        median_db = float(np.median(rms_db))
        mad_db = float(np.median(np.abs(rms_db - median_db)))
        robust_std = max(2.0, 1.4826 * mad_db)

        frames_per_sec = float(sr) / float(hop_length)
        roll_win = max(16, int(round(20.0 * frames_per_sec)))
        local_mean, local_std = _rolling_mean_std(rms_db, roll_win)

        global_z = (rms_db - median_db) / robust_std
        local_z = (rms_db - local_mean) / np.maximum(local_std, 2.0)
        prominence_z = np.maximum(local_z, global_z)

        classic_threshold = max(threshold_db, median_db + 12.0)
        if use_adaptive_zscore:
            # Allow standout spikes even in loud compressed mixes (high local_z) while
            # rejecting sustained flat loudness (low prominence_z)
            adaptive_floor = max(threshold_db, median_db + 5.0)
            eligible_mask = (
                (rms_db > classic_threshold)
                | ((rms_db > adaptive_floor) & (prominence_z >= 2.2))
            )
            prominence_score = (rms_db - local_mean) + 2.5 * prominence_z
        else:
            eligible_mask = rms_db > classic_threshold
            prominence_score = rms_db - classic_threshold

        # Respect min_gap_s while avoiding suppressing close bursts on tiny clips (<15s)
        eff_min_gap_s = (
            min(float(min_gap_s), max(2.0, effective_dur_s * 0.45))
            if effective_dur_s < 15.0
            else max(1.0, float(min_gap_s))
        )

        eligible_indices = np.flatnonzero(eligible_mask)
        # Non-maximum suppression ranked by prominence so the true spike wins over ramp-up
        order = eligible_indices[np.argsort(prominence_score[eligible_indices])[::-1]]

        picked_indices: list[int] = []
        picked_times: list[float] = []
        db_span = max(4.0, abs(classic_threshold))

        for idx in order:
            t = float(times[idx])
            if all(abs(t - pt) >= eff_min_gap_s for pt in picked_times):
                picked_indices.append(int(idx))
                picked_times.append(t)

        # Cap total peaks proportional to duration, preserving highest-prominence spikes
        max_peaks = max(2, int(math.ceil(max(1, int(max_peaks_per_10m)) * (effective_dur_s / 600.0))))
        if len(picked_indices) > max_peaks:
            picked_indices = picked_indices[:max_peaks]

        # Restore chronological order
        picked_indices.sort()

        peaks = []
        for idx in picked_indices:
            t = float(times[idx])
            db_val = float(rms_db[idx])
            z_val = float(prominence_z[idx])
            rel_strength = max(0.0, (db_val - threshold_db) / db_span)
            z_boost = min(0.35, max(0.0, (z_val - 2.0) * 0.08)) if use_adaptive_zscore else 0.0
            conf = float(min(1.0, max(0.55, 0.55 + rel_strength * 0.30 + z_boost)))
            peaks.append({
                "timestamp_ms": int(t * 1000),
                "type": "audio_peak",
                "label": f"Audio peak ({db_val:.1f} dB)",
                "confidence": round(conf, 3),
                "prominence": round(float(prominence_score[idx]), 2),
                "signal": "audio",
            })

        if progress_cb:
            progress_cb(1.0, f"Audio analysis complete ({len(peaks)} peaks)")

        return {"peaks": peaks, "duration_ms": duration_ms, "muted": False}
    finally:
        if owned_wav:
            target_wav.unlink(missing_ok=True)


def analyze_multitrack_wavs(
    track_wavs: list[Path],
    duration_s: float = 0.0,
    mix_out_path: Optional[Path] = None,
    threshold_db: float = -17.0,
    min_gap_s: float = 5.0,
    max_peaks_per_10m: int = 20,
    cancel_event: Optional[threading.Event] = None,
) -> dict:
    """Analyze pre-extracted per-track WAVs independently, filter muted tracks, and build a
    per-track loudness-normalized Whisper mix WAV."""
    active_tracks: list[int] = []
    muted_tracks: list[int] = []
    normalized_arrays: list[np.ndarray] = []
    sample_rate = 16000
    max_duration_ms = int(duration_s * 1000) if duration_s > 0 else 0
    all_peaks: list[dict] = []

    for idx, wav_path in enumerate(track_wavs):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")
        if not wav_path.exists() or wav_path.stat().st_size <= 44:
            muted_tracks.append(idx)
            continue

        y, sr = _load_mono_pcm16(wav_path)
        sample_rate = sr or sample_rate
        track_dur_ms = int(len(y) / sr * 1000) if sr > 0 else 0
        if track_dur_ms > max_duration_ms:
            max_duration_ms = track_dur_ms

        if len(y) == 0:
            muted_tracks.append(idx)
            continue

        rms = float(np.sqrt(np.mean(y * y)))
        peak_amp = float(np.max(np.abs(y)))
        if rms < _SILENCE_RMS_FLOOR or peak_amp < (_SILENCE_RMS_FLOOR * 4.0):
            muted_tracks.append(idx)
            continue

        active_tracks.append(idx)
        res = detect_audio_peaks(
            video_path=str(wav_path),
            threshold_db=threshold_db,
            wav_path=wav_path,
            duration_s=max(duration_s, track_dur_ms / 1000.0),
            cancel_event=cancel_event,
            min_gap_s=min_gap_s,
            max_peaks_per_10m=max_peaks_per_10m,
            use_adaptive_zscore=True,
        )
        for p in res.get("peaks", []):
            p_copy = dict(p)
            p_copy["track_index"] = idx
            if len(track_wavs) > 1:
                p_copy["label"] = f"{p_copy['label']} [Track {idx + 1}]"
            all_peaks.append(p_copy)

        # Normalize track RMS to a voice-friendly target (0.08) capped to avoid boosting hiss
        target_rms = 0.08
        gain = min(20.0, target_rms / max(rms, _SILENCE_RMS_FLOOR))
        normed = np.tanh(y * gain * 1.2) / 1.2
        normalized_arrays.append(normed.astype(np.float32))

    # Merge peaks across tracks: deduplicate nearby peaks keeping stronger prominence/confidence
    all_peaks.sort(key=lambda p: (float(p.get("prominence", 0.0)), float(p.get("confidence", 0.0))), reverse=True)
    merge_window_ms = max(1000, min(2500, int(min_gap_s * 400)))
    deduped: list[dict] = []
    for p in all_peaks:
        ts = int(p["timestamp_ms"])
        if all(abs(ts - int(kept["timestamp_ms"])) >= merge_window_ms for kept in deduped):
            deduped.append(p)

    effective_dur_s = max(duration_s, max_duration_ms / 1000.0, 1.0)
    global_cap = max(2, int(math.ceil(max(1, int(max_peaks_per_10m)) * (effective_dur_s / 600.0))))
    if len(deduped) > global_cap:
        deduped = deduped[:global_cap]
    deduped.sort(key=lambda p: int(p["timestamp_ms"]))

    whisper_wav: Optional[Path] = None
    if normalized_arrays:
        if len(normalized_arrays) == 1 and mix_out_path is None:
            whisper_wav = track_wavs[active_tracks[0]]
        else:
            out_wav = mix_out_path or (track_wavs[0].parent / "whisper_mix.wav")
            max_len = max(len(arr) for arr in normalized_arrays)
            mix = np.zeros(max_len, dtype=np.float32)
            for arr in normalized_arrays:
                mix[:len(arr)] += arr
            max_val = float(np.max(np.abs(mix))) if len(mix) > 0 else 0.0
            if max_val > 0.95:
                mix = mix * (0.95 / max_val)
            _write_mono_pcm16(out_wav, mix, sample_rate=sample_rate)
            whisper_wav = out_wav

    return {
        "track_count": len(track_wavs),
        "active_tracks": active_tracks,
        "muted_tracks": muted_tracks,
        "track_wavs": [str(p) for p in track_wavs],
        "whisper_wav": str(whisper_wav) if whisper_wav else None,
        "peaks": deduped,
        "duration_ms": max_duration_ms,
        "all_muted": len(active_tracks) == 0,
    }


def extract_multitrack_audio_wavs(
    video_path: str,
    out_dir: Path | str,
    sample_rate: int = 16000,
    duration_s: float = 0.0,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    threshold_db: float = -17.0,
    min_gap_s: float = 5.0,
    max_peaks_per_10m: int = 20,
    max_tracks: int = 4,
) -> dict:
    """Probe all audio tracks (up to 4), analyze each non-silent track independently, and
    produce a loudness-normalized Whisper mix WAV."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    stream_count = probe_audio_stream_count(video_path)
    if stream_count <= 1:
        wav_0 = out_path / "track_0.wav"
        try:
            extract_audio_wav(
                video_path,
                wav_0,
                sample_rate=sample_rate,
                duration_s=duration_s,
                progress_cb=(lambda f, d: progress_cb(f * 0.7, d)) if progress_cb else None,
                cancel_event=cancel_event,
            )
        except InterruptedError:
            raise
        except Exception:
            return {
                "track_count": 0,
                "active_tracks": [],
                "muted_tracks": [],
                "track_wavs": [],
                "whisper_wav": None,
                "peaks": [],
                "duration_ms": int(duration_s * 1000),
                "all_muted": True,
            }

        res = analyze_multitrack_wavs(
            [wav_0],
            duration_s=duration_s,
            mix_out_path=None,
            threshold_db=threshold_db,
            min_gap_s=min_gap_s,
            max_peaks_per_10m=max_peaks_per_10m,
            cancel_event=cancel_event,
        )
        if progress_cb:
            progress_cb(1.0, f"Audio analysis complete ({len(res['peaks'])} peaks)")
        return res

    tracks_to_extract = min(stream_count, max(1, int(max_tracks)))
    extracted_wavs: list[Path] = []
    for idx in range(tracks_to_extract):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")
        dst = out_path / f"track_{idx}.wav"
        try:
            extract_audio_wav(
                video_path,
                dst,
                sample_rate=sample_rate,
                duration_s=duration_s,
                progress_cb=(
                    (lambda f, d, i=idx: progress_cb(
                        ((i + f) / float(tracks_to_extract)) * 0.7,
                        f"Extracting audio track {i + 1}/{tracks_to_extract}...",
                    ))
                    if progress_cb
                    else None
                ),
                cancel_event=cancel_event,
                audio_stream_idx=idx,
            )
            extracted_wavs.append(dst)
        except InterruptedError:
            raise
        except Exception:
            continue

    if not extracted_wavs:
        return {
            "track_count": 0,
            "active_tracks": [],
            "muted_tracks": [],
            "track_wavs": [],
            "whisper_wav": None,
            "peaks": [],
            "duration_ms": int(duration_s * 1000),
            "all_muted": True,
        }

    if progress_cb:
        progress_cb(0.75, f"Analyzing {len(extracted_wavs)} audio tracks independently...")

    res = analyze_multitrack_wavs(
        extracted_wavs,
        duration_s=duration_s,
        mix_out_path=out_path / "whisper_mix.wav",
        threshold_db=threshold_db,
        min_gap_s=min_gap_s,
        max_peaks_per_10m=max_peaks_per_10m,
        cancel_event=cancel_event,
    )
    if progress_cb:
        progress_cb(
            1.0,
            f"Multi-track audio complete ({len(res['active_tracks'])}/{len(extracted_wavs)} active tracks, {len(res['peaks'])} peaks)",
        )
    return res
