"""Synthetic signal tests for the experimental audio landmark fingerprint."""
from __future__ import annotations

import unittest

import numpy as np

from music_similarity.audio_fingerprint import (
    FINGERPRINT_VERSION,
    AudioFingerprint,
    _frame_peaks,
    _frame_peaks_batch,
    compare_audio_fingerprints,
    extract_audio_fingerprint,
)
from music_similarity.memory_budget import MemoryBudget


SAMPLE_RATE = 22_050
HOP_SIZE = 512


def _musical_test_signal(seed: int = 73, seconds: float = 18.0) -> np.ndarray:
    """Create deterministic changing harmonic content without external fixtures."""
    rng = np.random.default_rng(seed)
    segment_seconds = 0.45
    segment_samples = int(segment_seconds * SAMPLE_RATE)
    total_samples = int(seconds * SAMPLE_RATE)
    frequencies = np.asarray(
        [146.83, 164.81, 196.00, 220.00, 246.94, 293.66, 329.63,
         392.00, 440.00, 493.88, 587.33, 659.25, 783.99, 880.00],
        dtype=np.float64,
    )
    note_count = (total_samples + segment_samples - 1) // segment_samples
    notes = rng.integers(0, len(frequencies), size=note_count)
    output = np.zeros(total_samples, dtype=np.float32)
    phase = 0.0
    offset = 0

    for note in notes:
        length = min(segment_samples, total_samples - offset)
        time_axis = np.arange(length, dtype=np.float64) / SAMPLE_RATE
        frequency = float(frequencies[note])
        fundamental = np.sin(2.0 * np.pi * frequency * time_axis + phase)
        second = 0.35 * np.sin(2.0 * np.pi * frequency * 2.0 * time_axis + phase * 0.7)
        third = 0.13 * np.sin(2.0 * np.pi * frequency * 3.0 * time_axis + phase * 0.4)
        envelope = np.minimum(
            1.0,
            np.minimum(
                np.arange(length, dtype=np.float64) / max(1.0, 0.015 * SAMPLE_RATE),
                np.arange(length - 1, -1, -1, dtype=np.float64) / max(1.0, 0.015 * SAMPLE_RATE),
            ),
        )
        segment = (fundamental + second + third) * envelope * 0.25
        output[offset:offset + length] = segment.astype(np.float32)
        phase = float((phase + 2.0 * np.pi * frequency * length / SAMPLE_RATE) % (2.0 * np.pi))
        offset += length

    return output


def _extract(
    samples: np.ndarray,
    block_seconds: float = 2.0,
    budget=None,
    metrics: dict[str, float | int] | None = None,
) -> AudioFingerprint:
    block_samples = max(1, int(block_seconds * SAMPLE_RATE))

    def blocks():
        for start in range(0, samples.size, block_samples):
            yield type(
                "TestAudioBlock",
                (),
                {
                    "samples": samples[start:start + block_samples],
                    "sample_rate": SAMPLE_RATE,
                    "reservation": None,
                    "release": lambda self: None,
                },
            )()

    return extract_audio_fingerprint(
        blocks(),
        sample_rate=SAMPLE_RATE,
        hop_size=HOP_SIZE,
        memory_budget=budget,
        metrics=metrics,
    )


class AudioFingerprintTests(unittest.TestCase):
    def test_gain_and_leading_trailing_silence_keep_high_landmark_overlap(self):
        original = _musical_test_signal()
        silence = np.zeros(HOP_SIZE * 8, dtype=np.float32)
        altered = np.concatenate((silence, original * 0.37, silence))

        fingerprint_a = _extract(original)
        fingerprint_b = _extract(altered, block_seconds=1.3)
        comparison = compare_audio_fingerprints(fingerprint_a, fingerprint_b)

        self.assertGreater(fingerprint_a.landmark_count, 100)
        self.assertGreater(fingerprint_b.landmark_count, 100)
        self.assertGreater(comparison.matched_landmarks, 40)
        self.assertGreater(comparison.similarity_score, 0.45)
        self.assertAlmostEqual(
            comparison.alignment_offset_seconds,
            len(silence) / SAMPLE_RATE,
            delta=HOP_SIZE / SAMPLE_RATE * 2.5,
        )

    def test_different_note_order_has_lower_overlap_than_same_recording(self):
        original = _musical_test_signal(seed=91)
        reversed_notes = _musical_test_signal(seed=91)[::-1].copy()
        changed_sequence = _extract(reversed_notes)
        original_fingerprint = _extract(original)
        same = compare_audio_fingerprints(original_fingerprint, original_fingerprint)
        different = compare_audio_fingerprints(original_fingerprint, changed_sequence)

        self.assertGreater(same.similarity_score, 0.95)
        self.assertLess(different.similarity_score, same.similarity_score)


    def test_shared_gpu_backend_can_be_injected_for_multiple_file_workers(self):
        class FakeFftBackend:
            calls = 0

            def magnitudes(self, frame_batch, window):
                self.calls += 1
                windowed = np.asarray(frame_batch, dtype=np.float32) * window[None, :]
                return np.abs(np.fft.rfft(windowed, axis=1)).astype(np.float32)

        class TestBlock:
            sample_rate = SAMPLE_RATE
            reservation = None

            def __init__(self, samples):
                self.samples = samples

            def release(self):
                return None

        backend = FakeFftBackend()
        fingerprint = extract_audio_fingerprint(
            [TestBlock(_musical_test_signal(seconds=1.5))],
            sample_rate=SAMPLE_RATE,
            hop_size=HOP_SIZE,
            compute_device="opencl:0:0",
            fft_backend_instance=backend,
        )
        self.assertGreater(backend.calls, 0)
        self.assertGreater(fingerprint.frame_count, 0)


    def test_vectorized_peak_selection_matches_single_frame_reference(self):
        rng = np.random.default_rng(8241)
        batch = rng.random((48, 2049), dtype=np.float32)
        for row in range(batch.shape[0]):
            bins = rng.integers(20, 1800, size=6)
            batch[row, bins] += rng.uniform(2.0, 5.0, size=bins.size)
        actual = _frame_peaks_batch(
            batch,
            min_bin=7,
            max_bin=1800,
            peak_count=5,
        )
        for index, row in enumerate(batch):
            expected = _frame_peaks(
                row,
                min_bin=7,
                max_bin=1800,
                peak_count=5,
            )
            observed = [int(value) for value in actual[index] if value >= 0]
            self.assertEqual(observed, expected)

    def test_landmarks_are_independent_of_decoder_block_boundaries(self):
        samples = _musical_test_signal(seconds=7.0)
        large_blocks = _extract(samples, block_seconds=3.5)
        small_blocks = _extract(samples, block_seconds=0.17)
        np.testing.assert_array_equal(large_blocks.landmarks, small_blocks.landmarks)
        self.assertEqual(large_blocks.frame_count, small_blocks.frame_count)


    def test_stage_metrics_report_counts_and_processing_times(self):
        samples = _musical_test_signal(seconds=3.0)
        metrics = {}
        fingerprint = _extract(samples, block_seconds=0.75, metrics=metrics)

        self.assertEqual(metrics["input_samples"], samples.size)
        self.assertEqual(metrics["fft_frames"], fingerprint.frame_count)
        self.assertEqual(metrics["peak_frames"], fingerprint.frame_count)
        self.assertEqual(metrics["final_landmarks"], fingerprint.landmark_count)
        self.assertGreater(metrics["fft_calls"], 0)
        self.assertEqual(metrics["fft_attempts"], metrics["fft_calls"])
        self.assertEqual(metrics["fft_failed_calls"], 0)
        self.assertGreater(metrics["input_blocks"], 1)
        for key in (
            "setup_seconds",
            "input_wait_seconds",
            "buffer_prepare_seconds",
            "batch_prepare_seconds",
            "fft_seconds",
            "fft_call_seconds",
            "peak_extraction_seconds",
            "landmark_build_seconds",
            "finalize_seconds",
            "extract_wall_seconds",
        ):
            self.assertGreaterEqual(metrics[key], 0.0)

    def test_landmarks_are_independent_of_gpu_fft_batch_size(self):
        from unittest.mock import patch

        samples = _musical_test_signal(seconds=8.0)
        with patch("music_similarity.audio_fingerprint._MAX_FFT_BATCH_FRAMES", 32):
            small_batches = _extract(samples, block_seconds=8.0)
        with patch("music_similarity.audio_fingerprint._MAX_FFT_BATCH_FRAMES", 512):
            large_batches = _extract(samples, block_seconds=8.0)
        np.testing.assert_array_equal(
            small_batches.landmarks,
            large_batches.landmarks,
        )
        self.assertEqual(small_batches.frame_count, large_batches.frame_count)

    def test_landmark_payload_round_trip(self):
        fingerprint = _extract(_musical_test_signal(seconds=4.0))
        restored = AudioFingerprint.from_bytes(
            fingerprint.to_bytes(),
            frame_count=fingerprint.frame_count,
            sample_rate=fingerprint.sample_rate,
            hop_size=fingerprint.hop_size,
            algorithm_version=FINGERPRINT_VERSION,
        )
        self.assertEqual(restored.landmark_count, fingerprint.landmark_count)
        np.testing.assert_array_equal(restored.landmarks, fingerprint.landmarks)

    def test_silence_returns_empty_fingerprint_and_zero_score(self):
        silence = np.zeros(SAMPLE_RATE * 2, dtype=np.float32)
        first = _extract(silence)
        second = _extract(silence)
        comparison = compare_audio_fingerprints(first, second)
        self.assertEqual(first.landmark_count, 0)
        self.assertEqual(comparison.similarity_score, 0.0)
        self.assertEqual(comparison.matched_landmarks, 0)

    def test_memory_reservations_return_to_zero(self):
        samples = _musical_test_signal(seconds=3.0)
        budget = MemoryBudget(8 * 1024 * 1024)
        _extract(samples, block_seconds=0.5, budget=budget)
        self.assertEqual(budget.reserved_bytes, 0)


if __name__ == "__main__":
    unittest.main()
