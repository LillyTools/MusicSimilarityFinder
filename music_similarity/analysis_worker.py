"""Background scheduling of duration-qualified audio comparison candidates."""
from __future__ import annotations

import logging
from pathlib import Path
from threading import Condition, Event, Thread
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
from .memory_budget import MemoryBudget
from .review_export import export_reviewed_comparisons

logger = logging.getLogger(__name__)


_DECODE_QUEUE_BLOCKS = 2


def _iter_bounded_audio_blocks(
    path: str | Path,
    *,
    sample_rate: int,
    block_seconds: float,
    memory_budget: MemoryBudget,
    cancel_event: Event,
    queue_size: int = _DECODE_QUEUE_BLOCKS,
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
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.database_path = Path(database_path)
        self.file_ids = list(file_ids)
        self.duration_settings = dict(duration_settings)
        self.memory_settings = dict(memory_settings)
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

            for index, record in enumerate(files, start=1):
                if not self._checkpoint():
                    summary["cancelled"] = True
                    break
                try:
                    blocks = _iter_bounded_audio_blocks(
                        record["path"],
                        sample_rate=DEFAULT_SAMPLE_RATE,
                        block_seconds=block_seconds,
                        memory_budget=budget,
                        cancel_event=self._cancelled,
                    )
                    fingerprint = extract_audio_fingerprint(
                        blocks,
                        sample_rate=DEFAULT_SAMPLE_RATE,
                        memory_budget=budget,
                        cancel_event=self._cancelled,
                    )
                    if self._cancelled.is_set():
                        summary["cancelled"] = True
                        break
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
                    summary["files_fingerprinted"] += 1
                except Exception as exc:
                    failed_files[int(record["file_id"])] = str(exc)
                    summary["file_errors"] += 1
                    logger.exception("Fingerprint extraction failed for %s", record["path"])
                self.progress.emit(
                    "fingerprint",
                    summary["files_reused"] + index,
                    summary["files_total"],
                )

            if not summary["cancelled"]:
                summary["pairs_total"] = store.count_pending_comparison_jobs(
                    self.file_ids,
                    candidate_version=candidate_version,
                )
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

                        comparison = compare_audio_fingerprints(
                            cache[low_key],
                            cache[high_key],
                        )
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
