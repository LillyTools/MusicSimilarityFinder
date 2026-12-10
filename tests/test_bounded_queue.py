"""Tests for bounded task queue back-pressure and shutdown."""
from __future__ import annotations

import threading
import unittest

from music_similarity.bounded_queue import BoundedTaskQueue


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


if __name__ == "__main__":
    unittest.main()
