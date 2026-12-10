"""Hardware-independent tests for the optional OpenCL FFT adapter."""
from __future__ import annotations

import sys
import time
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from unittest.mock import patch

import numpy as np

from music_similarity.compute_backend import OpenClFftBackend


class _FakeDevice:
    name = "Fake OpenCL GPU"
    vendor = "Advanced Micro Devices, Inc."
    available = True
    compiler_available = True
    global_mem_size = 8 * 1024 * 1024 * 1024
    version = "OpenCL 2.1"
    driver_version = "test-driver"


class _FakeSecondDevice(_FakeDevice):
    name = "Second Fake OpenCL GPU"


class _FakePlatform:
    name = "Fake OpenCL platform"
    vendor = "Advanced Micro Devices, Inc."

    def get_devices(self, device_type=None):
        return [_FakeDevice(), _FakeSecondDevice()]


class _FakeContext:
    def __init__(self, devices):
        self.devices = devices


class _FakeQueue:
    def __init__(self, context):
        self.context = context

    def finish(self):
        return None


class _FakeArray:
    def __init__(self, value):
        self.value = np.asarray(value)

    def get(self, queue=None):
        return self.value


class OpenClFftAdapterTests(unittest.TestCase):
    def _fake_modules(self):
        cl = types.ModuleType("pyopencl")
        cl.__path__ = []
        cl.device_type = types.SimpleNamespace(GPU=1)
        cl.get_platforms = lambda: [_FakePlatform()]
        cl.Context = _FakeContext
        cl.CommandQueue = _FakeQueue

        cl_array = types.ModuleType("pyopencl.array")
        cl_array.to_device = lambda queue, value: _FakeArray(value)

        pyvkfft = types.ModuleType("pyvkfft")
        pyvkfft.__path__ = []
        fft = types.ModuleType("pyvkfft.fft")
        queue_holder = {"queues": []}

        def rfftn(source, ndim=None, norm=1, cl_queue=None):
            self.assertEqual(ndim, 1)
            self.assertEqual(norm, 1)
            self.assertTrue(any(cl_queue is queue for queue in queue_holder["queues"]))
            return _FakeArray(np.fft.rfft(source.value, axis=1))

        fft.rfftn = rfftn
        return cl, cl_array, pyvkfft, fft, queue_holder

    def _install_fake_modules(self):
        cl, cl_array, pyvkfft, fft, holder = self._fake_modules()
        patcher = patch.dict(sys.modules, {
            "pyopencl": cl,
            "pyopencl.array": cl_array,
            "pyvkfft": pyvkfft,
            "pyvkfft.fft": fft,
        })
        return patcher, holder

    def test_opencl_fft_adapter_returns_numpy_magnitudes(self):
        patcher, holder = self._install_fake_modules()
        with patcher:
            backend = OpenClFftBackend("opencl:0:0")
            holder["queues"] = list(backend.queues)
            samples = np.arange(32 * 256, dtype=np.float32).reshape(32, 256)
            window = np.hanning(256).astype(np.float32)
            actual = backend.magnitudes(samples, window)

        expected = np.abs(np.fft.rfft(samples * window[None, :], axis=1)).astype(np.float32)
        np.testing.assert_allclose(actual, expected, rtol=1e-6, atol=1e-5)


    def test_shared_opencl_queue_serializes_concurrent_file_calls(self):
        patcher, _ = self._install_fake_modules()
        with patcher:
            backend = OpenClFftBackend("opencl:0:0")
            samples = np.arange(8 * 256, dtype=np.float32).reshape(8, 256)
            window = np.hanning(256).astype(np.float32)
            state_lock = Lock()
            active_calls = 0
            maximum_active_calls = 0

            def slow_rfftn(source, ndim=None, norm=1, cl_queue=None):
                nonlocal active_calls, maximum_active_calls
                with state_lock:
                    active_calls += 1
                    maximum_active_calls = max(maximum_active_calls, active_calls)
                try:
                    time.sleep(0.01)
                    return _FakeArray(np.fft.rfft(source.value, axis=1))
                finally:
                    with state_lock:
                        active_calls -= 1

            backend.rfftn = slow_rfftn
            with ThreadPoolExecutor(max_workers=4) as executor:
                results = list(executor.map(
                    lambda _index: backend.magnitudes(samples, window),
                    range(4),
                ))

        self.assertEqual(maximum_active_calls, 1)
        self.assertEqual(len(results), 4)
        for result in results:
            self.assertEqual(result.shape, (8, 129))
        stats = backend.performance_stats()
        self.assertEqual(stats["calls"], 4)
        self.assertEqual(stats["attempts"], 4)
        self.assertEqual(stats["failures"], 0)
        self.assertEqual(stats["frames"], 32)
        self.assertEqual(stats["attempted_frames"], 32)
        self.assertGreaterEqual(stats["lock_wait_seconds"], 0.0)
        self.assertGreaterEqual(stats["service_seconds"], 0.0)


    def test_multiple_opencl_queues_allow_independent_concurrent_fft_calls(self):
        patcher, holder = self._install_fake_modules()
        with patcher:
            backend = OpenClFftBackend("opencl:0:0", queue_count=2)
            holder["queues"] = list(backend.queues)
            samples = np.arange(8 * 256, dtype=np.float32).reshape(8, 256)
            window = np.hanning(256).astype(np.float32)
            state_lock = Lock()
            active_calls = 0
            maximum_active_calls = 0

            def slow_rfftn(source, ndim=None, norm=1, cl_queue=None):
                nonlocal active_calls, maximum_active_calls
                with state_lock:
                    active_calls += 1
                    maximum_active_calls = max(maximum_active_calls, active_calls)
                try:
                    time.sleep(0.03)
                    return _FakeArray(np.fft.rfft(source.value, axis=1))
                finally:
                    with state_lock:
                        active_calls -= 1

            backend.rfftn = slow_rfftn
            with ThreadPoolExecutor(max_workers=4) as executor:
                results = list(executor.map(
                    lambda _index: backend.magnitudes(samples, window),
                    range(4),
                ))

        self.assertEqual(backend.queue_count, 2)
        self.assertEqual(len(backend.queues), 2)
        self.assertIs(backend.queues[0].context, backend.queues[1].context)
        self.assertIsNot(backend.queues[0], backend.queues[1])
        self.assertGreaterEqual(maximum_active_calls, 2)
        self.assertLessEqual(maximum_active_calls, 2)
        self.assertEqual(len(results), 4)
        stats = backend.performance_stats()
        self.assertEqual(stats["calls"], 4)
        self.assertEqual(stats["attempts"], 4)
        self.assertEqual(stats["frames"], 32)
        queue_stats = backend.queue_stats()
        self.assertEqual(sum(int(item["calls"]) for item in queue_stats), 4)
        self.assertTrue(all(int(item["calls"]) >= 1 for item in queue_stats))

    def test_failed_fft_attempt_is_counted_separately_from_successful_calls(self):
        patcher, _ = self._install_fake_modules()
        with patcher:
            backend = OpenClFftBackend("opencl:0:0")
            backend.rfftn = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("mock failure"))
            samples = np.ones((3, 256), dtype=np.float32)
            window = np.hanning(256).astype(np.float32)
            with self.assertRaisesRegex(Exception, "OpenCL FFT failed"):
                backend.magnitudes(samples, window)

        stats = backend.performance_stats()
        self.assertEqual(stats["calls"], 0)
        self.assertEqual(stats["attempts"], 1)
        self.assertEqual(stats["failures"], 1)
        self.assertEqual(stats["attempted_frames"], 3)

    def test_multiple_gpu_backends_create_independent_contexts_and_queues(self):
        patcher, _ = self._install_fake_modules()
        with patcher:
            first = OpenClFftBackend("opencl:0:0")
            second = OpenClFftBackend("opencl:0:1")
        self.assertIsNot(first.device, second.device)
        self.assertIsNot(first.context, second.context)
        self.assertIsNot(first.queue, second.queue)
        self.assertIsNot(first._execution_lock, second._execution_lock)

    def test_opencl_adapter_rejects_invalid_device_id(self):
        patcher, _ = self._install_fake_modules()
        with patcher:
            with self.assertRaisesRegex(Exception, "Could not initialize OpenCL"):
                OpenClFftBackend("opencl:invalid")


if __name__ == "__main__":
    unittest.main()
