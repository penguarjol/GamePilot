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

from processing.clip import (
    _ffmpeg_bin,
    _resolve_overlay_specs,
    _run_ffmpeg_drained,
    _visual_input_args,
    probe_audio_streams,
    render_clip_with_edits,
)
from processing.native_assets import list_native_assets
from processing.vfx import (
    BUILTIN_VFX_PRESETS,
    generate_animated_vfx_mov,
    render_vfx_frame,
)


def _make_synthetic_video(
    dst: Path,
    duration_s: float = 3.0,
    width: int = 640,
    height: int = 360,
    fps: int = 30,
    with_audio: bool = True,
) -> Path:
    cmd = [
        _ffmpeg_bin(),
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={width}x{height}:rate={fps}:duration={duration_s}",
    ]
    if with_audio:
        cmd.extend([
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=48000:duration={duration_s}",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
        ])
    cmd.extend([
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-shortest",
        str(dst),
    ])
    rc, err = _run_ffmpeg_drained(cmd)
    if rc != 0 or not dst.exists():
        raise RuntimeError(f"Failed to synthesize video {dst}: {err}")
    return dst


def _make_sticker_png(dst: Path, size: int = 128) -> Path:
    img = np.zeros((size, size, 4), dtype=np.uint8)
    cv2.circle(img, (size // 2, size // 2), size // 2 - 6, (34, 211, 238, 255), -1)
    cv2.circle(img, (size // 2, size // 2), size // 2 - 6, (255, 255, 255, 255), 4)
    cv2.imwrite(str(dst), img)
    return dst


def _read_video_info(path: Path) -> tuple[int, int, int]:
    cap = cv2.VideoCapture(str(path))
    try:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        return w, h, frames
    finally:
        cap.release()


def _probe_mov_with_ffmpeg(path: Path) -> tuple[int, int, int, str]:
    """Decode a PNG-in-MOV via bundled FFmpeg and return (width, height, decoded_frames, pix_fmt)."""
    import re
    cmd = [
        _ffmpeg_bin(),
        "-nostdin",
        "-hide_banner",
        "-i",
        str(path),
        "-f",
        "null",
        "-",
    ]
    rc, stderr = _run_ffmpeg_drained(cmd)
    if rc != 0:
        raise RuntimeError(f"FFmpeg failed to decode {path}: {stderr[-300:]}")
    m_stream = re.search(
        r"Video:\s*\w+[^,\r\n]*,\s*([a-z0-9_]+)(?:\([^)]*\))?,\s*(\d+)x(\d+)",
        stderr,
    )
    if not m_stream:
        raise RuntimeError(f"Could not parse video stream info for {path}: {stderr[-300:]}")
    pix_fmt = m_stream.group(1)
    w, h = int(m_stream.group(2)), int(m_stream.group(3))
    m_frames = re.findall(r"frame=\s*(\d+)", stderr)
    frames = int(m_frames[-1]) if m_frames else 0
    return w, h, frames, pix_fmt


def _read_frame_at(path: Path, frame_idx: int) -> np.ndarray:
    cap = cv2.VideoCapture(str(path))
    try:
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ok, frame = cap.read()
        if not ok or frame is None:
            raise RuntimeError(f"Could not read frame {frame_idx} from {path}")
        return frame
    finally:
        cap.release()


class BuiltinVfxCatalogTests(unittest.TestCase):
    def test_list_native_assets_exposes_all_eight_vfx_presets(self):
        assets = list_native_assets()
        self.assertIn("vfx_presets", assets)
        presets = assets["vfx_presets"]
        self.assertEqual(len(presets), 8)
        ids = [p["id"] for p in presets]
        expected_ids = [
            "explosion",
            "shockwave",
            "fire_sparks",
            "confetti",
            "comic_boom",
            "screen_flash",
            "speed_lines",
            "glitch_hit",
        ]
        self.assertEqual(ids, expected_ids)

        by_id = {p["id"]: p for p in presets}
        self.assertEqual(by_id["explosion"]["default_sfx"], "explosion")
        self.assertAlmostEqual(by_id["explosion"]["default_duration_s"], 0.85)
        self.assertEqual(by_id["shockwave"]["default_sfx"], "vine_boom")
        self.assertEqual(by_id["confetti"]["default_sfx"], "cheer")
        self.assertEqual(by_id["glitch_hit"]["render_mode"], "stream_filter")
        self.assertTrue(by_id["screen_flash"]["full_frame"])
        self.assertTrue(by_id["speed_lines"]["full_frame"])

    def test_visual_input_args_does_not_loop_vfx_mov(self):
        mov_args = _visual_input_args(Path("test_explosion.mov"), one_shot=True)
        self.assertEqual(mov_args, ["-i", "test_explosion.mov"])
        self.assertNotIn("-stream_loop", mov_args)


class AnimatedVfxGenerationTests(unittest.TestCase):
    def test_generate_animated_vfx_mov_all_seven_overlay_presets(self):
        overlay_presets = [
            ("explosion", 0.85),
            ("shockwave", 0.65),
            ("fire_sparks", 1.0),
            ("confetti", 1.4),
            ("comic_boom", 0.75),
            ("screen_flash", 0.35),
            ("speed_lines", 1.2),
        ]
        tmp_files: list[Path] = []
        try:
            for preset_id, dur_s in overlay_presets:
                with self.subTest(preset=preset_id):
                    # Verify procedural RGBA frames contain non-trivial alpha and animate over time
                    f_early = render_vfx_frame(preset_id, 0.12, size=180)
                    f_mid = render_vfx_frame(preset_id, 0.45, size=180)
                    self.assertEqual(f_early.shape, (180, 180, 4))
                    self.assertEqual(f_early.dtype, np.uint8)
                    self.assertGreater(int(f_mid[:, :, 3].max()), 80)
                    self.assertGreater(float(np.abs(f_mid.astype(np.int16) - f_early.astype(np.int16)).mean()), 0.5)

                    mov_path = generate_animated_vfx_mov(
                        preset_id=preset_id,
                        tmp_files=tmp_files,
                        size=180,
                        fps=24,
                        duration_s=dur_s,
                    )
                    self.assertTrue(mov_path.exists())
                    self.assertEqual(mov_path.suffix.lower(), ".mov")
                    self.assertGreater(mov_path.stat().st_size, 1500)

                    w, h, n_frames, pix_fmt = _probe_mov_with_ffmpeg(mov_path)
                    self.assertEqual((w, h), (180, 180))
                    self.assertEqual(pix_fmt, "rgba")
                    self.assertGreaterEqual(n_frames, 6)
            self.assertEqual(len(tmp_files), len(overlay_presets))
        finally:
            for tf in tmp_files:
                tf.unlink(missing_ok=True)


class RealFFmpegVfxRenderTests(unittest.TestCase):
    def test_render_standalone_explosion_vfx_and_paired_sfx(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src = _make_synthetic_video(tmp_dir / "src.mp4", duration_s=3.0)
            base_out = tmp_dir / "base.mp4"
            vfx_out = tmp_dir / "vfx_explosion.mp4"

            render_clip_with_edits(
                video_path=str(src),
                start_ms=0,
                end_ms=3000,
                output_path=str(base_out),
            )
            res = render_clip_with_edits(
                video_path=str(src),
                start_ms=0,
                end_ms=3000,
                output_path=str(vfx_out),
                overlays=[
                    {
                        "type": "vfx",
                        "vfx_preset": "explosion",
                        "x": 0.5,
                        "y": 0.5,
                        "scale": 0.55,
                        "start_s": 0.6,
                        "duration_s": 0.85,
                        "paired_sfx": "explosion",
                    },
                ],
            )
            self.assertTrue(vfx_out.exists())
            self.assertGreater(vfx_out.stat().st_size, 5000)
            self.assertEqual(res["duration_ms"], 3000)
            self.assertGreaterEqual(len(probe_audio_streams(str(vfx_out))), 1)

            # Full 3.0s duration (~90 frames at 30fps) must NOT be cut short by the 0.85s one-shot .mov
            w, h, frames = _read_video_info(vfx_out)
            self.assertEqual((w, h), (640, 360))
            self.assertGreaterEqual(frames, 80)

            # Frame during explosion (~0.85s = frame 25) should differ clearly from baseline render
            diff_mid = np.abs(
                _read_frame_at(vfx_out, 25).astype(np.int16)
                - _read_frame_at(base_out, 25).astype(np.int16)
            ).mean()
            self.assertGreater(float(diff_mid), 3.0)

    def test_render_standalone_glitch_hit_and_full_frame_vfx(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src = _make_synthetic_video(tmp_dir / "src.mp4", duration_s=3.0)
            base_out = tmp_dir / "base.mp4"
            glitch_out = tmp_dir / "vfx_glitch.mp4"

            render_clip_with_edits(
                video_path=str(src),
                start_ms=0,
                end_ms=3000,
                output_path=str(base_out),
            )
            render_clip_with_edits(
                video_path=str(src),
                start_ms=0,
                end_ms=3000,
                output_path=str(glitch_out),
                overlays=[
                    {
                        "type": "vfx",
                        "preset_id": "glitch_hit",
                        "start_s": 0.5,
                        "duration_s": 0.45,
                        "paired_sfx": "hit",
                    },
                    {
                        "type": "vfx",
                        "vfx_preset": "speed_lines",
                        "start_s": 1.2,
                        "duration_s": 0.8,
                    },
                ],
            )
            self.assertTrue(glitch_out.exists())
            w, h, frames = _read_video_info(glitch_out)
            self.assertEqual((w, h), (640, 360))
            self.assertGreaterEqual(frames, 80)

            # Frame during glitch_hit (~0.7s = frame 21) should differ from baseline
            diff_glitch = np.abs(
                _read_frame_at(glitch_out, 21).astype(np.int16)
                - _read_frame_at(base_out, 21).astype(np.int16)
            ).mean()
            self.assertGreater(float(diff_glitch), 2.0)

    def test_render_sticker_and_meme_text_with_attached_shockwave_and_glitch_effects(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src = _make_synthetic_video(tmp_dir / "src.mp4", duration_s=3.0)
            sticker = _make_sticker_png(tmp_dir / "sticker.png")
            out = tmp_dir / "attached_vfx.mp4"

            # Verify _resolve_overlay_specs creates animated .mov for shockwave and glitch window for glitch_hit
            tmp_files: list[Path] = []
            try:
                vis, aud, vfx_specs, glitch_specs = _resolve_overlay_specs(
                    [
                        {
                            "type": "sticker",
                            "path": str(sticker),
                            "x": 0.72,
                            "y": 0.35,
                            "scale": 0.24,
                            "start_s": 0.4,
                            "duration_s": 1.4,
                            "effect": "shockwave",
                            "paired_sfx": "vine_boom",
                        },
                        {
                            "type": "meme_text",
                            "text": "CLUTCH",
                            "start_s": 1.5,
                            "duration_s": 1.0,
                            "effect": "glitch_hit",
                        },
                    ],
                    duration_s=3.0,
                    tmp_files=tmp_files,
                )
                self.assertEqual(len(vis), 1)
                self.assertEqual(len(aud), 1)
                self.assertEqual(len(vfx_specs), 1)
                self.assertEqual(vfx_specs[0]["preset_id"], "shockwave")
                self.assertEqual(vfx_specs[0]["path"].suffix.lower(), ".mov")
                self.assertEqual(len(glitch_specs), 1)
            finally:
                for tf in tmp_files:
                    tf.unlink(missing_ok=True)

            res = render_clip_with_edits(
                video_path=str(src),
                start_ms=0,
                end_ms=3000,
                output_path=str(out),
                overlays=[
                    {
                        "type": "sticker",
                        "path": str(sticker),
                        "x": 0.72,
                        "y": 0.35,
                        "scale": 0.24,
                        "start_s": 0.4,
                        "duration_s": 1.4,
                        "effect": "shockwave",
                        "paired_sfx": "vine_boom",
                    },
                    {
                        "type": "meme_text",
                        "text": "CLUTCH",
                        "start_s": 1.5,
                        "duration_s": 1.0,
                        "effect": "glitch_hit",
                    },
                ],
            )
            self.assertTrue(out.exists())
            self.assertGreater(out.stat().st_size, 5000)
            self.assertEqual(res["duration_ms"], 3000)
            w, h, frames = _read_video_info(out)
            self.assertEqual((w, h), (640, 360))
            self.assertGreaterEqual(frames, 80)


if __name__ == "__main__":
    unittest.main()
