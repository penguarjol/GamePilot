"""Speech transcription via faster-whisper with GPU CUDA auto-setup and live progress."""
from __future__ import annotations

import asyncio
import tempfile
import threading
import wave
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .audio import extract_audio_wav
from .cuda_runtime import ensure_cuda_runtime, is_cuda_ready

STRONG_REACTION_PHRASES = {
    "oh my god", "holy shit", "holy", "insane", "no way", "lets go", "let's go",
    "clutch", "ace", "penta", "pentakill", "quadra", "triple", "outplayed",
    "sheesh", "clip that", "clip it", "huge", "massive", "win",
}

SUPPORT_REACTION_WORDS = {
    "clip", "what", "dude", "bro", "nice", "kill", "snipe", "god", "fuck",
}

REACTION_WORDS = STRONG_REACTION_PHRASES | SUPPORT_REACTION_WORDS

_WHISPER_MODEL = None
_WHISPER_DEVICE = "cpu"
_WHISPER_LOCK = threading.Lock()


def unload_whisper_model() -> bool:
    """Release cached Whisper model, run Python GC, and trim Windows process working set."""
    import gc
    import sys

    global _WHISPER_MODEL, _WHISPER_DEVICE
    released = False
    with _WHISPER_LOCK:
        if _WHISPER_MODEL is not None:
            _WHISPER_MODEL = None
            _WHISPER_DEVICE = "cpu"
            released = True
    gc.collect()
    try:
        import torch  # type: ignore
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            ctypes.windll.kernel32.SetProcessWorkingSetSize(handle, -1, -1)
        except Exception:
            pass
    return released


def _fmt_time(seconds: float) -> str:
    secs = max(0, int(seconds))
    mins, rem = divmod(secs, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs:d}:{mins:02d}:{rem:02d}"
    return f"{mins:02d}:{rem:02d}"


def _cuda_runtime_available() -> bool:
    """Return True if CUDA device and required cuBLAS runtime DLL are loadable."""
    return is_cuda_ready()


def _get_model(
    force_cpu: bool = False,
    progress_cb: Optional[Callable[[float, str, int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
):
    """Lazily initialize and cache the WhisperModel instance."""
    global _WHISPER_MODEL, _WHISPER_DEVICE
    if _WHISPER_MODEL is not None and not force_cpu:
        return _WHISPER_MODEL, _WHISPER_DEVICE

    from faster_whisper import WhisperModel

    cuda_ok = False
    if not force_cpu:
        cuda_ok = ensure_cuda_runtime(
            progress_cb=(
                (lambda f, d: progress_cb(f * 0.15, d, 0, "GPU CUDA"))
                if progress_cb
                else None
            ),
            cancel_event=cancel_event,
        )

    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Cancelled by user")

    if cuda_ok:
        if progress_cb:
            progress_cb(0.16, "Loading Whisper large-v3 on NVIDIA GPU (CUDA float16)...", 0, "GPU CUDA")
        try:
            _WHISPER_MODEL = WhisperModel("large-v3", device="cuda", compute_type="float16")
            _WHISPER_DEVICE = "GPU CUDA"
            return _WHISPER_MODEL, _WHISPER_DEVICE
        except Exception:
            pass

    if progress_cb:
        progress_cb(0.16, "Loading Whisper large-v3 on CPU (int8)...", 0, "CPU")
    _WHISPER_MODEL = WhisperModel("large-v3", device="cpu", compute_type="int8")
    _WHISPER_DEVICE = "CPU"
    return _WHISPER_MODEL, _WHISPER_DEVICE


def _load_pcm16_wav_mono(wav_path: Path) -> np.ndarray:
    """Decode a mono 16-bit PCM WAV file into a float32 array in [-1.0, 1.0]."""
    with wave.open(str(wav_path), "rb") as wf:
        if wf.getsampwidth() != 2:
            raise ValueError(f"Expected 16-bit PCM WAV, got {wf.getsampwidth() * 8}-bit")
        if wf.getnchannels() != 1:
            raise ValueError(f"Expected mono WAV, got {wf.getnchannels()} channels")
        raw = wf.readframes(wf.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


async def transcribe_video(
    video_path: str,
    language: Optional[str] = None,
    word_timestamps: bool = True,
    wav_path: Optional[Path] = None,
    duration_s: float = 0.0,
    progress_cb: Optional[Callable[[float, str, int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict:
    """Transcribe video audio using faster-whisper, returning word-level timestamps."""
    return await asyncio.to_thread(
        _transcribe_sync,
        video_path,
        language,
        word_timestamps,
        wav_path,
        duration_s,
        progress_cb,
        cancel_event,
    )


def _run_segments(
    model,
    device_label: str,
    audio: np.ndarray,
    total_duration_s: float,
    language: Optional[str],
    word_timestamps: bool,
    progress_cb: Optional[Callable[[float, str, int, str], None]],
    cancel_event: Optional[threading.Event],
) -> tuple[list[str], list[dict], list[dict], str]:
    segments_iter, info = model.transcribe(
        audio,
        language=language,
        word_timestamps=word_timestamps,
        vad_filter=True,
    )

    full_text_parts: list[str] = []
    segments_out: list[dict] = []
    words_out: list[dict] = []
    reaction_count = 0

    if progress_cb:
        progress_cb(
            0.20,
            f"Transcribing speech ({device_label}): 00:00 / {_fmt_time(total_duration_s)}",
            0,
            device_label,
        )

    for segment in segments_iter:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")

        text = segment.text.strip()
        full_text_parts.append(text)
        segments_out.append({
            "start": segment.start,
            "end": segment.end,
            "text": text,
        })

        text_lower = text.lower()
        seg_has_strong_phrase = any(p in text_lower for p in STRONG_REACTION_PHRASES if " " in p)
        if seg_has_strong_phrase:
            matched_phrase = next(p for p in STRONG_REACTION_PHRASES if " " in p and p in text_lower)
            reaction_count += 1
            words_out.append({
                "word": matched_phrase,
                "start": segment.start,
                "end": segment.end,
                "probability": 0.88,
                "is_reaction": True,
                "strong_reaction": True,
            })

        if segment.words:
            for w in segment.words:
                raw_word = w.word.strip()
                clean_word = raw_word.strip(".,!?;:\"'()[]").lower()
                prob = round(float(w.probability), 3)
                is_strong = prob >= 0.50 and clean_word in STRONG_REACTION_PHRASES
                is_support = prob >= 0.60 and clean_word in SUPPORT_REACTION_WORDS
                is_reaction = is_strong or is_support
                if is_reaction:
                    reaction_count += 1
                words_out.append({
                    "word": raw_word,
                    "start": w.start,
                    "end": w.end,
                    "probability": prob if is_strong else round(min(prob, 0.55), 3),
                    "is_reaction": is_reaction,
                    "strong_reaction": is_strong,
                })

        if progress_cb and total_duration_s > 0:
            seg_frac = min(0.99, float(segment.end) / total_duration_s)
            progress_cb(
                0.20 + seg_frac * 0.80,
                f"Transcribing speech ({device_label}): {_fmt_time(segment.end)} / {_fmt_time(total_duration_s)}",
                reaction_count,
                device_label,
            )

    if progress_cb:
        progress_cb(1.0, f"Transcription complete ({device_label})", reaction_count, device_label)

    return full_text_parts, segments_out, words_out, info.language


def _transcribe_sync(
    video_path: str,
    language: Optional[str],
    word_timestamps: bool,
    wav_path: Optional[Path] = None,
    duration_s: float = 0.0,
    progress_cb: Optional[Callable[[float, str, int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict:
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
                cancel_event=cancel_event,
            )

        audio = _load_pcm16_wav_mono(target_wav)
        total_duration_s = duration_s if duration_s > 0 else (len(audio) / 16000.0)
        model, device_label = _get_model(progress_cb=progress_cb, cancel_event=cancel_event)

        try:
            full_text_parts, segments_out, words_out, lang = _run_segments(
                model, device_label, audio, total_duration_s, language, word_timestamps, progress_cb, cancel_event
            )
        except RuntimeError as exc:
            err_lower = str(exc).lower()
            if any(tok in err_lower for tok in ("cublas", "cudnn", "cuda", "out of memory")):
                model, device_label = _get_model(force_cpu=True, progress_cb=progress_cb, cancel_event=cancel_event)
                full_text_parts, segments_out, words_out, lang = _run_segments(
                    model, device_label, audio, total_duration_s, language, word_timestamps, progress_cb, cancel_event
                )
            else:
                raise

        return {
            "text": " ".join(full_text_parts),
            "segments": segments_out,
            "words": words_out,
            "language": lang,
            "device": device_label,
        }
    finally:
        if owned_wav:
            target_wav.unlink(missing_ok=True)
