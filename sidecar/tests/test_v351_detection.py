from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from detection import clustering, composite, llm_scorer


class DynamicBoundariesAndChainingTests(unittest.TestCase):
    def test_dynamic_clip_length_over_35s_preserved_and_extended_context_attached(self):
        # Continuous cluster spanning 48 seconds (10s -> 58s) with <= 10s gaps between signals
        raw_candidates = [
            {"timestamp_ms": 10_000, "signal": "audio", "type": "audio_peak", "label": "Peak (-6.0 dB)", "confidence": 0.80},
            {"timestamp_ms": 20_000, "signal": "whisper", "type": "reaction", "label": "holy", "confidence": 0.78, "strong_reaction": True},
            {"timestamp_ms": 30_000, "signal": "scene", "type": "scene_change", "label": "Cut", "confidence": 0.70},
            {"timestamp_ms": 40_000, "signal": "audio", "type": "audio_peak", "label": "Peak (-4.0 dB)", "confidence": 0.88},
            {"timestamp_ms": 50_000, "signal": "whisper", "type": "reaction", "label": "clutch", "confidence": 0.85, "strong_reaction": True},
            {"timestamp_ms": 58_000, "signal": "audio", "type": "audio_peak", "label": "Peak (-3.5 dB)", "confidence": 0.90},
        ]
        transcript_segments = [
            {"start": 1.0, "end": 3.0, "text": "Setting up the flank right now.", "speaker_id": "speaker_1"},
            {"start": 12.0, "end": 18.0, "text": "Watch this play I am going in!", "speaker_id": "speaker_1"},
            {"start": 48.0, "end": 55.0, "text": "No way we actually clutched that round!", "speaker_id": "speaker_2"},
            {"start": 70.0, "end": 74.0, "text": "Clip that right now bro!", "speaker_id": "speaker_2"},
        ]

        clips = clustering.cluster_candidates(
            raw_candidates,
            transcript_segments=transcript_segments,
            duration_ms=120_000,
            video_path=None,
        )

        self.assertEqual(len(clips), 1)
        clip = clips[0]
        # Must NOT be chopped to 35s
        self.assertGreater(clip["duration_ms"], 45_000)
        self.assertLessEqual(clip["duration_ms"], 75_000)
        # Extended surrounding transcript should mark BEFORE, IN CLIP, AFTER
        ext = clip.get("extended_transcript") or ""
        self.assertIn("[BEFORE]", ext)
        self.assertIn("[IN CLIP]", ext)
        self.assertIn("[AFTER]", ext)
        self.assertIn("Setting up the flank", ext)
        self.assertIn("Clip that right now", ext)

    def test_llm_recommended_boundaries_adjust_clip_and_reextract_transcript(self):
        all_segments = [
            {"start": 15.0, "end": 19.0, "text": "Hold on wait for my flash."},
            {"start": 21.0, "end": 26.0, "text": "Going in now, got one!"},
            {"start": 32.0, "end": 38.0, "text": "And that is the ace, let's go!"},
            {"start": 60.0, "end": 64.0, "text": "Unrelated later round."},
        ]
        clip = {
            "timestamp_ms": 24_000,
            "start_time_ms": 20_000,
            "end_time_ms": 30_000,
            "duration_ms": 10_000,
            "title": "Initial clip",
            "mood_scores": {"skill": 70, "funny": 55, "montage": 65, "viral": 68},
            "composite_score": 70.0,
            "format_recommendation": "compilation",
            "transcript": "Going in now, got one!",
            "transcript_segments": [{"start": 21.0, "end": 26.0, "text": "Going in now, got one!"}],
            "extended_transcript": clustering._extract_extended_transcript_context(all_segments, 20_000, 30_000),
        }

        spec = llm_scorer._format_clip_spec(clip)
        self.assertIn("Extended surrounding transcript", spec)
        self.assertIn("[BEFORE]", spec)
        self.assertIn("[AFTER]", spec)

        llm_response = {
            "title": "Flash Entry Into Clean Ace",
            "skill": 88,
            "funny": 60,
            "montage": 84,
            "viral": 85,
            "format_recommendation": "standalone",
            "collection_theme": "Clutch Plays",
            "recommended_start_s": 14.5,
            "recommended_end_s": 39.0,
            "chain_with_next": True,
            "impact_offset_s": 18.0,
            "montage_role": "beat_drop",
            "what_happened": "Player flashes in and finishes an ace.",
            "why_scored": "Full setup and payoff.",
        }

        llm_scorer._apply_llm_result_to_clip(
            clip,
            llm_response,
            model_name="qwen3:8b",
            skill_name="Default Gaming",
            sent_prompt="prompt",
            raw_output=json.dumps(llm_response),
            all_transcript_segments=all_segments,
        )

        self.assertEqual(clip["start_time_ms"], 14_500)
        self.assertEqual(clip["end_time_ms"], 39_000)
        self.assertEqual(clip["duration_ms"], 24_500)
        self.assertTrue(clip["chain_with_next"])
        self.assertIn("Hold on wait for my flash.", clip["transcript"])
        self.assertIn("And that is the ace", clip["transcript"])
        self.assertNotIn("Unrelated later round", clip["transcript"])
        self.assertEqual(clip["impact_offset_ms"], 18_000)

    def test_llm_invalid_boundaries_are_ignored(self):
        clip = {
            "timestamp_ms": 50_000,
            "start_time_ms": 45_000,
            "end_time_ms": 60_000,
            "duration_ms": 15_000,
            "mood_scores": {"skill": 60, "funny": 60, "montage": 60, "viral": 60},
            "composite_score": 60.0,
        }
        # Out-of-bounds end (more than +25s past 60s) and too-short duration (<6s)
        llm_scorer._apply_llm_result_to_clip(
            clip,
            {
                "skill": 70, "funny": 60, "montage": 65, "viral": 65,
                "recommended_start_s": 45.0,
                "recommended_end_s": 150.0,
            },
            "qwen3:8b", None, "", "{}",
        )
        self.assertEqual(clip["start_time_ms"], 45_000)
        self.assertEqual(clip["end_time_ms"], 60_000)

        llm_scorer._apply_llm_result_to_clip(
            clip,
            {
                "skill": 70, "funny": 60, "montage": 65, "viral": 65,
                "recommended_start_s": 48.0,
                "recommended_end_s": 51.0,
            },
            "qwen3:8b", None, "", "{}",
        )
        self.assertEqual(clip["start_time_ms"], 45_000)
        self.assertEqual(clip["end_time_ms"], 60_000)

    def test_chain_adjacent_clips_merges_nearby_and_flagged_without_merging_distant_or_skip(self):
        all_segments = [
            {"start": 10.0, "end": 18.0, "text": "First half of the teamfight!"},
            {"start": 22.0, "end": 28.0, "text": "Bridge callout in the gap."},
            {"start": 30.0, "end": 42.0, "text": "Second half triple kill!"},
            {"start": 59.0, "end": 70.0, "text": "Continuing story after 17s gap!"},
            {"start": 180.0, "end": 195.0, "text": "Much later unrelated fight."},
        ]
        clips = [
            {
                "timestamp_ms": 15_000,
                "start_time_ms": 10_000,
                "end_time_ms": 22_000,
                "duration_ms": 12_000,
                "title": "Opening Pick",
                "composite_score": 74.0,
                "confidence": 0.80,
                "mood_scores": {"skill": 74, "funny": 50, "montage": 70, "viral": 68},
                "format_recommendation": "compilation",
                "signal": "audio+whisper",
                "signals": [{"signal_type": "audio_peak", "timestamp_ms": 15_000, "signal_data": "-5 dB", "signal_value": 0.8}],
                "telemetry_events": [{"timestamp_ms": 15_000, "event_type": "kill", "label": "Kill"}],
            },
            {
                # Gap = 30s - 22s = 8s (<= 12s) -> chains with clip 1
                "timestamp_ms": 36_000,
                "start_time_ms": 30_000,
                "end_time_ms": 42_000,
                "duration_ms": 12_000,
                "title": "Insane Triple Kill Clean-Up",
                "composite_score": 89.0,
                "confidence": 0.92,
                "mood_scores": {"skill": 89, "funny": 65, "montage": 86, "viral": 84},
                "format_recommendation": "standalone",
                "chain_with_next": True,
                "signal": "telemetry+whisper",
                "signals": [{"signal_type": "multi_kill", "timestamp_ms": 36_000, "signal_data": "Triple Kill", "signal_value": 0.95}],
                "telemetry_events": [{"timestamp_ms": 36_000, "event_type": "multi_kill", "label": "Triple Kill"}],
            },
            {
                # Gap = 59s - 42s = 17s (> 12s, but <= 20s and prev chain_with_next=True) -> chains too!
                "timestamp_ms": 64_000,
                "start_time_ms": 59_000,
                "end_time_ms": 72_000,
                "duration_ms": 13_000,
                "title": "Post-Fight Banter",
                "composite_score": 76.0,
                "confidence": 0.82,
                "mood_scores": {"skill": 60, "funny": 76, "montage": 55, "viral": 72},
                "format_recommendation": "compilation",
                "signal": "whisper",
                "signals": [{"signal_type": "reaction", "timestamp_ms": 64_000, "signal_data": "lmao", "signal_value": 0.75}],
                "telemetry_events": [],
            },
            {
                # Distant clip: gap = 180s - 72s = 108s -> MUST NOT merge
                "timestamp_ms": 185_000,
                "start_time_ms": 180_000,
                "end_time_ms": 196_000,
                "duration_ms": 16_000,
                "title": "Late Game Baron Steal",
                "composite_score": 82.0,
                "confidence": 0.85,
                "mood_scores": {"skill": 82, "funny": 45, "montage": 78, "viral": 75},
                "format_recommendation": "standalone",
                "signal": "audio",
                "signals": [],
                "telemetry_events": [],
            },
            {
                # Adjacent skip clip -> MUST NOT be merged into non-skip
                "timestamp_ms": 76_000,
                "start_time_ms": 73_000,
                "end_time_ms": 82_000,
                "duration_ms": 9_000,
                "title": "Loading Screen",
                "composite_score": 25.0,
                "confidence": 0.40,
                "mood_scores": {"skill": 25, "funny": 20, "montage": 22, "viral": 20},
                "format_recommendation": "skip",
                "signal": "scene",
                "signals": [],
                "telemetry_events": [],
            },
        ]

        result = clustering.chain_adjacent_clips(
            clips,
            transcript_segments=all_segments,
            duration_ms=240_000,
        )

        # Expect 3 clips: 1 chained (10s..72s), 1 distant (180s..196s), 1 untouched skip (73s..82s)
        self.assertEqual(len(result), 3)
        chained = result[0]
        self.assertEqual(chained["start_time_ms"], 10_000)
        self.assertEqual(chained["end_time_ms"], 72_000)
        self.assertEqual(chained["duration_ms"], 62_000)
        self.assertEqual(chained["title"], "Insane Triple Kill Clean-Up")
        self.assertEqual(chained["mood_scores"]["skill"], 89)
        self.assertEqual(chained["mood_scores"]["funny"], 76)
        self.assertEqual(len(chained["signals"]), 3)
        self.assertEqual(len(chained["telemetry_events"]), 2)
        self.assertIn("First half of the teamfight!", chained["transcript"])
        self.assertIn("Bridge callout in the gap.", chained["transcript"])
        self.assertIn("Continuing story after 17s gap!", chained["transcript"])

        skip_clips = [c for c in result if c.get("format_recommendation") == "skip"]
        self.assertEqual(len(skip_clips), 1)
        self.assertEqual(skip_clips[0]["start_time_ms"], 73_000)


class AntiLoadingScreenAndSpeechTests(unittest.TestCase):
    def test_has_meaningful_speech_rejects_hallucinations_and_accepts_real_comms(self):
        self.assertFalse(clustering.has_meaningful_speech(""))
        self.assertFalse(clustering.has_meaningful_speech("   "))
        self.assertFalse(clustering.has_meaningful_speech("Thank you."))
        self.assertFalse(clustering.has_meaningful_speech("Thanks for watching!"))
        self.assertFalse(clustering.has_meaningful_speech("Thank you. Bye."))
        self.assertFalse(clustering.has_meaningful_speech("[music]"))
        self.assertFalse(clustering.has_meaningful_speech("[Music] (applause) uh um okay yeah"))
        self.assertFalse(clustering.has_meaningful_speech("Please subscribe!"))

        self.assertTrue(clustering.has_meaningful_speech("Wait did you just hit that shot?"))
        self.assertTrue(clustering.has_meaningful_speech("Double kill!"))
        self.assertTrue(clustering.has_meaningful_speech("No way!"))
        self.assertTrue(clustering.has_meaningful_speech("He is one shot behind the rock push him"))

    def test_loading_screen_heuristic_caps_score_and_recommends_skip(self):
        cluster = [
            {"timestamp_ms": 10_000, "signal": "scene", "type": "scene_change", "label": "Cut", "confidence": 0.90},
            {"timestamp_ms": 11_000, "signal": "audio", "type": "audio_peak", "label": "Peak (-8 dB)", "confidence": 0.80},
        ]
        scoring = clustering._compute_baseline_scores(
            cluster,
            transcript="Thank you.",
            motion_score=0.12,
            static_ratio=0.85,
        )
        self.assertEqual(scoring["format_recommendation"], "skip")
        self.assertEqual(scoring["collection_theme"], "Loading / Menu")
        self.assertLessEqual(scoring["composite_score"], 32.0)
        for mood_val in scoring["mood_scores"].values():
            self.assertLessEqual(mood_val, 32)

        summary = clustering._describe_signal_summary(cluster, 0.12, static_ratio=0.85)
        self.assertIn("WARNING: 85% static/loading frames detected", summary)

    def test_compute_clip_visual_metrics_resists_single_lobby_transition_cut(self):
        # Build a tiny 2-second synthetic video: 2 black frames (lobby) then 18 solid grey frames (loading screen)
        with tempfile.TemporaryDirectory() as tmp:
            vid_path = Path(tmp) / "loading_cut.avi"
            fourcc = cv2.VideoWriter_fourcc(*"MJPG")
            writer = cv2.VideoWriter(str(vid_path), fourcc, 10.0, (160, 90))
            self.assertTrue(writer.isOpened())
            try:
                black = np.zeros((90, 160, 3), dtype=np.uint8)
                grey = np.full((90, 160, 3), 140, dtype=np.uint8)
                for _ in range(2):
                    writer.write(black)
                for _ in range(18):
                    writer.write(grey)
            finally:
                writer.release()

            motion_score, static_ratio = clustering.compute_clip_visual_metrics(str(vid_path), 0, 1900)
            self.assertLess(motion_score, 0.25)
            self.assertGreaterEqual(static_ratio, 0.70)
            # Backwards-compatible wrapper returns the same motion_score
            self.assertEqual(
                clustering.compute_clip_motion_score(str(vid_path), 0, 1900),
                motion_score,
            )

    def test_llm_skip_overrides_inflated_baseline_score(self):
        clip = {
            "timestamp_ms": 15_000,
            "start_time_ms": 10_000,
            "end_time_ms": 25_000,
            "duration_ms": 15_000,
            "title": "Loud Music Transition",
            "mood_scores": {"skill": 86, "funny": 80, "montage": 88, "viral": 84},
            "composite_score": 88.0,
            "format_recommendation": "standalone",
        }
        llm_scorer._apply_llm_result_to_clip(
            clip,
            {
                "title": "Loading Screen Music",
                "skill": 15,
                "funny": 10,
                "montage": 20,
                "viral": 12,
                "format_recommendation": "skip",
                "collection_theme": "Loading / Menu",
                "what_happened": "Static loading screen with background music.",
                "why_scored": "No gameplay or speech.",
            },
            model_name="qwen3:8b",
            skill_name="Default Gaming",
            sent_prompt="",
            raw_output="{}",
        )
        self.assertEqual(clip["format_recommendation"], "skip")
        self.assertLessEqual(clip["composite_score"], 38.0)
        for v in clip["mood_scores"].values():
            self.assertLessEqual(v, 38)

    def test_system_prompt_and_schema_include_v351_dynamic_and_loading_guidance(self):
        prompt = llm_scorer._build_system_prompt("Valorant", "")
        self.assertIn("Loading screens", prompt)
        self.assertIn("recommended_start_s", prompt)
        self.assertIn("recommended_end_s", prompt)
        self.assertIn("chain_with_next", prompt)
        self.assertIn('"recommended_start_s"', llm_scorer._CLIP_JSON_SCHEMA)
        self.assertIn('"recommended_end_s"', llm_scorer._CLIP_JSON_SCHEMA)
        self.assertIn('"chain_with_next"', llm_scorer._CLIP_JSON_SCHEMA)


class CompositeChainingAndSkipFilterTests(unittest.TestCase):
    def test_composite_chains_clips_filters_skips_and_passes_transcript_to_ollama(self):
        with tempfile.TemporaryDirectory() as tmp:
            vid = Path(tmp) / "dummy.mp4"
            vid.write_bytes(b"fake")

            transcript_segs = [
                {"start": 10.0, "end": 18.0, "text": "Part one of the clutch!", "speaker_id": "speaker_1"},
                {"start": 25.0, "end": 35.0, "text": "Part two finishes the ace!", "speaker_id": "speaker_2"},
            ]
            clustered = [
                {
                    "timestamp_ms": 14_000,
                    "start_time_ms": 10_000,
                    "end_time_ms": 20_000,
                    "duration_ms": 10_000,
                    "title": "Clutch Setup",
                    "composite_score": 78.0,
                    "confidence": 0.85,
                    "mood_scores": {"skill": 78, "funny": 55, "montage": 72, "viral": 70},
                    "format_recommendation": "standalone",
                    "signals": [],
                    "telemetry_events": [],
                    "transcript": "Part one of the clutch!",
                    "transcript_segments": [{"start": 10.0, "end": 18.0, "text": "Part one of the clutch!"}],
                },
                {
                    "timestamp_ms": 30_000,
                    "start_time_ms": 25_000,
                    "end_time_ms": 36_000,
                    "duration_ms": 11_000,
                    "title": "Ace Finish",
                    "composite_score": 88.0,
                    "confidence": 0.92,
                    "mood_scores": {"skill": 88, "funny": 60, "montage": 84, "viral": 82},
                    "format_recommendation": "standalone",
                    "signals": [],
                    "telemetry_events": [],
                    "transcript": "Part two finishes the ace!",
                    "transcript_segments": [{"start": 25.0, "end": 35.0, "text": "Part two finishes the ace!"}],
                },
                {
                    "timestamp_ms": 100_000,
                    "start_time_ms": 95_000,
                    "end_time_ms": 110_000,
                    "duration_ms": 15_000,
                    "title": "Loading Screen",
                    "composite_score": 24.0,
                    "confidence": 0.40,
                    "mood_scores": {"skill": 24, "funny": 20, "montage": 20, "viral": 20},
                    "format_recommendation": "skip",
                    "signals": [],
                    "telemetry_events": [],
                    "transcript": None,
                    "transcript_segments": [],
                },
            ]

            captured_kwargs: dict = {}

            def _fake_score(clips, *args, **kwargs):
                captured_kwargs.update(kwargs)
                return clips, True

            with (
                patch("detection.composite._probe_duration_s", return_value=150.0),
                patch("detection.clustering.cluster_candidates", return_value=clustered),
                patch("detection.llm_scorer.score_clips_with_ollama", side_effect=_fake_score),
                patch("detection.checkpoints.load_checkpoint", return_value={
                    "duration_ms": 150_000,
                    "completed_stages": ["audio", "scene", "whisper"],
                    "has_audio": True,
                    "audio_all_muted": False,
                    "audio_peaks": [{"timestamp_ms": 14_000, "signal": "audio", "confidence": 0.85}],
                    "scenes": [],
                    "transcript_segments": transcript_segs,
                    "whisper_words": [],
                }),
                patch("detection.checkpoints.save_checkpoint"),
                patch("detection.checkpoints.clear_checkpoint"),
                patch("detection.diarization.assign_speakers_to_segments", side_effect=lambda segs, **kw: segs),
            ):
                res = asyncio.run(
                    composite.run_detection(
                        str(vid),
                        signals=["audio", "scene", "whisper"],
                        ollama_url="http://localhost:11434",
                    )
                )

            self.assertEqual(captured_kwargs.get("transcript_segments"), transcript_segs)
            cands = res["candidates"]
            # Two adjacent standalone clips chained into 1, loading screen skip filtered out
            self.assertEqual(len(cands), 1)
            self.assertEqual(cands[0]["start_time_ms"], 10_000)
            self.assertEqual(cands[0]["end_time_ms"], 36_000)
            self.assertIn("impact_offset_ms", cands[0])
            speaker_ids = {s.get("speaker_id") for s in cands[0]["transcript_segments"]}
            self.assertEqual(speaker_ids, {"speaker_1", "speaker_2"})


if __name__ == "__main__":
    unittest.main()
