"""Stage-pipelined GPU inference gate and reference-counted VRAM/RAM lifecycle.

Allows CPU/NVDEC/NVENC stages (FFmpeg audio extraction, scene detection, clip rendering)
to run in parallel across multiple videos while serializing heavy GPU inference stages
(Whisper CUDA and Ollama Qwen3) so they never fight for VRAM or page to system RAM.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Callable, Iterator, Optional

_STATE_LOCK = threading.Lock()
_GPU_LOCK = threading.Lock()
_ACTIVE_JOBS = 0
_LAST_GPU_OWNER: Optional[str] = None  # "whisper" | "ollama" | None


def enter_detection_job() -> int:
    global _ACTIVE_JOBS
    with _STATE_LOCK:
        _ACTIVE_JOBS += 1
        return _ACTIVE_JOBS


def exit_detection_job(ollama_url: Optional[str] = None) -> int:
    """Decrement active job count; when 0, immediately release Whisper + Ollama memory."""
    global _ACTIVE_JOBS, _LAST_GPU_OWNER
    should_cleanup = False
    with _STATE_LOCK:
        _ACTIVE_JOBS = max(0, _ACTIVE_JOBS - 1)
        if _ACTIVE_JOBS == 0:
            should_cleanup = True
            _LAST_GPU_OWNER = None

    if should_cleanup:
        # Acquire GPU lock briefly so no residual inference is mid-flight
        with _GPU_LOCK:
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
    return _ACTIVE_JOBS


@contextmanager
def acquire_gpu_stage(
    owner: str,
    ollama_url: Optional[str] = None,
    cancel_event: Optional[threading.Event] = None,
    wait_cb: Optional[Callable[[str], None]] = None,
) -> Iterator[None]:
    """Acquire exclusive GPU inference access with cancellable waiting and automatic handoff.

    When handing off between 'whisper' and 'ollama', unloads the previous stage's model
    first so peak VRAM stays under ~6 GB (zero PCIe paging on 8-12 GB GPUs).
    """
    global _LAST_GPU_OWNER
    notified_wait = False
    while True:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")
        if _GPU_LOCK.acquire(timeout=0.25):
            break
        if not notified_wait and wait_cb:
            wait_cb(f"Waiting for GPU slot ({owner})...")
            notified_wait = True

    try:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")

        with _STATE_LOCK:
            prev = _LAST_GPU_OWNER

        # Evict the opposite model before loading this one so they never collide in VRAM
        if prev and prev != owner:
            if prev == "whisper":
                try:
                    from .whisper_detect import unload_whisper_model
                    unload_whisper_model()
                except Exception:
                    pass
            elif prev == "ollama" and ollama_url:
                try:
                    from .llm_scorer import unload_ollama_model
                    unload_ollama_model(ollama_url, None)
                except Exception:
                    pass

        with _STATE_LOCK:
            _LAST_GPU_OWNER = owner

        yield
    finally:
        _GPU_LOCK.release()
