"""FFmpeg-based clip extraction and formatting."""

import asyncio
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

_WIN_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def extract_preview_clip_h264(
    video_path: str,
    start_ms: int,
    end_ms: int,
    output_path: str,
    cancel_event: Optional[threading.Event] = None,
) -> dict:
    """Fast-extract a browser-playable H.264 MP4 clip (GPU NVENC with libx264 fallback)."""
    from detection.cuda_runtime import has_nvidia_gpu

    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    start_s = max(0.0, start_ms / 1000.0)
    duration_s = max(1.0, (end_ms - start_ms) / 1000.0)

    encoders: list[list[str]] = []
    if has_nvidia_gpu():
        encoders.append(["-c:v", "h264_nvenc", "-preset", "p1", "-cq", "24"])
    encoders.append(["-c:v", "libx264", "-preset", "ultrafast", "-crf", "24"])

    last_err: Optional[Exception] = None
    for enc_args in encoders:
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Cancelled by user")
        cmd = [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
            "-ss", f"{start_s:.3f}",
            "-i", video_path,
            "-t", f"{duration_s:.3f}",
            "-map", "0:v:0",
            "-map", "0:a:0?",
            *enc_args,
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart",
            str(dst),
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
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
            while proc.poll() is None:
                if cancel_event and cancel_event.is_set():
                    proc.kill()
                    proc.wait(timeout=5)
                    dst.unlink(missing_ok=True)
                    raise InterruptedError("Cancelled by user")
                try:
                    proc.wait(timeout=0.25)
                except subprocess.TimeoutExpired:
                    pass
            err_thread.join(timeout=2)
            stderr_out = "".join(stderr_chunks)
            if proc.returncode == 0 and dst.exists() and dst.stat().st_size > 1000:
                return {
                    "output_path": str(dst),
                    "duration_ms": int(duration_s * 1000),
                    "format": "mp4",
                }
            last_err = RuntimeError(f"ffmpeg ({enc_args[1]}) rc={proc.returncode}: {stderr_out[-300:]}")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    raise RuntimeError(f"Failed to extract H.264 preview clip: {last_err}")


async def extract_clip(
    video_path: str,
    start_ms: int,
    end_ms: int,
    output_path: Optional[str] = None,
    fmt: str = "mp4",
    vertical_crop: bool = False,
    burn_captions: bool = False,
    voice_mod: Optional[str] = None,
    zoom_timestamps: Optional[list[dict]] = None,
    speed_segments: Optional[list[dict]] = None,
) -> dict:
    """Extract a clip from a video using FFmpeg."""
    return await asyncio.to_thread(
        _extract_sync, video_path, start_ms, end_ms, output_path, fmt,
        vertical_crop, burn_captions, voice_mod, zoom_timestamps, speed_segments,
    )


def _extract_sync(
    video_path: str,
    start_ms: int,
    end_ms: int,
    output_path: Optional[str],
    fmt: str,
    vertical_crop: bool,
    burn_captions: bool,
    voice_mod: Optional[str] = None,
    zoom_timestamps: Optional[list[dict]] = None,
    speed_segments: Optional[list[dict]] = None,
) -> dict:
    src = Path(video_path)
    if output_path is None:
        output_path = str(src.parent / f"{src.stem}_clip_{start_ms}_{end_ms}.{fmt}")

    start_s = start_ms / 1000.0
    duration_s = (end_ms - start_ms) / 1000.0

    vf_filters: list[str] = []
    af_filters: list[str] = []

    if vertical_crop:
        vf_filters.append("crop=ih*9/16:ih:(iw-ih*9/16)/2:0")

    if zoom_timestamps:
        z_expr = "1"
        for zoom in reversed(zoom_timestamps):
            ts = zoom["timestamp_s"]
            dur = zoom.get("duration_s", 1.0)
            scale = zoom.get("scale", 1.3)
            z_expr = f"if(between(in_time,{ts},{ts + dur}),{scale},{z_expr})"
        vf_filters.append(
            f"zoompan=z='{z_expr}'"
            f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d=1:s=1920x1080:fps=30"
        )

    if speed_segments:
        pts_expr = "PTS"
        for seg in speed_segments:
            pts_factor = 1.0 / seg["factor"]
            pts_expr = (
                f"if(between(T,{seg['start_s']},{seg['end_s']}),"
                f"{pts_factor}*PTS,{pts_expr})"
            )
        vf_filters.append(f"setpts={pts_expr}")

        stretched = sum(
            (s["end_s"] - s["start_s"]) * (1.0 / s["factor"] - 1.0)
            for s in speed_segments
        )
        new_duration = duration_s + stretched
        if new_duration > 0:
            effective_factor = duration_s / new_duration
            af_filters.extend(_atempo_chain(effective_factor))

    if voice_mod:
        from processing.effects import VOICE_PRESETS
        preset_filter = VOICE_PRESETS.get(voice_mod)
        if not preset_filter:
            raise ValueError(f"Unknown voice preset: {voice_mod}")
        af_filters.append(preset_filter)

    cmd = [
        "ffmpeg",
        "-ss", f"{start_s:.3f}",
        "-i", video_path,
        "-t", f"{duration_s:.3f}",
        "-c:v", "libx264",
        "-preset", "fast",
        "-crf", "18",
        "-c:a", "aac",
        "-b:a", "192k",
    ]

    if vf_filters:
        cmd.extend(["-vf", ",".join(vf_filters)])

    if af_filters:
        cmd.extend(["-af", ",".join(af_filters)])

    cmd.extend(["-y", output_path])

    subprocess.run(cmd, capture_output=True, check=True)

    return {
        "output_path": output_path,
        "duration_ms": end_ms - start_ms,
        "format": fmt,
    }


def _atempo_chain(factor: float) -> list[str]:
    """Build atempo filters for a speed factor (atempo accepts 0.5–2.0)."""
    if abs(factor - 1.0) < 0.001:
        return []
    parts: list[str] = []
    remaining = factor
    while remaining > 2.0:
        parts.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        parts.append("atempo=0.5")
        remaining *= 2.0
    parts.append(f"atempo={remaining:.4f}")
    return parts
