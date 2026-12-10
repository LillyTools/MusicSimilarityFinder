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

    def test_accumulates_small_decoder_frames_to_requested_block_size(self):
        class FakeFrame:
            layout = type("Layout", (), {"nb_channels": 1})()

            def __init__(self, values):
                self.values = np.asarray(values, dtype=np.float32)
                self.samples = int(self.values.size)

            def to_ndarray(self):
                return self.values

        frames = [
            FakeFrame([0.1, 0.2]),
            FakeFrame([0.3, 0.4]),
            FakeFrame([0.5, 0.6]),
            FakeFrame([0.7, 0.8]),
            FakeFrame([0.9, 1.0]),
        ]

        class Packet:
            def decode(self):
                return frames

        class FakeContainer:
            streams = [type("Stream", (), {"type": "audio"})()]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def demux(self, stream):
                return [Packet()]

        class FakeResampler:
            def __init__(self, **kwargs):
                pass

            def resample(self, value):
                return [value] if value is not None else []

        fake_av = type("FakeAV", (), {
            "open": staticmethod(lambda *args, **kwargs: FakeContainer()),
            "AudioResampler": FakeResampler,
            "error": type("Errors", (), {"InvalidDataError": type("InvalidDataError", (Exception,), {})}),
        })

        metrics = {}
        with patch.dict("sys.modules", {"av": fake_av}):
            blocks = list(iter_audio_blocks(
                "small-frames.wav", sample_rate=4, block_seconds=1,
                metrics=metrics,
            ))

        self.assertEqual([block.samples.size for block in blocks], [4, 4, 2])
        self.assertEqual(metrics["decoder_packets"], 1)
        self.assertEqual(metrics["decoder_frames"], 5)
        self.assertEqual(metrics["decoder_invalid_packets"], 0)
        self.assertGreaterEqual(metrics["decoder_demux_seconds"], 0.0)
        self.assertEqual(metrics["decoder_samples"], 10)
        self.assertEqual(metrics["decoder_blocks"], 3)
        self.assertGreaterEqual(metrics["decoder_packet_decode_seconds"], 0.0)
        self.assertGreaterEqual(metrics["decoder_resample_seconds"], 0.0)
        self.assertGreaterEqual(metrics["decoder_buffer_seconds"], 0.0)
        np.testing.assert_allclose(
            np.concatenate([block.samples for block in blocks]),
            np.arange(0.1, 1.1, 0.1, dtype=np.float32),
            atol=1e-6,
        )
        self.assertEqual([block.index for block in blocks], [0, 1, 2])
        self.assertEqual(
            [block.start_seconds for block in blocks],
            [0.0, 1.0, 2.0],
        )

    def test_missing_pyav_gives_an_actionable_install_hint(self):
        with patch.dict("sys.modules", {"av": None}):
            with self.assertRaisesRegex(RuntimeError, "update.bat"):
                next(iter_audio_blocks("not-opened.wav"))


    def test_skips_invalid_packet_and_continues_decoding(self):
        class InvalidDataError(Exception):
            pass

        class FakeFrame:
            samples = 4
            layout = type("Layout", (), {"nb_channels": 1})()

            def to_ndarray(self):
                return np.array([0.1, 0.2, 0.3, 0.4], dtype=np.float32)

        frame = FakeFrame()

        class BadPacket:
            def decode(self):
                raise InvalidDataError("damaged frame")

        class GoodPacket:
            def decode(self):
                return [frame]

        class FakeContainer:
            streams = [type("Stream", (), {"type": "audio"})()]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def demux(self, stream):
                return [BadPacket(), GoodPacket()]

        class FakeResampler:
            def __init__(self, **kwargs):
                pass

            def resample(self, value):
                return [value] if value is not None else []

        fake_av = type("FakeAV", (), {
            "open": staticmethod(lambda *args, **kwargs: FakeContainer()),
            "AudioResampler": FakeResampler,
            "error": type("Errors", (), {"InvalidDataError": InvalidDataError}),
        })

        with patch.dict("sys.modules", {"av": fake_av}):
            blocks = list(iter_audio_blocks("damaged.mp3", sample_rate=4, block_seconds=1))

        self.assertEqual(len(blocks), 1)
        np.testing.assert_allclose(blocks[0].samples, [0.1, 0.2, 0.3, 0.4])

    def test_rejects_invalid_block_size(self):
        with self.assertRaises(ValueError):
            list(iter_audio_blocks("missing.wav", block_seconds=0))


if __name__ == "__main__":
    unittest.main()
