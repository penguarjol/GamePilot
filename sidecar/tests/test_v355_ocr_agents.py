"""Tests for GamePilot v3.5.5: Zero-Bloat Local HUD OCR & 4-Agent Circular Skill Revision Loop."""
from __future__ import annotations

import asyncio
import inspect
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))


class LocalHudOcrTests(unittest.TestCase):
    def test_classify_hud_ocr_text_positive_and_negative(self):
        from detection.ocr import classify_hud_ocr_text

        pos = classify_hud_ocr_text("DOUBLE KILL!  HEADSHOT +100")
        self.assertTrue(pos["is_highlight_banner"])
        self.assertFalse(pos["is_non_gameplay"])
        self.assertIn("double kill", pos["positive_hits"])
        self.assertIn("headshot", pos["positive_hits"])

        neg = classify_hud_ocr_text("MATCHMAKING... Finding Match (In Queue)")
        self.assertTrue(neg["is_non_gameplay"])
        self.assertFalse(neg["is_highlight_banner"])
        self.assertIn("matchmaking", neg["negative_hits"])
        self.assertIn("in queue", neg["negative_hits"])

        mixed = classify_hud_ocr_text("PENTAKILL | Waiting for players")
        self.assertTrue(mixed["is_highlight_banner"])
        self.assertFalse(mixed["is_non_gameplay"])

        empty = classify_hud_ocr_text("   ")
        self.assertEqual(empty["text"], "")
        self.assertEqual(empty["positive_hits"], [])
        self.assertEqual(empty["negative_hits"], [])
        self.assertFalse(empty["is_non_gameplay"])
        self.assertFalse(empty["is_highlight_banner"])

    def test_extract_clip_hud_ocr_boosts_banners_and_skips_loading_screens(self):
        from detection.ocr import extract_clip_hud_ocr

        clips = [
            {
                "id": "c1",
                "start_time_ms": 10000,
                "end_time_ms": 22000,
                "timestamp_ms": 16000,
                "duration_ms": 12000,
                "signals": ["audio", "motion"],
                "transcript": "oh my god nice shot",
                "mood_scores": {"skill": 70, "funny": 40, "montage": 72, "viral": 68},
                "composite_score": 72.0,
                "format_recommendation": "standalone",
            },
            {
                "id": "c2",
                "start_time_ms": 30000,
                "end_time_ms": 42000,
                "timestamp_ms": 36000,
                "duration_ms": 12000,
                "signals": ["scene"],
                "transcript": "",
                "mood_scores": {"skill": 55, "funny": 50, "montage": 48, "viral": 52},
                "composite_score": 55.0,
                "format_recommendation": "compilation",
            },
            {
                "id": "c3",
                "start_time_ms": 50000,
                "end_time_ms": 62000,
                "timestamp_ms": 56000,
                "duration_ms": 12000,
                "signals": ["telemetry"],
                "telemetry_events": [{"event_type": "kill", "label": "Headshot"}],
                "transcript": "",
                "mood_scores": {"skill": 75, "funny": 30, "montage": 70, "viral": 65},
                "composite_score": 75.0,
                "format_recommendation": "standalone",
            },
        ]

        def _fake_extract(_video_path, frame_requests, out_dir, **_kwargs):
            return {tag: str(out_dir / f"{tag}.png") for _ts, tag in frame_requests}

        def _fake_ocr(png_paths, **_kwargs):
            res = {}
            for p in png_paths:
                if "clip_0_" in p:
                    res[p] = "TRIPLE KILL"
                elif "clip_1_" in p:
                    res[p] = "LOADING... MAIN MENU"
                elif "clip_2_" in p:
                    res[p] = "KILLCAM"
                else:
                    res[p] = ""
            return res

        with mock.patch("detection.ocr._extract_frames_to_png", side_effect=_fake_extract), \
             mock.patch("detection.ocr._run_local_ocr_batch", side_effect=_fake_ocr):
            out = extract_clip_hud_ocr("dummy.mp4", clips, max_clips=12)

        # c1 boosted by highlight banner
        self.assertEqual(out[0]["ocr_text"], "TRIPLE KILL")
        self.assertTrue(out[0]["ocr_flags"]["is_highlight_banner"])
        self.assertIn("ocr", out[0]["signals"])
        self.assertGreater(out[0]["composite_score"], 72.0)

        # c2 marked skip due to loading screen + weak speech + no telemetry
        self.assertTrue(out[1]["ocr_flags"]["is_non_gameplay"])
        self.assertEqual(out[1]["format_recommendation"], "skip")
        self.assertLessEqual(out[1]["composite_score"], 34.0)

        # c3 protected because it has verified telemetry
        self.assertNotEqual(out[2]["format_recommendation"], "skip")
        self.assertEqual(out[2]["composite_score"], 75.0)

    def test_filter_false_positives_backwards_compatible(self):
        from detection.ocr import filter_false_positives

        cands = [
            {"timestamp_ms": 1000, "signal": "audio"},
            {"timestamp_ms": 5000, "signal": "audio"},
        ]

        def _fake_extract(_video_path, frame_requests, out_dir, **_kwargs):
            return {tag: str(out_dir / f"{tag}.png") for _ts, tag in frame_requests}

        def _fake_ocr(png_paths, **_kwargs):
            return {
                p: ("KILLCAM" if "cand_0" in p else "VICTORY")
                for p in png_paths
            }

        with mock.patch("detection.ocr._extract_frames_to_png", side_effect=_fake_extract), \
             mock.patch("detection.ocr._run_local_ocr_batch", side_effect=_fake_ocr):
            kept = filter_false_positives(cands, "dummy.mp4")

        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["timestamp_ms"], 5000)


class LlmScorerOcrAndMedalTests(unittest.TestCase):
    def test_format_clip_spec_and_rationale_include_ocr_and_medal(self):
        from detection.llm_scorer import _apply_llm_result_to_clip, _format_clip_spec

        clip = {
            "start_time_ms": 10000,
            "end_time_ms": 22000,
            "timestamp_ms": 16000,
            "duration_ms": 12000,
            "transcript": "no way i hit that",
            "signal_summary": "audio peak, high motion, ocr banner",
            "ocr_text": "DOUBLE KILL | HEADSHOT",
            "ocr_flags": {
                "text": "DOUBLE KILL | HEADSHOT",
                "positive_hits": ["double kill", "headshot"],
                "negative_hits": [],
                "is_non_gameplay": False,
                "is_highlight_banner": True,
            },
            "telemetry_events": [
                {"source": "medal", "event_type": "medal_bookmark", "label": "Medal Bookmark", "timestamp_ms": 15500},
                {"source": "overwolf", "event_type": "kill", "label": "Double Kill", "timestamp_ms": 16000},
            ],
            "mood_scores": {"skill": 78, "funny": 40, "montage": 82, "viral": 74},
        }

        spec = _format_clip_spec(clip)
        self.assertIn("On-screen HUD OCR text: DOUBLE KILL | HEADSHOT", spec)
        self.assertIn("Verified game telemetry:", spec)
        self.assertIn("Medal Bookmark", spec)

        llm_out = {
            "title": "Insane Double Kill Headshot",
            "skill": 90,
            "funny": 45,
            "montage": 92,
            "viral": 86,
            "format_recommendation": "standalone",
            "collection_theme": "Clutch Plays",
            "what_happened": "Player lands a crisp double kill headshot confirmed by HUD and Medal bookmark.",
            "why_scored": "High mechanical payoff with verified HUD kill banner.",
            "mood_fit": {"skill": "Clean aim", "funny": "Mild", "montage": "Great drop", "viral": "Strong hook"},
            "edit_suggestion": "Zoom on second headshot.",
            "trending_fit": "Standalone Shorts",
        }
        _apply_llm_result_to_clip(clip, llm_out, "qwen3:8b", "Default Gaming", "prompt", "{}")

        rationale = json.loads(clip["rationale"])
        self.assertEqual(rationale["ocr_text"], "DOUBLE KILL | HEADSHOT")
        self.assertTrue(rationale["ocr_flags"]["is_highlight_banner"])
        self.assertEqual(len(rationale["medal_events"]), 1)
        self.assertEqual(rationale["medal_events"][0]["source"], "medal")


class KeywordHygieneAndAgenticRevisionTests(unittest.TestCase):
    def test_keyword_hygiene_rejects_fragments_and_keeps_clean_terms(self):
        from detection.game_skills import _GENRE_PRESETS, parse_game_skill, sanitize_keyword

        self.assertIsNone(sanitize_keyword("what the fuck? he's in..."))
        self.assertIsNone(sanitize_keyword("checkpointed e2e highlight"))
        self.assertIsNone(sanitize_keyword("this has four whole words"))
        self.assertIsNone(sanitize_keyword("abcdefghijklmnopqrstuvwxyz"))
        self.assertIsNone(sanitize_keyword("hello!"))
        self.assertIsNone(sanitize_keyword("12345"))

        self.assertEqual(sanitize_keyword("  Double Kill  "), "double kill")
        self.assertEqual(sanitize_keyword("Let's Go"), "let's go")
        self.assertEqual(sanitize_keyword("3-Star"), "3-star")
        self.assertEqual(sanitize_keyword("1v5"), "1v5")

        # Every built-in genre preset keyword must pass strict hygiene
        for genre, preset in _GENRE_PRESETS.items():
            for lk in ("kill_keywords", "fail_keywords", "hype_keywords"):
                for kw in preset[lk]:
                    self.assertIsNotNone(sanitize_keyword(kw), f"Preset {genre}.{lk} keyword failed hygiene: {kw!r}")

        dirty_md = (
            "---\n"
            "game_id: valorant\n"
            "game_name: Valorant\n"
            "genre: fps\n"
            "version: 1\n"
            'kill_keywords: ["what the fuck? he\'s in...", "checkpointed e2e highlight", "Ace", "One Tap"]\n'
            'fail_keywords: ["checkpointed e2e highlight"]\n'
            'hype_keywords: ["No Way", "bro? why are you running..."]\n'
            "---\n\n"
            "# Valorant Clip Skill\n"
        )
        parsed = parse_game_skill(dirty_md)
        self.assertEqual(parsed["kill_keywords"], ["ace", "one tap"])
        self.assertEqual(parsed["hype_keywords"], ["no way"])
        # All-dirty fail_keywords falls back to clean defaults
        self.assertTrue(len(parsed["fail_keywords"]) > 0)
        for kw in parsed["fail_keywords"]:
            self.assertIsNotNone(sanitize_keyword(kw))

    def test_run_agentic_skill_revision_offline_deterministic_improves_backtest(self):
        from detection.game_skills import parse_game_skill, run_agentic_skill_revision, sanitize_keyword

        # Deliberately miscalibrated current skill: way too heavy on audio, too low on motion/reaction
        current_md = (
            "---\n"
            "game_id: valorant\n"
            "game_name: Valorant\n"
            "genre: fps\n"
            "version: 2\n"
            "audio_threshold_db: -17.0\n"
            "audio_min_gap_s: 5.0\n"
            "max_raw_peaks_per_10m: 18\n"
            "audio_weight: 0.65\n"
            "motion_weight: 0.10\n"
            "scene_weight: 0.15\n"
            "reaction_weight: 0.10\n"
            "clip_pre_pad_s: 8.0\n"
            "clip_post_pad_s: 5.0\n"
            "max_clips_per_30m: 12\n"
            'kill_keywords: ["ace", "clutch"]\n'
            'fail_keywords: ["whiff"]\n'
            'hype_keywords: ["insane"]\n'
            "---\n\n"
            "# Valorant Clip Skill\n\n"
            "## Scoring Rubric\n"
            "Focus on crisp clutches.\n"
        )

        graded_clips = [
            {
                "id": "a1",
                "decision": "approved",
                "signal_scores": {"audio": 0.15, "motion": 0.92, "scene": 0.20, "reaction": 0.88},
                "transcript": "nice flick wallbang one tap let's go",
                "ocr_text": "TRIPLE KILL",
                "ocr_flags": {"positive_hits": ["triple kill"], "negative_hits": [], "is_highlight_banner": False, "is_non_gameplay": False},
            },
            {
                "id": "a2",
                "decision": "approved",
                "signal_scores": {"audio": 0.12, "motion": 0.90, "scene": 0.18, "reaction": 0.86},
                "transcript": "clean headshot no way",
            },
            {
                "id": "r1",
                "decision": "rejected",
                "signal_scores": {"audio": 0.95, "motion": 0.10, "scene": 0.20, "reaction": 0.10},
                "transcript": "",
                "written_reason": "Just loud mic noise during killcam, too long",
            },
            {
                "id": "r2",
                "decision": "rejected",
                "signal_scores": {"audio": 0.92, "motion": 0.12, "scene": 0.25, "reaction": 0.08},
                "transcript": "",
                "written_reason": "Loud noise in lobby matchmaking screen",
            },
        ]

        result = run_agentic_skill_revision(
            game_id="valorant",
            current_markdown=current_md,
            feedback_summary={"signal_weights": {"audio_scale": 0.65, "motion_scale": 1.35, "reaction_scale": 1.30}},
            graded_clips=graded_clips,
            ollama_url=None,
        )

        self.assertEqual(result["game_id"], "valorant")
        self.assertEqual(result["current_version"], 2)
        self.assertEqual(result["proposed_version"], 3)
        self.assertFalse(result["used_llm"])

        # All 4 specialist agents in order
        agent_ids = [a["id"] for a in result["agents"]]
        self.assertEqual(agent_ids, ["signal_auditor", "context_critic", "rubric_architect", "accuracy_judge"])

        # Proposed markdown is valid, clamped, weights sum to 1.0, and includes Learned Creator Preferences
        proposed_parsed = parse_game_skill(result["proposed_markdown"])
        self.assertEqual(proposed_parsed["version"], 3)
        self.assertIn("## Learned Creator Preferences", result["proposed_markdown"])
        w_sum = (
            proposed_parsed["audio_weight"]
            + proposed_parsed["motion_weight"]
            + proposed_parsed["scene_weight"]
            + proposed_parsed["reaction_weight"]
        )
        self.assertAlmostEqual(w_sum, 1.0, places=3)
        self.assertLess(proposed_parsed["audio_weight"], 0.65)
        self.assertGreater(proposed_parsed["motion_weight"], 0.10)
        self.assertGreater(proposed_parsed["reaction_weight"], 0.10)

        # Keywords are strictly clean
        for lk in ("kill_keywords", "fail_keywords", "hype_keywords"):
            for kw in proposed_parsed[lk]:
                self.assertIsNotNone(sanitize_keyword(kw))
        self.assertIn("triple kill", proposed_parsed["kill_keywords"])

        # weight_diff & keyword_diff populated
        self.assertIn("audio_weight", result["weight_diff"])
        self.assertLess(result["weight_diff"]["audio_weight"]["delta"], 0.0)
        self.assertIn("kill_keywords", result["keyword_diff"])

        # Backtest shows measurable accuracy improvement
        bt = result["backtest"]
        self.assertEqual(bt["evaluated_clips"], 4)
        self.assertGreater(bt["after_accuracy_pct"], bt["before_accuracy_pct"])
        self.assertGreater(bt["delta_pct"], 0.0)

    def test_run_agentic_skill_revision_with_mocked_ollama_enforces_hygiene(self):
        from detection.game_skills import get_preset_game_skill, parse_game_skill, run_agentic_skill_revision

        base_md = get_preset_game_skill("league")["markdown"]
        graded_clips = [
            {
                "id": "g1",
                "decision": "approved",
                "signals": ["motion", "reaction", "ocr"],
                "transcript": "baron steal pentakill oh my god",
                "ocr_text": "PENTAKILL",
                "ocr_flags": {"positive_hits": ["pentakill"], "negative_hits": [], "is_highlight_banner": True, "is_non_gameplay": False},
            },
            {
                "id": "g2",
                "decision": "rejected",
                "signals": ["audio"],
                "transcript": "",
                "ocr_text": "LOADING",
                "ocr_flags": {"positive_hits": [], "negative_hits": ["loading"], "is_highlight_banner": False, "is_non_gameplay": True},
                "written_reason": "Loading screen false positive",
            },
        ]

        llm_responses = iter([
            json.dumps({
                "audio_weight": 0.15,
                "motion_weight": 0.42,
                "scene_weight": 0.13,
                "reaction_weight": 0.30,
                "audio_threshold_db": -12.5,
                "findings": ["Motion and reaction strongly predict League approvals"],
                "summary": "Agent 1 shifted weight from audio to motion and reaction.",
            }),
            json.dumps({
                "add_kill_keywords": [
                    "baron steal",
                    "what the fuck? he's in...",
                    "checkpointed e2e highlight",
                ],
                "add_fail_keywords": ["missed smite", "bro? why are you running..."],
                "add_hype_keywords": ["clean play", "checkpointed e2e highlight"],
                "remove_keywords": [],
                "false_positive_rules": ["Never score loading screens or grey-screen lobbies."],
                "summary": "Agent 2 added baron steal and filtered loading screens.",
            }),
            json.dumps({
                "learned_preferences_md": "- Prioritize decisive Baron steals and teamfight motion.\n- Skip loading screens.",
                "summary": "Agent 3 compiled v2 League skill rubric.",
            }),
            json.dumps({
                "summary": "Agent 4 confirmed strong backtest accuracy on graded League clips.",
            }),
        ])

        class _DummyCtx:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        with mock.patch("detection.llm_scorer._check_ollama_model", return_value="qwen3:8b"), \
             mock.patch("detection.gpu_gate.acquire_gpu_stage", return_value=_DummyCtx()), \
             mock.patch("detection.game_skills._call_ollama_text", side_effect=lambda *a, **kw: next(llm_responses)):
            result = run_agentic_skill_revision(
                game_id="league",
                current_markdown=base_md,
                feedback_summary={},
                graded_clips=graded_clips,
                ollama_url="http://localhost:11434",
                ollama_model="qwen3:8b",
            )

        self.assertTrue(result["used_llm"])
        self.assertEqual(len(result["agents"]), 4)
        self.assertTrue(all(a["used_llm"] for a in result["agents"]))
        self.assertEqual(result["proposed_version"], 2)

        parsed = parse_game_skill(result["proposed_markdown"])
        self.assertIn("baron steal", parsed["kill_keywords"])
        self.assertNotIn("what the fuck? he's in...", parsed["kill_keywords"])
        self.assertNotIn("checkpointed e2e highlight", parsed["kill_keywords"])
        self.assertNotIn("checkpointed e2e highlight", parsed["hype_keywords"])
        self.assertIn("clean play", parsed["hype_keywords"])
        self.assertEqual(result["backtest"]["evaluated_clips"], 2)


class ApiAndCompositeWiringTests(unittest.TestCase):
    def test_detect_request_and_composite_accept_enable_ocr(self):
        import api
        from detection.composite import run_detection

        sig = inspect.signature(run_detection)
        self.assertIn("enable_ocr", sig.parameters)
        self.assertIs(sig.parameters["enable_ocr"].default, True)

        req = api.DetectRequest(video_path="dummy.mp4", enable_ocr=False)
        kw = api._detect_kwargs(req)
        self.assertIn("enable_ocr", kw)
        self.assertFalse(kw["enable_ocr"])

    def test_agentic_revise_endpoint_registered_and_executes(self):
        import api

        routes = {getattr(r, "path", None) for r in api.app.routes}
        self.assertIn("/skills/agentic-revise", routes)

        req = api.AgenticSkillReviseRequest(
            game_id="pubg",
            graded_clips=[
                {
                    "id": "p1",
                    "decision": "approved",
                    "signals": ["motion", "reaction", "ocr"],
                    "transcript": "chicken dinner headshot",
                    "ocr_text": "WINNER WINNER CHICKEN DINNER",
                    "ocr_flags": {"positive_hits": ["winner winner", "chicken dinner"], "negative_hits": [], "is_highlight_banner": True, "is_non_gameplay": False},
                }
            ],
        )
        out = asyncio.run(api.agentic_revise_skill_endpoint(req))
        self.assertEqual(out["game_id"], "pubg")
        self.assertEqual(out["proposed_version"], 2)
        self.assertEqual(len(out["agents"]), 4)
        self.assertEqual(out["backtest"]["evaluated_clips"], 1)


if __name__ == "__main__":
    unittest.main()
