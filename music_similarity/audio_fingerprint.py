"""Experimental spectral-landmark fingerprint for same-recording screening.

This module deliberately returns overlap measurements, not a confirmed
same-recording classification. The algorithm must be evaluated on a labelled
positive/negative corpus before any automatic duplicate grouping is enabled.
"""
from __future__ import annotations

from array import array
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from threading import Event
from typing import Iterable

import numpy as np

from .memory_budget import MemoryBudget, MemoryReservation
from .compute_backend import CudaFftBackend, OpenClFftBackend

FINGERPRINT_VERSION = "spectral-landmark-exp1"
DEFAULT_SAMPLE_RATE = 22_050
DEFAULT_FFT_SIZE = 4096
DEFAULT_HOP_SIZE = 512
DEFAULT_MAX_FREQUENCY_HZ = 8_000
_DEFAULT_PEAKS_PER_FRAME = 5
_TARGET_FRAME_DELTAS = (2, 4, 7)
_MAX_ANCHOR_PEAKS = 4
_MAX_TARGET_PEAKS = 2
_MAX_FFT_BATCH_FRAMES = 32


@dataclass(frozen=True)
class AudioFingerprint:
    """Compact set of (landmark hash, start frame) pairs for one recording."""

    landmarks: np.ndarray
    frame_count: int
    sample_rate: int = DEFAULT_SAMPLE_RATE
    hop_size: int = DEFAULT_HOP_SIZE
    algorithm_version: str = FINGERPRINT_VERSION

    def __post_init__(self) -> None:
        values = np.asarray(self.landmarks, dtype=np.uint32)
        if values.size == 0:
            values = np.empty((0, 2), dtype=np.uint32)
        elif values.ndim != 2 or values.shape[1] != 2:
            raise ValueError("landmarks must have shape (count, 2)")
        if int(self.frame_count) < 0 or int(self.sample_rate) < 1 or int(self.hop_size) < 1:
            raise ValueError("Invalid fingerprint timing metadata")
        object.__setattr__(self, "landmarks", np.ascontiguousarray(values))
        object.__setattr__(self, "frame_count", int(self.frame_count))

    @property
    def landmark_count(self) -> int:
        return int(self.landmarks.shape[0])

    def to_bytes(self) -> bytes:
        """Return compact little-endian uint32 pairs for compressed DB storage."""
        return self.landmarks.astype("<u4", copy=False).tobytes(order="C")

    @classmethod
    def from_bytes(
        cls,
        payload: bytes,
        *,
        frame_count: int,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        hop_size: int = DEFAULT_HOP_SIZE,
        algorithm_version: str = FINGERPRINT_VERSION,
    ) -> "AudioFingerprint":
        if len(payload) % 8:
            raise ValueError("Invalid fingerprint payload size")
        values = np.frombuffer(payload, dtype="<u4").reshape((-1, 2)).copy()
        return cls(
            landmarks=values,
            frame_count=frame_count,
            sample_rate=sample_rate,
            hop_size=hop_size,
            algorithm_version=algorithm_version,
        )


@dataclass(frozen=True)
class FingerprintComparison:
    """Alignment and overlap measurements; these are not a match verdict."""

    similarity_score: float
    coverage_a: float
    coverage_b: float
    matched_landmarks: int
    alignment_offset_seconds: float


def _reserve(
    memory_budget: MemoryBudget | None,
    amount_bytes: int,
    cancel_event: Event | None,
) -> MemoryReservation | None:
    if memory_budget is None or amount_bytes <= 0:
        return None
    return memory_budget.reserve(amount_bytes, cancel_event=cancel_event)


def _frame_peaks(
    magnitudes: np.ndarray,
    *,
    min_bin: int,
    max_bin: int,
    peak_count: int,
) -> list[int]:
    if magnitudes.size <= min_bin + 2:
        return []
    upper = min(int(max_bin), int(magnitudes.size) - 1)
    if upper <= min_bin:
        return []

    local = (
        (magnitudes[1:upper] > magnitudes[:upper - 1])
        & (magnitudes[1:upper] >= magnitudes[2:upper + 1])
    )
    candidates = np.flatnonzero(local).astype(np.int32) + 1
    candidates = candidates[candidates >= min_bin]
    if candidates.size == 0:
        return []

    strengths = magnitudes[candidates]
    maximum = float(np.max(strengths))
    if not np.isfinite(maximum) or maximum < 1e-5:
        return []
    candidates = candidates[strengths >= maximum * 0.015]
    if candidates.size == 0:
        return []

    if candidates.size > peak_count:
        candidate_strengths = magnitudes[candidates]
        chosen = np.argpartition(candidate_strengths, -peak_count)[-peak_count:]
        candidates = candidates[chosen]
    candidates = candidates[np.argsort(magnitudes[candidates])[::-1]]
    return [int(value) for value in candidates]


def extract_audio_fingerprint(
    audio_blocks: Iterable,
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    fft_size: int = DEFAULT_FFT_SIZE,
    hop_size: int = DEFAULT_HOP_SIZE,
    max_frequency_hz: int = DEFAULT_MAX_FREQUENCY_HZ,
    memory_budget: MemoryBudget | None = None,
    cancel_event: Event | None = None,
    compute_device: str = "cpu",
    gpu_memory_mb: int = 0,
    fft_backend_instance: object | None = None,
) -> AudioFingerprint:
    """Extract landmarks incrementally from AudioBlock-like objects.

    The input iterator should yield mono float32 blocks at sample_rate. Block
    reservations are released as soon as each block has been consumed. Only a
    short FFT overlap, a bounded FFT batch, per-frame peak bins and the compact
    landmark output remain in memory; decoded PCM for the complete track is
    never accumulated.
    """
    if sample_rate < 1 or fft_size < 256 or hop_size < 1 or hop_size > fft_size:
        raise ValueError("Invalid sample rate or FFT configuration")
    if max_frequency_hz <= 0 or max_frequency_hz >= sample_rate // 2:
        raise ValueError("max_frequency_hz must be below the Nyquist frequency")

    window = np.hanning(fft_size).astype(np.float32)
    if fft_backend_instance is not None:
        fft_backend = fft_backend_instance
    elif str(compute_device).startswith("cuda"):
        fft_backend = CudaFftBackend(
            str(compute_device),
            max_memory_mb=int(gpu_memory_mb),
        )
    elif str(compute_device).startswith("opencl:"):
        fft_backend = OpenClFftBackend(
            str(compute_device),
            max_memory_mb=int(gpu_memory_mb),
        )
    else:
        fft_backend = None
    min_bin = max(2, int(round(35.0 * fft_size / sample_rate)))
    max_bin = min(fft_size // 2 - 1, int(max_frequency_hz * fft_size / sample_rate))

    # Landmark generation needs only the previous seven frames. Retain a
    # small rolling window rather than every frame's peaks for a long track.
    peak_history: deque[tuple[int, list[int]]] = deque(
        maxlen=max(_TARGET_FRAME_DELTAS) + 1
    )
    hashes = array("I")
    positions = array("I")
    frame_count = 0
    tail = np.empty(0, dtype=np.float32)

    def append_frame_peaks(current_peaks: list[int]) -> None:
        nonlocal frame_count
        current_index = frame_count
        for delta in _TARGET_FRAME_DELTAS:
            anchor_index = current_index - delta
            if anchor_index < 0:
                continue
            anchor_peaks = next(
                (
                    peaks for index, peaks in reversed(peak_history)
                    if index == anchor_index
                ),
                [],
            )
            if not anchor_peaks or not current_peaks:
                continue
            for anchor_bin in anchor_peaks[:_MAX_ANCHOR_PEAKS]:
                anchor_group = min(1023, anchor_bin // 2)
                for target_bin in current_peaks[:_MAX_TARGET_PEAKS]:
                    target_group = min(1023, target_bin // 2)
                    # 10 bits per frequency group and 8 bits for frame delta.
                    landmark_hash = (anchor_group << 18) | (target_group << 8) | delta
                    hashes.append(landmark_hash)
                    positions.append(anchor_index)
        peak_history.append((current_index, current_peaks))
        frame_count += 1

    for block in audio_blocks:
        if cancel_event is not None and cancel_event.is_set():
            break
        block_reservation = getattr(block, "reservation", None)
        scratch_reservation = None
        try:
            block_rate = int(getattr(block, "sample_rate", sample_rate))
            if block_rate != sample_rate:
                raise ValueError(
                    f"Expected {sample_rate} Hz mono blocks, received {block_rate} Hz"
                )
            samples = np.asarray(block.samples, dtype=np.float32).reshape(-1)
            if samples.size == 0:
                continue
            # Keep decoder-owned buffers unchanged and sanitize damaged samples.
            samples = np.nan_to_num(samples, copy=True, nan=0.0, posinf=0.0, neginf=0.0)
            combined_bytes = (tail.size + samples.size) * np.dtype(np.float32).itemsize
            scratch_reservation = _reserve(memory_budget, combined_bytes, cancel_event)
            if memory_budget is not None and combined_bytes and scratch_reservation is None:
                break
            combined = np.concatenate((tail, samples)) if tail.size else samples
            if combined.size < fft_size:
                tail = np.array(combined, dtype=np.float32, copy=True)
                continue

            frame_total = 1 + (combined.size - fft_size) // hop_size
            windows = np.lib.stride_tricks.sliding_window_view(combined, fft_size)[::hop_size]
            for start in range(0, frame_total, _MAX_FFT_BATCH_FRAMES):
                if cancel_event is not None and cancel_event.is_set():
                    break
                stop = min(frame_total, start + _MAX_FFT_BATCH_FRAMES)
                frame_batch_count = stop - start
                workspace_bytes = frame_batch_count * (
                    fft_size * 4 + (fft_size // 2 + 1) * 24
                )
                workspace_reservation = _reserve(
                    memory_budget, workspace_bytes, cancel_event
                )
                if memory_budget is not None and workspace_bytes and workspace_reservation is None:
                    break
                try:
                    frame_batch = np.asarray(windows[start:stop], dtype=np.float32)
                    if fft_backend is None:
                        windowed = frame_batch * window
                        spectra = np.abs(np.fft.rfft(windowed, axis=1)).astype(np.float32)
                    else:
                        spectra = fft_backend.magnitudes(frame_batch, window)
                    for row in spectra:
                        append_frame_peaks(
                            _frame_peaks(
                                row,
                                min_bin=min_bin,
                                max_bin=max_bin,
                                peak_count=_DEFAULT_PEAKS_PER_FRAME,
                            )
                        )
                finally:
                    if workspace_reservation is not None:
                        workspace_reservation.release()

            consumed_samples = frame_total * hop_size
            tail = np.array(combined[consumed_samples:], dtype=np.float32, copy=True)
            if cancel_event is not None and cancel_event.is_set():
                break
        finally:
            if scratch_reservation is not None:
                scratch_reservation.release()
            if block_reservation is not None:
                block_reservation.release()
            elif hasattr(block, "release"):
                block.release()

    if hashes:
        hash_values = np.frombuffer(hashes.tobytes(), dtype="<u4")
        frame_values = np.frombuffer(positions.tobytes(), dtype="<u4")
        landmarks = np.column_stack((hash_values, frame_values)).astype(np.uint32, copy=False)
        order = np.lexsort((landmarks[:, 1], landmarks[:, 0]))
        landmarks = np.unique(landmarks[order], axis=0)
    else:
        landmarks = np.empty((0, 2), dtype=np.uint32)

    return AudioFingerprint(
        landmarks=landmarks,
        frame_count=frame_count,
        sample_rate=sample_rate,
        hop_size=hop_size,
        algorithm_version=FINGERPRINT_VERSION,
    )


def _sample_positions(values: list[int], maximum: int = 24) -> list[int]:
    if len(values) <= maximum:
        return values
    indices = np.linspace(0, len(values) - 1, maximum, dtype=np.int64)
    return [values[int(index)] for index in indices]


def compare_audio_fingerprints(
    fingerprint_a: AudioFingerprint,
    fingerprint_b: AudioFingerprint,
    *,
    offset_bucket_frames: int = 2,
    tolerance_frames: int = 2,
) -> FingerprintComparison:
    """Compare landmark alignment and bidirectional feature coverage.

    Similarity is a screening score only. It must not be interpreted as an
    automatic duplicate decision until validated against labelled recordings.
    """
    if (
        fingerprint_a.sample_rate != fingerprint_b.sample_rate
        or fingerprint_a.hop_size != fingerprint_b.hop_size
        or fingerprint_a.algorithm_version != fingerprint_b.algorithm_version
    ):
        raise ValueError("Fingerprints must use the same timing and algorithm version")
    if offset_bucket_frames < 1 or tolerance_frames < 0:
        raise ValueError("Invalid alignment tolerance")

    empty = FingerprintComparison(0.0, 0.0, 0.0, 0, 0.0)
    landmarks_a = fingerprint_a.landmarks
    landmarks_b = fingerprint_b.landmarks
    if landmarks_a.size == 0 or landmarks_b.size == 0:
        return empty

    by_hash_a: dict[int, list[int]] = defaultdict(list)
    by_hash_b: dict[int, list[int]] = defaultdict(list)
    for landmark_hash, frame_index in landmarks_a:
        by_hash_a[int(landmark_hash)].append(int(frame_index))
    for landmark_hash, frame_index in landmarks_b:
        by_hash_b[int(landmark_hash)].append(int(frame_index))

    common_hashes = by_hash_a.keys() & by_hash_b.keys()
    if not common_hashes:
        return empty

    offset_votes: Counter[int] = Counter()
    for landmark_hash in common_hashes:
        positions_a = by_hash_a[landmark_hash]
        positions_b = by_hash_b[landmark_hash]
        # Highly repetitive hashes create quadratic false votes; omit them
        # from offset estimation but keep them in the subsequent coverage pass.
        if len(positions_a) > 96 or len(positions_b) > 96:
            continue
        sample_a = _sample_positions(positions_a)
        sample_b = _sample_positions(positions_b)
        for position_a in sample_a:
            for position_b in sample_b:
                bucket = int(round(
                    (position_b - position_a) / offset_bucket_frames
                ))
                offset_votes[bucket] += 1

    if not offset_votes:
        return empty
    best_votes = max(offset_votes.values())
    best_buckets = [bucket for bucket, votes in offset_votes.items() if votes == best_votes]
    best_bucket = min(best_buckets, key=lambda value: abs(value))
    offset_frames = best_bucket * offset_bucket_frames

    matched_a: set[tuple[int, int]] = set()
    matched_b: set[tuple[int, int]] = set()
    for landmark_hash in common_hashes:
        positions_a = by_hash_a[landmark_hash]
        positions_b = by_hash_b[landmark_hash]
        for position_a in positions_a:
            lower = position_a + offset_frames - tolerance_frames
            upper = position_a + offset_frames + tolerance_frames
            start = bisect_left(positions_b, lower)
            stop = bisect_right(positions_b, upper)
            if start < stop:
                matched_a.add((landmark_hash, position_a))
                for position_b in positions_b[start:stop]:
                    matched_b.add((landmark_hash, position_b))

    coverage_a = len(matched_a) / max(1, fingerprint_a.landmark_count)
    coverage_b = len(matched_b) / max(1, fingerprint_b.landmark_count)
    coverage_a = min(1.0, coverage_a)
    coverage_b = min(1.0, coverage_b)
    score = (
        2.0 * coverage_a * coverage_b / (coverage_a + coverage_b)
        if coverage_a + coverage_b > 0 else 0.0
    )
    return FingerprintComparison(
        similarity_score=float(min(1.0, max(0.0, score))),
        coverage_a=float(coverage_a),
        coverage_b=float(coverage_b),
        matched_landmarks=min(len(matched_a), len(matched_b)),
        alignment_offset_seconds=(
            offset_frames * fingerprint_a.hop_size / fingerprint_a.sample_rate
        ),
    )
