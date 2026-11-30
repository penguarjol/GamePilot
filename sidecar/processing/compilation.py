"""Highlight reel / montage compilation assembly."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Optional

from .clip import (
    _escape_ffmpeg_filter_path,
    _run_ffmpeg_drained,
    _sanitize_ass_text,
    _video_encoder_candidates,
    probe_audio_streams,
)
from .effects import _probe_duration_s

_VALID_XFADE_TRANSITIONS = {
    "fade",
    "fadeblack",
    "fadewhite",
    "dissolve",
    "wipeleft",
    "wiperight",
    "wipeup",
    "wipedown",
    "slideleft",
    "slideright",
    "smoothleft",
    "smoothright",
    "circleopen",
    "circleclose",
}


def _probe_video_geometry(video_path: str) -> tuple[int, int, float, float]:
    """Return (width, height, fps, duration_s) for a video file using OpenCV."""
    import cv2

    cap = cv2.VideoCapture(video_path)
    try:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
        dur = (frames / fps) if (fps > 0.0 and frames > 0.0) else 0.0
        return w, h, fps, dur
    finally:
        cap.release()


def _write_title_card_ass(title_text: str, width: int, height: int, ass_path: Path) -> None:
    safe_title = _sanitize_ass_text(title_text.strip())
    font_size = 64 if width >= height else 56
    content = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {width}\n"
        f"PlayResY: {height}\n"
        "WrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Title,Arial,{font_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,2,0,1,3,1,5,60,60,40,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,0:00:00.00,0:00:02.00,Title,,0,0,0,,{{\\fad(250,250)}}{safe_title}\n"
    )
    ass_path.write_text(content, encoding="utf-8")


def _generate_title_card_clip(
    title_text: str,
    width: int,
    height: int,
    fps: int,
    output_path: Path,
) -> None:
    """Create a 2-second dark-slate title card clip matching target resolution/fps/audio."""
    ass_tmp = Path(tempfile.mktemp(suffix=".ass", prefix="gp_title_"))
    try:
        _write_title_card_ass(title_text, width, height, ass_tmp)
        vf = f"ass='{_escape_ffmpeg_filter_path(ass_tmp)}',format=yuv420p"
        last_err = ""
        for enc_args in _video_encoder_candidates("h264", high_quality=False):
            cmd = [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
                "-f", "lavfi", "-i", f"color=c=#09090b:s={width}x{height}:d=2:r={fps}",
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=2",
                "-vf", vf,
                *enc_args,
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
                "-shortest",
                str(output_path),
            ]
            rc, err = _run_ffmpeg_drained(cmd)
            if rc == 0 and output_path.exists() and output_path.stat().st_size > 1000:
                return
            last_err = err
        raise RuntimeError(f"Failed to generate title card: {last_err[-300:]}")
    finally:
        ass_tmp.unlink(missing_ok=True)


def _normalize_clip_segment(
    src_path: str,
    dst_path: Path,
    width: int,
    height: int,
    fps: int,
) -> float:
    """Normalize any clip to uniform WxH, fps, yuv420p, and 48kHz stereo AAC (synthesizing silence if muted)."""
    has_audio = bool(probe_audio_streams(src_path))
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,"
        f"setsar=1,fps={fps},format=yuv420p"
    )

    last_err = ""
    for enc_args in _video_encoder_candidates("h264", high_quality=False):
        if has_audio:
            cmd = [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
                "-i", src_path,
                "-map", "0:v:0",
                "-map", "0:a:0",
                "-vf", vf,
                *enc_args,
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
                "-movflags", "+faststart",
                str(dst_path),
            ]
        else:
            cmd = [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
                "-i", src_path,
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                "-map", "0:v:0",
                "-map", "1:a:0",
                "-vf", vf,
                *enc_args,
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
                "-shortest",
                "-movflags", "+faststart",
                str(dst_path),
            ]

        rc, err = _run_ffmpeg_drained(cmd)
        if rc == 0 and dst_path.exists() and dst_path.stat().st_size > 1000:
            _, _, _, dur = _probe_video_geometry(str(dst_path))
            return dur if dur > 0.0 else 1.0
        last_err = err
    raise RuntimeError(f"Failed to normalize clip {src_path}: {last_err[-300:]}")


def _stitch_with_concat_filter(
    seg_paths: list[Path],
    output_path: Path,
    normalize_lufs: bool,
) -> None:
    """Stitch normalized segments via concat filter + optional -14 LUFS loudness normalization."""
    n = len(seg_paths)
    in_streams = "".join(f"[{i}:v:0][{i}:a:0]" for i in range(n))
    fc = [f"{in_streams}concat=n={n}:v=1:a=1[vout][aconcat]"]
    if normalize_lufs:
        fc.append("[aconcat]loudnorm=I=-14:TP=-1.5:LRA=11[aout]")
        audio_map = "[aout]"
    else:
        audio_map = "[aconcat]"

    last_err = ""
    for enc_args in _video_encoder_candidates("h264", high_quality=True):
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y"]
        for p in seg_paths:
            cmd.extend(["-i", str(p)])
        cmd.extend([
            "-filter_complex", ";".join(fc),
            "-map", "[vout]",
            "-map", audio_map,
            *enc_args,
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
            "-movflags", "+faststart",
            str(output_path),
        ])
        rc, err = _run_ffmpeg_drained(cmd)
        if rc == 0 and output_path.exists() and output_path.stat().st_size > 1000:
            return
        last_err = err
    raise RuntimeError(f"Concat compilation failed: {last_err[-300:]}")


def _stitch_with_xfade(
    seg_paths: list[Path],
    seg_durs: list[float],
    output_path: Path,
    transition: str,
    transition_duration: float,
    normalize_lufs: bool,
) -> bool:
    """Stitch normalized segments with smooth xfade + acrossfade transitions."""
    if len(seg_paths) < 2:
        return False

    min_dur = min(seg_durs)
    td = max(0.1, min(float(transition_duration), min_dur * 0.4))
    xfade_name = transition if transition in _VALID_XFADE_TRANSITIONS else "fade"

    fc_lines: list[str] = []
    cur_v = "[0:v]"
    cur_a = "[0:a]"
    cum_dur = seg_durs[0]

    for idx in range(1, len(seg_paths)):
        offset = max(0.05, cum_dur - td)
        next_v = f"[v{idx}]"
        next_a = f"[a{idx}]"
        fc_lines.append(
            f"{cur_v}[{idx}:v]xfade=transition={xfade_name}:duration={td:.3f}:offset={offset:.3f}{next_v}"
        )
        fc_lines.append(
            f"{cur_a}[{idx}:a]acrossfade=d={td:.3f}{next_a}"
        )
        cur_v = next_v
        cur_a = next_a
        cum_dur = offset + seg_durs[idx]

    if normalize_lufs:
        fc_lines.append(f"{cur_a}loudnorm=I=-14:TP=-1.5:LRA=11[aout]")
        cur_a = "[aout]"

    for enc_args in _video_encoder_candidates("h264", high_quality=True):
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y"]
        for p in seg_paths:
            cmd.extend(["-i", str(p)])
        cmd.extend([
            "-filter_complex", ";".join(fc_lines),
            "-map", cur_v,
            "-map", cur_a,
            *enc_args,
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
            "-movflags", "+faststart",
            str(output_path),
        ])
        rc, _ = _run_ffmpeg_drained(cmd)
        if rc == 0 and output_path.exists() and output_path.stat().st_size > 1000:
            return True
    return False


def build_themed_compilation(
    clip_paths: list[str],
    output_path: str,
    transition: str = "fade",
    transition_duration: float = 0.4,
    title_card: Optional[str] = None,
    normalize_lufs: bool = True,
) -> dict:
    """Normalize heterogeneous clips to uniform resolution/fps/audio and stitch into a playable montage MP4."""
    valid_paths = [str(p) for p in (clip_paths or []) if p and Path(p).is_file()]
    if not valid_paths:
        raise ValueError("No valid clip files to compile")

    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    first_w, first_h, first_fps, _ = _probe_video_geometry(valid_paths[0])
    if first_w > 0 and first_h > 0 and first_h > first_w:
        target_w, target_h = 1080, 1920
    else:
        target_w, target_h = 1280, 720
    target_fps = 60 if first_fps >= 55.0 else 30

    tmp_dir = Path(tempfile.mkdtemp(prefix="gp_comp_"))
    try:
        segments: list[Path] = []
        seg_durs: list[float] = []

        if title_card and str(title_card).strip():
            tc_path = tmp_dir / "00_title_card.mp4"
            _generate_title_card_clip(str(title_card).strip(), target_w, target_h, target_fps, tc_path)
            segments.append(tc_path)
            seg_durs.append(2.0)

        for idx, clip_p in enumerate(valid_paths):
            norm_p = tmp_dir / f"seg_{idx + 1:03d}.mp4"
            dur = _normalize_clip_segment(clip_p, norm_p, target_w, target_h, target_fps)
            segments.append(norm_p)
            seg_durs.append(dur)

        trans_mode = (transition or "fade").strip().lower()
        used_xfade = False
        if len(segments) >= 2 and trans_mode != "cut" and float(transition_duration or 0.0) > 0.05:
            used_xfade = _stitch_with_xfade(
                segments,
                seg_durs,
                dst,
                transition=trans_mode,
                transition_duration=float(transition_duration),
                normalize_lufs=normalize_lufs,
            )

        if not used_xfade:
            _stitch_with_concat_filter(segments, dst, normalize_lufs=normalize_lufs)

        try:
            final_dur_s = _probe_duration_s(str(dst))
        except Exception:
            final_dur_s = sum(seg_durs)

        return {
            "output_path": str(dst),
            "duration_ms": int(round(final_dur_s * 1000)),
            "clips_used": len(valid_paths),
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def compile_clips(
    clip_paths: list[str],
    output_path: str,
    transition_type: str = "fade",
    transition_duration: float = 0.5,
) -> str:
    """Concatenate multiple clips into a compilation with transitions."""
    if len(clip_paths) == 0:
        raise ValueError("No clips to compile")

    if len(clip_paths) == 1:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(clip_paths[0], output_path)
        return output_path

    res = build_themed_compilation(
        clip_paths=clip_paths,
        output_path=output_path,
        transition=transition_type,
        transition_duration=transition_duration,
        title_card=None,
        normalize_lufs=False,
    )
    return res["output_path"]
