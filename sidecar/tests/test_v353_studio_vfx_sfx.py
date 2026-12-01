from __future__ import annotations

import sys
import tempfile
import unittest
import wave
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from processing.clip import (
    _build_camera_shake_filter,
    _ffmpeg_bin,
    _resolve_overlay_specs,
    _run_ffmpeg_drained,
    probe_audio_streams,
    render_clip_with_edits,
)
from processing.compilation import build_themed_compilation
from processing.native_assets import list_native_assets
from processing.vfx import CAMERA_SHAKE_VFX_IDS, render_vfx_frame

SFX_DIR = SIDECAR_DIR / "sfx"

EXPECTED_SFX_SPECS: dict[str, tuple[float, float]] = {
    "drum_roll.wav": (1.8, 3.5),
    "vine_boom.wav": (0.9, 2.2),
    "explosion.wav": (1.2, 2.8),
    "glass_break.wav": (0.8, 2.2),
    "airhorn.wav": (1.1, 2.5),
    "crowd_cheer.wav": (1.8, 3.5),
    "whoosh_fast.wav": (0.45, 1.4),
    "suspense_hit.wav": (1.3, 3.0),
    "buzzer_wrong.wav": (0.6, 1.8),
    "ding_notification.wav": (0.65, 1.8),
    "impact_hit.wav": (0.35, 1.4),
    "mlg_hitmarker.wav": (0.05, 0.25),
}


def _make_synthetic_video(
    dst: Path,
    duration_s: float = 3.0,
    width: int = 640,
    height: int = 360,
    fps: int = 30,
    with_audio: bool = True,
    source_filter: Optional[str] = None,
) -> Path:
    vsrc = source_filter or f"testsrc2=size={width}x{height}:rate={fps}:duration={duration_s}"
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
        vsrc,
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


def _make_black_bg_stock_vfx_mp4(dst: Path, duration_s: float = 1.0, size: int = 240, fps: int = 24) -> Path:
    """Create a black-background MP4 stock VFX clip with a bright glowing fireball core."""
    n_frames = max(6, int(round(duration_s * fps)))
    raw = []
    for i in range(n_frames):
        t = i / max(1, n_frames - 1)
        frame = np.zeros((size, size, 3), dtype=np.uint8)
        rad = max(8, int(size * (0.12 + 0.28 * np.sin(t * np.pi))))
        cv2.circle(frame, (size // 2, size // 2), rad, (255, 160, 40), -1, cv2.LINE_AA)
        cv2.circle(frame, (size // 2, size // 2), max(4, rad // 2), (255, 255, 220), -1, cv2.LINE_AA)
        raw.append(frame.tobytes())
    cmd = [
        _ffmpeg_bin(),
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{size}x{size}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        str(dst),
    ]
    import subprocess
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    _, err = proc.communicate(input=b"".join(raw), timeout=20)
    if proc.returncode != 0 or not dst.exists():
        raise RuntimeError(f"Failed to build stock VFX mp4: {err.decode('utf-8', errors='ignore')}")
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


class StudioSfxLibraryTests(unittest.TestCase):
    def test_all_twelve_studio_wavs_are_48khz_stereo_authentic_and_non_placeholder(self):
        wav_files = sorted(SFX_DIR.glob("*.wav"))
        names = {p.name for p in wav_files}
        self.assertTrue(
            set(EXPECTED_SFX_SPECS.keys()).issubset(names),
            f"Missing bundled SFX files: {set(EXPECTED_SFX_SPECS.keys()) - names}",
        )

        # Ensure ZERO legacy 22,094-byte placeholder files remain
        for wav_path in wav_files:
            self.assertNotEqual(
                wav_path.stat().st_size,
                22094,
                f"Legacy 22KB placeholder WAV still present: {wav_path.name}",
            )

        for fname, (min_dur, max_dur) in EXPECTED_SFX_SPECS.items():
            wav_path = SFX_DIR / fname
            with self.subTest(sfx=fname):
                self.assertTrue(wav_path.is_file(), f"Missing {fname}")
                with wave.open(str(wav_path), "rb") as wf:
                    sr = wf.getframerate()
                    ch = wf.getnchannels()
                    sw = wf.getsampwidth()
                    n_frames = wf.getnframes()
                    raw = wf.readframes(n_frames)

                self.assertEqual(sr, 48000, f"{fname} must be 48 kHz")
                self.assertEqual(ch, 2, f"{fname} must be stereo (2ch)")
                self.assertEqual(sw, 2, f"{fname} must be 16-bit PCM")

                dur_s = n_frames / float(sr)
                self.assertGreaterEqual(dur_s, min_dur, f"{fname} duration {dur_s:.2f}s too short")
                self.assertLessEqual(dur_s, max_dur, f"{fname} duration {dur_s:.2f}s too long")

                samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32).reshape(-1, 2) / 32768.0
                rms = float(np.sqrt(np.mean(samples * samples)))
                peak = float(np.max(np.abs(samples)))
                self.assertGreater(rms, 0.02, f"{fname} RMS {rms:.4f} is near-silent")
                self.assertGreater(peak, 0.55, f"{fname} peak {peak:.4f} is under-normalized")
                self.assertLessEqual(peak, 0.9999, f"{fname} clips")

        # Verify drum_roll.wav actually builds dynamically (later energy > opening energy)
        with wave.open(str(SFX_DIR / "drum_roll.wav"), "rb") as wf:
            dr = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        early_rms = float(np.sqrt(np.mean(dr[: 48000 * 1] ** 2)))
        peak_rms = float(np.sqrt(np.mean(dr[48000 * 2 : 48000 * 4] ** 2)))
        self.assertGreater(peak_rms, early_rms * 1.25, "drum_roll should crescendo into the crash")


class VolumetricVfxAndLocalVfxTests(unittest.TestCase):
    def test_volumetric_vfx_frames_have_rich_color_bloom_and_motion(self):
        # Explosion: blackbody orange/gold/white + FBM variation + smoke
        exp_mid = render_vfx_frame("explosion", 0.35, size=200)
        exp_late = render_vfx_frame("explosion", 0.72, size=200)
        self.assertEqual(exp_mid.shape, (200, 200, 4))
        self.assertEqual(exp_mid.dtype, np.uint8)
        # Red channel dominates blue in fireball core/bloom
        self.assertGreater(float(exp_mid[:, :, 2].mean()), float(exp_mid[:, :, 0].mean()))
        self.assertGreater(int(exp_mid[:, :, 3].max()), 200)
        self.assertGreater(float(np.abs(exp_mid.astype(np.int16) - exp_late.astype(np.int16)).mean()), 4.0)

        # Shockwave: dual cyan + magenta rings with high alpha & color diversity
        sw = render_vfx_frame("shockwave", 0.38, size=200)
        self.assertEqual(sw.shape, (200, 200, 4))
        self.assertGreater(int(sw[:, :, 3].max()), 180)
        self.assertGreater(int(sw[:, :, 0].max()), 180)  # strong cyan/magenta blue channel
        self.assertGreater(int(sw[:, :, 2].max()), 150)  # magenta/hot red channel

        # 3D confetti, fire_sparks, comic_boom, screen_flash, speed_lines all render cleanly
        for preset in ("fire_sparks", "confetti", "comic_boom", "screen_flash", "speed_lines"):
            with self.subTest(preset=preset):
                f1 = render_vfx_frame(preset, 0.18, size=180)
                f2 = render_vfx_frame(preset, 0.52, size=180)
                self.assertEqual(f1.shape, (180, 180, 4))
                self.assertGreater(int(f2[:, :, 3].max()), 90)
                self.assertGreater(float(np.abs(f2.astype(np.int16) - f1.astype(np.int16)).mean()), 0.5)

    def test_list_native_assets_scans_local_vfx_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            vfx_dir = Path(tmp) / "vfx"
            vfx_dir.mkdir()
            (vfx_dir / "action_fireball.mp4").write_bytes(b"\x00\x00\x00\x18ftyp")
            (vfx_dir / "alpha_blast.mov").write_bytes(b"\x00\x00\x00\x14ftyp")
            (vfx_dir / "sparks_loop.webm").write_bytes(b"\x1a\x45\xdf\xa3")
            (vfx_dir / "burst.gif").write_bytes(b"GIF89a")
            (vfx_dir / "readme.txt").write_text("ignore", encoding="utf-8")

            assets = list_native_assets(vfx_dir=str(vfx_dir))
            self.assertIn("local_vfx", assets)
            found_names = {item["filename"] for item in assets["local_vfx"]}
            self.assertEqual(
                found_names,
                {"action_fireball.mp4", "alpha_blast.mov", "sparks_loop.webm", "burst.gif"},
            )
            self.assertTrue(all(item["source"] == "local" for item in assets["local_vfx"]))

    def test_camera_shake_rig_defaults_and_filter_builder(self):
        self.assertEqual(CAMERA_SHAKE_VFX_IDS, frozenset({"explosion", "shockwave", "comic_boom", "glitch_hit"}))
        f_str = _build_camera_shake_filter([(0.5, 0.95)], 640, 360)
        self.assertIn("crop=w='trunc(iw*0.94/2)*2'", f_str)
        self.assertIn("exp(-(t-0.500)*7)*sin((t-0.500)*55)", f_str)
        self.assertIn("scale=640:360", f_str)

        tmp_files: list[Path] = []
        try:
            _, _, vfx_specs, glitch_specs = _resolve_overlay_specs(
                [
                    {"type": "vfx", "vfx_preset": "explosion", "start_s": 0.5},
                    {"type": "vfx", "vfx_preset": "shockwave", "start_s": 1.0, "camera_shake": False},
                    {"type": "vfx", "vfx_preset": "confetti", "start_s": 1.5},
                    {"type": "vfx", "vfx_preset": "glitch_hit", "start_s": 2.0},
                ],
                duration_s=3.0,
                tmp_files=tmp_files,
            )
            by_preset = {v["preset_id"]: v for v in vfx_specs}
            self.assertTrue(by_preset["explosion"]["camera_shake"])
            self.assertFalse(by_preset["shockwave"]["camera_shake"])
            self.assertFalse(by_preset["confetti"]["camera_shake"])
            self.assertEqual(len(glitch_specs), 1)
            self.assertTrue(glitch_specs[0]["camera_shake"])
        finally:
            for tf in tmp_files:
                tf.unlink(missing_ok=True)

    def test_real_ffmpeg_render_explosion_camera_shake_shockwave_and_local_vfx(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src = _make_synthetic_video(tmp_dir / "src.mp4", duration_s=3.0)
            stock_mp4 = _make_black_bg_stock_vfx_mp4(tmp_dir / "stock_fire.mp4", duration_s=0.8)

            base_out = tmp_dir / "base.mp4"
            exp_out = tmp_dir / "exp_shake.mp4"
            sw_out = tmp_dir / "shockwave.mp4"
            local_out = tmp_dir / "local_vfx.mp4"

            render_clip_with_edits(str(src), 0, 3000, str(base_out))

            # 1. Explosion + camera_shake=True + bundled studio explosion.wav
            res_exp = render_clip_with_edits(
                video_path=str(src),
                start_ms=0,
                end_ms=3000,
                output_path=str(exp_out),
                camera_shake=True,
                overlays=[
                    {
                        "type": "vfx",
                        "vfx_preset": "explosion",
                        "x": 0.5,
                        "y": 0.5,
                        "scale": 0.55,
                        "start_s": 0.5,
                        "duration_s": 0.85,
                        "camera_shake": True,
                        "paired_sfx": "explosion",
                    }
                ],
            )
            self.assertTrue(exp_out.exists())
            self.assertEqual(res_exp["duration_ms"], 3000)
            w, h, frames = _read_video_info(exp_out)
            self.assertEqual((w, h), (640, 360))
            self.assertGreaterEqual(frames, 80)
            self.assertGreaterEqual(len(probe_audio_streams(str(exp_out))), 1)
            diff_exp = np.abs(
                _read_frame_at(exp_out, 22).astype(np.int16)
                - _read_frame_at(base_out, 22).astype(np.int16)
            ).mean()
            self.assertGreater(float(diff_exp), 5.0)

            # 2. Dual-ring cyan/magenta shockwave + vine_boom
            render_clip_with_edits(
                video_path=str(src),
                start_ms=0,
                end_ms=3000,
                output_path=str(sw_out),
                overlays=[
                    {
                        "type": "vfx",
                        "vfx_preset": "shockwave",
                        "x": 0.5,
                        "y": 0.5,
                        "scale": 0.6,
                        "start_s": 0.6,
                        "duration_s": 0.65,
                        "paired_sfx": "vine_boom",
                    }
                ],
            )
            self.assertTrue(sw_out.exists())
            self.assertEqual(_read_video_info(sw_out)[:2], (640, 360))

            # 3. Drop-in black-background .mp4 local_vfx with automatic colorkey compositing
            render_clip_with_edits(
                video_path=str(src),
                start_ms=0,
                end_ms=3000,
                output_path=str(local_out),
                overlays=[
                    {
                        "type": "local_vfx",
                        "path": str(stock_mp4),
                        "x": 0.5,
                        "y": 0.5,
                        "scale": 0.5,
                        "start_s": 0.6,
                        "duration_s": 0.8,
                        "camera_shake": True,
                    }
                ],
            )
            self.assertTrue(local_out.exists())
            w_l, h_l, frames_l = _read_video_info(local_out)
            self.assertEqual((w_l, h_l), (640, 360))
            self.assertGreaterEqual(frames_l, 80)
            diff_loc = np.abs(
                _read_frame_at(local_out, 27).astype(np.int16)
                - _read_frame_at(base_out, 27).astype(np.int16)
            ).mean()
            self.assertGreater(float(diff_loc), 3.0)


class OptionalMontageTitleCardTests(unittest.TestCase):
    def test_title_card_none_vs_custom_duration_and_styles(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            clip_a = _make_synthetic_video(tmp_dir / "a.mp4", duration_s=2.0)
            clip_b = _make_synthetic_video(tmp_dir / "b.mp4", duration_s=2.0)

            out_no_title = tmp_dir / "no_title.mp4"
            out_empty_title = tmp_dir / "empty_title.mp4"
            out_with_title = tmp_dir / "with_title.mp4"
            out_kinetic = tmp_dir / "kinetic_title.mp4"

            res_none = build_themed_compilation(
                clip_paths=[str(clip_a), str(clip_b)],
                output_path=str(out_no_title),
                transition="cut",
                title_card=None,
                normalize_lufs=False,
            )
            res_empty = build_themed_compilation(
                clip_paths=[str(clip_a), str(clip_b)],
                output_path=str(out_empty_title),
                transition="cut",
                title_card="   ",
                normalize_lufs=False,
            )
            res_titled = build_themed_compilation(
                clip_paths=[str(clip_a), str(clip_b)],
                output_path=str(out_with_title),
                transition="cut",
                title_card="My Montage",
                title_card_duration_s=2.5,
                title_card_style="cinematic",
                normalize_lufs=False,
            )
            res_kinetic = build_themed_compilation(
                clip_paths=[str(clip_a), str(clip_b)],
                output_path=str(out_kinetic),
                transition="cut",
                title_card="CLUTCH REEL",
                title_card_duration_s=1.5,
                title_card_style="kinetic",
                normalize_lufs=False,
            )

            self.assertFalse(res_none["title_card_used"])
            self.assertFalse(res_empty["title_card_used"])
            self.assertTrue(res_titled["title_card_used"])
            self.assertTrue(res_kinetic["title_card_used"])

            # Without title card must be clearly shorter than with 2.5s title card
            self.assertAlmostEqual(res_none["duration_ms"], res_empty["duration_ms"], delta=200)
            self.assertGreater(res_titled["duration_ms"] - res_none["duration_ms"], 1800)
            self.assertGreater(res_kinetic["duration_ms"] - res_none["duration_ms"], 1000)
            self.assertGreater(res_titled["duration_ms"], res_kinetic["duration_ms"])


if __name__ == "__main__":
    unittest.main()
