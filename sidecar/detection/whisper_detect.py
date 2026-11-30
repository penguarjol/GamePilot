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

    model_id = "large-v3-turbo"
    if cuda_ok:
        if progress_cb:
            progress_cb(0.16, f"Loading Whisper {model_id} on NVIDIA GPU (CUDA float16)...", 0, "GPU CUDA")
        try:
            _WHISPER_MODEL = WhisperModel(model_id, device="cuda", compute_type="float16")
            _WHISPER_DEVICE = "GPU CUDA"
            return _WHISPER_MODEL, _WHISPER_DEVICE
        except Exception:
            try:
                _WHISPER_MODEL = WhisperModel("large-v3", device="cuda", compute_type="float16")
                _WHISPER_DEVICE = "GPU CUDA"
                return _WHISPER_MODEL, _WHISPER_DEVICE
            except Exception:
                pass

    if progress_cb:
        progress_cb(0.16, f"Loading Whisper {model_id} on CPU (int8)...", 0, "CPU")
    try:
        _WHISPER_MODEL = WhisperModel(model_id, device="cpu", compute_type="int8")
    except Exception:
        _WHISPER_MODEL = WhisperModel("small", device="cpu", compute_type="int8")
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
    ollama_url: Optional[str] = None,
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
        ollama_url,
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
    """Transcribe audio in 3-minute chunks for low peak RAM, smooth progress, and <2s cancel."""
    sample_rate = 16000
    chunk_secs = 180
    chunk_samples = chunk_secs * sample_rate
    total_samples = len(audio)
    effective_total_s = total_duration_s if total_duration_s > 0 else (total_samples / float(sample_rate))

    full_text_parts: list[str] = []
    segments_out: list[dict] = []
    words_out: list[dict] = []
    reaction_count = 0
    detected_lang = language or "en"

    if progress_cb:
        progress_cb(
            0.20,
            f"Transcribing speech ({device_label}): 00:00 / {_fmt_time(effective_total_s)}",
            0,
            device_label,
        )

    offset_sample = 0
    while offset_sample < total_samples:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")

        end_sample = min(total_samples, offset_sample + chunk_samples)
        chunk_audio = audio[offset_sample:end_sample]
        offset_s = offset_sample / float(sample_rate)

        segments_iter, info = model.transcribe(
            chunk_audio,
            language=language,
            beam_size=1,
            condition_on_previous_text=False,
            word_timestamps=word_timestamps,
            vad_filter=True,
        )
        if offset_sample == 0 and getattr(info, "language", None):
            detected_lang = info.language

        for segment in segments_iter:
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Cancelled by user")

            seg_start = float(segment.start) + offset_s
            seg_end = float(segment.end) + offset_s
            text = segment.text.strip()
            if not text:
                continue
            full_text_parts.append(text)
            segments_out.append({
                "start": seg_start,
                "end": seg_end,
                "text": text,
            })

            text_lower = text.lower()
            seg_has_strong_phrase = any(p in text_lower for p in STRONG_REACTION_PHRASES if " " in p)
            if seg_has_strong_phrase:
                matched_phrase = next(p for p in STRONG_REACTION_PHRASES if " " in p and p in text_lower)
                reaction_count += 1
                words_out.append({
                    "word": matched_phrase,
                    "start": seg_start,
                    "end": seg_end,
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
                        "start": float(w.start) + offset_s,
                        "end": float(w.end) + offset_s,
                        "probability": prob if is_strong else round(min(prob, 0.55), 3),
                        "is_reaction": is_reaction,
                        "strong_reaction": is_strong,
                    })

            if progress_cb and effective_total_s > 0:
                seg_frac = min(0.99, seg_end / effective_total_s)
                progress_cb(
                    0.20 + seg_frac * 0.80,
                    f"Transcribing speech ({device_label}): {_fmt_time(seg_end)} / {_fmt_time(effective_total_s)}",
                    reaction_count,
                    device_label,
                )

        # Update progress even on silent chunks where VAD filtered everything
        chunk_end_s = end_sample / float(sample_rate)
        if progress_cb and effective_total_s > 0:
            chunk_frac = min(0.99, chunk_end_s / effective_total_s)
            progress_cb(
                0.20 + chunk_frac * 0.80,
                f"Transcribing speech ({device_label}): {_fmt_time(chunk_end_s)} / {_fmt_time(effective_total_s)}",
                reaction_count,
                device_label,
            )
        offset_sample = end_sample

    if progress_cb:
        progress_cb(1.0, f"Transcription complete ({device_label})", reaction_count, device_label)

    return full_text_parts, segments_out, words_out, detected_lang


def _transcribe_sync(
    video_path: str,
    language: Optional[str],
    word_timestamps: bool,
    wav_path: Optional[Path] = None,
    duration_s: float = 0.0,
    progress_cb: Optional[Callable[[float, str, int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    ollama_url: Optional[str] = None,
) -> dict:
    from .gpu_gate import acquire_gpu_stage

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

        wait_cb = (lambda msg: progress_cb(0.02, msg, 0, "GPU CUDA")) if progress_cb else None
        with acquire_gpu_stage("whisper", ollama_url=ollama_url, cancel_event=cancel_event, wait_cb=wait_cb):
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
