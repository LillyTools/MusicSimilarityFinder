"""Tests for bounded task queue back-pressure and shutdown."""
from __future__ import annotations

import threading
import unittest
from unittest.mock import patch

import numpy as np

from music_similarity.analysis_worker import _iter_bounded_audio_blocks
from music_similarity.audio_decoder import AudioBlock
from music_similarity.bounded_queue import BoundedTaskQueue
from music_similarity.memory_budget import MemoryBudget


class BoundedTaskQueueTests(unittest.TestCase):
    def test_capacity_applies_back_pressure(self):
        queue = BoundedTaskQueue[int](maxsize=1)
        self.assertTrue(queue.put(1))
        self.assertFalse(queue.put(2, timeout=0))
        self.assertEqual(queue.qsize(), 1)
        self.assertEqual(queue.get(timeout=0), 1)
        queue.task_done()
        self.assertTrue(queue.put(2, timeout=0))
        self.assertEqual(queue.get(timeout=0), 2)
        queue.task_done()
        self.assertTrue(queue.join(timeout=0.1))

    def test_close_drains_existing_tasks_then_stops(self):
        queue = BoundedTaskQueue[str](maxsize=2)
        queue.put("first")
        queue.put("second")
        queue.close()
        self.assertFalse(queue.put("third", timeout=0))
        self.assertEqual(queue.get(timeout=0), "first")
        queue.task_done()
        self.assertEqual(queue.get(timeout=0), "second")
        queue.task_done()
        self.assertIsNone(queue.get(timeout=0))
        self.assertTrue(queue.join(timeout=0.1))

    def test_close_can_discard_pending_tasks(self):
        queue = BoundedTaskQueue[int](maxsize=3)
        queue.put(1)
        queue.put(2)
        queue.close(discard_pending=True)
        self.assertEqual(queue.qsize(), 0)
        self.assertTrue(queue.join(timeout=0.1))
        self.assertIsNone(queue.get(timeout=0))

    def test_cancelled_put_and_get(self):
        queue = BoundedTaskQueue[int](maxsize=1)
        cancelled = threading.Event()
        cancelled.set()
        self.assertFalse(queue.put(1, cancel_event=cancelled))
        self.assertIsNone(queue.get(cancel_event=cancelled))
        self.assertEqual(queue.qsize(), 0)

    def test_none_is_reserved_for_queue_end(self):
        queue = BoundedTaskQueue(maxsize=1)
        with self.assertRaises(ValueError):
            queue.put(None)




class BoundedAudioPipelineTests(unittest.TestCase):
    @staticmethod
    def _block(index: int, budget: MemoryBudget) -> AudioBlock:
        reservation = budget.reserve(256, timeout=0.1)
        if reservation is None:
            raise RuntimeError("test block could not reserve memory")
        return AudioBlock(
            index=index,
            start_seconds=float(index),
            sample_rate=22_050,
            samples=np.full(64, index, dtype=np.float32),
            reservation=reservation,
        )

    def test_decode_producer_preserves_order_and_releases_memory(self):
        budget = MemoryBudget(4096)

        def fake_decoder(*_args, **_kwargs):
            for index in range(8):
                yield self._block(index, budget)

        with patch("music_similarity.analysis_worker.iter_audio_blocks", side_effect=fake_decoder):
            received = []
            for block in _iter_bounded_audio_blocks(
                "mock.wav", sample_rate=22_050, block_seconds=1.0,
                memory_budget=budget, cancel_event=threading.Event(), queue_size=1,
            ):
                received.append((block.index, int(block.samples[0])))

        self.assertEqual(received, [(index, index) for index in range(8)])
        self.assertEqual(budget.reserved_bytes, 0)

    def test_decoder_error_is_forwarded_after_queued_blocks_are_drained(self):
        budget = MemoryBudget(4096)

        def failing_decoder(*_args, **_kwargs):
            yield self._block(0, budget)
            raise OSError("synthetic decoder failure")

        with patch("music_similarity.analysis_worker.iter_audio_blocks", side_effect=failing_decoder):
            with self.assertRaisesRegex(RuntimeError, "synthetic decoder failure"):
                list(_iter_bounded_audio_blocks(
                    "broken.wav", sample_rate=22_050, block_seconds=1.0,
                    memory_budget=budget, cancel_event=threading.Event(), queue_size=1,
                ))
        self.assertEqual(budget.reserved_bytes, 0)

    def test_cancelled_producer_releases_rejected_block(self):
        budget = MemoryBudget(4096)
        cancelled = threading.Event()
        cancelled.set()

        def fake_decoder(*_args, **_kwargs):
            yield self._block(0, budget)

        with patch("music_similarity.analysis_worker.iter_audio_blocks", side_effect=fake_decoder):
            received = list(_iter_bounded_audio_blocks(
                "cancel.wav", sample_rate=22_050, block_seconds=1.0,
                memory_budget=budget, cancel_event=cancelled, queue_size=1,
            ))
        self.assertEqual(received, [])
        self.assertEqual(budget.reserved_bytes, 0)

    def test_closing_consumer_early_drains_queue_and_joins_producer(self):
        budget = MemoryBudget(8192)
        produced = []

        def fake_decoder(*_args, **_kwargs):
            for index in range(50):
                produced.append(index)
                yield self._block(index, budget)

        with patch("music_similarity.analysis_worker.iter_audio_blocks", side_effect=fake_decoder):
            stream = _iter_bounded_audio_blocks(
                "early-close.wav", sample_rate=22_050, block_seconds=1.0,
                memory_budget=budget, cancel_event=threading.Event(), queue_size=1,
            )
            next(stream)
            stream.close()

        self.assertLessEqual(len(produced), 4)
        self.assertEqual(budget.reserved_bytes, 0)


if __name__ == "__main__":
    unittest.main()
