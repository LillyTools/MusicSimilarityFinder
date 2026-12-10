"""Tests for CPU process-pool sizing and resource limits."""
from __future__ import annotations

import unittest

from music_similarity.analysis_worker import resolve_cpu_worker_count, resolve_gpu_worker_count


class ParallelWorkerResolutionTests(unittest.TestCase):
    def test_auto_uses_multiple_available_cores_up_to_default_limit(self):
        self.assertEqual(
            resolve_cpu_worker_count(
                {"enabled": True, "cpu_workers": "auto", "io_workers": "auto"},
                4 * 1024 * 1024 * 1024,
                cpu_count=16,
            ),
            8,
        )

    def test_manual_cpu_and_io_limits_are_both_respected(self):
        self.assertEqual(
            resolve_cpu_worker_count(
                {"enabled": True, "cpu_workers": 12, "io_workers": 3},
                4 * 1024 * 1024 * 1024,
                cpu_count=16,
            ),
            3,
        )

    def test_ram_budget_limits_process_count(self):
        self.assertEqual(
            resolve_cpu_worker_count(
                {"enabled": True, "cpu_workers": 16, "io_workers": 16},
                1024 * 1024 * 1024,
                cpu_count=16,
            ),
            4,
        )

    def test_small_ram_budget_keeps_one_process(self):
        self.assertEqual(
            resolve_cpu_worker_count(
                {"enabled": True, "cpu_workers": 8, "io_workers": 8},
                256 * 1024 * 1024,
                cpu_count=16,
            ),
            1,
        )

    def test_disabled_parallel_processing_is_single_worker(self):
        self.assertEqual(
            resolve_cpu_worker_count(
                {"enabled": False, "cpu_workers": 16, "io_workers": 16},
                4 * 1024 * 1024 * 1024,
                cpu_count=16,
            ),
            1,
        )


    def test_gpu_pipeline_uses_multiple_file_workers_but_caps_at_four(self):
        self.assertEqual(
            resolve_gpu_worker_count(
                {"enabled": True, "cpu_workers": "auto", "io_workers": "auto"},
                4 * 1024 * 1024 * 1024,
                cpu_count=16,
            ),
            4,
        )

    def test_gpu_pipeline_respects_manual_worker_limits(self):
        self.assertEqual(
            resolve_gpu_worker_count(
                {"enabled": True, "cpu_workers": 8, "io_workers": 2},
                4 * 1024 * 1024 * 1024,
                cpu_count=16,
            ),
            2,
        )

    def test_gpu_pipeline_respects_ram_budget(self):
        self.assertEqual(
            resolve_gpu_worker_count(
                {"enabled": True, "cpu_workers": 8, "io_workers": 8},
                512 * 1024 * 1024,
                cpu_count=16,
            ),
            2,
        )

    def test_gpu_pipeline_respects_disabled_parallel_processing(self):
        self.assertEqual(
            resolve_gpu_worker_count(
                {"enabled": False, "cpu_workers": 8, "io_workers": 8},
                4 * 1024 * 1024 * 1024,
                cpu_count=16,
            ),
            1,
        )

    def test_auto_resolves_to_one_worker_on_single_core_machine(self):
        self.assertEqual(
            resolve_cpu_worker_count(
                {"enabled": True, "cpu_workers": "auto", "io_workers": "auto"},
                1024 * 1024 * 1024,
                cpu_count=1,
            ),
            1,
        )


if __name__ == "__main__":
    unittest.main()
