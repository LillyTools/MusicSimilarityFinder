"""Tests for retaining partial fingerprint metrics across retries and cancellation."""
from __future__ import annotations

import unittest
from threading import Event
from unittest.mock import patch

import numpy as np

from music_similarity.analysis_worker import _fingerprint_file_task
from music_similarity.compute_backend import ComputeBackendError


SAMPLE_RATE = 22_050


class _TestBlock:
    sample_rate = SAMPLE_RATE
    reservation = None

    def __init__(self, samples: np.ndarray) -> None:
        self.samples = samples

    def release(self) -> None:
        return None


class FingerprintAttemptMetricsTests(unittest.TestCase):
    def setUp(self) -> None:
        time_axis = np.arange(SAMPLE_RATE * 2, dtype=np.float32) / SAMPLE_RATE
        self.samples = (
            0.4 * np.sin(2 * np.pi * 440.0 * time_axis)
            + 0.2 * np.sin(2 * np.pi * 880.0 * time_axis)
        ).astype(np.float32)

    def _decoder_blocks(self, *args, **kwargs):
        return [_TestBlock(self.samples.copy())]

    def test_gpu_failure_metrics_are_preserved_when_cpu_retry_succeeds(self):
        class FailingGpuBackend:
            def magnitudes(self, frame_batch, window):
                raise ComputeBackendError("synthetic GPU failure")

        with patch(
            "music_similarity.analysis_worker._iter_bounded_audio_blocks",
            side_effect=self._decoder_blocks,
        ):
            result = _fingerprint_file_task(
                {"file_id": 7, "file_revision": 3, "path": "synthetic.wav"},
                block_seconds=2.0,
                memory_budget_bytes=64 * 1024 * 1024,
                compute_device="opencl:0:1",
                allow_cpu_fallback=True,
                fft_backend_instance=FailingGpuBackend(),
            )

        self.assertFalse(result["cancelled"])
        self.assertEqual(result["compute_device"], "cpu")
        self.assertEqual(len(result["attempts"]), 2)
        gpu_attempt, cpu_attempt = result["attempts"]
        self.assertFalse(gpu_attempt["completed"])
        self.assertEqual(gpu_attempt["compute_device"], "opencl:0:1")
        self.assertEqual(gpu_attempt["fingerprint_metrics"]["fft_attempts"], 1)
        self.assertEqual(gpu_attempt["fingerprint_metrics"]["fft_failed_calls"], 1)
        self.assertTrue(cpu_attempt["completed"])
        self.assertEqual(cpu_attempt["compute_device"], "cpu")
        self.assertGreater(cpu_attempt["fingerprint_metrics"]["fft_frames"], 0)

    def test_cancelled_task_returns_partial_gpu_metrics(self):
        cancel_event = Event()

        class CancellingGpuBackend:
            def magnitudes(self, frame_batch, window):
                windowed = np.asarray(frame_batch, dtype=np.float32) * window[None, :]
                output = np.abs(np.fft.rfft(windowed, axis=1)).astype(np.float32)
                cancel_event.set()
                return output

            def last_call_stats(self):
                return {
                    "lock_wait_seconds": 0.001,
                    "service_seconds": 0.002,
                    "success": True,
                }

        with patch(
            "music_similarity.analysis_worker._iter_bounded_audio_blocks",
            side_effect=self._decoder_blocks,
        ):
            result = _fingerprint_file_task(
                {"file_id": 8, "file_revision": 4, "path": "cancelled.wav"},
                block_seconds=2.0,
                memory_budget_bytes=64 * 1024 * 1024,
                cancel_event=cancel_event,
                compute_device="opencl:0:1",
                fft_backend_instance=CancellingGpuBackend(),
            )

        self.assertTrue(result["cancelled"])
        self.assertEqual(len(result["attempts"]), 1)
        metrics = result["attempts"][0]["fingerprint_metrics"]
        self.assertEqual(metrics["fft_attempts"], 1)
        self.assertGreater(metrics["fft_frames"], 0)
        self.assertAlmostEqual(metrics["fft_lock_wait_seconds"], 0.001)
        self.assertAlmostEqual(metrics["fft_backend_service_seconds"], 0.002)


if __name__ == "__main__":
    unittest.main()
