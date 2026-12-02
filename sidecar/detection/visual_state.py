"""Deterministic OpenCV visual state analyzer (0 MB extra dependencies).

Detects gray death screens (e.g. League/FPS desaturated death overlay),
red damage vignettes, static lobby/loading screens, and center-vs-HUD
optical flow separation without any VLM or GPU overhead.
"""
from __future__ import annotations

import os
from typing import Any

import numpy as np


def _empty_visual_state() -> dict[str, Any]:
    return {
        "hsv_saturation_mean": 0.0,
        "gray_death_ratio": 0.0,
        "red_damage_vignette": 0.0,
        "static_lobby_ratio": 0.0,
        "center_motion_score": 0.0,
        "hud_edge_motion_score": 0.0,
        "center_vs_hud_flow_ratio": 1.0,
        "is_death_screen": False,
        "is_static_lobby": False,
        "sampled_frames": 0,
    }


def _compute_red_vignette(frame_bgr: np.ndarray) -> float:
    """Measure mean red-dominant intensity along the outer 12% border of a BGR frame."""
    h, w = frame_bgr.shape[:2]
    if h < 4 or w < 4:
        return 0.0

    by = max(1, int(round(h * 0.12)))
    bx = max(1, int(round(w * 0.12)))

    mask = np.zeros((h, w), dtype=bool)
    mask[:by, :] = True
    mask[h - by :, :] = True
    mask[:, :bx] = True
    mask[:, w - bx :] = True

    border = frame_bgr[mask].astype(np.float32)
    if border.size == 0:
        return 0.0

    b_ch = border[:, 0]
    g_ch = border[:, 1]
    r_ch = border[:, 2]
    red_excess = np.maximum(0.0, r_ch - np.maximum(g_ch, b_ch)) / 255.0
    return float(np.mean(red_excess))


def analyze_frames_visual_state(frames_bgr: list[np.ndarray]) -> dict[str, Any]:
    """Pure visual state analysis on a sequence of BGR uint8 frames.

    Returns deterministic metrics for gray death screens, red damage vignettes,
    static lobbies, and center-vs-HUD Farneback optical flow.
    """
    valid_frames = [
        f for f in (frames_bgr or [])
        if isinstance(f, np.ndarray) and f.ndim == 3 and f.shape[2] >= 3 and f.shape[0] >= 4 and f.shape[1] >= 4
    ]
    if not valid_frames:
        return _empty_visual_state()

    import cv2

    sat_means: list[float] = []
    gray_death_count = 0
    red_vignettes: list[float] = []
    small_grays: list[np.ndarray] = []

    for frame in valid_frames:
        bgr = frame[:, :, :3]
        if bgr.dtype != np.uint8:
            bgr = np.clip(bgr, 0, 255).astype(np.uint8)

        h, w = bgr.shape[:2]
        y0 = int(h * 0.15)
        y1 = max(y0 + 1, int(h * 0.85))
        x0 = int(w * 0.15)
        x1 = max(x0 + 1, int(w * 0.85))

        center_crop = bgr[y0:y1, x0:x1]
        hsv = cv2.cvtColor(center_crop, cv2.COLOR_BGR2HSV)
        sat = hsv[:, :, 1]
        sat_median = float(np.median(sat))
        sat_p75 = float(np.percentile(sat, 75))
        sat_means.append(float(np.mean(sat)))
        if sat_median < 28.0 or (sat_median < 62.0 and sat_p75 < 85.0):
            gray_death_count += 1

        red_vignettes.append(_compute_red_vignette(bgr))

        small = cv2.resize(bgr, (320, 180), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        small_grays.append(gray)

    n = len(valid_frames)
    gray_death_ratio = round(gray_death_count / float(n), 3)
    hsv_saturation_mean = round(float(np.mean(sat_means)), 2)
    red_damage_vignette = round(float(np.mean(red_vignettes)), 4)

    static_pairs = 0
    center_flows: list[float] = []
    hud_flows: list[float] = []

    if len(small_grays) >= 2:
        fh, fw = small_grays[0].shape[:2]
        cy0, cy1 = int(fh * 0.15), int(fh * 0.85)
        cx0, cx1 = int(fw * 0.15), int(fw * 0.85)
        center_mask = np.zeros((fh, fw), dtype=bool)
        center_mask[cy0:cy1, cx0:cx1] = True
        hud_mask = ~center_mask

        for i in range(1, len(small_grays)):
            prev_g = small_grays[i - 1]
            curr_g = small_grays[i]

            mad = float(np.mean(np.abs(curr_g.astype(np.float32) - prev_g.astype(np.float32))) / 255.0)
            if mad < 0.012:
                static_pairs += 1

            flow = cv2.calcOpticalFlowFarneback(
                prev_g,
                curr_g,
                None,
                0.5,
                3,
                15,
                3,
                5,
                1.2,
                0,
            )
            mag = np.sqrt(flow[..., 0] ** 2 + flow[..., 1] ** 2)
            center_flows.append(float(np.mean(mag[center_mask])))
            hud_flows.append(float(np.mean(mag[hud_mask])))

        pair_count = len(small_grays) - 1
        static_lobby_ratio = round(static_pairs / float(pair_count), 3)
        center_motion_score = round(float(np.mean(center_flows)), 4)
        hud_edge_motion_score = round(float(np.mean(hud_flows)), 4)
        if center_motion_score < 1e-4 and hud_edge_motion_score < 1e-4:
            center_vs_hud_flow_ratio = 1.0
        else:
            center_vs_hud_flow_ratio = round(center_motion_score / max(hud_edge_motion_score, 0.05), 3)
    else:
        static_lobby_ratio = 0.0
        center_motion_score = 0.0
        hud_edge_motion_score = 0.0
        center_vs_hud_flow_ratio = 1.0

    return {
        "hsv_saturation_mean": hsv_saturation_mean,
        "gray_death_ratio": gray_death_ratio,
        "red_damage_vignette": red_damage_vignette,
        "static_lobby_ratio": static_lobby_ratio,
        "center_motion_score": center_motion_score,
        "hud_edge_motion_score": hud_edge_motion_score,
        "center_vs_hud_flow_ratio": center_vs_hud_flow_ratio,
        "is_death_screen": bool(gray_death_ratio >= 0.5),
        "is_static_lobby": bool(static_lobby_ratio >= 0.75),
        "sampled_frames": n,
    }


def analyze_clip_visual_state(
    video_path: str,
    start_ms: int,
    end_ms: int,
    n_frames: int = 6,
) -> dict[str, Any]:
    """Sample `n_frames` evenly across `[start_ms, end_ms]` and analyze visual state."""
    if not video_path or not os.path.exists(video_path):
        return _empty_visual_state()

    count = max(1, int(n_frames))
    try:
        import cv2
    except Exception:
        return _empty_visual_state()

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return _empty_visual_state()

    frames: list[np.ndarray] = []
    try:
        start_f = max(0.0, float(start_ms))
        end_f = max(start_f, float(end_ms))
        dur = max(0.0, end_f - start_f)

        for i in range(count):
            t_ms = start_f if count == 1 else start_f + (dur * i) / float(count - 1)
            cap.set(cv2.CAP_PROP_POS_MSEC, t_ms)
            ret, frame = cap.read()
            if ret and frame is not None:
                frames.append(frame)
    finally:
        cap.release()

    return analyze_frames_visual_state(frames)
