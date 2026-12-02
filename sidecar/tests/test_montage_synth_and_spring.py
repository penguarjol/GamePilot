"""Tests for v3.6.0 procedural audio synthesis, spring-physics overlay, and sub-bass beat tracking."""
from __future__ import annotations

import importlib.util
import inspect
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import cv2
import numpy as np

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from processing.audio_synth import (
    render_beat_synth_track,
    synth_808_impact,
    synth_riser,
    synth_whoosh,
)
from processing.compilation import (
    analyze_music_track,
    build_themed_compilation,
    create_compilation,
    prewarm_audio_models,
)
from processing.spring_overlay import (
    DampedSpring,
    apply_spring_beat_fx_to_video,
    evaluate_spring_envelope,
    render_edge_card_png,
)

HAS_LIBROSA = importlib.util.find_spec("librosa") is not None


def _read_wav_stereo_float(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32767.0
    return pcm.reshape(-1, ch), sr


def _write_synthetic_128bpm_kick_wav(path: Path, duration_s: float = 10.0, bpm: float = 128.0, sr: int = 22050) -> list[float]:
    """Generate a synthetic 128 BPM sub-bass kick track (115 Hz -> 42 Hz) and return true beat times."""
    n_samples = int(round(duration_s * sr))
    buf = np.zeros(n_samples, dtype=np.float32)
    period = 60.0 / bpm

    k_len = int(round(0.22 * sr))
    tk = np.linspace(0.0, 0.22, k_len, endpoint=False, dtype=np.float64)
    f_k = 42.0 + (115.0 - 42.0) * np.exp(-tk / 0.028)
    phase = 2.0 * np.pi * np.cumsum(f_k) / float(sr)
    kick = (np.sin(phase) * (1.0 - np.exp(-tk / 0.002)) * np.exp(-tk / 0.075)).astype(np.float32)

    true_beats: list[float] = []
    t = 0.25
    beat_idx = 0
    while t + 0.25 < duration_s:
        true_beats.append(t)
        start = int(round(t * sr))
        end = min(n_samples, start + k_len)
        gain = 0.92 if (beat_idx % 4 == 0) else 0.72
        buf[start:end] += kick[: end - start] * gain
        t += period
        beat_idx += 1

    rng = np.random.default_rng(128)
    buf += rng.standard_normal(n_samples).astype(np.float32) * 0.015
    buf = np.clip(buf, -0.95, 0.95)

    pcm16 = np.round(buf * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())
    return true_beats


class TestMontageSynthAndSpring(unittest.TestCase):
    def test_audio_synth_primitives_shape_and_headroom(self):
        sr = 48000
        riser = synth_riser(1.2, sr=sr)
        impact = synth_808_impact(0.65, sr=sr)
        whoosh = synth_whoosh(0.35, sr=sr)

        self.assertEqual(riser.shape, (int(round(1.2 * sr)), 2))
        self.assertEqual(impact.shape, (int(round(0.65 * sr)), 2))
        self.assertEqual(whoosh.shape, (int(round(0.35 * sr)), 2))

        for arr in (riser, impact, whoosh):
            self.assertEqual(arr.dtype, np.float32)
            peak = float(np.max(np.abs(arr)))
            self.assertGreater(peak, 0.2)
            self.assertLessEqual(peak, 0.95)

    def test_render_beat_synth_track_zero_clipping_and_drop_alignment(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            sr = 48000
            duration_s = 6.0
            beat_times = [0.5 * i for i in range(1, 12)]
            drop_times = [2.0, 4.0]
            cut_times = [1.5, 3.5]
            out_wav = tmp_path / "synth_fx.wav"

            meta = render_beat_synth_track(
                duration_s=duration_s,
                beat_times_s=beat_times,
                drop_times_s=drop_times,
                cut_times_s=cut_times,
                sr=sr,
                out_wav_path=out_wav,
            )

            self.assertEqual(meta["wav_path"], str(out_wav))
            self.assertLessEqual(meta["peak_amplitude"], 0.95)
            self.assertEqual(meta["n_impacts"], 2)
            self.assertEqual(meta["n_risers"], 2)
            self.assertEqual(meta["n_whooshes"], 2)
            self.assertEqual(meta["n_samples"], int(round(duration_s * sr)))

            audio, read_sr = _read_wav_stereo_float(out_wav)
            self.assertEqual(read_sr, sr)
            self.assertEqual(audio.shape, (int(round(duration_s * sr)), 2))
            self.assertLessEqual(float(np.max(np.abs(audio))), 0.955)

            for t_drop in drop_times:
                idx = int(round(t_drop * sr))
                impact_window = audio[idx : idx + int(0.08 * sr)]
                quiet_window = audio[int(0.05 * sr) : int(0.15 * sr)]
                impact_rms = float(np.sqrt(np.mean(impact_window ** 2)))
                quiet_rms = float(np.sqrt(np.mean(quiet_window ** 2)))
                self.assertGreater(impact_rms, 0.15)
                self.assertGreater(impact_rms, quiet_rms * 5.0)

    def test_render_beat_synth_track_dense_overlap_never_clips(self):
        meta = render_beat_synth_track(
            duration_s=3.0,
            beat_times_s=[0.5, 1.0, 1.5, 2.0],
            drop_times_s=[1.0, 1.05, 1.1, 1.15],
            cut_times_s=[1.0, 1.05, 1.1],
        )
        self.assertLessEqual(meta["peak_amplitude"], 0.95)

    def test_damped_spring_impulse_and_convergence(self):
        spring = DampedSpring(stiffness=180.0, damping=12.0, mass=0.8)
        times = np.linspace(0.0, 3.0, 3001)
        env = evaluate_spring_envelope(times, trigger_times_s=[0.5], stiffness=180.0, damping=12.0, mass=0.8)

        self.assertEqual(float(np.max(env[times <= 0.5])), 0.0)
        peak_idx = int(np.argmax(env))
        self.assertGreaterEqual(float(env[peak_idx]), 0.95)
        self.assertLessEqual(float(env[peak_idx]), 1.05)
        self.assertGreater(float(times[peak_idx]), 0.52)
        self.assertLess(float(times[peak_idx]), 0.70)
        self.assertLess(float(np.max(env[times >= 2.5])), 1e-3)

        step_vals = spring.step(np.linspace(0.0, 2.5, 1000))
        self.assertGreater(float(np.max(step_vals)), 1.05)
        self.assertLess(abs(float(step_vals[-1]) - 1.0), 1e-3)

        x, v = 0.0, 0.0
        for _ in range(400):
            x, v = spring.step_rk4(x, v, dt=0.005, target=1.0)
        self.assertLess(abs(x - 1.0), 1e-3)

    def test_spring_envelope_superposition_above_one(self):
        times = np.linspace(0.0, 2.0, 2001)
        env = evaluate_spring_envelope(times, trigger_times_s=[0.5, 0.54])
        self.assertGreaterEqual(float(np.min(env)), 0.0)
        self.assertGreater(float(np.max(env)), 1.2)

    def test_render_edge_card_png_rgba_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            out_png = Path(td) / "card_fallback.png"
            res = render_edge_card_png(
                title="ACE CLUTCH",
                subtitle="4 HIGHLIGHTS - 128 BPM",
                out_png_path=out_png,
                width=640,
                height=360,
                force_fallback=True,
            )
            self.assertTrue(Path(res).is_file())
            img = cv2.imread(res, cv2.IMREAD_UNCHANGED)
            self.assertIsNotNone(img)
            self.assertEqual(img.shape, (360, 640, 4))
            self.assertEqual(int(img[2, 2, 3]), 0)
            self.assertGreater(int(img[180, 320, 3]), 150)

    def test_apply_spring_beat_fx_to_video_smoke(self):
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            in_mp4 = tmp_path / "in.mp4"
            out_mp4 = tmp_path / "out_fx.mp4"
            card_png = tmp_path / "card.png"

            fourcc = cv2.VideoWriter_fourcc(*"mp4v")
            writer = cv2.VideoWriter(str(in_mp4), fourcc, 30.0, (320, 180))
            for i in range(30):
                frame = np.full((180, 320, 3), (30 + i * 3, 45, 70), dtype=np.uint8)
                writer.write(frame)
            writer.release()

            render_edge_card_png("MONTAGE", "TEST", card_png, width=320, height=180, force_fallback=True)
            meta = apply_spring_beat_fx_to_video(
                input_video=str(in_mp4),
                output_video=str(out_mp4),
                beat_times_s=[0.25, 0.5, 0.75],
                drop_times_s=[0.5],
                title_card_png=str(card_png),
                card_duration_s=0.8,
            )
            self.assertTrue(out_mp4.is_file() and out_mp4.stat().st_size > 1000)
            self.assertEqual(meta["frames_processed"], 30)
            self.assertEqual(meta["width"], 320)
            self.assertEqual(meta["height"], 180)
            self.assertTrue(meta["title_card_applied"])

    def test_subbass_beat_tracker_128bpm_mae(self):
        with tempfile.TemporaryDirectory() as td:
            wav_path = Path(td) / "kick_128bpm.wav"
            true_beats = _write_synthetic_128bpm_kick_wav(wav_path, duration_s=10.0, bpm=128.0)

            info = analyze_music_track(str(wav_path))
            detected = info["beat_times_s"]
            self.assertGreaterEqual(len(detected), 8)

            if HAS_LIBROSA:
                self.assertGreaterEqual(info["bpm"], 124.0)
                self.assertLessEqual(info["bpm"], 132.0)
                interior_true = true_beats[2:-2]
                errors_ms = [min(abs(tb - db) for db in detected) * 1000.0 for tb in interior_true]
                mae_ms = float(np.mean(errors_ms))
                self.assertLess(mae_ms, 15.0, f"Beat tracker MAE {mae_ms:.2f} ms exceeded 15 ms (bpm={info['bpm']})")

            info_cached = analyze_music_track(str(wav_path))
            self.assertEqual(info_cached["beat_times_s"], info["beat_times_s"])
            self.assertEqual(info_cached["bpm"], info["bpm"])

    def test_prewarm_and_compilation_signature_backward_compatible(self):
        res = prewarm_audio_models()
        self.assertIsInstance(res, bool)
        if HAS_LIBROSA:
            self.assertTrue(res)
        self.assertIs(create_compilation, build_themed_compilation)

        sig = inspect.signature(create_compilation)
        self.assertFalse(sig.parameters["spring_fx"].default)
        self.assertFalse(sig.parameters["synth_audio_fx"].default)


if __name__ == "__main__":
    unittest.main()
