"""Comprehensive unit tests for GamePilot v3.5.6 Sidecar Sensors & Temporal Segmentation."""
from __future__ import annotations

import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np
import soundfile as sf

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))


class VisualStateTests(unittest.TestCase):
    def test_gray_death_screen_vs_colorful_gameplay(self):
        from detection.visual_state import analyze_frames_visual_state

        # Gray desaturated death screen frames (S == 0 in HSV)
        gray_frames = [np.full((180, 320, 3), 110, dtype=np.uint8) for _ in range(6)]
        res_gray = analyze_frames_visual_state(gray_frames)
        self.assertTrue(res_gray["is_death_screen"])
        self.assertGreaterEqual(res_gray["gray_death_ratio"], 0.99)
        self.assertLess(res_gray["hsv_saturation_mean"], 5.0)
        self.assertTrue(res_gray["is_static_lobby"])
        self.assertGreaterEqual(res_gray["static_lobby_ratio"], 0.99)

        # Vibrant colorful gameplay frames (high saturation BGR)
        color_frames = []
        for i in range(6):
            frame = np.zeros((180, 320, 3), dtype=np.uint8)
            frame[:, :] = (30, 180, 220)  # vivid orange-gold in BGR
            # Moving bright block in center so it's also not static
            x0 = 60 + i * 24
            frame[50:130, x0 : x0 + 40] = (240, 40, 40)
            color_frames.append(frame)

        res_color = analyze_frames_visual_state(color_frames)
        self.assertFalse(res_color["is_death_screen"])
        self.assertEqual(res_color["gray_death_ratio"], 0.0)
        self.assertGreater(res_color["hsv_saturation_mean"], 120.0)
        self.assertFalse(res_color["is_static_lobby"])
        self.assertGreater(res_color["center_motion_score"], res_color["hud_edge_motion_score"])
        self.assertGreater(res_color["center_vs_hud_flow_ratio"], 1.0)

    def test_red_damage_vignette_and_missing_video_fallback(self):
        from detection.visual_state import analyze_clip_visual_state, analyze_frames_visual_state

        red_border = np.full((180, 320, 3), 80, dtype=np.uint8)
        red_border[:24, :] = (10, 10, 240)
        red_border[-24:, :] = (10, 10, 240)
        red_border[:, :40] = (10, 10, 240)
        red_border[:, -40:] = (10, 10, 240)

        neutral = np.full((180, 320, 3), 80, dtype=np.uint8)
        res_red = analyze_frames_visual_state([red_border, red_border])
        res_neutral = analyze_frames_visual_state([neutral, neutral])
        self.assertGreater(res_red["red_damage_vignette"], 0.7)
        self.assertEqual(res_neutral["red_damage_vignette"], 0.0)

        missing = analyze_clip_visual_state("nonexistent_video_file.mp4", 0, 10000)
        self.assertEqual(missing["sampled_frames"], 0)
        self.assertFalse(missing["is_death_screen"])
        self.assertFalse(missing["is_static_lobby"])


class FourZoneHudOcrTests(unittest.TestCase):
    def test_chat_excluded_killing_spree_never_boosts_and_player_hud_death_screen(self):
        from detection.ocr import classify_zone_ocr_texts

        # Classic Fiora false-positive case: enemy killing spree in chat + BACK IN 18 & 0/3202 in player_hud
        flags = classify_zone_ocr_texts({
            "chat_excluded": "Bubblenug11 (Cho'Gath) is on a killing spree!",
            "player_hud": "BACK IN 18   0/3202   Death Recap",
            "killfeed": "",
            "center_banner": "",
        })
        self.assertTrue(flags["chat_only_kill_ignored"])
        self.assertFalse(flags["is_highlight_banner"])
        self.assertEqual(flags["highlight_hits"], [])
        self.assertTrue(flags["is_death_screen"])
        self.assertIn("back_in_timer", flags["death_hits"])
        self.assertIn("zero_hp", flags["death_hits"])
        self.assertIn("death_recap", flags["death_hits"])
        self.assertIn("[PLAYER_HUD]", flags["text"])
        self.assertNotIn("Bubblenug11", flags["text"])

        # True killfeed banner IS boosted
        pos_flags = classify_zone_ocr_texts({
            "killfeed": "DOUBLE KILL",
            "player_hud": "ALIVE 2400/2400",
            "chat_excluded": "gg ez",
        })
        self.assertTrue(pos_flags["is_highlight_banner"])
        self.assertFalse(pos_flags["is_death_screen"])
        self.assertFalse(pos_flags["chat_only_kill_ignored"])
        self.assertIn("double kill", pos_flags["highlight_hits"])
        self.assertIn("[KILLFEED] DOUBLE KILL", pos_flags["text"])
        self.assertIn("[PLAYER_HUD] ALIVE 2400/2400", pos_flags["text"])

        # Eliminated by enemy is death screen, not positive highlight
        elim_flags = classify_zone_ocr_texts({"center_banner": "YOU DIED - Eliminated by EnemySniper"})
        self.assertTrue(elim_flags["is_death_screen"])
        self.assertFalse(elim_flags["is_highlight_banner"])

    def test_preprocess_hud_roi_upscales_and_inverts(self):
        from detection.ocr import preprocess_hud_roi

        crop = np.full((40, 100, 3), 40, dtype=np.uint8)
        crop[10:30, 20:80] = 220
        normal, inverted = preprocess_hud_roi(crop)
        self.assertEqual(normal.shape, (100, 250, 3))
        self.assertEqual(inverted.shape, (100, 250, 3))
        self.assertTrue(np.array_equal(inverted, cv2.bitwise_not(normal)))

    def test_extract_clip_hud_ocr_real_png_four_zone_and_rationale_preservation(self):
        from detection.ocr import _extract_rapidocr_text, extract_clip_hud_ocr, resolve_hud_roi_zones

        custom_zones = resolve_hud_roi_zones({"hud_roi_zones": {"killfeed": [0.55, 0.0, 1.0, 0.30]}})
        self.assertEqual(custom_zones["killfeed"], (0.55, 0.0, 1.0, 0.30))
        self.assertIn("chat_excluded", custom_zones)

        # RapidOCR v3 object and v1 tuple normalization
        class _V3Res:
            txts = ["PENTAKILL", "ACE"]

        self.assertEqual(_extract_rapidocr_text(_V3Res()), "PENTAKILL ACE")
        self.assertEqual(_extract_rapidocr_text(([[None, "HEADSHOT", 0.98]], 0.02)), "HEADSHOT")

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            dummy_frame = np.full((360, 640, 3), 90, dtype=np.uint8)

            def _write_real_png(_video_path, frame_requests, out_dir, **_kwargs):
                out = {}
                for _ts, tag in frame_requests:
                    p = out_dir / f"{tag}.png"
                    cv2.imwrite(str(p), dummy_frame)
                    out[tag] = str(p)
                return out

            def _zone_ocr(paths, **_kwargs):
                res = {}
                for p in paths:
                    if "__chat_excluded__norm" in p:
                        res[p] = "Bubblenug11 is on a killing spree!"
                    elif "__player_hud__norm" in p:
                        res[p] = "BACK IN 18 0/3202"
                    else:
                        res[p] = ""
                return res

            clips = [{
                "start_time_ms": 1000,
                "end_time_ms": 11000,
                "timestamp_ms": 6000,
                "duration_ms": 10000,
                "signals": ["audio"],
                "transcript": "bro what",
                "mood_scores": {"skill": 60, "funny": 55, "montage": 50, "viral": 58},
                "composite_score": 60.0,
            }]

            with mock.patch("detection.ocr._extract_frames_to_png", side_effect=_write_real_png), \
                 mock.patch("detection.ocr._run_local_ocr_batch", side_effect=_zone_ocr):
                out = extract_clip_hud_ocr(str(td_path / "fake.mp4"), clips)

            self.assertTrue(out[0]["ocr_flags"]["chat_only_kill_ignored"])
            self.assertTrue(out[0]["ocr_flags"]["is_death_screen"])
            self.assertFalse(out[0]["ocr_flags"]["is_highlight_banner"])
            # Score must NOT have been boosted by enemy chat killing spree
            self.assertEqual(out[0]["composite_score"], 60.0)
            rationale = json.loads(out[0]["rationale"])
            self.assertTrue(rationale["ocr_flags"]["is_death_screen"])
            self.assertIn("[PLAYER_HUD]", rationale["ocr_text"])


class ProsodyTests(unittest.TestCase):
    def test_laughter_bursts_vs_flat_tone_and_wav_extraction(self):
        from detection.prosody import compute_prosody_from_samples, extract_clip_prosody

        sr = 16000
        dur_s = 2.0
        t = np.linspace(0.0, dur_s, int(sr * dur_s), endpoint=False, dtype=np.float32)

        # Flat sustained monotone (constant 200 Hz sine, constant amplitude)
        flat_tone = 0.5 * np.sin(2.0 * np.pi * 200.0 * t).astype(np.float32)
        res_flat = compute_prosody_from_samples(
            flat_tone,
            sr,
            transcript="",
            yamnet_model_path=Path("nonexistent_yamnet.onnx"),
        )

        # Bursty laughter-like signal: 5 crisp bursts with rising/falling pitch modulation
        envelope = np.zeros_like(t)
        freq = np.full_like(t, 200.0)
        for k in range(5):
            s = int((0.10 + k * 0.36) * sr)
            e = int((0.24 + k * 0.36) * sr)
            envelope[s:e] = 0.85
            freq[s:e] = 170.0 + k * 45.0
        phase = 2.0 * np.pi * np.cumsum(freq) / float(sr)
        laughter_sig = (envelope * np.sin(phase)).astype(np.float32)

        res_laugh = compute_prosody_from_samples(
            laughter_sig,
            sr,
            transcript="hahaha oh my god no way bro",
            yamnet_model_path=Path("nonexistent_yamnet.onnx"),
        )

        self.assertAlmostEqual(res_flat["f0_median_hz"], 200.0, delta=8.0)
        self.assertLess(res_flat["burst_energy_ratio"], 0.15)
        self.assertGreater(res_laugh["burst_energy_ratio"], 0.55)
        self.assertGreater(res_laugh["burst_energy_ratio"], res_flat["burst_energy_ratio"] + 0.4)
        self.assertGreater(res_laugh["f0_iqr_hz"], res_flat["f0_iqr_hz"] + 20.0)
        self.assertGreater(res_laugh["excitement_score"], res_flat["excitement_score"] + 0.25)
        self.assertAlmostEqual(res_laugh["speech_rate_wps"], 3.5, delta=0.1)
        self.assertEqual(res_laugh["laughter_prob"], 0.0)
        self.assertEqual(res_laugh["cheering_prob"], 0.0)

        # Verify file-based extraction via soundfile
        with tempfile.TemporaryDirectory() as td:
            wav_path = str(Path(td) / "test.wav")
            sf.write(wav_path, laughter_sig, sr)
            res_wav = extract_clip_prosody(wav_path, 0, 2000, transcript="no way let's go")
            self.assertGreater(res_wav["burst_energy_ratio"], 0.55)
            self.assertGreater(res_wav["speech_rate_wps"], 1.5)


class ClusteringTemporalTests(unittest.TestCase):
    def test_bisect_find_overlapping_intervals(self):
        from detection.clustering import find_overlapping_intervals

        intervals = [
            {"start_ms": 0, "end_ms": 2000, "id": 0},
            {"start_ms": 3000, "end_ms": 5000, "id": 1},
            {"start_ms": 4500, "end_ms": 8000, "id": 2},
            {"start_ms": 10000, "end_ms": 12000, "id": 3},
            {"start_ms": 20000, "end_ms": 25000, "id": 4},
        ]
        hits = find_overlapping_intervals(intervals, 4000, 10500)
        self.assertEqual([h["id"] for h in hits], [1, 2, 3])

        # Tuple intervals work too
        tuples = [(0, 1000), (2000, 4000), (5000, 6000)]
        self.assertEqual(find_overlapping_intervals(tuples, 3500, 5200), [(2000, 4000), (5000, 6000)])
        self.assertEqual(find_overlapping_intervals(tuples, 7000, 8000), [])

    def test_pelt_changepoints_and_boundary_snapping(self):
        from detection.clustering import detect_pelt_changepoints, snap_window_to_boundaries

        # 60s of 6-channel 1 Hz signal with sharp regime changes at t=20 and t=40
        mat = np.zeros((60, 6), dtype=np.float64)
        mat[20:40, 0] = 4.0  # audio_z burst
        mat[20:40, 1] = 3.5  # vocal_excitement
        mat[20:40, 2] = 3.0  # flow_action

        cps = detect_pelt_changepoints(mat, penalty=3.0, min_size=3)
        self.assertEqual(cps, [20, 40])

        # Constant signal -> no changepoints
        flat = np.ones((30, 6), dtype=np.float64)
        self.assertEqual(detect_pelt_changepoints(flat, penalty=3.0, min_size=3), [])

        # Boundary snapping prefers nearby changepoint / Whisper sentence edge
        segs = [{"start": 19.2, "end": 22.0, "text": "watch this"}, {"start": 38.0, "end": 41.2, "text": "lets go"}]
        s_ms, e_ms = snap_window_to_boundaries(
            start_ms=18500,
            end_ms=42500,
            changepoints_ms=[20000, 40000],
            transcript_segments=segs,
            duration_ms=60000,
            max_snap_ms=3000,
        )
        self.assertEqual(s_ms, 19200)
        self.assertEqual(e_ms, 41200)

    def test_soft_nms_clips_decays_overlapping_and_keeps_disjoint(self):
        from detection.clustering import soft_nms_clips

        clips = [
            {"id": "top", "start_time_ms": 10000, "end_time_ms": 20000, "composite_score": 85.0, "confidence": 0.9},
            # 80% overlap -> tIoU = 8000 / 12000 = 0.6667 -> decay = exp(-(0.6667^2)/0.5) ≈ 0.411
            {"id": "overlap", "start_time_ms": 12000, "end_time_ms": 22000, "composite_score": 70.0, "confidence": 0.8},
            # Nearly identical duplicate with low score -> decays below threshold 15.0
            {"id": "dup_low", "start_time_ms": 10000, "end_time_ms": 20000, "composite_score": 40.0, "confidence": 0.6},
            # Disjoint clip -> untouched
            {"id": "disjoint", "start_time_ms": 50000, "end_time_ms": 60000, "composite_score": 65.0, "confidence": 0.85},
        ]

        kept = soft_nms_clips(clips, sigma=0.5, score_threshold=15.0)
        by_id = {c["id"]: c for c in kept}
        self.assertIn("top", by_id)
        self.assertIn("disjoint", by_id)
        self.assertIn("overlap", by_id)
        self.assertNotIn("dup_low", by_id)

        expected_overlap = round(70.0 * math.exp(-((8000.0 / 12000.0) ** 2) / 0.5), 3)
        self.assertAlmostEqual(by_id["overlap"]["composite_score"], expected_overlap, places=2)
        self.assertEqual(by_id["disjoint"]["composite_score"], 65.0)

    def test_cluster_candidates_preserves_structured_rationale_offline(self):
        from detection.clustering import cluster_candidates

        raw = [
            {
                "timestamp_ms": 15000,
                "signal": "audio",
                "type": "audio_peak",
                "label": "Peak (-8.2 dB)",
                "confidence": 0.85,
                "ocr_text": "[KILLFEED] DOUBLE KILL",
                "ocr_flags": {"is_highlight_banner": True, "is_death_screen": False},
                "visual_state": {"gray_death_ratio": 0.0, "is_death_screen": False},
            }
        ]
        telemetry = [
            {"timestamp_ms": 15500, "source": "medal", "event_type": "kill", "label": "Double Kill"}
        ]
        clips = cluster_candidates(
            raw,
            transcript_segments=[{"start": 14.0, "end": 17.0, "text": "double kill let's go"}],
            duration_ms=60000,
            telemetry_events=telemetry,
        )
        self.assertEqual(len(clips), 1)
        self.assertIsNotNone(clips[0]["rationale"])
        rat = json.loads(clips[0]["rationale"])
        self.assertEqual(rat["ocr_text"], "[KILLFEED] DOUBLE KILL")
        self.assertTrue(rat["ocr_flags"]["is_highlight_banner"])
        self.assertFalse(rat["visual_state"]["is_death_screen"])
        self.assertEqual(len(rat["telemetry_events"]), 1)
        self.assertEqual(len(rat["medal_events"]), 1)


if __name__ == "__main__":
    unittest.main()
