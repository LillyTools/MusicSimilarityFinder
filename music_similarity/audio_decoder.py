"""Streaming audio decoding primitives.

The decoder yields bounded mono float32 blocks. Optional RAM reservations
account for decoded frames and returned blocks while a consumer is using them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import logging
from pathlib import Path
from threading import Event
from typing import Iterator

import numpy as np

from .memory_budget import MemoryBudget, MemoryReservation

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AudioBlock:
    """One contiguous mono audio block.

    Call release() or use a with statement when memory_budget was supplied.
    The reservation must remain held for as long as the consumer uses samples.
    """

    index: int
    start_seconds: float
    sample_rate: int
    samples: np.ndarray
    reservation: MemoryReservation | None = field(default=None, repr=False, compare=False)

    def release(self) -> None:
        if self.reservation is not None:
            self.reservation.release()

    def __enter__(self) -> "AudioBlock":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.release()


def iter_audio_blocks(
    path: str | Path,
    *,
    sample_rate: int = 22_050,
    block_seconds: float = 10.0,
    memory_budget: MemoryBudget | None = None,
    cancel_event: Event | None = None,
) -> Iterator[AudioBlock]:
    """Decode an audio file incrementally into bounded mono float32 blocks.

    PyAV/FFmpeg performs format decoding and resampling. A decoded frame may
    be smaller than the requested block; smaller blocks are yielded rather
    than buffering unbounded data to fill an exact duration.

    When memory_budget is provided, the decoded NumPy frame is reserved while
    it is being split and each returned block owns an additional reservation.
    Consumers must release each block after processing it. Cancellation while
    waiting for RAM ends iteration cleanly. Native decoder-internal memory is
    not included in this Python-side accounting.
    """
    if sample_rate < 1:
        raise ValueError("sample_rate must be positive")
    if not np.isfinite(block_seconds) or block_seconds <= 0:
        raise ValueError("block_seconds must be a positive finite number")

    try:
        import av
    except ImportError as exc:
        raise RuntimeError(
            "PyAV is not installed in this environment. Run update.bat "
            "from the project folder, then restart Music Similarity Finder."
        ) from exc

    max_samples = max(1, int(round(sample_rate * block_seconds)))
    block_index = 0
    sample_offset = 0

    def convert_frame(frame) -> Iterator[AudioBlock]:
        nonlocal block_index, sample_offset
        frame_samples = max(0, int(getattr(frame, "samples", 0) or 0))
        layout = getattr(frame, "layout", None)
        channel_count = max(1, int(getattr(layout, "nb_channels", 1) or 1))
        frame_reservation = None
        estimated_frame_bytes = frame_samples * channel_count * np.dtype(np.float32).itemsize
        if memory_budget is not None and estimated_frame_bytes:
            frame_reservation = memory_budget.reserve(
                estimated_frame_bytes, cancel_event=cancel_event
            )
            if frame_reservation is None:
                return

        try:
            data = np.asarray(frame.to_ndarray(), dtype=np.float32).reshape(-1)
            for offset in range(0, data.size, max_samples):
                if cancel_event is not None and cancel_event.is_set():
                    return
                view = data[offset:offset + max_samples]
                if view.size == 0:
                    continue

                block_reservation = None
                if memory_budget is not None:
                    block_reservation = memory_budget.reserve(
                        int(view.size) * np.dtype(np.float32).itemsize,
                        cancel_event=cancel_event,
                    )
                    if block_reservation is None:
                        return

                try:
                    chunk = np.array(view, dtype=np.float32, copy=True, order="C")
                except Exception:
                    if block_reservation is not None:
                        block_reservation.release()
                    raise

                block = AudioBlock(
                    index=block_index,
                    start_seconds=sample_offset / sample_rate,
                    sample_rate=sample_rate,
                    samples=chunk,
                    reservation=block_reservation,
                )
                block_index += 1
                sample_offset += int(chunk.size)
                yield block
        finally:
            if frame_reservation is not None:
                frame_reservation.release()

    with av.open(str(path), mode="r") as container:
        audio_stream = next((stream for stream in container.streams if stream.type == "audio"), None)
        if audio_stream is None:
            raise ValueError("No audio stream found: " + str(path))

        resampler = av.AudioResampler(
            format="fltp", layout="mono", rate=sample_rate
        )
        invalid_packets = 0
        decoded_frame_count = 0
        # Decode packets individually so one damaged MP3/AAC packet does not
        # abort the entire file. Subsequent packets may still be recoverable.
        for packet in container.demux(audio_stream):
            if cancel_event is not None and cancel_event.is_set():
                return
            try:
                decoded_frames = packet.decode()
            except av.error.InvalidDataError as exc:
                invalid_packets += 1
                logger.warning(
                    "Skipping invalid audio packet %d in %s: %s",
                    invalid_packets,
                    path,
                    exc,
                )
                continue

            for decoded_frame in decoded_frames:
                decoded_frame_count += 1
                for resampled_frame in (resampler.resample(decoded_frame) or []):
                    yield from convert_frame(resampled_frame)

        # Flush delayed samples retained by the resampler.
        for resampled_frame in (resampler.resample(None) or []):
            yield from convert_frame(resampled_frame)

        if invalid_packets:
            logger.warning(
                "Audio decoding completed with %d skipped invalid packet(s): %s",
                invalid_packets,
                path,
            )
            if decoded_frame_count == 0:
                raise RuntimeError(
                    f"No audio frames could be decoded; {invalid_packets} invalid packet(s): {path}"
                )
