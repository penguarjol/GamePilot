"""FFmpeg-based high-quality H.264 clip extraction, multi-track audio, captions, and AI edit rendering."""
from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Optional

_WIN_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
_AUDIO_STREAM_RE = re.compile(r"Stream #0:(\d+).*?:\s*Audio:\s*([^,\r\n]+)")
_MEAN_VOL_RE = re.compile(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")

_WATERMARK_ALIGNMENTS = {
    "bottom_left": 1,
    "bottom_center": 2,
    "bottom_right": 3,
    "top_left": 7,
    "top_center": 8,
    "top_right": 9,
}


def _ffmpeg_bin() -> str:
    """Resolve FFmpeg binary from PATH, frozen sidecar dir, or bundled repo binaries."""
    found = shutil.which("ffmpeg")
    if found:
        return found

    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([
            exe_dir / "ffmpeg.exe",
            exe_dir / "ffmpeg",
            exe_dir / "ffmpeg-x86_64-pc-windows-msvc.exe",
        ])

    repo_root = Path(__file__).resolve().parents[2]
    bin_dir = repo_root / "src-tauri" / "binaries"
    candidates.extend([
        bin_dir / "ffmpeg-x86_64-pc-windows-msvc.exe",
        bin_dir / "ffmpeg.exe",
        bin_dir / "ffmpeg",
    ])
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return "ffmpeg"


def _run_ffmpeg_drained(
    cmd: list[str],
    cancel_event: Optional[threading.Event] = None,
) -> tuple[int, str]:
    """Run FFmpeg while draining stderr on a background thread to prevent Windows pipe deadlocks."""
    if cmd and cmd[0] == "ffmpeg":
        cmd = [_ffmpeg_bin(), *cmd[1:]]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        creationflags=_WIN_NO_WINDOW,
    )
    stderr_chunks: list[str] = []

    def _drain():
        if proc.stderr is not None:
            stderr_chunks.append(proc.stderr.read())

    err_thread = threading.Thread(target=_drain, daemon=True)
    err_thread.start()
    try:
        while proc.poll() is None:
            if cancel_event and cancel_event.is_set():
                proc.kill()
                proc.wait(timeout=5)
                raise InterruptedError("Cancelled by user")
            try:
                proc.wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                pass
        err_thread.join(timeout=3)
        return proc.returncode or 0, "".join(stderr_chunks)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        if proc.stderr is not None:
            try:
                proc.stderr.close()
            except OSError:
                pass


def _video_encoder_candidates(
    codec: str = "h264",
    high_quality: bool = True,
    target_video_kbps: Optional[int] = None,
) -> list[list[str]]:
    from detection.cuda_runtime import has_nvidia_gpu

    has_nv = has_nvidia_gpu()

    if target_video_kbps is not None:
        kbps = max(200, min(8000, int(target_video_kbps)))
        maxrate = max(kbps + 50, int(kbps * 1.15))
        bufsize = kbps * 2
        if codec == "hevc":
            cands: list[list[str]] = []
            if has_nv:
                cands.append([
                    "-c:v", "hevc_nvenc", "-preset", "p5", "-rc", "vbr",
                    "-b:v", f"{kbps}k", "-maxrate", f"{maxrate}k", "-bufsize", f"{bufsize}k",
                ])
            cands.append([
                "-c:v", "libx265", "-preset", "fast",
                "-b:v", f"{kbps}k", "-maxrate", f"{maxrate}k", "-bufsize", f"{bufsize}k",
            ])
            return cands

        cands = []
        if has_nv:
            cands.append([
                "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr",
                "-b:v", f"{kbps}k", "-maxrate", f"{maxrate}k", "-bufsize", f"{bufsize}k",
            ])
        cands.append([
            "-c:v", "libx264", "-preset", "fast",
            "-b:v", f"{kbps}k", "-maxrate", f"{maxrate}k", "-bufsize", f"{bufsize}k",
        ])
        return cands

    if codec == "hevc":
        cands = []
        if has_nv:
            cands.append(["-c:v", "hevc_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "18", "-b:v", "0"])
        cands.append(["-c:v", "libx265", "-preset", "fast", "-crf", "20"])
        return cands

    # Default H.264 — browser/WebView2 compatible with near-lossless visual quality
    cands = []
    if has_nv:
        cq = "16" if high_quality else "20"
        cands.append(["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", cq, "-b:v", "0"])
    crf = "17" if high_quality else "21"
    cands.append(["-c:v", "libx264", "-preset", "fast", "-crf", crf])
    return cands


def _build_vertical_filter(layout: str, crop_x: float = 0.5) -> str:
    """Build a gaming-aware 9:16 vertical 1080x1920 FFmpeg filtergraph.

    Supported layouts:
    - "center": standard 9:16 crop with horizontal pan control scaled to 1080x1920.
    - "blur_canvas": full 16:9 gameplay centered over a blurred 1080x1920 canvas (preserves HUD/minimap/killfeed).
    - "split_focus": top zoomed gameplay action (1080x1280) + bottom HUD/killfeed/facecam inset (1080x640).
    """
    cx = max(0.0, min(1.0, float(crop_x)))
    mode = (layout or "center").strip().lower()

    if mode == "blur_canvas":
        return (
            "split[bg][fg];"
            "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:5[b];"
            "[fg]scale=1080:-2[f];"
            "[b][f]overlay=(W-w)/2:(H-h)/2,setsar=1"
        )

    if mode == "split_focus":
        return (
            "split[top][bot];"
            f"[top]crop=w='min(iw,ih*1080/1280)':h=ih:x='(iw-out_w)*{cx:.3f}':y=0,scale=1080:1280[t];"
            "[bot]crop=w=iw:h='ih*0.5':x=0:y='ih*0.5',scale=1080:640:force_original_aspect_ratio=increase,crop=1080:640[b];"
            "[t][b]vstack=inputs=2,setsar=1"
        )

    return f"crop=w='min(iw,ih*9/16)':h=ih:x='(iw-out_w)*{cx:.3f}':y=0,scale=1080:1920,setsar=1"


def probe_audio_streams(video_path: str) -> list[dict]:
    """Return metadata for every audio stream in video_path."""
    rc, stderr = _run_ffmpeg_drained(["ffmpeg", "-nostdin", "-hide_banner", "-i", video_path])
    tracks: list[dict] = []
    audio_idx = 0
    for line in stderr.splitlines():
        m = _AUDIO_STREAM_RE.search(line)
        if m:
            stream_idx = int(m.group(1))
            codec_desc = m.group(2).strip()
            default_label = (
                "Track 1 (Main Mix)" if audio_idx == 0 else
                f"Track {audio_idx + 1} (Aux Audio)"
            )
            tracks.append({
                "index": audio_idx,
                "stream_index": stream_idx,
                "codec": codec_desc,
                "label": default_label,
            })
            audio_idx += 1
    return tracks


def extract_audio_tracks_for_clip(
    video_path: str,
    start_ms: int,
    end_ms: int,
    output_dir: str,
    clip_id: str,
) -> list[dict]:
    """Extract each audio track of a clip window as a lightweight playable .m4a file."""
    streams = probe_audio_streams(video_path)
    if not streams:
        return []

    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    start_s = max(0.0, start_ms / 1000.0)
    duration_s = max(1.0, (end_ms - start_ms) / 1000.0)

    results: list[dict] = []
    for st in streams:
        idx = st["index"]
        dst = out_root / f"{clip_id}_track_{idx}.m4a"
        if not dst.exists() or dst.stat().st_size < 500:
            cmd = [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
                "-ss", f"{start_s:.3f}",
                "-i", video_path,
                "-t", f"{duration_s:.3f}",
                "-vn",
                "-map", f"0:a:{idx}",
                "-c:a", "aac", "-b:a", "128k",
                "-movflags", "+faststart",
                str(dst),
            ]
            rc, _ = _run_ffmpeg_drained(cmd)
            if rc != 0 or not dst.exists():
                continue

        # Measure track mean loudness so UI can label quiet tracks (e.g. Discord / Mic)
        _, vol_err = _run_ffmpeg_drained([
            "ffmpeg", "-nostdin", "-hide_banner",
            "-i", str(dst), "-af", "volumedetect", "-f", "null", "-",
        ])
        vm = _MEAN_VOL_RE.search(vol_err)
        mean_db = float(vm.group(1)) if vm else -40.0

        label = st["label"]
        if len(streams) > 1:
            if idx == 0:
                label = "Track 1 (Main Mix)"
            elif idx == 1:
                label = "Track 2 (Game / System)"
            elif idx == 2:
                label = "Track 3 (Mic / Voice)"
            elif idx == 3:
                label = "Track 4 (Discord / Chat)"
            else:
                label = f"Track {idx + 1}"

        results.append({
            "index": idx,
            "label": label,
            "path": str(dst),
            "mean_db": round(mean_db, 1),
            "default_volume": 1.0 if idx == 0 else 0.0,
        })

    return results


def _fmt_ass_time(seconds: float) -> str:
    s = max(0.0, seconds)
    hrs = int(s // 3600)
    mins = int((s % 3600) // 60)
    secs = s % 60.0
    return f"{hrs:d}:{mins:02d}:{secs:05.2f}"


def _sanitize_ass_text(text: str) -> str:
    return (
        str(text or "")
        .replace("\\", "\\\\")
        .replace("{", "(")
        .replace("}", ")")
        .replace("\r", " ")
        .replace("\n", "\\N")
    )


def _write_ass_subtitles(
    segments: list[dict],
    clip_start_ms: int,
    clip_end_ms: int,
    style: str,
    ass_path: Path,
) -> bool:
    """Write a styled ASS subtitle file relative to clip start (0:00)."""
    clip_start_s = clip_start_ms / 1000.0
    clip_dur_s = max(1.0, (clip_end_ms - clip_start_ms) / 1000.0)

    style_defs = {
        # Style: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
        "bold": "Style: Default,Arial,44,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,40,40,42,1",
        "bar": "Style: Default,Arial,38,&H00FFFFFF,&H0000FFFF,&H00000000,&HB0000000,-1,0,0,0,100,100,0,0,3,8,0,2,40,40,42,1",
        "karaoke": "Style: Default,Arial,44,&H0000FFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,40,40,42,1",
        "hormozi": "Style: Default,Impact,56,&H0000FFFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,4,2,2,40,40,54,1",
    }
    style_line = style_defs.get(style, style_defs["bold"])

    events: list[str] = []
    for seg in segments:
        s0 = float(seg.get("start", 0.0)) - clip_start_s
        s1 = float(seg.get("end", s0 + 2.0)) - clip_start_s
        text = str(seg.get("text", "")).strip()
        if not text or s1 <= 0.0 or s0 >= clip_dur_s:
            continue
        s0 = max(0.0, s0)
        s1 = min(clip_dur_s, max(s0 + 0.3, s1))
        safe = _sanitize_ass_text(text)
        if style == "hormozi":
            words = safe.split()
            if len(words) > 2:
                chunk_dur = (s1 - s0) / len(words)
                for idx, w in enumerate(words):
                    ws0 = s0 + idx * chunk_dur
                    ws1 = min(s1, ws0 + chunk_dur)
                    events.append(f"Dialogue: 0,{_fmt_ass_time(ws0)},{_fmt_ass_time(ws1)},Default,,0,0,0,,{w.upper()}")
                continue
            safe = safe.upper()
        events.append(f"Dialogue: 0,{_fmt_ass_time(s0)},{_fmt_ass_time(s1)},Default,,0,0,0,,{safe}")

    if not events:
        return False

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1280\n"
        "PlayResY: 720\n"
        "WrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"{style_line}\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return True


def _write_ass_overlays(
    ass_path: Path,
    clip_start_ms: int,
    clip_end_ms: int,
    vertical: bool = False,
    burn_captions: bool = False,
    caption_style: str = "bold",
    caption_segments: Optional[list[dict]] = None,
    watermark_text: Optional[str] = None,
    watermark_pos: str = "bottom_right",
    meme_text: Optional[str] = None,
    meme_text_start_s: Optional[float] = None,
    native_overlays: Optional[list[dict]] = None,
) -> bool:
    """Write a unified ASS file containing captions, watermark, animated meme text, and native reaction badges."""
    from processing.native_assets import get_badge_preset, get_meme_text_preset

    clip_start_s = clip_start_ms / 1000.0
    clip_dur_s = max(1.0, (clip_end_ms - clip_start_ms) / 1000.0)
    res_x, res_y = (1080, 1920) if vertical else (1280, 720)
    cap_margin_v = 220 if vertical else 42
    meme_margin_v = 250 if vertical else 64

    caption_style_defs = {
        "bold": f"Style: Default,Arial,44,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,40,40,{cap_margin_v},1",
        "bar": f"Style: Default,Arial,38,&H00FFFFFF,&H0000FFFF,&H00000000,&HB0000000,-1,0,0,0,100,100,0,0,3,8,0,2,40,40,{cap_margin_v},1",
        "karaoke": f"Style: Default,Arial,44,&H0000FFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,40,40,{cap_margin_v},1",
        "hormozi": f"Style: Default,Impact,56,&H0000FFFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,4,2,2,40,40,{cap_margin_v + 12},1",
    }
    wm_align = _WATERMARK_ALIGNMENTS.get((watermark_pos or "bottom_right").strip().lower(), 3)
    wm_size = 30 if vertical else 26
    styles: list[str] = [
        caption_style_defs.get(caption_style, caption_style_defs["bold"]),
        f"Style: Watermark,Arial,{wm_size},&H55FFFFFF,&H55FFFFFF,&H88000000,&H00000000,-1,0,0,0,100,100,0,0,1,2,1,{wm_align},28,28,26,1",
        f"Style: MemeText,Impact,78,&H0015CCFA,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,2,0,1,5,2,8,40,40,{meme_margin_v},1",
        f"Style: Badge,Arial,40,&H00FFFFFF,&H00FFFFFF,&H00000000,&H60000000,-1,0,0,0,100,100,1,0,3,10,0,9,32,32,{72 if not vertical else 140},1",
    ]
    events: list[str] = []

    if burn_captions and caption_segments:
        for seg in caption_segments:
            s0 = float(seg.get("start", 0.0)) - clip_start_s
            s1 = float(seg.get("end", s0 + 2.0)) - clip_start_s
            text = str(seg.get("text", "")).strip()
            if not text or s1 <= 0.0 or s0 >= clip_dur_s:
                continue
            s0 = max(0.0, s0)
            s1 = min(clip_dur_s, max(s0 + 0.3, s1))
            safe = _sanitize_ass_text(text)
            if caption_style == "hormozi":
                words = safe.split()
                if len(words) > 2:
                    chunk_dur = (s1 - s0) / len(words)
                    for idx, w in enumerate(words):
                        ws0 = s0 + idx * chunk_dur
                        ws1 = min(s1, ws0 + chunk_dur)
                        events.append(f"Dialogue: 0,{_fmt_ass_time(ws0)},{_fmt_ass_time(ws1)},Default,,0,0,0,,{w.upper()}")
                    continue
                safe = safe.upper()
            events.append(f"Dialogue: 0,{_fmt_ass_time(s0)},{_fmt_ass_time(s1)},Default,,0,0,0,,{safe}")

    if watermark_text and str(watermark_text).strip():
        safe_wm = _sanitize_ass_text(str(watermark_text).strip())
        events.append(f"Dialogue: 1,0:00:00.00,{_fmt_ass_time(clip_dur_s)},Watermark,,0,0,0,,{safe_wm}")

    def _append_meme_event(raw_text: str, start_override: Optional[float], dur_s: float = 1.8) -> None:
        preset = get_meme_text_preset(raw_text)
        m_start = float(start_override) if start_override is not None else min(0.35, clip_dur_s * 0.15)
        m_start = max(0.0, min(max(0.0, clip_dur_s - 0.3), m_start))
        m_end = min(clip_dur_s, max(m_start + 0.35, m_start + dur_s))
        anim = (
            r"\fscx145\fscy145\t(0,140,\fscx96\fscy96)\t(140,240,\fscx100\fscy100)\fad(50,180)"
            if preset.get("animation") == "slam"
            else r"\fscx60\fscy60\t(0,150,\fscx112\fscy112)\t(150,260,\fscx100\fscy100)\fad(60,180)"
        )
        color_tag = f"\\c{preset['ass_primary']}\\3c{preset['ass_outline']}\\fs{int(preset.get('font_size', 76))}"
        safe_meme = _sanitize_ass_text(preset["text"])
        events.append(
            f"Dialogue: 2,{_fmt_ass_time(m_start)},{_fmt_ass_time(m_end)},MemeText,,0,0,0,,"
            f"{{{color_tag}{anim}}}{safe_meme}"
        )

    if meme_text and str(meme_text).strip():
        _append_meme_event(str(meme_text).strip(), meme_text_start_s, dur_s=1.8)

    for ov in native_overlays or []:
        if not isinstance(ov, dict):
            continue
        otype = str(ov.get("type") or "").lower()
        t0 = ov.get("start_s")
        t0_f = float(t0) if t0 is not None else None
        dur_f = float(ov.get("duration_s") or 1.8)
        if otype == "meme_text":
            txt = str(ov.get("text") or ov.get("preset_id") or "").strip()
            if txt:
                _append_meme_event(txt, t0_f, dur_s=dur_f)
        elif otype == "badge":
            bid = str(ov.get("preset_id") or ov.get("badge_id") or ov.get("text") or "").strip()
            badge = get_badge_preset(bid)
            if badge:
                b_start = max(0.0, min(max(0.0, clip_dur_s - 0.3), t0_f if t0_f is not None else 0.4))
                b_end = min(clip_dur_s, max(b_start + 0.4, b_start + dur_f))
                safe_b = _sanitize_ass_text(badge["display_text"])
                tag = (
                    f"\\c{badge['ass_primary']}\\4c{badge['ass_back']}"
                    r"\fscx70\fscy70\t(0,140,\fscx105\fscy105)\t(140,220,\fscx100\fscy100)\fad(60,160)"
                )
                events.append(
                    f"Dialogue: 2,{_fmt_ass_time(b_start)},{_fmt_ass_time(b_end)},Badge,,0,0,0,,"
                    f"{{{tag}}} {safe_b} "
                )

    if not events:
        return False

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {res_x}\n"
        f"PlayResY: {res_y}\n"
        "WrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        + "\n".join(styles)
        + "\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return True


def _escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape Windows drive colons and backslashes for FFmpeg ass/subtitles filter."""
    s = str(path).replace("\\", "/")
    return s.replace(":", "\\:").replace("'", "\\'")


def extract_preview_clip_h264(
    video_path: str,
    start_ms: int,
    end_ms: int,
    output_path: str,
    cancel_event: Optional[threading.Event] = None,
) -> dict:
    """Extract a high-quality browser-playable H.264 MP4 clip (GPU NVENC p5 CQ16 with libx264 CRF17 fallback)."""
    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    start_s = max(0.0, start_ms / 1000.0)
    duration_s = max(1.0, (end_ms - start_ms) / 1000.0)

    last_err: Optional[Exception] = None
    for enc_args in _video_encoder_candidates("h264", high_quality=True):
        cmd = [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
            "-ss", f"{start_s:.3f}",
            "-i", video_path,
            "-t", f"{duration_s:.3f}",
            "-map", "0:v:0",
            "-map", "0:a:0?",
            *enc_args,
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            str(dst),
        ]
        rc, stderr_out = _run_ffmpeg_drained(cmd, cancel_event=cancel_event)
        if rc == 0 and dst.exists() and dst.stat().st_size > 1000:
            return {
                "output_path": str(dst),
                "duration_ms": int(duration_s * 1000),
                "format": "mp4",
            }
        last_err = RuntimeError(f"ffmpeg ({enc_args[1]}) rc={rc}: {stderr_out[-300:]}")

    raise RuntimeError(f"Failed to extract H.264 preview clip: {last_err}")


def extract_peak_thumbnail(
    video_path: str,
    start_ms: int,
    end_ms: int,
    output_path: str,
) -> dict:
    """Sample 6 frames across [start_ms, end_ms] and save the sharpest/highest-activity frame as JPEG."""
    import cv2
    import numpy as np

    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    win_start = max(0, int(start_ms))
    win_end = max(win_start + 500, int(end_ms))
    span = win_end - win_start
    num_samples = 6
    sample_times_ms = [
        int(win_start + span * (0.1 + 0.8 * (i / max(1, num_samples - 1))))
        for i in range(num_samples)
    ]

    best_frame = None
    best_score = -1.0
    best_ms = sample_times_ms[len(sample_times_ms) // 2]

    cap = cv2.VideoCapture(video_path)
    try:
        if cap.isOpened():
            prev_gray = None
            for t_ms in sample_times_ms:
                cap.set(cv2.CAP_PROP_POS_MSEC, float(t_ms))
                ok, frame = cap.read()
                if not ok or frame is None or frame.size == 0:
                    continue
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
                activity = 0.0
                if prev_gray is not None and prev_gray.shape == gray.shape:
                    activity = float(np.mean(cv2.absdiff(gray, prev_gray)))
                prev_gray = gray

                mean_luma = float(np.mean(gray))
                dark_penalty = 0.25 if mean_luma < 12.0 else 1.0
                score = (sharpness + activity * 25.0) * dark_penalty
                if score > best_score or best_frame is None:
                    best_score = score
                    best_frame = frame.copy()
                    best_ms = t_ms
    finally:
        cap.release()

    if best_frame is not None:
        ok = cv2.imwrite(str(dst), best_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        if ok and dst.exists() and dst.stat().st_size > 200:
            return {"output_path": str(dst), "peak_ms": int(best_ms)}

    # FFmpeg fallback if OpenCV couldn't decode the stream
    mid_s = best_ms / 1000.0
    rc, err = _run_ffmpeg_drained([
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{mid_s:.3f}",
        "-i", video_path,
        "-frames:v", "1",
        "-q:v", "3",
        str(dst),
    ])
    if rc == 0 and dst.exists() and dst.stat().st_size > 200:
        return {"output_path": str(dst), "peak_ms": int(best_ms)}
    raise RuntimeError(f"Failed to extract peak thumbnail: {err[-300:]}")


def _resolve_overlay_media(overlays: Optional[list[dict]], tmp_files: list[Path]) -> tuple[list[Path], list[Path]]:
    """Download/resolve GIF image overlays and SFX/audio track overlays into local paths."""
    import urllib.request

    gif_paths: list[Path] = []
    audio_paths: list[Path] = []
    if not overlays:
        return gif_paths, audio_paths

    sfx_dir: Optional[Path] = None
    try:
        from runtime import resource_dir
        cand = resource_dir(__file__).parent / "sfx"
        sfx_dir = cand if cand.exists() else (resource_dir(__file__) / "sfx")
    except Exception:
        sfx_dir = Path(__file__).resolve().parent.parent / "sfx"

    for item in overlays[:6]:
        if not isinstance(item, dict):
            continue
        otype = str(item.get("type") or "").lower()
        if otype in ("gif", "sticker"):
            url = str(item.get("url") or item.get("path") or "").strip()
            if not url:
                continue
            if url.startswith("http://") or url.startswith("https://"):
                try:
                    ext = ".gif" if ".gif" in url.lower() else ".webp"
                    tmp = Path(tempfile.mktemp(suffix=ext, prefix="gp_ov_"))
                    req = urllib.request.Request(url, headers={"User-Agent": "GamePilot/3.5"})
                    with urllib.request.urlopen(req, timeout=10) as r:
                        tmp.write_bytes(r.read())
                    if tmp.stat().st_size > 200:
                        tmp_files.append(tmp)
                        gif_paths.append(tmp)
                except Exception:
                    continue
            elif Path(url).exists():
                gif_paths.append(Path(url))
        elif otype == "sfx":
            local_p = str(item.get("path") or "").strip()
            preset = str(item.get("preset_id") or "").strip()
            if local_p and Path(local_p).exists():
                audio_paths.append(Path(local_p))
            elif preset and sfx_dir:
                for ext in (".wav", ".mp3", ".ogg"):
                    cand = sfx_dir / f"{preset}{ext}"
                    if cand.exists():
                        audio_paths.append(cand)
                        break
        elif otype == "audio":
            local_p = str(item.get("path") or "").strip()
            url = str(item.get("url") or "").strip()
            if local_p and Path(local_p).exists():
                audio_paths.append(Path(local_p))
            elif url.startswith("http://") or url.startswith("https://"):
                try:
                    tmp = Path(tempfile.mktemp(suffix=".mp3", prefix="gp_aud_"))
                    req = urllib.request.Request(url, headers={"User-Agent": "GamePilot/3.5"})
                    with urllib.request.urlopen(req, timeout=12) as r:
                        tmp.write_bytes(r.read())
                    if tmp.stat().st_size > 500:
                        tmp_files.append(tmp)
                        audio_paths.append(tmp)
                except Exception:
                    continue

    return gif_paths, audio_paths


def render_clip_with_edits(
    video_path: str,
    start_ms: int,
    end_ms: int,
    output_path: str,
    vertical_crop: bool = False,
    crop_x: float = 0.5,
    burn_captions: bool = False,
    caption_style: str = "bold",
    caption_segments: Optional[list[dict]] = None,
    voice_mod: Optional[str] = None,
    transition: str = "cut",
    zoom_peak_s: Optional[float] = None,
    playback_speed: float = 1.0,
    track_volumes: Optional[list[dict]] = None,
    overlays: Optional[list[dict]] = None,
    normalize_audio: bool = False,
    codec: str = "h264",
    quality: str = "original",
    cancel_event: Optional[threading.Event] = None,
    vertical_layout: str = "center",
    trim_start_ms: Optional[int] = None,
    trim_end_ms: Optional[int] = None,
    music_path: Optional[str] = None,
    music_volume: float = 0.25,
    auto_duck_music: bool = True,
    normalize_lufs: bool = False,
    discord_fit: bool = False,
    watermark_text: Optional[str] = None,
    watermark_pos: str = "bottom_right",
    meme_text: Optional[str] = None,
    meme_text_start_s: Optional[float] = None,
) -> dict:
    """Render a clip with full real-time editor / AI-edit settings into playable H.264/HEVC."""
    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    eff_start_ms = max(0, int(trim_start_ms)) if trim_start_ms is not None else max(0, int(start_ms))
    eff_end_ms = int(trim_end_ms) if trim_end_ms is not None else int(end_ms)
    if eff_end_ms <= eff_start_ms:
        eff_end_ms = eff_start_ms + 1000

    start_s = max(0.0, eff_start_ms / 1000.0)
    duration_s = max(0.5, (eff_end_ms - eff_start_ms) / 1000.0)

    vf_parts: list[str] = []
    af_parts: list[str] = []
    ass_tmp: Optional[Path] = None
    overlay_tmp_files: list[Path] = []

    try:
        gif_paths, extra_audio_paths = _resolve_overlay_media(overlays, overlay_tmp_files)
        native_ass_overlays = [
            ov for ov in (overlays or [])
            if isinstance(ov, dict) and str(ov.get("type") or "").lower() in ("meme_text", "badge")
        ]

        valid_music_path: Optional[Path] = None
        if music_path and Path(music_path).is_file():
            valid_music_path = Path(music_path)

        # 1. Gaming-aware 9:16 vertical layout (center / blur_canvas / split_focus)
        v_layout_graph: Optional[str] = None
        if vertical_crop:
            v_filter = _build_vertical_filter(vertical_layout, crop_x=crop_x)
            if ";" in v_filter:
                v_layout_graph = v_filter
            else:
                vf_parts.append(v_filter)

        # 2. Target resolution scaling
        if quality == "1080p" and not vertical_crop:
            vf_parts.append("scale=-2:1080")
        elif quality == "4k":
            vf_parts.append("scale=-2:2160" if not vertical_crop else "scale=2160:-2")

        # 3. Punch-in zoom around peak moment (smooth crop+scale avoids zoompan 30fps stutter)
        if zoom_peak_s is not None and 0.0 <= zoom_peak_s <= duration_s:
            z0 = max(0.0, zoom_peak_s - 0.6)
            z1 = min(duration_s, zoom_peak_s + 1.4)
            vf_parts.append(
                f"crop=w='if(between(t,{z0:.2f},{z1:.2f}),iw/1.22,iw)'"
                f":h='if(between(t,{z0:.2f},{z1:.2f}),ih/1.22,ih)'"
                f":x='(iw-out_w)/2':y='(ih-out_h)/2',scale=iw:ih"
            )

        # 4. Transition styling
        if transition == "fade" and duration_s > 1.2:
            fade_out_start = max(0.5, duration_s - 0.5)
            vf_parts.append(f"fade=t=in:st=0:d=0.4,fade=t=out:st={fade_out_start:.2f}:d=0.5")
            af_parts.append(f"afade=t=in:st=0:d=0.35,afade=t=out:st={fade_out_start:.2f}:d=0.45")
        elif transition == "glitch" and duration_s > 1.0:
            vf_parts.append("rgbashift=rh='if(lt(t,0.35),6,0)':bh='if(lt(t,0.35),-6,0)'")
        elif transition == "zoom" and zoom_peak_s is None and duration_s > 1.0:
            vf_parts.append(
                "crop=w='if(lt(t,0.6),iw/(1+0.25*(1-t/0.6)),iw)'"
                ":h='if(lt(t,0.6),ih/(1+0.25*(1-t/0.6)),ih)'"
                ":x='(iw-out_w)/2':y='(ih-out_h)/2',scale=iw:ih"
            )
        elif transition == "wipe" and duration_s > 1.0:
            vf_parts.append("fade=t=in:st=0:d=0.3")

        # 5. Burn-in ASS captions, watermark, animated meme text, and native badges
        needs_ass = (
            (burn_captions and bool(caption_segments))
            or bool(watermark_text and str(watermark_text).strip())
            or bool(meme_text and str(meme_text).strip())
            or bool(native_ass_overlays)
        )
        if needs_ass:
            ass_tmp = Path(tempfile.mktemp(suffix=".ass", prefix="gp_cap_"))
            meme_start = meme_text_start_s if meme_text_start_s is not None else zoom_peak_s
            wrote_ass = _write_ass_overlays(
                ass_path=ass_tmp,
                clip_start_ms=eff_start_ms,
                clip_end_ms=eff_end_ms,
                vertical=vertical_crop,
                burn_captions=burn_captions,
                caption_style=caption_style,
                caption_segments=caption_segments,
                watermark_text=watermark_text,
                watermark_pos=watermark_pos,
                meme_text=meme_text,
                meme_text_start_s=meme_start,
                native_overlays=native_ass_overlays,
            )
            if wrote_ass:
                vf_parts.append(f"ass='{_escape_ffmpeg_filter_path(ass_tmp)}'")

        # 6. Playback speed
        spd = max(0.5, min(2.0, float(playback_speed or 1.0)))
        if abs(spd - 1.0) > 0.01:
            vf_parts.append(f"setpts={1.0 / spd:.4f}*PTS")
            af_parts.extend(_atempo_chain(spd))

        # 7. Voice Mod preset
        if voice_mod and voice_mod != "none":
            from processing.effects import VOICE_PRESETS
            preset_filter = VOICE_PRESETS.get(voice_mod)
            if not preset_filter:
                raise ValueError(f"Unknown voice preset: {voice_mod}")
            af_parts.append(preset_filter)

        # 8. Audio loudness normalization (dynaudnorm and/or EBU R128 -14 LUFS)
        if normalize_audio:
            af_parts.append("dynaudnorm=f=150:g=15:p=0.92:m=6.0")
        if normalize_lufs:
            af_parts.append("loudnorm=I=-14:TP=-1.5:LRA=11")

        # 9. Multi-track audio mixing, background music ducking & overlays via filter_complex
        active_tracks = [
            t for t in (track_volumes or [])
            if not t.get("muted", False) and float(t.get("volume", 1.0)) > 0.001
        ]
        avail_streams = probe_audio_streams(video_path)
        valid_tracks = [t for t in active_tracks if 0 <= int(t.get("index", 0)) < len(avail_streams)]

        use_multi_mix = len(valid_tracks) >= 1 and len(avail_streams) >= 1 and bool(track_volumes)
        use_filter_complex = (
            use_multi_mix
            or bool(gif_paths)
            or bool(extra_audio_paths)
            or (v_layout_graph is not None)
            or (valid_music_path is not None)
        )

        eff_dur_s = max(1.0, duration_s / spd)
        audio_bitrate_k = 96 if discord_fit else 192
        target_video_kbps: Optional[int] = None
        if discord_fit:
            raw_kbps = (9.2 * 8192.0 / eff_dur_s) - 96.0
            target_video_kbps = max(200, min(8000, int(raw_kbps)))

        last_err: Optional[Exception] = None
        for enc_args in _video_encoder_candidates(
            codec,
            high_quality=not discord_fit,
            target_video_kbps=target_video_kbps,
        ):
            cmd = [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
                "-ss", f"{start_s:.3f}",
                "-t", f"{duration_s:.3f}",
                "-i", video_path,
            ]

            if use_filter_complex:
                fc_lines: list[str] = []
                next_input_idx = 1

                # Add GIF overlay inputs (looped so short GIFs play cleanly over the clip)
                gif_input_indices: list[int] = []
                for gp in gif_paths[:2]:
                    cmd.extend(["-ignore_loop", "0", "-i", str(gp)])
                    gif_input_indices.append(next_input_idx)
                    next_input_idx += 1

                # Add SFX / audio overlay inputs
                extra_audio_indices: list[int] = []
                for ap in extra_audio_paths[:2]:
                    cmd.extend(["-i", str(ap)])
                    extra_audio_indices.append(next_input_idx)
                    next_input_idx += 1

                # Add optional background music input (looped so shorter tracks cover the clip)
                music_input_idx: Optional[int] = None
                if valid_music_path is not None:
                    cmd.extend(["-stream_loop", "-1", "-i", str(valid_music_path)])
                    music_input_idx = next_input_idx
                    next_input_idx += 1

                # Video chain
                cur_v = "[0:v:0]"
                if v_layout_graph is not None:
                    fc_lines.append(f"{cur_v}{v_layout_graph}[vlay]")
                    cur_v = "[vlay]"

                if vf_parts:
                    fc_lines.append(f"{cur_v}{','.join(vf_parts)}[vbase]")
                    cur_v = "[vbase]"

                for g_pos, g_idx in enumerate(gif_input_indices):
                    fc_lines.append(f"[{g_idx}:v]scale=220:-1[gif{g_pos}]")
                    y_off = 24 + g_pos * 180
                    out_v = f"[vov{g_pos}]"
                    fc_lines.append(f"{cur_v}[gif{g_pos}]overlay=W-w-24:{y_off}:shortest=1{out_v}")
                    cur_v = out_v

                video_map = "0:v:0" if cur_v == "[0:v:0]" else cur_v

                # Audio chain
                mix_inputs: list[str] = []
                if use_multi_mix:
                    for pos, tr in enumerate(valid_tracks):
                        idx = int(tr["index"])
                        vol = max(0.0, min(4.0, float(tr.get("volume", 1.0))))
                        fc_lines.append(f"[0:a:{idx}]volume={vol:.3f}[a{pos}]")
                        mix_inputs.append(f"[a{pos}]")
                elif avail_streams:
                    fc_lines.append("[0:a:0]anull[a0]")
                    mix_inputs.append("[a0]")

                for e_pos, e_idx in enumerate(extra_audio_indices):
                    fc_lines.append(f"[{e_idx}:a]volume=0.55[ea{e_pos}]")
                    mix_inputs.append(f"[ea{e_pos}]")

                audio_map: Optional[str] = None
                if len(mix_inputs) > 1:
                    fc_lines.append(
                        f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:normalize=0[amix]"
                    )
                    audio_map = "[amix]"
                elif len(mix_inputs) == 1:
                    audio_map = mix_inputs[0]

                # Background music mixing + optional sidechaincompress auto-ducking (~12 dB)
                if music_input_idx is not None:
                    mvol = max(0.0, min(2.0, float(music_volume)))
                    if audio_map is not None:
                        fc_lines.append(
                            f"{audio_map}aformat=sample_rates=48000:channel_layouts=stereo[main_fmt]"
                        )
                        fc_lines.append(
                            f"[{music_input_idx}:a]atrim=0:{duration_s:.3f},asetpts=PTS-STARTPTS,"
                            f"volume={mvol:.3f},aformat=sample_rates=48000:channel_layouts=stereo[mus_fmt]"
                        )
                        if auto_duck_music:
                            fc_lines.append("[main_fmt]asplit=2[main_mix][main_sc]")
                            fc_lines.append(
                                "[mus_fmt][main_sc]sidechaincompress="
                                "threshold=0.03:ratio=6:attack=25:release=300:makeup=1[mus_duck]"
                            )
                            fc_lines.append(
                                "[main_mix][mus_duck]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[amus_out]"
                            )
                        else:
                            fc_lines.append(
                                "[main_fmt][mus_fmt]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[amus_out]"
                            )
                        audio_map = "[amus_out]"
                    else:
                        fc_lines.append(
                            f"[{music_input_idx}:a]atrim=0:{duration_s:.3f},asetpts=PTS-STARTPTS,"
                            f"volume={mvol:.3f},aformat=sample_rates=48000:channel_layouts=stereo[amus_out]"
                        )
                        audio_map = "[amus_out]"

                if audio_map and af_parts:
                    fc_lines.append(f"{audio_map}{','.join(af_parts)}[aout]")
                    audio_map = "[aout]"

                cmd.extend(["-filter_complex", ";".join(fc_lines), "-map", video_map])
                if audio_map:
                    cmd.extend(["-map", audio_map])
            else:
                cmd.extend(["-map", "0:v:0", "-map", "0:a:0?"])
                if vf_parts:
                    cmd.extend(["-vf", ",".join(vf_parts)])
                if af_parts and avail_streams:
                    cmd.extend(["-af", ",".join(af_parts)])

            cmd.extend([
                *enc_args,
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", f"{audio_bitrate_k}k",
                "-movflags", "+faststart",
                str(dst),
            ])

            rc, stderr_out = _run_ffmpeg_drained(cmd, cancel_event=cancel_event)
            if rc == 0 and dst.exists() and dst.stat().st_size > 1000:
                return {
                    "output_path": str(dst),
                    "duration_ms": int((duration_s / spd) * 1000),
                    "format": "mp4",
                }
            last_err = RuntimeError(f"ffmpeg ({enc_args[1]}) rc={rc}: {stderr_out[-350:]}")

        raise RuntimeError(f"Render failed: {last_err}")
    finally:
        if ass_tmp is not None:
            ass_tmp.unlink(missing_ok=True)
        for tf in overlay_tmp_files:
            tf.unlink(missing_ok=True)


async def extract_clip(
    video_path: str,
    start_ms: int,
    end_ms: int,
    output_path: Optional[str] = None,
    fmt: str = "mp4",
    vertical_crop: bool = False,
    crop_x: float = 0.5,
    burn_captions: bool = False,
    caption_style: str = "bold",
    caption_segments: Optional[list[dict]] = None,
    voice_mod: Optional[str] = None,
    transition: str = "cut",
    zoom_peak_s: Optional[float] = None,
    playback_speed: float = 1.0,
    track_volumes: Optional[list[dict]] = None,
    overlays: Optional[list[dict]] = None,
    codec: str = "h264",
    quality: str = "original",
    normalize_audio: bool = False,
    vertical_layout: str = "center",
    trim_start_ms: Optional[int] = None,
    trim_end_ms: Optional[int] = None,
    music_path: Optional[str] = None,
    music_volume: float = 0.25,
    auto_duck_music: bool = True,
    normalize_lufs: bool = False,
    discord_fit: bool = False,
    watermark_text: Optional[str] = None,
    watermark_pos: str = "bottom_right",
    meme_text: Optional[str] = None,
    meme_text_start_s: Optional[float] = None,
) -> dict:
    """Extract/export a clip with optional effects, captions, overlays, music ducking, and multi-track audio mix."""
    src = Path(video_path)
    target = output_path or str(src.parent / f"{src.stem}_clip_{start_ms}_{end_ms}.{fmt}")
    return await asyncio.to_thread(
        render_clip_with_edits,
        video_path=video_path,
        start_ms=start_ms,
        end_ms=end_ms,
        output_path=target,
        vertical_crop=vertical_crop,
        crop_x=crop_x,
        burn_captions=burn_captions,
        caption_style=caption_style,
        caption_segments=caption_segments,
        voice_mod=voice_mod,
        transition=transition,
        zoom_peak_s=zoom_peak_s,
        playback_speed=playback_speed,
        track_volumes=track_volumes,
        overlays=overlays,
        normalize_audio=normalize_audio,
        codec=codec,
        quality=quality,
        vertical_layout=vertical_layout,
        trim_start_ms=trim_start_ms,
        trim_end_ms=trim_end_ms,
        music_path=music_path,
        music_volume=music_volume,
        auto_duck_music=auto_duck_music,
        normalize_lufs=normalize_lufs,
        discord_fit=discord_fit,
        watermark_text=watermark_text,
        watermark_pos=watermark_pos,
        meme_text=meme_text,
        meme_text_start_s=meme_text_start_s,
    )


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
