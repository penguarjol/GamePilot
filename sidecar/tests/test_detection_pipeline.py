from __future__ import annotations

import math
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

from detection import audio, clustering, cuda_runtime, gpu_gate, llm_scorer, scene, whisper_detect
from processing import clip as clip_proc


class DetectionPipelineTests(unittest.TestCase):
    def test_audio_peak_detection_and_progress_callback(self):
        sr = 16000
        duration_s = 6.0
        n = int(sr * duration_s)
        # Quiet background + two loud bursts at 1.0s and 4.0s
        samples = np.full(n, 0.01, dtype=np.float32)
        t_burst = np.arange(int(sr * 0.4), dtype=np.float32) / sr
        tone = 0.9 * np.sin(2.0 * math.pi * 440.0 * t_burst)
        samples[int(sr * 1.0):int(sr * 1.4)] = tone
        samples[int(sr * 4.0):int(sr * 4.4)] = tone
        pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2")

        progress_events: list[tuple[float, str]] = []
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "bursts.wav"
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(pcm.tobytes())

            res = audio.detect_audio_peaks(
                video_path=str(wav_path),
                wav_path=wav_path,
                duration_s=duration_s,
                progress_cb=lambda f, d: progress_events.append((f, d)),
            )

        self.assertGreaterEqual(len(res["peaks"]), 2)
        self.assertAlmostEqual(res["duration_ms"], 6000, delta=50)
        self.assertTrue(progress_events)
        self.assertEqual(progress_events[-1][0], 1.0)

    def test_scene_pts_regex_and_time_formatting(self):
        line = "[Parsed_showinfo_3 @ 000001] n:   4 pts:  24000 pts_time:12.500 fmt:yuv420p"
        match = scene._PTS_RE.search(line)
        self.assertIsNotNone(match)
        assert match is not None
        self.assertAlmostEqual(float(match.group(1)), 12.5)
        self.assertEqual(scene._fmt_time(75), "01:15")
        self.assertEqual(scene._fmt_time(3661), "1:01:01")

    def test_cuda_runtime_dir_registration_requires_dlls(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            if sys.platform == "win32":
                self.assertIsNone(cuda_runtime.register_cuda_runtime_dir(tmp_dir))
                (tmp_dir / "cublas64_12.dll").write_bytes(b"stub")
                self.assertIsNone(cuda_runtime.register_cuda_runtime_dir(tmp_dir))
                (tmp_dir / "cublasLt64_12.dll").write_bytes(b"stub")
                with patch("os.add_dll_directory", return_value=object(), create=True):
                    self.assertEqual(cuda_runtime.register_cuda_runtime_dir(tmp_dir), tmp_dir)
            else:
                self.assertEqual(cuda_runtime.register_cuda_runtime_dir(tmp_dir), tmp_dir)

    def test_cluster_candidates_merges_overlapping_burst_and_drops_lone_scene_noise(self):
        raw = [
            # Lone loading-screen scene cut on a 30-min video -> should be dropped
            {"timestamp_ms": 15000, "signal": "scene", "type": "scene_change", "label": "Scene change at 00:15", "confidence": 0.55},
            # Real teamfight burst at 25:18 - 25:26 -> should merge into 1 clip
            {"timestamp_ms": 1518000, "signal": "audio", "type": "audio_peak", "label": "Audio peak (-14.8 dB)", "confidence": 0.85},
            {"timestamp_ms": 1520200, "signal": "audio", "type": "audio_peak", "label": "Audio peak (-2.1 dB)", "confidence": 1.0},
            {"timestamp_ms": 1521000, "signal": "whisper", "type": "reaction", "label": "oh my god", "confidence": 0.9, "strong_reaction": True},
            {"timestamp_ms": 1524300, "signal": "audio", "type": "audio_peak", "label": "Audio peak (-16.2 dB)", "confidence": 0.78},
        ]
        segments = [
            {"start": 1517.0, "end": 1523.0, "text": "Oh my god! She's going in!"},
            {"start": 1524.0, "end": 1528.0, "text": "We got the Shaco clone!"},
        ]
        clips = clustering.cluster_candidates(raw, transcript_segments=segments, duration_ms=1945000)
        self.assertEqual(len(clips), 1)
        c = clips[0]
        self.assertIn("Oh my god!", c["transcript"])
        self.assertGreaterEqual(len(c["signals"]), 4)
        sig_types = {s["signal_type"] for s in c["signals"]}
        self.assertIn("audio_peak", sig_types)
        self.assertIn("reaction", sig_types)
        self.assertGreaterEqual(c["composite_score"], 60)
        self.assertGreaterEqual(c["duration_ms"], 8000)
        self.assertLessEqual(c["duration_ms"], 35000)

    def test_llm_scorer_blends_ollama_scores_and_attaches_rationale(self):
        clips = [{
            "start_time_ms": 1512000,
            "end_time_ms": 1530000,
            "duration_ms": 18000,
            "title": "Hype reaction at 25:20",
            "label": "Hype reaction at 25:20",
            "confidence": 0.88,
            "composite_score": 78.0,
            "mood_scores": {"skill": 70, "funny": 72, "montage": 68, "viral": 78},
            "transcript": "Oh my god! We got the Shaco clone!",
            "signal_summary": "3 audio peaks, loudest -2.1 dB",
        }]
        fake_llm = {
            "title": "Jinx Teamfight & Shaco Clone Outplay",
            "skill": 86,
            "funny": 82,
            "montage": 80,
            "viral": 92,
            "format_recommendation": "standalone",
            "collection_theme": "Teamfight Chaos",
            "what_happened": "Player reacts loudly to a chaotic fight involving a Shaco clone.",
            "why_scored": "Strong vocal energy and clear reaction.",
            "mood_fit": {"skill": "Good fight", "funny": "Funny reaction", "montage": "High energy", "viral": "Great hook"},
            "edit_suggestion": "Add bold captions and zoom on the reaction.",
            "trending_fit": "TikTok / Shorts",
            "edit_plan": {"captions_on": True, "caption_style": "hormozi", "transition": "fade", "zoom_peak": True, "vertical_crop": False, "voice_mod": "none"},
        }
        import json
        with (
            patch.object(llm_scorer, "_check_ollama_model", return_value="qwen3:8b"),
            patch.object(
                llm_scorer,
                "_score_single_clip_ollama",
                return_value=(fake_llm, "PROMPT_TEXT_HERE", json.dumps(fake_llm)),
            ),
            patch.object(llm_scorer, "unload_ollama_model", return_value=["qwen3:8b"]) as mock_unload,
        ):
            scored, used = llm_scorer.score_clips_with_ollama(
                clips, game_id="league", skill_name="Funny & Comms Chaos", skill_prompt="# Funny Skill"
            )
        self.assertTrue(used)
        mock_unload.assert_called_once_with("http://localhost:11434", "qwen3:8b")
        self.assertEqual(scored[0]["title"], "Jinx Teamfight & Shaco Clone Outplay")
        self.assertEqual(scored[0]["format_recommendation"], "standalone")
        self.assertEqual(scored[0]["edit_plan"]["caption_style"], "hormozi")
        self.assertGreaterEqual(scored[0]["composite_score"], 84)
        self.assertIsNotNone(scored[0]["rationale"])
        rat = json.loads(scored[0]["rationale"])
        self.assertIn("Shaco clone", rat["what_happened"])
        self.assertEqual(rat["llm_prompt"], "PROMPT_TEXT_HERE")
        self.assertIn("Jinx Teamfight", rat["llm_raw_output"])
        self.assertEqual(rat["skill_name"], "Funny & Comms Chaos")
        self.assertEqual(rat["llm_model"], "qwen3:8b")

    def test_audio_only_peak_is_capped_and_compilation_clamps_viral(self):
        import json
        raw = [
            {"timestamp_ms": 500000, "signal": "audio", "type": "audio_peak", "label": "Audio peak (-14.0 dB)", "confidence": 0.90},
        ]
        clips = clustering.cluster_candidates(raw, transcript_segments=[], duration_ms=1_800_000)
        self.assertEqual(len(clips), 1)
        self.assertLessEqual(clips[0]["composite_score"], 58.0)

        fake_comp = {
            "title": "Minor Rage Moment",
            "skill": 40,
            "funny": 68,
            "montage": 60,
            "viral": 90,
            "format_recommendation": "compilation",
            "collection_theme": "Frustrating Moments",
            "what_happened": "Brief frustration without standalone payoff.",
            "why_scored": "Better in a compilation than solo.",
            "mood_fit": {},
            "edit_suggestion": "Trim tight for montage.",
            "trending_fit": "Compilation",
        }
        with (
            patch.object(llm_scorer, "_check_ollama_model", return_value="qwen3:8b"),
            patch.object(
                llm_scorer,
                "_score_single_clip_ollama",
                return_value=(fake_comp, "COMP_PROMPT", json.dumps(fake_comp)),
            ),
            patch.object(llm_scorer, "unload_ollama_model", return_value=["qwen3:8b"]) as mock_unload,
        ):
            scored, used = llm_scorer.score_clips_with_ollama(clips, game_id="league")
        self.assertTrue(used)
        mock_unload.assert_called_once()
        self.assertEqual(scored[0]["format_recommendation"], "compilation")
        self.assertLessEqual(scored[0]["mood_scores"]["viral"], 74)

    def test_ass_subtitle_generation_for_all_styles(self):
        segs = [{"start": 10.0, "end": 12.4, "text": "Oh my god nice play"}]
        with tempfile.TemporaryDirectory() as tmp:
            for style in ("bold", "bar", "karaoke", "hormozi"):
                out = Path(tmp) / f"{style}.ass"
                ok = clip_proc._write_ass_subtitles(segs, 9000, 15000, style, out)
                self.assertTrue(ok)
                txt = out.read_text(encoding="utf-8")
                self.assertIn("Dialogue: 0,", txt)
                if style == "hormozi":
                    self.assertIn("NICE", txt)

    def test_gpu_gate_handoff_evicts_previous_owner_and_refcounts_cleanup(self):
        import threading
        import time

        # Reset global state cleanly
        gpu_gate._ACTIVE_JOBS = 0
        gpu_gate._LAST_GPU_OWNER = None

        with (
            patch.object(whisper_detect, "unload_whisper_model", return_value=True) as mock_unload_w,
            patch.object(llm_scorer, "unload_ollama_model", return_value=["qwen3:8b"]) as mock_unload_o,
        ):
            self.assertEqual(gpu_gate.enter_detection_job(), 1)
            self.assertEqual(gpu_gate.enter_detection_job(), 2)

            with gpu_gate.acquire_gpu_stage("whisper", ollama_url="http://localhost:11434"):
                mock_unload_w.assert_not_called()
                mock_unload_o.assert_not_called()

            # Handoff whisper -> ollama must evict whisper first
            with gpu_gate.acquire_gpu_stage("ollama", ollama_url="http://localhost:11434"):
                mock_unload_w.assert_called_once()
                mock_unload_o.assert_not_called()

            # Handoff ollama -> whisper must evict ollama first
            with gpu_gate.acquire_gpu_stage("whisper", ollama_url="http://localhost:11434"):
                mock_unload_o.assert_called_once_with("http://localhost:11434", None)

            # Exiting first job while second is still active must NOT unload yet
            self.assertEqual(gpu_gate.exit_detection_job("http://localhost:11434"), 1)
            self.assertEqual(mock_unload_w.call_count, 1)
            self.assertEqual(mock_unload_o.call_count, 1)

            # Exiting last job must unload both Whisper and Ollama
            self.assertEqual(gpu_gate.exit_detection_job("http://localhost:11434"), 0)
            self.assertEqual(mock_unload_w.call_count, 2)
            self.assertEqual(mock_unload_o.call_count, 2)

        # Cancel while waiting for GPU slot raises InterruptedError promptly
        cancel_ev = threading.Event()
        wait_msgs: list[str] = []
        entered = threading.Event()
        release = threading.Event()

        def _holder():
            with gpu_gate.acquire_gpu_stage("whisper"):
                entered.set()
                release.wait(timeout=3.0)

        t = threading.Thread(target=_holder, daemon=True)
        t.start()
        self.assertTrue(entered.wait(timeout=2.0))
        try:
            def _trigger_cancel():
                time.sleep(0.35)
                cancel_ev.set()

            threading.Thread(target=_trigger_cancel, daemon=True).start()
            t0 = time.monotonic()
            with self.assertRaises(InterruptedError):
                with gpu_gate.acquire_gpu_stage("ollama", cancel_event=cancel_ev, wait_cb=wait_msgs.append):
                    pass
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 1.5)
            self.assertTrue(any("Waiting for GPU slot" in m for m in wait_msgs))
        finally:
            release.set()
            t.join(timeout=2.0)

    def test_whisper_chunking_offsets_timestamps_and_honors_cancel(self):
        import threading
        from types import SimpleNamespace

        sr = 16000
        # 400 seconds -> 3 chunks (0-180s, 180-360s, 360-400s)
        audio_arr = np.zeros(400 * sr, dtype=np.float32)
        chunk_calls: list[int] = []

        class _FakeModel:
            def transcribe(self, chunk, **kwargs):
                idx = len(chunk_calls)
                chunk_calls.append(len(chunk))
                seg = SimpleNamespace(
                    start=2.0,
                    end=4.0,
                    text=f"chunk {idx} clutch",
                    words=[SimpleNamespace(word="clutch", start=2.5, end=3.2, probability=0.92)],
                )
                return iter([seg]), SimpleNamespace(language="en")

        parts, segs, words, lang = whisper_detect._run_segments(
            _FakeModel(), "GPU CUDA", audio_arr, 400.0, None, True, None, None
        )
        self.assertEqual(len(chunk_calls), 3)
        self.assertEqual(lang, "en")
        self.assertEqual(len(segs), 3)
        self.assertAlmostEqual(segs[0]["start"], 2.0)
        self.assertAlmostEqual(segs[1]["start"], 182.0)
        self.assertAlmostEqual(segs[2]["start"], 362.0)
        self.assertAlmostEqual(words[1]["start"], 182.5)

        # Cancel mid-run stops immediately before chunk 2
        cancel_ev = threading.Event()
        calls_before_cancel = 0

        class _CancellingModel:
            def transcribe(self, chunk, **kwargs):
                nonlocal calls_before_cancel
                calls_before_cancel += 1
                cancel_ev.set()
                seg = SimpleNamespace(start=1.0, end=2.0, text="hello", words=[])
                return iter([seg]), SimpleNamespace(language="en")

        with self.assertRaises(InterruptedError):
            whisper_detect._run_segments(
                _CancellingModel(), "GPU CUDA", audio_arr, 400.0, None, True, None, cancel_ev
            )
        self.assertEqual(calls_before_cancel, 1)

    def test_urlopen_cancellable_aborts_while_waiting_on_slow_ollama(self):
        import threading
        import time
        import urllib.request

        cancel_ev = threading.Event()

        def _slow_urlopen(req, timeout=45):
            time.sleep(5.0)
            raise RuntimeError("should have cancelled")

        def _trigger():
            time.sleep(0.3)
            cancel_ev.set()

        req = urllib.request.Request("http://127.0.0.1:11434/api/chat", data=b"{}", method="POST")
        with patch("urllib.request.urlopen", side_effect=_slow_urlopen):
            threading.Thread(target=_trigger, daemon=True).start()
            t0 = time.monotonic()
            with self.assertRaises(InterruptedError):
                llm_scorer._urlopen_cancellable(req, timeout_s=30, cancel_event=cancel_ev)
            self.assertLess(time.monotonic() - t0, 1.5)


if __name__ == "__main__":
    unittest.main()
