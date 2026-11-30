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


def _candidate_hwaccels() -> list[tuple[Optional[str], bool, str]]:
    backends: list[tuple[Optional[str], bool, str]] = []
    if has_nvidia_gpu():
        backends.append(("cuda", True, "GPU NVDEC"))
        backends.append(("cuda", False, "GPU NVDEC"))
    if sys.platform == "win32":
        backends.append(("d3d11va", False, "GPU D3D11VA"))
    backends.append((None, False, "CPU"))
    return backends


def _build_scene_ffmpeg_cmd(
    video_path: str,
    scene_thresh: float,
    hwaccel: Optional[str],
    use_scale_cuda: bool,
    duration_s: float,
) -> list[str]:
    """Build FFmpeg command with keyframe-skipping on long VODs (>=10m) and optional GPU scale_cuda."""
    cmd = ["ffmpeg", "-nostdin", "-hide_banner"]
    is_long_vod = duration_s >= 600.0
    if hwaccel:
        cmd.extend(["-hwaccel", hwaccel])
        if hwaccel == "cuda" and use_scale_cuda:
            cmd.extend(["-hwaccel_output_format", "cuda"])
    if is_long_vod:
        cmd.extend(["-skip_frame", "nokey"])

    if hwaccel == "cuda" and use_scale_cuda:
        vf = (
            f"scale_cuda=320:-1,hwdownload,format=nv12,select='gt(scene,{scene_thresh:.3f})',showinfo"
            if is_long_vod
            else f"fps=2,scale_cuda=320:-1,hwdownload,format=nv12,select='gt(scene,{scene_thresh:.3f})',showinfo"
        )
    else:
        vf = (
            f"scale=320:-1,select='gt(scene,{scene_thresh:.3f})',showinfo"
            if is_long_vod
            else f"fps=2,scale=320:-1,select='gt(scene,{scene_thresh:.3f})',showinfo"
        )

    cmd.extend([
        "-i", video_path,
        "-an",
        "-vf", vf,
        "-f", "null", "-",
        "-progress", "pipe:1",
        "-nostats",
    ])
    return cmd


def _run_ffmpeg_scene_scan(
    video_path: str,
    scene_thresh: float,
    hwaccel: Optional[str],
    use_scale_cuda: bool,
    backend_label: str,
    duration_s: float,
    progress_cb: Optional[Callable[[float, str, int, str], None]],
    cancel_event: Optional[threading.Event],
) -> list[dict]:
    cmd = _build_scene_ffmpeg_cmd(video_path, scene_thresh, hwaccel, use_scale_cuda, duration_s)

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
    for hwaccel, use_scale_cuda, backend_label in _candidate_hwaccels():
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")
        try:
            if progress_cb:
                progress_cb(0.0, f"Starting scene scan ({backend_label})...", 0, backend_label)
            scenes = _run_ffmpeg_scene_scan(
                video_path=video_path,
                scene_thresh=scene_thresh,
                hwaccel=hwaccel,
                use_scale_cuda=use_scale_cuda,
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


def detect_visual_motion_bursts(
    video_path: str,
    duration_s: float = 0.0,
    cancel_event: Optional[threading.Event] = None,
    max_bursts: int = 12,
    sample_interval_s: float = 2.0,
) -> list[dict]:
    """Fast OpenCV sparse frame-diff scanner for sustained 2-4s high-action visual bursts.

    Designed for muted/quiet gameplay videos where audio peaks are absent or sparse.
    """
    try:
        import cv2
        import numpy as np
    except Exception:
        return []

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return []

    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        total_frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
        probed_dur = (total_frames / fps) if (fps > 0 and total_frames > 0) else 0.0
        eff_dur = max(float(duration_s or 0.0), probed_dur)
        if eff_dur <= 1.0:
            return []

        step_s = max(0.5, float(sample_interval_s))
        skip_intro_s = 6.0 if eff_dur > 60.0 else 0.0
        sample_times: list[float] = []
        t = skip_intro_s
        while t < eff_dur - 0.25:
            sample_times.append(t)
            t += step_s

        if len(sample_times) < 3:
            return []

        prev_gray = None
        diff_times: list[float] = []
        diff_scores: list[float] = []

        for ts in sample_times:
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("Cancelled by user")
            cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
            ret, frame = cap.read()
            if not ret or frame is None:
                continue
            small = cv2.resize(frame, (160, 90))
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
            if prev_gray is not None:
                abs_diff = np.abs(gray - prev_gray)
                global_mean = float(np.mean(abs_diff))
                # Localized 4-quadrant max so HUD/combat action stands out on static cameras
                q_means = [
                    float(np.mean(abs_diff[:45, :80])),
                    float(np.mean(abs_diff[:45, 80:])),
                    float(np.mean(abs_diff[45:, :80])),
                    float(np.mean(abs_diff[45:, 80:])),
                ]
                score = 0.60 * global_mean + 0.40 * max(q_means)
                diff_times.append(ts)
                diff_scores.append(score)
            prev_gray = gray

        if len(diff_scores) < 2:
            return []

        arr = np.array(diff_scores, dtype=np.float64)
        med = float(np.median(arr))
        mad = float(np.median(np.abs(arr - med)))
        robust_std = max(1.5, 1.4826 * mad)
        z_scores = (arr - med) / robust_std

        elevated = [
            i for i in range(len(arr))
            if z_scores[i] >= 1.5 and arr[i] >= 4.0
        ]
        if not elevated:
            return []

        # Group adjacent elevated samples into sustained 2-4s bursts
        groups: list[list[int]] = [[elevated[0]]]
        for idx in elevated[1:]:
            if (diff_times[idx] - diff_times[groups[-1][-1]]) <= (step_s * 1.75):
                groups[-1].append(idx)
            else:
                groups.append([idx])

        bursts: list[dict] = []
        for grp in groups:
            best_i = max(grp, key=lambda i: float(z_scores[i]))
            peak_s = diff_times[best_i]
            peak_z = float(z_scores[best_i])
            start_s = max(0.0, diff_times[grp[0]] - step_s * 0.5)
            end_s = min(eff_dur, max(diff_times[grp[-1]] + step_s * 0.5, start_s + 2.5))
            if end_s - start_s > 6.0:
                start_s = max(0.0, peak_s - 2.0)
                end_s = min(eff_dur, peak_s + 2.0)
            conf = round(min(0.90, max(0.65, 0.65 + max(0.0, peak_z - 1.5) * 0.06)), 3)
            bursts.append({
                "timestamp_ms": int(peak_s * 1000),
                "start_ms": int(start_s * 1000),
                "end_ms": int(end_s * 1000),
                "type": "motion_burst",
                "label": f"Visual motion burst at {_fmt_time(peak_s)}",
                "confidence": conf,
                "prominence": round(peak_z, 2),
                "signal": "motion",
            })

        bursts.sort(key=lambda b: (b["prominence"], b["confidence"]), reverse=True)
        kept = bursts[:max(1, int(max_bursts))]
        kept.sort(key=lambda b: b["timestamp_ms"])
        return kept
    finally:
        cap.release()
