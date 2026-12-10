"""Optional NVIDIA CUDA and vendor-neutral OpenCL GPU FFT backends."""
from __future__ import annotations

import logging
from threading import Lock, local
from time import perf_counter
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)


class ComputeBackendError(RuntimeError):
    """An accelerator could not initialize or execute an operation."""


def list_cuda_devices() -> tuple[list[dict[str, Any]], str]:
    """Detect NVIDIA CUDA devices provided by an installed PyTorch CUDA build."""
    try:
        import torch
    except Exception as exc:
        return [], f"PyTorch CUDA package is not installed or could not load: {exc}"
    try:
        if not torch.cuda.is_available():
            return [], "No usable PyTorch CUDA device was detected."
        devices = []
        unsupported = []
        hip_runtime = getattr(torch.version, "hip", None)
        runtime_label = "ROCm" if hip_runtime else "CUDA"
        for index in range(torch.cuda.device_count()):
            props = torch.cuda.get_device_properties(index)
            major = int(getattr(props, "major", 0) or 0)
            minor = int(getattr(props, "minor", 0) or 0)
            name = str(props.name)
            if not hip_runtime and (major < 7 or (major == 7 and minor < 5)):
                unsupported.append(f"{name} (SM {major}.{minor})")
                continue
            devices.append({
                "device": f"cuda:{index}",
                "name": name,
                "total_memory": int(getattr(props, "total_memory", 0) or 0),
                "compute_units": int(getattr(props, "multi_processor_count", 0) or 0),
                "capability": f"SM {major}.{minor}" if major else runtime_label,
                "backend": "rocm" if hip_runtime else "cuda",
                "backend_name": "AMD ROCm" if hip_runtime else "NVIDIA CUDA",
            })
        runtime_version = hip_runtime or torch.version.cuda or "unknown"
        status = f"PyTorch {torch.__version__} · {runtime_label} runtime {runtime_version}"
        if unsupported:
            status += "; unsupported pre-Turing NVIDIA GPU(s) skipped: " + ", ".join(unsupported)
        if not devices and unsupported:
            status = (
                "No supported NVIDIA CUDA GPU. CUDA 13.2 requires Turing (SM 7.5) or newer. "
                "Found: " + ", ".join(unsupported)
            )
        return devices, status
    except Exception as exc:
        logger.exception("PyTorch GPU device discovery failed")
        return [], f"PyTorch GPU device discovery failed: {exc}"


def list_opencl_devices() -> tuple[list[dict[str, Any]], str]:
    """Detect vendor GPUs exposed through the installed OpenCL ICD."""
    try:
        import pyopencl as cl
    except Exception as exc:
        return [], f"PyOpenCL is not installed in this environment: {exc}"
    devices: list[dict[str, Any]] = []
    errors: list[str] = []
    try:
        platforms = cl.get_platforms()
    except Exception as exc:
        return [], f"No usable OpenCL platform was found: {exc}"

    for platform_index, platform in enumerate(platforms):
        try:
            platform_devices = platform.get_devices(device_type=cl.device_type.GPU)
        except Exception as exc:
            errors.append(f"{getattr(platform, 'name', 'OpenCL platform')}: {exc}")
            continue
        for device_index, device in enumerate(platform_devices):
            try:
                if not bool(getattr(device, "available", True)):
                    continue
                if not bool(getattr(device, "compiler_available", True)):
                    continue
                vendor = str(
                    getattr(device, "vendor", "")
                    or getattr(platform, "vendor", "")
                ).strip()
                vendor_lower = vendor.lower()
                if "advanced micro" in vendor_lower or "amd" in vendor_lower or "ati" in vendor_lower:
                    vendor_name = "AMD"
                elif "nvidia" in vendor_lower:
                    vendor_name = "NVIDIA"
                elif "intel" in vendor_lower:
                    vendor_name = "Intel"
                else:
                    vendor_name = vendor or "Other vendor"
                devices.append({
                    "device": f"opencl:{platform_index}:{device_index}",
                    "name": str(getattr(device, "name", "OpenCL GPU")).strip(),
                    "vendor": vendor,
                    "total_memory": int(getattr(device, "global_mem_size", 0) or 0),
                    "compute_units": int(getattr(device, "max_compute_units", 0) or 0),
                    "capability": str(getattr(device, "version", "OpenCL")),
                    "driver_version": str(getattr(device, "driver_version", "")),
                    "backend": "opencl",
                    "backend_name": f"{vendor_name} OpenCL",
                })
            except Exception as exc:
                errors.append(
                    f"Could not inspect a device on {getattr(platform, 'name', 'OpenCL platform')}: {exc}"
                )

    if devices:
        vendors = sorted({str(item["backend_name"]) for item in devices})
        status = f"OpenCL: {len(devices)} GPU(s) detected · {', '.join(vendors)}"
        if errors:
            status += f" · {len(errors)} device(s) skipped"
        return devices, status
    if errors:
        return [], "OpenCL is installed, but no usable GPU was detected: " + "; ".join(errors)
    return [], "No OpenCL GPU was detected. Check the GPU vendor driver and OpenCL ICD."


def list_compute_devices() -> tuple[list[dict[str, Any]], str]:
    """Return PyTorch CUDA/ROCm devices plus vendor-neutral OpenCL GPUs."""
    torch_devices, torch_status = list_cuda_devices()
    opencl_devices, opencl_status = list_opencl_devices()
    devices = [*torch_devices, *opencl_devices]
    if devices:
        statuses = []
        if torch_devices:
            statuses.append(torch_status)
        if opencl_devices:
            statuses.append(opencl_status)
        return devices, " · ".join(statuses)
    return [], " | ".join((torch_status, opencl_status))


def resolve_compute_devices(settings: dict[str, Any]) -> list[str]:
    """Resolve every selected accelerator for this scan, or CPU.

    Auto mode prefers the complete PyTorch CUDA/ROCm device set when present.
    Otherwise it uses every OpenCL GPU. Explicit selection can narrow either
    set to one or more device ids.
    """
    mode = str(settings.get("mode", "auto")).lower()
    if mode == "cpu":
        return ["cpu"]
    if mode == "manual":
        mode = "cuda"
    if mode not in ("auto", "cuda", "opencl"):
        mode = "auto"

    devices, status = list_compute_devices()
    torch_devices = [
        item for item in devices if item.get("backend") in ("cuda", "rocm")
    ]
    opencl_devices = [
        item for item in devices if item.get("backend") == "opencl"
    ]
    if mode == "cuda":
        candidates = torch_devices
    elif mode == "opencl":
        candidates = opencl_devices
    else:
        # Avoid enumerating the same physical NVIDIA device twice through
        # CUDA and OpenCL. Use all native PyTorch devices when available;
        # otherwise use all vendor-neutral OpenCL devices.
        candidates = torch_devices or opencl_devices

    selected = settings.get("selected_devices", [])
    requested = [
        str(value) for value in selected
        if isinstance(value, str) and value.strip()
    ] if isinstance(selected, list) else []
    selection_version = settings.get("device_selection_version", 1)
    try:
        selection_version = int(selection_version)
    except (TypeError, ValueError):
        selection_version = 0

    # Before the multi-GPU checkbox UI, selected_devices could only contain
    # one item. Treat that legacy value as an old single-device choice and
    # default to every usable GPU once; the new UI writes version 1 thereafter.
    if requested and selection_version >= 1:
        requested_set = set(requested)
        # In auto mode an explicit checkbox selection overrides backend
        # preference, allowing the user to choose OpenCL while CUDA is present.
        candidate_pool = devices if mode == "auto" else candidates
        selected_candidates = [
            item for item in candidate_pool
            if str(item.get("device", "")) in requested_set
        ]
        if selected_candidates:
            candidates = selected_candidates
        else:
            logger.warning(
                "None of the selected GPU devices is available: %s",
                ", ".join(requested),
            )

    if candidates:
        return [str(item["device"]) for item in candidates]

    reason = status
    if requested:
        reason += f" Requested devices {requested!r} are not available."
    backend_name = (
        "NVIDIA CUDA" if mode == "cuda"
        else "OpenCL" if mode == "opencl"
        else "GPU"
    )
    if bool(settings.get("allow_cpu_fallback", True)):
        logger.warning("%s was requested but unavailable; using CPU: %s", backend_name, reason)
        return ["cpu"]
    raise RuntimeError(
        f"{backend_name} was requested, but no compatible GPU is available. "
        + reason
        + " Install install_gpu.bat for NVIDIA CUDA or install_opencl.bat for "
        "vendor-neutral AMD/NVIDIA OpenCL support, or enable CPU fallback in Settings."
    )


def resolve_compute_device(settings: dict[str, Any]) -> str:
    """Backward-compatible single-device resolver; new scans use all resolved devices."""
    return resolve_compute_devices(settings)[0]


class CudaFftBackend:
    """Compute batched STFT magnitudes on a PyTorch CUDA/ROCm device."""

    def __init__(self, device: str, max_memory_mb: int = 0) -> None:
        try:
            import torch
        except Exception as exc:
            raise ComputeBackendError(
                "The optional PyTorch GPU backend is unavailable. Run the vendor-specific installer."
            ) from exc
        self.torch = torch
        self.device = str(device)
        self._execution_lock = Lock()
        self._performance_calls = 0
        self._performance_frames = 0
        self._performance_seconds = 0.0
        self._performance_attempts = 0
        self._performance_failures = 0
        self._performance_attempted_frames = 0
        self._performance_lock_wait_seconds = 0.0
        self._last_call = local()
        try:
            if not torch.cuda.is_available():
                raise RuntimeError("torch.cuda.is_available() returned false")
            self.device_index = int(self.device.split(":", 1)[1])
            self.torch_device = torch.device(self.device)
            props = torch.cuda.get_device_properties(self.device_index)
            free_bytes, total_bytes = torch.cuda.mem_get_info(self.device_index)
            reserve_bytes = min(
                512 * 1024 * 1024,
                max(128 * 1024 * 1024, int(total_bytes) // 8),
            )
            usable_bytes = max(0, int(free_bytes) - reserve_bytes)
            if max_memory_mb > 0:
                usable_bytes = min(usable_bytes, int(max_memory_mb) * 1024 * 1024)
            if usable_bytes < 32 * 1024 * 1024:
                raise RuntimeError(
                    f"Not enough free GPU memory ({free_bytes / (1024 * 1024):.0f} MiB available)."
                )
            fraction = min(0.90, max(0.05, usable_bytes / max(1, int(total_bytes))))
            try:
                torch.cuda.set_per_process_memory_fraction(fraction, self.device_index)
            except Exception as exc:
                logger.debug("Could not set GPU allocator memory fraction: %s", exc)
            try:
                torch.set_num_threads(1)
            except Exception:
                pass
            self.device_name = str(props.name)
            self.compute_units = int(getattr(props, "multi_processor_count", 0) or 0)
        except Exception as exc:
            raise ComputeBackendError(
                f"Could not initialize GPU {self.device}: {exc}"
            ) from exc

    def performance_stats(self) -> dict[str, float | int]:
        """Return synchronized wall-time counters for this backend's FFT path."""
        with self._execution_lock:
            return {
                "calls": self._performance_calls,
                "frames": self._performance_frames,
                "seconds": self._performance_seconds,
                "service_seconds": self._performance_seconds,
                "attempts": self._performance_attempts,
                "failures": self._performance_failures,
                "attempted_frames": self._performance_attempted_frames,
                "lock_wait_seconds": self._performance_lock_wait_seconds,
            }

    def last_call_stats(self) -> dict[str, float | int | bool]:
        """Return this thread's most recent FFT call timing, without cross-thread races."""
        return dict(getattr(self._last_call, "value", {}))

    def magnitudes(self, frame_batch: np.ndarray, window: np.ndarray) -> np.ndarray:
        attempted_frames = int(getattr(frame_batch, "shape", (0,))[0] or 0)
        wait_started = perf_counter()
        self._execution_lock.acquire()
        lock_wait_seconds = perf_counter() - wait_started
        service_started = perf_counter()
        succeeded = False
        try:
            frames = np.ascontiguousarray(frame_batch, dtype=np.float32)
            window_tensor = self.torch.as_tensor(
                np.asarray(window, dtype=np.float32),
                dtype=self.torch.float32,
                device=self.torch_device,
            )
            tensor = self.torch.from_numpy(frames).to(
                device=self.torch_device,
                dtype=self.torch.float32,
            )
            result = self.torch.abs(self.torch.fft.rfft(tensor * window_tensor, dim=1))
            output = result.to(device="cpu").numpy()
            self._performance_calls += 1
            self._performance_frames += int(frames.shape[0])
            succeeded = True
            return output
        except Exception as exc:
            raise ComputeBackendError(
                f"GPU FFT failed on {self.device}: {exc}"
            ) from exc
        finally:
            # Service time includes host/device copies, FFT execution and readback;
            # lock wait is measured separately before entering the shared queue.
            service_seconds = perf_counter() - service_started
            self._performance_attempts += 1
            self._performance_attempted_frames += attempted_frames
            self._performance_lock_wait_seconds += lock_wait_seconds
            self._performance_seconds += service_seconds
            if not succeeded:
                self._performance_failures += 1
            self._last_call.value = {
                "lock_wait_seconds": lock_wait_seconds,
                "service_seconds": service_seconds,
                "attempted_frames": attempted_frames,
                "success": succeeded,
            }
            self._execution_lock.release()


class OpenClFftBackend:
    """Compute batched real FFTs with independent OpenCL command queues."""

    def __init__(
        self,
        device: str,
        max_memory_mb: int = 0,
        queue_count: int = 1,
    ) -> None:
        try:
            import pyopencl as cl
            import pyopencl.array as cl_array
            from pyvkfft.fft import rfftn
        except Exception as exc:
            raise ComputeBackendError(
                "The OpenCL FFT packages are unavailable. Run install_opencl.bat and restart."
            ) from exc
        self.cl_array = cl_array
        self.rfftn = rfftn
        self.device_id = str(device)
        try:
            requested_queues = int(queue_count)
        except (TypeError, ValueError):
            requested_queues = 1
        self.queue_count = min(4, max(1, requested_queues))
        self._stats_lock = Lock()
        self._assignment_lock = Lock()
        self._next_lane = 0
        self._last_call = local()
        self._lanes: list[dict[str, Any]] = []
        try:
            parts = self.device_id.split(":")
            if len(parts) != 3 or parts[0] != "opencl":
                raise ValueError(f"Invalid OpenCL device id: {self.device_id}")
            platform_index, device_index = int(parts[1]), int(parts[2])
            platform = cl.get_platforms()[platform_index]
            devices = platform.get_devices(device_type=cl.device_type.GPU)
            self.device = devices[device_index]
            if not bool(getattr(self.device, "available", True)):
                raise RuntimeError("The OpenCL device is not available.")

            # One context can own multiple command queues. Separate queues
            # allow independent VkFFT submissions without duplicating contexts.
            self.context = cl.Context(devices=[self.device])
            for _queue_index in range(self.queue_count):
                queue = cl.CommandQueue(self.context)
                self._lanes.append({
                    "queue": queue,
                    "lock": Lock(),
                    "stats": {
                        "calls": 0,
                        "frames": 0,
                        "service_seconds": 0.0,
                        "attempts": 0,
                        "failures": 0,
                        "attempted_frames": 0,
                        "lock_wait_seconds": 0.0,
                    },
                })
            # Backward-compatible aliases for diagnostics and older callers.
            self.queue = self._lanes[0]["queue"]
            self._execution_lock = self._lanes[0]["lock"]
            self.device_name = str(self.device.name)
            self.compute_units = int(getattr(self.device, "max_compute_units", 0) or 0)
            self.max_memory_mb = max(0, int(max_memory_mb))
            total_memory = int(getattr(self.device, "global_mem_size", 0) or 0)
            if self.max_memory_mb and total_memory and self.max_memory_mb * 1024 * 1024 > total_memory:
                logger.warning(
                    "Configured memory limit exceeds reported OpenCL device memory; "
                    "the FFT batch remains bounded by the application."
                )
        except Exception as exc:
            raise ComputeBackendError(
                f"Could not initialize OpenCL GPU {self.device_id}: {exc}"
            ) from exc

    @property
    def queues(self) -> tuple[Any, ...]:
        """Return the independent command queues owned by this backend."""
        return tuple(lane["queue"] for lane in self._lanes)

    def _lane_for_current_thread(self) -> tuple[int, dict[str, Any]]:
        """Assign each calling worker thread a stable queue lane."""
        lane_index = getattr(self._last_call, "lane_index", None)
        if lane_index is None:
            with self._assignment_lock:
                lane_index = self._next_lane
                self._next_lane = (self._next_lane + 1) % self.queue_count
            self._last_call.lane_index = lane_index
        return lane_index, self._lanes[int(lane_index)]

    def performance_stats(self) -> dict[str, float | int]:
        """Return aggregate counters across all independent OpenCL queues."""
        keys = (
            "calls",
            "frames",
            "service_seconds",
            "attempts",
            "failures",
            "attempted_frames",
            "lock_wait_seconds",
        )
        with self._stats_lock:
            totals: dict[str, float | int] = {key: 0 for key in keys}
            for lane in self._lanes:
                for key in keys:
                    totals[key] += lane["stats"][key]
        totals["seconds"] = totals["service_seconds"]
        return totals

    def queue_stats(self) -> list[dict[str, float | int]]:
        """Return per-queue activity for performance comparisons."""
        with self._stats_lock:
            return [
                {"queue_index": index, **lane["stats"]}
                for index, lane in enumerate(self._lanes)
            ]

    def last_call_stats(self) -> dict[str, float | int | bool]:
        """Return this thread's most recent FFT timing and queue assignment."""
        return dict(getattr(self._last_call, "value", {}))

    def magnitudes(self, frame_batch: np.ndarray, window: np.ndarray) -> np.ndarray:
        lane_index, lane = self._lane_for_current_thread()
        queue = lane["queue"]
        attempted_frames = int(getattr(frame_batch, "shape", (0,))[0] or 0)
        wait_started = perf_counter()
        lane["lock"].acquire()
        lock_wait_seconds = perf_counter() - wait_started
        service_started = perf_counter()
        succeeded = False
        frames = None
        try:
            frames = np.ascontiguousarray(
                np.asarray(frame_batch, dtype=np.float32)
                * np.asarray(window, dtype=np.float32)[None, :],
                dtype=np.float32,
            )
            device_frames = self.cl_array.to_device(queue, frames)
            transformed = self.rfftn(
                device_frames,
                ndim=1,
                norm=1,
                cl_queue=queue,
            )
            queue.finish()
            spectrum = transformed.get(queue=queue)
            output = np.abs(spectrum).astype(np.float32, copy=False)
            succeeded = True
            return output
        except Exception as exc:
            raise ComputeBackendError(
                f"OpenCL FFT failed on {self.device_id} (queue {lane_index}): {exc}"
            ) from exc
        finally:
            service_seconds = perf_counter() - service_started
            with self._stats_lock:
                stats = lane["stats"]
                stats["attempts"] += 1
                stats["attempted_frames"] += attempted_frames
                stats["lock_wait_seconds"] += lock_wait_seconds
                stats["service_seconds"] += service_seconds
                if succeeded:
                    stats["calls"] += 1
                    stats["frames"] += int(frames.shape[0]) if frames is not None else 0
                else:
                    stats["failures"] += 1
            self._last_call.value = {
                "queue_index": lane_index,
                "lock_wait_seconds": lock_wait_seconds,
                "service_seconds": service_seconds,
                "attempted_frames": attempted_frames,
                "success": succeeded,
            }
            lane["lock"].release()
