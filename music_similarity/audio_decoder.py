"""Streaming audio decoding primitives.

The decoder yields bounded mono float32 blocks. Optional RAM reservations
account for decoded frames and returned blocks while a consumer is using them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import logging
from pathlib import Path
from threading import Event
from time import perf_counter
from typing import Iterator

import numpy as np

from .memory_budget import MemoryBudget, MemoryReservation

logger = logging.getLogger(__name__)


def _add_metric(metrics: dict[str, float | int] | None, key: str, value: float | int) -> None:
    if metrics is not None:
        metrics[key] = metrics.get(key, 0) + value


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
    metrics: dict[str, float | int] | None = None,
) -> Iterator[AudioBlock]:
    """Decode an audio file incrementally into bounded mono float32 blocks.

    PyAV/FFmpeg performs format decoding and resampling. Small codec frames are
    accumulated into bounded blocks up to block_seconds, reducing downstream
    FFT batch fragmentation. The final block may be shorter.

    When memory_budget is provided, both the decoded NumPy frame and the
    assembled output block are reserved. Each returned block owns its output
    reservation, which consumers must release after processing it.
    Cancellation while waiting for RAM ends iteration cleanly. Native
    decoder-internal memory is not included in this Python-side accounting.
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

    if metrics is not None:
        for key in (
            "decoder_demux_seconds",
            "decoder_packet_decode_seconds",
            "decoder_resample_seconds",
            "decoder_buffer_seconds",
            "decoder_packets",
            "decoder_frames",
            "decoder_samples",
            "decoder_blocks",
            "decoder_invalid_packets",
        ):
            metrics.setdefault(key, 0)

    max_samples = max(1, int(round(sample_rate * block_seconds)))
    block_bytes = max_samples * np.dtype(np.float32).itemsize
    block_index = 0
    sample_offset = 0
    pending: np.ndarray | None = None
    pending_size = 0
    pending_reservation: MemoryReservation | None = None

    def ensure_pending_buffer() -> bool:
        nonlocal pending, pending_reservation
        if pending is not None:
            return True
        reservation = None
        if memory_budget is not None:
            reservation = memory_budget.reserve(
                block_bytes, cancel_event=cancel_event
            )
            if reservation is None:
                return False
        try:
            pending = np.empty(max_samples, dtype=np.float32)
        except Exception:
            if reservation is not None:
                reservation.release()
            raise
        pending_reservation = reservation
        return True

    def take_pending_block() -> AudioBlock | None:
        nonlocal block_index, sample_offset
        nonlocal pending, pending_size, pending_reservation
        if pending is None or pending_size <= 0:
            return None
        size = pending_size
        block = AudioBlock(
            index=block_index,
            start_seconds=sample_offset / sample_rate,
            sample_rate=sample_rate,
            samples=pending[:size],
            reservation=pending_reservation,
        )
        block_index += 1
        sample_offset += size
        _add_metric(metrics, "decoder_blocks", 1)
        # Transfer ownership of the buffer and its reservation to the consumer.
        pending = None
        pending_size = 0
        pending_reservation = None
        return block

    def convert_frame(frame) -> Iterator[AudioBlock]:
        nonlocal pending_size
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
            buffer_started = perf_counter()
            data = np.asarray(frame.to_ndarray(), dtype=np.float32).reshape(-1)
            _add_metric(metrics, "decoder_buffer_seconds", perf_counter() - buffer_started)
            _add_metric(metrics, "decoder_samples", int(data.size))
            offset = 0
            while offset < data.size:
                if cancel_event is not None and cancel_event.is_set():
                    return
                buffer_started = perf_counter()
                if not ensure_pending_buffer():
                    _add_metric(metrics, "decoder_buffer_seconds", perf_counter() - buffer_started)
                    return

                count = min(max_samples - pending_size, data.size - offset)
                if count <= 0:
                    break
                pending[pending_size:pending_size + count] = data[offset:offset + count]
                pending_size += count
                offset += count
                _add_metric(metrics, "decoder_buffer_seconds", perf_counter() - buffer_started)

                if pending_size >= max_samples:
                    block = take_pending_block()
                    if block is not None:
                        yield block
        finally:
            if frame_reservation is not None:
                frame_reservation.release()

    try:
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
            packet_iterator = iter(container.demux(audio_stream))
            while True:
                demux_started = perf_counter()
                try:
                    packet = next(packet_iterator)
                except StopIteration:
                    _add_metric(metrics, "decoder_demux_seconds", perf_counter() - demux_started)
                    break
                _add_metric(metrics, "decoder_demux_seconds", perf_counter() - demux_started)
                if cancel_event is not None and cancel_event.is_set():
                    return
                decode_started = perf_counter()
                try:
                    decoded_frames = packet.decode()
                except av.error.InvalidDataError as exc:
                    _add_metric(metrics, "decoder_packet_decode_seconds", perf_counter() - decode_started)
                    _add_metric(metrics, "decoder_packets", 1)
                    _add_metric(metrics, "decoder_invalid_packets", 1)
                    invalid_packets += 1
                    logger.warning(
                        "Skipping invalid audio packet %d in %s: %s",
                        invalid_packets,
                        path,
                        exc,
                    )
                    continue

                _add_metric(metrics, "decoder_packet_decode_seconds", perf_counter() - decode_started)
                _add_metric(metrics, "decoder_packets", 1)
                _add_metric(metrics, "decoder_frames", len(decoded_frames))
                for decoded_frame in decoded_frames:
                    decoded_frame_count += 1
                    resample_started = perf_counter()
                    resampled_frames = resampler.resample(decoded_frame) or []
                    _add_metric(metrics, "decoder_resample_seconds", perf_counter() - resample_started)
                    for resampled_frame in resampled_frames:
                        yield from convert_frame(resampled_frame)

            # Flush delayed samples retained by the resampler.
            resample_started = perf_counter()
            delayed_frames = resampler.resample(None) or []
            _add_metric(metrics, "decoder_resample_seconds", perf_counter() - resample_started)
            for resampled_frame in delayed_frames:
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

            if cancel_event is None or not cancel_event.is_set():
                final_block = take_pending_block()
                if final_block is not None:
                    yield final_block
    finally:
        # A partial block that was not transferred to the consumer is ours.
        if pending_reservation is not None:
            pending_reservation.release()
