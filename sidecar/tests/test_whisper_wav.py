from __future__ import annotations

import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from detection.whisper_detect import _load_pcm16_wav_mono


class WhisperWavLoaderTests(unittest.TestCase):
    def test_load_pcm16_wav_mono_normalizes_samples(self):
        samples_i16 = [0, 16384, -16384, 32767, -32768]
        raw_bytes = struct.pack(f"<{len(samples_i16)}h", *samples_i16)

        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "sample.wav"
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(raw_bytes)

            audio = _load_pcm16_wav_mono(wav_path)

        self.assertEqual(audio.dtype, np.float32)
        self.assertEqual(audio.ndim, 1)
        self.assertEqual(audio.shape, (len(samples_i16),))
        expected = np.array(samples_i16, dtype=np.float32) / 32768.0
        np.testing.assert_allclose(audio, expected, rtol=0, atol=1e-7)

    def test_load_pcm16_wav_mono_rejects_stereo(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "stereo.wav"
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(struct.pack("<4h", 0, 0, 1000, -1000))

            with self.assertRaises(ValueError):
                _load_pcm16_wav_mono(wav_path)


if __name__ == "__main__":
    unittest.main()
