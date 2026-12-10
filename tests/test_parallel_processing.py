"""Tests for CPU process-pool sizing and resource limits."""
from __future__ import annotations

import unittest

from music_similarity.analysis_worker import (
    AdaptiveGpuWorkerController,
    GpuDeviceScheduler,
    resolve_cpu_worker_count,
    resolve_gpu_worker_count,
)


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


    def test_gpu_pipeline_uses_multiple_file_workers_by_default(self):
        self.assertEqual(
            resolve_gpu_worker_count(
                {"enabled": True, "cpu_workers": "auto", "io_workers": "auto"},
                4 * 1024 * 1024 * 1024,
                cpu_count=16,
            ),
            8,
        )

    def test_gpu_pipeline_respects_manual_worker_limits(self):
        self.assertEqual(
            resolve_gpu_worker_count(
                {"enabled": True, "cpu_workers": 8, "io_workers": 16, "gpu_workers": 12},
                4 * 1024 * 1024 * 1024,
                cpu_count=16,
            ),
            12,
        )


    def test_manual_gpu_worker_count_is_not_capped_by_auto_io_limit(self):
        self.assertEqual(
            resolve_gpu_worker_count(
                {"enabled": True, "gpu_workers": 16, "io_workers": "auto"},
                4 * 1024 * 1024 * 1024,
                cpu_count=16,
            ),
            16,
        )

    def test_gpu_pipeline_respects_io_limit(self):
        self.assertEqual(
            resolve_gpu_worker_count(
                {"enabled": True, "io_workers": 3, "gpu_workers": 16},
                4 * 1024 * 1024 * 1024,
                cpu_count=16,
            ),
            3,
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


    def test_gpu_device_scheduler_distributes_tasks_across_devices(self):
        scheduler = GpuDeviceScheduler(["opencl:0:0", "opencl:0:1"])
        assigned = [scheduler.acquire() for _ in range(4)]
        self.assertEqual(
            assigned,
            ["opencl:0:0", "opencl:0:1", "opencl:0:0", "opencl:0:1"],
        )
        self.assertEqual(scheduler.loads, {"opencl:0:0": 2, "opencl:0:1": 2})
        for device_id in assigned:
            scheduler.release(device_id)
        self.assertEqual(scheduler.loads, {"opencl:0:0": 0, "opencl:0:1": 0})


    def test_gpu_device_scheduler_weights_workload_by_compute_units(self):
        scheduler = GpuDeviceScheduler(
            ["amd-igpu", "rx6600"],
            weights={"amd-igpu": 1, "rx6600": 14},
        )
        assigned = [scheduler.acquire() for _ in range(8)]
        self.assertEqual(assigned.count("amd-igpu"), 1)
        self.assertEqual(assigned.count("rx6600"), 7)

    def test_gpu_device_scheduler_reuses_device_that_finishes_earlier(self):
        scheduler = GpuDeviceScheduler(["gpu-a", "gpu-b"])
        first = scheduler.acquire()
        second = scheduler.acquire()
        self.assertEqual({first, second}, {"gpu-a", "gpu-b"})
        scheduler.release(first)
        self.assertEqual(scheduler.acquire(), first)


    def test_adaptive_gpu_workers_ramp_up_when_throughput_improves(self):
        controller = AdaptiveGpuWorkerController(3, sample_size=2)
        self.assertEqual(controller.target_workers, 1)
        controller.observe(1000, 1.0)
        self.assertEqual(controller.target_workers, 1)
        self.assertEqual(controller.observe(1000, 1.0), 2)
        controller.observe(650, 1.0)
        self.assertEqual(controller.observe(650, 1.0), 3)
        self.assertEqual(controller.best_workers, 2)

    def test_adaptive_gpu_workers_back_off_when_extra_worker_slows_down(self):
        controller = AdaptiveGpuWorkerController(4, sample_size=2)
        controller.observe(1000, 1.0)
        controller.observe(1000, 1.0)
        self.assertEqual(controller.target_workers, 2)
        controller.observe(300, 1.0)
        self.assertEqual(controller.observe(300, 1.0), 1)
        self.assertEqual(controller.target_workers, 1)


    def test_adaptive_gpu_workers_rebaseline_after_sustained_slowdown(self):
        controller = AdaptiveGpuWorkerController(3, sample_size=2)
        controller.observe(1000, 1.0)
        controller.observe(1000, 1.0)  # 1 -> 2
        controller.observe(650, 1.0)
        controller.observe(650, 1.0)  # 2 -> 3
        controller.observe(100, 1.0)
        controller.observe(100, 1.0)  # unsuccessful 3 -> 2 probe
        self.assertEqual(controller.target_workers, 2)
        controller.observe(100, 1.0)
        self.assertIsNone(controller.observe(100, 1.0))
        controller.observe(100, 1.0)
        self.assertEqual(controller.observe(100, 1.0), 1)
        self.assertIsNone(controller.observe(100, 1.0))
        self.assertIsNone(controller.observe(100, 1.0))
        self.assertIsNotNone(controller.best_throughput)

    def test_adaptive_gpu_workers_ignore_old_generation_completions(self):
        controller = AdaptiveGpuWorkerController(3, sample_size=2)
        self.assertIsNone(
            controller.observe(1000, 1.0, submitted_workers=2)
        )
        self.assertEqual(controller.target_workers, 1)

    def test_adaptive_gpu_worker_limit_is_never_exceeded(self):
        controller = AdaptiveGpuWorkerController(2, sample_size=2)
        controller.observe(1000, 1.0)
        controller.observe(1000, 1.0)
        self.assertEqual(controller.target_workers, 2)
        for _ in range(20):
            controller.observe(1000, 1.0)
        self.assertLessEqual(controller.target_workers, 2)

    def test_adaptive_gpu_worker_controller_disables_tuning_at_one_worker(self):
        controller = AdaptiveGpuWorkerController(1, sample_size=2)
        self.assertIsNone(controller.observe(1000, 1.0))
        self.assertEqual(controller.target_workers, 1)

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
