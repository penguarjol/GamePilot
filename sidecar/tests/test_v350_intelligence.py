from __future__ import annotations

import asyncio
import base64
import json
import math
import sys
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from detection import audio, clustering, composite, game_skills, gpu_gate, llm_scorer, scene, whisper_detect


def _write_wav(path: Path, samples: np.ndarray, sr: int = 16000) -> Path:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def _make_synthetic_video(path: Path, duration_s: float = 16.0, fps: float = 10.0, burst_window: tuple[float, float] = (6.0, 10.0)) -> Path:
    import cv2

    width, height = 640, 360
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, fps, (width, height))
    assert writer.isOpened(), f"Could not open VideoWriter for {path}"
    total_frames = int(duration_s * fps)
    try:
        for i in range(total_frames):
            t = i / fps
            frame = np.full((height, width, 3), 24, dtype=np.uint8)
            if burst_window[0] <= t <= burst_window[1]:
                # High-contrast alternating motion across frames during the burst
                val = 235 if (i % 2 == 0) else 40
                x0 = int((i * 47) % (width - 160))
                y0 = int((i * 29) % (height - 120))
                frame[y0:y0 + 120, x0:x0 + 160] = val
                if i % 3 == 0:
                    frame[:, :width // 2] = 220
            writer.write(frame)
    finally:
        writer.release()
    return path


class GameSkillsTests(unittest.TestCase):
    def test_parse_game_skill_clamps_bounds_and_normalizes_weights(self):
        md = """---
game_id: League Of Legends
game_name: League of Legends
genre: moba
version: 0
audio_threshold_db: -42.0
audio_min_gap_s: 0.5
max_raw_peaks_per_10m: 999
audio_weight: 2.0
motion_weight: 6.0
scene_weight: 1.0
reaction_weight: 1.0
clip_pre_pad_s: 99.0
clip_post_pad_s: 0.1
max_clips_per_30m: 100
kill_keywords: ["Pentakill", "Baron Steal", "pentakill"]
fail_keywords: ['missed smite', 'throw']
hype_keywords:
  - insane
  - clip that
---
# League Rubric
Prioritize decisive teamfights.
"""
        parsed = game_skills.parse_game_skill(md)
        self.assertEqual(parsed["game_id"], "league-of-legends")
        self.assertEqual(parsed["version"], 1)
        self.assertEqual(parsed["audio_threshold_db"], -24.0)
        self.assertEqual(parsed["audio_min_gap_s"], 3.0)
        self.assertEqual(parsed["max_raw_peaks_per_10m"], 35)
        self.assertEqual(parsed["clip_pre_pad_s"], 14.0)
        self.assertEqual(parsed["clip_post_pad_s"], 2.0)
        self.assertEqual(parsed["max_clips_per_30m"], 24)

        w_sum = parsed["audio_weight"] + parsed["motion_weight"] + parsed["scene_weight"] + parsed["reaction_weight"]
        self.assertAlmostEqual(w_sum, 1.0, places=3)
        self.assertAlmostEqual(parsed["motion_weight"], 0.6, places=2)
        self.assertEqual(parsed["kill_keywords"], ["pentakill", "baron steal"])
        self.assertEqual(parsed["fail_keywords"], ["missed smite", "throw"])
        self.assertEqual(parsed["hype_keywords"], ["insane", "clip that"])
        self.assertIn("Prioritize decisive teamfights", parsed["body"])

    def test_presets_differentiate_tft_league_pubg_tarkov_cs2_sandbox(self):
        tft = game_skills.get_preset_game_skill("tft")["parsed"]
        league = game_skills.get_preset_game_skill("league")["parsed"]
        pubg = game_skills.get_preset_game_skill("pubg")["parsed"]
        tarkov = game_skills.get_preset_game_skill("tarkov")["parsed"]
        cs2 = game_skills.get_preset_game_skill("cs2")["parsed"]
        mc = game_skills.get_preset_game_skill("minecraft")["parsed"]
        generic = game_skills.get_preset_game_skill("unknown-indie-game")["parsed"]

        self.assertEqual(tft["genre"], "auto_battler")
        self.assertAlmostEqual(tft["motion_weight"], 0.05, places=2)
        self.assertAlmostEqual(tft["reaction_weight"], 0.55, places=2)
        self.assertIn("3-star", tft["kill_keywords"])
        self.assertIn("cashout", tft["kill_keywords"])
        self.assertIn("1 hp", tft["kill_keywords"])

        self.assertEqual(league["genre"], "moba")
        self.assertAlmostEqual(league["motion_weight"], 0.40, places=2)
        self.assertEqual(league["audio_threshold_db"], -13.5)
        self.assertEqual(league["audio_min_gap_s"], 6.0)
        self.assertIn("baron", league["kill_keywords"])

        self.assertEqual(pubg["genre"], "battle_royale")
        self.assertIn("chicken dinner", pubg["kill_keywords"])
        self.assertIn("snipe", pubg["kill_keywords"])

        self.assertEqual(tarkov["genre"], "extraction")
        self.assertLess(tarkov["audio_threshold_db"], league["audio_threshold_db"])
        self.assertIn("extract", tarkov["kill_keywords"])

        self.assertEqual(cs2["genre"], "fps")
        self.assertIn("ace", cs2["kill_keywords"])

        self.assertEqual(mc["genre"], "sandbox_coop")
        self.assertIn("karma", mc["hype_keywords"])

        self.assertEqual(generic["genre"], "generic")

    def test_generate_game_skill_offline_and_mocked_ollama(self):
        benchmark = {
            "median_duration_s": 18,
            "top_hooks": ["Wait for the 1v4", "Watch the Baron smite"],
            "hashtags": ["#leagueoflegends", "#pentakill"],
        }
        offline = game_skills.generate_game_skill("league", ollama_url=None, viral_benchmark=benchmark)
        self.assertEqual(offline["source"], "preset")
        self.assertIn("## Live Viral Pulse", offline["markdown"])
        self.assertIn("#pentakill", offline["markdown"])

        fake_ollama_md = """---
game_id: tft
game_name: Teamfight Tactics
genre: auto_battler
version: 9
audio_threshold_db: -30.0
audio_min_gap_s: 5.0
max_raw_peaks_per_10m: 15
audio_weight: 0.25
motion_weight: 0.05
scene_weight: 0.10
reaction_weight: 0.60
clip_pre_pad_s: 10.0
clip_post_pad_s: 6.0
max_clips_per_30m: 9
kill_keywords: ["3-star", "cashout", "prismatic"]
fail_keywords: ["8th", "mortdogged"]
hype_keywords: ["we hit", "no way"]
---
# Teamfight Tactics Clip Skill
Custom Ollama rubric emphasizing rolldowns and 1 HP clutches.
"""
        with (
            patch.object(llm_scorer, "_check_ollama_model", return_value="qwen3:8b"),
            patch.object(game_skills, "_call_ollama_text", return_value=fake_ollama_md),
        ):
            online = game_skills.generate_game_skill(
                "tft", "Teamfight Tactics", ollama_url="http://localhost:11434", viral_benchmark=benchmark
            )
        self.assertEqual(online["source"], "ollama")
        self.assertEqual(online["parsed"]["version"], 1)  # Always starts at v1
        self.assertEqual(online["parsed"]["audio_threshold_db"], -24.0)  # Clamped
        self.assertIn("Custom Ollama rubric", online["markdown"])
        self.assertIn("## Live Viral Pulse", online["markdown"])

    def test_evolve_game_skill_heuristic_and_mocked_ollama(self):
        base = game_skills.get_preset_game_skill("league")["markdown"]
        fb = {
            "signal_weights": {"audio_scale": 0.70, "motion_scale": 1.30, "reaction_scale": 1.10},
            "rejected_examples": [{"title": "Random scream", "written_reason": "Just loud noise, too long"}],
            "approved_examples": [{"title": "Baron steal 1v3", "written_reason": "Clean outplay"}],
        }
        res_h = game_skills.evolve_game_skill("league", base, fb, ollama_url=None)
        self.assertEqual(res_h["source"], "heuristic")
        self.assertEqual(res_h["version"], 2)
        self.assertEqual(res_h["parsed"]["version"], 2)
        self.assertIn("## Learned Creator Preferences", res_h["markdown"])
        self.assertGreater(res_h["parsed"]["audio_threshold_db"], -13.5)
        self.assertGreater(res_h["parsed"]["motion_weight"], 0.40)

        # Evolving again replaces Learned Creator Preferences cleanly instead of duplicating
        fake_json = json.dumps({
            "frontmatter": {"audio_threshold_db": -12.0, "motion_weight": 0.48, "audio_weight": 0.14, "scene_weight": 0.13, "reaction_weight": 0.25},
            "learned_preferences_md": "- Strongly prefer clean teamfight outplays over isolated yelling.",
            "changes_summary": "Boosted motion weight and tightened audio floor.",
        })
        with (
            patch.object(llm_scorer, "_check_ollama_model", return_value="qwen3:8b"),
            patch.object(game_skills, "_call_ollama_text", return_value=fake_json),
        ):
            res_o = game_skills.evolve_game_skill("league", res_h["markdown"], fb, ollama_url="http://localhost:11434")
        self.assertEqual(res_o["source"], "ollama")
        self.assertEqual(res_o["version"], 3)
        self.assertEqual(res_o["markdown"].count("## Learned Creator Preferences"), 1)
        self.assertIn("Boosted motion weight", res_o["changes_summary"])


class AudioAndMotionIntelligenceTests(unittest.TestCase):
    def test_multitrack_ignores_muted_track_and_builds_normalized_whisper_mix(self):
        sr = 16000
        dur_s = 20.0
        n = int(sr * dur_s)
        t_burst = np.arange(int(sr * 0.5), dtype=np.float32) / sr
        tone = np.sin(2.0 * math.pi * 440.0 * t_burst)

        # Track 0: muted game audio (pure silence + microscopic floor noise < 1e-4)
        track0 = np.zeros(n, dtype=np.float32)

        # Track 1: quiet mic audio (low ambient, distinct spike at 5.0s)
        track1 = np.full(n, 0.002, dtype=np.float32)
        track1[int(sr * 5.0):int(sr * 5.5)] = 0.06 * tone

        # Track 2: louder Discord track (spike at 14.0s)
        track2 = np.full(n, 0.015, dtype=np.float32)
        track2[int(sr * 14.0):int(sr * 14.5)] = 0.75 * tone

        with tempfile.TemporaryDirectory() as tmp:
            p0 = _write_wav(Path(tmp) / "track_0.wav", track0, sr)
            p1 = _write_wav(Path(tmp) / "track_1.wav", track1, sr)
            p2 = _write_wav(Path(tmp) / "track_2.wav", track2, sr)
            mix_p = Path(tmp) / "whisper_mix.wav"

            res = audio.analyze_multitrack_wavs([p0, p1, p2], duration_s=dur_s, mix_out_path=mix_p, min_gap_s=4.0)

            self.assertEqual(res["muted_tracks"], [0])
            self.assertEqual(res["active_tracks"], [1, 2])
            self.assertFalse(res["all_muted"])
            self.assertTrue(mix_p.exists())
            self.assertEqual(res["whisper_wav"], str(mix_p))

            # Peaks should come from BOTH Track 1 (~5s) and Track 2 (~14s) and NEVER Track 0
            peak_tracks = {p["track_index"] for p in res["peaks"]}
            self.assertNotIn(0, peak_tracks)
            self.assertIn(1, peak_tracks)
            self.assertIn(2, peak_tracks)

            # Verify Whisper mix normalized the quiet Track 1 spike to be clearly audible
            mix_samples, _ = audio._load_mono_pcm16(mix_p)
            t1_window_rms = float(np.sqrt(np.mean(mix_samples[int(sr * 5.0):int(sr * 5.5)] ** 2)))
            self.assertGreater(t1_window_rms, 0.12)

    def test_adaptive_zscore_prominence_cap_limits_peak_flood(self):
        sr = 16000
        dur_s = 120.0  # 2 minutes
        n = int(sr * dur_s)
        rng = np.random.default_rng(42)
        samples = (rng.normal(0.0, 0.02, size=n)).astype(np.float32)
        t_burst = np.arange(int(sr * 0.35), dtype=np.float32) / sr
        base_tone = np.sin(2.0 * math.pi * 520.0 * t_burst)

        # Inject 14 bursts every 8 seconds with varying heights
        for i in range(14):
            pos = int(sr * (5.0 + i * 8.0))
            amp = 0.25 + (i % 5) * 0.16  # Peak heights vary so top standout ones rank highest
            samples[pos:pos + len(base_tone)] = amp * base_tone

        with tempfile.TemporaryDirectory() as tmp:
            wav_p = _write_wav(Path(tmp) / "many.wav", samples, sr)
            # max_peaks_per_10m=15 over 120s (0.2 * 10m) => cap = ceil(3.0) = 3 peaks
            res = audio.detect_audio_peaks(
                str(wav_p),
                threshold_db=-20.0,
                wav_path=wav_p,
                duration_s=dur_s,
                min_gap_s=5.0,
                max_peaks_per_10m=15,
                use_adaptive_zscore=True,
            )
            self.assertLessEqual(len(res["peaks"]), 3)
            self.assertGreaterEqual(len(res["peaks"]), 2)
            # Chronologically ordered
            ts_list = [p["timestamp_ms"] for p in res["peaks"]]
            self.assertEqual(ts_list, sorted(ts_list))

            # Pure silence returns muted=True and 0 peaks
            silent_p = _write_wav(Path(tmp) / "silent.wav", np.zeros(sr * 5, dtype=np.float32), sr)
            s_res = audio.detect_audio_peaks(str(silent_p), wav_path=silent_p, duration_s=5.0)
            self.assertEqual(s_res["peaks"], [])
            self.assertTrue(s_res["muted"])

    def test_detect_visual_motion_bursts_finds_action_in_muted_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            vid = _make_synthetic_video(Path(tmp) / "muted_action.mp4", duration_s=18.0, fps=10.0, burst_window=(7.0, 11.0))
            bursts = scene.detect_visual_motion_bursts(str(vid), duration_s=18.0, sample_interval_s=1.0)
            self.assertGreaterEqual(len(bursts), 1)
            b = bursts[0]
            self.assertEqual(b["signal"], "motion")
            self.assertEqual(b["type"], "motion_burst")
            self.assertGreaterEqual(b["confidence"], 0.65)
            self.assertLessEqual(b["confidence"], 0.90)
            self.assertGreaterEqual(b["timestamp_ms"], 6000)
            self.assertLessEqual(b["timestamp_ms"], 12500)


class ClusteringAndScorerIntelligenceTests(unittest.TestCase):
    def test_two_second_hook_trimming_removes_dead_air(self):
        # First signal at 100s, pre_pad=10s -> naive start 90s.
        # Speech starts at 98.5s -> hook trim should move start to ~96.5s (<= 2.5s before speech!)
        raw = [
            {"timestamp_ms": 100_000, "signal": "audio", "type": "audio_peak", "label": "Audio peak (-6.0 dB)", "confidence": 0.9},
            {"timestamp_ms": 103_000, "signal": "whisper", "type": "reaction", "label": "insane", "confidence": 0.9, "strong_reaction": True},
        ]
        segs = [
            {"start": 98.5, "end": 104.0, "text": "Wait watch this insane outplay!"},
        ]
        clips = clustering.cluster_candidates(
            raw,
            transcript_segments=segs,
            duration_ms=300_000,
            pre_pad_ms=10_000,
            post_pad_ms=6_000,
            min_clip_ms=8_000,
        )
        self.assertEqual(len(clips), 1)
        c = clips[0]
        lead_before_speech_ms = 98_500 - c["start_time_ms"]
        self.assertLessEqual(lead_before_speech_ms, 2500)
        self.assertGreaterEqual(lead_before_speech_ms, 1500)
        self.assertGreaterEqual(c["duration_ms"], 8_000)

    def test_telemetry_anchor_fusion_and_learned_signal_weights(self):
        # Single telemetry event on a 30-min VOD is preserved as high-confidence anchor
        tel = [{"timestamp_ms": 900_000, "event_type": "BaronKill", "label": "Baron Steal"}]
        clips = clustering.cluster_candidates(
            raw_candidates=[],
            transcript_segments=[{"start": 899.0, "end": 903.0, "text": "We stole Baron let's go!"}],
            duration_ms=1_800_000,
            telemetry_events=tel,
        )
        self.assertEqual(len(clips), 1)
        c = clips[0]
        self.assertIn("telemetry", c["signal"])
        self.assertGreaterEqual(c["confidence"], 0.90)
        self.assertEqual(c["telemetry_events"][0]["label"], "Baron Steal")

        # Verify learned signal_weights scaling meaningfully lowers score when audio is downweighted + negative bias
        raw_pair = [
            {"timestamp_ms": 500_000, "signal": "audio", "type": "audio_peak", "label": "Audio peak (-10.0 dB)", "confidence": 0.85},
            {"timestamp_ms": 501_000, "signal": "whisper", "type": "reaction", "label": "clutch", "confidence": 0.82, "strong_reaction": True},
        ]
        segs = [{"start": 499.0, "end": 504.0, "text": "Oh my god clutch play!"}]
        base_clips = clustering.cluster_candidates(raw_pair, transcript_segments=segs, duration_ms=1_200_000)
        penalized_clips = clustering.cluster_candidates(
            raw_pair,
            transcript_segments=segs,
            duration_ms=1_200_000,
            feedback_context={
                "signal_weights": {
                    "audio_scale": 0.55,
                    "reaction_scale": 0.65,
                    "motion_scale": 0.70,
                    "score_bias": -10.0,
                    "standalone_bar_shift": 12.0,
                }
            },
        )
        self.assertLess(penalized_clips[0]["composite_score"], base_clips[0]["composite_score"])

        # TFT preset skill allows low-motion clips to score well on reaction keywords
        tft_skill = game_skills.get_preset_game_skill("tft")["parsed"]
        tft_clips = clustering.cluster_candidates(
            [
                {"timestamp_ms": 600_000, "signal": "audio", "type": "audio_peak", "label": "Audio peak (-12.0 dB)", "confidence": 0.88},
                {"timestamp_ms": 601_000, "signal": "whisper", "type": "reaction", "label": "we hit", "confidence": 0.92, "strong_reaction": True},
            ],
            transcript_segments=[{"start": 599.0, "end": 604.0, "text": "No way we hit 3-star 5-cost on 1 hp cashout!"}],
            duration_ms=1_800_000,
            game_skill=tft_skill,
        )
        self.assertGreaterEqual(tft_clips[0]["composite_score"], 72.0)

    def test_vision_keyframes_prompt_composition_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            vid = _make_synthetic_video(Path(tmp) / "vision_clip.mp4", duration_s=10.0, fps=10.0)
            frames = llm_scorer._extract_clip_keyframes_b64(str(vid), 1000, 5000, 9000, max_width=512)
            self.assertEqual(len(frames), 3)
            # Verify each entry is valid JPEG base64
            for b64 in frames:
                raw_bytes = base64.b64decode(b64)
                self.assertEqual(raw_bytes[:2], b"\xff\xd8")

            # Verify _detect_vision_model inspects /api/tags
            with patch.object(llm_scorer, "_list_ollama_models", return_value=["qwen3:8b", "qwen2.5vl:7b"]):
                self.assertEqual(llm_scorer._detect_vision_model("http://localhost:11434", "auto"), "qwen2.5vl:7b")
                self.assertIsNone(llm_scorer._detect_vision_model("http://localhost:11434", "none"))

            # Verify prompt composition includes game_skill, viral_benchmark, signal_weights, and telemetry
            tft_skill = game_skills.get_preset_game_skill("tft")["parsed"]
            fb_block = llm_scorer._format_feedback_block({
                "signal_weights": {"audio_scale": 0.82, "motion_scale": 1.21, "score_bias": -2.0},
            })
            sys_prompt = llm_scorer._build_system_prompt(
                "Teamfight Tactics",
                fb_block,
                skill_name="Funny & Comms Chaos",
                skill_prompt="# Funny",
                game_skill=tft_skill,
                viral_benchmark={"median_duration_s": 16, "top_hooks": ["1 HP rolldown"], "hashtags": ["#tft"]},
            )
            self.assertIn("GAME SKILL RUBRIC", sys_prompt)
            self.assertIn("LIVE VIRAL BENCHMARK PULSE", sys_prompt)
            self.assertIn("Audio 0.82x", sys_prompt)

            clip = {
                "start_time_ms": 1000,
                "timestamp_ms": 5000,
                "end_time_ms": 9000,
                "duration_ms": 8000,
                "mood_scores": {"skill": 65, "funny": 70, "montage": 60, "viral": 72},
                "transcript": "No way Baron steal!",
                "telemetry_events": [{"timestamp_ms": 5000, "event_type": "BaronKill", "label": "Baron Steal"}],
            }
            spec = llm_scorer._format_clip_spec(clip)
            self.assertIn("Verified game telemetry: Baron Steal", spec)

            # Score with vision model failing -> transparently falls back to text-only qwen3:8b
            fake_text_resp = {
                "title": "Insane Baron Steal",
                "skill": 88,
                "funny": 76,
                "montage": 84,
                "viral": 90,
                "format_recommendation": "standalone",
                "edit_plan": {
                    "captions_on": True,
                    "caption_style": "hormozi",
                    "transition": "zoom",
                    "zoom_peak": True,
                    "vertical_crop": False,
                    "voice_mod": "none",
                    "meme_text": "CLUTCH",
                    "meme_sticker_query": "mind blown",
                    "sfx_cue": "vine_boom",
                },
            }

            calls: list[tuple[str, bool]] = []

            def _fake_single(ollama_url, model_name, c, *args, **kwargs):
                has_imgs = bool(kwargs.get("images_b64"))
                calls.append((model_name, has_imgs))
                if has_imgs:
                    raise RuntimeError("vision OOM simulated")
                return fake_text_resp, "PROMPT", json.dumps(fake_text_resp)

            with (
                patch.object(llm_scorer, "_check_ollama_model", return_value="qwen3:8b"),
                patch.object(llm_scorer, "_detect_vision_model", return_value="qwen2.5vl:7b"),
                patch.object(llm_scorer, "_score_single_clip_ollama", side_effect=_fake_single),
                patch.object(llm_scorer, "unload_ollama_model", return_value=[]),
            ):
                scored, used = llm_scorer.score_clips_with_ollama(
                    [clip],
                    game_id="league",
                    video_path=str(vid),
                    vision_model="auto",
                )

            self.assertTrue(used)
            self.assertEqual(calls[0], ("qwen2.5vl:7b", True))
            self.assertEqual(calls[1], ("qwen3:8b", False))
            self.assertEqual(scored[0]["edit_plan"]["meme_text"], "CLUTCH")
            self.assertEqual(scored[0]["edit_plan"]["meme_sticker_query"], "mind blown")
            self.assertEqual(scored[0]["edit_plan"]["sfx_cue"], "vine_boom")


class GpuEncodeGateAndCompositeTests(unittest.TestCase):
    def test_acquire_encode_slot_mutual_exclusion_with_gpu_stage_and_other_encodes(self):
        gpu_gate._ACTIVE_JOBS = 0
        gpu_gate._GPU_BUSY = False
        gpu_gate._ENCODE_BUSY = False
        gpu_gate._LAST_GPU_OWNER = None
        gpu_gate._CONSECUTIVE_GRANTS = 0
        gpu_gate._WAITERS = {"whisper": 0, "ollama": 0}

        events: list[str] = []
        gpu_entered = threading.Event()
        gpu_release = threading.Event()

        def _hold_whisper():
            with gpu_gate.acquire_gpu_stage("whisper"):
                events.append("whisper_start")
                gpu_entered.set()
                gpu_release.wait(timeout=3.0)
                events.append("whisper_end")

        def _run_encode(tag: str):
            with gpu_gate.acquire_encode_slot():
                events.append(f"{tag}_start")
                time.sleep(0.15)
                events.append(f"{tag}_end")

        with (
            patch.object(whisper_detect, "unload_whisper_model", return_value=True),
            patch.object(llm_scorer, "unload_ollama_model", return_value=[]),
        ):
            t_w = threading.Thread(target=_hold_whisper, daemon=True)
            t_w.start()
            self.assertTrue(gpu_entered.wait(timeout=2.0))

            # Start two encoders while Whisper holds GPU: neither may start until Whisper exits,
            # and the two encoders must never overlap each other!
            t_e1 = threading.Thread(target=_run_encode, args=("enc1",), daemon=True)
            t_e2 = threading.Thread(target=_run_encode, args=("enc2",), daemon=True)
            t_e1.start()
            t_e2.start()
            time.sleep(0.12)
            self.assertEqual(events, ["whisper_start"])

            gpu_release.set()
            t_w.join(timeout=2.0)
            t_e1.join(timeout=3.0)
            t_e2.join(timeout=3.0)

        self.assertEqual(events[:2], ["whisper_start", "whisper_end"])
        # Verify strict serialization between enc1 and enc2
        self.assertEqual(len(events), 6)
        self.assertTrue(
            events[2:] == ["enc1_start", "enc1_end", "enc2_start", "enc2_end"]
            or events[2:] == ["enc2_start", "enc2_end", "enc1_start", "enc1_end"]
        )

        # Cancel while waiting for encode slot raises InterruptedError
        enc_entered = threading.Event()
        enc_release = threading.Event()
        cancel_ev = threading.Event()

        def _hold_enc():
            with gpu_gate.acquire_encode_slot():
                enc_entered.set()
                enc_release.wait(timeout=3.0)

        t_hold = threading.Thread(target=_hold_enc, daemon=True)
        t_hold.start()
        self.assertTrue(enc_entered.wait(timeout=2.0))
        try:
            threading.Timer(0.25, cancel_ev.set).start()
            with self.assertRaises(InterruptedError):
                with gpu_gate.acquire_encode_slot(cancel_event=cancel_ev):
                    pass
        finally:
            enc_release.set()
            t_hold.join(timeout=2.0)

    def test_composite_muted_video_triggers_motion_bursts_and_telemetry_before_whisper(self):
        with tempfile.TemporaryDirectory() as tmp:
            vid = _make_synthetic_video(Path(tmp) / "muted_vod.mp4", duration_s=18.0, fps=10.0, burst_window=(7.0, 11.0))

            muted_audio_res = {
                "track_count": 1,
                "active_tracks": [],
                "muted_tracks": [0],
                "track_wavs": [],
                "whisper_wav": None,
                "peaks": [],
                "duration_ms": 18000,
                "all_muted": True,
            }
            tel = [{"timestamp_ms": 9000, "event_type": "ChampionKill", "label": "Solo Kill"}]

            with (
                patch.object(audio, "extract_multitrack_audio_wavs", return_value=muted_audio_res),
                patch.object(scene, "detect_scene_changes", return_value={"scenes": [], "device": "CPU"}),
                patch.object(gpu_gate, "exit_detection_job", return_value=0),
            ):
                res = asyncio.run(composite.run_detection(
                    video_path=str(vid),
                    game_id="league",
                    signals=["audio", "scene", "whisper"],
                    ollama_url=None,
                    telemetry_events=tel,
                ))

            self.assertIn("motion", res["signals_used"])
            self.assertIn("telemetry", res["signals_used"])
            self.assertEqual(res["game_skill_genre"], "moba")
            self.assertGreaterEqual(len(res["candidates"]), 1)
            self.assertEqual(res["candidates"][0]["telemetry_events"][0]["label"], "Solo Kill")


if __name__ == "__main__":
    unittest.main()
