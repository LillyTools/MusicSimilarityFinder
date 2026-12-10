"""Lazy optional NVIDIA CUDA backend for the STFT FFT stage."""
from __future__ import annotations
import logging
from typing import Any
import numpy as np
logger = logging.getLogger(__name__)

class ComputeBackendError(RuntimeError):
    """An accelerator could not initialize or execute an operation."""

def list_cuda_devices() -> tuple[list[dict[str, Any]], str]:
    try:
        import torch
    except Exception as exc:
        return [], f"PyTorch CUDA package is not installed or could not load: {exc}"
    try:
        if not torch.cuda.is_available():
            return [], "PyTorch is installed, but no usable NVIDIA CUDA device was detected."
        devices = []
        unsupported = []
        for index in range(torch.cuda.device_count()):
            props = torch.cuda.get_device_properties(index)
            major = int(props.major)
            minor = int(props.minor)
            name = str(props.name)
            if major < 7 or (major == 7 and minor < 5):
                unsupported.append(f"{name} (SM {major}.{minor})")
                continue
            devices.append({
                "device": f"cuda:{index}",
                "name": name,
                "total_memory": int(props.total_memory),
                "capability": f"{major}.{minor}",
            })
        status = f"PyTorch {torch.__version__} · CUDA runtime {torch.version.cuda or 'unknown'}"
        if unsupported:
            status += "; unsupported pre-Turing GPU(s) skipped: " + ", ".join(unsupported)
        if not devices and unsupported:
            status = "No supported GPU. PyTorch 2.15 CUDA 13.2 requires NVIDIA Turing (SM 7.5) or newer. Found: " + ", ".join(unsupported)
        return devices, status
    except Exception as exc:
        logger.exception("CUDA device discovery failed")
        return [], f"CUDA device discovery failed: {exc}"

def resolve_compute_device(settings: dict[str, Any]) -> str:
    mode = str(settings.get("mode", "auto")).lower()
    if mode == "cpu":
        return "cpu"
    if mode == "manual":
        mode = "cuda"
    if mode not in ("auto", "cuda"):
        mode = "auto"
    devices, status = list_cuda_devices()
    available = {str(item["device"]) for item in devices}
    selected = settings.get("selected_devices", [])
    requested = str(selected[0]) if isinstance(selected, list) and selected else ""
    if mode == "auto":
        if requested in available:
            return requested
        return str(devices[0]["device"]) if devices else "cpu"
    if requested and requested in available:
        return requested
    if not requested and devices:
        return str(devices[0]["device"])
    reason = status + (f" Requested device {requested!r} is not available." if requested else "")
    if bool(settings.get("allow_cpu_fallback", True)):
        logger.warning("CUDA was requested but unavailable; using CPU: %s", reason)
        return "cpu"
    raise RuntimeError(
        "NVIDIA CUDA was requested, but no usable selected device is available. "
        + reason
        + " Install the optional CUDA backend with install_gpu.bat, update the NVIDIA driver, "
        "or enable CPU fallback in Settings."
    )

class CudaFftBackend:
    """Compute batched STFT magnitudes on one CUDA device using PyTorch."""
    def __init__(self, device: str, max_memory_mb: int = 0) -> None:
        try:
            import torch
        except Exception as exc:
            raise ComputeBackendError(
                "PyTorch CUDA is unavailable. Run install_gpu.bat and restart the app."
            ) from exc
        self.torch = torch
        self.device = str(device)
        try:
            if not torch.cuda.is_available():
                raise RuntimeError("torch.cuda.is_available() returned false")
            self.device_index = int(self.device.split(":", 1)[1])
            self.torch_device = torch.device(self.device)
            props = torch.cuda.get_device_properties(self.device_index)
            free_bytes, total_bytes = torch.cuda.mem_get_info(self.device_index)
            reserve_bytes = min(512 * 1024 * 1024, max(128 * 1024 * 1024, int(total_bytes) // 8))
            usable_bytes = max(0, int(free_bytes) - reserve_bytes)
            if max_memory_mb > 0:
                usable_bytes = min(usable_bytes, int(max_memory_mb) * 1024 * 1024)
            if usable_bytes < 32 * 1024 * 1024:
                raise RuntimeError(f"Not enough free VRAM ({free_bytes / (1024 * 1024):.0f} MiB available).")
            fraction = min(0.90, max(0.05, usable_bytes / max(1, int(total_bytes))))
            try:
                torch.cuda.set_per_process_memory_fraction(fraction, self.device_index)
            except Exception as exc:
                logger.debug("Could not set CUDA allocator fraction: %s", exc)
            try:
                torch.set_num_threads(1)
            except Exception:
                pass
            self.window_cache: dict[tuple[int, str], Any] = {}
            self.device_name = str(props.name)
        except Exception as exc:
            raise ComputeBackendError(f"Could not initialize CUDA device {self.device}: {exc}") from exc

    def magnitudes(self, frame_batch: np.ndarray, window: np.ndarray) -> np.ndarray:
        try:
            frames = np.ascontiguousarray(frame_batch, dtype=np.float32)
            key = (int(window.size), self.device)
            window_tensor = self.window_cache.get(key)
            if window_tensor is None:
                window_tensor = self.torch.as_tensor(
                    np.asarray(window, dtype=np.float32),
                    dtype=self.torch.float32,
                    device=self.torch_device,
                )
                self.window_cache[key] = window_tensor
            tensor = self.torch.from_numpy(frames).to(
                device=self.torch_device,
                dtype=self.torch.float32,
            )
            result = self.torch.abs(self.torch.fft.rfft(tensor * window_tensor, dim=1))
            return result.to(device="cpu").numpy()
        except Exception as exc:
            raise ComputeBackendError(f"CUDA FFT failed on {self.device}: {exc}") from exc
