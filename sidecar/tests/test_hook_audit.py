"""Unit tests for deterministic Hook Audit & Visual Cadence Analyzer (opus-pro benchmark upgrades)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from detection.hook_audit import analyze_clip_hook_and_cadence, format_hook_audit_tag


def _write_synthetic_video(path: Path, frames: list[np.ndarray], fps: float = 15.0) -> None:
    h, w = frames[0].shape[:2]
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, fps, (w, h))
    for f in frames:
        writer.write(f)
    writer.release()


class HookAuditTests(unittest.TestCase):
    def test_active_gameplay_beats_static_dead_air_and_loading_flicker(self):
        with tempfile.TemporaryDirectory() as td:
            active_mp4 = Path(td) / "active.mp4"
            static_mp4 = Path(td) / "static_flicker.mp4"

            rng = np.random.default_rng(7)
            # Active clip: continuous colorful moving pattern, smooth lighting
            active_frames = []
            for i in range(75):  # 5s @ 15fps
                frame = np.full((180, 320, 3), (60, 110, 90), dtype=np.uint8)
                x = (i * 19) % 240
                cv2.rectangle(frame, (x, 30), (x + 70, 150), (220, 180, 40), -1)
                cv2.circle(frame, (300 - x, 90), 28, (40, 80, 230), -1)
                active_frames.append(frame)
            _write_synthetic_video(active_mp4, active_frames)

            # Rejected-style clip: 2.5s frozen menu + sudden white-to-black loading flash
            static_frames = []
            frozen = np.full((180, 320, 3), (45, 45, 45), dtype=np.uint8)
            for i in range(75):
                if i < 38:
                    static_frames.append(frozen.copy())
                elif i < 50:
                    static_frames.append(np.full((180, 320, 3), (245, 245, 245), dtype=np.uint8))
                else:
                    noise = rng.integers(20, 180, size=(180, 320, 3), dtype=np.uint8)
                    static_frames.append(noise)
            _write_synthetic_video(static_mp4, static_frames)

            res_active = analyze_clip_hook_and_cadence(str(active_mp4))
            res_static = analyze_clip_hook_and_cadence(str(static_mp4))

            self.assertTrue(res_active["ok"])
            self.assertTrue(res_static["ok"])
            self.assertGreater(res_active["rehook_active_ratio"], res_static["rehook_active_ratio"])
            self.assertGreater(res_static["flicker_max"], 40.0)
            self.assertTrue(res_static["has_loading_flicker"])
            self.assertGreater(res_active["hook_grade"], res_static["hook_grade"])
            self.assertGreater(res_static["suggested_hook_trim_s"], 0.0)
            self.assertIsNotNone(res_static["hook_fix"])

            tag = format_hook_audit_tag(res_static)
            self.assertIn("HOOK_AUDIT", tag)
            self.assertIn("LOADING_OR_MENU_FLICKER", tag)

    def test_missing_video_returns_safe_fallback(self):
        res = analyze_clip_hook_and_cadence("Z:/nonexistent/clip.mp4")
        self.assertFalse(res["ok"])
        self.assertEqual(format_hook_audit_tag(res), "")


if __name__ == "__main__":
    unittest.main()
