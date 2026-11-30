"""Speech transcription via faster-whisper with word-level timestamps."""

import sys
import wave
from pathlib import Path
from typing import Optional

import numpy as np

REACTION_WORDS = {
    "clip", "oh my god", "insane", "no way", "what", "holy", "lets go",
    "let's go", "dude", "bro", "nice", "clutch", "ace", "kill", "snipe",
}

_WHISPER_MODEL = None


def _cuda_runtime_available() -> bool:
    """Return True if CUDA device and required cuBLAS runtime DLL are loadable."""
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() <= 0:
            return False
    except Exception:
        return False

    if sys.platform == "win32":
        import ctypes
        for dll in ("cublas64_12.dll", "cublasLt64_12.dll"):
            try:
                ctypes.WinDLL(dll)
            except OSError:
                return False
    return True


def _get_model(force_cpu: bool = False):
    """Lazily initialize and cache the WhisperModel instance."""
    global _WHISPER_MODEL
    if _WHISPER_MODEL is None or force_cpu:
        from faster_whisper import WhisperModel
        if not force_cpu and _cuda_runtime_available():
            _WHISPER_MODEL = WhisperModel("large-v3", device="auto", compute_type="auto")
        else:
            _WHISPER_MODEL = WhisperModel("large-v3", device="cpu", compute_type="int8")
    return _WHISPER_MODEL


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
) -> dict:
    """Transcribe video audio using faster-whisper, returning word-level timestamps."""
    import asyncio
    return await asyncio.to_thread(
        _transcribe_sync, video_path, language, word_timestamps
    )


def _transcribe_sync(
    video_path: str,
    language: Optional[str],
    word_timestamps: bool,
) -> dict:
    import subprocess
    import tempfile

    wav_path = Path(tempfile.mktemp(suffix=".wav"))
    try:
        subprocess.run(
            [
                "ffmpeg", "-i", video_path,
                "-vn", "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1",
                str(wav_path), "-y",
            ],
            capture_output=True,
            check=True,
        )

        audio = _load_pcm16_wav_mono(wav_path)
        model = _get_model()

        try:
            segments_iter, info = model.transcribe(
                audio,
                language=language,
                word_timestamps=word_timestamps,
                vad_filter=True,
            )
            segments_list = list(segments_iter)
        except RuntimeError as exc:
            err_lower = str(exc).lower()
            if any(tok in err_lower for tok in ("cublas", "cudnn", "cuda")):
                model = _get_model(force_cpu=True)
                segments_iter, info = model.transcribe(
                    audio,
                    language=language,
                    word_timestamps=word_timestamps,
                    vad_filter=True,
                )
                segments_list = list(segments_iter)
            else:
                raise

        full_text_parts: list[str] = []
        segments_out: list[dict] = []
        words_out: list[dict] = []

        for segment in segments_list:
            full_text_parts.append(segment.text.strip())
            seg_data = {
                "start": segment.start,
                "end": segment.end,
                "text": segment.text.strip(),
            }
            segments_out.append(seg_data)

            if segment.words:
                for w in segment.words:
                    word_lower = w.word.strip().lower()
                    is_reaction = any(r in word_lower for r in REACTION_WORDS)
                    words_out.append({
                        "word": w.word.strip(),
                        "start": w.start,
                        "end": w.end,
                        "probability": round(w.probability, 3),
                        "is_reaction": is_reaction,
                    })

        return {
            "text": " ".join(full_text_parts),
            "segments": segments_out,
            "words": words_out,
            "language": info.language,
        }
    finally:
        wav_path.unlink(missing_ok=True)
