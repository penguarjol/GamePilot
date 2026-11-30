from __future__ import annotations

import asyncio
import json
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

from detection import audio, composite, diarization, gpu_gate, llm_scorer, scene, whisper_detect
from processing import clip as clip_proc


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


class DiarizationTests(unittest.TestCase):
    def test_default_speaker_profiles_schema(self):
        self.assertEqual(
            set(diarization.DEFAULT_SPEAKER_PROFILES.keys()),
            {"speaker_1", "speaker_2", "speaker_3", "speaker_4"},
        )
        self.assertEqual(
            diarization.DEFAULT_SPEAKER_PROFILES["speaker_1"],
            {"speaker_id": "speaker_1", "name": "You", "color": "#22d3ee"},
        )
        self.assertEqual(
            diarization.DEFAULT_SPEAKER_PROFILES["speaker_2"],
            {"speaker_id": "speaker_2", "name": "Squadmate 1", "color": "#facc15"},
        )
        self.assertEqual(
            diarization.DEFAULT_SPEAKER_PROFILES["speaker_3"],
            {"speaker_id": "speaker_3", "name": "Squadmate 2", "color": "#4ade80"},
        )
        self.assertEqual(
            diarization.DEFAULT_SPEAKER_PROFILES["speaker_4"],
            {"speaker_id": "speaker_4", "name": "Squadmate 3", "color": "#fb7185"},
        )

    def test_multitrack_assign_speakers_attributes_separate_tracks(self):
        sr = 16000
        dur_s = 9.0
        n = int(sr * dur_s)

        # Speaker A speaks at 1-3s on track 0; Speaker B speaks at 5-7s on track 1
        track0 = np.zeros(n, dtype=np.float32)
        track1 = np.zeros(n, dtype=np.float32)
        track0[int(1.0 * sr):int(3.0 * sr)] = _synth_voice_tone(2.0, 180.0, sr, amp=0.5)
        track1[int(5.0 * sr):int(7.0 * sr)] = _synth_voice_tone(2.0, 220.0, sr, amp=0.5)

        segs = [
            {"start": 1.0, "end": 3.0, "text": "Pushing mid right now"},
            {"start": 5.0, "end": 7.0, "text": "Nice shot, flanking left"},
        ]

        with tempfile.TemporaryDirectory() as tmp:
            p0 = _write_wav(Path(tmp) / "track_0.wav", track0, sr)
            p1 = _write_wav(Path(tmp) / "track_1.wav", track1, sr)

            tagged = diarization.assign_speakers_to_segments(segs, track_wavs=[p0, p1])

        self.assertEqual(len(tagged), 2)
        self.assertEqual(tagged[0]["speaker_id"], "speaker_1")
        self.assertEqual(tagged[1]["speaker_id"], "speaker_2")
        # Caller input dicts must not be mutated
        self.assertNotIn("speaker_id", segs[0])

    def test_multitrack_ignores_constant_game_bed_in_three_track_layout(self):
        sr = 16000
        dur_s = 9.0
        n = int(sr * dur_s)

        # Track 0: continuous game audio bed; Track 1: quiet Mic (1-3s); Track 2: loud Discord (5-7s)
        rng = np.random.default_rng(7)
        track_game = (rng.normal(0.0, 0.12, size=n)).astype(np.float32)
        track_mic = np.zeros(n, dtype=np.float32)
        track_mic[int(1.0 * sr):int(3.0 * sr)] = _synth_voice_tone(2.0, 160.0, sr, amp=0.05)
        track_discord = np.zeros(n, dtype=np.float32)
        track_discord[int(5.0 * sr):int(7.0 * sr)] = _synth_voice_tone(2.0, 260.0, sr, amp=0.55)

        segs = [
            {"start": 1.0, "end": 3.0, "text": "Watch this play"},
            {"start": 5.0, "end": 7.0, "text": "No way you hit that"},
        ]

        with tempfile.TemporaryDirectory() as tmp:
            p0 = _write_wav(Path(tmp) / "track_0.wav", track_game, sr)
            p1 = _write_wav(Path(tmp) / "track_1.wav", track_mic, sr)
            p2 = _write_wav(Path(tmp) / "track_2.wav", track_discord, sr)

            tagged = diarization.assign_speakers_to_segments(segs, track_wavs=[p0, p1, p2])

        self.assertEqual(tagged[0]["speaker_id"], "speaker_1")
        self.assertEqual(tagged[1]["speaker_id"], "speaker_2")

    def test_single_track_clusters_two_distinct_voices_deterministically(self):
        sr = 16000
        dur_s = 10.0
        mix = np.zeros(int(sr * dur_s), dtype=np.float32)

        # Low 120Hz voice at 0.5-2.0s and 5.0-6.5s; High 380Hz voice at 2.5-4.0s and 7.0-8.5s
        mix[int(0.5 * sr):int(2.0 * sr)] = _synth_voice_tone(1.5, 120.0, sr, amp=0.45)
        mix[int(2.5 * sr):int(4.0 * sr)] = _synth_voice_tone(1.5, 380.0, sr, amp=0.40)
        mix[int(5.0 * sr):int(6.5 * sr)] = _synth_voice_tone(1.5, 124.0, sr, amp=0.35)
        mix[int(7.0 * sr):int(8.5 * sr)] = _synth_voice_tone(1.5, 375.0, sr, amp=0.50)

        segs = [
            {"start": 0.5, "end": 2.0, "text": "I am peeking A"},
            {"start": 2.5, "end": 4.0, "text": "One lit behind box"},
            {"start": 5.0, "end": 6.5, "text": "Got him clean"},
            {"start": 7.0, "end": 8.5, "text": "Huge clutch bro"},
        ]

        with tempfile.TemporaryDirectory() as tmp:
            mix_path = _write_wav(Path(tmp) / "mix.wav", mix, sr)
            tagged = diarization.assign_speakers_to_segments(segs, mix_wav_path=mix_path)

        self.assertEqual(
            [s["speaker_id"] for s in tagged],
            ["speaker_1", "speaker_2", "speaker_1", "speaker_2"],
        )

    def test_single_track_consistent_solo_voice_stays_speaker_1(self):
        sr = 16000
        dur_s = 10.0
        mix = np.zeros(int(sr * dur_s), dtype=np.float32)

        # Same speaker talking across 4 segments with mild natural pitch/volume variation
        mix[int(0.5 * sr):int(2.0 * sr)] = _synth_voice_tone(1.5, 175.0, sr, amp=0.30)
        mix[int(2.5 * sr):int(4.0 * sr)] = _synth_voice_tone(1.5, 182.0, sr, amp=0.50)
        mix[int(5.0 * sr):int(6.5 * sr)] = _synth_voice_tone(1.5, 170.0, sr, amp=0.40)
        mix[int(7.0 * sr):int(8.5 * sr)] = _synth_voice_tone(1.5, 185.0, sr, amp=0.35)

        segs = [
            {"start": 0.5, "end": 2.0, "text": "Okay going in"},
            {"start": 2.5, "end": 4.0, "text": "Wait he flashed me"},
            {"start": 5.0, "end": 6.5, "text": "Got the trade"},
            {"start": 7.0, "end": 8.5, "text": "Let's go chat"},
        ]

        with tempfile.TemporaryDirectory() as tmp:
            mix_path = _write_wav(Path(tmp) / "solo.wav", mix, sr)
            tagged = diarization.assign_speakers_to_segments(segs, mix_wav_path=mix_path)

        self.assertEqual(
            [s["speaker_id"] for s in tagged],
            ["speaker_1", "speaker_1", "speaker_1", "speaker_1"],
        )


class MontageScorerTests(unittest.TestCase):
    def test_system_prompt_and_schema_include_beat_synced_montage_guidance(self):
        prompt = llm_scorer._build_system_prompt("Valorant", "")
        self.assertIn("BEAT-SYNCED MONTAGE", prompt)
        self.assertIn("impact moment", prompt.lower())
        self.assertIn("bass drops", prompt.lower())
        self.assertIn("fast-forward", prompt.lower())
        self.assertIn("slow-motion", prompt.lower())
        self.assertIn("impact_offset_s", prompt)
        self.assertIn("montage_role", prompt)

        self.assertIn('"impact_offset_s"', llm_scorer._CLIP_JSON_SCHEMA)
        self.assertIn('"montage_role"', llm_scorer._CLIP_JSON_SCHEMA)

    def test_llm_scorer_parses_and_clamps_impact_offset_and_montage_roles(self):
        cases = [
            ("opener", 4.25, 4250),
            ("beat_drop", 0.05, 500),     # Clamped up to 0.5s
            ("rapid_cut", 25.0, 9500),    # Clamped down to duration_s - 0.5s (10s - 0.5s)
            ("closer", -3.0, 500),        # Negative clamped up to 0.5s
        ]

        for role, raw_offset_s, expected_ms in cases:
            clip = {
                "start_time_ms": 10000,
                "timestamp_ms": 15000,
                "end_time_ms": 20000,
                "duration_ms": 10000,
                "mood_scores": {"skill": 70, "funny": 55, "montage": 80, "viral": 72},
                "transcript": "One tap!",
            }
            fake_llm = {
                "title": f"Crisp {role} Shot",
                "skill": 86,
                "funny": 45,
                "montage": 92,
                "viral": 80,
                "format_recommendation": "montage",
                "collection_theme": "Sniper Headshots",
                "impact_offset_s": raw_offset_s,
                "montage_role": role,
                "what_happened": "Clean sniper headshot with quick lead-in.",
                "why_scored": "Ideal beat-drop impact hit.",
            }
            llm_scorer._apply_llm_result_to_clip(
                clip, fake_llm, "qwen3:8b", "Montage", "PROMPT", json.dumps(fake_llm)
            )
            self.assertEqual(clip["impact_offset_ms"], expected_ms)
            self.assertEqual(clip["montage_role"], role)
            rationale = json.loads(clip["rationale"])
            self.assertEqual(rationale["montage_role"], role)
            self.assertEqual(rationale["impact_offset_ms"], expected_ms)

        # Invalid montage_role falls back to a valid enum value
        clip_bad = {
            "start_time_ms": 0,
            "timestamp_ms": 4000,
            "end_time_ms": 10000,
            "duration_ms": 10000,
            "mood_scores": {"skill": 60, "funny": 60, "montage": 80, "viral": 60},
        }
        llm_scorer._apply_llm_result_to_clip(
            clip_bad,
            {"title": "Play", "skill": 70, "funny": 50, "montage": 85, "viral": 65, "montage_role": "not_a_role"},
            "qwen3:8b",
            None,
            "P",
            "{}",
        )
        self.assertIn(clip_bad["montage_role"], ("opener", "beat_drop", "rapid_cut", "closer"))
        self.assertEqual(clip_bad["impact_offset_ms"], 4000)


class CompositeV351IntegrationTests(unittest.TestCase):
    def test_composite_tags_speakers_sets_default_impact_offset_and_forwards_speaker_profiles(self):
        sr = 16000
        dur_s = 12.0
        n = int(sr * dur_s)

        track0 = np.zeros(n, dtype=np.float32)
        track1 = np.zeros(n, dtype=np.float32)
        track0[int(3.0 * sr):int(5.0 * sr)] = _synth_voice_tone(2.0, 150.0, sr, amp=0.5)
        track1[int(6.0 * sr):int(8.0 * sr)] = _synth_voice_tone(2.0, 290.0, sr, amp=0.5)

        with tempfile.TemporaryDirectory() as tmp:
            vid = Path(tmp) / "squad.mp4"
            vid.write_bytes(b"stub-video")
            out_dir = Path(tmp) / "clips"
            p0 = _write_wav(Path(tmp) / "track_0.wav", track0, sr)
            p1 = _write_wav(Path(tmp) / "track_1.wav", track1, sr)
            mix_p = _write_wav(Path(tmp) / "mix.wav", track0 + track1, sr)

            fake_audio = {
                "track_count": 2,
                "active_tracks": [0, 1],
                "muted_tracks": [],
                "track_wavs": [str(p0), str(p1)],
                "whisper_wav": str(mix_p),
                "peaks": [
                    {"timestamp_ms": 4000, "type": "audio_peak", "label": "Audio peak (-6.0 dB)", "confidence": 0.9, "signal": "audio"},
                ],
                "duration_ms": 12000,
                "all_muted": False,
            }

            async def _fake_whisper(*args, **kwargs):
                return {
                    "device": "CPU",
                    "segments": [
                        {"start": 3.0, "end": 5.0, "text": "Watch this snipe"},
                        {"start": 6.0, "end": 8.0, "text": "Insane clutch bro"},
                    ],
                    "words": [
                        {"word": "clutch", "start": 6.8, "end": 7.2, "probability": 0.95, "is_reaction": True, "strong_reaction": True},
                    ],
                }

            captured_render_kwargs: dict = {}

            def _fake_render_with_profiles(
                video_path,
                start_ms,
                end_ms,
                output_path,
                caption_segments=None,
                speaker_profiles=None,
                **kwargs,
            ):
                captured_render_kwargs["caption_segments"] = caption_segments
                captured_render_kwargs["speaker_profiles"] = speaker_profiles
                return {"output_path": output_path}

            custom_profiles = [
                {"speaker_id": "speaker_1", "name": "Host", "color": "#22d3ee"},
                {"speaker_id": "speaker_2", "name": "Duo", "color": "#facc15"},
            ]

            with (
                patch.object(audio, "extract_multitrack_audio_wavs", return_value=fake_audio),
                patch.object(scene, "detect_scene_changes", return_value={"scenes": [], "device": "CPU"}),
                patch.object(whisper_detect, "transcribe_video", side_effect=_fake_whisper),
                patch.object(clip_proc, "extract_preview_clip_h264", side_effect=lambda s, a, b, dst, cev=None: dst),
                patch.object(clip_proc, "render_clip_with_edits", side_effect=_fake_render_with_profiles),
                patch.object(gpu_gate, "exit_detection_job", return_value=0),
            ):
                res = asyncio.run(composite.run_detection(
                    video_path=str(vid),
                    game_id="valorant",
                    signals=["audio", "scene", "whisper"],
                    ollama_url=None,
                    clip_output_dir=str(out_dir),
                    speaker_profiles=custom_profiles,
                ))

            self.assertEqual(len(res["candidates"]), 1)
            clip = res["candidates"][0]

            # Every transcript segment on the clip carries its attributed speaker_id
            clip_segs = clip["transcript_segments"]
            self.assertEqual([s["speaker_id"] for s in clip_segs], ["speaker_1", "speaker_2"])

            # Sane default impact_offset_ms even when Ollama is offline
            expected_offset = max(500, min(clip["duration_ms"] - 500, clip["timestamp_ms"] - clip["start_time_ms"]))
            self.assertEqual(clip["impact_offset_ms"], expected_offset)

            # speaker_profiles forwarded cleanly into render_clip_with_edits
            self.assertEqual(captured_render_kwargs["speaker_profiles"], custom_profiles)
            self.assertEqual(
                [s["speaker_id"] for s in captured_render_kwargs["caption_segments"]],
                ["speaker_1", "speaker_2"],
            )


if __name__ == "__main__":
    unittest.main()
