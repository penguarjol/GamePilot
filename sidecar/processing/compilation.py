"""Highlight reel / montage compilation assembly."""
from __future__ import annotations

import hashlib
import shutil
import tempfile
from pathlib import Path
from typing import Optional

from .clip import (
    _atempo_chain,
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


_VALID_TITLE_CARD_STYLES = {"minimal", "cinematic", "kinetic"}


def _fmt_ass_ts(seconds: float) -> str:
    s = max(0.0, float(seconds))
    hrs = int(s // 3600)
    mins = int((s % 3600) // 60)
    secs = s % 60.0
    return f"{hrs:d}:{mins:02d}:{secs:05.2f}"


def _write_title_card_ass(
    title_text: str,
    width: int,
    height: int,
    ass_path: Path,
    duration_s: float = 2.0,
    style: str = "cinematic",
) -> None:
    safe_title = _sanitize_ass_text(title_text.strip())
    tc_dur = max(1.0, min(5.0, float(duration_s or 2.0)))
    tc_style = str(style or "cinematic").strip().lower()
    if tc_style not in _VALID_TITLE_CARD_STYLES:
        tc_style = "cinematic"

    dur_ms = int(round(tc_dur * 1000))
    end_ts = _fmt_ass_ts(tc_dur)

    if tc_style == "minimal":
        font_name = "Arial"
        font_size = 54 if width >= height else 46
        primary = "&H00FFFFFF"
        outline_col = "&H00000000"
        spacing = 2
        outline = 2
        shadow = 0
        anim_tag = r"\fad(200,200)"
        display = safe_title
    elif tc_style == "kinetic":
        font_name = "Impact"
        font_size = 82 if width >= height else 68
        primary = "&H0015CCFA"
        outline_col = "&H00000000"
        spacing = 3
        outline = 5
        shadow = 2
        anim_tag = (
            r"\fscx165\fscy165"
            r"\t(0,180,\fscx95\fscy95)"
            r"\t(180,300,\fscx103\fscy103)"
            r"\t(300,440,\fscx100\fscy100)"
            r"\fad(80,220)"
        )
        display = safe_title.upper()
    else:  # cinematic
        font_name = "Arial"
        font_size = 66 if width >= height else 56
        primary = "&H00F2F7FF"
        outline_col = "&H0005070C"
        spacing = 6
        outline = 3
        shadow = 2
        fade_ms = min(400, max(180, int(dur_ms * 0.22)))
        anim_tag = f"\\fscx95\\fscy95\\t(0,{dur_ms},\\fscx106\\fscy106)\\fad({fade_ms},{fade_ms})"
        display = safe_title.upper()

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
        f"Style: Title,{font_name},{font_size},{primary},{primary},{outline_col},&H80000000,-1,0,0,0,100,100,{spacing},0,1,{outline},{shadow},5,60,60,40,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,0:00:00.00,{end_ts},Title,,0,0,0,,{{{anim_tag}}}{display}\n"
    )
    ass_path.write_text(content, encoding="utf-8")


def _generate_title_card_clip(
    title_text: str,
    width: int,
    height: int,
    fps: int,
    output_path: Path,
    duration_s: float = 2.0,
    style: str = "cinematic",
) -> None:
    """Create a styled intro title card clip matching target resolution/fps/audio."""
    tc_dur = max(1.0, min(5.0, float(duration_s or 2.0)))
    tc_style = str(style or "cinematic").strip().lower()
    if tc_style not in _VALID_TITLE_CARD_STYLES:
        tc_style = "cinematic"

    bg_color = (
        "#09090b" if tc_style == "minimal"
        else ("#0e0918" if tc_style == "kinetic" else "#07090f")
    )
    ass_tmp = Path(tempfile.mktemp(suffix=".ass", prefix="gp_title_"))
    try:
        _write_title_card_ass(title_text, width, height, ass_tmp, duration_s=tc_dur, style=tc_style)
        ass_filter = f"ass='{_escape_ffmpeg_filter_path(ass_tmp)}'"
        if tc_style == "cinematic":
            vf = f"vignette=PI/4,{ass_filter},format=yuv420p"
        else:
            vf = f"{ass_filter},format=yuv420p"
        last_err = ""
        for enc_args in _video_encoder_candidates("h264", high_quality=False):
            cmd = [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
                "-f", "lavfi", "-i", f"color=c={bg_color}:s={width}x{height}:d={tc_dur:.3f}:r={fps}",
                "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={tc_dur:.3f}",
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


def _detect_beats_numpy_fallback(wav_path: Path) -> dict:
    """Pure-NumPy spectral-flux / energy-peak beat and drop detector (never crashes without librosa)."""
    import wave
    import numpy as np

    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate() or 22050
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if samples.size == 0:
        return {"bpm": 120.0, "beat_timestamps": [], "drop_timestamps": [], "duration_s": 0.0}

    dur_s = float(samples.size) / float(sr)
    win = 1024
    hop = 512
    n_hops = max(1, (samples.size - win) // hop + 1)
    if samples.size < win:
        pad = np.zeros(win, dtype=np.float32)
        pad[: samples.size] = samples
        samples = pad
        n_hops = 1

    # Frame-wise RMS and positive spectral-flux onset envelope
    window = np.hanning(win).astype(np.float32)
    rms = np.zeros(n_hops, dtype=np.float32)
    flux = np.zeros(n_hops, dtype=np.float32)
    prev_mag: Optional[np.ndarray] = None
    for i in range(n_hops):
        seg = samples[i * hop : i * hop + win]
        rms[i] = float(np.sqrt(np.mean(seg * seg) + 1e-12))
        mag = np.abs(np.fft.rfft(seg * window))
        if prev_mag is not None:
            diff = mag - prev_mag
            flux[i] = float(np.sum(np.maximum(0.0, diff)))
        prev_mag = mag

    hop_s = float(hop) / float(sr)
    times = np.arange(n_hops, dtype=np.float32) * hop_s

    # Estimate BPM via autocorrelation of flux envelope across 70-180 BPM
    bpm = 120.0
    if n_hops > 24 and float(np.std(flux)) > 1e-5:
        env = flux - float(np.mean(flux))
        ac = np.correlate(env, env, mode="full")[n_hops - 1 :]
        min_lag = max(1, int(round((60.0 / 180.0) / hop_s)))
        max_lag = min(len(ac) - 1, int(round((60.0 / 70.0) / hop_s)))
        if max_lag > min_lag:
            best_lag = min_lag + int(np.argmax(ac[min_lag : max_lag + 1]))
            if best_lag > 0 and ac[best_lag] > 0:
                bpm = float(np.clip(60.0 / (best_lag * hop_s), 70.0, 180.0))

    # Pick local peaks in onset flux
    min_sep_hops = max(1, int(round(0.25 / hop_s)))
    thresh = float(np.mean(flux) + 0.85 * np.std(flux))
    beats: list[float] = []
    last_i = -min_sep_hops
    for i in range(1, n_hops - 1):
        if i - last_i >= min_sep_hops and flux[i] > thresh and flux[i] >= flux[i - 1] and flux[i] >= flux[i + 1]:
            beats.append(round(float(times[i]), 3))
            last_i = i

    if len(beats) < 2 and dur_s > 0.3:
        period = 60.0 / bpm
        t = period
        beats = []
        while t < dur_s:
            beats.append(round(t, 3))
            t += period

    # High-energy bass drops from RMS peaks
    drop_thresh = float(np.percentile(rms, 85)) if rms.size > 4 else 0.0
    drop_sep_hops = max(1, int(round(0.8 / hop_s)))
    drops: list[float] = []
    last_d = -drop_sep_hops
    for i in range(1, n_hops - 1):
        if i - last_d >= drop_sep_hops and rms[i] >= drop_thresh and rms[i] >= rms[i - 1] and rms[i] >= rms[i + 1]:
            drops.append(round(float(times[i]), 3))
            last_d = i
    if not drops:
        drops = beats[::2] if len(beats) >= 2 else list(beats)

    return {
        "bpm": round(float(bpm), 2),
        "beat_timestamps": beats,
        "drop_timestamps": drops,
        "duration_s": round(dur_s, 3),
    }


_MUSIC_ANALYSIS_CACHE: dict[str, dict] = {}
_MUSIC_CACHE_MAX_ENTRIES = 64


def _hash_file_sha256(path: Path) -> str:
    """Compute SHA-256 content hash of an audio file for in-memory beat-analysis caching."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _cache_put_music(key: str, value: dict) -> None:
    if len(_MUSIC_ANALYSIS_CACHE) >= _MUSIC_CACHE_MAX_ENTRIES:
        oldest_key = next(iter(_MUSIC_ANALYSIS_CACHE))
        _MUSIC_ANALYSIS_CACHE.pop(oldest_key, None)
    _MUSIC_ANALYSIS_CACHE[key] = dict(value)


def prewarm_audio_models() -> bool:
    """Prewarm librosa/scipy audio beat-tracking pipelines on sidecar startup."""
    try:
        import librosa
        import numpy as np
        from scipy import signal

        sr = 22050
        y = np.zeros(sr // 2, dtype=np.float32)
        y[0] = 0.5
        sos = signal.butter(4, [25.0, 220.0], btype="bandpass", fs=sr, output="sos")
        _ = signal.sosfiltfilt(sos, y)
        onset_env = librosa.onset.onset_strength(
            y=y, sr=sr, fmin=25, fmax=220, n_mels=32, hop_length=256
        )
        _ = librosa.beat.beat_track(
            onset_envelope=onset_env, sr=sr, hop_length=256, trim=False
        )
        return True
    except Exception:
        return False


def _snap_beats_to_subbass_kicks(
    beat_times: list[float],
    y_sub: "np.ndarray",
    sr: int,
    window_s: float = 0.025,
) -> list[float]:
    """Snap each candidate beat timestamp within ±25 ms to the local zero-phase sub-bass kick peak."""
    import numpy as np

    if not beat_times or y_sub.size == 0 or sr <= 0:
        return beat_times

    # 4 ms moving-average of |y_sub| isolates the crisp kick transient peak with zero phase lag
    win_len = max(1, int(round(0.004 * sr)))
    abs_sub = np.abs(y_sub).astype(np.float32)
    if win_len > 1 and abs_sub.size >= win_len:
        kernel = np.ones(win_len, dtype=np.float32) / float(win_len)
        env = np.convolve(abs_sub, kernel, mode="same")
    else:
        env = abs_sub

    noise_floor = float(np.percentile(env, 95)) * 0.15 if env.size > 16 else 0.0
    half_win = max(1, int(round(window_s * sr)))
    n = env.size

    snapped: list[float] = []
    for bt in beat_times:
        center = int(round(bt * sr))
        lo = max(0, center - half_win)
        hi = min(n, center + half_win + 1)
        if hi <= lo:
            snapped.append(round(bt, 4))
            continue
        seg = env[lo:hi]
        peak_i = int(np.argmax(seg))
        if float(seg[peak_i]) > noise_floor:
            snapped.append(round(float(lo + peak_i) / float(sr), 4))
        else:
            snapped.append(round(bt, 4))
    return snapped


def detect_music_beats(music_path: str) -> dict:
    """Detect BPM, kick-snapped beat timestamps, and low-band RMS-step drop timestamps.

    Uses sub-bass (25-220 Hz) mel onset strength + beat_track(trim=False) + ±25 ms zero-phase
    sosfiltfilt kick-transient snap + in-memory SHA-256 track cache, with pure-NumPy fallback.
    """
    music_file = Path(str(music_path or "").strip())
    cache_key: Optional[str] = None
    if music_file.is_file():
        try:
            cache_key = f"beats:{_hash_file_sha256(music_file)}"
            cached = _MUSIC_ANALYSIS_CACHE.get(cache_key)
            if cached is not None:
                return {
                    **cached,
                    "beat_timestamps": list(cached["beat_timestamps"]),
                    "drop_timestamps": list(cached["drop_timestamps"]),
                }
        except OSError:
            cache_key = None

    wav_tmp = Path(tempfile.mktemp(suffix=".wav", prefix="gp_beats_"))
    decode_src = music_file
    use_tmp_wav = False
    try:
        rc, err = _run_ffmpeg_drained([
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(music_path),
            "-vn", "-acodec", "pcm_s16le", "-ar", "22050", "-ac", "1",
            str(wav_tmp),
        ])
        if rc == 0 and wav_tmp.exists() and wav_tmp.stat().st_size >= 100:
            decode_src = wav_tmp
            use_tmp_wav = True
        elif music_file.suffix.lower() != ".wav" or not music_file.is_file():
            raise RuntimeError(f"Failed to decode audio for beat detection: {err[-250:]}")

        try:
            import librosa
            import numpy as np
            from scipy import signal

            y, sr = librosa.load(str(decode_src), sr=22050, mono=True)
            dur_s = float(len(y)) / float(sr) if sr else 0.0
            hop_length = 256

            # Sub-bass 25-220 Hz onset strength + beat tracking (trim=False keeps first beat)
            onset_env = librosa.onset.onset_strength(
                y=y,
                sr=sr,
                fmin=25,
                fmax=220,
                n_mels=32,
                hop_length=hop_length,
            )
            tempo, beat_frames = librosa.beat.beat_track(
                onset_envelope=onset_env,
                sr=sr,
                hop_length=hop_length,
                trim=False,
            )
            bpm_raw = float(tempo[0]) if hasattr(tempo, "__len__") and len(tempo) > 0 else float(tempo)
            bpm = bpm_raw if 40.0 <= bpm_raw <= 240.0 else 120.0
            raw_beat_times = [
                float(t)
                for t in librosa.frames_to_time(beat_frames, sr=sr, hop_length=hop_length).tolist()
            ]

            # Zero-phase 25-220 Hz bandpass filter for kick-transient snapping & low-band drop detection
            sos = signal.butter(4, [25.0, 220.0], btype="bandpass", fs=sr, output="sos")
            if y.size > 32:
                y_sub = signal.sosfiltfilt(sos, y).astype(np.float32)
            else:
                y_sub = y.astype(np.float32)

            beat_times = _snap_beats_to_subbass_kicks(raw_beat_times, y_sub, sr=sr, window_s=0.025)
            beat_times = [round(t, 3) for t in beat_times]

            if len(beat_times) < 2 and dur_s > 0.3:
                period = 60.0 / bpm
                t = period
                beat_times = []
                while t < dur_s:
                    beat_times.append(round(t, 3))
                    t += period

            # Low-band RMS-step drop detector (high sub-bass energy + sharp positive step)
            rms = librosa.feature.rms(y=y_sub, frame_length=2048, hop_length=hop_length)[0]
            rms_times = librosa.frames_to_time(range(len(rms)), sr=sr, hop_length=hop_length)
            lookback = max(4, int(round(0.6 * sr / hop_length)))
            rms_step = np.zeros_like(rms)
            if len(rms) > lookback:
                csum = np.concatenate([[0.0], np.cumsum(rms, dtype=np.float64)])
                prev_mean = (csum[lookback:-1] - csum[: -(lookback + 1)]) / float(lookback)
                rms_step[lookback:] = np.maximum(0.0, rms[lookback:] - prev_mean[: len(rms) - lookback])

            p80_rms = float(np.percentile(rms, 80)) if len(rms) > 4 else 0.0
            p85_step = float(np.percentile(rms_step, 85)) if len(rms_step) > 4 else 0.0
            drops: list[float] = []
            last_t = -1.0
            for idx in range(1, len(rms) - 1):
                t_val = float(rms_times[idx])
                if (
                    t_val - last_t >= 0.8
                    and rms[idx] >= p80_rms
                    and rms_step[idx] >= p85_step
                    and rms_step[idx] > 1e-4
                    and rms_step[idx] >= rms_step[idx - 1]
                    and rms_step[idx] >= rms_step[idx + 1]
                ):
                    # Snap drop to nearest beat within 60 ms for tight visual/audio lock
                    if beat_times:
                        nearest_b = min(beat_times, key=lambda b: abs(b - t_val))
                        if abs(nearest_b - t_val) <= 0.06:
                            t_val = nearest_b
                    drops.append(round(t_val, 3))
                    last_t = t_val

            if not drops:
                p85_rms = float(np.percentile(rms, 85)) if len(rms) > 4 else 0.0
                last_t = -1.0
                for idx in range(1, len(rms) - 1):
                    t_val = float(rms_times[idx])
                    if (
                        t_val - last_t >= 0.8
                        and rms[idx] >= p85_rms
                        and rms[idx] >= rms[idx - 1]
                        and rms[idx] >= rms[idx + 1]
                    ):
                        drops.append(round(t_val, 3))
                        last_t = t_val

            if not drops:
                drops = beat_times[::2] if len(beat_times) >= 2 else list(beat_times)

            result = {
                "bpm": round(bpm, 2),
                "beat_timestamps": beat_times,
                "drop_timestamps": drops,
                "duration_s": round(dur_s, 3),
            }
        except Exception:
            result = _detect_beats_numpy_fallback(decode_src)

        if cache_key is not None:
            _cache_put_music(cache_key, result)
        return result
    finally:
        if use_tmp_wav:
            wav_tmp.unlink(missing_ok=True)
        else:
            wav_tmp.unlink(missing_ok=True)


def analyze_music_track(music_path: str) -> dict:
    """Analyze a music track (mp3/wav/m4a/ogg/flac) for BPM, beats, drops, and montage pacing."""
    music_file = Path(str(music_path or "").strip())
    if not str(music_path or "").strip() or not music_file.is_file():
        raise FileNotFoundError(f"Music track not found: {music_path}")

    cache_key: Optional[str] = None
    try:
        cache_key = f"analyze:{_hash_file_sha256(music_file)}"
        cached = _MUSIC_ANALYSIS_CACHE.get(cache_key)
        if cached is not None:
            return {
                **cached,
                "path": str(music_file),
                "beat_times_s": list(cached["beat_times_s"]),
                "drop_times_s": list(cached["drop_times_s"]),
            }
    except OSError:
        cache_key = None

    try:
        beats_info = detect_music_beats(str(music_file))
    except Exception:
        if music_file.suffix.lower() == ".wav":
            beats_info = _detect_beats_numpy_fallback(music_file)
        else:
            raise

    duration_s = round(max(0.0, float(beats_info.get("duration_s") or 0.0)), 3)
    raw_bpm = float(beats_info.get("bpm") or 120.0)
    bpm = round(raw_bpm if 40.0 <= raw_bpm <= 240.0 else 120.0, 2)

    all_beats = [round(float(t), 3) for t in (beats_info.get("beat_timestamps") or [])]
    beat_count = len(all_beats)
    beat_times_s = all_beats[:120]
    drop_times_s = [round(float(t), 3) for t in (beats_info.get("drop_timestamps") or [])][:40]

    beat_period_s = 60.0 / bpm
    beats_per_cut = 8 if bpm >= 135.0 else 4
    recommended_cut_len_s = round(max(1.5, min(6.0, beat_period_s * beats_per_cut)), 2)

    if duration_s > 0.0:
        recommended_clip_count = max(1, min(30, int(round(duration_s / recommended_cut_len_s))))
    else:
        recommended_clip_count = 1

    analysis = {
        "path": str(music_file),
        "duration_s": duration_s,
        "bpm": bpm,
        "beat_count": beat_count,
        "beat_times_s": beat_times_s,
        "drop_times_s": drop_times_s,
        "recommended_clip_count": recommended_clip_count,
        "recommended_cut_len_s": recommended_cut_len_s,
    }
    if cache_key is not None:
        _cache_put_music(cache_key, analysis)
    return analysis


def _compute_speed_ramp_plan(
    dur_s: float,
    impact_ms: int,
    target_lead_in_s: float = 1.6,
) -> tuple[list[tuple[float, float, float]], float]:
    """Compute (segments[(s0, s1, speed)], new_impact_s) around impact_ms.

    Pattern: 1.5x brisk build-up -> 0.55x dramatic slow-mo (~0.6s output) -> 1.0x post-impact release.
    """
    imp_s = max(0.15, min(max(0.2, dur_s - 0.15), float(impact_ms) / 1000.0))
    slow_start = max(0.0, imp_s - 0.12)
    slow_end = min(dur_s, slow_start + 0.33)  # 0.33s / 0.55x ~= 0.60s slow-mo
    pre_start = max(0.0, slow_start - max(0.3, float(target_lead_in_s)) * 1.5)

    segs: list[tuple[float, float, float]] = []
    if slow_start - pre_start >= 0.10:
        segs.append((pre_start, slow_start, 1.5))
    if slow_end - slow_start >= 0.08:
        segs.append((slow_start, slow_end, 0.55))
    if dur_s - slow_end >= 0.10:
        segs.append((slow_end, dur_s, 1.0))

    pre_out = ((slow_start - pre_start) / 1.5) if (slow_start - pre_start >= 0.10) else 0.0
    imp_in_slow = max(0.0, imp_s - slow_start) / 0.55
    return segs, pre_out + imp_in_slow


def _apply_speed_ramp(
    clip_path: str,
    impact_ms: int,
    out_path: str,
    target_lead_in_s: float = 1.6,
) -> str:
    """Apply 1.5x build-up -> 0.55x impact slow-mo (0.6s) -> 1.0x release around impact_ms."""
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    _, _, _, dur_s = _probe_video_geometry(clip_path)
    if dur_s < 0.5:
        shutil.copy2(clip_path, dst)
        return str(dst)

    segs, _ = _compute_speed_ramp_plan(dur_s, impact_ms, target_lead_in_s=target_lead_in_s)
    if len(segs) < 2:
        shutil.copy2(clip_path, dst)
        return str(dst)

    has_audio = bool(probe_audio_streams(clip_path))
    fc_lines: list[str] = []
    concat_inputs: list[str] = []

    for idx, (s0, s1, spd) in enumerate(segs):
        fc_lines.append(
            f"[0:v]trim=start={s0:.3f}:end={s1:.3f},setpts=(PTS-STARTPTS)/{spd:.4f}[rv{idx}]"
        )
        if has_audio:
            atempo_parts = _atempo_chain(spd)
            atempo_suffix = f",{','.join(atempo_parts)}" if atempo_parts else ""
            fc_lines.append(
                f"[0:a]atrim=start={s0:.3f}:end={s1:.3f},asetpts=PTS-STARTPTS{atempo_suffix}[ra{idx}]"
            )
            concat_inputs.append(f"[rv{idx}][ra{idx}]")
        else:
            concat_inputs.append(f"[rv{idx}]")

    n = len(segs)
    if has_audio:
        fc_lines.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=1[vout][aout]")
    else:
        fc_lines.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=0[vout]")

    for enc_args in _video_encoder_candidates("h264", high_quality=False):
        cmd = [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
            "-i", clip_path,
            "-filter_complex", ";".join(fc_lines),
            "-map", "[vout]",
        ]
        if has_audio:
            cmd.extend(["-map", "[aout]"])
        cmd.extend([
            *enc_args,
            "-pix_fmt", "yuv420p",
        ])
        if has_audio:
            cmd.extend(["-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k"])
        cmd.extend(["-movflags", "+faststart", str(dst)])

        rc, _ = _run_ffmpeg_drained(cmd)
        if rc == 0 and dst.exists() and dst.stat().st_size > 1000:
            return str(dst)

    shutil.copy2(clip_path, dst)
    return str(dst)


def _trim_segment_lead_in(
    src_path: Path,
    trim_s: float,
    dst_path: Path,
    fps: int,
) -> float:
    """Trim trim_s seconds from the start of a normalized clip segment cleanly."""
    for enc_args in _video_encoder_candidates("h264", high_quality=False):
        cmd = [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
            "-ss", f"{trim_s:.3f}",
            "-i", str(src_path),
            "-vf", f"fps={fps},format=yuv420p",
            *enc_args,
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
            "-movflags", "+faststart",
            str(dst_path),
        ]
        rc, _ = _run_ffmpeg_drained(cmd)
        if rc == 0 and dst_path.exists() and dst_path.stat().st_size > 1000:
            _, _, _, dur = _probe_video_geometry(str(dst_path))
            return dur if dur > 0.0 else 0.6
    shutil.copy2(src_path, dst_path)
    _, _, _, dur = _probe_video_geometry(str(dst_path))
    return dur if dur > 0.0 else 1.0


def _mix_music_into_montage(
    stitched_path: Path,
    music_path: Path,
    output_path: Path,
    montage_dur_s: float,
    normalize_lufs: bool,
) -> None:
    """Mix background music ducked -6 dB behind montage audio and optionally normalize to -14 LUFS."""
    fc = [
        "[0:a:0]aformat=sample_rates=48000:channel_layouts=stereo[game_a]",
        (
            f"[1:a:0]atrim=0:{max(0.5, montage_dur_s):.3f},asetpts=PTS-STARTPTS,"
            "aformat=sample_rates=48000:channel_layouts=stereo,volume=-6dB[mus_a]"
        ),
        "[game_a][mus_a]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[mixed_a]",
    ]
    if normalize_lufs:
        fc.append("[mixed_a]loudnorm=I=-14:TP=-1.5:LRA=11[aout]")
        audio_map = "[aout]"
    else:
        audio_map = "[mixed_a]"

    cmd = [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
        "-i", str(stitched_path),
        "-stream_loop", "-1", "-i", str(music_path),
        "-filter_complex", ";".join(fc),
        "-map", "0:v:0",
        "-map", audio_map,
        "-c:v", "copy",
        "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
        "-movflags", "+faststart",
        str(output_path),
    ]
    rc, err = _run_ffmpeg_drained(cmd)
    if rc != 0 or not output_path.exists() or output_path.stat().st_size < 1000:
        raise RuntimeError(f"Music mix compilation failed: {err[-300:]}")


def _mix_music_and_synth_into_montage(
    stitched_path: Path,
    synth_wav_path: Path,
    output_path: Path,
    montage_dur_s: float,
    music_path: Optional[Path] = None,
) -> None:
    """Mix synthesized beat FX (+ optional music ducked -4 dB) with loudnorm=I=-14:TP=-1.0."""
    dur_trim = max(0.5, montage_dur_s)
    if music_path is not None:
        fc = [
            "[0:a:0]aformat=sample_rates=48000:channel_layouts=stereo[game_a]",
            (
                f"[1:a:0]atrim=0:{dur_trim:.3f},asetpts=PTS-STARTPTS,"
                "aformat=sample_rates=48000:channel_layouts=stereo,volume=-4dB[mus_a]"
            ),
            (
                f"[2:a:0]atrim=0:{dur_trim:.3f},asetpts=PTS-STARTPTS,"
                "aformat=sample_rates=48000:channel_layouts=stereo[fx_a]"
            ),
            "[game_a][mus_a][fx_a]amix=inputs=3:duration=first:dropout_transition=2:normalize=0[mixed_a]",
            "[mixed_a]loudnorm=I=-14:TP=-1.0:LRA=11[aout]",
        ]
        cmd = [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
            "-i", str(stitched_path),
            "-stream_loop", "-1", "-i", str(music_path),
            "-i", str(synth_wav_path),
            "-filter_complex", ";".join(fc),
            "-map", "0:v:0",
            "-map", "[aout]",
            "-c:v", "copy",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
            "-movflags", "+faststart",
            str(output_path),
        ]
    else:
        fc = [
            "[0:a:0]aformat=sample_rates=48000:channel_layouts=stereo[game_a]",
            (
                f"[1:a:0]atrim=0:{dur_trim:.3f},asetpts=PTS-STARTPTS,"
                "aformat=sample_rates=48000:channel_layouts=stereo[fx_a]"
            ),
            "[game_a][fx_a]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[mixed_a]",
            "[mixed_a]loudnorm=I=-14:TP=-1.0:LRA=11[aout]",
        ]
        cmd = [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-y",
            "-i", str(stitched_path),
            "-i", str(synth_wav_path),
            "-filter_complex", ";".join(fc),
            "-map", "0:v:0",
            "-map", "[aout]",
            "-c:v", "copy",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "192k",
            "-movflags", "+faststart",
            str(output_path),
        ]
    rc, err = _run_ffmpeg_drained(cmd)
    if rc != 0 or not output_path.exists() or output_path.stat().st_size < 1000:
        raise RuntimeError(f"Synth FX audio mix failed: {err[-300:]}")


def _extend_beat_targets(beats_info: dict, horizon_s: float) -> list[float]:
    """Build a sorted list of beat/drop timestamps covering at least horizon_s seconds."""
    bpm = max(40.0, min(240.0, float(beats_info.get("bpm") or 120.0)))
    period = 60.0 / bpm
    raw = sorted(set(
        [float(t) for t in (beats_info.get("drop_timestamps") or [])]
        + [float(t) for t in (beats_info.get("beat_timestamps") or [])]
    ))
    if not raw:
        t = period
        while t <= horizon_s + period * 2:
            raw.append(round(t, 3))
            t += period
        return raw

    loop_len = max(float(beats_info.get("duration_s") or 0.0), raw[-1] + period)
    extended = list(raw)
    k = 1
    while extended[-1] < horizon_s + period * 2 and k < 200:
        offset = k * loop_len
        for t in raw:
            extended.append(round(t + offset, 3))
        k += 1
    return sorted(set(extended))


def build_themed_compilation(
    clip_paths: list[str],
    output_path: str,
    transition: str = "fade",
    transition_duration: float = 0.4,
    title_card: Optional[str] = None,
    title_card_duration_s: float = 2.0,
    title_card_style: str = "cinematic",
    normalize_lufs: bool = True,
    music_path: Optional[str] = None,
    beat_sync: bool = False,
    speed_ramp: bool = False,
    clip_impacts_ms: Optional[list[int]] = None,
    spring_fx: bool = False,
    synth_audio_fx: bool = False,
) -> dict:
    """Normalize heterogeneous clips to uniform resolution/fps/audio and stitch into a playable montage MP4.

    Optionally applies per-clip speed ramping around clip_impacts_ms, beat-synced music alignment/mixing,
    procedural beat-locked audio synthesis (synth_audio_fx), and 60fps spring-physics beat FX (spring_fx).
    """
    valid_paths = [str(p) for p in (clip_paths or []) if p and Path(p).is_file()]
    if not valid_paths:
        raise ValueError("No valid clip files to compile")

    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    valid_music: Optional[Path] = Path(music_path) if (music_path and Path(music_path).is_file()) else None
    did_beat_sync = False
    detected_bpm = 0.0
    beats_info: Optional[dict] = None
    if valid_music is not None and (beat_sync or spring_fx or synth_audio_fx):
        beats_info = detect_music_beats(str(valid_music))
        detected_bpm = float(beats_info.get("bpm") or 0.0)
        did_beat_sync = bool(beat_sync)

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
        clip_seg_indices: list[int] = []
        clip_impact_s_list: list[float] = []
        did_speed_ramp = False

        clean_title = str(title_card).strip() if title_card is not None else ""
        has_title_card = bool(clean_title)
        tc_dur = max(1.0, min(5.0, float(title_card_duration_s or 2.0))) if has_title_card else 0.0
        tc_style = str(title_card_style or "cinematic").strip().lower()
        if tc_style not in _VALID_TITLE_CARD_STYLES:
            tc_style = "cinematic"

        if has_title_card:
            tc_path = tmp_dir / "00_title_card.mp4"
            _generate_title_card_clip(
                clean_title,
                target_w,
                target_h,
                target_fps,
                tc_path,
                duration_s=tc_dur,
                style=tc_style,
            )
            segments.append(tc_path)
            seg_durs.append(tc_dur)

        for idx, clip_p in enumerate(valid_paths):
            norm_p = tmp_dir / f"seg_{idx + 1:03d}.mp4"
            dur = _normalize_clip_segment(clip_p, norm_p, target_w, target_h, target_fps)

            raw_imp_ms = (
                int(clip_impacts_ms[idx])
                if (clip_impacts_ms is not None and idx < len(clip_impacts_ms) and clip_impacts_ms[idx] is not None)
                else int(round(dur * 500.0))
            )
            imp_s = max(0.15, min(max(0.2, dur - 0.15), raw_imp_ms / 1000.0))

            if speed_ramp and dur >= 0.6:
                ramp_p = tmp_dir / f"seg_{idx + 1:03d}_ramp.mp4"
                _, ramped_imp_s = _compute_speed_ramp_plan(dur, raw_imp_ms)
                _apply_speed_ramp(str(norm_p), raw_imp_ms, str(ramp_p))
                _, _, _, ramped_dur = _probe_video_geometry(str(ramp_p))
                if ramped_dur > 0.2:
                    norm_p = ramp_p
                    dur = ramped_dur
                    imp_s = min(max(0.15, ramped_imp_s), max(0.2, dur - 0.1))
                    did_speed_ramp = True

            clip_seg_indices.append(len(segments))
            clip_impact_s_list.append(imp_s)
            segments.append(norm_p)
            seg_durs.append(dur)

        # Beat-sync: trim each clip's lead-in so its impact lands squarely on a music beat/drop
        trans_mode = (transition or "fade").strip().lower()
        est_td = (
            float(transition_duration or 0.0)
            if (len(segments) >= 2 and trans_mode != "cut" and float(transition_duration or 0.0) > 0.05)
            else 0.0
        )
        if did_beat_sync and beats_info is not None:
            total_est = sum(seg_durs) + 10.0
            beat_targets = _extend_beat_targets(beats_info, horizon_s=total_est)
            cur_pos_s = tc_dur if has_title_card else 0.0
            for list_i, seg_i in enumerate(clip_seg_indices):
                seg_dur = seg_durs[seg_i]
                imp_s = clip_impact_s_list[list_i]
                # Overlap from previous segment if xfade is active
                eff_start_pos = max(0.0, cur_pos_s - (est_td if seg_i > 0 else 0.0))
                natural_impact_pos = eff_start_pos + imp_s
                # Find the closest beat <= natural_impact_pos that keeps >= 0.3s lead-in
                candidates = [
                    b for b in beat_targets
                    if (eff_start_pos + 0.25) <= b <= natural_impact_pos
                ]
                if candidates:
                    target_b = candidates[-1]
                    trim_lead = natural_impact_pos - target_b
                    if 0.04 < trim_lead < (seg_dur - 0.55):
                        trimmed_p = tmp_dir / f"seg_{seg_i:03d}_beat.mp4"
                        new_dur = _trim_segment_lead_in(segments[seg_i], trim_lead, trimmed_p, target_fps)
                        segments[seg_i] = trimmed_p
                        seg_durs[seg_i] = new_dur
                cur_pos_s = eff_start_pos + seg_durs[seg_i]

        needs_post_audio = (valid_music is not None) or bool(synth_audio_fx)
        needs_post_video = bool(spring_fx)
        stitch_target = (tmp_dir / "stitched_pre_post.mp4") if (needs_post_audio or needs_post_video) else dst
        stitch_lufs = normalize_lufs if not needs_post_audio else False

        used_xfade = False
        if len(segments) >= 2 and trans_mode != "cut" and float(transition_duration or 0.0) > 0.05:
            used_xfade = _stitch_with_xfade(
                segments,
                seg_durs,
                stitch_target,
                transition=trans_mode,
                transition_duration=float(transition_duration),
                normalize_lufs=stitch_lufs,
            )

        if not used_xfade:
            _stitch_with_concat_filter(segments, stitch_target, normalize_lufs=stitch_lufs)

        try:
            stitched_dur = _probe_duration_s(str(stitch_target))
        except Exception:
            stitched_dur = sum(seg_durs)

        # Compute beat, drop, and cut timelines when synth_audio_fx or spring_fx is enabled
        beat_times_full: list[float] = []
        drop_times_full: list[float] = []
        cut_times_s: list[float] = []
        if synth_audio_fx or spring_fx:
            cum_t = 0.0
            for idx_s, d_s in enumerate(seg_durs):
                if idx_s > 0:
                    cut_times_s.append(round(max(0.05, cum_t - (est_td if used_xfade else 0.0)), 3))
                cum_t = max(0.0, cum_t - (est_td if (used_xfade and idx_s > 0) else 0.0)) + d_s

            if beats_info is not None:
                beat_times_full = [
                    t for t in _extend_beat_targets(beats_info, horizon_s=stitched_dur)
                    if t < stitched_dur
                ]
                raw_drops = [float(t) for t in (beats_info.get("drop_timestamps") or [])]
                if raw_drops:
                    drop_info = {
                        "bpm": beats_info.get("bpm") or 120.0,
                        "duration_s": beats_info.get("duration_s") or stitched_dur,
                        "beat_timestamps": [],
                        "drop_timestamps": raw_drops,
                    }
                    drop_times_full = [
                        t for t in _extend_beat_targets(drop_info, horizon_s=stitched_dur)
                        if t < stitched_dur
                    ]
                else:
                    drop_times_full = beat_times_full[::4]
            else:
                # Default 120 BPM grid when no music track is supplied
                t_b = 0.5
                while t_b < stitched_dur:
                    beat_times_full.append(round(t_b, 3))
                    t_b += 0.5
                drop_times_full = beat_times_full[3::4]

        did_synth_audio_fx = False
        did_spring_fx = False
        current_video = stitch_target

        if synth_audio_fx:
            from .audio_synth import render_beat_synth_track

            synth_wav = tmp_dir / "beat_synth_fx.wav"
            render_beat_synth_track(
                duration_s=stitched_dur,
                beat_times_s=beat_times_full,
                drop_times_s=drop_times_full,
                cut_times_s=cut_times_s,
                out_wav_path=synth_wav,
            )
            audio_out = (tmp_dir / "mixed_audio_pre_spring.mp4") if needs_post_video else dst
            _mix_music_and_synth_into_montage(
                stitched_path=current_video,
                synth_wav_path=synth_wav,
                output_path=audio_out,
                montage_dur_s=stitched_dur,
                music_path=valid_music,
            )
            current_video = audio_out
            did_synth_audio_fx = True
        elif valid_music is not None:
            audio_out = (tmp_dir / "mixed_music_pre_spring.mp4") if needs_post_video else dst
            _mix_music_into_montage(
                stitched_path=current_video,
                music_path=valid_music,
                output_path=audio_out,
                montage_dur_s=stitched_dur,
                normalize_lufs=normalize_lufs,
            )
            current_video = audio_out

        if spring_fx:
            from .spring_overlay import apply_spring_beat_fx_to_video, render_edge_card_png

            card_png_path: Optional[str] = None
            if has_title_card:
                png_tmp = tmp_dir / "spring_title_card.png"
                card_png_path = render_edge_card_png(
                    title=clean_title,
                    subtitle=f"{len(valid_paths)} HIGHLIGHTS",
                    out_png_path=png_tmp,
                    width=target_w,
                    height=target_h,
                )
            apply_spring_beat_fx_to_video(
                input_video=str(current_video),
                output_video=str(dst),
                beat_times_s=beat_times_full,
                drop_times_s=drop_times_full,
                title_card_png=card_png_path,
                card_duration_s=tc_dur if has_title_card else 2.2,
            )
            did_spring_fx = True

        try:
            final_dur_s = _probe_duration_s(str(dst))
        except Exception:
            final_dur_s = sum(seg_durs)

        return {
            "output_path": str(dst),
            "duration_ms": int(round(final_dur_s * 1000)),
            "clips_used": len(valid_paths),
            "beat_synced": did_beat_sync,
            "bpm": round(detected_bpm, 2),
            "speed_ramped": did_speed_ramp,
            "title_card_used": has_title_card,
            "spring_fx_applied": did_spring_fx,
            "synth_audio_fx_applied": did_synth_audio_fx,
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


create_compilation = build_themed_compilation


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
