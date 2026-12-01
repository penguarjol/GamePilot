"""Speech transcription via faster-whisper with GPU CUDA auto-setup and live progress."""
from __future__ import annotations

import asyncio
import re
import subprocess
import sys
import tempfile
import threading
import wave
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .audio import extract_audio_wav
from .cuda_runtime import ensure_cuda_runtime, is_cuda_ready

_WIN_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
_MAX_INITIAL_PROMPT_CHARS = 218
_GLOSSARY_SPLIT_RE = re.compile(r"[,;\n|]+")
_VOCAL_FILTER_CHAIN = "highpass=f=90,lowpass=f=7000"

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


def compute_smart_whisper_windows(
    raw_candidates: list[dict],
    duration_s: float,
    min_vod_duration_s: float = 600.0,
    pad_s: float = 25.0,
    merge_gap_s: float = 15.0,
    max_coverage_ratio: float = 0.75,
) -> Optional[list[tuple[float, float]]]:
    """Compute merged active (start_s, end_s) windows around audio/scene activity on long VODs.

    Returns None when full transcription should run instead (short videos <10m, no candidates,
    or when active windows already cover >=75% of the recording).
    """
    if duration_s < min_vod_duration_s or not raw_candidates:
        return None

    intervals: list[tuple[float, float]] = []
    for c in raw_candidates:
        ts_ms = c.get("timestamp_ms")
        if ts_ms is None:
            continue
        t = float(ts_ms) / 1000.0
        intervals.append((max(0.0, t - pad_s), min(duration_s, t + pad_s)))

    if not intervals:
        return None

    intervals.sort(key=lambda pair: pair[0])
    merged: list[tuple[float, float]] = [intervals[0]]
    for s, e in intervals[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e + merge_gap_s:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))

    covered_s = sum(e - s for s, e in merged)
    if covered_s <= 0.0 or (covered_s / duration_s) >= max_coverage_ratio:
        return None
    return merged


def _format_prompt_term(term: str, preserve_case: bool = False) -> str:
    clean = " ".join(term.strip().strip("\"'").split())
    if not clean:
        return ""
    if preserve_case or not clean.islower():
        return clean
    return clean[0].upper() + clean[1:]


def build_whisper_initial_prompt(
    game_skill: Optional[dict] = None,
    custom_glossary: Optional[str] = None,
) -> Optional[str]:
    """Build a concise (<220 chars) domain vocabulary prompt for Whisper decoding."""
    skill = game_skill if isinstance(game_skill, dict) else {}
    raw_game_name = str(skill.get("game_name") or "").strip()
    game_name = raw_game_name if raw_game_name else ""

    terms: list[str] = []
    seen: set[str] = set()

    def _add_term(raw: object, preserve_case: bool = False) -> None:
        formatted = _format_prompt_term(str(raw or ""), preserve_case=preserve_case)
        if not formatted:
            return
        key = formatted.lower()
        if key not in seen:
            seen.add(key)
            terms.append(formatted)

    # Prioritize user custom glossary terms first so they are never truncated out
    if custom_glossary and str(custom_glossary).strip():
        for part in _GLOSSARY_SPLIT_RE.split(str(custom_glossary)):
            _add_term(part, preserve_case=True)

    # Interleave top game skill keywords (kill -> hype -> fail) for balanced coverage
    buckets: list[list[object]] = []
    for key in ("kill_keywords", "hype_keywords", "fail_keywords"):
        raw_list = skill.get(key)
        if isinstance(raw_list, (list, tuple)) and raw_list:
            buckets.append(list(raw_list[:8]))
    max_bucket_len = max((len(b) for b in buckets), default=0)
    for idx in range(max_bucket_len):
        for b in buckets:
            if idx < len(b):
                _add_term(b[idx], preserve_case=False)

    if not game_name and not terms:
        return None

    if game_name and not terms:
        prompt = f"Gaming voice comms for {game_name}."
        return prompt[:_MAX_INITIAL_PROMPT_CHARS]

    prefix = f"Gaming voice comms for {game_name}: " if game_name else "Gaming voice comms: "
    budget = _MAX_INITIAL_PROMPT_CHARS - len(prefix) - 1  # reserve trailing "."
    if budget <= 0:
        return f"Gaming voice comms for {game_name}."[:_MAX_INITIAL_PROMPT_CHARS]

    chosen: list[str] = []
    used_len = 0
    for term in terms:
        sep = 2 if chosen else 0
        if used_len + sep + len(term) > budget:
            continue
        chosen.append(term)
        used_len += sep + len(term)
        if len(chosen) >= 18:
            break

    if not chosen:
        return f"Gaming voice comms for {game_name}."[:_MAX_INITIAL_PROMPT_CHARS] if game_name else None

    return f"{prefix}{', '.join(chosen)}."


def _resolve_ffmpeg_bin() -> str:
    try:
        from processing.clip import _ffmpeg_bin
        return _ffmpeg_bin()
    except Exception:
        return "ffmpeg"


def _extract_vocal_wav(
    video_path: str,
    wav_path: Path,
    sample_rate: int = 16000,
    duration_s: float = 0.0,
    cancel_event: Optional[threading.Event] = None,
) -> Path:
    """Extract a mono 16kHz PCM16 WAV with vocal band-pass cleanup (90-7000 Hz)."""
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Cancelled by user")

    cmd = [
        _resolve_ffmpeg_bin(), "-nostdin", "-y",
        "-i", video_path,
        "-vn",
        "-af", _VOCAL_FILTER_CHAIN,
        "-acodec", "pcm_s16le", "-ar", str(sample_rate), "-ac", "1",
        str(wav_path),
    ]
    try:
        res = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=max(60, int(duration_s * 0.5) + 60),
            creationflags=_WIN_NO_WINDOW,
        )
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")
        if res.returncode == 0 and wav_path.exists() and wav_path.stat().st_size > 44:
            return wav_path
    except InterruptedError:
        raise
    except Exception:
        pass

    return extract_audio_wav(
        video_path,
        wav_path,
        sample_rate=sample_rate,
        duration_s=duration_s,
        cancel_event=cancel_event,
    )


async def transcribe_video(
    video_path: str,
    language: Optional[str] = None,
    word_timestamps: bool = True,
    wav_path: Optional[Path] = None,
    duration_s: float = 0.0,
    progress_cb: Optional[Callable[[float, str, int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    ollama_url: Optional[str] = None,
    active_windows_s: Optional[list[tuple[float, float]]] = None,
    initial_prompt: Optional[str] = None,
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
        active_windows_s,
        initial_prompt,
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
    active_windows_s: Optional[list[tuple[float, float]]] = None,
    initial_prompt: Optional[str] = None,
) -> tuple[list[str], list[dict], list[dict], str]:
    """Transcribe audio in <=3-minute chunks (or active smart-whisper windows) with <2s cancel."""
    sample_rate = 16000
    chunk_secs = 180
    chunk_samples = chunk_secs * sample_rate
    total_samples = len(audio)
    effective_total_s = total_duration_s if total_duration_s > 0 else (total_samples / float(sample_rate))

    # Build slice plan: either candidate-guided Smart Whisper windows or full-file 180s chunks
    slices: list[tuple[int, int]] = []
    smart_mode = bool(active_windows_s)
    if active_windows_s:
        for win_s, win_e in active_windows_s:
            s_idx = max(0, min(total_samples, int(round(win_s * sample_rate))))
            e_idx = max(s_idx, min(total_samples, int(round(win_e * sample_rate))))
            cur = s_idx
            while cur < e_idx:
                nxt = min(e_idx, cur + chunk_samples)
                if nxt > cur:
                    slices.append((cur, nxt))
                cur = nxt
    else:
        cur = 0
        while cur < total_samples:
            nxt = min(total_samples, cur + chunk_samples)
            slices.append((cur, nxt))
            cur = nxt

    total_work_samples = max(1, sum(e - s for s, e in slices))
    done_work_samples = 0

    full_text_parts: list[str] = []
    segments_out: list[dict] = []
    words_out: list[dict] = []
    reaction_count = 0
    detected_lang = language or "en"

    clean_prompt = str(initial_prompt).strip() if initial_prompt else ""
    transcribe_kwargs: dict = {
        "language": language,
        "beam_size": 3,
        "temperature": [0.0, 0.2],
        "condition_on_previous_text": False,
        "word_timestamps": word_timestamps,
        "vad_filter": True,
        "vad_parameters": {
            "min_silence_duration_ms": 350,
            "speech_pad_ms": 250,
        },
    }
    if clean_prompt:
        transcribe_kwargs["initial_prompt"] = clean_prompt

    mode_prefix = "Smart Whisper" if smart_mode else "Transcribing speech"
    if progress_cb:
        if smart_mode:
            covered_s = total_work_samples / float(sample_rate)
            progress_cb(
                0.20,
                f"{mode_prefix} ({device_label}): {len(slices)} active windows ({_fmt_time(covered_s)} of {_fmt_time(effective_total_s)})",
                0,
                device_label,
            )
        else:
            progress_cb(
                0.20,
                f"{mode_prefix} ({device_label}): 00:00 / {_fmt_time(effective_total_s)}",
                0,
                device_label,
            )

    for slice_idx, (offset_sample, end_sample) in enumerate(slices):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")

        chunk_audio = audio[offset_sample:end_sample]
        offset_s = offset_sample / float(sample_rate)

        segments_iter, info = model.transcribe(
            chunk_audio,
            **transcribe_kwargs,
        )
        if slice_idx == 0 and getattr(info, "language", None):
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
                seg_samples_in_chunk = max(0.0, float(segment.end) * sample_rate)
                seg_frac = min(0.99, (done_work_samples + seg_samples_in_chunk) / float(total_work_samples))
                detail = (
                    f"{mode_prefix} ({device_label}): window {slice_idx + 1}/{len(slices)} ({_fmt_time(seg_end)} / {_fmt_time(effective_total_s)})"
                    if smart_mode
                    else f"{mode_prefix} ({device_label}): {_fmt_time(seg_end)} / {_fmt_time(effective_total_s)}"
                )
                progress_cb(0.20 + seg_frac * 0.80, detail, reaction_count, device_label)

        done_work_samples += (end_sample - offset_sample)
        chunk_end_s = end_sample / float(sample_rate)
        if progress_cb and effective_total_s > 0:
            chunk_frac = min(0.99, done_work_samples / float(total_work_samples))
            detail = (
                f"{mode_prefix} ({device_label}): window {slice_idx + 1}/{len(slices)} ({_fmt_time(chunk_end_s)} / {_fmt_time(effective_total_s)})"
                if smart_mode
                else f"{mode_prefix} ({device_label}): {_fmt_time(chunk_end_s)} / {_fmt_time(effective_total_s)}"
            )
            progress_cb(0.20 + chunk_frac * 0.80, detail, reaction_count, device_label)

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
    active_windows_s: Optional[list[tuple[float, float]]] = None,
    initial_prompt: Optional[str] = None,
) -> dict:
    from .gpu_gate import acquire_gpu_stage

    owned_wav = False
    target_wav = wav_path
    if target_wav is None or not target_wav.exists():
        target_wav = Path(tempfile.mktemp(suffix=".wav"))
        owned_wav = True

    try:
        if owned_wav:
            _extract_vocal_wav(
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
                    model,
                    device_label,
                    audio,
                    total_duration_s,
                    language,
                    word_timestamps,
                    progress_cb,
                    cancel_event,
                    active_windows_s,
                    initial_prompt=initial_prompt,
                )
            except RuntimeError as exc:
                err_lower = str(exc).lower()
                if any(tok in err_lower for tok in ("cublas", "cudnn", "cuda", "out of memory")):
                    model, device_label = _get_model(force_cpu=True, progress_cb=progress_cb, cancel_event=cancel_event)
                    full_text_parts, segments_out, words_out, lang = _run_segments(
                        model,
                        device_label,
                        audio,
                        total_duration_s,
                        language,
                        word_timestamps,
                        progress_cb,
                        cancel_event,
                        active_windows_s,
                        initial_prompt=initial_prompt,
                    )
                else:
                    raise

        return {
            "text": " ".join(full_text_parts),
            "segments": segments_out,
            "words": words_out,
            "language": lang,
            "device": device_label,
            "smart_whisper_used": bool(active_windows_s),
        }
    finally:
        if owned_wav:
            target_wav.unlink(missing_ok=True)
