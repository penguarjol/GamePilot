"""Stage-pipelined, wave-batched GPU inference gate and reference-counted VRAM/RAM lifecycle.

Allows CPU/NVDEC/NVENC stages (FFmpeg audio extraction, scene detection, clip rendering)
to run in parallel across multiple videos while serializing heavy GPU inference stages
(Whisper CUDA and Ollama Qwen3) with sticky-owner wave scheduling:

- If Whisper is hot in VRAM and another video is waiting for Whisper, Whisper drains
  all waiting videos before evicting Whisper and loading Ollama (and vice versa).
- Eliminates Whisper <-> Ollama model ping-pong across multi-video batches.
- Peak VRAM stays under ~6 GB (zero PCIe paging on 8-12 GB GPUs).
- When active jobs reach 0, both Whisper and Ollama are unloaded back to 0 MB idle.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Callable, Iterator, Optional

_COND = threading.Condition()
_ACTIVE_JOBS = 0
_GPU_BUSY = False
_ENCODE_BUSY = False
_LAST_GPU_OWNER: Optional[str] = None  # "whisper" | "ollama" | None
_CONSECUTIVE_GRANTS = 0
_MAX_CONSECUTIVE_WAVE = 8
_WAITERS: dict[str, int] = {"whisper": 0, "ollama": 0}


def enter_detection_job() -> int:
    global _ACTIVE_JOBS
    with _COND:
        _ACTIVE_JOBS += 1
        return _ACTIVE_JOBS


def exit_detection_job(ollama_url: Optional[str] = None) -> int:
    """Decrement active job count; when 0, wait for GPU idle and release Whisper + Ollama."""
    global _ACTIVE_JOBS, _LAST_GPU_OWNER, _CONSECUTIVE_GRANTS
    should_cleanup = False
    with _COND:
        _ACTIVE_JOBS = max(0, _ACTIVE_JOBS - 1)
        if _ACTIVE_JOBS == 0:
            while _GPU_BUSY or _ENCODE_BUSY:
                _COND.wait(timeout=0.25)
            # Re-check after waiting in case a new job entered while GPU was busy
            if _ACTIVE_JOBS == 0:
                should_cleanup = True
                _LAST_GPU_OWNER = None
                _CONSECUTIVE_GRANTS = 0
        remaining = _ACTIVE_JOBS

    if should_cleanup:
        try:
            from .whisper_detect import unload_whisper_model
            unload_whisper_model()
        except Exception:
            pass
        if ollama_url:
            try:
                from .llm_scorer import unload_ollama_model
                unload_ollama_model(ollama_url, None)
            except Exception:
                pass
    return remaining


def _can_acquire_locked(owner: str) -> bool:
    if _GPU_BUSY or _ENCODE_BUSY:
        return False
    if _LAST_GPU_OWNER is None or _LAST_GPU_OWNER == owner:
        return True
    # Sticky-owner wave: let all already-waiting jobs for the hot model run first
    # (up to _MAX_CONSECUTIVE_WAVE to prevent starvation).
    if _WAITERS.get(_LAST_GPU_OWNER, 0) > 0 and _CONSECUTIVE_GRANTS < _MAX_CONSECUTIVE_WAVE:
        return False
    return True


@contextmanager
def acquire_gpu_stage(
    owner: str,
    ollama_url: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
    wait_cb: Optional[Callable[[str], None]] = None,
) -> Iterator[None]:
    """Acquire exclusive GPU inference access with wave batching, cancellable wait, and handoff."""
    global _GPU_BUSY, _LAST_GPU_OWNER, _CONSECUTIVE_GRANTS

    notified_wait = False
    prev_owner: Optional[str] = None

    with _COND:
        _WAITERS[owner] = _WAITERS.get(owner, 0) + 1
        try:
            while True:
                if cancel_event and cancel_event.is_set():
                    raise InterruptedError("Cancelled by user")
                if _can_acquire_locked(owner):
                    _GPU_BUSY = True
                    prev_owner = _LAST_GPU_OWNER
                    if prev_owner == owner:
                        _CONSECUTIVE_GRANTS += 1
                    else:
                        _CONSECUTIVE_GRANTS = 1
                    _LAST_GPU_OWNER = owner
                    break
                if not notified_wait and wait_cb:
                    wait_cb(f"Waiting for GPU slot ({owner})...")
                    notified_wait = True
                _COND.wait(timeout=0.25)
        finally:
            _WAITERS[owner] = max(0, _WAITERS.get(owner, 1) - 1)

    try:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")

        # Evict the opposite model before loading this one so they never collide in VRAM
        if prev_owner and prev_owner != owner:
            if prev_owner == "whisper":
                try:
                    from .whisper_detect import unload_whisper_model
                    unload_whisper_model()
                except Exception:
                    pass
            elif prev_owner == "ollama" and ollama_url:
                try:
                    from .llm_scorer import unload_ollama_model
                    unload_ollama_model(ollama_url, None)
                except Exception:
                    pass

        yield
    finally:
        with _COND:
            _GPU_BUSY = False
            _COND.notify_all()


@contextmanager
def acquire_encode_slot(
    cancel_event: Optional[threading.Event] = None,
    wait_cb: Optional[Callable[[str], None]] = None,
) -> Iterator[None]:
    """Ensure at most 1 concurrent FFmpeg NVENC render runs globally and never collides
    with active Whisper/Ollama GPU inference VRAM."""
    global _ENCODE_BUSY

    notified_wait = False
    with _COND:
        while True:
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Cancelled by user")
            if not _GPU_BUSY and not _ENCODE_BUSY:
                _ENCODE_BUSY = True
                break
            if not notified_wait and wait_cb:
                wait_cb("Waiting for GPU encode slot...")
                notified_wait = True
            _COND.wait(timeout=0.25)

    try:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")
        yield
    finally:
        with _COND:
            _ENCODE_BUSY = False
            _COND.notify_all()
