"""Unit and FFmpeg smoke tests for Trending Meme Pack, Procedural SFX, and Top-Down Auto-Meme Studio."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.error
import wave
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from processing.auto_meme import (
    auto_plan_clip_memes,
    render_auto_meme_clip,
    render_meme_sfx_track,
)
from processing.clip import _ffmpeg_bin, _run_ffmpeg_drained, probe_audio_streams
from processing.meme_pack import (
    TRENDING_MEME_TEMPLATES,
    TRENDING_SFX_PACK,
    get_meme_template,
    get_sfx_preset,
    get_trending_meme_catalog,
    synthesize_meme_sfx,
)

REQUIRED_TEMPLATE_IDS = {
    "vine_boom",
    "bruh_moment",
    "to_be_continued",
    "emotional_damage",
    "clutch_god",
    "skibidi_brainrot_zoom",
    "record_scratch",
    "sigma_freeze",
    "gta_wasted",
    "let_him_cook",
    "nah_id_win",
    "cinema_absolute",
}

REQUIRED_SFX_IDS = [
    "vine_boom",
    "riser_drop",
    "whoosh_cut",
    "airhorn_burst",
    "record_scratch",
    "hitmarker_click",
    "bruh_bass",
    "victory_chime",
]


def _make_synthetic_peak_mp4(
    dst: Path,
    duration_s: float = 4.2,
    peak_center_s: float = 2.4,
    width: int = 320,
    height: int = 180,
    fps: int = 30,
    with_audio: bool = True,
) -> Path:
    """Create a tiny playable H.264 MP4 with a deterministic audio reaction burst at peak_center_s."""
    tmp_wav = dst.with_suffix(".tmp_src.wav")
    try:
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
            sr = 16000
            n = int(round(duration_s * sr))
            t = np.linspace(0.0, duration_s, n, endpoint=False, dtype=np.float64)
            # Low ambient bed + sharp loud reaction burst centered at peak_center_s
            bed = 0.025 * np.sin(2.0 * np.pi * 220.0 * t)
            burst_env = np.exp(-0.5 * ((t - peak_center_s) / 0.11) ** 2)
            burst = 0.86 * (
                0.65 * np.sin(2.0 * np.pi * 440.0 * t)
                + 0.35 * np.sin(2.0 * np.pi * 880.0 * t)
            ) * burst_env
            audio = np.clip(bed + burst, -0.92, 0.92)
            pcm16 = np.round(audio * 32767.0).astype(np.int16)
            with wave.open(str(tmp_wav), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm16.tobytes())

            cmd.extend(["-i", str(tmp_wav), "-c:a", "aac", "-b:a", "128k"])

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
        if rc != 0 or not dst.is_file():
            raise RuntimeError(f"Failed to create synthetic MP4 {dst}: {err}")
        return dst
    finally:
        tmp_wav.unlink(missing_ok=True)


def _read_video_meta_and_frame(path: Path, frame_idx: int = 10) -> tuple[int, int, int, np.ndarray]:
    cap = cv2.VideoCapture(str(path))
    try:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
        ok, frame = cap.read()
        if not ok or frame is None:
            raise RuntimeError(f"Failed to decode frame {frame_idx} from {path}")
        return w, h, frames, frame
    finally:
        cap.release()


class TestTrendingMemePackAndProceduralSfx(unittest.TestCase):
    def test_trending_templates_and_sfx_catalog_schema(self):
        self.assertGreaterEqual(len(TRENDING_MEME_TEMPLATES), 12)
        tpl_ids = {t["id"] for t in TRENDING_MEME_TEMPLATES}
        self.assertTrue(
            REQUIRED_TEMPLATE_IDS.issubset(tpl_ids),
            f"Missing required template IDs: {REQUIRED_TEMPLATE_IDS - tpl_ids}",
        )

        sfx_ids = {s["id"] for s in TRENDING_SFX_PACK}
        self.assertEqual(sfx_ids, set(REQUIRED_SFX_IDS))

        for tpl in TRENDING_MEME_TEMPLATES:
            self.assertIn(tpl["default_timing"], {"peak", "start", "end"})
            self.assertTrue(str(tpl.get("caption_hook") or "").strip())
            self.assertTrue(str(tpl.get("overlay_text") or "").strip())
            self.assertIn(tpl["recommended_sfx"], sfx_ids)
            self.assertIsInstance(tpl.get("style"), dict)
            self.assertIsNotNone(get_meme_template(tpl["id"]))

        catalog = get_trending_meme_catalog()
        self.assertTrue(catalog["offline_ready"])
        self.assertGreaterEqual(len(catalog["templates"]), 12)
        self.assertEqual(len(catalog["sfx_pack"]), 8)
        self.assertGreaterEqual(len(catalog["trending_sounds"]), 1)
        self.assertEqual(catalog["sources"]["giphy"], "not_configured")

    def test_catalog_live_fetch_and_offline_timeout_fallback(self):
        class _FakeResp:
            def __init__(self, payload: dict):
                self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

            def read(self) -> bytes:
                return self._buf.read()

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        def _mock_urlopen_ok(req, timeout=4.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "api.giphy.com" in url:
                return _FakeResp({
                    "data": [
                        {
                            "id": "gif_clutch_1",
                            "title": "Streamer Shocked Reaction",
                            "images": {
                                "downsized_medium": {
                                    "url": "https://media.giphy.com/media/gif_clutch_1/giphy.gif",
                                    "width": "480",
                                    "height": "270",
                                }
                            },
                        }
                    ]
                })
            return _FakeResp({
                "data": [
                    {
                        "id": "tt_1",
                        "desc": "Phonk Boom Gaming Edit",
                        "music": {"id": "snd_99", "title": "Ultra Vine Boom Phonk", "authorName": "DJ Clutch"},
                        "stats": {"playCount": 420000},
                    }
                ]
            })

        with patch("urllib.request.urlopen", side_effect=_mock_urlopen_ok):
            live_cat = get_trending_meme_catalog(
                giphy_api_key="test_giphy_key",
                scrapebadger_api_key="test_sb_key",
            )
            self.assertEqual(live_cat["sources"]["giphy"], "live")
            self.assertEqual(live_cat["sources"]["scrapebadger"], "live")
            self.assertEqual(len(live_cat["live_gifs"]), 1)
            self.assertEqual(live_cat["live_gifs"][0]["id"], "gif_clutch_1")
            self.assertEqual(live_cat["trending_sounds"][0]["source"], "scrapebadger")

        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline timeout")):
            fb_cat = get_trending_meme_catalog(
                giphy_api_key="test_giphy_key",
                scrapebadger_api_key="test_sb_key",
            )
            self.assertTrue(fb_cat["offline_ready"])
            self.assertEqual(fb_cat["sources"]["giphy"], "offline_fallback")
            self.assertEqual(fb_cat["sources"]["scrapebadger"], "offline_fallback")
            self.assertEqual(fb_cat["live_gifs"], [])
            self.assertGreaterEqual(len(fb_cat["trending_sounds"]), 1)

    def test_synthesize_all_eight_meme_sfx_offline_zero_clipping(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_dir = Path(td)
            durations: dict[str, float] = {}

            for sfx_id in REQUIRED_SFX_IDS:
                with self.subTest(sfx_id=sfx_id):
                    out_wav = tmp_dir / f"{sfx_id}.wav"
                    meta = synthesize_meme_sfx(sfx_id, out_wav, sr=48000)

                    self.assertTrue(out_wav.is_file() and out_wav.stat().st_size > 1000)
                    self.assertEqual(meta["sfx_id"], sfx_id)
                    self.assertFalse(meta["fallback"])
                    self.assertEqual(meta["sample_rate"], 48000)
                    self.assertEqual(meta["channels"], 2)
                    self.assertLessEqual(meta["peak_amplitude"], 0.95)
                    self.assertGreater(meta["peak_amplitude"], 0.30)
                    self.assertGreater(meta["rms_amplitude"], 0.02)

                    with wave.open(str(out_wav), "rb") as wf:
                        self.assertEqual(wf.getframerate(), 48000)
                        self.assertEqual(wf.getnchannels(), 2)
                        self.assertEqual(wf.getsampwidth(), 2)
                        raw = wf.readframes(wf.getnframes())

                    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32).reshape(-1, 2) / 32767.0
                    disk_peak = float(np.max(np.abs(samples)))
                    disk_rms = float(np.sqrt(np.mean(samples * samples)))
                    self.assertLessEqual(disk_peak, 0.9505)
                    self.assertGreater(disk_rms, 0.02)
                    durations[sfx_id] = meta["duration_s"]

            # Verify acoustic diversity: hitmarker is crisp & short; riser_drop builds into impact
            self.assertLess(durations["hitmarker_click"], 0.25)
            self.assertGreater(durations["riser_drop"], 1.0)
            self.assertIsNotNone(get_sfx_preset("boom"))

            # Unknown SFX ID degrades gracefully offline without clipping
            fb_wav = tmp_dir / "fallback.wav"
            fb_meta = synthesize_meme_sfx("nonexistent_sfx_999", fb_wav, sr=48000)
            self.assertTrue(fb_meta["fallback"])
            self.assertLessEqual(fb_meta["peak_amplitude"], 0.95)

            # Dense overlapping cues in render_meme_sfx_track never exceed 0.95 peak
            dense_wav = tmp_dir / "dense_mix.wav"
            dense_meta = render_meme_sfx_track(
                duration_s=2.5,
                sfx_cues=[
                    {"sfx_id": sid, "timestamp_s": 0.5, "volume_db": 0.0}
                    for sid in REQUIRED_SFX_IDS
                ],
                out_wav_path=dense_wav,
            )
            self.assertEqual(dense_meta["cues_mixed"], 8)
            self.assertLessEqual(dense_meta["peak_amplitude"], 0.95)


class TestAutoMemePlannerAndRenderer(unittest.TestCase):
    def test_auto_plan_clip_memes_peak_detection_and_whop_footprint(self):
        with tempfile.TemporaryDirectory() as td:
            src_mp4 = _make_synthetic_peak_mp4(
                Path(td) / "reaction_clip.mp4",
                duration_s=4.5,
                peak_center_s=2.40,
            )

            plan = auto_plan_clip_memes(
                video_path=str(src_mp4),
                start_ms=0,
                end_ms=4500,
                mood="auto",
                game_id="valorant",
                transcript="NO WAY INSANE 1V5 CLUTCH LET'S GO!",
                preset="viral_meme",
                whop_mode=True,
            )

            # Exact peak reaction timestamp detection around 2.40s & 0-2.5s hook window
            self.assertAlmostEqual(plan["peak_s"], 2.40, delta=0.25)
            self.assertEqual(plan["hook_window"]["start_s"], 0.0)
            self.assertEqual(plan["hook_window"]["end_s"], 2.5)
            self.assertEqual(plan["mood"], "hype")
            self.assertTrue(plan["vertical_9x16"])
            self.assertIn("hormozi", plan["caption_style"])

            # Structured top-down timeline tracks
            self.assertIsNotNone(plan["hook_banner"])
            self.assertTrue(plan["hook_banner"]["enabled"])
            self.assertIn("VALORANT", plan["hook_banner"]["text"])
            self.assertGreaterEqual(len(plan["meme_overlays"]), 1)
            first_ov = plan["meme_overlays"][0]
            for key in ("position", "start_s", "end_s", "template_id", "text", "style"):
                self.assertIn(key, first_ov)
            self.assertLessEqual(first_ov["start_s"], plan["peak_s"])
            self.assertGreaterEqual(first_ov["end_s"], plan["peak_s"])

            self.assertGreaterEqual(len(plan["sfx_cues"]), 2)
            for cue in plan["sfx_cues"]:
                for key in ("sfx_id", "timestamp_s", "volume_db"):
                    self.assertIn(key, cue)
            self.assertTrue(
                any(abs(float(c["timestamp_s"]) - plan["peak_s"]) <= 0.15 for c in plan["sfx_cues"]),
                "Expected a peak impact SFX cue anchored at peak_s",
            )

            # Whop Content Rewards transformative footprint verification
            self.assertGreaterEqual(plan["whop_footprint_score"], 85.0)
            self.assertTrue(plan["whop_compliant"])
            self.assertTrue(plan["whop_breakdown"]["has_captions"])
            self.assertTrue(plan["whop_breakdown"]["has_meme_overlay"])
            self.assertTrue(plan["whop_breakdown"]["has_sfx_cues"])

            # Contrast against unedited raw preset when whop_mode=False
            raw_plan = auto_plan_clip_memes(
                video_path=str(src_mp4),
                preset="raw",
                whop_mode=False,
            )
            self.assertLess(raw_plan["whop_footprint_score"], 30.0)
            self.assertFalse(raw_plan["whop_compliant"])

    def test_render_auto_meme_clip_real_ffmpeg_16x9_and_9x16_smoke(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_dir = Path(td)
            src_mp4 = _make_synthetic_peak_mp4(
                tmp_dir / "tiny_src.mp4",
                duration_s=2.4,
                peak_center_s=1.2,
                width=320,
                height=180,
                fps=24,
            )

            plan = auto_plan_clip_memes(
                video_path=str(src_mp4),
                mood="fail",
                game_id="league",
                transcript="Bro really inted under tower emotional damage",
                preset="viral_meme",
                whop_mode=True,
            )
            captions = [
                {"start": 0.1, "end": 1.1, "text": "BRO REALLY THOUGHT"},
                {"start": 1.1, "end": 2.2, "text": "NAH, I'D WIN 100%!"},
            ]

            # 1. Horizontal 16:9 render with burned captions, drawtext badges, procedural SFX & -14 LUFS
            out_16x9 = tmp_dir / "rendered_16x9.mp4"
            res_16x9 = render_auto_meme_clip(
                video_path=str(src_mp4),
                output_path=str(out_16x9),
                plan=plan,
                burn_captions=True,
                caption_segments=captions,
                vertical_9x16=False,
                normalize_lufs=True,
            )
            self.assertTrue(out_16x9.is_file() and out_16x9.stat().st_size > 2000)
            self.assertEqual(res_16x9["format"], "mp4")
            self.assertFalse(res_16x9["vertical_9x16"])
            self.assertTrue(res_16x9["captions_burned"])
            self.assertGreaterEqual(res_16x9["sfx_cues_mixed"], 2)
            self.assertGreaterEqual(res_16x9["meme_overlays_applied"], 1)
            self.assertGreaterEqual(len(probe_audio_streams(str(out_16x9))), 1)

            w16, h16, frames16, frame_ren = _read_video_meta_and_frame(out_16x9, frame_idx=12)
            _, _, _, frame_src = _read_video_meta_and_frame(src_mp4, frame_idx=12)
            self.assertEqual((w16, h16), (320, 180))
            self.assertGreaterEqual(frames16, 40)
            # Confirm burned drawtext banner / captions / zoom altered rendered frames visibly
            mean_diff = float(np.abs(frame_ren.astype(np.int16) - frame_src.astype(np.int16)).mean())
            self.assertGreater(mean_diff, 1.5)

            # 2. Vertical 9:16 blur-bg Whop / TikTok render (also testing output_path=None + UI string style)
            ui_plan = dict(plan)
            ui_plan["hook_banner"] = {"text": "WAIT FOR THE PEAK...", "start_s": 0.1, "end_s": 1.2, "style": "hook_pill"}
            ui_plan["meme_overlays"] = [
                {
                    "template_id": "clutch_god",
                    "text": "CLUTCH GOD",
                    "position": "top",
                    "start_s": 0.9,
                    "end_s": 2.1,
                    "style": "impact_punch",
                }
            ]
            res_9x16 = render_auto_meme_clip(
                video_path=str(src_mp4),
                output_path=None,
                plan=ui_plan,
                burn_captions=True,
                caption_segments=captions,
                vertical_9x16=True,
                normalize_lufs=True,
            )
            out_9x16 = Path(res_9x16["output_path"])
            self.assertTrue(res_9x16["ok"])
            self.assertTrue(out_9x16.is_file() and out_9x16.stat().st_size > 4000)
            self.assertTrue(res_9x16["vertical_9x16"])
            w9, h9, frames9, _ = _read_video_meta_and_frame(out_9x16, frame_idx=12)
            self.assertEqual((w9, h9), (1080, 1920))
            self.assertGreaterEqual(frames9, 40)
            self.assertGreaterEqual(len(probe_audio_streams(str(out_9x16))), 1)


if __name__ == "__main__":
    unittest.main()
