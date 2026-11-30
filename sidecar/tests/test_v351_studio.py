from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import cv2
import numpy as np

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from processing.clip import (
    _ffmpeg_bin,
    _hex_to_ass_color,
    _run_ffmpeg_drained,
    _write_ass_subtitles,
    probe_audio_streams,
    render_clip_with_edits,
)
from processing.compilation import (
    _apply_speed_ramp,
    _detect_beats_numpy_fallback,
    build_themed_compilation,
    detect_music_beats,
)
from processing.thumbnail import generate_viral_thumbnails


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


def _make_rhythmic_beat_wav(dst: Path, duration_s: float = 6.0, bpm: float = 120.0) -> Path:
    """Synthesize a crisp rhythmic kick/beat track at exact BPM for beat-sync testing."""
    sr = 22050
    n = int(sr * duration_s)
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = np.zeros(n, dtype=np.float32)
    period = 60.0 / bpm
    beat_t = 0.25
    while beat_t < duration_s - 0.1:
        idx0 = int(beat_t * sr)
        hit_len = min(int(0.18 * sr), n - idx0)
        if hit_len > 0:
            ht = np.arange(hit_len, dtype=np.float32) / float(sr)
            freq = 120.0 * np.exp(-ht * 18.0) + 45.0
            phase = 2.0 * np.pi * np.cumsum(freq) / float(sr)
            env = np.exp(-ht * 16.0)
            sig[idx0 : idx0 + hit_len] += np.sin(phase) * env * 0.9
        beat_t += period
    # Light harmonic bed
    sig += 0.08 * np.sin(2.0 * np.pi * 220.0 * t)
    pcm = np.clip(sig * 32767.0, -32767, 32767).astype(np.int16)
    with wave.open(str(dst), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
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


class SpeakerCaptionTests(unittest.TestCase):
    def test_hex_to_ass_color_conversions(self):
        self.assertEqual(_hex_to_ass_color("#22d3ee"), "&H00EED322&")
        self.assertEqual(_hex_to_ass_color("#facc15"), "&H0015CCFA&")
        self.assertEqual(_hex_to_ass_color("#4ade80"), "&H0080DE4A&")
        self.assertEqual(_hex_to_ass_color("#fb7185"), "&H008571FB&")
        self.assertEqual(_hex_to_ass_color("ff00aa"), "&H00AA00FF&")
        self.assertEqual(_hex_to_ass_color("#0f8"), "&H0088FF00&")
        self.assertEqual(_hex_to_ass_color("not-a-color"), "&H00FFFFFF&")

    def test_multi_speaker_color_coded_ass_subtitles(self):
        with tempfile.TemporaryDirectory() as tmp:
            ass_path = Path(tmp) / "speakers.ass"
            segments = [
                {"start": 0.2, "end": 1.2, "text": "Hold A site!", "speaker_id": "speaker_1"},
                {"start": 1.3, "end": 2.4, "text": "On my way clutch!", "speaker_id": "speaker_2"},
                {"start": 2.5, "end": 3.2, "text": "Nice shot", "speaker_id": "speaker_3"},
            ]
            ok = _write_ass_subtitles(
                segments=segments,
                clip_start_ms=0,
                clip_end_ms=3500,
                style="bold",
                ass_path=ass_path,
            )
            self.assertTrue(ok)
            content = ass_path.read_text(encoding="utf-8")
            self.assertIn(r"{\c&H00EED322&}Hold A site!", content)
            self.assertIn(r"{\c&H0015CCFA&}On my way clutch!", content)
            self.assertIn(r"{\c&H0080DE4A&}Nice shot", content)

            # Custom speaker_profiles override + hormozi word chunking
            ass_custom = Path(tmp) / "speakers_custom.ass"
            ok_custom = _write_ass_subtitles(
                segments=[{"start": 0.1, "end": 1.6, "text": "one two three", "speaker_id": "speaker_2"}],
                clip_start_ms=0,
                clip_end_ms=2000,
                style="hormozi",
                ass_path=ass_custom,
                speaker_profiles=[{"speaker_id": "speaker_2", "name": "Duo", "color": "#ff3366"}],
            )
            self.assertTrue(ok_custom)
            custom_text = ass_custom.read_text(encoding="utf-8")
            self.assertIn(r"{\c&H006633FF&}ONE", custom_text)
            self.assertIn(r"{\c&H006633FF&}THREE", custom_text)


class StudioV351RealFFmpegTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp_path = Path(cls._tmp.name)
        cls.video_a = _make_synthetic_video(
            cls.tmp_path / "studio_a.mp4", duration_s=3.2, width=640, height=360, freq_hz=440
        )
        cls.video_b = _make_synthetic_video(
            cls.tmp_path / "studio_b.mp4", duration_s=3.0, width=640, height=360, freq_hz=660
        )
        cls.beat_wav = _make_rhythmic_beat_wav(cls.tmp_path / "beats_120.wav", duration_s=6.0, bpm=120.0)
        cls.sticker_png = _make_sticker_png(cls.tmp_path / "sticker.png", size=128)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_render_positioned_overlays_fx_and_paired_sfx(self):
        out_fade = self.tmp_path / "overlay_fade_explosion_sfx.mp4"
        res_fade = render_clip_with_edits(
            video_path=str(self.video_a),
            start_ms=0,
            end_ms=2600,
            output_path=str(out_fade),
            burn_captions=True,
            caption_style="bold",
            caption_segments=[
                {"start": 0.2, "end": 1.2, "text": "Watch this", "speaker_id": "speaker_1"},
                {"start": 1.3, "end": 2.4, "text": "BOOM!", "speaker_id": "speaker_2"},
            ],
            speaker_profiles=[
                {"speaker_id": "speaker_1", "name": "Me", "color": "#22d3ee"},
                {"speaker_id": "speaker_2", "name": "Mate", "color": "#facc15"},
            ],
            overlays=[
                {
                    "type": "sticker",
                    "path": str(self.sticker_png),
                    "x": 0.25,
                    "y": 0.70,
                    "scale": 0.25,
                    "start_s": 0.3,
                    "duration_s": 1.6,
                    "effect": "fade_out",
                    "paired_sfx": "explosion",
                }
            ],
        )
        self.assertTrue(out_fade.exists())
        self.assertGreater(out_fade.stat().st_size, 10_000)
        self.assertEqual(res_fade["format"], "mp4")
        w, h, frames = _read_video_info(out_fade)
        self.assertEqual((w, h), (640, 360))
        self.assertGreater(frames, 40)
        self.assertGreaterEqual(len(probe_audio_streams(str(out_fade))), 1)

        # Test shake, spin, pop_in, and explosion visual FX + paired_sfx
        out_fx = self.tmp_path / "overlay_shake_explosion.mp4"
        res_fx = render_clip_with_edits(
            video_path=str(self.video_a),
            start_ms=0,
            end_ms=2500,
            output_path=str(out_fx),
            overlays=[
                {
                    "type": "sticker",
                    "path": str(self.sticker_png),
                    "x": 0.75,
                    "y": 0.30,
                    "scale": 0.20,
                    "start_s": 0.2,
                    "duration_s": 1.4,
                    "effect": "shake",
                    "paired_sfx": "mlg_hitmarker",
                },
                {
                    "type": "sticker",
                    "path": str(self.sticker_png),
                    "x": 0.50,
                    "y": 0.50,
                    "scale": 0.22,
                    "start_s": 0.8,
                    "duration_s": 1.2,
                    "effect": "explosion",
                    "paired_sfx": "vine_boom",
                },
                {
                    "type": "meme_text",
                    "text": "CLUTCH",
                    "x": 0.50,
                    "y": 0.20,
                    "scale": 0.30,
                    "start_s": 0.5,
                    "duration_s": 1.5,
                    "effect": "spin",
                },
            ],
        )
        self.assertTrue(out_fx.exists())
        self.assertGreater(out_fx.stat().st_size, 10_000)
        self.assertEqual(res_fx["output_path"], str(out_fx))
        _, _, fx_frames = _read_video_info(out_fx)
        self.assertGreater(fx_frames, 40)

    def test_generate_viral_thumbnails_offline(self):
        thumb_dir = self.tmp_path / "viral_thumbs"
        res = generate_viral_thumbnails(
            video_path=str(self.video_a),
            start_ms=200,
            end_ms=2800,
            output_dir=str(thumb_dir),
            hook_text=None,
            game_label="Valorant",
            ollama_url=None,
            clip_title="Insane 1v5 Ace Clutch",
            transcript="No way I just hit that flick!",
        )
        self.assertTrue(res["hook_text"])
        self.assertEqual(res["hook_text"], res["hook_text"].upper())
        self.assertLessEqual(len(res["hook_text"].split()), 4)
        self.assertEqual(len(res["variants"]), 3)

        styles = [v["style"] for v in res["variants"]]
        self.assertEqual(styles, ["impact_bold", "neon_clutch", "clean_creator"])

        imgs = []
        for var in res["variants"]:
            p = Path(var["path"])
            self.assertTrue(p.exists(), f"Missing thumbnail {p}")
            self.assertGreater(p.stat().st_size, 10_000)
            self.assertEqual(p.read_bytes()[:2], b"\xff\xd8")
            self.assertGreaterEqual(var["peak_ms"], 200)
            self.assertLessEqual(var["peak_ms"], 2800)
            img = cv2.imread(str(p))
            self.assertIsNotNone(img)
            self.assertEqual(img.shape, (720, 1280, 3))
            imgs.append(img)

        # Confirm all 3 stylized variants are visually distinct
        self.assertGreater(float(np.mean(cv2.absdiff(imgs[0], imgs[1]))), 5.0)
        self.assertGreater(float(np.mean(cv2.absdiff(imgs[1], imgs[2]))), 5.0)
        self.assertGreater(float(np.mean(cv2.absdiff(imgs[0], imgs[2]))), 5.0)

    def test_detect_music_beats_and_beat_synced_speed_ramp_compilation(self):
        beats = detect_music_beats(str(self.beat_wav))
        self.assertGreater(beats["bpm"], 60.0)
        self.assertLess(beats["bpm"], 200.0)
        self.assertGreaterEqual(len(beats["beat_timestamps"]), 4)
        self.assertGreaterEqual(len(beats["drop_timestamps"]), 1)

        # Also test pure-numpy fallback directly
        np_beats = _detect_beats_numpy_fallback(self.beat_wav)
        self.assertGreater(np_beats["bpm"], 60.0)
        self.assertGreaterEqual(len(np_beats["beat_timestamps"]), 4)

        # Test direct speed ramp helper
        ramped_single = self.tmp_path / "ramped_single.mp4"
        _apply_speed_ramp(str(self.video_a), impact_ms=1400, out_path=str(ramped_single))
        self.assertTrue(ramped_single.exists())
        self.assertGreater(ramped_single.stat().st_size, 5_000)

        # Full beat-synced + speed-ramped montage compilation
        out_montage = self.tmp_path / "beat_sync_montage.mp4"
        res = build_themed_compilation(
            clip_paths=[str(self.video_a), str(self.video_b)],
            output_path=str(out_montage),
            transition="fade",
            transition_duration=0.35,
            normalize_lufs=True,
            music_path=str(self.beat_wav),
            beat_sync=True,
            speed_ramp=True,
            clip_impacts_ms=[1200, 1400],
        )
        self.assertTrue(out_montage.exists())
        self.assertGreater(out_montage.stat().st_size, 20_000)
        self.assertEqual(res["output_path"], str(out_montage))
        self.assertEqual(res["clips_used"], 2)
        self.assertTrue(res["beat_synced"])
        self.assertTrue(res["speed_ramped"])
        self.assertGreater(res["bpm"], 60.0)
        self.assertGreater(res["duration_ms"], 2000)

        w, h, frames = _read_video_info(out_montage)
        self.assertEqual((w, h), (1280, 720))
        self.assertGreater(frames, 60)
        self.assertGreaterEqual(len(probe_audio_streams(str(out_montage))), 1)

    def test_api_v351_models_endpoints_and_build_hidden_imports(self):
        import api
        import build as sidecar_build

        # Verify v3.5.1 fields on DetectRequest, ProcessRequest, CompileRequest
        dreq = api.DetectRequest(
            video_path=str(self.video_a),
            speaker_profiles=[{"speaker_id": "speaker_1", "name": "Host", "color": "#22d3ee"}],
        )
        self.assertEqual(len(dreq.speaker_profiles), 1)

        preq = api.ProcessRequest(
            video_path=str(self.video_a),
            start_ms=0,
            end_ms=2000,
            speaker_profiles=[{"speaker_id": "speaker_1", "name": "Host", "color": "#22d3ee"}],
        )
        self.assertEqual(preq.speaker_profiles[0]["speaker_id"], "speaker_1")

        creq = api.CompileRequest(
            clip_paths=[str(self.video_a), str(self.video_b)],
            output_path=str(self.tmp_path / "api_beat.mp4"),
            music_path=str(self.beat_wav),
            beat_sync=True,
            speed_ramp=True,
            clip_impacts_ms=[1000, 1200],
        )
        self.assertTrue(creq.beat_sync)
        self.assertTrue(creq.speed_ramp)

        # Verify POST /thumbnail/viral route handler directly
        api_thumb_dir = self.tmp_path / "api_viral_thumbs"
        vres = asyncio.run(
            api.viral_thumbnail_endpoint(
                api.ViralThumbnailRequest(
                    video_path=str(self.video_a),
                    start_ms=0,
                    end_ms=2500,
                    output_dir=str(api_thumb_dir),
                    hook_text="INSANE CLUTCH",
                    game_label="CS2",
                )
            )
        )
        self.assertEqual(vres["hook_text"], "INSANE CLUTCH")
        self.assertEqual(len(vres["variants"]), 3)
        for v in vres["variants"]:
            self.assertTrue(Path(v["path"]).exists())

        # Verify build.py includes new hidden imports
        build_src = Path(sidecar_build.__file__).read_text(encoding="utf-8")
        self.assertIn('"detection.diarization"', build_src)
        self.assertIn('"processing.thumbnail"', build_src)


if __name__ == "__main__":
    unittest.main()
