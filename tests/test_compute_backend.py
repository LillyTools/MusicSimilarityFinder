"""Tests for optional CUDA selection without requiring a GPU."""
from __future__ import annotations
import unittest
from unittest.mock import patch
from music_similarity.compute_backend import resolve_compute_device, resolve_compute_devices


class ComputeDeviceResolutionTests(unittest.TestCase):

    def test_backend_source_exposes_fft_performance_counters(self):
        from pathlib import Path
        source = Path(__file__).resolve().parents[1] / "music_similarity" / "compute_backend.py"
        text = source.read_text(encoding="utf-8")
        self.assertEqual(text.count("def performance_stats("), 2)
        self.assertEqual(text.count("def last_call_stats("), 2)
        self.assertIn("_performance_frames += int(frames.shape[0])", text)
        self.assertIn("_performance_lock_wait_seconds += lock_wait_seconds", text)
        self.assertIn("_performance_attempts += 1", text)
        self.assertIn('"service_seconds": self._performance_seconds', text)

    def test_auto_returns_all_native_cuda_devices(self):
        devices = [
            {"device": "cuda:0", "name": "GPU 0", "backend": "cuda"},
            {"device": "cuda:1", "name": "GPU 1", "backend": "cuda"},
        ]
        with patch("music_similarity.compute_backend.list_compute_devices", return_value=(devices, "available")):
            self.assertEqual(resolve_compute_devices({"mode": "auto"}), ["cuda:0", "cuda:1"])

    def test_opencl_returns_all_selected_devices(self):
        devices = [
            {"device": "opencl:0:0", "name": "iGPU", "backend": "opencl"},
            {"device": "opencl:0:1", "name": "dGPU", "backend": "opencl"},
        ]
        with patch("music_similarity.compute_backend.list_compute_devices", return_value=(devices, "available")):
            self.assertEqual(resolve_compute_devices({"mode": "opencl"}), ["opencl:0:0", "opencl:0:1"])


    def test_legacy_single_device_selection_migrates_to_all_opencl_devices(self):
        devices = [
            {"device": "opencl:0:0", "name": "iGPU", "backend": "opencl"},
            {"device": "opencl:0:1", "name": "dGPU", "backend": "opencl"},
        ]
        with patch("music_similarity.compute_backend.list_compute_devices", return_value=(devices, "available")):
            self.assertEqual(
                resolve_compute_devices({
                    "mode": "opencl",
                    "selected_devices": ["opencl:0:1"],
                    "device_selection_version": 0,
                    "allow_cpu_fallback": False,
                }),
                ["opencl:0:0", "opencl:0:1"],
            )

    def test_manual_selection_can_use_both_opencl_devices(self):
        devices = [
            {"device": "opencl:0:0", "name": "iGPU", "backend": "opencl"},
            {"device": "opencl:0:1", "name": "dGPU", "backend": "opencl"},
        ]
        with patch("music_similarity.compute_backend.list_compute_devices", return_value=(devices, "available")):
            self.assertEqual(
                resolve_compute_devices({
                    "mode": "opencl",
                    "selected_devices": ["opencl:0:1", "opencl:0:0"],
                    "allow_cpu_fallback": False,
                }),
                ["opencl:0:0", "opencl:0:1"],
            )


    def test_auto_mode_explicit_selection_can_override_cuda_preference(self):
        devices = [
            {"device": "cuda:0", "name": "NVIDIA", "backend": "cuda"},
            {"device": "opencl:0:0", "name": "AMD iGPU", "backend": "opencl"},
            {"device": "opencl:0:1", "name": "AMD dGPU", "backend": "opencl"},
        ]
        with patch("music_similarity.compute_backend.list_compute_devices", return_value=(devices, "available")):
            self.assertEqual(
                resolve_compute_devices({
                    "mode": "auto",
                    "selected_devices": ["opencl:0:0", "opencl:0:1"],
                    "allow_cpu_fallback": False,
                }),
                ["opencl:0:0", "opencl:0:1"],
            )

    def test_manual_selection_filters_out_unchecked_devices(self):
        devices = [
            {"device": "opencl:0:0", "name": "iGPU", "backend": "opencl"},
            {"device": "opencl:0:1", "name": "dGPU", "backend": "opencl"},
        ]
        with patch("music_similarity.compute_backend.list_compute_devices", return_value=(devices, "available")):
            self.assertEqual(
                resolve_compute_devices({
                    "mode": "opencl",
                    "selected_devices": ["opencl:0:1"],
                    "allow_cpu_fallback": False,
                }),
                ["opencl:0:1"],
            )

    def test_auto_prefers_first_available_cuda_device(self):
        with patch("music_similarity.compute_backend.list_cuda_devices", return_value=([
            {"device": "cuda:0", "name": "GPU 0", "backend": "cuda", "backend_name": "NVIDIA CUDA"},
            {"device": "cuda:1", "name": "GPU 1", "backend": "cuda", "backend_name": "NVIDIA CUDA"},
        ], "available")):
            self.assertEqual(resolve_compute_device({"mode": "auto"}), "cuda:0")

    def test_cpu_mode_does_not_probe_cuda(self):
        with patch("music_similarity.compute_backend.list_cuda_devices", side_effect=AssertionError):
            self.assertEqual(resolve_compute_device({"mode": "cpu"}), "cpu")

    def test_auto_falls_back_when_no_cuda_device_is_available(self):
        with patch("music_similarity.compute_backend.list_cuda_devices", return_value=([], "unavailable")):
            self.assertEqual(resolve_compute_device({"mode": "auto"}), "cpu")

    def test_manual_device_selection_is_honored(self):
        with patch("music_similarity.compute_backend.list_cuda_devices", return_value=([
            {"device": "cuda:0", "name": "GPU 0", "backend": "cuda", "backend_name": "NVIDIA CUDA"},
            {"device": "cuda:1", "name": "GPU 1", "backend": "cuda", "backend_name": "NVIDIA CUDA"},
        ], "available")):
            self.assertEqual(
                resolve_compute_device({"mode": "cuda", "selected_devices": ["cuda:1"], "allow_cpu_fallback": False}),
                "cuda:1",
            )

    def test_explicit_cuda_obeys_fallback_policy(self):
        with (
            patch("music_similarity.compute_backend.list_cuda_devices", return_value=([], "no device")),
            patch("music_similarity.compute_backend.list_opencl_devices", return_value=([], "no OpenCL")),
        ):
            self.assertEqual(resolve_compute_device({"mode": "cuda", "allow_cpu_fallback": True}), "cpu")
            with self.assertRaisesRegex(RuntimeError, "NVIDIA CUDA was requested"):
                resolve_compute_device({"mode": "cuda", "allow_cpu_fallback": False})

    def test_auto_uses_opencl_when_no_torch_cuda_device_exists(self):
        with (
            patch("music_similarity.compute_backend.list_cuda_devices", return_value=([], "no CUDA")),
            patch("music_similarity.compute_backend.list_opencl_devices", return_value=([
                {
                    "device": "opencl:0:0",
                    "name": "Radeon GPU",
                    "backend": "opencl",
                    "backend_name": "AMD OpenCL",
                },
            ], "OpenCL available")),
        ):
            self.assertEqual(resolve_compute_device({"mode": "auto"}), "opencl:0:0")

    def test_explicit_opencl_selects_vendor_neutral_gpu(self):
        with (
            patch("music_similarity.compute_backend.list_cuda_devices", return_value=([
                {"device": "cuda:0", "name": "NVIDIA GPU", "backend": "cuda"},
            ], "CUDA available")),
            patch("music_similarity.compute_backend.list_opencl_devices", return_value=([
                {
                    "device": "opencl:0:0",
                    "name": "Radeon GPU",
                    "backend": "opencl",
                    "backend_name": "AMD OpenCL",
                },
            ], "OpenCL available")),
        ):
            self.assertEqual(
                resolve_compute_device({"mode": "opencl", "allow_cpu_fallback": False}),
                "opencl:0:0",
            )

    def test_explicit_opencl_falls_back_when_opencl_is_missing(self):
        with (
            patch("music_similarity.compute_backend.list_cuda_devices", return_value=([
                {"device": "cuda:0", "name": "NVIDIA GPU", "backend": "cuda"},
            ], "CUDA available")),
            patch("music_similarity.compute_backend.list_opencl_devices", return_value=([], "no OpenCL")),
        ):
            self.assertEqual(resolve_compute_device({"mode": "opencl", "allow_cpu_fallback": True}), "cpu")


if __name__ == "__main__":
    unittest.main()
