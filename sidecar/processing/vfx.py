"""After-Effects-grade procedural volumetric visual effects (VFX) engine with 8-bit alpha output."""
from __future__ import annotations

import functools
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
        "description": "Volumetric FBM fireball with blackbody heat ramp, billowing smoke, deep bloom, anamorphic streak, shockwave, and ember streaks.",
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
        "description": "Dual-ring glowing cyan and magenta energy shockwave with multi-radius bloom and anamorphic flare.",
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
        "description": "Velocity-trailed glowing orange and gold sparks with parabolic gravity arc and optical bloom.",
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
        "description": "3D-projected tumbling glossy confetti quads with perspective scaling and specular spin.",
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
        "description": "High-contrast multi-layer comic starburst with crisp black ink outline, outer glow burst, and overshoot pop.",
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
        "description": "Optical exposure flash with radial lens flare and horizontal anamorphic streak.",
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
        "description": "Crisp high-contrast radial anime action lines with dynamic frame-to-frame motion jitter.",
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
        "description": "Timed RGB chromatic aberration and horizontal glitch impact burst on the video stream.",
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
CAMERA_SHAKE_VFX_IDS: frozenset[str] = frozenset(
    {"explosion", "shockwave", "comic_boom", "glitch_hit"}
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


@functools.lru_cache(maxsize=8)
def _polar_grid(size: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    ys, xs = np.mgrid[0:size, 0:size].astype(np.float32)
    half = (size - 1) * 0.5
    dx = (xs - half) / max(1.0, half)
    dy = (ys - half) / max(1.0, half)
    r = np.sqrt(dx * dx + dy * dy)
    theta = np.arctan2(dy, dx)
    return dx, dy, r, theta


@functools.lru_cache(maxsize=16)
def _fbm_pair(size: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """Build two deterministic 4-octave FBM noise fields in [0, 1] using bicubic octave upsampling."""
    rng = np.random.default_rng(seed)
    octaves = ((8, 0.46), (16, 0.28), (32, 0.16), (64, 0.10))
    fields: list[np.ndarray] = []
    for _ in range(2):
        acc = np.zeros((size, size), dtype=np.float32)
        for grid_n, weight in octaves:
            g = rng.uniform(0.0, 1.0, size=(grid_n, grid_n)).astype(np.float32)
            up = cv2.resize(g, (size, size), interpolation=cv2.INTER_CUBIC)
            acc += up * weight
        lo, hi = float(acc.min()), float(acc.max())
        fields.append(np.clip((acc - lo) / max(1e-5, hi - lo), 0.0, 1.0))
    return fields[0], fields[1]


def _advected_fbm(
    size: int,
    seed: int,
    t: float,
    dx: np.ndarray,
    dy: np.ndarray,
    radial_speed: float = 0.55,
    swirl: float = 0.18,
) -> np.ndarray:
    """Sample smoothly animated, radially billowing FBM turbulence at progress t in [0, 1]."""
    f_a, f_b = _fbm_pair(size, seed)
    blend = 0.5 - 0.5 * math.cos(t * math.pi)
    base = f_a * (1.0 - blend) + f_b * blend

    # Radial outward advection + slight thermal swirl so clouds physically expand
    half = (size - 1) * 0.5
    zoom = 1.0 / (1.0 + t * radial_speed)
    ang = t * swirl
    ca, sa = math.cos(ang), math.sin(ang)
    ux = (dx * ca - dy * sa) * zoom
    uy = (dx * sa + dy * ca) * zoom - t * 0.08  # gentle upward heat buoyancy
    map_x = ((ux + 1.0) * half).astype(np.float32)
    map_y = ((uy + 1.0) * half).astype(np.float32)
    return cv2.remap(base, map_x, map_y, interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)


def _blackbody_bgr(temp: np.ndarray) -> np.ndarray:
    """Physical blackbody ramp: deep crimson -> vivid orange -> molten gold -> white-hot core (HDR BGR)."""
    x = np.clip(temp, 0.0, 1.45).astype(np.float32)
    # Red rises fast and stays incandescent in HDR
    r = np.clip(x * 3.4, 0.0, 1.0) + np.maximum(0.0, x - 0.55) * 0.90
    # Green climbs through orange -> gold -> white
    g = np.clip((x - 0.18) * 1.95, 0.0, 1.0) ** 1.25 + np.maximum(0.0, x - 0.72) * 0.85
    # Blue ignites only in white-hot plasma core
    b = np.clip((x - 0.58) * 2.10, 0.0, 1.0) ** 1.45 + np.maximum(0.0, x - 0.92) * 1.05
    return np.stack([b, g, r], axis=-1)


def _apply_deep_glow(hdr_bgr: np.ndarray, size: int, strength: float = 1.0) -> np.ndarray:
    """Multi-radius Gaussian Deep Glow optical bloom in linear HDR space."""
    s1 = max(1.0, size * 0.015)
    s2 = max(2.0, size * 0.044)
    s3 = max(4.0, size * 0.110)
    g1 = cv2.GaussianBlur(hdr_bgr, (0, 0), sigmaX=s1, sigmaY=s1, borderType=cv2.BORDER_CONSTANT)
    g2 = cv2.GaussianBlur(hdr_bgr, (0, 0), sigmaX=s2, sigmaY=s2, borderType=cv2.BORDER_CONSTANT)
    g3 = cv2.GaussianBlur(hdr_bgr, (0, 0), sigmaX=s3, sigmaY=s3, borderType=cv2.BORDER_CONSTANT)
    return hdr_bgr + strength * (0.52 * g1 + 0.34 * g2 + 0.18 * g3)


def _anamorphic_streak(
    hdr_bgr: np.ndarray,
    size: int,
    tint_bgr: tuple[float, float, float],
    intensity: float = 0.85,
    threshold: float = 0.45,
) -> np.ndarray:
    """Horizontal anamorphic optical lens streak driven by bright core luminance."""
    if intensity <= 1e-4:
        return np.zeros_like(hdr_bgr)
    lum = 0.114 * hdr_bgr[:, :, 0] + 0.587 * hdr_bgr[:, :, 1] + 0.299 * hdr_bgr[:, :, 2]
    hot = np.maximum(0.0, lum - threshold).astype(np.float32)
    sx = max(4.0, size * 0.22)
    sy = max(1.0, size * 0.008)
    streak = cv2.GaussianBlur(hot, (0, 0), sigmaX=sx, sigmaY=sy, borderType=cv2.BORDER_CONSTANT)
    # Normalize peak slightly so streak scales consistently across frame sizes
    streak = streak * (intensity * 2.2)
    tb, tg, tr = tint_bgr
    return np.stack([streak * tb, streak * tg, streak * tr], axis=-1)


def _hdr_to_bgra(hdr_bgr: np.ndarray, base_alpha: np.ndarray, glow_alpha_gain: float = 0.88) -> np.ndarray:
    """Filmic tone-map HDR BGR + optical glow luminance into crisp straight-alpha uint8 BGRA."""
    # Optical glow naturally illuminates transparent areas around bright cores
    lum = np.max(hdr_bgr, axis=-1)
    glow_a = np.clip(lum * glow_alpha_gain, 0.0, 1.0)
    alpha = np.clip(np.maximum(base_alpha, glow_a), 0.0, 1.0)

    # Filmic soft roll-off keeps hot cores white while preserving saturated bloom halos
    mapped = hdr_bgr / (1.0 + 0.42 * np.maximum(0.0, hdr_bgr))
    # Un-darken semi-transparent glow edges so straight-alpha compositing stays luminous
    unpremul = np.where(alpha > 0.015, 1.0 / np.maximum(alpha, 0.32), 1.0)
    rgb = np.clip(mapped * unpremul[:, :, None], 0.0, 1.0)

    bgr_u8 = np.clip(rgb * 255.0, 0.0, 255.0).astype(np.uint8)
    a_u8 = np.clip(alpha * 255.0, 0.0, 255.0).astype(np.uint8)
    return np.concatenate([bgr_u8, a_u8[:, :, None]], axis=-1)


def _render_explosion_frame(
    t: float,
    size: int,
    dx: np.ndarray,
    dy: np.ndarray,
    r: np.ndarray,
    theta: np.ndarray,
) -> np.ndarray:
    fbm = _advected_fbm(size, seed=701, t=t, dx=dx, dy=dy, radial_speed=0.75, swirl=0.22)
    fbm_detail = _advected_fbm(size, seed=709, t=t, dx=dx, dy=dy, radial_speed=1.15, swirl=-0.35)
    turb = 0.65 * fbm + 0.35 * fbm_detail

    # Fast explosive expansion slowing into turbulent cloud
    expand = 0.16 + 0.80 * (1.0 - (1.0 - t) ** 2.8)
    fade = min(1.0, t / 0.06) * max(0.0, 1.0 - max(0.0, (t - 0.50) / 0.50) ** 1.35)

    # 1. Expanding dark billowing smoke ring behind the fire
    smoke_r = 0.14 + 0.72 * (t ** 0.78)
    smoke_turb = r / np.maximum(0.22, smoke_r * (0.76 + 0.48 * fbm))
    smoke_env = max(0.0, min(1.0, (t - 0.12) / 0.22)) * max(0.0, 1.0 - max(0.0, (t - 0.58) / 0.42) ** 1.2)
    smoke_mask = np.clip(1.0 - smoke_turb, 0.0, 1.0) ** 1.1 * (0.45 + 0.55 * fbm_detail) * smoke_env
    # Rim-lit warm charcoal smoke (inner glow from fireball + dark ash exterior)
    smoke_rim = np.clip(1.0 - r / max(0.25, expand * 0.92), 0.0, 1.0) * max(0.0, 1.0 - t * 1.15)
    smoke_bgr = np.stack([
        smoke_mask * (0.11 + 0.08 * smoke_rim),
        smoke_mask * (0.12 + 0.22 * smoke_rim),
        smoke_mask * (0.14 + 0.52 * smoke_rim),
    ], axis=-1)

    # 2. Multi-octave FBM volumetric fireball with blackbody temperature ramp
    angular_tongues = 0.82 + 0.18 * np.cos(theta * 6.0 + turb * 4.5)
    r_fire = r / np.maximum(0.18, expand * (0.64 + 0.56 * turb) * angular_tongues)
    density = np.clip(1.0 - r_fire, 0.0, 1.0) ** 0.85
    # Core cools over time from incandescent white-hot -> molten gold -> crimson embers
    heat_decay = max(0.18, 1.28 - t * 0.95)
    core_boost = np.exp(-(r * r) / (2.0 * (0.18 + 0.14 * t) ** 2)) * max(0.0, 1.0 - t / 0.46) * 0.95
    temp = np.clip(density * (0.55 + 0.75 * turb) * heat_decay + core_boost, 0.0, 1.45) * fade
    fire_bgr = _blackbody_bgr(temp) * np.clip(density * 1.45 + core_boost, 0.0, 1.25)[:, :, None] * fade

    # 3. Expanding shockwave pressure ring
    ring_r = 0.12 + 0.85 * (t ** 0.70)
    ring_w = 0.022 + 0.032 * t
    ring_fade = min(1.0, t / 0.05) * max(0.0, 1.0 - t * 1.12)
    ring = np.exp(-((r - ring_r) ** 2) / (2.0 * ring_w * ring_w)) * ring_fade * 0.95
    ring_bgr = np.stack([ring * 0.65, ring * 0.92, ring * 1.25], axis=-1)

    # Composite smoke behind luminous fire + shockwave in linear HDR
    fire_opacity = np.clip((density ** 0.9) * fade * 1.15, 0.0, 1.0)
    hdr = smoke_bgr * (1.0 - fire_opacity[:, :, None]) + fire_bgr + ring_bgr

    # 4. Multi-radius Gaussian Deep Glow + warm anamorphic horizontal lens streak
    hdr = _apply_deep_glow(hdr, size, strength=0.88)
    flare_env = min(1.0, t / 0.05) * (max(0.0, 1.0 - t / 0.52) ** 1.4)
    hdr = hdr + _anamorphic_streak(hdr, size, tint_bgr=(0.35, 0.75, 1.25), intensity=1.05 * flare_env, threshold=0.35)

    # 5. Radiating velocity-trailed glowing ember streaks
    ember_canvas = np.zeros((size, size, 3), dtype=np.float32)
    rng = np.random.default_rng(101)
    n_embers = 34
    angles = rng.uniform(0.0, 2.0 * math.pi, size=n_embers)
    speeds = rng.uniform(0.32, 0.98, size=n_embers)
    widths = rng.integers(max(1, size // 160), max(3, size // 85), size=n_embers)
    cx = cy = size * 0.5
    ember_vis = max(0.0, min(1.0, (1.0 - t) * 1.35)) * min(1.0, t / 0.05)
    if ember_vis > 0.04:
        prev_t = max(0.0, t - 0.065)
        for i in range(n_embers):
            dist1 = speeds[i] * (0.12 + 0.88 * (t ** 0.75)) * (size * 0.47)
            dist0 = speeds[i] * (0.12 + 0.88 * (prev_t ** 0.75)) * (size * 0.47)
            x1 = int(round(cx + math.cos(angles[i]) * dist1))
            y1 = int(round(cy + math.sin(angles[i]) * dist1 - (t * t) * size * 0.18))
            x0 = int(round(cx + math.cos(angles[i]) * dist0))
            y0 = int(round(cy + math.sin(angles[i]) * dist0 - (prev_t * prev_t) * size * 0.18))
            thick = int(widths[i])
            cv2.line(ember_canvas, (x0, y0), (x1, y1), (0.18 * ember_vis, 0.68 * ember_vis, 1.35 * ember_vis), thick + 1, cv2.LINE_AA)
            cv2.circle(ember_canvas, (x1, y1), max(1, thick), (0.85 * ember_vis, 1.15 * ember_vis, 1.45 * ember_vis), -1, cv2.LINE_AA)
        ember_glow = cv2.GaussianBlur(ember_canvas, (0, 0), sigmaX=max(1.2, size * 0.014))
        hdr = hdr + ember_canvas + ember_glow * 0.75

    base_alpha = np.clip(np.maximum(np.maximum(fire_opacity, smoke_mask * 0.85), ring), 0.0, 1.0)
    return _hdr_to_bgra(hdr, base_alpha, glow_alpha_gain=0.90)


def _render_shockwave_frame(
    t: float,
    size: int,
    dx: np.ndarray,
    dy: np.ndarray,
    r: np.ndarray,
    theta: np.ndarray,
) -> np.ndarray:
    fbm = _advected_fbm(size, seed=721, t=t, dx=dx, dy=dy, radial_speed=0.85, swirl=0.30)
    ring_r = 0.08 + 0.86 * (1.0 - (1.0 - t) ** 2.0)
    ring_w = 0.024 + 0.026 * t
    env = min(1.0, t / 0.05) * max(0.0, (1.0 - t) ** 1.10)

    # Subtle plasma distortion along rings
    r_warped = r + (fbm - 0.5) * (0.045 * (0.4 + t))

    # Outer electric cyan shockwave ring
    outer = np.exp(-((r_warped - ring_r) ** 2) / (2.0 * ring_w * ring_w)) * env * 1.35
    outer_core = outer ** 1.8

    # Inner trailing vivid magenta energy ring
    inner_r = max(0.03, ring_r * 0.68)
    inner_w = ring_w * 0.88
    inner = np.exp(-((r_warped - inner_r) ** 2) / (2.0 * inner_w * inner_w)) * env * 1.10

    # Bright white-cyan optical core burst at impact
    core_pop = np.exp(-(r * r) / (2.0 * (0.10 + 0.05 * t) ** 2)) * max(0.0, 1.0 - t / 0.34) * 1.45

    # Combine cyan outer + magenta inner + hot optical core in HDR BGR
    b = outer * 1.35 + inner * 1.15 + core_pop * 1.40
    g = outer * 1.15 + outer_core * 0.35 + inner * 0.28 + core_pop * 1.35
    red = outer_core * 0.85 + inner * 1.35 + core_pop * 1.25
    hdr = np.stack([b, g, red], axis=-1)

    # Multi-radius Deep Glow + electric cyan/magenta anamorphic horizontal flare
    hdr = _apply_deep_glow(hdr, size, strength=0.95)
    flare_env = min(1.0, t / 0.05) * max(0.0, (1.0 - t * 1.15))
    hdr = hdr + _anamorphic_streak(hdr, size, tint_bgr=(1.35, 0.95, 0.65), intensity=1.15 * flare_env, threshold=0.35)

    base_alpha = np.clip(outer * 0.85 + inner * 0.78 + core_pop * 0.95, 0.0, 1.0)
    return _hdr_to_bgra(hdr, base_alpha, glow_alpha_gain=0.92)


def _render_fire_sparks_frame(t: float, size: int) -> np.ndarray:
    hdr = np.zeros((size, size, 3), dtype=np.float32)
    alpha = np.zeros((size, size), dtype=np.float32)
    rng = np.random.default_rng(202)
    n_sparks = 48
    angles = rng.uniform(0.0, 2.0 * math.pi, size=n_sparks)
    speeds = rng.uniform(0.28, 1.02, size=n_sparks)
    phases = rng.uniform(0.0, 0.16, size=n_sparks)
    widths = rng.integers(max(1, size // 150), max(3, size // 70), size=n_sparks)
    grav_scales = rng.uniform(0.12, 0.24, size=n_sparks)

    cx = cy = size * 0.5
    max_r = size * 0.46

    for i in range(n_sparks):
        lt = (t - phases[i]) / max(0.15, 1.0 - phases[i])
        if lt <= 0.0 or lt >= 1.0:
            continue
        fade = min(1.0, lt / 0.08) * max(0.0, (1.0 - lt) ** 1.15)
        twinkle = 0.72 + 0.28 * math.sin(lt * 28.0 + i * 1.9)
        vis = float(max(0.0, min(1.0, fade * twinkle)))
        if vis < 0.04:
            continue

        # Velocity-trailed arc with realistic drag + gravity
        drag1 = 1.0 - math.exp(-lt * 2.4)
        prev_lt = max(0.0, lt - 0.09)
        drag0 = 1.0 - math.exp(-prev_lt * 2.4)

        dist1 = speeds[i] * drag1 * max_r
        dist0 = speeds[i] * drag0 * max_r
        g1 = (lt * lt) * size * grav_scales[i]
        g0 = (prev_lt * prev_lt) * size * grav_scales[i]

        x1 = int(round(cx + math.cos(angles[i]) * dist1))
        y1 = int(round(cy + math.sin(angles[i]) * dist1 + g1))
        x0 = int(round(cx + math.cos(angles[i]) * dist0))
        y0 = int(round(cy + math.sin(angles[i]) * dist0 + g0))

        thick = int(widths[i])
        # Fiery orange trail + blazing gold core + white-hot tip
        cv2.line(hdr, (x0, y0), (x1, y1), (0.08 * vis, 0.52 * vis, 1.35 * vis), thick + 2, cv2.LINE_AA)
        cv2.line(hdr, (x0, y0), (x1, y1), (0.42 * vis, 1.05 * vis, 1.50 * vis), max(1, thick), cv2.LINE_AA)
        cv2.circle(hdr, (x1, y1), max(1, thick), (1.10 * vis, 1.38 * vis, 1.55 * vis), -1, cv2.LINE_AA)
        cv2.line(alpha, (x0, y0), (x1, y1), vis * 0.9, thick + 1, cv2.LINE_AA)
        cv2.circle(alpha, (x1, y1), max(1, thick), vis, -1, cv2.LINE_AA)

    # Tight + medium optical spark bloom
    g_tight = cv2.GaussianBlur(hdr, (0, 0), sigmaX=max(1.2, size * 0.012))
    g_mid = cv2.GaussianBlur(hdr, (0, 0), sigmaX=max(2.5, size * 0.034))
    hdr_out = hdr + 0.65 * g_tight + 0.30 * g_mid
    return _hdr_to_bgra(hdr_out, alpha, glow_alpha_gain=0.88)


def _render_confetti_frame(t: float, size: int) -> np.ndarray:
    bgra = np.zeros((size, size, 4), dtype=np.uint8)
    rng = np.random.default_rng(303)
    palette_bgr = [
        (45, 215, 255),   # vivid gold
        (242, 216, 36),   # electric cyan
        (190, 72, 255),   # vivid magenta
        (95, 232, 90),    # bright lime
        (55, 138, 255),   # fiery orange
        (145, 118, 255),  # coral pink
    ]
    n_pieces = 56
    angles = rng.uniform(0.0, 2.0 * math.pi, size=n_pieces)
    elevs = rng.uniform(-0.55, 0.55, size=n_pieces)
    speeds = rng.uniform(0.24, 0.96, size=n_pieces)
    rx_rates = rng.uniform(5.0, 14.0, size=n_pieces)
    ry_rates = rng.uniform(4.0, 12.0, size=n_pieces)
    rz_rates = rng.uniform(3.0, 10.0, size=n_pieces)
    phases = rng.uniform(0.0, 2.0 * math.pi, size=n_pieces)
    color_idx = rng.integers(0, len(palette_bgr), size=n_pieces)
    piece_w = rng.uniform(size * 0.025, size * 0.046, size=n_pieces)
    piece_h = rng.uniform(size * 0.014, size * 0.028, size=n_pieces)

    cx = size * 0.5
    cy = size * 0.40
    max_r = size * 0.46
    fade = min(1.0, t / 0.07) * max(0.0, 1.0 - max(0.0, (t - 0.72) / 0.28))
    alpha = int(fade * 255)
    if alpha < 6:
        return bgra

    # Depth-sort pieces back-to-front for authentic 3D layering
    pieces_to_draw: list[tuple[float, np.ndarray, tuple[int, int, int, int]]] = []
    focal = 2.6
    for i in range(n_pieces):
        drag = 1.0 - math.exp(-t * 3.2)
        dist = speeds[i] * drag * max_r
        sway = math.sin(t * 7.2 + phases[i]) * size * 0.028

        # 3D center position (z in [-0.6, +0.6])
        z_world = math.sin(elevs[i]) * speeds[i] * drag * 0.85
        persp = focal / max(0.8, focal + z_world)
        px = cx + (math.cos(angles[i]) * dist + sway) * persp
        py = cy + (math.sin(angles[i]) * dist + (t * t) * size * 0.36) * persp

        # Full 3D Euler tumble rotation matrix
        ax = phases[i] + t * rx_rates[i]
        ay = phases[i] * 0.7 + t * ry_rates[i]
        az = phases[i] * 1.3 + t * rz_rates[i]
        cx_, sx_ = math.cos(ax), math.sin(ax)
        cy_, sy_ = math.cos(ay), math.sin(ay)
        cz_, sz_ = math.cos(az), math.sin(az)
        rx_m = np.array([[1, 0, 0], [0, cx_, -sx_], [0, sx_, cx_]], dtype=np.float32)
        ry_m = np.array([[cy_, 0, sy_], [0, 1, 0], [-sy_, 0, cy_]], dtype=np.float32)
        rz_m = np.array([[cz_, -sz_, 0], [sz_, cz_, 0], [0, 0, 1]], dtype=np.float32)
        rot3 = rz_m @ ry_m @ rx_m

        hw = piece_w[i] * 0.5 * persp
        hh = piece_h[i] * 0.5 * persp
        local_quad = np.array(
            [[-hw, -hh, 0.0], [hw, -hh, 0.0], [hw, hh, 0.0], [-hw, hh, 0.0]],
            dtype=np.float32,
        )
        rotated = local_quad @ rot3.T
        # Perspective project each vertex
        v_persp = focal / np.maximum(0.8, focal + rotated[:, 2] / max(1.0, size * 0.45))
        pts_x = px + rotated[:, 0] * v_persp
        pts_y = py + rotated[:, 1] * v_persp
        pts = np.round(np.stack([pts_x, pts_y], axis=-1)).astype(np.int32)

        # Glossy specular highlight from rotated surface normal (0, 0, 1) -> rot3[:, 2]
        nz = abs(float(rot3[2, 2]))
        spec = (nz ** 5) * 0.72
        shade = 0.62 + 0.38 * nz
        b_c, g_c, r_c = palette_bgr[int(color_idx[i])]
        b_lit = int(min(255, b_c * shade + 255 * spec))
        g_lit = int(min(255, g_c * shade + 255 * spec))
        r_lit = int(min(255, r_c * shade + 255 * spec))
        pieces_to_draw.append((z_world, pts, (b_lit, g_lit, r_lit, alpha)))

    pieces_to_draw.sort(key=lambda item: item[0], reverse=True)
    for _, pts, col in pieces_to_draw:
        cv2.fillConvexPoly(bgra, pts, col, cv2.LINE_AA)

    return bgra


def _render_comic_boom_frame(t: float, size: int) -> np.ndarray:
    # Dynamic elastic overshoot pop-in -> crisp hold -> snappy fade-out
    if t < 0.18:
        p = t / 0.18
        scale = 0.18 + 1.02 * (1.0 - (1.0 - p) ** 2.8)
    elif t < 0.32:
        p = (t - 0.18) / 0.14
        scale = 1.20 - 0.20 * (p * p * (3.0 - 2.0 * p))
    else:
        scale = 1.0 + 0.035 * math.sin((t - 0.32) * 22.0)

    fade = min(1.0, t / 0.06) * max(0.0, 1.0 - max(0.0, (t - 0.74) / 0.26))
    alpha_i = int(fade * 255)
    if alpha_i < 6:
        return np.zeros((size, size, 4), dtype=np.uint8)

    cx = cy = size * 0.5
    n_spikes = 16
    base_r = size * 0.42 * scale
    rot_off = 0.10 * math.sin(t * 15.0)

    outer_pts = []
    mid_pts = []
    inner_pts = []
    for k in range(n_spikes * 2):
        ang = (k * math.pi / n_spikes) + rot_off
        is_tip = (k % 2 == 0)
        mult = (1.06 if k % 4 == 0 else 0.94) if is_tip else 0.54
        r_out = base_r * mult
        r_mid = base_r * 0.80 * mult
        r_in = base_r * 0.60 * mult
        outer_pts.append([int(round(cx + math.cos(ang) * r_out)), int(round(cy + math.sin(ang) * r_out))])
        mid_pts.append([int(round(cx + math.cos(ang + 0.05) * r_mid)), int(round(cy + math.sin(ang + 0.05) * r_mid))])
        inner_pts.append([int(round(cx + math.cos(ang) * r_in)), int(round(cy + math.sin(ang) * r_in))])

    outer_arr = np.array(outer_pts, dtype=np.int32)
    mid_arr = np.array(mid_pts, dtype=np.int32)
    inner_arr = np.array(inner_pts, dtype=np.int32)

    # Glowing outer burst aura behind the comic starburst
    glow_bgr = np.zeros((size, size, 3), dtype=np.float32)
    cv2.fillPoly(glow_bgr, [outer_arr], (0.15 * fade, 0.55 * fade, 1.20 * fade), cv2.LINE_AA)
    glow_bgr = cv2.GaussianBlur(glow_bgr, (0, 0), sigmaX=max(3.0, size * 0.045))
    bgra = _hdr_to_bgra(glow_bgr, np.zeros((size, size), dtype=np.float32), glow_alpha_gain=0.72)

    # Crisp comic multi-layer starburst: crimson outer -> vivid orange mid -> blazing yellow core
    cv2.fillPoly(bgra, [outer_arr], (28, 42, 248, alpha_i), cv2.LINE_AA)
    cv2.fillPoly(bgra, [mid_arr], (18, 138, 255, alpha_i), cv2.LINE_AA)
    cv2.fillPoly(bgra, [inner_arr], (42, 238, 255, alpha_i), cv2.LINE_AA)

    # Crisp black ink outline around outer and mid bursts
    outline_w = max(3, int(round(size * 0.020)))
    cv2.polylines(bgra, [outer_arr], True, (10, 10, 14, alpha_i), outline_w, cv2.LINE_AA)
    cv2.polylines(bgra, [mid_arr], True, (18, 14, 24, int(alpha_i * 0.85)), max(2, outline_w // 2), cv2.LINE_AA)

    # Bold comic BOOM! typography with offset hard drop shadow & ink border
    label = "BOOM!"
    font = cv2.FONT_HERSHEY_DUPLEX
    font_scale = max(0.7, (size / 360.0) * 1.68 * min(1.12, scale))
    thick = max(3, int(round(size / 62.0)))
    (tw, th), _ = cv2.getTextSize(label, font, font_scale, thick)
    tx = int(round(cx - tw * 0.5))
    ty = int(round(cy + th * 0.38))
    off = max(3, int(round(size * 0.014)))
    cv2.putText(bgra, label, (tx + off, ty + off), font, font_scale, (8, 8, 12, alpha_i), thick + 6, cv2.LINE_AA)
    cv2.putText(bgra, label, (tx, ty), font, font_scale, (12, 12, 18, alpha_i), thick + 5, cv2.LINE_AA)
    cv2.putText(bgra, label, (tx, ty), font, font_scale, (248, 253, 255, alpha_i), thick, cv2.LINE_AA)
    return bgra


def _render_screen_flash_frame(
    t: float,
    size: int,
    dx: np.ndarray,
    dy: np.ndarray,
    r: np.ndarray,
) -> np.ndarray:
    peak = min(1.0, t / 0.06) * ((1.0 - t) ** 1.55)
    radial = np.clip(1.0 - r * 0.48, 0.22, 1.0)
    core = np.exp(-(r * r) / (2.0 * 0.34 * 0.34))

    # Secondary optical lens flare rings along a subtle diagonal axis
    d1 = np.sqrt((dx - 0.34) ** 2 + (dy - 0.24) ** 2)
    d2 = np.sqrt((dx + 0.42) ** 2 + (dy + 0.28) ** 2)
    flare_ring1 = np.exp(-((d1 - 0.16) ** 2) / (2.0 * 0.025 ** 2)) * 0.38
    flare_ring2 = np.exp(-(d2 ** 2) / (2.0 * 0.11 ** 2)) * 0.32

    # Crisp horizontal anamorphic light streak through frame center
    streak_y = np.exp(-(dy * dy) / (2.0 * 0.028 ** 2)) * np.exp(-(dx * dx) / (2.0 * 0.72 ** 2))

    # Build optical HDR exposure buffer
    base_e = peak * (0.62 * radial + 0.75 * core)
    b = base_e * 0.92 + peak * (streak_y * 1.15 + flare_ring1 * 0.95 + flare_ring2 * 0.30)
    g = base_e * 1.02 + peak * (streak_y * 1.08 + flare_ring1 * 0.75 + flare_ring2 * 0.70)
    red = base_e * 1.12 + peak * (streak_y * 0.98 + flare_ring1 * 0.45 + flare_ring2 * 1.05)
    hdr = np.stack([b, g, red], axis=-1)

    base_alpha = np.clip(peak * (0.64 * radial + 0.36 * core + 0.45 * streak_y + flare_ring1 * 0.35), 0.0, 0.95)
    return _hdr_to_bgra(hdr, base_alpha, glow_alpha_gain=0.85)


def _render_speed_lines_frame(t: float, size: int) -> np.ndarray:
    hdr = np.zeros((size, size, 3), dtype=np.float32)
    alpha = np.zeros((size, size), dtype=np.float32)
    fade = min(1.0, t / 0.07) * max(0.0, 1.0 - max(0.0, (t - 0.78) / 0.22))
    if fade <= 0.02:
        return np.zeros((size, size, 4), dtype=np.uint8)

    cx = cy = size * 0.5
    outer_r = size * 0.80
    # Quantized 24fps frame step gives crisp dynamic anime motion jitter
    step_seed = 404 + int(t * 24.0)
    rng = np.random.default_rng(step_seed)
    n_lines = 58

    for i in range(n_lines):
        base_ang = (2.0 * math.pi * i / n_lines) + rng.uniform(-0.045, 0.045)
        inner_r = size * rng.uniform(0.27, 0.46)
        half_w_ang = rng.uniform(0.008, 0.028)
        line_vis = float(fade * rng.uniform(0.62, 1.00))

        tip_x = int(round(cx + math.cos(base_ang) * inner_r))
        tip_y = int(round(cy + math.sin(base_ang) * inner_r))
        p1_x = int(round(cx + math.cos(base_ang - half_w_ang) * outer_r))
        p1_y = int(round(cy + math.sin(base_ang - half_w_ang) * outer_r))
        p2_x = int(round(cx + math.cos(base_ang + half_w_ang) * outer_r))
        p2_y = int(round(cy + math.sin(base_ang + half_w_ang) * outer_r))

        pts = np.array([[tip_x, tip_y], [p1_x, p1_y], [p2_x, p2_y]], dtype=np.int32)
        if i % 4 == 0:
            # High-contrast electric cyan accent streak
            col = (1.35 * line_vis, 1.18 * line_vis, 0.68 * line_vis)
        elif i % 7 == 0:
            # Warm gold accent streak
            col = (0.55 * line_vis, 1.08 * line_vis, 1.35 * line_vis)
        else:
            # Crisp anime white speed wedge
            col = (1.28 * line_vis, 1.26 * line_vis, 1.22 * line_vis)
        cv2.fillConvexPoly(hdr, pts, col, cv2.LINE_AA)
        cv2.fillConvexPoly(alpha, pts, line_vis, cv2.LINE_AA)

    glow = cv2.GaussianBlur(hdr, (0, 0), sigmaX=max(1.2, size * 0.012))
    return _hdr_to_bgra(hdr + 0.35 * glow, alpha, glow_alpha_gain=0.75)


def render_vfx_frame(preset_id: str, t: float, size: int = 360) -> np.ndarray:
    """Render one BGRA uint8 frame of a procedural volumetric VFX preset at progress t in [0, 1]."""
    key = str(preset_id or "explosion").strip().lower().replace("-", "_").replace(" ", "_")
    clamped_t = max(0.0, min(1.0, float(t)))
    side = max(64, (int(size) // 2) * 2)

    if key == "explosion":
        dx, dy, r, theta = _polar_grid(side)
        return _render_explosion_frame(clamped_t, side, dx, dy, r, theta)
    if key == "shockwave":
        dx, dy, r, theta = _polar_grid(side)
        return _render_shockwave_frame(clamped_t, side, dx, dy, r, theta)
    if key == "fire_sparks":
        return _render_fire_sparks_frame(clamped_t, side)
    if key == "confetti":
        return _render_confetti_frame(clamped_t, side)
    if key == "comic_boom":
        return _render_comic_boom_frame(clamped_t, side)
    if key == "screen_flash":
        dx, dy, r, _ = _polar_grid(side)
        return _render_screen_flash_frame(clamped_t, side, dx, dy, r)
    if key == "speed_lines":
        return _render_speed_lines_frame(clamped_t, side)

    dx, dy, r, theta = _polar_grid(side)
    return _render_explosion_frame(clamped_t, side, dx, dy, r, theta)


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

    # Precompute polar grid once for radial volumetric effects
    dx = dy = r = theta = None
    if key in ("explosion", "shockwave", "screen_flash") or key not in OVERLAY_VFX_IDS:
        dx, dy, r, theta = _polar_grid(side)

    def _frame_bgra(progress: float) -> np.ndarray:
        if key == "shockwave" and dx is not None and dy is not None and r is not None and theta is not None:
            return _render_shockwave_frame(progress, side, dx, dy, r, theta)
        if key == "fire_sparks":
            return _render_fire_sparks_frame(progress, side)
        if key == "confetti":
            return _render_confetti_frame(progress, side)
        if key == "comic_boom":
            return _render_comic_boom_frame(progress, side)
        if key == "screen_flash" and dx is not None and dy is not None and r is not None:
            return _render_screen_flash_frame(progress, side, dx, dy, r)
        if key == "speed_lines":
            return _render_speed_lines_frame(progress, side)
        if dx is not None and dy is not None and r is not None and theta is not None:
            return _render_explosion_frame(progress, side, dx, dy, r, theta)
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
