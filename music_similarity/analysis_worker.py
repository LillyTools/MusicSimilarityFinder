"""Background scheduling of duration-qualified audio comparison candidates."""
from __future__ import annotations

import logging
import multiprocessing as mp
import os
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, ThreadPoolExecutor, wait
from collections import OrderedDict
from pathlib import Path
from threading import Condition, Event, Thread
from time import perf_counter
from typing import Any, Iterator

from PySide6.QtCore import QThread, Signal

from .audio_decoder import AudioBlock, iter_audio_blocks
from .bounded_queue import BoundedTaskQueue
from .audio_fingerprint import (
    DEFAULT_SAMPLE_RATE,
    FINGERPRINT_VERSION,
    AudioFingerprint,
    compare_audio_fingerprints,
    extract_audio_fingerprint,
)
from .database import AudioIndexStore
from .compute_backend import (
    CudaFftBackend,
    OpenClFftBackend,
    ComputeBackendError,
    resolve_compute_devices,
)
from .memory_budget import MemoryBudget
from .review_export import export_reviewed_comparisons

logger = logging.getLogger(__name__)


def _merge_metrics(
    totals: dict[str, float | int],
    values: dict[str, float | int] | None,
) -> None:
    if not values:
        return
    for key, value in values.items():
        totals[key] = totals.get(key, 0) + value


_DECODE_QUEUE_BLOCKS = 2
_AUTO_CPU_WORKER_LIMIT = 8
_AUTO_GPU_FILE_WORKER_LIMIT = 8
_MIN_RAM_PER_WORKER_BYTES = 256 * 1024 * 1024
_PROCESS_CANCEL_EVENT = None
_COMPARISON_STORE: AudioIndexStore | None = None
_COMPARISON_CANCEL_EVENT = None
_COMPARISON_FINGERPRINT_CACHE: OrderedDict[tuple[int, int], AudioFingerprint] = OrderedDict()
_COMPARISON_FINGERPRINT_CACHE_BYTES = 0
_COMPARISON_CACHE_LIMIT = 2
_COMPARISON_CACHE_BYTES_LIMIT = 16 * 1024 * 1024


def _available_cpu_count() -> int:
    """Return CPUs available to this process, respecting affinity/container limits."""
    process_cpu_count = getattr(os, "process_cpu_count", None)
    count = process_cpu_count() if callable(process_cpu_count) else None
    if not count:
        try:
            count = len(os.sched_getaffinity(0))
        except (AttributeError, OSError):
            count = os.cpu_count()
    return max(1, int(count or 1))


def resolve_cpu_worker_count(
    parallel_settings: dict[str, Any],
    memory_budget_bytes: int,
    *,
    cpu_count: int | None = None,
) -> int:
    """Resolve the effective file-process count from CPU, I/O and RAM limits."""
    if not bool(parallel_settings.get("enabled", True)):
        return 1
    available = max(1, int(cpu_count or _available_cpu_count()))

    def requested_count(value: Any, automatic: int) -> int:
        if value == "auto" or value is None:
            return automatic
        try:
            return max(1, int(value))
        except (TypeError, ValueError):
            return automatic

    cpu_requested = requested_count(
        parallel_settings.get("cpu_workers", "auto"),
        min(available, _AUTO_CPU_WORKER_LIMIT),
    )
    io_requested = requested_count(
        parallel_settings.get("io_workers", "auto"),
        min(available, _AUTO_CPU_WORKER_LIMIT),
    )
    ram_limit = max(1, int(memory_budget_bytes) // _MIN_RAM_PER_WORKER_BYTES)
    return max(1, min(available, cpu_requested, io_requested, ram_limit))


def resolve_gpu_worker_count(
    parallel_settings: dict[str, Any],
    memory_budget_bytes: int,
    *,
    cpu_count: int | None = None,
) -> int:
    """Resolve user-configurable GPU file concurrency under I/O and RAM limits."""
    if not bool(parallel_settings.get("enabled", True)):
        return 1
    available = max(1, int(cpu_count or _available_cpu_count()))

    def requested_count(value: Any, automatic: int) -> int:
        if value == "auto" or value is None:
            return automatic
        try:
            return max(1, min(128, int(value)))
        except (TypeError, ValueError):
            return automatic

    gpu_requested = requested_count(
        parallel_settings.get("gpu_workers", "auto"),
        min(available, _AUTO_GPU_FILE_WORKER_LIMIT),
    )
    io_setting = parallel_settings.get("io_workers", "auto")
    if io_setting == "auto" or io_setting is None:
        # The automatic I/O limit should not silently cap a manually raised
        # GPU worker setting; explicit I/O values remain hard upper bounds.
        io_requested = max(
            gpu_requested,
            min(available, _AUTO_CPU_WORKER_LIMIT),
        )
    else:
        io_requested = requested_count(
            io_setting,
            min(available, _AUTO_CPU_WORKER_LIMIT),
        )
    ram_limit = max(1, int(memory_budget_bytes) // _MIN_RAM_PER_WORKER_BYTES)
    return max(1, min(available, gpu_requested, io_requested, ram_limit))


class AdaptiveGpuWorkerController:
    """Tune GPU file concurrency from observed fingerprint throughput.

    Each successful task contributes its extracted frame count divided by its
    wall time. The mean per-file rate multiplied by the active concurrency is
    used as a conservative throughput estimate. Worker count changes affect
    only future submissions; already-running file tasks are never interrupted.
    """

    def __init__(self, max_workers: int, *, sample_size: int = 4) -> None:
        self.max_workers = max(1, int(max_workers))
        self.target_workers = 1
        self.sample_size = max(2, int(sample_size))
        self.best_workers = 1
        self.best_throughput: float | None = None
        self.last_throughput = 0.0
        self._samples: list[float] = []
        self._stable_windows = 0
        self._slow_windows = 0
        self._cooldown_windows = 0

    def observe(
        self,
        frame_count: int,
        elapsed_seconds: float,
        *,
        submitted_workers: int | None = None,
    ) -> int | None:
        """Record one completed GPU task and return a changed concurrency."""
        if submitted_workers is not None and int(submitted_workers) != self.target_workers:
            # Ignore completions from tasks submitted before the last adjustment.
            return None
        elapsed = float(elapsed_seconds)
        frames = int(frame_count)
        if frames <= 0 or elapsed <= 0 or self.max_workers <= 1:
            return None

        self._samples.append(frames / elapsed)
        required_samples = min(
            self.sample_size,
            max(2, self.target_workers * 2),
        )
        if len(self._samples) < required_samples:
            return None

        measured = (
            sum(self._samples) / len(self._samples)
        ) * self.target_workers
        self._samples.clear()
        self.last_throughput = measured
        previous_target = self.target_workers

        if self.best_throughput is None:
            self.best_throughput = measured
            self.best_workers = self.target_workers
            self._stable_windows = 0
            if self._cooldown_windows > 0:
                self._cooldown_windows -= 1
            elif self.target_workers < self.max_workers:
                self.target_workers += 1
        elif self.target_workers > self.best_workers:
            # We are testing one more worker than the best known setting.
            if measured >= self.best_throughput * 1.03:
                self.best_throughput = measured
                self.best_workers = self.target_workers
                self._stable_windows = 0
                if self.target_workers < self.max_workers:
                    self.target_workers += 1
            else:
                # A higher concurrency did not produce a meaningful gain.
                self.target_workers = self.best_workers
                self._stable_windows = 0
                self._slow_windows = 0
                self._cooldown_windows = 3
        else:
            # We are at the best known setting. Detect sustained throughput
            # loss (for example, when CPU/RAM is busy with other applications).
            if measured < self.best_throughput * 0.82:
                self._slow_windows += 1
                self._stable_windows = 0
            else:
                self._slow_windows = 0
                self._stable_windows += 1
                # Follow slow workload changes without reacting to one noisy
                # measurement.
                self.best_throughput = (
                    self.best_throughput * 0.75 + measured * 0.25
                )

            if self._slow_windows >= 2:
                if self.target_workers > 1:
                    self.target_workers -= 1
                    self.best_workers = self.target_workers
                    # The previous best score belongs to a different
                    # concurrency level. Re-establish a baseline at the new
                    # level before probing upward again.
                    self.best_throughput = None
                    self._stable_windows = 0
                    self._slow_windows = 0
                    self._cooldown_windows = 3
                else:
                    # At the minimum, accept the current workload rate as a
                    # new baseline instead of remaining permanently "slow".
                    self.best_throughput = measured
                    self._slow_windows = 0
                    self._cooldown_windows = 3
            elif self._cooldown_windows > 0:
                self._cooldown_windows -= 1
            elif (
                self._stable_windows >= 4
                and self.target_workers < self.max_workers
            ):
                # Re-test one additional worker periodically; system load can
                # change while a long scan is running.
                self.target_workers += 1
                self._stable_windows = 0

        if self.target_workers != previous_target:
            self._samples.clear()
            return self.target_workers
        return None


class GpuDeviceScheduler:
    """Balance outstanding files in proportion to each GPU's compute-unit count."""

    def __init__(
        self,
        device_ids: list[str],
        weights: dict[str, int] | None = None,
    ) -> None:
        self.device_ids = [str(device_id) for device_id in device_ids]
        if not self.device_ids:
            raise ValueError("At least one GPU device is required")
        supplied_weights = weights or {}
        self._weights = {
            device_id: max(1, int(supplied_weights.get(device_id, 1) or 1))
            for device_id in self.device_ids
        }
        self._loads = {device_id: 0 for device_id in self.device_ids}
        self._cursor = 0

    @property
    def loads(self) -> dict[str, int]:
        return dict(self._loads)

    def acquire(self) -> str:
        normalized = {
            device_id: self._loads[device_id] / self._weights[device_id]
            for device_id in self.device_ids
        }
        minimum = min(normalized.values())
        candidates = [
            device_id for device_id in self.device_ids
            if abs(normalized[device_id] - minimum) < 1e-12
        ]
        # On a clean slate, start with the strongest device. Devices with
        # equal weights rotate so neither one is starved.
        strongest_weight = max(self._weights[device_id] for device_id in candidates)
        preferred = [
            device_id for device_id in candidates
            if self._weights[device_id] == strongest_weight
        ]
        device_id = preferred[self._cursor % len(preferred)]
        self._cursor = (self._cursor + 1) % max(1, len(self.device_ids))
        self._loads[device_id] += 1
        return device_id

    def release(self, device_id: str) -> None:
        key = str(device_id)
        if key not in self._loads:
            raise KeyError(f"Unknown GPU device: {key}")
        if self._loads[key] <= 0:
            raise RuntimeError(f"GPU device load underflow: {key}")
        self._loads[key] -= 1


def _initialize_fingerprint_process(cancel_event) -> None:
    """Install the shared cancellation event in a spawned analysis process."""
    global _PROCESS_CANCEL_EVENT
    _PROCESS_CANCEL_EVENT = cancel_event


def _fingerprint_file_task(
    record: dict[str, Any],
    block_seconds: float,
    memory_budget_bytes: int,
    cancel_event=None,
    compute_device: str = "cpu",
    gpu_memory_mb: int = 0,
    allow_cpu_fallback: bool = True,
    fft_backend_instance: Any | None = None,
) -> dict[str, Any]:
    """Decode and fingerprint one file, returning detailed stage metrics."""
    event = cancel_event if cancel_event is not None else _PROCESS_CANCEL_EVENT
    if event is None:
        event = Event()
    file_id = int(record["file_id"])
    file_revision = int(record["file_revision"])
    if event.is_set():
        return {"file_id": file_id, "file_revision": file_revision, "cancelled": True}

    decoder_metrics: dict[str, float | int] = {}
    fingerprint_metrics: dict[str, float | int] = {}
    attempts: list[dict[str, Any]] = []
    task_started = perf_counter()

    def extract_for_device(device: str) -> AudioFingerprint:
        nonlocal decoder_metrics, fingerprint_metrics
        decoder_metrics = {}
        fingerprint_metrics = {}
        attempt = {
            "compute_device": str(device),
            "decoder_metrics": decoder_metrics,
            "fingerprint_metrics": fingerprint_metrics,
            "completed": False,
        }
        attempts.append(attempt)
        budget = MemoryBudget(max(1, int(memory_budget_bytes)))
        blocks = _iter_bounded_audio_blocks(
            record["path"],
            sample_rate=DEFAULT_SAMPLE_RATE,
            block_seconds=float(block_seconds),
            memory_budget=budget,
            cancel_event=event,
            metrics=decoder_metrics,
        )
        fingerprint = extract_audio_fingerprint(
            blocks,
            sample_rate=DEFAULT_SAMPLE_RATE,
            memory_budget=budget,
            cancel_event=event,
            compute_device=device,
            gpu_memory_mb=gpu_memory_mb,
            fft_backend_instance=(
                fft_backend_instance if str(device) == str(compute_device) else None
            ),
            metrics=fingerprint_metrics,
        )
        attempt["completed"] = True
        return fingerprint

    try:
        actual_device = str(compute_device)
        try:
            fingerprint = extract_for_device(actual_device)
        except ComputeBackendError as exc:
            if actual_device == "cpu" or not allow_cpu_fallback or event.is_set():
                raise
            logger.warning(
                "GPU fingerprint extraction failed for %s; retrying on CPU: %s",
                record["path"],
                exc,
            )
            fingerprint = extract_for_device("cpu")
            actual_device = "cpu"
        if event.is_set():
            return {
                "file_id": file_id,
                "file_revision": file_revision,
                "attempts": attempts,
                "task_wall_seconds": perf_counter() - task_started,
                "cancelled": True,
            }
        return {
            "file_id": file_id,
            "file_revision": file_revision,
            "fingerprint": fingerprint,
            "compute_device": actual_device,
            "decoder_metrics": decoder_metrics,
            "fingerprint_metrics": fingerprint_metrics,
            "attempts": attempts,
            "task_wall_seconds": perf_counter() - task_started,
            "cancelled": False,
        }
    except Exception as exc:
        return {
            "file_id": file_id,
            "file_revision": file_revision,
            "decoder_metrics": decoder_metrics,
            "fingerprint_metrics": fingerprint_metrics,
            "attempts": attempts,
            "task_wall_seconds": perf_counter() - task_started,
            "error": f"{type(exc).__name__}: {exc}",
            "cancelled": False,
        }

def _initialize_comparison_process(
    database_path: str,
    cancel_event,
    cache_bytes_limit: int,
) -> None:
    """Create a process-local SQLite reader and bounded fingerprint cache."""
    global _COMPARISON_STORE, _COMPARISON_CANCEL_EVENT, _COMPARISON_FINGERPRINT_CACHE
    global _COMPARISON_FINGERPRINT_CACHE_BYTES, _COMPARISON_CACHE_BYTES_LIMIT
    _COMPARISON_STORE = AudioIndexStore(database_path)
    _COMPARISON_CANCEL_EVENT = cancel_event
    _COMPARISON_FINGERPRINT_CACHE = OrderedDict()
    _COMPARISON_FINGERPRINT_CACHE_BYTES = 0
    _COMPARISON_CACHE_BYTES_LIMIT = max(1, int(cache_bytes_limit))


def _load_comparison_process_fingerprint(
    file_id: int,
    file_revision: int,
) -> AudioFingerprint:
    if _COMPARISON_STORE is None:
        raise RuntimeError("Comparison worker database is not initialized")
    key = (int(file_id), int(file_revision))
    cached = _COMPARISON_FINGERPRINT_CACHE.get(key)
    if cached is not None:
        _COMPARISON_FINGERPRINT_CACHE.move_to_end(key)
        return cached
    raw = _COMPARISON_STORE.load_fingerprint(
        file_id=key[0],
        file_revision=key[1],
        algorithm_version=FINGERPRINT_VERSION,
    )
    if raw is None:
        raise RuntimeError(f"Fingerprint cache missing for file {file_id}")
    fingerprint = AudioFingerprint.from_bytes(
        raw["payload"],
        frame_count=raw["frame_count"],
        sample_rate=raw["sample_rate"],
        hop_size=raw["hop_size"],
        algorithm_version=FINGERPRINT_VERSION,
    )
    global _COMPARISON_FINGERPRINT_CACHE_BYTES
    fingerprint_bytes = int(fingerprint.landmarks.nbytes)
    if fingerprint_bytes <= _COMPARISON_CACHE_BYTES_LIMIT:
        while _COMPARISON_FINGERPRINT_CACHE and (
            len(_COMPARISON_FINGERPRINT_CACHE) >= _COMPARISON_CACHE_LIMIT
            or _COMPARISON_FINGERPRINT_CACHE_BYTES + fingerprint_bytes > _COMPARISON_CACHE_BYTES_LIMIT
        ):
            _, evicted = _COMPARISON_FINGERPRINT_CACHE.popitem(last=False)
            _COMPARISON_FINGERPRINT_CACHE_BYTES -= int(evicted.landmarks.nbytes)
        _COMPARISON_FINGERPRINT_CACHE[key] = fingerprint
        _COMPARISON_FINGERPRINT_CACHE_BYTES += fingerprint_bytes
    return fingerprint


def _compare_pair_task(job: dict[str, Any]) -> dict[str, Any]:
    """Compare one pair using process-local read connections and a tiny LRU cache."""
    event = _COMPARISON_CANCEL_EVENT
    if event is not None and event.is_set():
        return {"cancelled": True}
    comparison_id = int(job["comparison_id"])
    try:
        low_key = (int(job["file_id_low"]), int(job["file_revision_low"]))
        high_key = (int(job["file_id_high"]), int(job["file_revision_high"]))
        low = _load_comparison_process_fingerprint(*low_key)
        high = _load_comparison_process_fingerprint(*high_key)
        if event is not None and event.is_set():
            return {"cancelled": True}
        comparison = compare_audio_fingerprints(low, high)
        return {
            "comparison_id": comparison_id,
            "file_id_low": low_key[0],
            "file_id_high": high_key[0],
            "file_revision_low": low_key[1],
            "file_revision_high": high_key[1],
            "similarity_score": comparison.similarity_score,
            "coverage_low": comparison.coverage_a,
            "coverage_high": comparison.coverage_b,
            "matched_landmarks": comparison.matched_landmarks,
            "alignment_offset_seconds": comparison.alignment_offset_seconds,
            "cancelled": False,
        }
    except Exception as exc:
        return {
            "comparison_id": comparison_id,
            "error": f"{type(exc).__name__}: {exc}",
            "cancelled": False,
        }


def _iter_bounded_audio_blocks(
    path: str | Path,
    *,
    sample_rate: int,
    block_seconds: float,
    memory_budget: MemoryBudget,
    cancel_event: Event,
    queue_size: int = _DECODE_QUEUE_BLOCKS,
    metrics: dict[str, float | int] | None = None,
) -> Iterator[AudioBlock]:
    """Overlap decoding and fingerprint extraction with bounded back-pressure."""
    queue: BoundedTaskQueue[AudioBlock] = BoundedTaskQueue(queue_size)
    producer_errors: list[Exception] = []

    def produce() -> None:
        try:
            for block in iter_audio_blocks(
                path,
                sample_rate=sample_rate,
                block_seconds=block_seconds,
                memory_budget=memory_budget,
                cancel_event=cancel_event,
                metrics=metrics,
            ):
                if not queue.put(block, cancel_event=cancel_event):
                    block.release()
                    break
        except Exception as exc:
            producer_errors.append(exc)
        finally:
            queue.close()

    producer = Thread(target=produce, name="audio-decode-producer", daemon=True)
    producer.start()
    try:
        while True:
            block = queue.get(timeout=0.1, cancel_event=cancel_event)
            if block is None:
                if queue.closed or cancel_event.is_set():
                    break
                continue
            try:
                yield block
            finally:
                # Extraction also releases this idempotent reservation. Keeping
                # a cleanup here covers cancellation immediately after get().
                block.release()
                queue.task_done()
    finally:
        # Wake a producer blocked by back-pressure and release all queued PCM
        # while it exits; otherwise pending blocks could starve its RAM wait.
        queue.close()
        while producer.is_alive():
            pending = queue.get(timeout=0.05)
            if pending is not None:
                pending.release()
                queue.task_done()
            producer.join(0.05)

        while True:
            pending = queue.get(timeout=0)
            if pending is None:
                break
            pending.release()
            queue.task_done()
        queue.join(timeout=1.0)

    if producer_errors:
        error = producer_errors[0]
        raise RuntimeError(f"Audio decoding failed for {path}: {error}") from error


class CandidateQueueWorker(QThread):
    """Create persistent candidate-pair reservations without blocking the GUI."""

    progress = Signal(int, int)
    completed = Signal(int, int, bool)
    failed = Signal(str)

    def __init__(
        self,
        database_path: str | Path,
        file_ids: list[int],
        duration_settings: dict[str, Any],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.database_path = Path(database_path)
        self.file_ids = list(file_ids)
        self.duration_settings = dict(duration_settings)
        self._cancelled = Event()
        self._pause_condition = Condition()
        self._paused = False

    def pause(self) -> None:
        with self._pause_condition:
            self._paused = True

    def resume(self) -> None:
        with self._pause_condition:
            self._paused = False
            self._pause_condition.notify_all()

    def cancel(self) -> None:
        self._cancelled.set()
        self.resume()

    def _checkpoint(self) -> bool:
        with self._pause_condition:
            while self._paused and not self._cancelled.is_set():
                self._pause_condition.wait(timeout=0.25)
        return not self._cancelled.is_set()

    def run(self) -> None:
        try:
            store = AudioIndexStore(self.database_path)
            inserted, considered, cancelled = store.enqueue_duration_candidates(
                self.file_ids,
                self.duration_settings,
                cancel_event=self._cancelled,
                progress_callback=lambda processed, new: self.progress.emit(processed, new),
                checkpoint_callback=self._checkpoint,
                fingerprint_version=FINGERPRINT_VERSION,
            )
            self.completed.emit(inserted, considered, cancelled)
        except Exception as exc:
            logger.exception("Could not create duration-qualified comparison candidates")
            self.failed.emit(str(exc))
            self.completed.emit(0, 0, True)


class FingerprintComparisonWorker(QThread):
    """Extract cached landmarks and score all pending pairs for the scan scope."""

    progress = Signal(str, int, int)
    completed = Signal(dict, list)
    failed = Signal(str)

    def __init__(
        self,
        database_path: str | Path,
        file_ids: list[int],
        duration_settings: dict[str, Any],
        memory_settings: dict[str, Any],
        parallel_settings: dict[str, Any] | None = None,
        compute_settings: dict[str, Any] | None = None,
        comparison_settings: dict[str, Any] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.database_path = Path(database_path)
        self.file_ids = list(file_ids)
        self.duration_settings = dict(duration_settings)
        self.memory_settings = dict(memory_settings)
        self.parallel_settings = dict(parallel_settings or {})
        self.compute_settings = dict(compute_settings or {})
        self.comparison_settings = dict(comparison_settings or {})
        self._cancelled = Event()
        self._process_cancel_event = None
        self._pause_condition = Condition()
        self._paused = False

    def pause(self) -> None:
        with self._pause_condition:
            self._paused = True

    def resume(self) -> None:
        with self._pause_condition:
            self._paused = False
            self._pause_condition.notify_all()

    def cancel(self) -> None:
        self._cancelled.set()
        if self._process_cancel_event is not None:
            self._process_cancel_event.set()
        self.resume()

    def _checkpoint(self) -> bool:
        with self._pause_condition:
            while self._paused and not self._cancelled.is_set():
                self._pause_condition.wait(timeout=0.25)
        return not self._cancelled.is_set()

    def _load_cached_fingerprint(
        self,
        store: AudioIndexStore,
        file_id: int,
        file_revision: int,
    ) -> AudioFingerprint | None:
        cached = store.load_fingerprint(
            file_id=file_id,
            file_revision=file_revision,
            algorithm_version=FINGERPRINT_VERSION,
        )
        if cached is None:
            return None
        return AudioFingerprint.from_bytes(
            cached["payload"],
            frame_count=cached["frame_count"],
            sample_rate=cached["sample_rate"],
            hop_size=cached["hop_size"],
            algorithm_version=FINGERPRINT_VERSION,
        )

    def run(self) -> None:
        summary = {
            "files_total": 0,
            "files_fingerprinted": 0,
            "files_reused": 0,
            "file_errors": 0,
            "pairs_total": 0,
            "pairs_compared": 0,
            "pair_errors": 0,
            "cancelled": False,
        }
        try:
            store = AudioIndexStore(self.database_path)
            candidate_version = store.comparison_version(
                self.duration_settings,
                FINGERPRINT_VERSION,
            )
            total_participating_files = store.count_pending_fingerprint_files(
                self.file_ids,
                candidate_version=candidate_version,
            )
            files = store.list_pending_fingerprint_files(
                self.file_ids,
                candidate_version=candidate_version,
                fingerprint_version=FINGERPRINT_VERSION,
            )
            summary["files_total"] = total_participating_files
            summary["files_reused"] = max(0, total_participating_files - len(files))
            budget = MemoryBudget.from_settings(self.memory_settings)
            block_seconds = float(self.memory_settings.get("audio_block_seconds", 10.0))
            failed_files: dict[int, str] = {}
            selected_compute_devices = resolve_compute_devices(self.compute_settings)
            gpu_memory_mb = int(self.compute_settings.get("max_vram_mb", 0) or 0)
            allow_cpu_fallback = bool(self.compute_settings.get("allow_cpu_fallback", True))
            gpu_backends: dict[str, Any] = {}
            configured_opencl_queues = self.compute_settings.get("opencl_queues", 2)
            try:
                configured_opencl_queues = min(4, max(1, int(configured_opencl_queues)))
            except (TypeError, ValueError):
                configured_opencl_queues = 2
            opencl_queue_limit = min(
                configured_opencl_queues,
                resolve_gpu_worker_count(self.parallel_settings, budget.limit_bytes),
                max(1, len(files)),
            )
            if selected_compute_devices != ["cpu"] and files:
                backend_errors: list[str] = []
                for device_id in selected_compute_devices:
                    try:
                        if str(device_id).startswith("cuda:"):
                            backend = CudaFftBackend(
                                device_id,
                                max_memory_mb=gpu_memory_mb,
                            )
                        elif str(device_id).startswith("opencl:"):
                            backend = OpenClFftBackend(
                                device_id,
                                max_memory_mb=gpu_memory_mb,
                                queue_count=opencl_queue_limit,
                            )
                        else:
                            raise ComputeBackendError(
                                f"Unsupported GPU device identifier: {device_id}"
                            )
                        gpu_backends[str(device_id)] = backend
                    except ComputeBackendError as exc:
                        backend_errors.append(f"{device_id}: {exc}")
                        logger.exception(
                            "Could not initialize selected GPU %s",
                            device_id,
                        )

                if backend_errors:
                    logger.warning(
                        "Some selected GPU devices could not be initialized: %s",
                        "; ".join(backend_errors),
                    )
                if not gpu_backends:
                    if not allow_cpu_fallback:
                        raise ComputeBackendError(
                            "No selected GPU could be initialized: "
                            + "; ".join(backend_errors)
                        )
                    logger.warning(
                        "No selected GPU could be initialized; using CPU: %s",
                        "; ".join(backend_errors) or "no usable GPU selected",
                    )

            using_gpu = bool(gpu_backends)
            active_gpu_devices = list(gpu_backends)
            compute_device = ",".join(active_gpu_devices) if using_gpu else "cpu"

            if using_gpu:
                worker_limit = resolve_gpu_worker_count(
                    self.parallel_settings,
                    budget.limit_bytes,
                )
            else:
                worker_limit = resolve_cpu_worker_count(
                    self.parallel_settings,
                    budget.limit_bytes,
                )
            worker_limit = min(worker_limit, max(1, len(files)))
            worker_controller = (
                AdaptiveGpuWorkerController(worker_limit)
                if using_gpu and worker_limit > 1
                else None
            )
            worker_count = (
                worker_controller.target_workers
                if worker_controller is not None
                else worker_limit
            )
            summary["compute_device"] = compute_device
            summary["compute_devices"] = active_gpu_devices
            summary["fingerprint_workers"] = worker_count
            summary["gpu_workers"] = worker_count if using_gpu else 0
            summary["gpu_workers_peak"] = worker_count if using_gpu else 0
            summary["gpu_workers_limit"] = worker_limit if using_gpu else 0
            # Divide by the maximum possible concurrency, not the initial
            # adaptive target, so raising workers cannot exceed the RAM plan.
            per_worker_budget = max(1, budget.limit_bytes // worker_limit)
            summary["cpu_workers"] = worker_count if not using_gpu else 0
            logger.info("Fingerprint compute devices: %s", compute_device)
            logger.info(
                "Fingerprint extraction workers: %d active / %d maximum, %.1f MiB RAM budget per maximum worker",
                worker_count,
                worker_limit,
                per_worker_budget / (1024 * 1024),
            )
            if worker_controller is not None:
                logger.info(
                    "Adaptive GPU concurrency enabled: starts at 1 and tunes between 1 and %d workers using measured fingerprint throughput",
                    worker_limit,
                )
            for device_id, backend in gpu_backends.items():
                queue_note = (
                    f" · {int(getattr(backend, 'queue_count', 1) or 1)} OpenCL queue(s)"
                    if hasattr(backend, "queue_count") else ""
                )
                logger.info(
                    "GPU worker target: %s (%s%s)",
                    device_id,
                    f"{getattr(backend, 'device_name', 'GPU')} · "
                    f"{int(getattr(backend, 'compute_units', 0) or 0)} CU",
                    queue_note,
                )
            if using_gpu:
                total_execution_queues = sum(
                    int(getattr(backend, "queue_count", 1) or 1)
                    for backend in gpu_backends.values()
                )
                logger.info(
                    "Using %d GPU execution queue(s) across %d device(s); OpenCL queues per device=%s",
                    total_execution_queues,
                    len(gpu_backends),
                    ", ".join(
                        f"{device_id}:{int(getattr(backend, 'queue_count', 1) or 1)}"
                        for device_id, backend in gpu_backends.items()
                    ) or "CUDA serialized",
                )
            self.progress.emit("workers", worker_count, worker_limit)

            if files:
                gpu_stage_started = perf_counter()
                decoder_metrics_total: dict[str, float | int] = {}
                fingerprint_metrics_total: dict[str, float | int] = {}
                decoder_work_metrics_total: dict[str, float | int] = {}
                fingerprint_work_metrics_total: dict[str, float | int] = {}
                gpu_fingerprint_work_metrics_total: dict[str, float | int] = {}
                fingerprint_profile_files = 0
                fingerprint_profile_attempts = 0
                fingerprint_task_wall_seconds = 0.0
                database_write_seconds = 0.0
                gpu_fallback_files = 0
                cancelled_fingerprint_tasks = 0
                # CPU-bound Python landmark work uses spawned processes.
                # GPU files use threads and one independent shared backend per device.
                use_process_pool = not using_gpu and worker_count > 1
                if use_process_pool:
                    process_context = mp.get_context("spawn")
                    process_cancel_event = process_context.Event()
                    self._process_cancel_event = process_cancel_event
                    executor = ProcessPoolExecutor(
                        max_workers=worker_count,
                        mp_context=process_context,
                        initializer=_initialize_fingerprint_process,
                        initargs=(process_cancel_event,),
                    )
                else:
                    executor = ThreadPoolExecutor(
                        max_workers=worker_limit,
                        thread_name_prefix="fingerprint-file",
                    )
                task_cancel_event = None if use_process_pool else self._cancelled

                pending = {}
                gpu_scheduler = (
                    GpuDeviceScheduler(
                        active_gpu_devices,
                        weights={
                            device_id: int(getattr(backend, "compute_units", 0) or 1)
                            for device_id, backend in gpu_backends.items()
                        },
                    )
                    if using_gpu else None
                )
                next_file_index = 0
                completed_files = 0
                try:
                    while next_file_index < len(files) or pending:
                        while (
                            next_file_index < len(files)
                            and len(pending) < (
                                worker_controller.target_workers
                                if worker_controller is not None
                                else worker_count
                            )
                            and not self._cancelled.is_set()
                        ):
                            if not self._checkpoint():
                                break
                            record = dict(files[next_file_index])
                            task_device = "cpu"
                            task_backend = None
                            if using_gpu:
                                task_device = gpu_scheduler.acquire()
                                task_backend = gpu_backends[task_device]
                            submitted_at = perf_counter()
                            submitted_workers = (
                                worker_controller.target_workers
                                if worker_controller is not None
                                else worker_count
                            )
                            future = executor.submit(
                                _fingerprint_file_task,
                                record,
                                block_seconds,
                                per_worker_budget,
                                task_cancel_event,
                                task_device,
                                gpu_memory_mb,
                                allow_cpu_fallback,
                                task_backend,
                            )
                            pending[future] = (
                                record,
                                task_device,
                                submitted_at,
                                submitted_workers,
                            )
                            next_file_index += 1

                        if not pending:
                            if self._cancelled.is_set():
                                summary["cancelled"] = True
                                break
                            if next_file_index < len(files):
                                continue
                            break

                        done, _ = wait(
                            pending,
                            timeout=0.1,
                            return_when=FIRST_COMPLETED,
                        )
                        for future in done:
                            record, task_device, submitted_at, submitted_workers = pending.pop(future)
                            if using_gpu:
                                gpu_scheduler.release(task_device)
                            completed_files += 1
                            try:
                                outcome = future.result()
                            except Exception as exc:
                                outcome = {
                                    "file_id": int(record["file_id"]),
                                    "file_revision": int(record["file_revision"]),
                                    "error": f"{type(exc).__name__}: {exc}",
                                }

                            attempts = outcome.get("attempts") or []
                            fingerprint_profile_attempts += len(attempts)
                            saw_gpu_attempt = False
                            saw_cpu_retry = False
                            for attempt in attempts:
                                attempt_device = str(attempt.get("compute_device", "cpu"))
                                attempt_decoder = attempt.get("decoder_metrics")
                                attempt_fingerprint = attempt.get("fingerprint_metrics")
                                _merge_metrics(decoder_work_metrics_total, attempt_decoder)
                                _merge_metrics(fingerprint_work_metrics_total, attempt_fingerprint)
                                if attempt_device != "cpu":
                                    saw_gpu_attempt = True
                                    _merge_metrics(
                                        gpu_fingerprint_work_metrics_total,
                                        attempt_fingerprint,
                                    )
                                elif saw_gpu_attempt:
                                    saw_cpu_retry = True
                            if saw_cpu_retry:
                                gpu_fallback_files += 1

                            if outcome.get("cancelled") or self._cancelled.is_set():
                                cancelled_fingerprint_tasks += 1
                                summary["cancelled"] = True
                                continue

                            _merge_metrics(
                                decoder_metrics_total,
                                outcome.get("decoder_metrics"),
                            )
                            _merge_metrics(
                                fingerprint_metrics_total,
                                outcome.get("fingerprint_metrics"),
                            )
                            fingerprint_task_wall_seconds += float(
                                outcome.get("task_wall_seconds", 0.0) or 0.0
                            )
                            if outcome.get("decoder_metrics") or outcome.get("fingerprint_metrics"):
                                fingerprint_profile_files += 1

                            if outcome.get("error"):
                                file_id = int(record["file_id"])
                                failed_files[file_id] = str(outcome["error"])
                                summary["file_errors"] += 1
                                logger.error(
                                    "Fingerprint extraction failed for %s: %s",
                                    record["path"],
                                    outcome["error"],
                                )
                            else:
                                fingerprint = outcome["fingerprint"]
                                actual_device = str(outcome.get("compute_device", compute_device))
                                if actual_device != task_device:
                                    logger.warning("File %s used CPU fallback after GPU failure", record["path"])
                                elif worker_controller is not None:
                                    previous_target = worker_controller.target_workers
                                    adjusted_target = worker_controller.observe(
                                        fingerprint.frame_count,
                                        max(1e-6, perf_counter() - submitted_at),
                                        submitted_workers=submitted_workers,
                                    )
                                    if adjusted_target is not None:
                                        worker_count = adjusted_target
                                        summary["fingerprint_workers"] = adjusted_target
                                        summary["gpu_workers"] = adjusted_target
                                        summary["gpu_workers_peak"] = max(
                                            int(summary["gpu_workers_peak"]),
                                            adjusted_target,
                                        )
                                        logger.info(
                                            "Adaptive GPU concurrency: %d -> %d workers (limit %d, estimated throughput %.1f frames/s)",
                                            previous_target,
                                            adjusted_target,
                                            worker_limit,
                                            worker_controller.last_throughput,
                                        )
                                        self.progress.emit(
                                            "workers",
                                            adjusted_target,
                                            worker_limit,
                                        )
                                database_write_started = perf_counter()
                                store.save_fingerprint(
                                    file_id=int(record["file_id"]),
                                    file_revision=int(record["file_revision"]),
                                    algorithm_version=FINGERPRINT_VERSION,
                                    frame_count=fingerprint.frame_count,
                                    sample_rate=fingerprint.sample_rate,
                                    hop_size=fingerprint.hop_size,
                                    landmark_count=fingerprint.landmark_count,
                                    payload=fingerprint.to_bytes(),
                                )
                                database_write_seconds += perf_counter() - database_write_started
                                summary["files_fingerprinted"] += 1

                            self.progress.emit(
                                "fingerprint",
                                summary["files_reused"] + completed_files,
                                summary["files_total"],
                            )
                finally:
                    if self._cancelled.is_set():
                        if self._process_cancel_event is not None:
                            self._process_cancel_event.set()
                        for future in pending:
                            future.cancel()
                    executor.shutdown(
                        wait=True,
                        cancel_futures=self._cancelled.is_set(),
                    )
                    self._process_cancel_event = None
                    if using_gpu:
                        gpu_stage_seconds = max(1e-9, perf_counter() - gpu_stage_started)
                        total_backend_seconds = 0.0
                        total_backend_lock_wait_seconds = 0.0
                        total_fft_frames = 0
                        total_fft_calls = 0
                        total_fft_attempts = 0
                        total_fft_failures = 0
                        total_attempted_fft_frames = 0
                        for device_id, backend in gpu_backends.items():
                            stats_method = getattr(backend, "performance_stats", None)
                            if not callable(stats_method):
                                continue
                            stats = stats_method()
                            calls = int(stats.get("calls", 0))
                            frames = int(stats.get("frames", 0))
                            attempts_count = int(stats.get("attempts", calls))
                            failures = int(stats.get("failures", 0))
                            attempted_frames = int(stats.get("attempted_frames", frames))
                            backend_seconds = float(stats.get("service_seconds", stats.get("seconds", 0.0)))
                            lock_wait_seconds = float(stats.get("lock_wait_seconds", 0.0))
                            activity_percent = min(
                                100.0,
                                backend_seconds / gpu_stage_seconds * 100.0,
                            )
                            total_backend_seconds += backend_seconds
                            total_backend_lock_wait_seconds += lock_wait_seconds
                            total_fft_frames += frames
                            total_fft_calls += calls
                            total_fft_attempts += attempts_count
                            total_fft_failures += failures
                            total_attempted_fft_frames += attempted_frames
                            queue_stats_method = getattr(backend, "queue_stats", None)
                            if callable(queue_stats_method):
                                for queue_stats in queue_stats_method():
                                    logger.info(
                                        "OpenCL queue activity: %s queue=%d | calls=%d | attempts=%d | failures=%d | frames=%d | lock_wait=%.2fs | backend_service=%.2fs",
                                        device_id,
                                        int(queue_stats.get("queue_index", 0)),
                                        int(queue_stats.get("calls", 0)),
                                        int(queue_stats.get("attempts", 0)),
                                        int(queue_stats.get("failures", 0)),
                                        int(queue_stats.get("frames", 0)),
                                        float(queue_stats.get("lock_wait_seconds", 0.0)),
                                        float(queue_stats.get("service_seconds", 0.0)),
                                    )
                            logger.info(
                                "GPU FFT activity: %s (%s) | queues=%d | calls=%d | attempts=%d | failures=%d | frames=%d | attempted_frames=%d | avg_batch=%.1f | lock_wait=%.2fs | backend_time=%.2fs | extraction_wall=%.2fs | backend_activity=%.1f%%",
                                device_id,
                                getattr(backend, "device_name", "GPU"),
                                int(getattr(backend, "queue_count", 1) or 1),
                                calls,
                                attempts_count,
                                failures,
                                frames,
                                attempted_frames,
                                frames / calls if calls else 0.0,
                                lock_wait_seconds,
                                backend_seconds,
                                gpu_stage_seconds,
                                activity_percent,
                            )
                        aggregate_activity = min(
                            100.0,
                            total_backend_seconds / gpu_stage_seconds * 100.0,
                        )
                        total_execution_queues = sum(
                            int(getattr(backend, "queue_count", 1) or 1)
                            for backend in gpu_backends.values()
                        )
                        logger.info(
                            "GPU FFT aggregate: devices=%d | queues=%d | calls=%d | attempts=%d | failures=%d | frames=%d | attempted_frames=%d | lock_wait=%.2fs | backend_service=%.2fs | extraction_wall=%.2fs | summed_backend_activity=%.1f%%",
                            len(gpu_backends),
                            total_execution_queues,
                            total_fft_calls,
                            total_fft_attempts,
                            total_fft_failures,
                            total_fft_frames,
                            total_attempted_fft_frames,
                            total_backend_lock_wait_seconds,
                            total_backend_seconds,
                            gpu_stage_seconds,
                            aggregate_activity,
                        )
                    decode_demux = float(decoder_metrics_total.get("decoder_demux_seconds", 0.0))
                    decode_packet = float(decoder_metrics_total.get("decoder_packet_decode_seconds", 0.0))
                    decode_resample = float(decoder_metrics_total.get("decoder_resample_seconds", 0.0))
                    decode_buffer = float(decoder_metrics_total.get("decoder_buffer_seconds", 0.0))
                    decode_active = decode_demux + decode_packet + decode_resample + decode_buffer
                    input_samples = int(decoder_metrics_total.get("decoder_samples", 0))
                    fft_calls = int(fingerprint_metrics_total.get("fft_calls", 0))
                    fft_frames = int(fingerprint_metrics_total.get("fft_frames", 0))
                    fft_seconds = float(fingerprint_metrics_total.get("fft_seconds", 0.0))
                    peak_frames = int(fingerprint_metrics_total.get("peak_frames", 0))
                    peak_seconds = float(fingerprint_metrics_total.get("peak_extraction_seconds", 0.0))
                    landmark_candidates = int(fingerprint_metrics_total.get("landmark_candidates", 0))
                    landmark_seconds = float(fingerprint_metrics_total.get("landmark_build_seconds", 0.0))
                    final_landmarks = int(fingerprint_metrics_total.get("final_landmarks", 0))
                    stage_wall_seconds = max(1e-9, perf_counter() - gpu_stage_started)
                    logger.info(
                        "Fingerprint stage counts: profiled_files=%d | packets=%d | invalid_packets=%d | decoded_frames=%d | decoded_samples=%d | decoded_blocks=%d | fft_calls=%d | fft_frames=%d | avg_batch=%.1f | peak_frames=%d | landmark_candidates=%d | final_landmarks=%d",
                        fingerprint_profile_files,
                        int(decoder_metrics_total.get("decoder_packets", 0)),
                        int(decoder_metrics_total.get("decoder_invalid_packets", 0)),
                        int(decoder_metrics_total.get("decoder_frames", 0)),
                        input_samples,
                        int(decoder_metrics_total.get("decoder_blocks", 0)),
                        fft_calls,
                        fft_frames,
                        fft_frames / fft_calls if fft_calls else 0.0,
                        peak_frames,
                        landmark_candidates,
                        final_landmarks,
                    )
                    logger.info(
                        "Fingerprint stage time (summed per-file worker time): demux=%.2fs | packet_decode=%.2fs | resample=%.2fs | decoder_buffer=%.2fs | input_wait=%.2fs | setup=%.2fs | frame_prepare=%.2fs | batch_prepare=%.2fs | FFT_call=%.2fs | peak_extract=%.2fs | landmark_build=%.2fs | finalize=%.2fs | DB_write=%.2fs | per_file_wall_sum=%.2fs",
                        decode_demux,
                        decode_packet,
                        decode_resample,
                        decode_buffer,
                        float(fingerprint_metrics_total.get("input_wait_seconds", 0.0)),
                        float(fingerprint_metrics_total.get("setup_seconds", 0.0)),
                        float(fingerprint_metrics_total.get("buffer_prepare_seconds", 0.0)),
                        float(fingerprint_metrics_total.get("batch_prepare_seconds", 0.0)),
                        fft_seconds,
                        peak_seconds,
                        landmark_seconds,
                        float(fingerprint_metrics_total.get("finalize_seconds", 0.0)),
                        database_write_seconds,
                        fingerprint_task_wall_seconds,
                    )
                    logger.info(
                        "Fingerprint stage throughput: decode=%.2f Msamples/s | FFT=%.1f frames/s | peak=%.1f frames/s | landmark=%.1f candidates/s | end_to_end=%.1f frames/s",
                        input_samples / decode_active / 1_000_000 if decode_active > 0 else 0.0,
                        fft_frames / fft_seconds if fft_seconds > 0 else 0.0,
                        peak_frames / peak_seconds if peak_seconds > 0 else 0.0,
                        landmark_candidates / landmark_seconds if landmark_seconds > 0 else 0.0,
                        fft_frames / stage_wall_seconds,
                    )
                    logger.info(
                        "FFT worker contention: attempts=%d | failed_calls=%d | lock_wait=%.2fs | backend_service=%.2fs | call_wall=%.2fs | CPU_fallback_files=%d | cancelled_tasks=%d",
                        int(gpu_fingerprint_work_metrics_total.get("fft_attempts", 0)),
                        int(gpu_fingerprint_work_metrics_total.get("fft_failed_calls", 0)),
                        float(gpu_fingerprint_work_metrics_total.get("fft_lock_wait_seconds", 0.0)),
                        float(gpu_fingerprint_work_metrics_total.get("fft_backend_service_seconds", 0.0)),
                        float(gpu_fingerprint_work_metrics_total.get("fft_call_seconds", 0.0)),
                        gpu_fallback_files,
                        cancelled_fingerprint_tasks,
                    )
                    logger.info(
                        "Fingerprint attempted work: decoder_samples=%d | fft_frames=%d | fft_attempts=%d | profiled_files=%d | profiled_attempts=%d",
                        int(decoder_work_metrics_total.get("decoder_samples", 0)),
                        int(fingerprint_work_metrics_total.get("fft_frames", 0)),
                        int(fingerprint_work_metrics_total.get("fft_attempts", 0)),
                        fingerprint_profile_files,
                        fingerprint_profile_attempts,
                    )
                    # Timings are summed across files and therefore include
                    # concurrent worker activity; they are not wall-clock slices.
                    # Release the selected GPU context before CPU pair comparison.
                    gpu_backends.clear()

                if self._cancelled.is_set():
                    summary["cancelled"] = True

            if not summary["cancelled"]:
                summary["pairs_total"] = store.count_pending_comparison_jobs(
                    self.file_ids,
                    candidate_version=candidate_version,
                )
                comparison_worker_count = resolve_cpu_worker_count(
                    self.parallel_settings,
                    budget.limit_bytes,
                )
                summary["comparison_workers"] = comparison_worker_count
                self.progress.emit(
                    "comparison_workers",
                    comparison_worker_count,
                    comparison_worker_count,
                )
                if comparison_worker_count > 1:
                    # Comparison workers have independent SQLite readers and a
                    # two-item LRU fingerprint cache. Only this parent writes.
                    comparison_context = mp.get_context("spawn")
                    comparison_cancel_event = comparison_context.Event()
                    self._process_cancel_event = comparison_cancel_event
                    comparison_executor = ProcessPoolExecutor(
                        max_workers=comparison_worker_count,
                        mp_context=comparison_context,
                        initializer=_initialize_comparison_process,
                        initargs=(
                            str(self.database_path),
                            comparison_cancel_event,
                            max(
                                8 * 1024 * 1024,
                                min(
                                    128 * 1024 * 1024,
                                    (budget.limit_bytes // comparison_worker_count) // 4,
                                ),
                            ),
                        ),
                    )
                    jobs = iter(store.iter_pending_comparison_jobs(
                        self.file_ids,
                        candidate_version=candidate_version,
                        batch_size=128,
                    ))
                    pending_jobs: dict[Any, dict[str, Any]] = {}
                    exhausted = False
                    completed_pairs = 0
                    maximum_pending = comparison_worker_count * 2
                    try:
                        while pending_jobs or not exhausted:
                            while (
                                not exhausted
                                and len(pending_jobs) < maximum_pending
                                and not self._cancelled.is_set()
                            ):
                                if not self._checkpoint():
                                    break
                                try:
                                    job = next(jobs)
                                except StopIteration:
                                    exhausted = True
                                    break
                                low_id = int(job["file_id_low"])
                                high_id = int(job["file_id_high"])
                                if low_id in failed_files or high_id in failed_files:
                                    file_id = low_id if low_id in failed_files else high_id
                                    message = (
                                        "A source file could not be fingerprinted: "
                                        + failed_files[file_id]
                                    )
                                    store.fail_comparison_job(int(job["comparison_id"]), message)
                                    summary["pair_errors"] += 1
                                    completed_pairs += 1
                                    self.progress.emit(
                                        "comparison",
                                        completed_pairs,
                                        int(summary["pairs_total"]),
                                    )
                                    continue
                                future = comparison_executor.submit(_compare_pair_task, dict(job))
                                pending_jobs[future] = dict(job)

                            if not pending_jobs:
                                if self._cancelled.is_set() or exhausted:
                                    break
                                continue

                            done, _ = wait(
                                pending_jobs,
                                timeout=0.1,
                                return_when=FIRST_COMPLETED,
                            )
                            for future in done:
                                job = pending_jobs.pop(future)
                                completed_pairs += 1
                                try:
                                    outcome = future.result()
                                except Exception as exc:
                                    outcome = {
                                        "comparison_id": int(job["comparison_id"]),
                                        "error": f"{type(exc).__name__}: {exc}",
                                    }
                                if outcome.get("cancelled") or self._cancelled.is_set():
                                    summary["cancelled"] = True
                                    continue
                                if outcome.get("error"):
                                    store.fail_comparison_job(
                                        int(job["comparison_id"]),
                                        str(outcome["error"]),
                                    )
                                    summary["pair_errors"] += 1
                                    logger.error(
                                        "Fingerprint pair comparison failed for job %s: %s",
                                        job["comparison_id"],
                                        outcome["error"],
                                    )
                                else:
                                    store.save_comparison_result(
                                        comparison_id=int(outcome["comparison_id"]),
                                        file_id_low=int(outcome["file_id_low"]),
                                        file_id_high=int(outcome["file_id_high"]),
                                        file_revision_low=int(outcome["file_revision_low"]),
                                        file_revision_high=int(outcome["file_revision_high"]),
                                        fingerprint_version=FINGERPRINT_VERSION,
                                        similarity_score=float(outcome["similarity_score"]),
                                        coverage_low=float(outcome["coverage_low"]),
                                        coverage_high=float(outcome["coverage_high"]),
                                        matched_landmarks=int(outcome["matched_landmarks"]),
                                        alignment_offset_seconds=float(outcome["alignment_offset_seconds"]),
                                    )
                                    summary["pairs_compared"] += 1
                                self.progress.emit(
                                    "comparison",
                                    completed_pairs,
                                    int(summary["pairs_total"]),
                                )
                    finally:
                        if self._cancelled.is_set():
                            comparison_cancel_event.set()
                            for future in pending_jobs:
                                future.cancel()
                        comparison_executor.shutdown(
                            wait=True,
                            cancel_futures=self._cancelled.is_set(),
                        )
                        self._process_cancel_event = None
                    if self._cancelled.is_set():
                        summary["cancelled"] = True
                else:
                    cache: dict[tuple[int, int], AudioFingerprint] = {}
                    for index, job in enumerate(
                        store.iter_pending_comparison_jobs(
                            self.file_ids,
                            candidate_version=candidate_version,
                            batch_size=128,
                        ),
                        start=1,
                    ):
                        if not self._checkpoint():
                            summary["cancelled"] = True
                            break
                        try:
                            low_key = (int(job["file_id_low"]), int(job["file_revision_low"]))
                            high_key = (int(job["file_id_high"]), int(job["file_revision_high"]))
                            if low_key in failed_files:
                                raise RuntimeError("First audio file could not be fingerprinted: " + failed_files[low_key[0]])
                            if high_key in failed_files:
                                raise RuntimeError("Second audio file could not be fingerprinted: " + failed_files[high_key[0]])
                            if low_key not in cache:
                                value = self._load_cached_fingerprint(store, *low_key)
                                if value is None:
                                    raise RuntimeError("Fingerprint cache missing for first file")
                                cache[low_key] = value
                            if high_key not in cache:
                                value = self._load_cached_fingerprint(store, *high_key)
                                if value is None:
                                    raise RuntimeError("Fingerprint cache missing for second file")
                                cache[high_key] = value
                            comparison = compare_audio_fingerprints(cache[low_key], cache[high_key])
                            store.save_comparison_result(
                                comparison_id=int(job["comparison_id"]),
                                file_id_low=low_key[0],
                                file_id_high=high_key[0],
                                file_revision_low=low_key[1],
                                file_revision_high=high_key[1],
                                fingerprint_version=FINGERPRINT_VERSION,
                                similarity_score=comparison.similarity_score,
                                coverage_low=comparison.coverage_a,
                                coverage_high=comparison.coverage_b,
                                matched_landmarks=comparison.matched_landmarks,
                                alignment_offset_seconds=comparison.alignment_offset_seconds,
                            )
                            summary["pairs_compared"] += 1
                        except Exception as exc:
                            store.fail_comparison_job(int(job["comparison_id"]), str(exc))
                            summary["pair_errors"] += 1
                            logger.exception("Fingerprint pair comparison failed for job %s", job["comparison_id"])
                        if len(cache) > 4:
                            cache.pop(next(iter(cache)))
                        self.progress.emit("comparison", index, int(summary["pairs_total"]))

            summary["cancelled"] = bool(summary["cancelled"] or self._cancelled.is_set())
            results = store.list_comparison_results(
                limit=2000,
                fingerprint_version=FINGERPRINT_VERSION,
                min_similarity_percent=float(
                    self.comparison_settings.get("min_similarity_percent", 0.0)
                ),
            )
            self.completed.emit(summary, results)
        except Exception as exc:
            logger.exception("Fingerprint analysis pipeline failed")
            self.failed.emit(str(exc))
            summary["cancelled"] = bool(self._cancelled.is_set())
            self.completed.emit(summary, [])


class FingerprintPreviewWorker(QThread):
    """Load the cached A/B fingerprints for one selected result row."""

    completed = Signal(dict)
    failed = Signal(int, str)

    def __init__(self, database_path: str | Path, result_record: dict, parent=None) -> None:
        super().__init__(parent)
        self.database_path = Path(database_path)
        self.result_record = dict(result_record)
        self._cancelled = Event()

    def cancel(self) -> None:
        self._cancelled.set()

    @staticmethod
    def _read_fingerprint(
        store: AudioIndexStore,
        file_id: int,
        file_revision: int,
        algorithm_version: str,
    ) -> AudioFingerprint:
        cached = store.load_fingerprint(
            file_id=file_id,
            file_revision=file_revision,
            algorithm_version=algorithm_version,
        )
        if cached is None:
            raise RuntimeError("The cached fingerprint for this file is unavailable.")
        return AudioFingerprint.from_bytes(
            cached["payload"],
            frame_count=cached["frame_count"],
            sample_rate=cached["sample_rate"],
            hop_size=cached["hop_size"],
            algorithm_version=algorithm_version,
        )

    def run(self) -> None:
        comparison_id = int(self.result_record.get("comparison_id", -1))
        try:
            store = AudioIndexStore(self.database_path)
            version = str(self.result_record.get("fingerprint_version") or FINGERPRINT_VERSION)
            fingerprint_a = self._read_fingerprint(
                store,
                int(self.result_record["file_id_low"]),
                int(self.result_record["file_revision_low"]),
                version,
            )
            if self._cancelled.is_set():
                return
            fingerprint_b = self._read_fingerprint(
                store,
                int(self.result_record["file_id_high"]),
                int(self.result_record["file_revision_high"]),
                version,
            )
            if self._cancelled.is_set():
                return
            self.completed.emit(
                {
                    "comparison_id": comparison_id,
                    "fingerprint_a": fingerprint_a,
                    "fingerprint_b": fingerprint_b,
                    "alignment_offset_seconds": float(
                        self.result_record.get("alignment_offset_seconds", 0.0)
                    ),
                    "name_a": str(self.result_record.get("name_low", "")),
                    "name_b": str(self.result_record.get("name_high", "")),
                }
            )
        except Exception as exc:
            if not self._cancelled.is_set():
                logger.exception("Could not load cached fingerprints for comparison %s", comparison_id)
                self.failed.emit(comparison_id, str(exc))



class ReviewExportWorker(QThread):
    """Export manually reviewed comparison rows without blocking the GUI."""

    exported = Signal(str, int)
    failed = Signal(str)

    def __init__(self, database_path: str | Path, output_path: str | Path, parent=None) -> None:
        super().__init__(parent)
        self.database_path = Path(database_path)
        self.output_path = Path(output_path)

    def run(self) -> None:
        try:
            store = AudioIndexStore(self.database_path)
            count = export_reviewed_comparisons(store, self.output_path)
            self.exported.emit(str(self.output_path), count)
        except Exception as exc:
            logger.exception("Could not export reviewed comparison labels")
            self.failed.emit(str(exc))
