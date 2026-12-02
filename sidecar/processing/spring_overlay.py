"""Hybrid Two-Tier 60fps Beat-Locked Spring-Physics Compositor & Edge Glassmorphic Card Renderer."""
from __future__ import annotations

import html
import math
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

import cv2
import numpy as np

from .clip import _WIN_NO_WINDOW, _ffmpeg_bin, _video_encoder_candidates


@dataclass(frozen=True)
class DampedSpring:
    """Analytical & RK4 damped harmonic oscillator: m*x'' + c*x' + k*x = 0."""

    stiffness: float = 180.0
    damping: float = 12.0
    mass: float = 0.8

    @property
    def omega_0(self) -> float:
        return math.sqrt(max(1e-6, self.stiffness) / max(1e-6, self.mass))

    @property
    def zeta(self) -> float:
        return max(0.0, self.damping) / (2.0 * math.sqrt(max(1e-6, self.stiffness * self.mass)))

    @property
    def omega_d(self) -> float:
        z = self.zeta
        if z < 1.0:
            return self.omega_0 * math.sqrt(max(1e-12, 1.0 - z * z))
        return 0.0

    def impulse(self, dt: np.ndarray | float) -> np.ndarray:
        """Exact analytical unit-peak impulse response for dt >= 0 (0 for dt < 0).

        Normalized so the primary positive peak equals 1.0.
        """
        arr = np.asarray(dt, dtype=np.float64)
        out = np.zeros_like(arr, dtype=np.float64)
        mask = arr > 0.0
        if not np.any(mask):
            return out

        t = arr[mask]
        w0 = self.omega_0
        z = self.zeta

        if z < 1.0 - 1e-6:
            wd = self.omega_d
            # Peak occurs at t_peak = atan(sqrt(1-z^2)/z) / wd
            t_peak = math.atan2(math.sqrt(1.0 - z * z), max(z, 1e-9)) / wd
            peak_val = math.exp(-z * w0 * t_peak) * math.sin(wd * t_peak)
            norm = 1.0 / max(peak_val, 1e-9)
            resp = norm * np.exp(-z * w0 * t) * np.sin(wd * t)
        elif abs(z - 1.0) <= 1e-6:
            # Critically damped: h(t) = w0 * t * exp(-w0 * t), peak = 1/e at t = 1/w0
            resp = math.e * (w0 * t) * np.exp(-w0 * t)
        else:
            # Overdamped: two real decay roots r1, r2
            s = math.sqrt(z * z - 1.0)
            r1 = w0 * (z - s)
            r2 = w0 * (z + s)
            t_peak = math.log(r2 / r1) / max(r2 - r1, 1e-9)
            peak_val = math.exp(-r1 * t_peak) - math.exp(-r2 * t_peak)
            norm = 1.0 / max(peak_val, 1e-9)
            resp = norm * (np.exp(-r1 * t) - np.exp(-r2 * t))

        out[mask] = resp
        return out

    def step(self, dt: np.ndarray | float) -> np.ndarray:
        """Exact analytical unit-step response (0 -> 1 with spring overshoot when underdamped)."""
        arr = np.asarray(dt, dtype=np.float64)
        out = np.zeros_like(arr, dtype=np.float64)
        mask = arr > 0.0
        if not np.any(mask):
            return out

        t = arr[mask]
        w0 = self.omega_0
        z = self.zeta

        if z < 1.0 - 1e-6:
            wd = self.omega_d
            coef = z / math.sqrt(1.0 - z * z)
            out[mask] = 1.0 - np.exp(-z * w0 * t) * (np.cos(wd * t) + coef * np.sin(wd * t))
        elif abs(z - 1.0) <= 1e-6:
            out[mask] = 1.0 - (1.0 + w0 * t) * np.exp(-w0 * t)
        else:
            s = math.sqrt(z * z - 1.0)
            r1 = w0 * (z - s)
            r2 = w0 * (z + s)
            out[mask] = 1.0 - (r2 * np.exp(-r1 * t) - r1 * np.exp(-r2 * t)) / max(r2 - r1, 1e-9)

        return out

    def step_rk4(
        self,
        x: float,
        v: float,
        dt: float,
        target: float = 0.0,
    ) -> tuple[float, float]:
        """Advance (position, velocity) by dt seconds using 4th-order Runge-Kutta integration."""
        k = self.stiffness
        c = self.damping
        inv_m = 1.0 / max(1e-6, self.mass)

        def accel(pos: float, vel: float) -> float:
            return (-k * (pos - target) - c * vel) * inv_m

        k1_x = v
        k1_v = accel(x, v)

        k2_x = v + 0.5 * dt * k1_v
        k2_v = accel(x + 0.5 * dt * k1_x, k2_x)

        k3_x = v + 0.5 * dt * k2_v
        k3_v = accel(x + 0.5 * dt * k2_x, k3_x)

        k4_x = v + dt * k3_v
        k4_v = accel(x + dt * k3_x, k4_x)

        nx = x + (dt / 6.0) * (k1_x + 2.0 * k2_x + 2.0 * k3_x + k4_x)
        nv = v + (dt / 6.0) * (k1_v + 2.0 * k2_v + 2.0 * k3_v + k4_v)
        return nx, nv


def evaluate_spring_envelope(
    times_s: Sequence[float] | np.ndarray,
    trigger_times_s: Sequence[float] | np.ndarray,
    stiffness: float = 180.0,
    damping: float = 12.0,
    mass: float = 0.8,
) -> np.ndarray:
    """Evaluate the beat-locked damped spring envelope in [0, 1+] across all trigger times."""
    t_arr = np.asarray(times_s, dtype=np.float64)
    if t_arr.size == 0:
        return np.zeros(0, dtype=np.float32)

    triggers = np.asarray(list(trigger_times_s or []), dtype=np.float64)
    if triggers.size == 0:
        return np.zeros(t_arr.shape, dtype=np.float32)

    spring = DampedSpring(stiffness=stiffness, damping=damping, mass=mass)
    env = np.zeros(t_arr.shape, dtype=np.float64)

    # Active horizon where exp(-zeta * w0 * dt) > 1e-4
    decay_rate = max(0.5, spring.zeta * spring.omega_0)
    horizon_s = min(6.0, 9.5 / decay_rate)

    for trig in triggers:
        dt = t_arr - float(trig)
        active = (dt > 0.0) & (dt <= horizon_s)
        if np.any(active):
            # Rectify each impulse contribution to keep energy non-negative while allowing
            # closely spaced beats to superimpose smoothly above 1.0 ([0, 1+]).
            resp = spring.impulse(dt[active])
            env[active] += np.maximum(0.0, resp)

    return np.maximum(0.0, env).astype(np.float32)


def _find_msedge_bin() -> Optional[str]:
    """Locate Microsoft Edge executable on Windows without bundling any browser deps."""
    for name in ("msedge", "msedge.exe"):
        found = shutil.which(name)
        if found:
            return found

    if sys.platform == "win32":
        candidates = [
            Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
            Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        ]
        for cand in candidates:
            if cand.is_file():
                return str(cand)
    return None


def _render_card_opencv_fallback(
    title: str,
    subtitle: str,
    out_png_path: Path,
    width: int,
    height: int,
) -> str:
    """Render a clean glassmorphic RGBA title card using pure OpenCV + NumPy."""
    canvas = np.zeros((height, width, 4), dtype=np.uint8)

    # Centered glass card bounding box
    card_w = int(width * 0.72)
    card_h = int(height * 0.28)
    x0 = (width - card_w) // 2
    y0 = (height - card_h) // 2
    x1 = x0 + card_w
    y1 = y0 + card_h

    # Translucent dark slate glass fill (BGRA)
    panel = np.zeros_like(canvas)
    cv2.rectangle(panel, (x0, y0), (x1, y1), (28, 18, 14, 198), thickness=-1)

    # Top subtle highlight band inside the glass card
    gloss_h = max(4, card_h // 5)
    cv2.rectangle(panel, (x0 + 2, y0 + 2), (x1 - 2, y0 + gloss_h), (64, 52, 46, 212), thickness=-1)

    # Crisp neon-cyan accent border + left accent bar
    cv2.rectangle(panel, (x0, y0), (x1, y1), (255, 224, 64, 235), thickness=3)
    cv2.rectangle(panel, (x0, y0), (x0 + max(8, width // 120), y1), (255, 180, 40, 255), thickness=-1)

    canvas = panel

    # Typography
    safe_title = (title or "GAMEPILOT").strip()[:64]
    safe_sub = (subtitle or "").strip()[:96]
    font = cv2.FONT_HERSHEY_DUPLEX

    title_scale = max(0.8, min(2.4, (width / 1280.0) * 1.65))
    title_thick = max(2, int(round(title_scale * 1.8)))
    (tw, th), _ = cv2.getTextSize(safe_title, font, title_scale, title_thick)
    if tw > card_w - 64 and tw > 0:
        title_scale *= (card_w - 64) / float(tw)
        (tw, th), _ = cv2.getTextSize(safe_title, font, title_scale, title_thick)

    tx = x0 + (card_w - tw) // 2
    ty = y0 + int(card_h * (0.48 if safe_sub else 0.58)) + th // 2

    # Drop shadow + crisp white title
    cv2.putText(canvas, safe_title, (tx + 2, ty + 3), font, title_scale, (0, 0, 0, 210), title_thick + 2, cv2.LINE_AA)
    cv2.putText(canvas, safe_title, (tx, ty), font, title_scale, (255, 250, 245, 255), title_thick, cv2.LINE_AA)

    if safe_sub:
        sub_scale = max(0.5, title_scale * 0.45)
        sub_thick = max(1, int(round(sub_scale * 1.6)))
        (sw, sh), _ = cv2.getTextSize(safe_sub, font, sub_scale, sub_thick)
        if sw > card_w - 64 and sw > 0:
            sub_scale *= (card_w - 64) / float(sw)
            (sw, sh), _ = cv2.getTextSize(safe_sub, font, sub_scale, sub_thick)
        sx = x0 + (card_w - sw) // 2
        sy = min(y1 - 18, ty + sh + max(18, int(card_h * 0.14)))
        cv2.putText(canvas, safe_sub, (sx, sy), font, sub_scale, (255, 224, 128, 245), sub_thick, cv2.LINE_AA)

    out_png_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_png_path), canvas)
    return str(out_png_path)


def render_edge_card_png(
    title: str,
    subtitle: str,
    out_png_path: str | Path,
    width: int = 1280,
    height: int = 720,
    force_fallback: bool = False,
) -> str:
    """Render a transparent glassmorphic HTML/CSS title slate via headless msedge.exe.

    Falls back cleanly to pure OpenCV RGBA rendering if Edge is unavailable or fails.
    """
    out_p = Path(out_png_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    w = max(160, int(width))
    h = max(90, int(height))

    edge_bin = None if force_fallback else _find_msedge_bin()
    if edge_bin:
        esc_title = html.escape((title or "GAMEPILOT").strip())
        esc_sub = html.escape((subtitle or "").strip())
        html_doc = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>
  html, body {{
    margin: 0; padding: 0; width: {w}px; height: {h}px;
    background: transparent; overflow: hidden;
    display: flex; align-items: center; justify-content: center;
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
  }}
  .card {{
    max-width: 76%;
    padding: 34px 56px;
    border-radius: 22px;
    background: linear-gradient(135deg, rgba(15, 20, 34, 0.80), rgba(10, 13, 24, 0.66));
    border: 2px solid rgba(56, 224, 255, 0.72);
    box-shadow: 0 24px 64px rgba(0, 0, 0, 0.55), inset 0 1px 0 rgba(255, 255, 255, 0.22);
    text-align: center;
  }}
  .title {{
    color: #f8fbff;
    font-size: {max(28, int(w * 0.044))}px;
    font-weight: 800;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    text-shadow: 0 4px 20px rgba(0, 0, 0, 0.65);
  }}
  .subtitle {{
    margin-top: 12px;
    color: #7ee8ff;
    font-size: {max(16, int(w * 0.018))}px;
    font-weight: 600;
    letter-spacing: 0.14em;
    text-transform: uppercase;
  }}
</style>
</head>
<body>
  <div class="card">
    <div class="title">{esc_title}</div>
    {"<div class='subtitle'>" + esc_sub + "</div>" if esc_sub else ""}
  </div>
</body>
</html>"""
        tmp_html = Path(tempfile.mktemp(suffix=".html", prefix="gp_card_"))
        try:
            tmp_html.write_text(html_doc, encoding="utf-8")
            cmd = [
                edge_bin,
                "--headless",
                "--disable-gpu",
                "--hide-scrollbars",
                "--default-background-color=00000000",
                f"--window-size={w},{h}",
                f"--screenshot={out_p.resolve()}",
                tmp_html.resolve().as_uri(),
            ]
            res = subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6.0,
                creationflags=_WIN_NO_WINDOW,
            )
            if res.returncode == 0 and out_p.is_file() and out_p.stat().st_size > 200:
                img = cv2.imread(str(out_p), cv2.IMREAD_UNCHANGED)
                if img is not None and img.ndim == 3 and img.shape[2] == 4:
                    if img.shape[1] != w or img.shape[0] != h:
                        img = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
                        cv2.imwrite(str(out_p), img)
                    return str(out_p)
        except Exception:
            pass
        finally:
            tmp_html.unlink(missing_ok=True)

    return _render_card_opencv_fallback(title, subtitle, out_p, w, h)


def _alpha_blend_card(
    frame_bgr: np.ndarray,
    card_bgra: np.ndarray,
    scale: float,
    y_offset_px: int,
    opacity: float,
) -> np.ndarray:
    """Composite an RGBA card onto frame_bgr with spring scale, vertical slide, and opacity."""
    if opacity <= 0.01 or scale <= 0.05:
        return frame_bgr

    h, w = frame_bgr.shape[:2]
    ch, cw = card_bgra.shape[:2]
    new_w = max(2, int(round(cw * scale)))
    new_h = max(2, int(round(ch * scale)))

    if new_w != cw or new_h != ch:
        scaled = cv2.resize(card_bgra, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    else:
        scaled = card_bgra

    # Center on frame with y_offset_px
    dst_x0 = (w - new_w) // 2
    dst_y0 = (h - new_h) // 2 + y_offset_px

    src_x0 = max(0, -dst_x0)
    src_y0 = max(0, -dst_y0)
    ix0 = max(0, dst_x0)
    iy0 = max(0, dst_y0)
    ix1 = min(w, dst_x0 + new_w)
    iy1 = min(h, dst_y0 + new_h)

    if ix1 <= ix0 or iy1 <= iy0:
        return frame_bgr

    roi_card = scaled[src_y0 : src_y0 + (iy1 - iy0), src_x0 : src_x0 + (ix1 - ix0)]
    alpha = (roi_card[:, :, 3:4].astype(np.float32) / 255.0) * float(np.clip(opacity, 0.0, 1.0))
    fg = roi_card[:, :, :3].astype(np.float32)
    bg = frame_bgr[iy0:iy1, ix0:ix1].astype(np.float32)
    blended = fg * alpha + bg * (1.0 - alpha)
    frame_bgr[iy0:iy1, ix0:ix1] = np.clip(blended, 0, 255).astype(np.uint8)
    return frame_bgr


def apply_spring_beat_fx_to_video(
    input_video: str,
    output_video: str,
    beat_times_s: Sequence[float],
    drop_times_s: Sequence[float],
    title_card_png: Optional[str] = None,
    card_duration_s: float = 2.2,
) -> dict:
    """Stream video frames through beat-locked spring-physics FX and pipe into bundled FFmpeg.

    Applies beat-reactive micro-zoom punch, border/vignette glow pulse, subtle audio-reactive
    beat bar, and spring-animated title card overlay while preserving the input audio stream.
    """
    in_path = Path(input_video)
    if not in_path.is_file():
        raise FileNotFoundError(f"Input video not found: {input_video}")

    out_path = Path(output_video)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cap = cv2.VideoCapture(str(in_path))
    if not cap.isOpened():
        raise RuntimeError(f"Failed to open video: {input_video}")

    try:
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if fps <= 1.0 or fps > 240.0:
            fps = 30.0
        est_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if width <= 0 or height <= 0:
            raise RuntimeError(f"Invalid video dimensions ({width}x{height}) for {input_video}")

        # Load optional transparent title card
        card_bgra: Optional[np.ndarray] = None
        if title_card_png and Path(title_card_png).is_file():
            loaded = cv2.imread(str(title_card_png), cv2.IMREAD_UNCHANGED)
            if loaded is not None and loaded.ndim == 3:
                if loaded.shape[2] == 3:
                    alpha_ch = np.full((loaded.shape[0], loaded.shape[1], 1), 255, dtype=np.uint8)
                    loaded = np.concatenate([loaded, alpha_ch], axis=2)
                if loaded.shape[1] != width or loaded.shape[0] != height:
                    loaded = cv2.resize(loaded, (width, height), interpolation=cv2.INTER_AREA)
                card_bgra = loaded

        # Precompute radial border/vignette glow mask in [0, 1]
        yy = np.linspace(-1.0, 1.0, height, dtype=np.float32)[:, None]
        xx = np.linspace(-1.0, 1.0, width, dtype=np.float32)[None, :]
        radial = np.sqrt(xx * xx + yy * yy)
        border_mask = np.clip((radial - 0.62) / 0.55, 0.0, 1.0) ** 1.8
        glow_color_bgr = np.array([255.0, 210.0, 64.0], dtype=np.float32)  # electric cyan-blue

        # Precompute spring envelopes over estimated frame count (expand dynamically if needed)
        n_pre = max(est_frames + 30, int(fps * 10))
        times_pre = np.arange(n_pre, dtype=np.float64) / fps
        beat_env = evaluate_spring_envelope(times_pre, beat_times_s, stiffness=210.0, damping=14.0, mass=0.75)
        drop_env = evaluate_spring_envelope(times_pre, drop_times_s, stiffness=150.0, damping=10.0, mass=0.90)
        card_spring = DampedSpring(stiffness=180.0, damping=12.0, mass=0.8)

        ffmpeg_exe = _ffmpeg_bin()
        enc_candidates = _video_encoder_candidates("h264", high_quality=False)
        # Ensure ultrafast software fallback is always available
        enc_candidates.append(["-c:v", "libx264", "-preset", "ultrafast", "-crf", "20"])

        last_err = ""
        for enc_args in enc_candidates:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            cmd = [
                ffmpeg_exe,
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostats",
                "-y",
                "-f",
                "rawvideo",
                "-vcodec",
                "rawvideo",
                "-pix_fmt",
                "bgr24",
                "-s",
                f"{width}x{height}",
                "-r",
                f"{fps:.6f}",
                "-i",
                "-",
                "-i",
                str(in_path),
                "-map",
                "0:v:0",
                "-map",
                "1:a?",
                *enc_args,
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "copy",
                "-shortest",
                "-movflags",
                "+faststart",
                str(out_path),
            ]
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=_WIN_NO_WINDOW,
            )
            stderr_chunks: list[bytes] = []

            def _drain_err() -> None:
                if proc.stderr is not None:
                    stderr_chunks.append(proc.stderr.read())

            err_thread = threading.Thread(target=_drain_err, daemon=True)
            err_thread.start()

            frames_written = 0
            pipe_broken = False
            try:
                while True:
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        break

                    if frames_written >= beat_env.shape[0]:
                        extra_t = np.arange(frames_written, frames_written + int(fps * 10), dtype=np.float64) / fps
                        beat_env = np.concatenate([
                            beat_env,
                            evaluate_spring_envelope(extra_t, beat_times_s, stiffness=210.0, damping=14.0, mass=0.75),
                        ])
                        drop_env = np.concatenate([
                            drop_env,
                            evaluate_spring_envelope(extra_t, drop_times_s, stiffness=150.0, damping=10.0, mass=0.90),
                        ])

                    b_val = float(beat_env[frames_written])
                    d_val = float(drop_env[frames_written])
                    energy = min(1.5, 0.55 * b_val + 0.95 * d_val)

                    # 1. Beat-reactive micro-zoom punch
                    zoom = 1.0 + 0.022 * min(1.4, b_val) + 0.052 * min(1.4, d_val)
                    if zoom > 1.0015:
                        crop_w = max(2, int(round(width / zoom)))
                        crop_h = max(2, int(round(height / zoom)))
                        cx0 = (width - crop_w) // 2
                        cy0 = (height - crop_h) // 2
                        cropped = frame[cy0 : cy0 + crop_h, cx0 : cx0 + crop_w]
                        frame = cv2.resize(cropped, (width, height), interpolation=cv2.INTER_LINEAR)

                    # 2. Border / vignette glow pulse
                    if energy > 0.04:
                        glow_strength = min(0.32, energy * 0.22)
                        frame_f = frame.astype(np.float32)
                        frame_f += (border_mask[:, :, None] * glow_strength) * glow_color_bgr[None, None, :]
                        frame = np.clip(frame_f, 0, 255).astype(np.uint8)

                    # 3. Subtle audio-reactive beat bar along bottom edge
                    bar_h = max(3, height // 140)
                    bar_frac = float(np.clip(0.18 + 0.45 * b_val + 0.42 * d_val, 0.12, 1.0))
                    bar_w = int(round(width * bar_frac))
                    bx0 = (width - bar_w) // 2
                    by0 = height - bar_h - max(4, height // 90)
                    bar_alpha = float(np.clip(0.28 + 0.55 * energy, 0.25, 0.90))
                    roi = frame[by0 : by0 + bar_h, bx0 : bx0 + bar_w].astype(np.float32)
                    bar_col = np.array([255.0, 224.0, 80.0], dtype=np.float32)
                    frame[by0 : by0 + bar_h, bx0 : bx0 + bar_w] = np.clip(
                        roi * (1.0 - bar_alpha) + bar_col * bar_alpha, 0, 255
                    ).astype(np.uint8)

                    # 4. Spring-animated title card overlay
                    t_cur = frames_written / fps
                    if card_bgra is not None and t_cur < card_duration_s:
                        s_val = float(card_spring.step(t_cur))
                        scale = 0.86 + 0.14 * s_val
                        y_off = int(round((1.0 - s_val) * (height * 0.05)))
                        fade_out_s = min(0.35, card_duration_s * 0.25)
                        if t_cur > card_duration_s - fade_out_s:
                            opacity = max(0.0, (card_duration_s - t_cur) / max(1e-4, fade_out_s))
                        else:
                            opacity = min(1.0, t_cur / 0.12)
                        frame = _alpha_blend_card(frame, card_bgra, scale=scale, y_offset_px=y_off, opacity=opacity)

                    if proc.stdin is not None:
                        try:
                            proc.stdin.write(frame.tobytes())
                        except BrokenPipeError:
                            pipe_broken = True
                            break
                    frames_written += 1
            finally:
                if proc.stdin is not None:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
                proc.wait(timeout=30)
                err_thread.join(timeout=5)
                if proc.stderr is not None:
                    try:
                        proc.stderr.close()
                    except OSError:
                        pass

            if not pipe_broken and proc.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 1000:
                return {
                    "output_path": str(out_path),
                    "frames_processed": frames_written,
                    "fps": round(fps, 3),
                    "width": width,
                    "height": height,
                    "title_card_applied": bool(card_bgra is not None),
                }
            last_err = b"".join(stderr_chunks).decode("utf-8", errors="replace")

        raise RuntimeError(f"Spring beat FX video render failed: {last_err[-300:]}")
    finally:
        cap.release()
