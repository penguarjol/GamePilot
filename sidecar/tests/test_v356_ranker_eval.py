"""Tests for GamePilot v3.5.6: Ollama num_ctx & GPU fit, Gold-Set Rubric LLM Judge,
Personalized Hierarchical Bradley-Terry Ranker, Agent 4 Grouped-CV Gate, and Backtest Harness."""
from __future__ import annotations

import asyncio
import inspect
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))


class LlmScorerV356Tests(unittest.TestCase):
    def test_vision_prefixes_and_keyframe_defaults(self):
        from detection.llm_scorer import _VISION_MODEL_PREFIXES, _extract_clip_keyframes_b64

        self.assertIn("qwen3-vl", _VISION_MODEL_PREFIXES)
        self.assertIn("minicpm-v", _VISION_MODEL_PREFIXES)

        sig = inspect.signature(_extract_clip_keyframes_b64)
        self.assertEqual(sig.parameters["max_width"].default, 1024)
        self.assertEqual(sig.parameters["jpeg_quality"].default, 82)

    def test_ollama_payloads_include_explicit_num_ctx(self):
        from detection.game_skills import _call_ollama_text
        from detection.llm_scorer import _score_batch_clips_ollama, _score_single_clip_ollama

        captured_payloads: list[dict] = []

        def _fake_urlopen(req, timeout_s=45, cancel_event=None):
            body = json.loads(req.data.decode("utf-8"))
            captured_payloads.append(body)
            if "Grade all" in body["messages"][1]["content"]:
                return json.dumps({
                    "message": {
                        "content": json.dumps({
                            "clips": [
                                {"index": 0, "title": "Clip A", "skill": 70, "funny": 50, "montage": 60, "viral": 65},
                                {"index": 1, "title": "Clip B", "skill": 40, "funny": 30, "montage": 35, "viral": 35},
                            ]
                        })
                    }
                }).encode("utf-8")
            return json.dumps({
                "message": {
                    "content": json.dumps({
                        "title": "Single Clip",
                        "skill": 82,
                        "funny": 60,
                        "montage": 78,
                        "viral": 80,
                        "player_is_actor": True,
                        "is_player_dead_or_spectating": False,
                        "action_tier": 3,
                        "humor_tier": 1,
                        "clutch_tier": 2,
                        "narrative_completeness": 3,
                    })
                }
            }).encode("utf-8")

        sample_clip = {
            "start_time_ms": 1000,
            "end_time_ms": 12000,
            "duration_ms": 11000,
            "transcript": "oh my god nice clutch",
            "visual_state": {"is_death_screen": False, "gray_death_ratio": 0.05},
        }

        with mock.patch("detection.llm_scorer._urlopen_cancellable", side_effect=_fake_urlopen):
            _score_single_clip_ollama("http://localhost:11434", "qwen3:8b", sample_clip, "League", "")
            _score_single_clip_ollama(
                "http://localhost:11434", "qwen3-vl:4b", sample_clip, "League", "", images_b64=["AAAA"]
            )
            _score_batch_clips_ollama(
                "http://localhost:11434", "qwen3:8b", [sample_clip, sample_clip], "League", ""
            )
            _call_ollama_text("http://localhost:11434", "qwen3:8b", "sys", "usr", json_mode=True)

        self.assertEqual(len(captured_payloads), 4)
        # Single text call -> num_ctx=4096
        self.assertEqual(captured_payloads[0]["options"]["num_ctx"], 4096)
        # Single vision call -> num_ctx=4096 and images attached
        self.assertEqual(captured_payloads[1]["options"]["num_ctx"], 4096)
        self.assertEqual(captured_payloads[1]["messages"][1]["images"], ["AAAA"])
        # Batch call -> num_ctx=8192
        self.assertEqual(captured_payloads[2]["options"]["num_ctx"], 8192)
        # game_skills _call_ollama_text -> num_ctx=4096
        self.assertEqual(captured_payloads[3]["options"]["num_ctx"], 4096)

    def test_check_ollama_gpu_fit_reports_vram_and_cpu_spill(self):
        from detection.llm_scorer import check_ollama_gpu_fit

        ps_resp = {
            "models": [
                {"name": "qwen2.5vl:7b", "size": 10_000_000_000, "size_vram": 7_100_000_000},
                {"name": "qwen3:8b", "size": 6_200_000_000, "size_vram": 6_200_000_000},
            ]
        }

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(ps_resp).encode("utf-8")

        with mock.patch("urllib.request.urlopen", return_value=_FakeResp()):
            fit_vl = check_ollama_gpu_fit("http://localhost:11434", "qwen2.5vl:7b")
            fit_q3 = check_ollama_gpu_fit("http://localhost:11434", "qwen3:8b")
            fit_missing = check_ollama_gpu_fit("http://localhost:11434", "nonexistent:1b")

        self.assertTrue(fit_vl["loaded"])
        self.assertAlmostEqual(fit_vl["cpu_spill_pct"], 29.0, places=1)
        self.assertTrue(fit_q3["loaded"])
        self.assertEqual(fit_q3["cpu_spill_pct"], 0.0)
        self.assertFalse(fit_missing["loaded"])

    def test_gold_set_anchoring_visual_state_and_rubric_storage(self):
        from detection.llm_scorer import (
            _apply_llm_result_to_clip,
            _format_clip_spec,
            _format_feedback_block,
        )

        fb = {
            "approved_examples": [
                {"title": "Baron Steal Penta", "written_reason": "Clean steal + hype", "transcript": "no way i stole it"},
                {"title": "1v3 Clutch", "written_reason": "Insane mechanics"},
                {"title": "Third Approved", "written_reason": "Extra"},
            ],
            "rejected_examples": [
                {"title": "Gray Screen Rant", "written_reason": "Dead the whole clip"},
                {"title": "Lobby Queue", "written_reason": "Not gameplay"},
            ],
        }
        fb_block = _format_feedback_block(fb)
        self.assertIn("GOLD-SET FEW-SHOT ANCHOR EXAMPLES", fb_block)
        self.assertIn("[GOLD APPROVED] 'Baron Steal Penta'", fb_block)
        self.assertIn("[GOLD REJECTED] 'Gray Screen Rant'", fb_block)

        clip = {
            "start_time_ms": 5000,
            "end_time_ms": 18000,
            "duration_ms": 13000,
            "transcript": "my team is trolling",
            "visual_state": {"is_death_screen": True, "gray_death_ratio": 0.88, "center_motion_score": 0.12},
            "mood_scores": {"skill": 50, "funny": 50, "montage": 50, "viral": 50},
        }
        spec = _format_clip_spec(clip)
        self.assertIn("is_death_screen=True", spec)
        self.assertIn("gray_death_ratio=0.88", spec)

        llm_out = {
            "title": "Post-Death Frustration",
            "skill": 15,
            "funny": 25,
            "montage": 10,
            "viral": 20,
            "player_is_actor": False,
            "is_player_dead_or_spectating": True,
            "action_tier": 0,
            "humor_tier": 1,
            "clutch_tier": 0,
            "narrative_completeness": 1,
            "format_recommendation": "skip",
            "what_happened": "Player is dead on gray screen complaining.",
            "why_scored": "Death screen with no gameplay payoff.",
        }
        _apply_llm_result_to_clip(clip, llm_out, "qwen3:8b", "Default Gaming", "p", "{}")
        self.assertEqual(clip["rubric_scores"]["player_is_actor"], False)
        self.assertEqual(clip["rubric_scores"]["is_player_dead_or_spectating"], True)
        self.assertEqual(clip["rubric_scores"]["action_tier"], 0)
        rat = json.loads(clip["rationale"])
        self.assertEqual(rat["rubric_scores"]["is_player_dead_or_spectating"], True)
        self.assertEqual(rat["visual_state"]["gray_death_ratio"], 0.88)

    def test_selective_borderline_vlm_gating_skips_obvious_clips(self):
        from detection.llm_scorer import score_clips_with_ollama

        clips = [
            {"id": "high", "start_time_ms": 0, "end_time_ms": 10000, "duration_ms": 10000, "mood_scores": {"skill": 85, "funny": 80, "montage": 85, "viral": 85}},
            {"id": "mid", "start_time_ms": 10000, "end_time_ms": 20000, "duration_ms": 10000, "mood_scores": {"skill": 50, "funny": 50, "montage": 50, "viral": 50}},
            {"id": "low", "start_time_ms": 20000, "end_time_ms": 30000, "duration_ms": 10000, "mood_scores": {"skill": 20, "funny": 20, "montage": 20, "viral": 20}},
        ]

        vision_calls: list[str] = []

        def _fake_batch(*args, **kwargs):
            return {
                0: {"title": "Obvious Approve", "skill": 92, "funny": 80, "montage": 90, "viral": 92, "format_recommendation": "standalone"},
                1: {"title": "Borderline Clip", "skill": 52, "funny": 48, "montage": 50, "viral": 50, "format_recommendation": "compilation"},
                2: {"title": "Obvious Reject", "skill": 15, "funny": 15, "montage": 15, "viral": 15, "format_recommendation": "skip"},
            }, "p", "{}"

        def _fake_single(ollama_url, model_name, clip, *args, **kwargs):
            vision_calls.append(clip["id"])
            return {"title": "Vision Verified", "skill": 78, "funny": 60, "montage": 75, "viral": 76, "format_recommendation": "standalone"}, "vp", "{}"

        class _DummyCtx:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with mock.patch("detection.llm_scorer._check_ollama_model", return_value="qwen3:8b"), \
             mock.patch("detection.llm_scorer._detect_vision_model", return_value="qwen3-vl:4b"), \
             mock.patch("detection.gpu_gate.acquire_gpu_stage", return_value=_DummyCtx()), \
             mock.patch("detection.llm_scorer._score_batch_clips_ollama", side_effect=_fake_batch), \
             mock.patch("detection.llm_scorer._extract_clip_keyframes_b64", return_value=["AAAA"]), \
             mock.patch("detection.llm_scorer._score_single_clip_ollama", side_effect=_fake_single):
            out, used = score_clips_with_ollama(
                clips,
                game_id="league",
                ollama_url="http://localhost:11434",
                preferred_model="qwen3:8b",
                unload_on_exit=False,
                video_path="dummy.mp4",
                vision_model="auto",
                borderline_only_vision=True,
            )

        self.assertTrue(used)
        # Only the borderline clip ("mid", ~50%) should have been escalated to VLM!
        self.assertEqual(vision_calls, ["mid"])
        mid_clip = next(c for c in out if c["id"] == "mid")
        self.assertTrue(mid_clip.get("vision_escalated"))


class PersonalizedRankerTests(unittest.TestCase):
    def _make_synthetic_clips(self) -> tuple[list[dict], list[int], list[str], list[str]]:
        clips: list[dict] = []
        labels: list[int] = []
        game_ids: list[str] = []
        groups: list[str] = []

        rng = np.random.default_rng(7)
        for i in range(40):
            is_pos = i % 2 == 0
            gid = "league" if i < 24 else "pubg"
            vid = f"{gid}_vid_{i % 6}"
            clip = {
                "id": f"c_{i}",
                "game_id": gid,
                "source_video": vid,
                "signal_scores": {
                    "audio": float(0.75 + rng.normal(0, 0.08)) if is_pos else float(0.45 + rng.normal(0, 0.12)),
                    "motion": float(0.85 + rng.normal(0, 0.06)) if is_pos else float(0.25 + rng.normal(0, 0.10)),
                    "scene": 0.5,
                    "reaction": float(0.80 + rng.normal(0, 0.08)) if is_pos else float(0.20 + rng.normal(0, 0.10)),
                },
                "visual_state": {
                    "gray_death_ratio": 0.05 if is_pos else 0.72,
                    "static_lobby_ratio": 0.02 if is_pos else 0.40,
                    "center_motion_score": 0.85 if is_pos else 0.15,
                },
                "prosody": {"excitement_score": 0.82 if is_pos else 0.18},
                "ocr_flags": {
                    "is_highlight_banner": is_pos,
                    "is_death_screen": not is_pos,
                    "is_non_gameplay": False,
                },
                "medal_events": [{"source": "medal"}] if is_pos else [],
                "transcript": "oh my god insane pentakill clutch" if is_pos else "why did i die",
                "duration_ms": 18000,
                "composite_score": 78.0 if is_pos else 62.0,
                "mood_scores": {
                    "skill": 82 if is_pos else 38,
                    "funny": 65 if is_pos else 40,
                    "montage": 80 if is_pos else 35,
                    "viral": 78 if is_pos else 60,
                },
                "rubric_scores": {
                    "player_is_actor": is_pos,
                    "is_player_dead_or_spectating": not is_pos,
                    "action_tier": 3 if is_pos else 0,
                    "humor_tier": 2 if is_pos else 0,
                    "clutch_tier": 2 if is_pos else 0,
                    "narrative_completeness": 3 if is_pos else 1,
                },
            }
            clips.append(clip)
            labels.append(1 if is_pos else 0)
            game_ids.append(gid)
            groups.append(vid)
        return clips, labels, game_ids, groups

    def test_ranker_fit_predict_attributions_and_roundtrip(self):
        from detection.ranker import FEATURE_NAMES, PersonalizedClipRanker, extract_feature_vector

        clips, labels, game_ids, groups = self._make_synthetic_clips()
        vec, names = extract_feature_vector(clips[0])
        self.assertEqual(len(vec), len(FEATURE_NAMES))
        self.assertEqual(names, FEATURE_NAMES)

        ranker = PersonalizedClipRanker()
        ranker.fit(clips, labels, game_ids=game_ids, groups=groups)
        self.assertTrue(ranker.is_fitted_)
        self.assertIn("league", ranker.game_deltas_)
        self.assertIn("pubg", ranker.game_deltas_)

        pos_pred = ranker.predict_clip(clips[0], game_id="league")
        neg_pred = ranker.predict_clip(clips[1], game_id="league")

        self.assertGreater(pos_pred["approve_prob"], 0.70)
        self.assertLess(neg_pred["approve_prob"], 0.30)
        self.assertGreater(pos_pred["calibrated_score"], neg_pred["calibrated_score"])
        self.assertGreater(pos_pred["uncertainty_score"], 0.0)
        self.assertIsInstance(pos_pred["is_borderline"], bool)
        self.assertGreater(len(pos_pred["feature_attributions"]["positive"]), 0)
        self.assertGreater(len(neg_pred["feature_attributions"]["negative"]), 0)
        self.assertIn("label", pos_pred["feature_attributions"]["positive"][0])

        # JSON serialization round-trip
        blob = json.dumps(ranker.to_dict())
        restored = PersonalizedClipRanker.from_dict(json.loads(blob))
        pos_pred_2 = restored.predict_clip(clips[0], game_id="league")
        neg_pred_2 = restored.predict_clip(clips[1], game_id="league")
        self.assertAlmostEqual(pos_pred["approve_prob"], pos_pred_2["approve_prob"], places=4)
        self.assertAlmostEqual(neg_pred["approve_prob"], neg_pred_2["approve_prob"], places=4)


class Agent4GroupedCvGateTests(unittest.TestCase):
    def test_agent4_blocks_regression_on_grouped_cv(self):
        from detection.game_skills import _run_agent_4_accuracy_judge, parse_game_skill

        good_skill = parse_game_skill(
            "---\ngame_id: league\ngame_name: League\ngenre: moba\nversion: 1\n"
            "audio_weight: 0.10\nmotion_weight: 0.45\nscene_weight: 0.10\nreaction_weight: 0.35\n---\n# Good\n"
        )
        bad_skill = parse_game_skill(
            "---\ngame_id: league\ngame_name: League\ngenre: moba\nversion: 2\n"
            "audio_weight: 0.85\nmotion_weight: 0.05\nscene_weight: 0.05\nreaction_weight: 0.05\n---\n# Bad\n"
        )

        graded_clips = []
        for i in range(12):
            vid = f"vid_{i % 4}.mp4"
            if i % 2 == 0:
                graded_clips.append({
                    "id": f"a{i}",
                    "decision": "approved",
                    "source_video": vid,
                    "signal_scores": {"audio": 0.15, "motion": 0.90, "scene": 0.20, "reaction": 0.88},
                })
            else:
                graded_clips.append({
                    "id": f"r{i}",
                    "decision": "rejected",
                    "source_video": vid,
                    "signal_scores": {"audio": 0.95, "motion": 0.10, "scene": 0.15, "reaction": 0.10},
                    "visual_state": {"is_death_screen": True, "gray_death_ratio": 0.85},
                })

        bt, _rec = _run_agent_4_accuracy_judge(
            current_parsed=good_skill,
            proposed_parsed=bad_skill,
            graded_clips=graded_clips,
            ollama_url=None,
            model_name=None,
            cancel_event=None,
        )
        self.assertEqual(bt["cv_strategy"], "grouped_cv")
        self.assertFalse(bt["gate_passed"])
        self.assertEqual(bt["verdict"], "regressed")
        self.assertGreater(len(bt["gate_reasons"]), 0)
        self.assertGreater(bt["after_death_fpr"], bt["before_death_fpr"])


class BacktestHarnessAndApiTests(unittest.TestCase):
    def _create_synthetic_db(self, db_path: Path) -> None:
        conn = sqlite3.connect(str(db_path))
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE clips (
                id TEXT PRIMARY KEY,
                game_id TEXT,
                source_video TEXT,
                status TEXT,
                composite_score REAL,
                decima_confidence REAL,
                title TEXT,
                transcript TEXT,
                rationale TEXT,
                mood_scores TEXT,
                duration_ms INTEGER,
                start_time_ms INTEGER,
                end_time_ms INTEGER,
                format_recommendation TEXT,
                created_at TEXT
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE clip_feedback (
                id TEXT PRIMARY KEY,
                clip_id TEXT,
                action TEXT,
                rating INTEGER,
                rationale_agreed INTEGER,
                written_reason TEXT,
                feedback_at TEXT
            )
            """
        )

        for i in range(32):
            is_pos = i % 2 == 0
            gid = "league" if i < 20 else "pubg"
            vid = f"C:/videos/{gid}_session_{i % 6}.mp4"
            cid = f"clip_{i:03d}"
            # Deliberately weak baseline composite_score (clustered 65-72) while mood_scores + visual_state separate well
            comp = 68.0 if is_pos else 69.0
            mood = json.dumps({
                "skill": 85 if is_pos else 32,
                "funny": 70 if is_pos else 35,
                "montage": 80 if is_pos else 30,
                "viral": 68 if is_pos else 69,
            })
            rat = json.dumps({
                "what_happened": "Nice play" if is_pos else "Gray screen death",
                "visual_state": {"gray_death_ratio": 0.05 if is_pos else 0.80, "is_death_screen": not is_pos},
                "ocr_flags": {"is_highlight_banner": is_pos, "is_death_screen": not is_pos, "is_non_gameplay": False},
            })
            cur.execute(
                """
                INSERT INTO clips VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid, gid, vid, "approved" if is_pos else "rejected",
                    comp, 0.85, f"Clip {i}",
                    "insane clutch play" if is_pos else "died again",
                    rat, mood, 15000, 0, 15000, "standalone" if is_pos else "compilation",
                    f"2026-04-{(i % 20) + 1:02d}T12:00:00Z",
                ),
            )
            # Insert duplicate clip_feedback rows for first 10 clips to verify deduplication
            if i < 10:
                cur.execute(
                    "INSERT INTO clip_feedback VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (f"fb_old_{i}", cid, "reject" if is_pos else "approve", 2, 0, "old stale row", "2026-04-01T10:00:00Z"),
                )
                cur.execute(
                    "INSERT INTO clip_feedback VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (f"fb_new_{i}", cid, "approve" if is_pos else "reject", 5 if is_pos else 1, 1, "latest row", "2026-04-02T10:00:00Z"),
                )

        conn.commit()
        conn.close()

    def test_run_backtest_dedupes_feedback_and_beats_baseline(self):
        from eval.run_backtest import run_backtest

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test_gamepilot.db"
            self._create_synthetic_db(db_path)

            res = run_backtest(str(db_path), n_repeats=3, n_boot=200)
            self.assertEqual(res["dataset"]["total_clips"], 32)
            self.assertEqual(res["dataset"]["duplicate_feedback_rows_deduped"], 10)
            self.assertEqual(res["cv_strategy"], "repeated_stratified_group_kfold")
            self.assertGreater(res["ranker"]["oof_roc_auc"], res["baseline"]["oof_roc_auc"] + 0.15)
            self.assertLess(res["ranker"]["brier_score"], res["baseline"]["brier_score"])
            self.assertTrue(res["temporal_holdout"]["available"])
            self.assertTrue(res["gate_verdict"]["passed"])

    def test_api_eval_and_ranker_endpoints_registered_and_work(self):
        import api

        routes = {getattr(r, "path", None) for r in api.app.routes}
        self.assertIn("/eval/backtest", routes)
        self.assertIn("/ranker/train", routes)

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "api_test.db"
            self._create_synthetic_db(db_path)

            bt = asyncio.run(
                api.eval_backtest_endpoint(api.EvalBacktestRequest(db_path=str(db_path), n_repeats=2, n_boot=100))
            )
            self.assertEqual(bt["dataset"]["total_clips"], 32)

            trained = asyncio.run(
                api.ranker_train_endpoint(api.RankerTrainRequest(db_path=str(db_path)))
            )
            self.assertTrue(trained["model"]["is_fitted"])
            self.assertEqual(trained["model"]["n_samples"], 32)


if __name__ == "__main__":
    unittest.main()
