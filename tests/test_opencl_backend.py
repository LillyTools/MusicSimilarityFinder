"""Hardware-independent tests for the optional OpenCL FFT adapter."""
from __future__ import annotations

import sys
import types
import unittest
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


class _FakePlatform:
    name = "Fake OpenCL platform"
    vendor = "Advanced Micro Devices, Inc."

    def get_devices(self, device_type=None):
        return [_FakeDevice()]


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
        queue_holder = {"queue": None}

        def rfftn(source, ndim=None, norm=1, cl_queue=None):
            self.assertEqual(ndim, 1)
            self.assertEqual(norm, 1)
            self.assertIs(cl_queue, queue_holder["queue"])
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
            holder["queue"] = backend.queue
            samples = np.arange(32 * 256, dtype=np.float32).reshape(32, 256)
            window = np.hanning(256).astype(np.float32)
            actual = backend.magnitudes(samples, window)

        expected = np.abs(np.fft.rfft(samples * window[None, :], axis=1)).astype(np.float32)
        np.testing.assert_allclose(actual, expected, rtol=1e-6, atol=1e-5)

    def test_opencl_adapter_rejects_invalid_device_id(self):
        patcher, _ = self._install_fake_modules()
        with patcher:
            with self.assertRaisesRegex(Exception, "Could not initialize OpenCL"):
                OpenClFftBackend("opencl:invalid")


if __name__ == "__main__":
    unittest.main()
