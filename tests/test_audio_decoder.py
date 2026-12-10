"""Streaming decoder tests using a generated WAV fixture."""
from __future__ import annotations

import tempfile
import unittest
import wave
from unittest.mock import patch
from pathlib import Path

import numpy as np

from music_similarity.audio_decoder import iter_audio_blocks
from music_similarity.memory_budget import MemoryBudget


class AudioDecoderTests(unittest.TestCase):
    def test_yields_bounded_mono_blocks_with_contiguous_timestamps(self):
        sample_rate = 8000
        samples = (np.sin(2 * np.pi * 440 * np.arange(sample_rate * 3) / sample_rate) * 12000)
        pcm = samples.astype("<i2").tobytes()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tone.wav"
            with wave.open(str(path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(sample_rate)
                output.writeframes(pcm)

            blocks = list(iter_audio_blocks(path, sample_rate=sample_rate, block_seconds=0.5))

        self.assertGreater(len(blocks), 1)
        self.assertTrue(all(block.samples.dtype == np.float32 for block in blocks))
        self.assertTrue(all(block.samples.ndim == 1 for block in blocks))
        self.assertTrue(all(block.samples.size <= sample_rate // 2 for block in blocks))
        expected_offset = 0
        for index, block in enumerate(blocks):
            self.assertEqual(block.index, index)
            self.assertAlmostEqual(block.start_seconds, expected_offset / sample_rate, places=6)
            expected_offset += block.samples.size
        self.assertAlmostEqual(expected_offset / sample_rate, 3.0, delta=0.02)

    def test_memory_budget_reservation_is_released_by_consumer(self):
        sample_rate = 8000
        pcm = (np.zeros(sample_rate, dtype="<i2")).tobytes()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "budget.wav"
            with wave.open(str(path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(sample_rate)
                output.writeframes(pcm)

            budget = MemoryBudget(128 * 1024)
            for block in iter_audio_blocks(
                path, sample_rate=sample_rate, block_seconds=0.25,
                memory_budget=budget,
            ):
                self.assertIsNotNone(block.reservation)
                self.assertGreater(budget.reserved_bytes, 0)
                with block:
                    self.assertGreater(block.samples.nbytes, 0)
            self.assertEqual(budget.reserved_bytes, 0)

    def test_missing_pyav_gives_an_actionable_install_hint(self):
        with patch.dict("sys.modules", {"av": None}):
            with self.assertRaisesRegex(RuntimeError, "update.bat"):
                next(iter_audio_blocks("not-opened.wav"))

    def test_rejects_invalid_block_size(self):
        with self.assertRaises(ValueError):
            list(iter_audio_blocks("missing.wav", block_seconds=0))


if __name__ == "__main__":
    unittest.main()
