"""Zero-key procedural animated visual effects (VFX) engine with 8-bit alpha output."""
from __future__ import annotations

import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

_WIN_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0

BUILTIN_VFX_PRESETS: list[dict] = [
    {
        "id": "explosion",
        "name": "Explosion",
        "description": "Multi-frame expanding fiery explosion with shockwave ring, core flash, and rising embers.",
        "category": "impact",
        "render_mode": "overlay",
        "default_sfx": "explosion",
        "default_duration_s": 0.85,
        "default_scale": 0.42,
        "full_frame": False,
    },
    {
        "id": "shockwave",
        "name": "Shockwave",
        "description": "Expanding glowing cyan and white energy shockwave ring.",
        "category": "impact",
        "render_mode": "overlay",
        "default_sfx": "vine_boom",
        "default_duration_s": 0.65,
        "default_scale": 0.44,
        "full_frame": False,
    },
    {
        "id": "fire_sparks",
        "name": "Fire Sparks",
        "description": "Animated burst of glowing orange and gold sparks radiating outward.",
        "category": "energy",
        "render_mode": "overlay",
        "default_sfx": "whoosh",
        "default_duration_s": 1.0,
        "default_scale": 0.48,
        "full_frame": False,
    },
    {
        "id": "confetti",
        "name": "Confetti Burst",
        "description": "Colorful tumbling confetti particles bursting outward.",
        "category": "celebration",
        "render_mode": "overlay",
        "default_sfx": "cheer",
        "default_duration_s": 1.4,
        "default_scale": 0.56,
        "full_frame": False,
    },
    {
        "id": "comic_boom",
        "name": "Comic BOOM!",
        "description": "Animated comic-book jagged impact starburst with bold BOOM! pop-in.",
        "category": "comic",
        "render_mode": "overlay",
        "default_sfx": "vine_boom",
        "default_duration_s": 0.75,
        "default_scale": 0.44,
        "full_frame": False,
    },
    {
        "id": "screen_flash",
        "name": "Impact Flash",
        "description": "Crisp radial white and gold camera impact flash fading out.",
        "category": "screen",
        "render_mode": "overlay",
        "default_sfx": "hit",
        "default_duration_s": 0.35,
        "default_scale": 1.0,
        "full_frame": True,
    },
    {
        "id": "speed_lines",
        "name": "Speed Lines",
        "description": "Animated radial anime action lines around the frame edges.",
        "category": "screen",
        "render_mode": "overlay",
        "default_sfx": "whoosh",
        "default_duration_s": 1.2,
        "default_scale": 1.0,
        "full_frame": True,
    },
    {
        "id": "glitch_hit",
        "name": "Glitch Hit",
        "description": "Timed RGB chromatic aberration and scanline impact burst on the video stream.",
        "category": "screen",
        "render_mode": "stream_filter",
        "default_sfx": "hit",
        "default_duration_s": 0.45,
        "default_scale": 1.0,
        "full_frame": True,
    },
]

_PRESET_BY_ID: dict[str, dict] = {p["id"]: p for p in BUILTIN_VFX_PRESETS}
OVERLAY_VFX_IDS: frozenset[str] = frozenset(
    p["id"] for p in BUILTIN_VFX_PRESETS if p["render_mode"] == "overlay"
)
ATTACHABLE_VFX_EFFECTS: frozenset[str] = frozenset(
    {"explosion", "shockwave", "fire_sparks", "confetti", "comic_boom", "screen_flash"}
)
FULL_FRAME_VFX_IDS: frozenset[str] = frozenset(
    p["id"] for p in BUILTIN_VFX_PRESETS if p.get("full_frame")
)


def get_vfx_preset(preset_id: str) -> Optional[dict]:
    """Look up a built-in VFX preset by id."""
    key = str(preset_id or "").strip().lower().replace("-", "_").replace(" ", "_")
    preset = _PRESET_BY_ID.get(key)
    return dict(preset) if preset is not None else None


def _resolve_ffmpeg_bin() -> Optional[str]:
    """Find FFmpeg on PATH, frozen sidecar directory, or bundled repo binaries."""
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
    return None


def _polar_grid(size: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    ys, xs = np.mgrid[0:size, 0:size].astype(np.float32)
    half = (size - 1) * 0.5
    dx = (xs - half) / max(1.0, half)
    dy = (ys - half) / max(1.0, half)
    r = np.sqrt(dx * dx + dy * dy)
    theta = np.arctan2(dy, dx)
    return dx, dy, r, theta


def _render_explosion_frame(
    t: float,
    size: int,
    r: np.ndarray,
    theta: np.ndarray,
) -> np.ndarray:
    expand = 0.20 + 0.78 * (1.0 - (1.0 - t) ** 2.6)
    fade = min(1.0, t / 0.08) * max(0.0, 1.0 - max(0.0, (t - 0.52) / 0.48) ** 1.35)

    spikes = 0.72 + 0.28 * np.abs(np.cos(theta * 7.0 + t * 2.2)) * (0.76 + 0.24 * np.sin(theta * 11.0 - t * 3.1))
    r_eff = r / np.maximum(0.22, spikes * expand)

    core_flash = max(0.0, 1.0 - t / 0.42)
    core = np.clip(1.0 - r_eff / 0.46, 0.0, 1.0) * (0.45 + 0.55 * core_flash)
    fire = np.clip(1.0 - r_eff / 0.96, 0.0, 1.0) * fade

    ring_r = 0.14 + 0.84 * (t ** 0.72)
    ring_w = 0.032 + 0.035 * t
    ring_fade = max(0.0, 1.0 - t * 1.15)
    ring = np.exp(-((r - ring_r) ** 2) / (2.0 * ring_w * ring_w)) * ring_fade * 0.90

    smoke_r = 0.18 + 0.65 * t
    smoke = np.clip(1.0 - np.abs(r - smoke_r) / 0.24, 0.0, 1.0) * max(0.0, (t - 0.25) / 0.75) * fade * 0.35

    alpha = np.clip(np.maximum(np.maximum(fire ** 1.1, ring), smoke), 0.0, 1.0)
    b = np.clip((core ** 1.35) * 255.0 + ring * 130.0 + smoke * 45.0, 0, 255)
    g = np.clip(core * 255.0 + fire * 180.0 + ring * 220.0 + smoke * 50.0, 0, 255)
    red = np.clip((fire ** 0.52) * 255.0 + ring * 255.0 + smoke * 65.0, 0, 255)
    a = np.clip(alpha * 255.0, 0, 255)
    bgra = np.stack([b, g, red, a], axis=-1).astype(np.uint8)

    # Rising glowing embers
    rng = np.random.default_rng(101)
    n_embers = 22
    angles = rng.uniform(0.0, 2.0 * math.pi, size=n_embers)
    speeds = rng.uniform(0.32, 0.92, size=n_embers)
    radii = rng.integers(max(2, size // 110), max(4, size // 55), size=n_embers)
    cx = cy = size * 0.5
    ember_alpha = int(max(0.0, min(1.0, (1.0 - t) * 1.4)) * 255)
    if ember_alpha > 8:
        for i in range(n_embers):
            dist = speeds[i] * (0.15 + 0.85 * (t ** 0.8)) * (size * 0.46)
            ex = int(round(cx + math.cos(angles[i]) * dist))
            ey = int(round(cy + math.sin(angles[i]) * dist - (t * t) * size * 0.16))
            if 0 <= ex < size and 0 <= ey < size:
                rad = int(radii[i])
                cv2.circle(bgra, (ex, ey), rad + 1, (40, 150, 255, int(ember_alpha * 0.65)), -1, cv2.LINE_AA)
                cv2.circle(bgra, (ex, ey), max(1, rad - 1), (190, 245, 255, ember_alpha), -1, cv2.LINE_AA)

    return bgra


def _render_shockwave_frame(t: float, r: np.ndarray) -> np.ndarray:
    ring_r = 0.08 + 0.86 * (1.0 - (1.0 - t) ** 1.9)
    ring_w = 0.030 + 0.025 * t
    env = min(1.0, t / 0.06) * max(0.0, (1.0 - t) ** 1.15)

    outer = np.exp(-((r - ring_r) ** 2) / (2.0 * ring_w * ring_w)) * env
    inner_r = max(0.03, ring_r * 0.72)
    inner = np.exp(-((r - inner_r) ** 2) / (2.0 * (ring_w * 0.75) ** 2)) * env * 0.55
    core_pop = np.exp(-(r * r) / (2.0 * 0.11 * 0.11)) * max(0.0, 1.0 - t / 0.28) * 0.85

    energy = np.clip(outer + inner + core_pop, 0.0, 1.0)
    hot = np.clip(outer ** 1.6 + core_pop, 0.0, 1.0)

    b = np.clip(energy * 255.0, 0, 255)
    g = np.clip(energy * 235.0 + hot * 40.0, 0, 255)
    red = np.clip(hot * 255.0 + energy * 85.0, 0, 255)
    a = np.clip(energy * 255.0, 0, 255)
    return np.stack([b, g, red, a], axis=-1).astype(np.uint8)


def _render_fire_sparks_frame(t: float, size: int) -> np.ndarray:
    bgra = np.zeros((size, size, 4), dtype=np.uint8)
    rng = np.random.default_rng(202)
    n_sparks = 36
    angles = rng.uniform(0.0, 2.0 * math.pi, size=n_sparks)
    speeds = rng.uniform(0.30, 0.98, size=n_sparks)
    phases = rng.uniform(0.0, 0.18, size=n_sparks)
    widths = rng.integers(max(2, size // 120), max(4, size // 60), size=n_sparks)

    cx = cy = size * 0.5
    max_r = size * 0.46

    for i in range(n_sparks):
        lt = (t - phases[i]) / max(0.15, 1.0 - phases[i])
        if lt <= 0.0 or lt >= 1.0:
            continue
        fade = min(1.0, lt / 0.10) * max(0.0, (1.0 - lt) ** 1.2)
        twinkle = 0.75 + 0.25 * math.sin(lt * 26.0 + i * 1.7)
        alpha = int(max(0.0, min(1.0, fade * twinkle)) * 255)
        if alpha < 8:
            continue

        dist = speeds[i] * (lt ** 0.72) * max_r
        prev_lt = max(0.0, lt - 0.085)
        prev_dist = speeds[i] * (prev_lt ** 0.72) * max_r

        grav = (lt * lt) * size * 0.14
        prev_grav = (prev_lt * prev_lt) * size * 0.14

        x1 = int(round(cx + math.cos(angles[i]) * dist))
        y1 = int(round(cy + math.sin(angles[i]) * dist + grav))
        x0 = int(round(cx + math.cos(angles[i]) * prev_dist))
        y0 = int(round(cy + math.sin(angles[i]) * prev_dist + prev_grav))

        thickness = int(widths[i])
        # Orange glow streak + hot gold-white tip
        cv2.line(bgra, (x0, y0), (x1, y1), (20, 130, 255, int(alpha * 0.72)), thickness + 2, cv2.LINE_AA)
        cv2.line(bgra, (x0, y0), (x1, y1), (110, 225, 255, alpha), max(1, thickness), cv2.LINE_AA)
        cv2.circle(bgra, (x1, y1), max(1, thickness), (210, 248, 255, alpha), -1, cv2.LINE_AA)

    return bgra


def _render_confetti_frame(t: float, size: int) -> np.ndarray:
    bgra = np.zeros((size, size, 4), dtype=np.uint8)
    rng = np.random.default_rng(303)
    palette_bgr = [
        (45, 210, 255),   # vivid yellow-gold
        (238, 211, 34),   # cyan
        (180, 75, 255),   # magenta
        (95, 225, 85),    # lime
        (60, 130, 255),   # orange
        (135, 115, 255),  # coral
    ]
    n_pieces = 48
    angles = rng.uniform(0.0, 2.0 * math.pi, size=n_pieces)
    speeds = rng.uniform(0.22, 0.92, size=n_pieces)
    spin_rates = rng.uniform(4.0, 12.0, size=n_pieces)
    spin_phases = rng.uniform(0.0, 2.0 * math.pi, size=n_pieces)
    color_idx = rng.integers(0, len(palette_bgr), size=n_pieces)
    piece_w = rng.uniform(size * 0.024, size * 0.044, size=n_pieces)
    piece_h = rng.uniform(size * 0.012, size * 0.024, size=n_pieces)

    cx = size * 0.5
    cy = size * 0.42
    max_r = size * 0.45
    fade = min(1.0, t / 0.08) * max(0.0, 1.0 - max(0.0, (t - 0.72) / 0.28))
    alpha = int(fade * 255)
    if alpha < 6:
        return bgra

    for i in range(n_pieces):
        drag = 1.0 - math.exp(-t * 3.4)
        dist = speeds[i] * drag * max_r
        sway = math.sin(t * 7.5 + spin_phases[i]) * size * 0.025
        px = cx + math.cos(angles[i]) * dist + sway
        py = cy + math.sin(angles[i]) * dist + (t * t) * size * 0.34

        rot = spin_phases[i] + t * spin_rates[i]
        flip = 0.25 + 0.75 * abs(math.cos(rot * 1.4))
        hw = piece_w[i] * 0.5
        hh = piece_h[i] * 0.5 * flip

        cos_a = math.cos(rot)
        sin_a = math.sin(rot)
        corners = np.array(
            [[-hw, -hh], [hw, -hh], [hw, hh], [-hw, hh]],
            dtype=np.float32,
        )
        rot_m = np.array([[cos_a, -sin_a], [sin_a, cos_a]], dtype=np.float32)
        pts = np.round(corners @ rot_m.T + np.array([px, py], dtype=np.float32)).astype(np.int32)
        b_c, g_c, r_c = palette_bgr[int(color_idx[i])]
        cv2.fillConvexPoly(bgra, pts, (b_c, g_c, r_c, alpha), cv2.LINE_AA)

    return bgra


def _render_comic_boom_frame(t: float, size: int) -> np.ndarray:
    bgra = np.zeros((size, size, 4), dtype=np.uint8)
    # Elastic pop-in -> hold -> snappy fade-out
    if t < 0.22:
        p = t / 0.22
        scale = 0.20 + 0.94 * (1.0 - (1.0 - p) ** 2.5)
    elif t < 0.36:
        p = (t - 0.22) / 0.14
        scale = 1.14 - 0.14 * p
    else:
        scale = 1.0 + 0.04 * math.sin((t - 0.36) * 20.0)

    fade = min(1.0, t / 0.07) * max(0.0, 1.0 - max(0.0, (t - 0.74) / 0.26))
    alpha = int(fade * 255)
    if alpha < 6:
        return bgra

    cx = cy = size * 0.5
    n_spikes = 14
    outer_pts = []
    inner_pts = []
    base_r = size * 0.42 * scale
    rot_off = 0.12 * math.sin(t * 14.0)
    for k in range(n_spikes * 2):
        ang = (k * math.pi / n_spikes) + rot_off
        mult = 1.0 if (k % 2 == 0) else 0.56
        if k % 4 == 0:
            mult *= 1.08
        r_out = base_r * mult
        r_in = base_r * 0.74 * mult
        outer_pts.append([int(round(cx + math.cos(ang) * r_out)), int(round(cy + math.sin(ang) * r_out))])
        inner_pts.append([int(round(cx + math.cos(ang) * r_in)), int(round(cy + math.sin(ang) * r_in))])

    outer_arr = np.array(outer_pts, dtype=np.int32)
    inner_arr = np.array(inner_pts, dtype=np.int32)
    # Vivid orange outer burst + yellow core + comic black ink border
    cv2.fillPoly(bgra, [outer_arr], (18, 128, 255, alpha), cv2.LINE_AA)
    cv2.fillPoly(bgra, [inner_arr], (30, 232, 255, alpha), cv2.LINE_AA)
    outline_w = max(3, int(round(size * 0.018)))
    cv2.polylines(bgra, [outer_arr], True, (12, 12, 18, alpha), outline_w, cv2.LINE_AA)

    label = "BOOM!"
    font = cv2.FONT_HERSHEY_DUPLEX
    font_scale = max(0.7, (size / 360.0) * 1.65 * min(1.08, scale))
    thick = max(3, int(round(size / 65.0)))
    (tw, th), _ = cv2.getTextSize(label, font, font_scale, thick)
    tx = int(round(cx - tw * 0.5))
    ty = int(round(cy + th * 0.38))
    # Comic drop shadow + black outline + crisp white-yellow fill
    cv2.putText(bgra, label, (tx + 4, ty + 4), font, font_scale, (10, 10, 15, alpha), thick + 5, cv2.LINE_AA)
    cv2.putText(bgra, label, (tx, ty), font, font_scale, (15, 15, 22, alpha), thick + 4, cv2.LINE_AA)
    cv2.putText(bgra, label, (tx, ty), font, font_scale, (245, 252, 255, alpha), thick, cv2.LINE_AA)
    return bgra


def _render_screen_flash_frame(t: float, r: np.ndarray) -> np.ndarray:
    peak = min(1.0, t / 0.08) * ((1.0 - t) ** 1.65)
    radial = np.clip(1.0 - r * 0.55, 0.25, 1.0)
    core = np.exp(-(r * r) / (2.0 * 0.42 * 0.42))

    alpha_f = np.clip(peak * (0.68 * radial + 0.32 * core), 0.0, 0.94)
    b = np.clip(215.0 + 40.0 * core, 0, 255)
    g = np.clip(242.0 + 13.0 * core, 0, 255)
    red = np.full_like(r, 255.0)
    a = np.clip(alpha_f * 255.0, 0, 255)
    return np.stack([b, g, red, a], axis=-1).astype(np.uint8)


def _render_speed_lines_frame(t: float, size: int) -> np.ndarray:
    bgra = np.zeros((size, size, 4), dtype=np.uint8)
    fade = min(1.0, t / 0.08) * max(0.0, 1.0 - max(0.0, (t - 0.78) / 0.22))
    if fade <= 0.02:
        return bgra

    cx = cy = size * 0.5
    outer_r = size * 0.78
    # Quantized frame step gives crisp anime flicker
    step_seed = 404 + int(t * 24.0) % 6
    rng = np.random.default_rng(step_seed)
    n_lines = 44

    for i in range(n_lines):
        base_ang = (2.0 * math.pi * i / n_lines) + rng.uniform(-0.04, 0.04)
        inner_r = size * rng.uniform(0.28, 0.44)
        half_w_ang = rng.uniform(0.012, 0.030)
        line_alpha = int(fade * rng.uniform(0.55, 0.95) * 255)

        tip_x = int(round(cx + math.cos(base_ang) * inner_r))
        tip_y = int(round(cy + math.sin(base_ang) * inner_r))
        p1_x = int(round(cx + math.cos(base_ang - half_w_ang) * outer_r))
        p1_y = int(round(cy + math.sin(base_ang - half_w_ang) * outer_r))
        p2_x = int(round(cx + math.cos(base_ang + half_w_ang) * outer_r))
        p2_y = int(round(cy + math.sin(base_ang + half_w_ang) * outer_r))

        pts = np.array([[tip_x, tip_y], [p1_x, p1_y], [p2_x, p2_y]], dtype=np.int32)
        tint = (255, 250, 240, line_alpha) if (i % 3 != 0) else (255, 232, 145, line_alpha)
        cv2.fillConvexPoly(bgra, pts, tint, cv2.LINE_AA)

    return bgra


def render_vfx_frame(preset_id: str, t: float, size: int = 360) -> np.ndarray:
    """Render one BGRA uint8 frame of a procedural VFX preset at normalized progress t in [0, 1]."""
    key = str(preset_id or "explosion").strip().lower().replace("-", "_").replace(" ", "_")
    clamped_t = max(0.0, min(1.0, float(t)))
    side = max(64, (int(size) // 2) * 2)

    if key == "explosion":
        _, _, r, theta = _polar_grid(side)
        return _render_explosion_frame(clamped_t, side, r, theta)
    if key == "shockwave":
        _, _, r, _ = _polar_grid(side)
        return _render_shockwave_frame(clamped_t, r)
    if key == "fire_sparks":
        return _render_fire_sparks_frame(clamped_t, side)
    if key == "confetti":
        return _render_confetti_frame(clamped_t, side)
    if key == "comic_boom":
        return _render_comic_boom_frame(clamped_t, side)
    if key == "screen_flash":
        _, _, r, _ = _polar_grid(side)
        return _render_screen_flash_frame(clamped_t, r)
    if key == "speed_lines":
        return _render_speed_lines_frame(clamped_t, side)

    _, _, r, theta = _polar_grid(side)
    return _render_explosion_frame(clamped_t, side, r, theta)


def generate_animated_vfx_mov(
    preset_id: str,
    tmp_files: list[Path],
    size: int = 360,
    fps: int = 24,
    duration_s: float = 0.85,
) -> Path:
    """Render a multi-frame RGBA VFX animation into a lossless PNG-in-MOV file (with PNG fallback)."""
    key = str(preset_id or "explosion").strip().lower().replace("-", "_").replace(" ", "_")
    side = max(64, (int(size) // 2) * 2)
    eff_fps = max(12, min(60, int(fps)))
    eff_dur = max(0.20, min(6.0, float(duration_s)))
    n_frames = max(6, int(round(eff_fps * eff_dur)))

    # Precompute polar grid once for radial effects
    r: Optional[np.ndarray] = None
    theta: Optional[np.ndarray] = None
    if key in ("explosion", "shockwave", "screen_flash") or key not in OVERLAY_VFX_IDS:
        _, _, r, theta = _polar_grid(side)

    def _frame_bgra(progress: float) -> np.ndarray:
        if key == "shockwave" and r is not None:
            return _render_shockwave_frame(progress, r)
        if key == "fire_sparks":
            return _render_fire_sparks_frame(progress, side)
        if key == "confetti":
            return _render_confetti_frame(progress, side)
        if key == "comic_boom":
            return _render_comic_boom_frame(progress, side)
        if key == "screen_flash" and r is not None:
            return _render_screen_flash_frame(progress, r)
        if key == "speed_lines":
            return _render_speed_lines_frame(progress, side)
        if r is not None and theta is not None:
            return _render_explosion_frame(progress, side, r, theta)
        return render_vfx_frame(key, progress, side)

    ffmpeg_bin = _resolve_ffmpeg_bin()
    if ffmpeg_bin:
        out_mov = Path(tempfile.mktemp(suffix=".mov", prefix=f"gp_vfx_{key[:12]}_"))
        raw_chunks = [
            cv2.cvtColor(_frame_bgra(i / max(1, n_frames - 1)), cv2.COLOR_BGRA2RGBA).tobytes()
            for i in range(n_frames)
        ]
        cmd = [
            ffmpeg_bin,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgba",
            "-s",
            f"{side}x{side}",
            "-r",
            str(eff_fps),
            "-i",
            "pipe:0",
            "-c:v",
            "png",
            "-pix_fmt",
            "rgba",
            str(out_mov),
        ]
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=_WIN_NO_WINDOW,
            )
            _, _ = proc.communicate(input=b"".join(raw_chunks), timeout=30)
            if proc.returncode == 0 and out_mov.exists() and out_mov.stat().st_size > 200:
                tmp_files.append(out_mov)
                return out_mov
        except Exception:
            pass
        out_mov.unlink(missing_ok=True)

    # Minimal fallback when FFmpeg is unavailable
    fallback_png = Path(tempfile.mktemp(suffix=".png", prefix=f"gp_vfx_{key[:12]}_"))
    cv2.imwrite(str(fallback_png), _frame_bgra(0.32))
    tmp_files.append(fallback_png)
    return fallback_png
