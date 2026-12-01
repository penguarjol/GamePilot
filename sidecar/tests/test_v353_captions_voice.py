from __future__ import annotations

import asyncio
import base64
import json
import math
import subprocess
import sys
import tempfile
import unittest
import wave
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from detection import audio, composite, diarization, game_skills, gpu_gate, llm_scorer, scene, whisper_detect
from processing.clip import _ffmpeg_bin


def _write_wav(path: Path, samples: np.ndarray, sr: int = 16000) -> Path:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def _synth_voice_tone(duration_s: float, f0_hz: float, sr: int = 16000, amp: float = 0.4) -> np.ndarray:
    """Synthesize a voice-like harmonic tone (fundamental + decaying overtones)."""
    t = np.arange(int(round(duration_s * sr)), dtype=np.float32) / float(sr)
    sig = (
        1.0 * np.sin(2.0 * math.pi * f0_hz * t)
        + 0.45 * np.sin(2.0 * math.pi * 2.0 * f0_hz * t)
        + 0.20 * np.sin(2.0 * math.pi * 3.0 * f0_hz * t)
    )
    peak = float(np.max(np.abs(sig))) or 1.0
    return (sig / peak * amp).astype(np.float32)


class _FakeHTTPResponse:
    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class VoiceprintDiarizationTests(unittest.TestCase):
    def test_extract_voiceprint_from_wav_base64_and_atomic_save(self):
        sr = 16000
        tone = _synth_voice_tone(3.0, 130.0, sr, amp=0.45)

        with tempfile.TemporaryDirectory() as tmp:
            wav_path = _write_wav(Path(tmp) / "user.wav", tone, sr)
            vp_path = Path(tmp) / "nested" / "voiceprint.json"

            vp = diarization.extract_voiceprint(
                audio_path=str(wav_path),
                start_ms=500,
                end_ms=2500,
                save_path=str(vp_path),
            )

            self.assertEqual(len(vp["vector"]), 13)
            self.assertEqual(len(vp["bands"]), 8)
            self.assertAlmostEqual(vp["sample_duration_s"], 2.0, places=1)
            self.assertGreater(vp["f0_median_hz"], 110.0)
            self.assertLess(vp["f0_median_hz"], 150.0)
            self.assertGreater(vp["spectral_centroid_hz"], 100.0)
            self.assertGreaterEqual(vp["spectral_rolloff_hz"], vp["spectral_centroid_hz"])
            self.assertGreater(vp["zcr_hz"], 80.0)
            self.assertGreaterEqual(vp["f0_iqr_hz"], 0.0)
            datetime.fromisoformat(vp["updated_at"])

            # Verify atomic JSON save roundtrip
            self.assertTrue(vp_path.exists())
            saved = json.loads(vp_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["vector"], vp["vector"])

            # Verify base64 input with data URI prefix yields identical voiceprint
            b64_data = "data:audio/wav;base64," + base64.b64encode(wav_path.read_bytes()).decode("ascii")
            vp_b64 = diarization.extract_voiceprint(
                audio_base64=b64_data,
                start_ms=500,
                end_ms=2500,
            )
            sim = diarization._cosine_similarity(
                np.asarray(vp["vector"], dtype=np.float64),
                np.asarray(vp_b64["vector"], dtype=np.float64),
            )
            self.assertGreater(sim, 0.99)

            # Silent audio rejected cleanly at boundary
            silent_path = _write_wav(Path(tmp) / "silent.wav", np.zeros(sr * 2, dtype=np.float32), sr)
            with self.assertRaises(ValueError):
                diarization.extract_voiceprint(audio_path=str(silent_path))

    def test_extract_voiceprint_decodes_mp4_via_ffmpeg(self):
        with tempfile.TemporaryDirectory() as tmp:
            mp4_path = Path(tmp) / "sample.mp4"
            cmd = [
                _ffmpeg_bin(), "-nostdin", "-y",
                "-f", "lavfi", "-i", "sine=frequency=155:duration=2.5",
                "-c:a", "aac", "-b:a", "128k",
                str(mp4_path),
            ]
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
            self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", errors="ignore"))

            vp = diarization.extract_voiceprint(
                audio_path=str(mp4_path),
                start_ms=250,
                end_ms=2250,
            )
            self.assertEqual(len(vp["vector"]), 13)
            self.assertAlmostEqual(vp["sample_duration_s"], 2.0, delta=0.25)
            self.assertGreater(vp["f0_median_hz"], 130.0)
            self.assertLess(vp["f0_median_hz"], 180.0)

    def test_single_track_voiceprint_simple_vs_squad_mode(self):
        sr = 16000
        dur_s = 15.0
        mix = np.zeros(int(sr * dur_s), dtype=np.float32)

        # Squadmate A (240 Hz) speaks first, User (120 Hz) second, Squadmate B (410 Hz) third, then repeat
        mix[int(0.5 * sr):int(2.0 * sr)] = _synth_voice_tone(1.5, 240.0, sr, amp=0.45)
        mix[int(2.5 * sr):int(4.0 * sr)] = _synth_voice_tone(1.5, 122.0, sr, amp=0.45)
        mix[int(4.5 * sr):int(6.0 * sr)] = _synth_voice_tone(1.5, 410.0, sr, amp=0.45)
        mix[int(6.5 * sr):int(8.0 * sr)] = _synth_voice_tone(1.5, 118.0, sr, amp=0.40)
        mix[int(8.5 * sr):int(10.0 * sr)] = _synth_voice_tone(1.5, 244.0, sr, amp=0.42)
        mix[int(10.5 * sr):int(12.0 * sr)] = _synth_voice_tone(1.5, 405.0, sr, amp=0.42)

        segs = [
            {"start": 0.5, "end": 2.0, "text": "Watch top river"},
            {"start": 2.5, "end": 4.0, "text": "On my way Baron"},
            {"start": 4.5, "end": 6.0, "text": "Smite ready in three"},
            {"start": 6.5, "end": 8.0, "text": "We got it clean"},
            {"start": 8.5, "end": 10.0, "text": "Turn on them now"},
            {"start": 10.5, "end": 12.0, "text": "Huge ace boys"},
        ]

        with tempfile.TemporaryDirectory() as tmp:
            user_wav = _write_wav(Path(tmp) / "enroll.wav", _synth_voice_tone(2.5, 120.0, sr, amp=0.5), sr)
            vp_path = Path(tmp) / "vp.json"
            diarization.extract_voiceprint(audio_path=str(user_wav), save_path=str(vp_path))
            mix_path = _write_wav(Path(tmp) / "mix.wav", mix, sr)

            simple_tagged = diarization.assign_speakers_to_segments(
                segs,
                mix_wav_path=mix_path,
                voiceprint_path=str(vp_path),
                caption_color_mode="simple",
            )
            self.assertEqual(
                [s["speaker_id"] for s in simple_tagged],
                ["speaker_2", "speaker_1", "speaker_2", "speaker_1", "speaker_2", "speaker_2"],
            )

            squad_tagged = diarization.assign_speakers_to_segments(
                segs,
                mix_wav_path=mix_path,
                voiceprint_path=str(vp_path),
                caption_color_mode="squad",
            )
            self.assertEqual(
                [s["speaker_id"] for s in squad_tagged],
                ["speaker_2", "speaker_1", "speaker_3", "speaker_1", "speaker_2", "speaker_3"],
            )

    def test_multitrack_voiceprint_pins_user_track_and_respects_color_mode(self):
        sr = 16000
        dur_s = 9.0
        n = int(sr * dur_s)

        # Track 0 = Squadmate A (390 Hz), Track 1 = Squadmate B (235 Hz), Track 2 = Enrolled User (120 Hz)
        t0 = np.zeros(n, dtype=np.float32)
        t1 = np.zeros(n, dtype=np.float32)
        t2 = np.zeros(n, dtype=np.float32)
        t0[int(0.5 * sr):int(2.5 * sr)] = _synth_voice_tone(2.0, 390.0, sr, amp=0.45)
        t1[int(3.0 * sr):int(5.0 * sr)] = _synth_voice_tone(2.0, 235.0, sr, amp=0.45)
        t2[int(5.5 * sr):int(7.5 * sr)] = _synth_voice_tone(2.0, 120.0, sr, amp=0.45)

        segs = [
            {"start": 0.5, "end": 2.5, "text": "Enemy mid missing"},
            {"start": 3.0, "end": 5.0, "text": "Care bot lane"},
            {"start": 5.5, "end": 7.5, "text": "I got the double"},
        ]

        with tempfile.TemporaryDirectory() as tmp:
            p0 = _write_wav(Path(tmp) / "t0.wav", t0, sr)
            p1 = _write_wav(Path(tmp) / "t1.wav", t1, sr)
            p2 = _write_wav(Path(tmp) / "t2.wav", t2, sr)
            enroll_wav = _write_wav(Path(tmp) / "me.wav", _synth_voice_tone(2.0, 121.0, sr, amp=0.5), sr)
            vp_path = Path(tmp) / "vp.json"
            diarization.extract_voiceprint(audio_path=str(enroll_wav), save_path=str(vp_path))

            simple = diarization.assign_speakers_to_segments(
                segs, track_wavs=[p0, p1, p2], voiceprint_path=str(vp_path), caption_color_mode="simple"
            )
            self.assertEqual([s["speaker_id"] for s in simple], ["speaker_2", "speaker_2", "speaker_1"])

            squad = diarization.assign_speakers_to_segments(
                segs, track_wavs=[p0, p1, p2], voiceprint_path=str(vp_path), caption_color_mode="squad"
            )
            self.assertEqual([s["speaker_id"] for s in squad], ["speaker_2", "speaker_3", "speaker_1"])


class WhisperAccuracyTests(unittest.TestCase):
    def test_build_whisper_initial_prompt_combines_skill_and_glossary_within_limit(self):
        league_skill = game_skills.get_preset_game_skill("league")["parsed"]
        prompt = whisper_detect.build_whisper_initial_prompt(
            game_skill=league_skill,
            custom_glossary="Shaco, Gank, baron, Pentakill",
        )
        self.assertIsNotNone(prompt)
        assert prompt is not None
        self.assertLess(len(prompt), 220)
        self.assertTrue(prompt.startswith("Gaming voice comms for League of Legends:"))
        self.assertTrue(prompt.endswith("."))
        self.assertIn("Shaco", prompt)
        self.assertIn("Gank", prompt)
        self.assertIn("Pentakill", prompt)
        # Deduplication: "baron" should appear only once (case-insensitive)
        self.assertEqual(prompt.lower().count("baron"), 1)

        # Very long glossary never exceeds 220 chars and never splits a term mid-word
        huge_glossary = ", ".join(f"CustomTerm{i:02d}" for i in range(40))
        long_prompt = whisper_detect.build_whisper_initial_prompt(
            game_skill=league_skill,
            custom_glossary=huge_glossary,
        )
        self.assertIsNotNone(long_prompt)
        assert long_prompt is not None
        self.assertLess(len(long_prompt), 220)
        self.assertTrue(long_prompt.endswith("."))
        self.assertIn("CustomTerm00", long_prompt)

        # Empty inputs return None
        self.assertIsNone(whisper_detect.build_whisper_initial_prompt(None, None))
        self.assertIsNone(whisper_detect.build_whisper_initial_prompt({}, "   "))

    def test_run_segments_passes_high_accuracy_decoding_params_and_initial_prompt(self):
        sr = 16000
        audio_arr = np.zeros(5 * sr, dtype=np.float32)
        captured_kwargs: list[dict] = []

        class _CapturingModel:
            def transcribe(self, chunk, **kwargs):
                captured_kwargs.append(dict(kwargs))
                seg = SimpleNamespace(start=0.5, end=2.0, text="Nice Baron steal", words=[])
                return iter([seg]), SimpleNamespace(language="en")

        prompt = "Gaming voice comms for League of Legends: Baron, Shaco, Smite."
        whisper_detect._run_segments(
            _CapturingModel(),
            "GPU CUDA",
            audio_arr,
            5.0,
            None,
            True,
            None,
            None,
            initial_prompt=prompt,
        )

        self.assertEqual(len(captured_kwargs), 1)
        kw = captured_kwargs[0]
        self.assertEqual(kw["beam_size"], 3)
        self.assertEqual(kw["temperature"], [0.0, 0.2])
        self.assertTrue(kw["vad_filter"])
        self.assertEqual(kw["vad_parameters"], {"min_silence_duration_ms": 350, "speech_pad_ms": 250})
        self.assertEqual(kw["initial_prompt"], prompt)

        # When initial_prompt is empty/None, it is omitted
        captured_kwargs.clear()
        whisper_detect._run_segments(
            _CapturingModel(), "CPU", audio_arr, 5.0, None, True, None, None, initial_prompt=None
        )
        self.assertNotIn("initial_prompt", captured_kwargs[0])


class CaptionProofreaderTests(unittest.TestCase):
    def test_proofread_fixes_slang_and_strictly_locks_timestamps_and_speakers(self):
        segs = [
            {"start": 1.25, "end": 3.40, "text": "we got bear on!", "speaker_id": "speaker_1"},
            {"start": 4.10, "end": 6.50, "text": "shock oh gank mid", "speaker_id": "speaker_2"},
        ]
        captured_requests: list[dict] = []

        def _fake_urlopen(req, timeout=35):
            url = req if isinstance(req, str) else req.full_url
            if url.endswith("/api/tags"):
                return _FakeHTTPResponse({"models": [{"name": "qwen3:8b"}]})
            body = json.loads(req.data.decode("utf-8"))
            captured_requests.append(body)
            return _FakeHTTPResponse({
                "message": {
                    "content": json.dumps({
                        "lines": [
                            {"i": 0, "text": "We got Baron!"},
                            {"i": 1, "text": "Shaco gank mid."},
                        ]
                    })
                }
            })

        league_skill = game_skills.get_preset_game_skill("league")["parsed"]
        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            cleaned = llm_scorer.proofread_caption_segments(
                segs,
                game_label="League of Legends",
                ollama_url="http://127.0.0.1:11434",
                model_name="qwen3:8b",
                game_skill=league_skill,
                custom_glossary="Shaco, Baron",
            )

        self.assertEqual(len(cleaned), 2)
        self.assertEqual(cleaned[0]["text"], "We got Baron!")
        self.assertEqual(cleaned[1]["text"], "Shaco gank mid.")
        # Timestamps and speaker_ids strictly preserved
        self.assertEqual(cleaned[0]["start"], 1.25)
        self.assertEqual(cleaned[0]["end"], 3.40)
        self.assertEqual(cleaned[0]["speaker_id"], "speaker_1")
        self.assertEqual(cleaned[1]["start"], 4.10)
        self.assertEqual(cleaned[1]["end"], 6.50)
        self.assertEqual(cleaned[1]["speaker_id"], "speaker_2")
        # Caller input not mutated
        self.assertEqual(segs[0]["text"], "we got bear on!")
        # Glossary forwarded to system prompt
        self.assertEqual(len(captured_requests), 1)
        self.assertIn("Shaco", captured_requests[0]["messages"][0]["content"])

    def test_proofread_rejects_hallucinated_empty_and_out_of_range_rewrites(self):
        segs = [
            {"start": 0.5, "end": 2.0, "text": "bear on now", "speaker_id": "speaker_1"},
            {"start": 2.5, "end": 4.0, "text": "nice shot", "speaker_id": "speaker_2"},
            {"start": 4.5, "end": 6.0, "text": "huge clutch bro", "speaker_id": "speaker_1"},
        ]

        def _fake_urlopen(req, timeout=35):
            url = req if isinstance(req, str) else req.full_url
            if url.endswith("/api/tags"):
                return _FakeHTTPResponse({"models": [{"name": "qwen3:8b"}]})
            return _FakeHTTPResponse({
                "message": {
                    "content": json.dumps({
                        "lines": [
                            {"i": 0, "text": ""},  # empty -> reject
                            {"i": 1, "text": "Nice shot! Oh my goodness that was the most insane Baron play I have ever witnessed in my entire gaming career!"},  # >2.5x hallucination -> reject
                            {"i": 2, "text": "Huge clutch, bro!"},  # valid -> accept
                            {"i": 99, "text": "Fabricated extra line"},  # out of range -> ignore
                        ]
                    })
                }
            })

        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            cleaned = llm_scorer.proofread_caption_segments(
                segs,
                game_label="League of Legends",
                ollama_url="http://127.0.0.1:11434",
            )

        self.assertEqual(len(cleaned), 3)
        self.assertEqual(cleaned[0]["text"], "bear on now")
        self.assertEqual(cleaned[1]["text"], "nice shot")
        self.assertEqual(cleaned[2]["text"], "Huge clutch, bro!")
        self.assertEqual([s["start"] for s in cleaned], [0.5, 2.5, 4.5])
        self.assertEqual([s["end"] for s in cleaned], [2.0, 4.0, 6.0])
        self.assertEqual([s["speaker_id"] for s in cleaned], ["speaker_1", "speaker_2", "speaker_1"])

    def test_proofread_graceful_fallback_when_ollama_unavailable(self):
        segs = [{"start": 1.0, "end": 2.5, "text": "bear on steal", "speaker_id": "speaker_1"}]
        with patch("urllib.request.urlopen", side_effect=OSError("Connection refused")):
            cleaned = llm_scorer.proofread_caption_segments(
                segs,
                game_label="League of Legends",
                ollama_url="http://127.0.0.1:11434",
            )
        self.assertEqual(cleaned, segs)
        self.assertIsNot(cleaned[0], segs[0])


class CompositeV353IntegrationTests(unittest.TestCase):
    def test_composite_wires_prompt_voiceprint_2color_and_proofreader(self):
        sr = 16000
        dur_s = 12.0
        mix = np.zeros(int(sr * dur_s), dtype=np.float32)

        # Squadmate A (240 Hz) at 2-4s, Enrolled User (120 Hz) at 4.5-6.5s, Squadmate B (400 Hz) at 7-9s
        mix[int(2.0 * sr):int(4.0 * sr)] = _synth_voice_tone(2.0, 240.0, sr, amp=0.45)
        mix[int(4.5 * sr):int(6.5 * sr)] = _synth_voice_tone(2.0, 121.0, sr, amp=0.45)
        mix[int(7.0 * sr):int(9.0 * sr)] = _synth_voice_tone(2.0, 400.0, sr, amp=0.45)

        with tempfile.TemporaryDirectory() as tmp:
            vid = Path(tmp) / "league.mp4"
            vid.write_bytes(b"stub-video")
            mix_p = _write_wav(Path(tmp) / "mix.wav", mix, sr)
            enroll_p = _write_wav(Path(tmp) / "enroll.wav", _synth_voice_tone(2.0, 120.0, sr, amp=0.5), sr)
            vp_path = Path(tmp) / "vp.json"
            diarization.extract_voiceprint(audio_path=str(enroll_p), save_path=str(vp_path))

            fake_audio = {
                "track_count": 1,
                "active_tracks": [0],
                "muted_tracks": [],
                "track_wavs": [str(mix_p)],
                "whisper_wav": str(mix_p),
                "peaks": [
                    {"timestamp_ms": 5500, "type": "audio_peak", "label": "Audio peak (-5.0 dB)", "confidence": 0.92, "signal": "audio"},
                ],
                "duration_ms": 12000,
                "all_muted": False,
            }

            captured_whisper: dict = {}

            async def _fake_whisper(*args, **kwargs):
                captured_whisper.update(kwargs)
                return {
                    "device": "CPU",
                    "segments": [
                        {"start": 2.0, "end": 4.0, "text": "shock oh is top"},
                        {"start": 4.5, "end": 6.5, "text": "we got bear on"},
                        {"start": 7.0, "end": 9.0, "text": "huge clutch"},
                    ],
                    "words": [
                        {"word": "clutch", "start": 7.5, "end": 8.0, "probability": 0.94, "is_reaction": True, "strong_reaction": True},
                    ],
                }

            def _fake_score(clips, *args, **kwargs):
                return clips, True

            def _fake_proofread(segs, game_label, ollama_url, model_name="qwen3:8b", game_skill=None, custom_glossary=None, cancel_event=None):
                out = []
                for s in segs:
                    c = dict(s)
                    c["text"] = c["text"].replace("bear on", "Baron").replace("shock oh", "Shaco")
                    out.append(c)
                return out

            with (
                patch.object(audio, "extract_multitrack_audio_wavs", return_value=fake_audio),
                patch.object(scene, "detect_scene_changes", return_value={"scenes": [], "device": "CPU"}),
                patch.object(whisper_detect, "transcribe_video", side_effect=_fake_whisper),
                patch.object(llm_scorer, "score_clips_with_ollama", side_effect=_fake_score),
                patch.object(llm_scorer, "proofread_caption_segments", side_effect=_fake_proofread),
                patch.object(gpu_gate, "exit_detection_job", return_value=0),
            ):
                res = asyncio.run(composite.run_detection(
                    video_path=str(vid),
                    game_id="league",
                    signals=["audio", "scene", "whisper"],
                    ollama_url="http://127.0.0.1:11434",
                    voiceprint_path=str(vp_path),
                    caption_color_mode="simple",
                    custom_glossary="Shaco, Baron",
                    proofread_captions=True,
                ))

            # Initial prompt passed to Whisper includes glossary & game name under 220 chars
            prompt = captured_whisper.get("initial_prompt")
            self.assertIsNotNone(prompt)
            self.assertLess(len(prompt), 220)
            self.assertIn("Shaco", prompt)
            self.assertIn("Baron", prompt)

            self.assertEqual(len(res["candidates"]), 1)
            clip = res["candidates"][0]
            clip_segs = clip["transcript_segments"]

            # 2-color simple mode: User -> speaker_1, both Squadmate A & B -> speaker_2
            self.assertEqual([s["speaker_id"] for s in clip_segs], ["speaker_2", "speaker_1", "speaker_2"])

            # Proofread text applied to segments and synced onto clip["transcript"]
            self.assertEqual([s["text"] for s in clip_segs], ["Shaco is top", "we got Baron", "huge clutch"])
            self.assertEqual(clip["transcript"], "Shaco is top we got Baron huge clutch")


if __name__ == "__main__":
    unittest.main()
