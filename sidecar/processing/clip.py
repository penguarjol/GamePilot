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


_DEFAULT_SPEAKER_COLORS: dict[str, str] = {
    "speaker_1": "#22d3ee",
    "speaker_2": "#facc15",
    "speaker_3": "#4ade80",
    "speaker_4": "#fb7185",
}
_DEFAULT_SPEAKER_PALETTE: list[str] = [
    "#22d3ee",
    "#facc15",
    "#4ade80",
    "#fb7185",
]


def _hex_to_ass_color(hex_color: str) -> str:
    """Convert '#RRGGBB' (or 'RRGGBB'/'#RGB') to ASS color format '&H00BBGGRR&'."""
    raw = str(hex_color or "").strip().lstrip("#")
    if len(raw) == 3 and all(c in "0123456789abcdefABCDEF" for c in raw):
        raw = "".join(c * 2 for c in raw)
    if len(raw) != 6 or not all(c in "0123456789abcdefABCDEF" for c in raw):
        return "&H00FFFFFF&"
    rr = raw[0:2].upper()
    gg = raw[2:4].upper()
    bb = raw[4:6].upper()
    return f"&H00{bb}{gg}{rr}&"


def _build_speaker_color_map(speaker_profiles: Optional[list[dict]] = None) -> dict[str, str]:
    cmap: dict[str, str] = {
        sid: _hex_to_ass_color(hx)
        for sid, hx in _DEFAULT_SPEAKER_COLORS.items()
    }
    for prof in speaker_profiles or []:
        if not isinstance(prof, dict):
            continue
        sid = str(prof.get("speaker_id") or "").strip()
        color = str(prof.get("color") or "").strip()
        if sid and color:
            cmap[sid] = _hex_to_ass_color(color)
    return cmap


def _speaker_ass_prefix(speaker_id: Optional[str], color_map: dict[str, str]) -> str:
    sid = str(speaker_id or "").strip()
    if not sid:
        return ""
    ass_col = color_map.get(sid)
    if not ass_col:
        m = re.search(r"(\d+)$", sid)
        idx = (int(m.group(1)) - 1) % len(_DEFAULT_SPEAKER_PALETTE) if m else (sum(ord(c) for c in sid) % len(_DEFAULT_SPEAKER_PALETTE))
        ass_col = _hex_to_ass_color(_DEFAULT_SPEAKER_PALETTE[idx])
    return f"{{\\c{ass_col}}}"


def _write_ass_subtitles(
    segments: list[dict],
    clip_start_ms: int,
    clip_end_ms: int,
    style: str,
    ass_path: Path,
    speaker_profiles: Optional[list[dict]] = None,
) -> bool:
    """Write a styled ASS subtitle file relative to clip start (0:00), with optional speaker color-coding."""
    clip_start_s = clip_start_ms / 1000.0
    clip_dur_s = max(1.0, (clip_end_ms - clip_start_ms) / 1000.0)
    speaker_colors = _build_speaker_color_map(speaker_profiles)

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
        spk_prefix = _speaker_ass_prefix(seg.get("speaker_id"), speaker_colors)
        if style == "hormozi":
            words = safe.split()
            if len(words) > 2:
                chunk_dur = (s1 - s0) / len(words)
                for idx, w in enumerate(words):
                    ws0 = s0 + idx * chunk_dur
                    ws1 = min(s1, ws0 + chunk_dur)
                    events.append(f"Dialogue: 0,{_fmt_ass_time(ws0)},{_fmt_ass_time(ws1)},Default,,0,0,0,,{spk_prefix}{w.upper()}")
                continue
            safe = safe.upper()
        events.append(f"Dialogue: 0,{_fmt_ass_time(s0)},{_fmt_ass_time(s1)},Default,,0,0,0,,{spk_prefix}{safe}")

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


def _ass_effect_tag(effect: Optional[str], dur_s: float, default_anim: str) -> str:
    eff = str(effect or "").strip().lower()
    if not eff:
        return default_anim
    if eff == "none":
        return ""
    if eff == "pop_in":
        return r"\fscx55\fscy55\t(0,140,\fscx114\fscy114)\t(140,240,\fscx100\fscy100)\fad(40,120)"
    if eff == "fade_out":
        fo = max(120, min(600, int(dur_s * 400)))
        return f"\\fad(0,{fo})"
    if eff == "fade_inout":
        fi = max(80, min(350, int(dur_s * 250)))
        fo = max(120, min(500, int(dur_s * 350)))
        return f"\\fad({fi},{fo})"
    if eff == "shake":
        return r"\t(0,70,\frz5)\t(70,140,\frz-5)\t(140,210,\frz4)\t(210,280,\frz-4)\t(280,350,\frz3)\t(350,420,\frz0)"
    if eff == "spin":
        spin_ms = max(400, int(dur_s * 1000))
        return f"\\t(0,{spin_ms},\\frz360)"
    if eff == "explosion":
        return (
            r"\fscx155\fscy155\t(0,120,\fscx95\fscy95)\t(120,220,\fscx100\fscy100)"
            r"\t(0,75,\frz6)\t(75,150,\frz-6)\t(150,225,\frz0)\fad(20,220)"
        )
    return default_anim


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
    speaker_profiles: Optional[list[dict]] = None,
) -> bool:
    """Write a unified ASS file containing color-coded captions, watermark, animated meme text, and reaction badges."""
    from processing.native_assets import get_badge_preset, get_meme_text_preset

    clip_start_s = clip_start_ms / 1000.0
    clip_dur_s = max(1.0, (clip_end_ms - clip_start_ms) / 1000.0)
    res_x, res_y = (1080, 1920) if vertical else (1280, 720)
    cap_margin_v = 220 if vertical else 42
    meme_margin_v = 250 if vertical else 64
    speaker_colors = _build_speaker_color_map(speaker_profiles)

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
            spk_prefix = _speaker_ass_prefix(seg.get("speaker_id"), speaker_colors)
            if caption_style == "hormozi":
                words = safe.split()
                if len(words) > 2:
                    chunk_dur = (s1 - s0) / len(words)
                    for idx, w in enumerate(words):
                        ws0 = s0 + idx * chunk_dur
                        ws1 = min(s1, ws0 + chunk_dur)
                        events.append(f"Dialogue: 0,{_fmt_ass_time(ws0)},{_fmt_ass_time(ws1)},Default,,0,0,0,,{spk_prefix}{w.upper()}")
                    continue
                safe = safe.upper()
            events.append(f"Dialogue: 0,{_fmt_ass_time(s0)},{_fmt_ass_time(s1)},Default,,0,0,0,,{spk_prefix}{safe}")

    if watermark_text and str(watermark_text).strip():
        safe_wm = _sanitize_ass_text(str(watermark_text).strip())
        events.append(f"Dialogue: 1,0:00:00.00,{_fmt_ass_time(clip_dur_s)},Watermark,,0,0,0,,{safe_wm}")

    def _pos_tag(x_val: Optional[float], y_val: Optional[float], default_x: float, default_y: float) -> str:
        if x_val is None and y_val is None:
            return ""
        nx = max(0.0, min(1.0, float(x_val if x_val is not None else default_x)))
        ny = max(0.0, min(1.0, float(y_val if y_val is not None else default_y)))
        px = int(round(nx * res_x))
        py = int(round(ny * res_y))
        return f"\\an5\\pos({px},{py})"

    def _append_meme_event(
        raw_text: str,
        start_override: Optional[float],
        dur_s: float = 1.8,
        x_val: Optional[float] = None,
        y_val: Optional[float] = None,
        scale_val: Optional[float] = None,
        effect: Optional[str] = None,
    ) -> None:
        preset = get_meme_text_preset(raw_text)
        m_start = float(start_override) if start_override is not None else min(0.35, clip_dur_s * 0.15)
        m_start = max(0.0, min(max(0.0, clip_dur_s - 0.3), m_start))
        m_end = min(clip_dur_s, max(m_start + 0.35, m_start + dur_s))
        default_anim = (
            r"\fscx145\fscy145\t(0,140,\fscx96\fscy96)\t(140,240,\fscx100\fscy100)\fad(50,180)"
            if preset.get("animation") == "slam"
            else r"\fscx60\fscy60\t(0,150,\fscx112\fscy112)\t(150,260,\fscx100\fscy100)\fad(60,180)"
        )
        anim = _ass_effect_tag(effect, m_end - m_start, default_anim)
        base_fs = int(preset.get("font_size", 76))
        if scale_val is not None:
            sc = max(0.08, min(0.85, float(scale_val)))
            base_fs = max(24, min(180, int(round(base_fs * (sc / 0.25)))))
        pos_part = _pos_tag(x_val, y_val, 0.5, 0.16)
        color_tag = f"{pos_part}\\c{preset['ass_primary']}\\3c{preset['ass_outline']}\\fs{base_fs}"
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
        x_val = float(ov["x"]) if ov.get("x") is not None else None
        y_val = float(ov["y"]) if ov.get("y") is not None else None
        sc_val = float(ov["scale"]) if ov.get("scale") is not None else None
        eff_val = str(ov.get("effect") or "").strip() or None
        if otype == "meme_text":
            txt = str(ov.get("text") or ov.get("preset_id") or "").strip()
            if txt:
                _append_meme_event(
                    txt,
                    t0_f,
                    dur_s=dur_f,
                    x_val=x_val,
                    y_val=y_val,
                    scale_val=sc_val,
                    effect=eff_val,
                )
        elif otype == "badge":
            bid = str(ov.get("preset_id") or ov.get("badge_id") or ov.get("text") or "").strip()
            badge = get_badge_preset(bid)
            if badge:
                b_start = max(0.0, min(max(0.0, clip_dur_s - 0.3), t0_f if t0_f is not None else 0.4))
                b_end = min(clip_dur_s, max(b_start + 0.4, b_start + dur_f))
                safe_b = _sanitize_ass_text(badge["display_text"])
                default_badge_anim = r"\fscx70\fscy70\t(0,140,\fscx105\fscy105)\t(140,220,\fscx100\fscy100)\fad(60,160)"
                anim = _ass_effect_tag(eff_val, b_end - b_start, default_badge_anim)
                pos_part = _pos_tag(x_val, y_val, 0.85, 0.12)
                fs_part = ""
                if sc_val is not None:
                    sc = max(0.08, min(0.85, sc_val))
                    fs_part = f"\\fs{max(20, min(120, int(round(40 * (sc / 0.25)))))}"
                tag = f"{pos_part}\\c{badge['ass_primary']}\\4c{badge['ass_back']}{fs_part}{anim}"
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


_SFX_ALIASES: dict[str, str] = {
    "ding": "ding_notification",
    "boom": "vine_boom",
    "whoosh": "whoosh_fast",
    "cheer": "crowd_cheer",
    "hit": "impact_hit",
    "buzzer": "buzzer_wrong",
    "glass": "glass_break",
    "suspense": "suspense_hit",
    "drum": "drum_roll",
    "hitmarker": "mlg_hitmarker",
}


def _sfx_directory() -> Path:
    try:
        from runtime import resource_dir
        cand = resource_dir(__file__).parent / "sfx"
        if cand.exists():
            return cand
        cand2 = resource_dir(__file__) / "sfx"
        if cand2.exists():
            return cand2
    except Exception:
        pass
    return Path(__file__).resolve().parent.parent / "sfx"


def _synthesize_procedural_sfx(sfx_name: str, tmp_files: list[Path]) -> Path:
    """Synthesize a punchy procedural 48kHz PCM WAV for built-in SFX presets when not bundled on disk."""
    import wave
    import numpy as np

    key = str(sfx_name or "").strip().lower()
    sr = 48000
    rng = np.random.default_rng(42)

    if key == "explosion":
        dur = 0.95
        t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
        freq = 115.0 * np.exp(-t * 4.5) + 26.0
        phase = 2.0 * np.pi * np.cumsum(freq) / sr
        sub = np.sin(phase) * np.exp(-t * 3.4) * 0.78
        noise = rng.standard_normal(t.shape).astype(np.float32)
        # Simple 1-pole lowpass moving average for heavy boom rumble
        kernel = np.ones(18, dtype=np.float32) / 18.0
        rumble = np.convolve(noise, kernel, mode="same") * np.exp(-t * 2.8) * 0.75
        crack = noise * np.exp(-t * 16.0) * 0.45
        sig = np.tanh((sub + rumble + crack) * 1.45) * 0.9
    elif key == "mlg_hitmarker":
        dur = 0.085
        t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
        env = np.exp(-t * 65.0)
        tone = (np.sin(2.0 * np.pi * 1850.0 * t) + 0.6 * np.sin(2.0 * np.pi * 3700.0 * t)) * env
        click = rng.standard_normal(t.shape).astype(np.float32) * np.exp(-t * 140.0) * 0.55
        sig = np.clip((tone + click) * 0.75, -0.95, 0.95)
    elif key == "bruh":
        dur = 0.55
        t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
        f0 = 148.0 - 52.0 * (t / dur)
        phase = 2.0 * np.pi * np.cumsum(f0) / sr
        env = np.minimum(1.0, t / 0.03) * np.exp(-np.maximum(0.0, t - 0.18) * 4.5)
        sig = (
            0.55 * np.sin(phase)
            + 0.30 * np.sin(2.0 * phase)
            + 0.15 * np.sin(3.0 * phase)
        ) * env * 0.85
    elif key == "sad_violin":
        dur = 1.35
        t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
        # Two-note descending melancholic vibrato
        base_f = np.where(t < 0.65, 440.0, 392.0)
        vib = 1.0 + 0.012 * np.sin(2.0 * np.pi * 5.8 * t)
        phase = 2.0 * np.pi * np.cumsum(base_f * vib) / sr
        env = np.minimum(1.0, t / 0.12) * np.exp(-np.maximum(0.0, t - 0.95) * 4.2)
        sig = (
            0.60 * np.sin(phase)
            + 0.25 * np.sin(2.0 * phase)
            + 0.12 * np.sin(3.0 * phase)
        ) * env * 0.72
    else:
        # Punchy 808 vine_boom / generic impact fallback
        dur = 0.75
        t = np.linspace(0.0, dur, int(sr * dur), endpoint=False, dtype=np.float32)
        freq = 95.0 * np.exp(-t * 5.2) + 30.0
        phase = 2.0 * np.pi * np.cumsum(freq) / sr
        env = np.minimum(1.0, t / 0.008) * np.exp(-t * 3.8)
        sig = np.tanh(np.sin(phase) * 1.6) * env * 0.88

    pcm = np.clip(sig * 32767.0, -32767, 32767).astype(np.int16)
    tmp = Path(tempfile.mktemp(suffix=".wav", prefix=f"gp_sfx_{re.sub(r'[^a-z0-9_]+', '', key)[:12]}_"))
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    tmp_files.append(tmp)
    return tmp


def _resolve_or_synthesize_sfx(sfx_ref: str, tmp_files: list[Path]) -> Optional[Path]:
    """Resolve an SFX path or preset name from disk/bundled sfx/, or synthesize a procedural WAV."""
    raw = str(sfx_ref or "").strip()
    if not raw or raw.lower() == "none":
        return None
    direct = Path(raw)
    if direct.is_file():
        return direct

    sfx_dir = _sfx_directory()
    stem = raw.lower().replace(" ", "_").replace("-", "_")
    candidates = [stem]
    if stem in _SFX_ALIASES:
        candidates.append(_SFX_ALIASES[stem])

    for cand_stem in candidates:
        for ext in (".wav", ".mp3", ".ogg"):
            cand = sfx_dir / f"{cand_stem}{ext}"
            if cand.is_file():
                return cand

    return _synthesize_procedural_sfx(stem, tmp_files)


def _probe_video_dimensions(video_path: str) -> tuple[int, int]:
    try:
        import cv2
        cap = cv2.VideoCapture(video_path)
        try:
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            return (w if w > 0 else 1280, h if h > 0 else 720)
        finally:
            cap.release()
    except Exception:
        return (1280, 720)


def _probe_video_width(video_path: str) -> int:
    return _probe_video_dimensions(video_path)[0]


def _build_camera_shake_filter(
    shake_windows: list[tuple[float, float]],
    target_w: int,
    target_h: int,
) -> str:
    """Build a smooth damped After-Effects-style camera impact shake filter preserving output resolution."""
    x_terms = [
        f"if(between(t,{s:.3f},{e:.3f}),(iw*0.025)*exp(-(t-{s:.3f})*7)*sin((t-{s:.3f})*55),0)"
        for s, e in shake_windows
    ]
    y_terms = [
        f"if(between(t,{s:.3f},{e:.3f}),(ih*0.025)*exp(-(t-{s:.3f})*7)*cos((t-{s:.3f})*47),0)"
        for s, e in shake_windows
    ]
    x_expr = "(iw-out_w)/2+" + "+".join(x_terms)
    y_expr = "(ih-out_h)/2+" + "+".join(y_terms)
    tw = max(64, (int(target_w) // 2) * 2)
    th = max(64, (int(target_h) // 2) * 2)
    return (
        f"crop=w='trunc(iw*0.94/2)*2':h='trunc(ih*0.94/2)*2'"
        f":x='max(0,min(iw-out_w,{x_expr}))'"
        f":y='max(0,min(ih-out_h,{y_expr}))',"
        f"scale={tw}:{th}:flags=lanczos"
    )


def _resolve_overlay_specs(
    overlays: Optional[list[dict]],
    duration_s: float,
    tmp_files: list[Path],
) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """Resolve visual overlays, timed SFX/audio overlays, animated/local VFX overlays, and glitch_hit windows."""
    import urllib.request
    from processing.vfx import (
        ATTACHABLE_VFX_EFFECTS,
        CAMERA_SHAKE_VFX_IDS,
        FULL_FRAME_VFX_IDS,
        generate_animated_vfx_mov,
        get_vfx_preset,
    )

    visual_specs: list[dict] = []
    audio_specs: list[dict] = []
    vfx_specs: list[dict] = []
    glitch_specs: list[dict] = []
    if not overlays:
        return visual_specs, audio_specs, vfx_specs, glitch_specs

    vfx_cache: dict[tuple[str, float], Path] = {}

    def _get_vfx_mov(preset_id: str, vfx_dur_s: float) -> Path:
        dur_key = round(max(0.20, min(6.0, float(vfx_dur_s))), 2)
        cache_key = (preset_id, dur_key)
        if cache_key not in vfx_cache:
            vfx_cache[cache_key] = generate_animated_vfx_mov(
                preset_id=preset_id,
                tmp_files=tmp_files,
                duration_s=dur_key,
            )
        return vfx_cache[cache_key]

    visual_idx = 0
    for item in overlays[:12]:
        if not isinstance(item, dict):
            continue
        otype = str(item.get("type") or "").lower()
        start_val = float(item.get("start_s")) if item.get("start_s") is not None else 0.0
        start_val = max(0.0, min(max(0.0, duration_s - 0.1), start_val))
        raw_dur = item.get("duration_s")
        dur_val = float(raw_dur) if raw_dur is not None else max(0.5, duration_s - start_val)
        end_val = min(duration_s, max(start_val + 0.2, start_val + max(0.2, dur_val)))
        effect = str(item.get("effect") or "none").strip().lower() or "none"

        default_x = 0.82 if otype in ("gif", "sticker") else (0.5 if otype in ("meme_text", "vfx") else 0.85)
        default_y = min(0.85, 0.18 + visual_idx * 0.22) if otype in ("gif", "sticker") else (0.5 if otype == "vfx" else 0.16)
        x_norm = max(0.0, min(1.0, float(item.get("x")) if item.get("x") is not None else default_x))
        y_norm = max(0.0, min(1.0, float(item.get("y")) if item.get("y") is not None else default_y))
        max_scale = 1.0 if otype == "vfx" else 0.85
        scale_norm = max(0.08, min(max_scale, float(item.get("scale")) if item.get("scale") is not None else 0.22))

        if otype in ("gif", "sticker"):
            url = str(item.get("url") or item.get("path") or "").strip()
            resolved_path: Optional[Path] = None
            if url.startswith("http://") or url.startswith("https://"):
                try:
                    low = url.lower()
                    ext = ".gif" if ".gif" in low else (".png" if ".png" in low else ".webp")
                    tmp = Path(tempfile.mktemp(suffix=ext, prefix="gp_ov_"))
                    req = urllib.request.Request(url, headers={"User-Agent": "GamePilot/3.5.1"})
                    with urllib.request.urlopen(req, timeout=10) as r:
                        tmp.write_bytes(r.read())
                    if tmp.stat().st_size > 200:
                        tmp_files.append(tmp)
                        resolved_path = tmp
                except Exception:
                    resolved_path = None
            elif url and Path(url).is_file():
                resolved_path = Path(url)

            if resolved_path is not None:
                visual_specs.append({
                    "path": resolved_path,
                    "x": x_norm,
                    "y": y_norm,
                    "scale": scale_norm,
                    "start_s": start_val,
                    "end_s": end_val,
                    "duration_s": max(0.2, end_val - start_val),
                    "effect": effect,
                })
                visual_idx += 1

        elif otype == "vfx":
            raw_preset = str(item.get("vfx_preset") or item.get("preset_id") or "explosion").strip().lower()
            preset_id = raw_preset.replace("-", "_").replace(" ", "_") or "explosion"
            preset_meta = get_vfx_preset(preset_id) or {}
            vfx_dur = (
                max(0.2, float(raw_dur))
                if raw_dur is not None
                else float(preset_meta.get("default_duration_s", 0.85))
            )
            vfx_end = min(duration_s, max(start_val + 0.2, start_val + vfx_dur))
            actual_dur = max(0.2, vfx_end - start_val)
            cam_shake = (
                bool(item.get("camera_shake"))
                if item.get("camera_shake") is not None
                else (preset_id in CAMERA_SHAKE_VFX_IDS)
            )

            if preset_id == "glitch_hit":
                glitch_specs.append({
                    "start_s": start_val,
                    "end_s": vfx_end,
                    "camera_shake": cam_shake,
                })
            else:
                is_full = preset_id in FULL_FRAME_VFX_IDS
                vx = max(0.0, min(1.0, float(item.get("x")) if item.get("x") is not None else 0.5))
                vy = max(0.0, min(1.0, float(item.get("y")) if item.get("y") is not None else 0.5))
                default_vfx_scale = 1.0 if is_full else float(preset_meta.get("default_scale", 0.42))
                vscale = max(
                    0.08,
                    min(1.0, float(item.get("scale")) if item.get("scale") is not None else default_vfx_scale),
                )
                vfx_specs.append({
                    "path": _get_vfx_mov(preset_id, actual_dur),
                    "preset_id": preset_id,
                    "x": vx,
                    "y": vy,
                    "scale": vscale,
                    "start_s": start_val,
                    "end_s": vfx_end,
                    "full_frame": bool(is_full and vscale >= 0.99),
                    "shake": preset_id == "explosion",
                    "camera_shake": cam_shake,
                    "colorkey_black": False,
                })

        elif otype == "local_vfx":
            raw_path = str(item.get("path") or item.get("url") or "").strip()
            if raw_path and Path(raw_path).is_file():
                vpath = Path(raw_path)
                ext = vpath.suffix.lower()
                vfx_dur = (
                    max(0.2, float(raw_dur))
                    if raw_dur is not None
                    else min(4.0, max(0.5, duration_s - start_val))
                )
                vfx_end = min(duration_s, max(start_val + 0.2, start_val + vfx_dur))
                vx = max(0.0, min(1.0, float(item.get("x")) if item.get("x") is not None else 0.5))
                vy = max(0.0, min(1.0, float(item.get("y")) if item.get("y") is not None else 0.5))
                vscale = max(
                    0.08,
                    min(1.0, float(item.get("scale")) if item.get("scale") is not None else 0.55),
                )
                blend_mode = str(item.get("blend_mode") or "auto").strip().lower()
                use_colorkey = (blend_mode == "colorkey") or (blend_mode == "auto" and ext == ".mp4")
                cam_shake = bool(item.get("camera_shake")) if item.get("camera_shake") is not None else False
                vfx_specs.append({
                    "path": vpath,
                    "preset_id": f"local_vfx:{vpath.stem}",
                    "x": vx,
                    "y": vy,
                    "scale": vscale,
                    "start_s": start_val,
                    "end_s": vfx_end,
                    "full_frame": bool(vscale >= 0.99),
                    "shake": False,
                    "camera_shake": cam_shake,
                    "colorkey_black": use_colorkey,
                    "is_local_vfx": True,
                })

        elif otype == "sfx":
            local_p = str(item.get("path") or "").strip()
            preset = str(item.get("preset_id") or item.get("sfx") or "").strip()
            vol = max(0.05, min(2.0, float(item.get("volume", 0.70))))
            resolved_sfx = _resolve_or_synthesize_sfx(local_p or preset, tmp_files)
            if resolved_sfx is not None:
                audio_specs.append({"path": resolved_sfx, "start_s": start_val, "volume": vol})

        elif otype == "audio":
            local_p = str(item.get("path") or "").strip()
            url = str(item.get("url") or "").strip()
            vol = max(0.05, min(2.0, float(item.get("volume", 0.55))))
            if local_p and Path(local_p).is_file():
                audio_specs.append({"path": Path(local_p), "start_s": start_val, "volume": vol})
            elif url.startswith("http://") or url.startswith("https://"):
                try:
                    tmp = Path(tempfile.mktemp(suffix=".mp3", prefix="gp_aud_"))
                    req = urllib.request.Request(url, headers={"User-Agent": "GamePilot/3.5.1"})
                    with urllib.request.urlopen(req, timeout=12) as r:
                        tmp.write_bytes(r.read())
                    if tmp.stat().st_size > 500:
                        tmp_files.append(tmp)
                        audio_specs.append({"path": tmp, "start_s": start_val, "volume": vol})
                except Exception:
                    pass

        # Effect-attached Visual VFX on GIF/Sticker/Text/Badge overlays
        if otype not in ("vfx", "local_vfx"):
            if effect in ATTACHABLE_VFX_EFFECTS:
                eff_meta = get_vfx_preset(effect) or {}
                eff_dur = float(eff_meta.get("default_duration_s", 0.75))
                eff_end = min(duration_s, max(start_val + 0.2, start_val + eff_dur))
                actual_eff_dur = max(0.2, eff_end - start_val)
                is_full = effect in FULL_FRAME_VFX_IDS
                cam_shake = (
                    bool(item.get("camera_shake"))
                    if item.get("camera_shake") is not None
                    else (effect in CAMERA_SHAKE_VFX_IDS)
                )
                vfx_specs.append({
                    "path": _get_vfx_mov(effect, actual_eff_dur),
                    "preset_id": effect,
                    "x": 0.5 if is_full else x_norm,
                    "y": 0.5 if is_full else y_norm,
                    "scale": 1.0 if is_full else min(0.85, max(0.30, scale_norm * 1.45)),
                    "start_s": start_val,
                    "end_s": eff_end,
                    "full_frame": is_full,
                    "shake": effect == "explosion",
                    "camera_shake": cam_shake,
                    "colorkey_black": False,
                })
            elif effect == "glitch_hit":
                cam_shake = (
                    bool(item.get("camera_shake"))
                    if item.get("camera_shake") is not None
                    else True
                )
                glitch_specs.append({
                    "start_s": start_val,
                    "end_s": min(duration_s, max(start_val + 0.2, start_val + 0.45)),
                    "camera_shake": cam_shake,
                })

        # Paired SFX on ANY overlay (gif, sticker, meme_text, badge, vfx, etc.)
        paired_sfx = str(item.get("paired_sfx") or "").strip()
        if paired_sfx and paired_sfx.lower() != "none":
            sfx_path = _resolve_or_synthesize_sfx(paired_sfx, tmp_files)
            if sfx_path is not None:
                sfx_vol = max(0.05, min(2.0, float(item.get("sfx_volume", 0.75))))
                audio_specs.append({
                    "path": sfx_path,
                    "start_s": start_val,
                    "volume": sfx_vol,
                })

    return visual_specs[:6], audio_specs[:8], vfx_specs[:6], glitch_specs[:6]


def _resolve_overlay_media(overlays: Optional[list[dict]], tmp_files: list[Path]) -> tuple[list[Path], list[Path]]:
    """Backwards-compatible wrapper returning (visual_paths, audio_paths)."""
    vis, aud, _, _ = _resolve_overlay_specs(overlays, duration_s=60.0, tmp_files=tmp_files)
    return [v["path"] for v in vis], [a["path"] for a in aud]


def _visual_input_args(path: Path, one_shot: bool = False) -> list[str]:
    ext = path.suffix.lower()
    if ext == ".gif":
        return ["-ignore_loop", "0", "-i", str(path)]
    if ext in (".png", ".jpg", ".jpeg", ".bmp"):
        return ["-loop", "1", "-framerate", "30", "-i", str(path)]
    if one_shot or ext in (".mov", ".webm", ".mp4"):
        return ["-i", str(path)]
    return ["-stream_loop", "-1", "-i", str(path)]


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
    speaker_profiles: Optional[list[dict]] = None,
    camera_shake: bool = False,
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
        visual_specs, audio_specs, vfx_specs, glitch_specs = _resolve_overlay_specs(
            overlays,
            duration_s=duration_s,
            tmp_files=overlay_tmp_files,
        )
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

        # Compute final video dimensions up-front so camera shake and overlays scale cleanly
        src_w, src_h = _probe_video_dimensions(video_path)
        if vertical_crop:
            target_w = 2160 if quality == "4k" else 1080
            target_h = 3840 if quality == "4k" else 1920
        elif quality == "4k":
            target_w = 3840
            target_h = 2160
        elif quality == "1080p":
            target_w = 1920
            target_h = 1080
        else:
            target_w, target_h = src_w, src_h

        # 4b. After-Effects-style damped camera impact shake rig on the main video stream
        shake_windows: list[tuple[float, float]] = []
        for vspec in vfx_specs:
            if vspec.get("camera_shake"):
                s0 = float(vspec["start_s"])
                shake_windows.append((s0, min(duration_s, s0 + 0.45)))
        for gspec in glitch_specs:
            if gspec.get("camera_shake"):
                s0 = float(gspec["start_s"])
                shake_windows.append((s0, min(duration_s, s0 + 0.45)))
        if camera_shake and not shake_windows:
            s0 = (
                float(zoom_peak_s)
                if (zoom_peak_s is not None and 0.0 <= zoom_peak_s <= duration_s)
                else min(0.15, max(0.0, duration_s - 0.5))
            )
            shake_windows.append((s0, min(duration_s, s0 + 0.45)))
        if shake_windows:
            vf_parts.append(_build_camera_shake_filter(shake_windows, target_w, target_h))

        # 4c. Timed glitch_hit RGB chromatic aberration bursts on the main video stream
        for gspec in glitch_specs:
            gst = float(gspec["start_s"])
            gen = float(gspec["end_s"])
            vf_parts.append(
                f"rgbashift=rh=12:bh=-12:rv=-5:bv=5:enable='between(t,{gst:.3f},{gen:.3f})'"
            )

        # 5. Burn-in ASS captions (with speaker colors), watermark, animated meme text, and native badges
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
                speaker_profiles=speaker_profiles,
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

        # 9. Multi-track audio mixing, background music ducking & positioned FX overlays via filter_complex
        active_tracks = [
            t for t in (track_volumes or [])
            if not t.get("muted", False) and float(t.get("volume", 1.0)) > 0.001
        ]
        avail_streams = probe_audio_streams(video_path)
        valid_tracks = [t for t in active_tracks if 0 <= int(t.get("index", 0)) < len(avail_streams)]

        use_multi_mix = len(valid_tracks) >= 1 and len(avail_streams) >= 1 and bool(track_volumes)
        use_filter_complex = (
            use_multi_mix
            or bool(visual_specs)
            or bool(vfx_specs)
            or bool(audio_specs)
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

                # Add visual sticker / GIF overlay inputs
                visual_input_entries: list[tuple[int, dict]] = []
                for spec in visual_specs:
                    cmd.extend(_visual_input_args(spec["path"]))
                    visual_input_entries.append((next_input_idx, spec))
                    next_input_idx += 1

                # Add animated RGBA VFX overlay inputs (one-shot .mov plays once from start_s)
                vfx_input_entries: list[tuple[int, dict]] = []
                for vspec in vfx_specs:
                    cmd.extend(_visual_input_args(vspec["path"], one_shot=True))
                    vfx_input_entries.append((next_input_idx, vspec))
                    next_input_idx += 1

                # Add timed SFX / audio overlay inputs
                extra_audio_entries: list[tuple[int, dict]] = []
                for aspec in audio_specs:
                    cmd.extend(["-i", str(aspec["path"])])
                    extra_audio_entries.append((next_input_idx, aspec))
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

                for g_pos, (g_idx, spec) in enumerate(visual_input_entries):
                    ov_w = max(32, (int(round(target_w * spec["scale"])) // 2) * 2)
                    st = float(spec["start_s"])
                    en = float(spec["end_s"])
                    dur_ov = max(0.2, en - st)
                    ox = float(spec["x"])
                    oy = float(spec["y"])
                    eff = spec["effect"]

                    ov_chain = [f"scale={ov_w}:-2", "format=rgba"]
                    x_expr = f"W*{ox:.4f}-w/2"
                    y_expr = f"H*{oy:.4f}-h/2"

                    if eff == "pop_in":
                        fi_d = min(0.22, dur_ov * 0.35)
                        ov_chain.append(f"fade=t=in:st={st:.3f}:d={fi_d:.3f}:alpha=1")
                        y_expr = (
                            f"H*{oy:.4f}-h/2-if(between(t,{st:.3f},{st + 0.30:.3f}),"
                            f"24*(1-(t-{st:.3f})/0.30)*abs(sin((t-{st:.3f})*18)),0)"
                        )
                    elif eff == "fade_out":
                        fo_d = min(0.60, dur_ov * 0.45)
                        fo_st = max(st, en - fo_d)
                        ov_chain.append(f"fade=t=out:st={fo_st:.3f}:d={fo_d:.3f}:alpha=1")
                    elif eff == "fade_inout":
                        fi_d = min(0.35, dur_ov * 0.30)
                        fo_d = min(0.45, dur_ov * 0.35)
                        fo_st = max(st + fi_d, en - fo_d)
                        ov_chain.append(f"fade=t=in:st={st:.3f}:d={fi_d:.3f}:alpha=1")
                        ov_chain.append(f"fade=t=out:st={fo_st:.3f}:d={fo_d:.3f}:alpha=1")
                    elif eff == "spin":
                        ov_chain.append("rotate=2*PI*t/1.2:c=none")
                    elif eff == "shake":
                        x_expr = f"W*{ox:.4f}-w/2+10*sin(40*t)"
                        y_expr = f"H*{oy:.4f}-h/2+8*cos(45*t)"
                    elif eff == "explosion":
                        x_expr = f"W*{ox:.4f}-w/2+12*sin(55*t)"
                        y_expr = f"H*{oy:.4f}-h/2+10*cos(60*t)"

                    fc_lines.append(f"[{g_idx}:v]{','.join(ov_chain)}[ov{g_pos}]")
                    out_v = f"[vov{g_pos}]"
                    fc_lines.append(
                        f"{cur_v}[ov{g_pos}]overlay=x='{x_expr}':y='{y_expr}'"
                        f":enable='between(t,{st:.3f},{en:.3f})':shortest=1{out_v}"
                    )
                    cur_v = out_v

                for b_pos, (b_idx, vspec) in enumerate(vfx_input_entries):
                    bst = float(vspec["start_s"])
                    ben = float(vspec["end_s"])
                    bx = float(vspec["x"])
                    by = float(vspec["y"])
                    is_full = bool(vspec.get("full_frame"))
                    ext = vspec["path"].suffix.lower()
                    is_video_vfx = ext in (".mov", ".webm", ".mp4")
                    use_colorkey = bool(vspec.get("colorkey_black"))

                    if is_full:
                        scale_f = f"scale={max(64, (target_w // 2) * 2)}:{max(64, (target_h // 2) * 2)}"
                        vx_expr = "0"
                        vy_expr = "0"
                    else:
                        bw = max(64, (int(round(target_w * float(vspec["scale"]))) // 2) * 2)
                        scale_f = f"scale={bw}:-2"
                        if vspec.get("shake"):
                            vx_expr = f"W*{bx:.4f}-w/2+10*sin(55*t)"
                            vy_expr = f"H*{by:.4f}-h/2+8*cos(60*t)"
                        else:
                            vx_expr = f"W*{bx:.4f}-w/2"
                            vy_expr = f"H*{by:.4f}-h/2"

                    out_v = f"[vvfx{b_pos}]"
                    if is_video_vfx:
                        vfx_chain = [scale_f, "format=rgba"]
                        if use_colorkey:
                            vfx_chain.append("colorkey=black:0.15:0.25")
                        vfx_chain.append(f"setpts=PTS-STARTPTS+{bst:.3f}/TB")
                        fc_lines.append(f"[{b_idx}:v]{','.join(vfx_chain)}[vfx{b_pos}]")
                        fc_lines.append(
                            f"{cur_v}[vfx{b_pos}]overlay=x='{vx_expr}':y='{vy_expr}'"
                            f":enable='between(t,{bst:.3f},{ben:.3f})':eof_action=pass{out_v}"
                        )
                    else:
                        vfx_chain = [scale_f, "format=rgba"]
                        if use_colorkey:
                            vfx_chain.append("colorkey=black:0.15:0.25")
                        if not vspec.get("is_local_vfx"):
                            vfx_chain.append(f"fade=t=in:st={bst:.3f}:d=0.05:alpha=1")
                            vfx_chain.append(f"fade=t=out:st={bst + 0.12:.3f}:d=0.40:alpha=1")
                        fc_lines.append(f"[{b_idx}:v]{','.join(vfx_chain)}[vfx{b_pos}]")
                        fc_lines.append(
                            f"{cur_v}[vfx{b_pos}]overlay=x='{vx_expr}':y='{vy_expr}'"
                            f":enable='between(t,{bst:.3f},{ben:.3f})':shortest=1{out_v}"
                        )
                    cur_v = out_v

                video_map = "0:v:0" if cur_v == "[0:v:0]" else cur_v

                # Audio chain
                mix_inputs: list[str] = []
                if use_multi_mix:
                    for pos, tr in enumerate(valid_tracks):
                        idx = int(tr["index"])
                        vol = max(0.0, min(4.0, float(tr.get("volume", 1.0))))
                        fc_lines.append(
                            f"[0:a:{idx}]aformat=sample_rates=48000:channel_layouts=stereo,volume={vol:.3f}[a{pos}]"
                        )
                        mix_inputs.append(f"[a{pos}]")
                elif avail_streams:
                    fc_lines.append("[0:a:0]aformat=sample_rates=48000:channel_layouts=stereo[a0]")
                    mix_inputs.append("[a0]")
                elif extra_audio_entries:
                    fc_lines.append(f"aevalsrc=0:c=stereo:s=48000:d={duration_s:.3f}[asil]")
                    mix_inputs.append("[asil]")

                for e_pos, (e_idx, aspec) in enumerate(extra_audio_entries):
                    delay_ms = max(0, int(round(float(aspec["start_s"]) * 1000.0)))
                    vol = float(aspec.get("volume", 0.70))
                    a_chain = ["aformat=sample_rates=48000:channel_layouts=stereo"]
                    if delay_ms > 0:
                        a_chain.append(f"adelay={delay_ms}|{delay_ms}")
                    a_chain.append(f"volume={vol:.3f}")
                    fc_lines.append(f"[{e_idx}:a]{','.join(a_chain)}[ea{e_pos}]")
                    mix_inputs.append(f"[ea{e_pos}]")

                audio_map: Optional[str] = None
                if len(mix_inputs) > 1:
                    fc_lines.append(
                        f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:dropout_transition=0:normalize=0[amix]"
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
    speaker_profiles: Optional[list[dict]] = None,
    camera_shake: bool = False,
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
        speaker_profiles=speaker_profiles,
        camera_shake=camera_shake,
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
