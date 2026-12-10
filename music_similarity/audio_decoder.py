"""Streaming audio decoding primitives.

The decoder yields bounded mono float32 blocks and never collects a whole
track in memory. It deliberately does not choose or claim a duplicate-
detection fingerprint algorithm.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import av
import numpy as np


@dataclass(frozen=True)
class AudioBlock:
    """One contiguous mono audio block."""

    index: int
    start_seconds: float
    sample_rate: int
    samples: np.ndarray


def iter_audio_blocks(
    path: str | Path,
    *,
    sample_rate: int = 22_050,
    block_seconds: float = 10.0,
) -> Iterator[AudioBlock]:
    """Decode an audio file incrementally into bounded mono float32 blocks.

    PyAV/FFmpeg performs format decoding and resampling. A decoded frame may
    be smaller than the requested block; in that case smaller blocks are
    yielded rather than buffering unbounded data to fill an exact duration.
    """
    if sample_rate < 1:
        raise ValueError("sample_rate must be positive")
    if not np.isfinite(block_seconds) or block_seconds <= 0:
        raise ValueError("block_seconds must be a positive finite number")

    max_samples = max(1, int(round(sample_rate * block_seconds)))
    block_index = 0
    sample_offset = 0

    with av.open(str(path), mode="r") as container:
        audio_stream = next((s for s in container.streams if s.type == "audio"), None)
        if audio_stream is None:
            raise ValueError(f"No audio stream found: {path}")

        resampler = av.AudioResampler(
            format="fltp", layout="mono", rate=sample_rate
        )
        for decoded_frame in container.decode(audio_stream):
            for frame in (resampler.resample(decoded_frame) or []):
                data = np.asarray(frame.to_ndarray(), dtype=np.float32).reshape(-1)
                for offset in range(0, data.size, max_samples):
                    chunk = np.ascontiguousarray(data[offset:offset + max_samples])
                    if chunk.size == 0:
                        continue
                    yield AudioBlock(
                        index=block_index,
                        start_seconds=sample_offset / sample_rate,
                        sample_rate=sample_rate,
                        samples=chunk,
                    )
                    block_index += 1
                    sample_offset += int(chunk.size)

        # Flush delayed samples retained by the resampler.
        for frame in (resampler.resample(None) or []):
            data = np.asarray(frame.to_ndarray(), dtype=np.float32).reshape(-1)
            for offset in range(0, data.size, max_samples):
                chunk = np.ascontiguousarray(data[offset:offset + max_samples])
                if chunk.size == 0:
                    continue
                yield AudioBlock(
                    index=block_index,
                    start_seconds=sample_offset / sample_rate,
                    sample_rate=sample_rate,
                    samples=chunk,
                )
                block_index += 1
                sample_offset += int(chunk.size)
