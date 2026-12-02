from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from fastapi.testclient import TestClient

import api as sidecar_api
from detection import checkpoints, composite, llm_scorer
from processing import clip as clip_proc, compilation


def _make_rhythmic_wav(path: Path, duration_s: float = 12.0, bpm: float = 120.0, sr: int = 22050) -> Path:
    """Synthesize a crisp rhythmic kick-drum WAV at `bpm` with periodic bass-drop bursts."""
    n_samples = int(duration_s * sr)
    t = np.arange(n_samples, dtype=np.float32) / float(sr)
    sig = np.zeros(n_samples, dtype=np.float32)

    beat_period = 60.0 / bpm
    beat_idx = 0
    beat_t = 0.25
    while beat_t < duration_s - 0.1:
        start = int(beat_t * sr)
        hit_len = min(int(0.14 * sr), n_samples - start)
        if hit_len > 0:
            ht = np.arange(hit_len, dtype=np.float32) / float(sr)
            env = np.exp(-ht * 24.0)
            amp = 0.95 if (beat_idx % 4 == 0) else 0.55
            # Low punch + crisp transient click for clear spectral flux
            kick = amp * env * (np.sin(2.0 * np.pi * (110.0 * np.exp(-ht * 8.0)) * ht) + 0.35 * np.sin(2.0 * np.pi * 1800.0 * ht) * np.exp(-ht * 60.0))
            sig[start : start + hit_len] += kick
        beat_t += beat_period
        beat_idx += 1

    # Mild background pad so RMS percentiles are well-behaved
    sig += 0.02 * np.sin(2.0 * np.pi * 220.0 * t)
    pcm = (np.clip(sig, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


class CleanAiEditTests(unittest.TestCase):
    def test_ai_edit_prerender_is_captions_only_without_meme_text_or_sfx(self):
        captured_kwargs: list[dict] = []

        def _fake_extract_preview(src, s_ms, e_ms, dst, cev=None):
            Path(dst).write_bytes(b"fake_h264_clip")
            return dst

        def _fake_render_edit(**kwargs):
            captured_kwargs.append(dict(kwargs))
            Path(kwargs["output_path"]).write_bytes(b"fake_ai_edit")
            return {"output_path": kwargs["output_path"], "duration_ms": 10000}

        fake_clip = {
            "id": "clip-clean-1",
            "start_time_ms": 2000,
            "end_time_ms": 14000,
            "timestamp_ms": 8000,
            "duration_ms": 12000,
            "composite_score": 84.0,
            "mood_scores": {"skill": 84, "funny": 60, "montage": 75, "viral": 80},
            "transcript": "Let's go, insane clutch!",
            "transcript_segments": [
                {"start": 2.5, "end": 5.0, "text": "Let's go, insane clutch!", "speaker_id": "speaker_1"}
            ],
            "edit_plan": {
                "captions_on": True,
                "caption_style": "hormozi",
                "transition": "glitch",
                "zoom_peak": True,
                "vertical_crop": False,
                "voice_mod": "deep",
                "meme_text": "CLUTCH",
                "meme_sticker_query": "mind blown",
                "sfx_cue": "vine_boom",
            },
        }

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            video_file = tmp_path / "match.mp4"
            video_file.write_bytes(b"stub_video")
            out_dir = tmp_path / "clips"
            ckpt_dir = tmp_path / "ckpt"

            # Pre-seed checkpoint right before rendering stage so test exercises only AI Edit pre-render
            ckpt_payload = {
                "completed_stages": ["audio", "scene", "whisper", "scored"],
                "duration_ms": 30000,
                "skill_name": "Default Gaming",
                "ollama_model": "qwen3:8b",
                "audio_peaks": [],
                "scenes": [],
                "motion_bursts": [],
                "transcript_segments": fake_clip["transcript_segments"],
                "scored_clips": [fake_clip],
                "used_llm": True,
            }
            speaker_profiles = [{"id": "speaker_1", "name": "You", "color": "#22d3ee"}]

            with (
                patch.object(composite, "_probe_duration_s", return_value=30.0),
                patch.object(checkpoints, "load_checkpoint", return_value=ckpt_payload),
                patch.object(checkpoints, "save_checkpoint"),
                patch.object(checkpoints, "clear_checkpoint"),
                patch.object(clip_proc, "extract_preview_clip_h264", side_effect=_fake_extract_preview),
                patch.object(clip_proc, "render_clip_with_edits", side_effect=_fake_render_edit),
            ):
                result = asyncio.run(
                    composite.run_detection(
                        video_path=str(video_file),
                        game_id="valorant",
                        clip_output_dir=str(out_dir),
                        checkpoint_dir=str(ckpt_dir),
                        auto_stickers_sfx=True,
                        speaker_profiles=speaker_profiles,
                        brand_preset={"watermark_text": "@PlayerOne", "caption_style": "karaoke"},
                    )
                )

            self.assertEqual(len(captured_kwargs), 1)
            kw = captured_kwargs[0]
            self.assertTrue(kw["burn_captions"])
            self.assertEqual(kw["caption_style"], "karaoke")
            self.assertEqual(kw["speaker_profiles"], speaker_profiles)
            self.assertEqual(kw["watermark_text"], "@PlayerOne")
            self.assertNotIn("meme_text", kw)
            self.assertNotIn("meme_text_start_s", kw)
            self.assertNotIn("overlays", kw)
            self.assertEqual(kw["voice_mod"], "none")
            self.assertIsNone(kw["zoom_peak_s"])
            self.assertTrue(result["candidates"][0]["edited_clip_path"].endswith("_ai_edit.mp4"))


class ReviewNoteAndViralFitTests(unittest.TestCase):
    def test_suggest_review_note_death_screen_reject_and_clutch_approve(self):
        death_clip = {
            "duration_ms": 14000,
            "transcript": "",
            "visual_state": {"is_death_screen": True, "gray_death_ratio": 0.82, "center_motion_score": 0.08},
            "prosody": {"excitement_score": 0.12, "laughter_prob": 0.02},
            "ocr_flags": {"is_death": True},
        }
        rej = llm_scorer.suggest_review_note(death_clip, verdict="reject", ollama_url=None)
        self.assertEqual(rej["verdict"], "reject")
        self.assertEqual(rej["source"], "deterministic")
        self.assertIn("death screen", rej["suggested_note"].lower())
        self.assertGreaterEqual(len(rej["suggested_chips"]), 3)
        self.assertLessEqual(len(rej["suggested_chips"]), 5)
        self.assertIn("Death screen", rej["suggested_chips"])

        clutch_clip = {
            "duration_ms": 18000,
            "transcript": "No way! Insane 1v3 clutch let's go!",
            "visual_state": {"is_death_screen": False, "center_motion_score": 0.72},
            "prosody": {"excitement_score": 0.88, "laughter_prob": 0.25},
            "ocr_flags": {"kill_feed": True},
        }
        app = llm_scorer.suggest_review_note(clutch_clip, verdict="approve", ollama_url=None)
        self.assertEqual(app["verdict"], "approve")
        self.assertEqual(app["source"], "deterministic")
        self.assertIn("excitement", app["suggested_note"].lower())
        self.assertGreaterEqual(len(app["suggested_chips"]), 3)
        self.assertLessEqual(len(app["suggested_chips"]), 5)
        self.assertIn("High hype reaction", app["suggested_chips"])
        self.assertIn("Verified HUD kill", app["suggested_chips"])

    def test_suggest_review_note_ollama_refinement(self):
        clip = {
            "duration_ms": 16000,
            "transcript": "Wait for the flick headshot!",
            "prosody": {"excitement_score": 0.75},
        }
        fake_resp = json.dumps({
            "message": {"content": json.dumps({"suggested_note": "Crisp flick headshot with hyped comms — approve for shorts."})}
        }).encode("utf-8")

        captured_req: dict = {}

        def _fake_urlopen(req, timeout_s=12, cancel_event=None):
            captured_req["timeout_s"] = timeout_s
            captured_req["payload"] = json.loads(req.data.decode("utf-8"))
            return fake_resp

        with (
            patch.object(llm_scorer, "_check_ollama_model", return_value="qwen3:8b"),
            patch.object(llm_scorer, "_urlopen_cancellable", side_effect=_fake_urlopen),
        ):
            res = llm_scorer.suggest_review_note(clip, verdict="approve", ollama_url="http://localhost:11434")

        self.assertEqual(res["source"], "ollama")
        self.assertIn("flick headshot", res["suggested_note"].lower())
        self.assertEqual(captured_req["timeout_s"], 12)
        self.assertEqual(captured_req["payload"]["options"]["num_ctx"], 2048)
        self.assertFalse(captured_req["payload"]["think"])
        self.assertEqual(captured_req["payload"]["format"], "json")

    def test_compute_viral_fit_score_ideal_vs_long_vs_death_and_wiring(self):
        benchmark = {
            "source": "tiktok_pulse_v1",
            "median_duration_s": 18.0,
            "top_hooks": ["Wait for the 1v3 clutch", "Baron steal"],
            "trending_topics": ["pentakill", "clutch"],
            "montage_cut_len_s": 3.5,
        }
        ideal_clip = {
            "duration_ms": 18000,
            "composite_score": 78.0,
            "title": "Insane 1v3 clutch play",
            "transcript": "Wait for the clutch!",
            "prosody": {"excitement_score": 0.82},
            "visual_state": {"is_death_screen": False},
            "ocr_flags": {"kill_feed": True},
        }
        long_clip = {
            "duration_ms": 62000,
            "composite_score": 78.0,
            "title": "Long lane farm",
            "transcript": "Just farming wave after wave",
            "prosody": {"excitement_score": 0.15},
            "visual_state": {"is_death_screen": False},
        }
        death_clip = {
            "duration_ms": 18000,
            "composite_score": 78.0,
            "title": "Respawn timer",
            "transcript": "",
            "prosody": {"excitement_score": 0.25},
            "visual_state": {"is_death_screen": True},
        }

        fit_ideal = llm_scorer.compute_viral_fit_score(ideal_clip, benchmark)
        fit_long = llm_scorer.compute_viral_fit_score(long_clip, benchmark)
        fit_death = llm_scorer.compute_viral_fit_score(death_clip, benchmark)

        self.assertEqual(fit_ideal["duration_fit"], "ideal")
        self.assertEqual(fit_ideal["benchmark_source"], "tiktok_pulse_v1")
        self.assertGreater(fit_ideal["viral_fit_score"], fit_long["viral_fit_score"])
        self.assertEqual(fit_long["duration_fit"], "too_long")
        self.assertLessEqual(fit_death["viral_fit_score"], 42)
        self.assertTrue(len(fit_ideal["reasons"]) >= 1)

        # Verify wiring into _apply_llm_result_to_clip -> rationale_obj["viral_fit"]
        clip_copy = dict(ideal_clip)
        clip_copy["start_time_ms"] = 1000
        clip_copy["end_time_ms"] = 19000
        clip_copy["timestamp_ms"] = 10000
        llm_scorer._apply_llm_result_to_clip(
            clip_copy,
            {"title": "Insane 1v3 clutch", "skill": 86, "funny": 55, "montage": 80, "viral": 85, "format_recommendation": "standalone"},
            model_name="qwen3:8b",
            skill_name="Default",
            sent_prompt="p",
            raw_output="{}",
            viral_benchmark=benchmark,
        )
        rat = json.loads(clip_copy["rationale"])
        self.assertIn("viral_fit", rat)
        self.assertEqual(rat["viral_fit"]["duration_fit"], "ideal")
        self.assertEqual(rat["viral_fit"]["benchmark_source"], "tiktok_pulse_v1")


class MusicBeatAnalyzerAndApiTests(unittest.TestCase):
    def test_analyze_music_track_synthetic_rhythmic_wav(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = _make_rhythmic_wav(Path(tmp) / "beat_120bpm.wav", duration_s=12.0, bpm=120.0)
            info = compilation.analyze_music_track(str(wav_path))

            self.assertEqual(info["path"], str(wav_path))
            self.assertGreater(info["duration_s"], 10.0)
            self.assertGreaterEqual(info["bpm"], 55.0)
            self.assertLessEqual(info["bpm"], 240.0)
            self.assertGreater(info["beat_count"], 0)
            self.assertLessEqual(len(info["beat_times_s"]), 120)
            self.assertGreater(len(info["beat_times_s"]), 0)
            self.assertIsInstance(info["drop_times_s"], list)
            self.assertGreaterEqual(info["recommended_clip_count"], 1)
            self.assertGreater(info["recommended_cut_len_s"], 0.0)

        with self.assertRaises(FileNotFoundError):
            compilation.analyze_music_track("nonexistent_track_xyz.wav")

    def test_fastapi_endpoints_suggest_review_note_and_analyze_music(self):
        client = TestClient(sidecar_api.app)

        resp_note = client.post(
            "/clips/suggest-review-note",
            json={
                "clip": {
                    "duration_ms": 12000,
                    "visual_state": {"is_death_screen": True},
                    "transcript": "",
                },
                "verdict": "reject",
            },
        )
        self.assertEqual(resp_note.status_code, 200)
        note_body = resp_note.json()
        self.assertIn("suggested_note", note_body)
        self.assertIn("suggested_chips", note_body)
        self.assertIn("Death screen", note_body["suggested_chips"])

        with tempfile.TemporaryDirectory() as tmp:
            wav_path = _make_rhythmic_wav(Path(tmp) / "endpoint_track.wav", duration_s=10.0, bpm=120.0)
            resp_music = client.post("/audio/analyze-music", json={"music_path": str(wav_path)})
            self.assertEqual(resp_music.status_code, 200)
            music_body = resp_music.json()
            self.assertGreater(music_body["bpm"], 0)
            self.assertGreater(music_body["beat_count"], 0)
            self.assertGreaterEqual(music_body["recommended_clip_count"], 1)

        resp_missing = client.post("/audio/analyze-music", json={"music_path": "missing_audio_999.mp3"})
        self.assertEqual(resp_missing.status_code, 404)


if __name__ == "__main__":
    unittest.main()
