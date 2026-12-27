"""Unit tests for `eval.trending_calibration` using standard `unittest.TestCase` (no pytest)."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Optional

import numpy as np

_SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(_SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(_SIDECAR_DIR))

from detection.game_skills import _BOUNDS as SKILL_BOUNDS, _WEIGHT_KEYS as SKILL_WEIGHT_KEYS
from eval.trending_calibration import (
    fetch_trending_twitch_benchmark,
    run_trending_calibration,
)


def _make_mock_vod_cache(cache_dir: Path) -> None:
    """Create two deterministic cached multi-format VOD feature JSONs (TikTok 9:16 + Long 16:9)."""
    rng = np.random.default_rng(1234)

    # 1. Short-form TikTok 9:16 (32s)
    n_short = 32
    rms_s = np.abs(rng.normal(0.010, 0.002, size=n_short)).astype(np.float32)
    voc_s = np.abs(rng.normal(0.30, 0.05, size=n_short)).astype(np.float32)
    flx_s = np.abs(rng.normal(0.15, 0.03, size=n_short)).astype(np.float32)
    rms_s[12:20] += 0.09
    voc_s[14:19] += 2.8
    flx_s[13:18] += 2.1
    short_vod = {
        "id": "mock_tiktok_league",
        "fmt": "tiktok_9x16",
        "game_id": "league",
        "duration_s": 32.0,
        "width": 1080,
        "height": 1920,
        "gt_peaks": [{"start_ms": 4000, "end_ms": 22000, "peak_ms": 16000, "intensity": 0.95}],
        "audio_peaks": [{"timestamp_ms": 16000, "confidence": 0.92}],
        "scene_cuts": [],
        "audio_1hz": {
            "duration_s": n_short,
            "rms_1hz": rms_s.tolist(),
            "vocal_1hz": voc_s.tolist(),
            "flux_1hz": flx_s.tolist(),
        },
    }
    (cache_dir / "mock_01_tiktok_features.json").write_text(json.dumps(short_vod), encoding="utf-8")

    # 2. Long-form 16:9 VOD (720s = 12 min, 2 clear GT highlights)
    n_long = 720
    rms_l = np.abs(rng.normal(0.011, 0.002, size=n_long)).astype(np.float32)
    voc_l = np.abs(rng.normal(0.32, 0.06, size=n_long)).astype(np.float32)
    flx_l = np.abs(rng.normal(0.18, 0.04, size=n_long)).astype(np.float32)
    gt_peaks = []
    audio_peaks = []
    for pk in (180, 520):
        rms_l[pk - 10 : pk + 6] += 0.11
        voc_l[pk - 4 : pk + 5] += 3.1
        flx_l[pk - 7 : pk + 4] += 2.4
        gt_peaks.append({
            "start_ms": (pk - 20) * 1000,
            "end_ms": (pk + 8) * 1000,
            "peak_ms": pk * 1000,
            "intensity": 0.91,
        })
        audio_peaks.append({"timestamp_ms": pk * 1000, "confidence": 0.95})

    long_vod = {
        "id": "mock_long_pubg",
        "fmt": "long_16x9",
        "game_id": "pubg",
        "duration_s": 720.0,
        "width": 1920,
        "height": 1080,
        "gt_peaks": gt_peaks,
        "audio_peaks": audio_peaks,
        "scene_cuts": [],
        "audio_1hz": {
            "duration_s": n_long,
            "rms_1hz": rms_l.tolist(),
            "vocal_1hz": voc_l.tolist(),
            "flux_1hz": flx_l.tolist(),
        },
    }
    (cache_dir / "mock_02_long_features.json").write_text(json.dumps(long_vod), encoding="utf-8")


def _make_mock_sqlite_db(db_path: Path) -> None:
    """Create a minimal read-compatible `gamepilot.db` with approved and rejected clips."""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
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
            );
            CREATE TABLE clip_feedback (
                clip_id TEXT,
                action TEXT,
                rating REAL,
                written_reason TEXT,
                feedback_at TEXT
            );
            """
        )
        rows = [
            ("c1", "league", "vid_a.mp4", "approved", 88.0, 0.9, "Baron Steal Outplay", "he stole baron!", '{"rubric_scores":{"action_tier":3}}', '{"skill":88,"funny":65,"montage":82,"viral":85}', 26000, 10000, 36000, "standalone", "2026-12-01T10:00:00Z"),
            ("c2", "league", "vid_a.mp4", "rejected", 34.0, 0.4, "Gray Death Screen", "", '{"visual_state":{"is_death_screen":true}}', '{"skill":25,"funny":20,"montage":20,"viral":22}', 30000, 50000, 80000, "skip", "2026-12-01T10:01:00Z"),
            ("c3", "league", "vid_a.mp4", "rejected", 41.0, 0.4, "Idle Queue", "", '{}', '{"skill":30,"funny":35,"montage":25,"viral":30}', 24000, 90000, 114000, "skip", "2026-12-01T10:02:00Z"),
            ("c4", "pubg", "vid_b.mp4", "approved", 86.0, 0.88, "1v3 Final Circle Spray", "lets go clutch!", '{"rubric_scores":{"clutch_tier":3}}', '{"skill":86,"funny":55,"montage":84,"viral":83}', 28000, 15000, 43000, "standalone", "2026-12-02T10:00:00Z"),
            ("c5", "pubg", "vid_b.mp4", "rejected", 39.0, 0.45, "Looting Building", "", '{}', '{"skill":32,"funny":28,"montage":30,"viral":29}', 35000, 60000, 95000, "skip", "2026-12-02T10:01:00Z"),
            ("c6", "pubg", "vid_b.mp4", "rejected", 44.0, 0.50, "Driving Jeep", "", '{}', '{"skill":38,"funny":35,"montage":34,"viral":32}', 32000, 110000, 142000, "skip", "2026-12-02T10:02:00Z"),
        ]
        conn.executemany(
            "INSERT INTO clips VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        for cid, _, _, status, *_ in rows:
            act = "approve" if status == "approved" else "reject"
            conn.execute(
                "INSERT INTO clip_feedback VALUES (?, ?, ?, ?, ?)",
                (cid, act, 5.0 if act == "approve" else 1.0, "unit test", "2026-12-02T12:00:00Z"),
            )
        conn.commit()
    finally:
        conn.close()


class TestTrendingCalibration(unittest.TestCase):
    def test_offline_fallback_schema_and_bounds(self) -> None:
        """Offline mode produces complete schema and strictly bounded calibration recommendations."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache_dir = tmp_path / "cache"
            cache_dir.mkdir()
            _make_mock_vod_cache(cache_dir)
            db_file = tmp_path / "mock_gp.db"
            _make_mock_sqlite_db(db_file)

            res = run_trending_calibration(
                db_path=str(db_file),
                game_id=None,
                channels=None,
                vod_cache_dirs=[str(cache_dir)],
                offline=True,
            )

        self.assertIn("trending_benchmark", res)
        self.assertIn("local_recreation", res)
        self.assertIn("calibration_recommendations", res)

        tb = res["trending_benchmark"]
        self.assertEqual(tb["source"], "offline_curated_fallback")
        self.assertFalse(tb["is_live"])
        self.assertGreaterEqual(tb["clip_count"], 10)

        pcts = tb["duration_percentiles_s"]
        self.assertLessEqual(pcts["min"], pcts["p10"])
        self.assertLessEqual(pcts["p10"], pcts["p25"])
        self.assertLessEqual(pcts["p25"], pcts["p50"])
        self.assertLessEqual(pcts["p50"], pcts["p75"])
        self.assertLessEqual(pcts["p75"], pcts["p90"])
        self.assertLessEqual(pcts["p90"], pcts["max"])

        lr = res["local_recreation"]
        self.assertEqual(lr["vod_count"], 2)
        self.assertEqual(lr["total_gt_highlights"], 3)
        self.assertGreaterEqual(lr["tiou_02"], 94.0)
        self.assertTrue(lr["holds_94_pct_all_formats"])
        self.assertTrue(lr["db_backtest_summary"]["available"])
        self.assertEqual(lr["db_backtest_summary"]["total_clips"], 6)

        rec = res["calibration_recommendations"]
        self.assertGreaterEqual(rec["target_dur_s"], 10.0)
        self.assertLessEqual(rec["target_dur_s"], 60.0)
        t_lo, t_hi = rec["target_dur_range_s"]
        self.assertGreaterEqual(t_lo, 10)
        self.assertLess(t_lo, t_hi)
        self.assertLessEqual(t_hi, 60)
        self.assertTrue(isinstance(rec["summary"], str) and len(rec["summary"]) > 10)
        self.assertGreaterEqual(lr["formats_evaluated"], 2)
        self.assertGreaterEqual(lr["duration_match_rate"], 0.0)
        self.assertLessEqual(lr["duration_match_rate"], 1.0)
        self.assertEqual(tb["sample_count"], tb["clip_count"])
        self.assertEqual(tb["median_duration_s"], pcts["p50"])

        pre_lo, pre_hi = SKILL_BOUNDS["clip_pre_pad_s"]
        post_lo, post_hi = SKILL_BOUNDS["clip_post_pad_s"]
        self.assertGreaterEqual(rec["pre_pad_s"], pre_lo)
        self.assertLessEqual(rec["pre_pad_s"], pre_hi)
        self.assertGreaterEqual(rec["post_pad_s"], post_lo)
        self.assertLessEqual(rec["post_pad_s"], post_hi)

        sw = rec["signal_weights"]
        for k in SKILL_WEIGHT_KEYS:
            self.assertIn(k, sw)
            self.assertGreaterEqual(sw[k], 0.05)
            self.assertLessEqual(sw[k], 0.75)
        self.assertAlmostEqual(sum(sw.values()), 1.0, places=3)
        self.assertTrue(rec["requires_human_approval"])
        self.assertFalse(rec["auto_applied"])

    def test_mocked_live_twitch_gql_fetcher_and_deduplication(self) -> None:
        """Mocked Twitch GQL responses classify channels vs categories, deduplicate clips, and calibrate."""
        calls: list[tuple[Optional[str], Optional[str]]] = []

        def _fake_fetcher(
            channel_login: Optional[str] = None,
            game_name: Optional[str] = None,
            first: int = 20,
            period: str = "LAST_WEEK",
            timeout_s: float = 8.0,
        ) -> dict[str, Any]:
            calls.append((channel_login, game_name))
            target = channel_login or game_name or "unknown"
            return {
                "ok": True,
                "source": "twitch_gql:mock",
                "clips": [
                    {
                        "id": "shared_viral_1",
                        "slug": "shared_viral_1",
                        "title": "INSANE 1v4 Baron clutch!",
                        "url": "https://clips.twitch.tv/shared_viral_1",
                        "viewCount": 54000,
                        "durationSeconds": 26,
                        "videoOffsetSeconds": 5400,
                        "broadcaster": "caedrel",
                    },
                    {
                        "id": f"unique_{target}",
                        "slug": f"unique_{target}",
                        "title": f"{target} PENTAKILL?!",
                        "url": f"https://clips.twitch.tv/unique_{target}",
                        "viewCount": 12500,
                        "durationSeconds": 22,
                        "videoOffsetSeconds": 3600,
                        "broadcaster": channel_login or "pro_player",
                    },
                ],
                "error": None,
            }

        res = run_trending_calibration(
            db_path="nonexistent_test_path.db",
            game_id="league",
            channels=["League of Legends", "caedrel"],
            vod_cache_dirs=[],
            offline=False,
            fetcher_fn=_fake_fetcher,
        )

        self.assertEqual(calls, [(None, "League of Legends"), ("caedrel", None)])
        tb = res["trending_benchmark"]
        self.assertEqual(tb["source"], "twitch_gql_live")
        self.assertTrue(tb["is_live"])
        # 2 targets * 2 clips each, with `shared_viral_1` deduplicated -> 3 unique clips
        self.assertEqual(tb["clip_count"], 3)
        self.assertEqual(tb["view_tiers"]["mega_viral_50k_plus"], 1)
        self.assertEqual(tb["view_tiers"]["viral_10k_50k"], 2)
        self.assertGreater(tb["viral_hook_stats"]["clutch_keyword_rate"], 0.5)
        self.assertEqual(res["local_recreation"]["source"], "synthetic_baseline")
        self.assertGreaterEqual(res["local_recreation"]["tiou_02"], 94.0)

    def test_network_failure_falls_back_gracefully(self) -> None:
        """When Twitch GQL fails (e.g., offline CI), fetch_trending_twitch_benchmark falls back without raising."""
        def _failing_fetcher(**_kwargs: Any) -> dict[str, Any]:
            return {"ok": False, "source": "twitch_gql", "clips": [], "error": "network unreachable"}

        tb = fetch_trending_twitch_benchmark(
            game_id="pubg",
            offline=False,
            fetcher_fn=_failing_fetcher,
        )
        self.assertEqual(tb["source"], "offline_curated_fallback")
        self.assertFalse(tb["is_live"])
        self.assertGreater(tb["clip_count"], 0)
        self.assertTrue(all(not t["ok"] for t in tb["targets_queried"]))


if __name__ == "__main__":
    unittest.main()
