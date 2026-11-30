"""FFmpeg-based clip extraction and formatting."""

import asyncio
import subprocess
from pathlib import Path
from typing import Optional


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
