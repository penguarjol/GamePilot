"""GPU-accelerated scene change detection via FFmpeg with live progress."""
from __future__ import annotations

import re
import subprocess
import sys
import threading
from typing import Callable, Optional

from .cuda_runtime import has_nvidia_gpu

_WIN_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
_PTS_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")


def _fmt_time(seconds: float) -> str:
    secs = max(0, int(seconds))
    mins, rem = divmod(secs, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs:d}:{mins:02d}:{rem:02d}"
    return f"{mins:02d}:{rem:02d}"


def _candidate_hwaccels() -> list[tuple[Optional[str], str]]:
    backends: list[tuple[Optional[str], str]] = []
    if has_nvidia_gpu():
        backends.append(("cuda", "GPU NVDEC"))
    if sys.platform == "win32":
        backends.append(("d3d11va", "GPU D3D11VA"))
    backends.append((None, "CPU"))
    return backends


def _run_ffmpeg_scene_scan(
    video_path: str,
    scene_thresh: float,
    hwaccel: Optional[str],
    backend_label: str,
    duration_s: float,
    progress_cb: Optional[Callable[[float, str, int, str], None]],
    cancel_event: Optional[threading.Event],
) -> list[dict]:
    cmd = ["ffmpeg", "-nostdin", "-hide_banner"]
    if hwaccel:
        cmd.extend(["-hwaccel", hwaccel])
    cmd.extend([
        "-i", video_path,
        "-an",
        "-vf", f"fps=2,scale=320:-1,select='gt(scene,{scene_thresh:.3f})',showinfo",
        "-f", "null", "-",
        "-progress", "pipe:1",
        "-nostats",
    ])

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=_WIN_NO_WINDOW,
    )

    scenes: list[dict] = []
    scenes_lock = threading.Lock()
    stderr_tail: list[str] = []

    def _read_stderr():
        assert proc.stderr is not None
        skip_intro_s = 12.0 if duration_s > 60.0 else 0.0
        for line in proc.stderr:
            m = _PTS_RE.search(line)
            if m:
                pts_s = float(m.group(1))
                if pts_s < skip_intro_s:
                    continue
                with scenes_lock:
                    scenes.append({
                        "timestamp_ms": int(pts_s * 1000),
                        "type": "scene_change",
                        "label": f"Scene change at {_fmt_time(pts_s)}",
                        "confidence": 0.55,
                        "signal": "scene",
                    })
            else:
                if len(stderr_tail) > 30:
                    stderr_tail.pop(0)
                stderr_tail.append(line.strip())

    err_thread = threading.Thread(target=_read_stderr, daemon=True)
    err_thread.start()

    try:
        assert proc.stdout is not None
        last_reported_s = -1.0
        for line in proc.stdout:
            if cancel_event and cancel_event.is_set():
                proc.kill()
                proc.wait(timeout=5)
                raise InterruptedError("Cancelled by user")
            line = line.strip()
            if line.startswith("out_time_us="):
                raw = line.split("=", 1)[1]
                if raw.isdigit():
                    cur_s = int(raw) / 1_000_000.0
                    if cur_s - last_reported_s >= 0.5:
                        last_reported_s = cur_s
                        frac = min(0.99, cur_s / duration_s) if duration_s > 0 else 0.5
                        with scenes_lock:
                            count = len(scenes)
                        if progress_cb:
                            if duration_s > 0:
                                detail = f"Scanning scenes ({backend_label}): {_fmt_time(cur_s)} / {_fmt_time(duration_s)}"
                            else:
                                detail = f"Scanning scenes ({backend_label}): {_fmt_time(cur_s)}"
                            progress_cb(frac, detail, count, backend_label)

        rc = proc.wait()
        err_thread.join(timeout=3)
        if rc != 0:
            raise RuntimeError(f"ffmpeg ({backend_label}) exited {rc}: {' | '.join(stderr_tail[-5:])}")

        with scenes_lock:
            result_scenes = list(scenes)
        if progress_cb:
            progress_cb(1.0, f"Scene scan complete ({backend_label}, {len(result_scenes)} cuts)", len(result_scenes), backend_label)
        return result_scenes
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def detect_scene_changes(
    video_path: str,
    threshold: float = 0.28,
    duration_s: float = 0.0,
    progress_cb: Optional[Callable[[float, str, int, str], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> dict:
    """Detect scene boundaries using GPU-accelerated FFmpeg decode with CPU fallback."""
    # Support legacy PySceneDetect 0..100 threshold scale (e.g. 27.0 -> 0.27)
    scene_thresh = max(0.05, min(0.95, threshold / 100.0 if threshold > 1.0 else threshold))

    last_err: Optional[Exception] = None
    for hwaccel, backend_label in _candidate_hwaccels():
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")
        try:
            if progress_cb:
                progress_cb(0.0, f"Starting scene scan ({backend_label})...", 0, backend_label)
            scenes = _run_ffmpeg_scene_scan(
                video_path=video_path,
                scene_thresh=scene_thresh,
                hwaccel=hwaccel,
                backend_label=backend_label,
                duration_s=duration_s,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
            )
            return {"scenes": scenes, "device": backend_label}
        except InterruptedError:
            raise
        except Exception as exc:
            last_err = exc
            continue

    raise RuntimeError(f"Scene detection failed across all backends: {last_err}")
