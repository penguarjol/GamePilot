"""Tests for GamePilot v3.6.0 Format-Profiled 1 Hz Detector, Clustering Merge,
and Zero-Key VOD Benchmark + Signal-Diff Forensics."""
from __future__ import annotations

import io
import json
import sqlite3
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))


def _make_synthetic_1hz(
    duration_s: int,
    spikes: list[tuple[int, float, float, float]],
    base_rms: float = 0.05,
) -> dict:
    """Create a deterministic 1 Hz audio feature dict with injected spikes."""
    rng = np.random.default_rng(42)
    rms = np.full(duration_s, base_rms, dtype=np.float32) + rng.uniform(0.0, 0.005, duration_s).astype(np.float32)
    voc = np.full(duration_s, 1.0, dtype=np.float32) + rng.uniform(0.0, 0.1, duration_s).astype(np.float32)
    flx = np.full(duration_s, 0.5, dtype=np.float32) + rng.uniform(0.0, 0.05, duration_s).astype(np.float32)
    for sec, r_val, v_val, f_val in spikes:
        if 0 <= sec < duration_s:
            rms[sec] = r_val
            voc[sec] = v_val
            flx[sec] = f_val
    return {
        "duration_s": duration_s,
        "rms_1hz": rms.tolist(),
        "vocal_1hz": voc.tolist(),
        "flux_1hz": flx.tolist(),
    }


class FormatProfilesTests(unittest.TestCase):
    def test_format_profiles_defined_and_weights_normalized(self):
        from detection.format_profiles import FORMAT_PROFILES

        for key in ("tiktok_9x16", "yt_short_9x16", "medium_16x9", "long_16x9"):
            self.assertIn(key, FORMAT_PROFILES)
            prof = FORMAT_PROFILES[key]
            self.assertGreater(prof["pre_pad_s"], prof["post_pad_s"])
            w_sum = sum(prof["weights"].values())
            self.assertAlmostEqual(w_sum, 1.0, places=3)

        self.assertEqual(FORMAT_PROFILES["long_16x9"]["pre_pad_s"], 21)
        self.assertEqual(FORMAT_PROFILES["long_16x9"]["post_pad_s"], 8)

    def test_extract_1hz_audio_features_from_wav(self):
        from detection.format_profiles import extract_1hz_audio_features

        sr = 16000
        dur_s = 10
        t = np.linspace(0, dur_s, sr * dur_s, endpoint=False, dtype=np.float32)
        # Quiet 80 Hz hum across the whole file + loud 1000 Hz vocal-band burst at second 5
        mono = 0.02 * np.sin(2 * np.pi * 80.0 * t)
        mono[5 * sr : 6 * sr] += 0.6 * np.sin(2 * np.pi * 1000.0 * t[5 * sr : 6 * sr])
        stereo = np.stack([mono, mono], axis=1)

        with tempfile.TemporaryDirectory() as tmp:
            wav_p = Path(tmp) / "test_10s.wav"
            sf.write(str(wav_p), stereo, sr)
            feats = extract_1hz_audio_features(wav_p)

        self.assertEqual(feats["duration_s"], dur_s)
        self.assertEqual(len(feats["rms_1hz"]), dur_s)
        self.assertEqual(len(feats["vocal_1hz"]), dur_s)
        self.assertEqual(len(feats["flux_1hz"]), dur_s)
        self.assertEqual(int(np.argmax(feats["rms_1hz"])), 5)
        self.assertEqual(int(np.argmax(feats["vocal_1hz"])), 5)
        self.assertEqual(int(np.argmax(feats["flux_1hz"])), 5)

    def test_virality_score_distinguishes_tiktok_hook_vs_yt_buildup(self):
        from detection.format_profiles import compute_format_virality_score

        n = 30
        z_rms = np.ones(n, dtype=np.float32) * 2.0
        z_voc = np.ones(n, dtype=np.float32) * 2.0
        z_flx = np.ones(n, dtype=np.float32) * 2.0

        # Front-loaded salience (high in first 3s, tapers off)
        sal_front = np.linspace(3.0, 0.2, n, dtype=np.float32)
        # Rising buildup salience (low at start, rises to climax at end)
        sal_build = np.linspace(0.2, 3.0, n, dtype=np.float32)

        tt_front = compute_format_virality_score("tiktok_9x16", 0, 24, z_rms, z_voc, z_flx, sal_front)
        tt_build = compute_format_virality_score("tiktok_9x16", 0, 24, z_rms, z_voc, z_flx, sal_build)
        self.assertGreater(tt_front["hook_front"], tt_build["hook_front"])
        self.assertGreater(tt_front["score"], tt_build["score"])

        yt_front = compute_format_virality_score("yt_short_9x16", 0, 30, z_rms, z_voc, z_flx, sal_front)
        yt_build = compute_format_virality_score("yt_short_9x16", 0, 30, z_rms, z_voc, z_flx, sal_build)
        self.assertGreater(yt_build["buildup"], yt_front["buildup"])
        self.assertGreater(yt_build["score"], yt_front["score"])

    def test_long_vod_causal_asymmetry_and_post_shift(self):
        from detection.format_profiles import detect_format_candidates

        # 900s (15m) VOD with two distinct events:
        # 1) Peak at 150s with quiet post-window -> should use causal_pre (pre=21, post=8)
        # 2) Peak at 500s with sustained hot post-window (501..515) -> should shift to post_shifted (pre=18, post=14)
        spikes = [(150, 0.9, 18.0, 12.0)]
        spikes.append((500, 0.95, 20.0, 14.0))
        for s in range(501, 515):
            spikes.append((s, 0.55, 11.0, 7.0))

        aud = _make_synthetic_1hz(900, spikes)
        cands = detect_format_candidates(aud, duration_s=900.0, target_format="long_16x9")
        self.assertGreater(len(cands), 0)

        near_150 = [c for c in cands if abs(c["timestamp_ms"] - 150_000) <= 3000]
        near_500 = [c for c in cands if abs(c["timestamp_ms"] - 500_000) <= 3000]
        self.assertTrue(near_150, "Expected candidate near 150s peak")
        self.assertTrue(near_500, "Expected candidate near 500s peak")

        c150 = near_150[0]
        self.assertEqual(c150["asymmetry_mode"], "causal_pre")
        pre_150 = (c150["timestamp_ms"] - c150["start_time_ms"]) / 1000.0
        post_150 = (c150["end_time_ms"] - c150["timestamp_ms"]) / 1000.0
        self.assertGreaterEqual(pre_150, 21.0)
        self.assertGreater(pre_150, post_150)

        c500 = near_500[0]
        self.assertEqual(c500["asymmetry_mode"], "post_shifted")
        post_500 = (c500["end_time_ms"] - c500["timestamp_ms"]) / 1000.0
        self.assertGreaterEqual(post_500, 14.0)

    def test_medium_scene_cut_snapping_and_short_core(self):
        from detection.format_profiles import detect_format_candidates

        # Medium (240s) with peak at 100s and scene cuts at 83s and 109s
        aud_med = _make_synthetic_1hz(240, [(100, 0.9, 18.0, 12.0)])
        cuts = [{"timestamp_ms": 83_000, "signal": "scene"}, {"timestamp_ms": 109_000, "signal": "scene"}]
        med_cands = detect_format_candidates(aud_med, duration_s=240.0, scene_cuts=cuts, target_format="medium_16x9")
        near_100 = [c for c in med_cands if abs(c["timestamp_ms"] - 100_000) <= 3000]
        self.assertTrue(near_100)
        self.assertEqual(near_100[0]["start_time_ms"], 83_000)
        self.assertEqual(near_100[0]["end_time_ms"], 109_000)

        # Short (30s) with active energy core from 6..22s -> should emit a short_form_core candidate
        short_spikes = [(s, 0.75, 14.0, 9.0) for s in range(6, 23)]
        aud_short = _make_synthetic_1hz(30, short_spikes)
        short_cands = detect_format_candidates(aud_short, duration_s=30.0)
        self.assertTrue(any(c.get("format_profile") == "tiktok_9x16" for c in short_cands))
        self.assertTrue(any(c.get("signal") == "short_form_core" for c in short_cands))

    def test_profile_vod_all_formats_and_clustering_integration(self):
        from detection.clustering import cluster_candidates
        from detection.format_profiles import profile_vod_all_formats

        aud = _make_synthetic_1hz(
            650,
            [(100, 0.85, 16.0, 11.0), (320, 0.92, 19.0, 14.0), (540, 0.88, 17.0, 12.0)],
        )
        profiled = profile_vod_all_formats(aud, duration_s=650.0, top_k=5)
        self.assertEqual(set(profiled["formats"].keys()), {"tiktok_9x16", "yt_short_9x16", "long_16x9"})
        for fmt_data in profiled["formats"].values():
            self.assertGreater(fmt_data["candidate_count"], 0)
            self.assertLessEqual(len(fmt_data["top_candidates"]), 5)

        # Backward compatibility: cluster_candidates without audio_1hz
        raw = [
            {"timestamp_ms": 100_000, "signal": "audio", "confidence": 0.88, "label": "Peak (-8.0 dB)"},
            {"timestamp_ms": 102_000, "signal": "whisper", "confidence": 0.82, "label": "insane", "strong_reaction": True},
        ]
        legacy = cluster_candidates(raw, duration_ms=650_000, max_clips=12)
        self.assertEqual(len(legacy), 1)

        # With audio_1hz + target_format -> merges cleanly via soft_nms_clips
        fused = cluster_candidates(
            raw,
            duration_ms=650_000,
            max_clips=12,
            audio_1hz=aud,
            target_format="tiktok_9x16",
        )
        self.assertGreater(len(fused), 1)
        self.assertTrue(any(c.get("format_profile") == "tiktok_9x16" for c in fused))


class VodBenchmarkTests(unittest.TestCase):
    def test_tiou_dedup_and_greedy_matching(self):
        from eval.vod_benchmark import compute_tiou, dedup_gt_intervals, greedy_match_tiou

        self.assertAlmostEqual(compute_tiou(0, 100, 50, 150), 50.0 / 150.0, places=4)
        self.assertEqual(compute_tiou(0, 10, 20, 30), 0.0)

        gts = [
            {"start_ms": 10_000, "end_ms": 30_000, "intensity": 0.9},
            {"start_ms": 11_000, "end_ms": 31_000, "intensity": 0.7},  # tIoU = 19/21 > 0.7 -> deduped
            {"start_ms": 80_000, "end_ms": 100_000, "intensity": 0.8},
        ]
        deduped = dedup_gt_intervals(gts, thresh=0.7)
        self.assertEqual(len(deduped), 2)
        self.assertEqual(deduped[0]["start_ms"], 10_000)

        preds = [
            {"start_time_ms": 12_000, "end_time_ms": 32_000},
            {"start_time_ms": 82_000, "end_time_ms": 98_000},
        ]
        hits, ious = greedy_match_tiou(preds, deduped, thresh=0.5)
        self.assertEqual(hits, 2)
        self.assertEqual(len(ious), 2)

    def test_twitch_gql_user_game_and_offline_fallback(self):
        from eval.vod_benchmark import TWITCH_PUBLIC_CLIENT_ID, fetch_twitch_clips

        fake_user_resp = {
            "data": {
                "user": {
                    "id": "1",
                    "login": "doublelift",
                    "clips": {
                        "edges": [
                            {
                                "node": {
                                    "id": "c1",
                                    "slug": "AmazingPlay",
                                    "title": "Insane Penta",
                                    "url": "https://clips.twitch.tv/AmazingPlay",
                                    "viewCount": 12345,
                                    "durationSeconds": 28,
                                    "videoOffsetSeconds": 1420,
                                    "createdAt": "2026-01-01T00:00:00Z",
                                    "video": {"id": "v999"},
                                }
                            }
                        ]
                    },
                }
            }
        }

        captured_headers: dict[str, str] = {}

        class _FakeResp:
            def __init__(self, body: dict):
                self._raw = json.dumps(body).encode("utf-8")

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _fake_urlopen(req, timeout=10.0):
            captured_headers.update({k.lower(): v for k, v in req.header_items()})
            body = json.loads(req.data.decode("utf-8"))
            if "user(login:" in body["query"]:
                return _FakeResp(fake_user_resp)
            return _FakeResp({
                "data": {
                    "game": {
                        "id": "21779",
                        "name": "League of Legends",
                        "clips": {"edges": fake_user_resp["data"]["user"]["clips"]["edges"]},
                    }
                }
            })

        with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            res_user = fetch_twitch_clips(channel_login="doublelift", first=5)
            self.assertTrue(res_user["ok"])
            self.assertEqual(captured_headers.get("client-id"), TWITCH_PUBLIC_CLIENT_ID)
            self.assertEqual(len(res_user["clips"]), 1)
            self.assertEqual(res_user["clips"][0]["videoOffsetSeconds"], 1420)
            self.assertEqual(res_user["clips"][0]["durationSeconds"], 28)

            res_game = fetch_twitch_clips(game_name="League of Legends", first=5)
            self.assertTrue(res_game["ok"])
            self.assertEqual(res_game["source"], "twitch_gql:game")

        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            res_err = fetch_twitch_clips(channel_login="doublelift")
            self.assertFalse(res_err["ok"])
            self.assertEqual(res_err["clips"], [])
            self.assertIn("offline", res_err["error"])

    def test_youtube_heatmap_chapters_and_bot_gate_refusal(self):
        from eval.vod_benchmark import parse_youtube_markers_from_html

        fake_html = (
            '<html><script>var ytInitialData = {"frameworkUpdates":{"entityBatchUpdate":{"mutations":['
            '{"payload":{"macroMarkersListEntity":{"markersList":{"markerType":"MARKER_TYPE_HEATMAP","markers":['
            '{"startMillis":"0","durationMillis":"10000","intensityScoreNormalized":0.1},'
            '{"startMillis":"10000","durationMillis":"10000","intensityScoreNormalized":0.92},'
            '{"startMillis":"20000","durationMillis":"10000","intensityScoreNormalized":0.2}'
            ']}}}}]}},'
            '"chapters":[{"chapterRenderer":{"title":{"simpleText":"Intro"},"timeRangeStartMillis":0}},'
            '{"chapterRenderer":{"title":{"runs":[{"text":"Baron Fight"}]},"timeRangeStartMillis":120000}}]};</script></html>'
        )
        parsed = parse_youtube_markers_from_html(fake_html)
        self.assertTrue(parsed["ok"])
        self.assertFalse(parsed["blocked"])
        self.assertEqual(len(parsed["heatmap"]), 3)
        self.assertEqual(len(parsed["chapters"]), 2)
        self.assertEqual(parsed["chapters"][1]["title"], "Baron Fight")
        self.assertEqual(len(parsed["gt_peaks"]), 1)

        gated_html = "<html><body>Sign in to confirm you're not a bot</body></html>"
        gated = parse_youtube_markers_from_html(gated_html)
        self.assertFalse(gated["ok"])
        self.assertTrue(gated["blocked"])
        self.assertEqual(gated["heatmap"], [])

    def test_evaluate_local_vods_forensics_and_bounded_skill_proposal(self):
        from detection.game_skills import _BOUNDS, _WEIGHT_KEYS
        from eval.vod_benchmark import (
            evaluate_local_vods,
            propose_skill_update_from_forensics,
            run_signal_diff_forensics,
        )

        with tempfile.TemporaryDirectory() as tmp:
            db_p = Path(tmp) / "test_gamepilot.db"
            conn = sqlite3.connect(str(db_p))
            conn.execute(
                """
                CREATE TABLE clips (
                    id TEXT PRIMARY KEY,
                    game_id TEXT,
                    source_video TEXT,
                    status TEXT,
                    composite_score REAL,
                    duration_ms INTEGER,
                    start_time_ms INTEGER,
                    end_time_ms INTEGER,
                    title TEXT,
                    mood_scores TEXT,
                    format_recommendation TEXT,
                    rationale TEXT
                )
                """
            )
            rows = [
                # League VOD (3 approved + 3 rejected, approved are longer & higher skill)
                ("c1", "league", "vod1.mp4", "approved", 88.0, 32000, 10000, 42000, "Penta", json.dumps({"skill": 88, "funny": 50, "montage": 84, "viral": 82}), "standalone", "{}"),
                ("c2", "league", "vod1.mp4", "approved", 84.0, 30000, 100000, 130000, "Baron", json.dumps({"skill": 84, "funny": 55, "montage": 80, "viral": 78}), "standalone", "{}"),
                ("c3", "league", "vod1.mp4", "approved", 80.0, 29000, 101000, 130000, "Baron Dup", json.dumps({"skill": 82, "funny": 52, "montage": 79, "viral": 76}), "standalone", "{}"),
                ("c4", "league", "vod1.mp4", "rejected", 45.0, 18000, 200000, 218000, "Noise 1", json.dumps({"skill": 42, "funny": 62, "montage": 45, "viral": 44}), "compilation", "{}"),
                ("c5", "league", "vod1.mp4", "rejected", 42.0, 16000, 300000, 316000, "Noise 2", json.dumps({"skill": 40, "funny": 65, "montage": 40, "viral": 42}), "compilation", "{}"),
                ("c6", "league", "vod1.mp4", "rejected", 40.0, 17000, 400000, 417000, "Noise 3", json.dumps({"skill": 38, "funny": 60, "montage": 38, "viral": 40}), "skip", "{}"),
                # Valorant VOD (1 approved + 2 rejected)
                ("v1", "valorant", "vod2.mp4", "approved", 85.0, 25000, 50000, 75000, "Ace", json.dumps({"skill": 85, "funny": 45, "montage": 82, "viral": 80}), "standalone", "{}"),
                ("v2", "valorant", "vod2.mp4", "rejected", 48.0, 20000, 120000, 140000, "Buy phase", json.dumps({"skill": 45, "funny": 40, "montage": 42, "viral": 41}), "skip", "{}"),
                ("v3", "valorant", "vod2.mp4", "rejected", 44.0, 19000, 220000, 239000, "Idle", json.dumps({"skill": 40, "funny": 38, "montage": 40, "viral": 39}), "skip", "{}"),
            ]
            conn.executemany(
                "INSERT INTO clips VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            conn.commit()
            conn.close()

            ev = evaluate_local_vods(str(db_p))
            self.assertEqual(ev["vod_count"], 2)
            # vod1 had 3 approved but c2 & c3 overlap >0.7 -> 2 deduped GT; vod2 has 1 GT -> total 3 GT
            self.assertEqual(ev["total_gt"], 3)
            self.assertIn("league", ev["by_game"])
            self.assertIn("valorant", ev["by_game"])
            self.assertGreaterEqual(ev["tiou_02"], 99.0)
            self.assertGreaterEqual(ev["tiou_05"], 99.0)

            forensics = run_signal_diff_forensics(str(db_p), game_id="league")
            self.assertEqual(forensics["total_approved"], 3)
            self.assertEqual(forensics["total_rejected"], 3)
            self.assertGreater(forensics["feature_diffs"]["composite_score"]["delta_mean"], 30.0)
            self.assertGreater(forensics["feature_diffs"]["duration_ms"]["delta_mean"], 10_000.0)
            self.assertIn("standalone", forensics["format_recommendation"])

            proposal = propose_skill_update_from_forensics(forensics)
            self.assertTrue(proposal["requires_human_approval"])
            self.assertFalse(proposal["auto_applied"])
            self.assertEqual(proposal["status"], "proposed")
            patch = proposal["proposed_patch"]
            self.assertIn("clip_pre_pad_s", patch)
            lo, hi = _BOUNDS["clip_pre_pad_s"]
            self.assertTrue(lo <= patch["clip_pre_pad_s"] <= hi)
            if all(k in patch for k in _WEIGHT_KEYS):
                self.assertAlmostEqual(sum(patch[k] for k in _WEIGHT_KEYS), 1.0, places=3)


if __name__ == "__main__":
    unittest.main()
