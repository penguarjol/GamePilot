from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

import cv2

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from processing.clip import (
    _build_vertical_filter,
    _ffmpeg_bin,
    _run_ffmpeg_drained,
    extract_peak_thumbnail,
    render_clip_with_edits,
)
from processing.compilation import build_themed_compilation
from processing.native_assets import (
    NATIVE_BADGES,
    NATIVE_MEME_TEXTS,
    get_badge_preset,
    get_meme_text_preset,
    list_native_assets,
)


def _make_synthetic_video(
    dst: Path,
    duration_s: float = 3.0,
    width: int = 640,
    height: int = 360,
    fps: int = 30,
    with_audio: bool = True,
    freq_hz: int = 440,
) -> Path:
    cmd = [
        _ffmpeg_bin(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate={fps}:duration={duration_s}",
    ]
    if with_audio:
        cmd.extend([
            "-f", "lavfi", "-i", f"sine=frequency={freq_hz}:sample_rate=48000:duration={duration_s}",
            "-c:a", "aac", "-b:a", "128k",
        ])
    cmd.extend([
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-shortest",
        str(dst),
    ])
    rc, err = _run_ffmpeg_drained(cmd)
    if rc != 0 or not dst.exists():
        raise RuntimeError(f"Failed to synthesize video {dst}: {err}")
    return dst


def _make_synthetic_wav(dst: Path, duration_s: float = 2.5, freq_hz: int = 220) -> Path:
    cmd = [
        _ffmpeg_bin(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", f"sine=frequency={freq_hz}:sample_rate=48000:duration={duration_s}",
        str(dst),
    ]
    rc, err = _run_ffmpeg_drained(cmd)
    if rc != 0 or not dst.exists():
        raise RuntimeError(f"Failed to synthesize wav {dst}: {err}")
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


class NativeAssetsTests(unittest.TestCase):
    def test_builtin_meme_texts_and_badges(self):
        expected_texts = {
            "WAIT FOR IT", "COOKED", "CLUTCH", "NO WAY", "RIP",
            "1V9", "INSTANT KARMA", "BRO REALLY THOUGHT", "GG EZ", "WHAT?!",
        }
        actual_texts = {m["text"] for m in NATIVE_MEME_TEXTS}
        self.assertTrue(expected_texts.issubset(actual_texts))

        expected_badges = {"SKULL", "CROWN", "FIRE", "100", "RIP", "CLUTCH"}
        actual_badges = {b["label"] for b in NATIVE_BADGES}
        self.assertTrue(expected_badges.issubset(actual_badges))

        cooked = get_meme_text_preset("cooked")
        self.assertEqual(cooked["text"], "COOKED")
        custom = get_meme_text_preset("insane diff")
        self.assertEqual(custom["text"], "INSANE DIFF")
        self.assertIsNotNone(get_badge_preset("crown"))
        self.assertIsNone(get_badge_preset("nonexistent_badge"))

    def test_list_native_assets_scans_local_folders_and_bundled_sfx(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stickers_dir = root / "stickers"
            sfx_dir = root / "sfx"
            music_dir = root / "music"
            stickers_dir.mkdir()
            sfx_dir.mkdir()
            music_dir.mkdir()

            (stickers_dir / "pog.gif").write_bytes(b"GIF89a")
            (stickers_dir / "badge.png").write_bytes(b"\x89PNG")
            (stickers_dir / "anim.webp").write_bytes(b"RIFF")
            (stickers_dir / "ignore.txt").write_text("nope", encoding="utf-8")

            (sfx_dir / "custom_boom.wav").write_bytes(b"RIFF")
            (sfx_dir / "laugh.mp3").write_bytes(b"ID3")
            (music_dir / "phonk_loop.ogg").write_bytes(b"OggS")

            assets = list_native_assets(
                stickers_dir=str(stickers_dir),
                sfx_dir=str(sfx_dir),
                music_dir=str(music_dir),
            )

            self.assertEqual(
                set(assets.keys()),
                {"meme_texts", "badges", "local_stickers", "local_sfx", "local_music", "vfx_presets", "local_vfx"},
            )
            self.assertEqual(len(assets["meme_texts"]), len(NATIVE_MEME_TEXTS))
            self.assertEqual(len(assets["badges"]), len(NATIVE_BADGES))

            sticker_names = {s["filename"] for s in assets["local_stickers"]}
            self.assertEqual(sticker_names, {"pog.gif", "badge.png", "anim.webp"})

            sfx_names = {s["filename"] for s in assets["local_sfx"]}
            self.assertIn("custom_boom.wav", sfx_names)
            self.assertIn("laugh.mp3", sfx_names)
            # Bundled SFX from sidecar/sfx/*.wav must also be included
            self.assertIn("vine_boom.wav", sfx_names)

            music_names = {m["filename"] for m in assets["local_music"]}
            self.assertEqual(music_names, {"phonk_loop.ogg"})

        # Non-existent dirs must not crash
        fallback = list_native_assets(
            stickers_dir="Z:/definitely_missing_stickers_dir",
            sfx_dir=None,
            music_dir="",
        )
        self.assertEqual(fallback["local_stickers"], [])
        self.assertEqual(fallback["local_music"], [])
        self.assertGreaterEqual(len(fallback["local_sfx"]), 1)


class VerticalFilterTests(unittest.TestCase):
    def test_build_vertical_filter_modes(self):
        center = _build_vertical_filter("center", crop_x=0.25)
        self.assertIn("crop=", center)
        self.assertIn("0.250", center)
        self.assertIn("scale=1080:1920", center)
        self.assertNotIn(";", center)

        blur = _build_vertical_filter("blur_canvas", crop_x=0.5)
        self.assertIn("split[bg][fg]", blur)
        self.assertIn("boxblur=20:5", blur)
        self.assertIn("overlay=(W-w)/2:(H-h)/2", blur)

        split = _build_vertical_filter("split_focus", crop_x=0.8)
        self.assertIn("split[top][bot]", split)
        self.assertIn("scale=1080:1280", split)
        self.assertIn("scale=1080:640", split)
        self.assertIn("vstack=inputs=2", split)
        self.assertIn("0.800", split)

        # Clamping and unknown fallback
        clamped = _build_vertical_filter("unknown_mode", crop_x=2.5)
        self.assertIn("1.000", clamped)
        self.assertIn("scale=1080:1920", clamped)


class RealFFmpegMediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp_path = Path(cls._tmp.name)
        cls.video_a = _make_synthetic_video(
            cls.tmp_path / "clip_a.mp4", duration_s=3.5, width=640, height=360, freq_hz=440
        )
        cls.video_b = _make_synthetic_video(
            cls.tmp_path / "clip_b.mp4", duration_s=2.5, width=960, height=540, freq_hz=660
        )
        cls.video_muted = _make_synthetic_video(
            cls.tmp_path / "clip_muted.mp4", duration_s=2.0, width=854, height=480, with_audio=False
        )
        cls.music_wav = _make_synthetic_wav(cls.tmp_path / "bg_music.wav", duration_s=2.0, freq_hz=220)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_render_blur_canvas_discord_fit_watermark_meme_lufs_and_ducking(self):
        out_mp4 = self.tmp_path / "rendered_blur_discord.mp4"
        res = render_clip_with_edits(
            video_path=str(self.video_a),
            start_ms=0,
            end_ms=3500,
            trim_start_ms=300,
            trim_end_ms=2800,
            output_path=str(out_mp4),
            vertical_crop=True,
            vertical_layout="blur_canvas",
            music_path=str(self.music_wav),
            music_volume=0.25,
            auto_duck_music=True,
            normalize_lufs=True,
            discord_fit=True,
            watermark_text="@GamePilot:Live",
            watermark_pos="bottom_right",
            meme_text="COOKED",
            meme_text_start_s=0.3,
        )

        self.assertTrue(out_mp4.exists())
        size_bytes = out_mp4.stat().st_size
        self.assertGreater(size_bytes, 10_000)
        self.assertLess(size_bytes, int(9.5 * 1024 * 1024))
        self.assertEqual(res["output_path"], str(out_mp4))
        self.assertAlmostEqual(res["duration_ms"], 2500, delta=100)

        w, h, frames = _read_video_info(out_mp4)
        self.assertEqual((w, h), (1080, 1920))
        self.assertGreater(frames, 30)

    def test_render_split_focus_and_native_badge_overlay(self):
        out_mp4 = self.tmp_path / "rendered_split.mp4"
        res = render_clip_with_edits(
            video_path=str(self.video_a),
            start_ms=200,
            end_ms=2200,
            output_path=str(out_mp4),
            vertical_crop=True,
            vertical_layout="split_focus",
            crop_x=0.5,
            overlays=[{"type": "badge", "preset_id": "clutch", "start_s": 0.2, "duration_s": 1.2}],
        )
        self.assertTrue(out_mp4.exists())
        self.assertEqual(res["format"], "mp4")
        w, h, frames = _read_video_info(out_mp4)
        self.assertEqual((w, h), (1080, 1920))
        self.assertGreater(frames, 20)

    def test_extract_peak_thumbnail_produces_valid_jpeg(self):
        thumb_jpg = self.tmp_path / "peak_thumb.jpg"
        res = extract_peak_thumbnail(
            video_path=str(self.video_a),
            start_ms=200,
            end_ms=3200,
            output_path=str(thumb_jpg),
        )
        self.assertEqual(res["output_path"], str(thumb_jpg))
        self.assertGreaterEqual(res["peak_ms"], 200)
        self.assertLessEqual(res["peak_ms"], 3200)
        self.assertTrue(thumb_jpg.exists())
        self.assertGreater(thumb_jpg.stat().st_size, 1000)
        # Verify JPEG header and OpenCV decode
        self.assertEqual(thumb_jpg.read_bytes()[:2], b"\xff\xd8")
        img = cv2.imread(str(thumb_jpg))
        self.assertIsNotNone(img)
        self.assertEqual(img.shape[0], 360)
        self.assertEqual(img.shape[1], 640)

    def test_build_themed_compilation_heterogeneous_clips_and_title_card(self):
        out_comp = self.tmp_path / "montage.mp4"
        res = build_themed_compilation(
            clip_paths=[str(self.video_a), str(self.video_b), str(self.video_muted)],
            output_path=str(out_comp),
            transition="fade",
            transition_duration=0.4,
            title_card="CLUTCH MONTAGE",
            normalize_lufs=True,
        )
        self.assertTrue(out_comp.exists())
        self.assertGreater(out_comp.stat().st_size, 20_000)
        self.assertEqual(res["output_path"], str(out_comp))
        self.assertEqual(res["clips_used"], 3)
        self.assertGreater(res["duration_ms"], 5000)

        w, h, frames = _read_video_info(out_comp)
        self.assertEqual((w, h), (1280, 720))
        self.assertGreater(frames, 120)

    def test_api_v350_endpoints_and_models(self):
        import api

        # Verify new DetectRequest & ProcessRequest optional fields accept v3.5.0 payloads
        dreq = api.DetectRequest(
            video_path=str(self.video_a),
            game_id="league",
            game_skill_md="---\ngame_id: league\n---\n# Test",
            telemetry_events=[{"type": "ChampionKill", "ts_ms": 1000}],
            viral_benchmark={"median_duration_s": 18},
            vision_model="qwen2.5vl:7b",
            auto_stickers_sfx=True,
            giphy_api_key=None,
            brand_preset={"watermark_text": "@Tester"},
        )
        self.assertTrue(dreq.auto_stickers_sfx)

        preq = api.ProcessRequest(
            video_path=str(self.video_a),
            start_ms=0,
            end_ms=2000,
            vertical_crop=True,
            vertical_layout="blur_canvas",
            discord_fit=True,
            normalize_lufs=True,
            watermark_text="@Tester",
            meme_text="CLUTCH",
        )
        self.assertEqual(preq.vertical_layout, "blur_canvas")

        # Verify GET /assets/native handler directly
        native_res = asyncio.run(api.native_assets_endpoint())
        self.assertIn("meme_texts", native_res)
        self.assertIn("badges", native_res)

        # Verify POST /skills/generate & POST /skills/evolve handlers
        gen_res = asyncio.run(
            api.generate_skill_endpoint(api.SkillGenerateRequest(game_id="tft", game_name="Teamfight Tactics"))
        )
        self.assertIn("markdown", gen_res)

        evo_res = asyncio.run(
            api.evolve_skill_endpoint(
                api.SkillEvolveRequest(
                    game_id="tft",
                    current_markdown=gen_res["markdown"],
                    feedback_context={"signal_weights": {"audio_scale": 0.8}},
                )
            )
        )
        self.assertEqual(evo_res["version"], 2)

        # Verify POST /thumbnail/peak & POST /compile handlers
        api_thumb = self.tmp_path / "api_thumb.jpg"
        thumb_res = asyncio.run(
            api.peak_thumbnail_endpoint(
                api.PeakThumbnailRequest(
                    video_path=str(self.video_a),
                    start_ms=0,
                    end_ms=2500,
                    output_path=str(api_thumb),
                )
            )
        )
        self.assertTrue(Path(thumb_res["output_path"]).exists())

        api_comp = self.tmp_path / "api_comp.mp4"
        comp_res = asyncio.run(
            api.compile_montage_endpoint(
                api.CompileRequest(
                    clip_paths=[str(self.video_a), str(self.video_b)],
                    output_path=str(api_comp),
                    transition="cut",
                    normalize_lufs=False,
                )
            )
        )
        self.assertEqual(comp_res["clips_used"], 2)
        self.assertTrue(Path(comp_res["output_path"]).exists())


if __name__ == "__main__":
    unittest.main()
