"""Tests for automatic and shared RAM budget management."""
from __future__ import annotations

import threading
import unittest

from music_similarity.memory_budget import (
    MemoryBudget,
    MemoryBudgetExceeded,
    calculate_auto_budget_bytes,
    resolve_memory_budget_bytes,
)


class MemoryBudgetTests(unittest.TestCase):
    def test_auto_budget_leaves_operating_headroom(self):
        mib = 1024 * 1024
        gib = 1024 * mib
        self.assertEqual(calculate_auto_budget_bytes(2 * gib), gib)
        self.assertEqual(calculate_auto_budget_bytes(256 * mib), 128 * mib)

    def test_manual_budget_uses_user_value(self):
        self.assertEqual(
            resolve_memory_budget_bytes("manual", 512, available_bytes=64 * 1024),
            512 * 1024 * 1024,
        )

    def test_reservation_and_idempotent_release(self):
        budget = MemoryBudget(100)
        lease = budget.reserve(75)
        self.assertIsNotNone(lease)
        self.assertEqual(budget.reserved_bytes, 75)
        self.assertEqual(budget.available_bytes, 25)
        lease.release()
        lease.release()
        self.assertEqual(budget.reserved_bytes, 0)

    def test_timeout_and_cancellation(self):
        budget = MemoryBudget(10)
        lease = budget.reserve(10)
        self.assertIsNone(budget.reserve(1, timeout=0))
        cancelled = threading.Event()
        cancelled.set()
        self.assertIsNone(budget.reserve(1, cancel_event=cancelled))
        lease.release()

    def test_oversized_request_fails_instead_of_waiting_forever(self):
        budget = MemoryBudget(10)
        with self.assertRaises(MemoryBudgetExceeded):
            budget.reserve(11)

    def test_context_manager_releases_memory(self):
        budget = MemoryBudget(32)
        with budget.reserve(16):
            self.assertEqual(budget.reserved_bytes, 16)
        self.assertEqual(budget.reserved_bytes, 0)


if __name__ == "__main__":
    unittest.main()
