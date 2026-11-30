"""Audio extraction and peak detection."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
import wave
from pathlib import Path
from typing import Callable, Optional

import numpy as np

_WIN_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def _fmt_time(seconds: float) -> str:
    secs = max(0, int(seconds))
    mins, rem = divmod(secs, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs:d}:{mins:02d}:{rem:02d}"
    return f"{mins:02d}:{rem:02d}"


def extract_audio_wav(
    video_path: str,
    wav_path: Path,
    sample_rate: int = 16000,
    duration_s: float = 0.0,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Path:
    """Extract a mono 16-bit PCM WAV track via FFmpeg with live progress and cancellation."""
    cmd = [
        "ffmpeg", "-nostdin", "-y",
        "-i", video_path,
        "-vn", "-acodec", "pcm_s16le", "-ar", str(sample_rate), "-ac", "1",
        "-progress", "pipe:1", "-nostats",
        str(wav_path),
    ]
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


def detect_audio_peaks(
    video_path: str,
    threshold_db: float = -17.0,
    wav_path: Optional[Path] = None,
    duration_s: float = 0.0,
    progress_cb: Optional[Callable[[float, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict:
    """Detect audio peaks (loud moments) in a video file."""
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
            return {"peaks": [], "duration_ms": 0}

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
        if ref <= 1e-10:
            return {"peaks": [], "duration_ms": duration_ms}

        rms_db = 20.0 * np.log10(np.maximum(rms, 1e-10) / ref)
        times = np.arange(len(rms_db), dtype=np.float64) * (hop_length / float(sr))

        median_db = float(np.median(rms_db))
        peak_threshold = max(threshold_db, median_db + 12.0)

        peaks = []
        min_gap_s = 3.0
        last_peak_time = -min_gap_s
        db_span = max(4.0, abs(peak_threshold))

        for t, db_val in zip(times, rms_db):
            if db_val > peak_threshold and (t - last_peak_time) >= min_gap_s:
                rel_strength = (float(db_val) - peak_threshold) / db_span
                conf = float(min(1.0, max(0.55, 0.55 + rel_strength * 0.45)))
                peaks.append({
                    "timestamp_ms": int(t * 1000),
                    "type": "audio_peak",
                    "label": f"Audio peak ({db_val:.1f} dB)",
                    "confidence": round(conf, 3),
                    "signal": "audio",
                })
                last_peak_time = float(t)

        if progress_cb:
            progress_cb(1.0, f"Audio analysis complete ({len(peaks)} peaks)")

        return {"peaks": peaks, "duration_ms": duration_ms}
    finally:
        if owned_wav:
            target_wav.unlink(missing_ok=True)
