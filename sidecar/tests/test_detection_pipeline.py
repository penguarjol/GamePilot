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

from detection import audio, cuda_runtime, scene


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


if __name__ == "__main__":
    unittest.main()
