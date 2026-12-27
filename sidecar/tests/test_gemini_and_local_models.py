"""Gemini API (Interactions + Decisions, v1beta) scoring, REST fallback, local Ollama model
auto-selection, and local / gemini / hybrid ai_provider routing tests.

Runs fully offline: every network call is mocked. Standard unittest only (no pytest).
"""
from __future__ import annotations

import inspect
import io
import json
import os
import sys
import threading
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from detection import gemini_scorer, llm_scorer  # noqa: E402

GB = 1024 ** 3


class _FakeResp:
    def __init__(self, payload: object):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def _clip(score: float = 70.0, title: str = "Hype reaction at 12:00") -> dict:
    return {
        "start_time_ms": 720000,
        "end_time_ms": 738000,
        "duration_ms": 18000,
        "timestamp_ms": 728000,
        "title": title,
        "label": title,
        "confidence": 0.8,
        "composite_score": float(score),
        "mood_scores": {"skill": int(score), "funny": int(score) - 5, "montage": int(score) - 5, "viral": int(score)},
        "transcript": "No way, one tap through the smoke, let's go!",
        "signal_summary": "2 audio peaks, loudest -3.0 dB",
    }


GEMINI_JSON = {
    "score": 91,
    "title": "One Tap Through Smoke",
    "rationale": "Clean one-tap headshot through smoke with a genuine hype reaction; works standalone.",
    "viral_hook": "He couldn't even see him...",
    "mood_scores": {"skill": 93, "funny": 55, "montage": 88, "viral": 91},
    "format_recommendation": "standalone",
    "suggested_memes": ["let_him_cook", "NO WAY"],
    "suggested_sfx": ["airhorn_burst", "vine_boom"],
    "collection_theme": "Clutch Plays",
    "impact_offset_s": 8.0,
    "montage_role": "beat_drop",
}


def _interaction_payload(obj: dict) -> dict:
    return {
        "id": "int_123",
        "status": "completed",
        "steps": [
            {"type": "thought", "signature": "sig"},
            {"type": "model_output", "content": [{"type": "text", "text": json.dumps(obj)}]},
        ],
    }


DECISION_ANSWERS = {
    "viral": {"type": "noul", "noul": 0.83, "confidence": 0.9},
    "quality": {"type": "score", "score": 3.2, "confidence": 0.7, "probabilities": {"3": 0.6, "4": 0.3}},
    "format": {"type": "choice", "choice": "standalone", "confidence": 0.8,
               "probabilities": {"standalone": 0.8, "montage": 0.1, "compilation": 0.07, "skip": 0.03}},
}


def _tags(*entries: tuple[str, int]) -> dict:
    return {"models": [{"name": n, "model": n, "size": s} for n, s in entries]}


class _NoEnvKeyMixin:
    def setUp(self) -> None:  # noqa: D401
        self._env = patch.dict(os.environ, {"GEMINI_API_KEY": "", "GAMEPILOT_GEMINI_FORCE_REST": ""})
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()


class GeminiScoringTests(_NoEnvKeyMixin, unittest.TestCase):
    def test_rest_fallback_posts_v1beta_interactions_with_schema_and_keyframe(self):
        captured: list = []

        def _fake_urlopen(req, timeout=None):
            captured.append(req)
            return _FakeResp(_interaction_payload(GEMINI_JSON))

        clips = [_clip(70.0)]
        with (
            patch.object(gemini_scorer, "_load_genai", return_value=None),
            patch.object(gemini_scorer, "_peak_keyframe_b64", return_value="QUJDRA==") as mock_kf,
            patch("urllib.request.urlopen", side_effect=_fake_urlopen),
        ):
            out, used = gemini_scorer.score_clips_with_gemini(
                clips, "valorant", "test-key", video_path="match.mp4",
                game_skill_md="# Valorant Skill\nHeadshots through smoke are S-tier.",
            )

        self.assertTrue(used)
        mock_kf.assert_called_once()
        self.assertEqual(len(captured), 1)
        req = captured[0]
        self.assertEqual(req.full_url, "https://generativelanguage.googleapis.com/v1beta/interactions")
        self.assertEqual(req.get_header("X-goog-api-key"), "test-key")
        body = json.loads(req.data.decode("utf-8"))
        self.assertEqual(body["model"], "gemini-helium")
        self.assertEqual(body["response_format"]["mime_type"], "application/json")
        for field in ("score", "title", "rationale", "viral_hook", "mood_scores", "format_recommendation",
                      "suggested_memes", "suggested_sfx"):
            self.assertIn(field, body["response_format"]["schema"]["required"])
        self.assertIn("Headshots through smoke", body["system_instruction"])
        images = [i for i in body["input"] if i.get("type") == "image"]
        self.assertEqual(images, [{"type": "image", "mime_type": "image/jpeg", "data": "QUJDRA=="}])

        c = out[0]
        self.assertEqual(c["title"], "One Tap Through Smoke")
        self.assertEqual(c["gemini_score"], 91)
        self.assertEqual(c["viral_hook"], "He couldn't even see him...")
        self.assertEqual(c["suggested_sfx"], ["airhorn_burst", "vine_boom"])
        self.assertEqual(c["suggested_memes"], ["let_him_cook", "NO WAY"])
        self.assertEqual(c["edit_plan"]["sfx_cue"], "airhorn")
        self.assertEqual(c["edit_plan"]["meme_text"], "NO WAY")
        self.assertEqual(c["format_recommendation"], "standalone")
        self.assertEqual(c["scored_by"], "gemini-helium")
        self.assertGreaterEqual(c["composite_score"], 80)
        rat = json.loads(c["rationale"])
        self.assertEqual(rat["gemini_transport"], "rest")
        self.assertTrue(rat["keyframe_attached"])
        self.assertEqual(rat["llm_model"], "gemini-helium")

    def test_sdk_path_uses_interactions_create_on_v1beta(self):
        created: dict = {}

        class _FakeClient:
            def __init__(self, api_key=None, http_options=None):
                created["api_key"] = api_key
                created["http_options"] = http_options
                self.interactions = SimpleNamespace(
                    create=MagicMock(return_value=SimpleNamespace(output_text=json.dumps(GEMINI_JSON)))
                )
                created["client"] = self

        fake_genai = SimpleNamespace(Client=_FakeClient)
        clips = [_clip(60.0)]
        with patch.object(gemini_scorer, "_load_genai", return_value=fake_genai), \
                patch("urllib.request.urlopen", side_effect=AssertionError("REST must not be used")):
            _, used = gemini_scorer.score_clips_with_gemini(clips, "cs2", "sdk-key", model="gemini-4-neon")

        self.assertTrue(used)
        self.assertEqual(created["api_key"], "sdk-key")
        self.assertEqual(created["http_options"]["api_version"], "v1beta")
        kwargs = created["client"].interactions.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "gemini-4-neon")
        self.assertEqual(kwargs["response_format"]["type"], "text")
        self.assertIn("SCORING RUBRIC", kwargs["system_instruction"])
        self.assertEqual(clips[0]["gemini_model"], "gemini-4-neon")
        self.assertEqual(json.loads(clips[0]["rationale"])["gemini_transport"], "sdk")

    def test_deprecated_models_are_substituted_with_helium(self):
        for legacy in ("gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-pro", "models/gemini-2.5-pro", "", None):
            self.assertEqual(gemini_scorer.resolve_gemini_model(legacy), "gemini-helium")
        self.assertEqual(gemini_scorer.resolve_gemini_model("gemini-4-neon"), "gemini-4-neon")
        self.assertEqual(gemini_scorer.resolve_gemini_model("gemini-decision-2"), "gemini-decision-2")

        captured: list = []
        with patch.object(gemini_scorer, "_load_genai", return_value=None), \
                patch("urllib.request.urlopen", side_effect=lambda req, timeout=None: (
                    captured.append(req) or _FakeResp(_interaction_payload(GEMINI_JSON)))):
            gemini_scorer.score_clips_with_gemini([_clip()], "league", "k", model="gemini-2.5-flash")
        self.assertEqual(json.loads(captured[0].data.decode("utf-8"))["model"], "gemini-helium")

    def test_decision_model_rest_returns_calibrated_virality(self):
        captured: list = []

        def _fake_urlopen(req, timeout=None):
            captured.append(req)
            return _FakeResp({"answers": DECISION_ANSWERS, "usage": {"total_input_tokens": 300}})

        clip = _clip(62.0)
        original_title = clip["title"]
        with patch.object(gemini_scorer, "_load_genai", return_value=None), \
                patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            _, used = gemini_scorer.score_clips_with_gemini([clip], "valorant", "k", model="gemini-decision-2")

        self.assertTrue(used)
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0].full_url, "https://generativelanguage.googleapis.com/v1beta/decisions")
        body = json.loads(captured[0].data.decode("utf-8"))
        self.assertEqual(body["model"], "gemini-decision-2")
        self.assertEqual(body["questions"]["viral"]["type"], "noul")
        self.assertEqual(body["questions"]["quality"]["type"], "score")
        self.assertEqual(body["questions"]["format"]["type"], "choice")

        self.assertAlmostEqual(clip["virality_prob"], 0.83)
        self.assertTrue(0.0 <= clip["virality_prob"] <= 1.0)
        # 100 * (0.7 * 0.83 + 0.3 * 3.2 / 4)
        self.assertEqual(clip["gemini_decision"]["calibrated_score"], 82)
        self.assertEqual(clip["gemini_score"], 82)
        self.assertEqual(clip["format_recommendation"], "standalone")
        self.assertIn("gemini-decision-2", clip["scored_by"])
        self.assertEqual(clip["title"], original_title)
        self.assertIn("gemini_decision", json.loads(clip["rationale"]))

    def test_decision_parser_accepts_full_zero_to_one_range(self):
        low = gemini_scorer._parse_decision_answers({"viral": {"type": "noul", "noul": 0.0}})
        high = gemini_scorer._parse_decision_answers({"viral": {"type": "noul", "noul": 1.0}})
        self.assertEqual(low["virality_prob"], 0.0)
        self.assertEqual(high["virality_prob"], 1.0)
        self.assertEqual(low["calibrated_score"], 0)
        self.assertEqual(high["calibrated_score"], 100)
        with self.assertRaises(gemini_scorer.GeminiAPIError):
            gemini_scorer._parse_decision_answers({})

    def test_generative_plus_decision_calibration_via_sdk(self):
        calls: dict = {}

        class _FakeClient:
            def __init__(self, api_key=None, http_options=None):
                calls.setdefault("http_options", []).append(http_options)
                self.interactions = SimpleNamespace(
                    create=lambda **kw: calls.setdefault("interactions", []).append(kw)
                    or SimpleNamespace(output_text=json.dumps(GEMINI_JSON))
                )
                self.decisions = SimpleNamespace(
                    create=lambda **kw: calls.setdefault("decisions", []).append(kw) or SimpleNamespace(
                        answers={"viral": SimpleNamespace(type="noul", noul=0.97, confidence=0.95)}
                    )
                )

        clip = _clip(66.0)
        with patch.object(gemini_scorer, "_load_genai", return_value=SimpleNamespace(Client=_FakeClient)):
            _, used = gemini_scorer.score_clips_with_gemini(
                [clip], "valorant", "k", model="gemini-helium", use_decision_model=True,
            )
        self.assertTrue(used)
        self.assertEqual(len(calls["interactions"]), 1)
        self.assertEqual(len(calls["decisions"]), 1)
        self.assertEqual(calls["decisions"][0]["model"], "gemini-decision-2")
        self.assertTrue(all(h["api_version"] == "v1beta" for h in calls["http_options"]))
        self.assertEqual(clip["gemini_score"], 91)
        self.assertAlmostEqual(clip["virality_prob"], 0.97)
        self.assertEqual(clip["scored_by"], "gemini-helium")
        rat = json.loads(clip["rationale"])
        self.assertIn("gemini_decision", rat)
        self.assertEqual(rat["viral_hook"], "He couldn't even see him...")

    def test_api_error_leaves_clip_untouched(self):
        def _raise_403(req, timeout=None):
            raise urllib.error.HTTPError(
                req.full_url, 403, "Forbidden", {}, io.BytesIO(b'{"error": {"code": 403, "message": "API key invalid"}}')
            )

        clip = _clip(70.0)
        with patch.object(gemini_scorer, "_load_genai", return_value=None), \
                patch("urllib.request.urlopen", side_effect=_raise_403):
            _, used = gemini_scorer.score_clips_with_gemini([clip], "league", "bad-key")
        self.assertFalse(used)
        self.assertEqual(clip["title"], "Hype reaction at 12:00")
        self.assertNotIn("gemini_score", clip)
        self.assertIn("403", clip["gemini_error"])

    def test_missing_api_key_skips_without_network(self):
        clip = _clip()
        with patch("urllib.request.urlopen", side_effect=AssertionError("no network")):
            _, used = gemini_scorer.score_clips_with_gemini([clip], "league", None)
        self.assertFalse(used)
        self.assertNotIn("gemini_score", clip)

    def test_cancellation_raises_interrupted(self):
        ev = threading.Event()
        ev.set()
        with self.assertRaises(InterruptedError):
            gemini_scorer.score_clips_with_gemini([_clip(), _clip()], "league", "k", cancel_event=ev)


class GeminiConnectionTests(_NoEnvKeyMixin, unittest.TestCase):
    def test_missing_key(self):
        res = gemini_scorer.test_gemini_connection("")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "missing_api_key")

    def test_rest_success(self):
        payload = {"steps": [{"type": "model_output", "content": [{"type": "text", "text": "OK"}]}]}
        with patch.object(gemini_scorer, "_load_genai", return_value=None), \
                patch("urllib.request.urlopen", return_value=_FakeResp(payload)):
            res = gemini_scorer.test_gemini_connection("k", model="gemini-2.5-flash")
        self.assertTrue(res["ok"])
        self.assertEqual(res["model"], "gemini-helium")
        self.assertTrue(res["substituted"])
        self.assertEqual(res["transport"], "rest")
        self.assertEqual(res["sample"], "OK")

    def test_invalid_key(self):
        def _raise_401(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}"))

        with patch.object(gemini_scorer, "_load_genai", return_value=None), \
                patch("urllib.request.urlopen", side_effect=_raise_401):
            res = gemini_scorer.test_gemini_connection("bad")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "invalid_api_key")
        self.assertEqual(res["status"], 401)

    def test_decision_model_connection(self):
        with patch.object(gemini_scorer, "_load_genai", return_value=None), \
                patch("urllib.request.urlopen", return_value=_FakeResp({"answers": {"ok": {"type": "noul", "noul": 0.99}}})):
            res = gemini_scorer.test_gemini_connection("k", model="gemini-decision-2")
        self.assertTrue(res["ok"])
        self.assertEqual(res["model"], "gemini-decision-2")
        self.assertIn("P(yes)=0.99", res["sample"])


class LocalModelDetectionTests(unittest.TestCase):
    def _detect(self, payload, url="http://localhost:11434"):
        seen: list = []

        def _fake(req, timeout=None):
            seen.append(req if isinstance(req, str) else req.full_url)
            if isinstance(payload, Exception):
                raise payload
            return _FakeResp(payload)

        with patch("urllib.request.urlopen", side_effect=_fake):
            model = gemini_scorer.detect_best_local_ollama_model(url)
            info = gemini_scorer.detect_best_local_ollama_model_info(url)
        return model, info, seen

    def test_prefers_qwen35_9b(self):
        model, info, seen = self._detect(_tags(
            ("qwen3:8b", int(5.2 * GB)),
            ("qwen2.5:7b", int(4.7 * GB)),
            ("qwen3.5:27b", int(17 * GB)),
            ("qwen3.5:9b", int(6.6 * GB)),
        ))
        self.assertEqual(model, "qwen3.5:9b")
        self.assertEqual(info["reason"], "preferred:qwen3.5:9b")
        self.assertEqual(info["recommended"], "qwen3.5:9b")
        self.assertIn("qwen3:8b", info["installed"])
        self.assertIn("qwen3.5:27b", info["skipped_oversized"])
        self.assertTrue(seen[0].endswith("/api/tags"))

    def test_falls_back_to_qwen3_8b_then_qwen25(self):
        model, _, _ = self._detect(_tags(("qwen2.5:7b", 4 * GB), ("qwen3:8b", 5 * GB)))
        self.assertEqual(model, "qwen3:8b")
        model, _, _ = self._detect(_tags(("qwen2.5:7b", 4 * GB), ("nomic-embed-text:latest", GB // 4)))
        self.assertEqual(model, "qwen2.5:7b")

    def test_quantized_variant_tag_matches_preference(self):
        model, _, _ = self._detect(_tags(("qwen3:8b", 5 * GB), ("qwen3.5:9b-q4_K_M", 6 * GB)))
        self.assertEqual(model, "qwen3.5:9b-q4_K_M")

    def test_never_picks_oversized_models(self):
        model, info, _ = self._detect(_tags(("qwen3.5:27b", 17 * GB), ("gemma3:27b", 17 * GB)))
        self.assertEqual(model, "")
        self.assertEqual(info["reason"], "only_oversized_models")
        # An oversized preferred tag must not win over a fitting non-preferred model either.
        model, _, _ = self._detect(_tags(("qwen3.5:9b", 11 * GB), ("llama3.1:8b", 5 * GB), ("qwen2.5vl:7b", 6 * GB)))
        self.assertEqual(model, "llama3.1:8b")

    def test_offline_returns_empty(self):
        model, info, _ = self._detect(urllib.error.URLError("connection refused"))
        self.assertEqual(model, "")
        self.assertFalse(info["reachable"])
        self.assertEqual(info["reason"], "ollama_unreachable")


class ProviderRoutingTests(_NoEnvKeyMixin, unittest.TestCase):
    def test_normalize_ai_provider(self):
        self.assertEqual(llm_scorer.normalize_ai_provider("LOCAL"), "local")
        self.assertEqual(llm_scorer.normalize_ai_provider("ollama"), "local")
        self.assertEqual(llm_scorer.normalize_ai_provider("gemini"), "gemini")
        self.assertEqual(llm_scorer.normalize_ai_provider("hybrid"), "hybrid")
        self.assertEqual(llm_scorer.normalize_ai_provider(None), "local")
        self.assertEqual(llm_scorer.normalize_ai_provider("bogus"), "local")

    def test_resolve_local_model_prefers_qwen35_when_installed(self):
        with patch.object(gemini_scorer, "detect_best_local_ollama_model", return_value="qwen3.5:9b"):
            self.assertEqual(llm_scorer.resolve_local_ollama_model("http://x", "auto"), "qwen3.5:9b")
            self.assertEqual(llm_scorer.resolve_local_ollama_model("http://x", "qwen3:8b"), "qwen3.5:9b")
            self.assertEqual(llm_scorer.resolve_local_ollama_model("http://x", "qwen3:8b", auto_upgrade=False), "qwen3:8b")
            self.assertEqual(llm_scorer.resolve_local_ollama_model("http://x", "llama3.1:8b"), "llama3.1:8b")
        with patch.object(gemini_scorer, "detect_best_local_ollama_model", return_value=""):
            self.assertIsNone(llm_scorer.resolve_local_ollama_model("http://x", "auto"))
            self.assertEqual(llm_scorer.resolve_local_ollama_model("http://x", "qwen3:8b"), "qwen3:8b")

    def test_score_clips_with_ollama_auto_model_resolution(self):
        fake_llm = {"title": "Smoke One Tap", "skill": 85, "funny": 50, "montage": 80, "viral": 84,
                    "format_recommendation": "standalone"}
        with (
            patch.object(gemini_scorer, "detect_best_local_ollama_model", return_value="qwen3.5:9b"),
            patch.object(llm_scorer, "_check_ollama_model", side_effect=lambda url, m: m),
            patch.object(llm_scorer, "_score_single_clip_ollama", return_value=(fake_llm, "P", json.dumps(fake_llm))),
            patch.object(llm_scorer, "unload_ollama_model", return_value=["qwen3.5:9b"]),
        ):
            scored, used = llm_scorer.score_clips_with_ollama([_clip()], game_id="valorant", preferred_model="auto")
        self.assertTrue(used)
        self.assertEqual(scored[0]["scored_by"], "qwen3.5:9b")

    def test_default_ollama_call_remains_backward_compatible(self):
        """Legacy default preferred_model='qwen3:8b' must NOT trigger auto-detection in score_clips_with_ollama."""
        fake_llm = {"title": "Smoke One Tap", "skill": 85, "funny": 50, "montage": 80, "viral": 84}
        with (
            patch.object(gemini_scorer, "detect_best_local_ollama_model", side_effect=AssertionError("no detect")),
            patch.object(llm_scorer, "_check_ollama_model", return_value="qwen3:8b"),
            patch.object(llm_scorer, "_score_single_clip_ollama", return_value=(fake_llm, "P", json.dumps(fake_llm))),
            patch.object(llm_scorer, "unload_ollama_model", return_value=["qwen3:8b"]),
        ):
            scored, used = llm_scorer.score_clips_with_ollama([_clip()], game_id="valorant")
        self.assertTrue(used)
        self.assertEqual(scored[0]["scored_by"], "qwen3:8b")

    def test_provider_signature_is_positional_superset_of_ollama(self):
        ollama_params = list(inspect.signature(llm_scorer.score_clips_with_ollama).parameters)
        provider_params = list(inspect.signature(llm_scorer.score_clips_with_provider).parameters)
        self.assertEqual(provider_params[:len(ollama_params)], ollama_params)
        for kw in ("ai_provider", "gemini_api_key", "gemini_model", "use_decision_model"):
            self.assertEqual(
                inspect.signature(llm_scorer.score_clips_with_provider).parameters[kw].kind,
                inspect.Parameter.KEYWORD_ONLY,
            )

    def _fake_local(self, calls: list):
        def _impl(clips, *args, **kwargs):
            calls.append((args, kwargs))
            for c in clips:
                c["scored_by"] = args[2] if len(args) > 2 else "qwen3.5:9b"
            clips.sort(key=lambda c: c.get("composite_score", 0.0), reverse=True)
            return clips, True
        return _impl

    def test_hybrid_reranks_only_top_and_borderline_clips_with_gemini(self):
        scores = [95, 90, 85, 80, 75, 65, 60, 40, 30]
        clips = [_clip(s, title=f"clip {s}") for s in scores]
        local_calls: list = []
        gemini_calls: list = []
        lock = threading.Lock()

        def _fake_interactions(api_key, model, input_items, system_instruction, schema, **kw):
            with lock:
                gemini_calls.append((api_key, model, input_items[0]["text"]))
            return json.dumps(GEMINI_JSON), "sdk"

        with (
            patch.object(gemini_scorer, "detect_best_local_ollama_model", return_value="qwen3.5:9b"),
            patch.object(llm_scorer, "score_clips_with_ollama", side_effect=self._fake_local(local_calls)),
            patch.object(gemini_scorer, "_interactions_create", side_effect=_fake_interactions),
        ):
            out, used = llm_scorer.score_clips_with_provider(
                clips, "valorant", "http://localhost:11434", "auto",
                ai_provider="hybrid", gemini_api_key="k", hybrid_top_k=3, hybrid_max_rerank=5,
            )

        self.assertTrue(used)
        self.assertEqual(len(local_calls), 1)
        self.assertEqual(local_calls[0][0][2], "qwen3.5:9b")  # resolved local model
        self.assertEqual(len(gemini_calls), 5)
        self.assertTrue(all(model == "gemini-helium" for _, model, _ in gemini_calls))
        reranked = {c["label"] if c.get("gemini_reranked") else None for c in out} - {None}
        self.assertEqual(len([c for c in out if c.get("gemini_reranked")]), 5)
        for c in out:
            if c.get("gemini_reranked"):
                self.assertEqual(c["ai_provider"], "hybrid")
                self.assertIn("local_llm_model", json.loads(c["rationale"]))
        not_reranked = [c for c in out if not c.get("gemini_reranked")]
        self.assertEqual(sorted(int(c["mood_scores"]["skill"]) for c in not_reranked), [30, 40, 75, 80])
        self.assertTrue(reranked)
        ranked_scores = [c.get("calibrated_score") or c["composite_score"] for c in out]
        self.assertEqual(ranked_scores, sorted(ranked_scores, reverse=True))

    def test_hybrid_without_key_is_local_only(self):
        local_calls: list = []
        with (
            patch.object(gemini_scorer, "detect_best_local_ollama_model", return_value="qwen3:8b"),
            patch.object(llm_scorer, "score_clips_with_ollama", side_effect=self._fake_local(local_calls)),
            patch.object(gemini_scorer, "_interactions_create", side_effect=AssertionError("no gemini")),
        ):
            out, used = llm_scorer.score_clips_with_provider([_clip(80), _clip(60)], "league", ai_provider="hybrid")
        self.assertTrue(used)
        self.assertEqual(len(local_calls), 1)
        self.assertFalse(any(c.get("gemini_reranked") for c in out))

    def test_gemini_provider_scores_all_clips_without_local(self):
        with (
            patch.object(llm_scorer, "score_clips_with_ollama", side_effect=AssertionError("no local")),
            patch.object(gemini_scorer, "_interactions_create", return_value=(json.dumps(GEMINI_JSON), "rest")),
        ):
            out, used = llm_scorer.score_clips_with_provider(
                [_clip(50), _clip(70)], "valorant", ai_provider="gemini", gemini_api_key="k",
            )
        self.assertTrue(used)
        self.assertTrue(all(c["gemini_score"] == 91 and c["ai_provider"] == "gemini" for c in out))

    def test_gemini_provider_falls_back_to_local_without_key_or_on_failure(self):
        local_calls: list = []
        with (
            patch.object(gemini_scorer, "detect_best_local_ollama_model", return_value="qwen3.5:9b"),
            patch.object(llm_scorer, "score_clips_with_ollama", side_effect=self._fake_local(local_calls)),
        ):
            _, used = llm_scorer.score_clips_with_provider([_clip()], "league", ai_provider="gemini")
            self.assertTrue(used)
            with patch.object(gemini_scorer, "_interactions_create",
                              side_effect=gemini_scorer.GeminiAPIError("quota", status=429)):
                _, used2 = llm_scorer.score_clips_with_provider(
                    [_clip()], "league", ai_provider="gemini", gemini_api_key="k",
                )
        self.assertTrue(used2)
        self.assertEqual(len(local_calls), 2)


if __name__ == "__main__":
    unittest.main()
