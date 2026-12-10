"""Playback-duration filtering and memory-bounded candidate pair generation."""
from __future__ import annotations

from bisect import bisect_right
import math
from collections.abc import Iterable, Iterator, Mapping
from typing import Any


def duration_matches(
    duration_a: float | None,
    duration_b: float | None,
    settings: Mapping[str, Any],
) -> bool:
    """Return whether two durations pass enabled absolute/percentage limits."""
    if duration_a is None or duration_b is None:
        return False
    a = float(duration_a)
    b = float(duration_b)
    if not math.isfinite(a) or not math.isfinite(b) or a < 0 or b < 0:
        return False

    use_percent = bool(settings.get("use_percent", False))
    use_seconds = bool(settings.get("use_seconds", False))
    checks: list[bool] = []

    difference = abs(a - b)
    if use_percent:
        denominator = max(a, b)
        percent_difference = 0.0 if denominator == 0 else difference / denominator * 100.0
        checks.append(percent_difference <= max(0.0, float(settings.get("max_percent", 0.0))))
    if use_seconds:
        checks.append(difference <= max(0.0, float(settings.get("max_seconds", 0.0))))

    if not checks:
        return True
    if str(settings.get("combine", "AND")).upper() == "OR":
        return any(checks)
    return all(checks)


def _largest_allowed_duration(
    base: float,
    settings: Mapping[str, Any],
) -> float:
    """Calculate a safe upper duration bound for sorted candidate generation."""
    use_percent = bool(settings.get("use_percent", False))
    use_seconds = bool(settings.get("use_seconds", False))
    bounds: list[float] = []

    if use_percent:
        percent = float(settings.get("max_percent", 0.0))
        if not math.isfinite(percent):
            percent = 0.0
        percent = min(100.0, max(0.0, percent))
        if percent >= 100.0:
            percent_bound = float("inf")
        else:
            percent_bound = base / (1.0 - percent / 100.0) if base > 0 else 0.0
        bounds.append(percent_bound)

    if use_seconds:
        seconds = float(settings.get("max_seconds", 0.0))
        if not math.isfinite(seconds):
            seconds = 0.0
        bounds.append(base + min(3600.0, max(0.0, seconds)))

    if not bounds:
        return float("inf")
    if str(settings.get("combine", "AND")).upper() == "OR":
        return max(bounds)
    return min(bounds)


def generate_candidate_pairs(
    records: Iterable[Mapping[str, Any]],
    settings: Mapping[str, Any],
) -> Iterator[tuple[Mapping[str, Any], Mapping[str, Any]]]:
    """Yield each duration-qualified pair once without materializing all pairs.

    Records must contain duration_seconds. Optional file_id values make the
    output orientation deterministic; otherwise input position is used.
    """
    valid: list[tuple[float, int, Mapping[str, Any]]] = []
    for position, record in enumerate(records):
        duration = record.get("duration_seconds")
        if duration is None:
            continue
        value = float(duration)
        if not math.isfinite(value) or value < 0:
            continue
        stable_id = int(record.get("file_id", position))
        valid.append((value, stable_id, record))

    valid.sort(key=lambda item: (item[0], item[1]))
    durations = [item[0] for item in valid]

    for i, (duration_a, id_a, record_a) in enumerate(valid):
        upper_bound = _largest_allowed_duration(duration_a, settings)
        stop = bisect_right(durations, upper_bound, lo=i + 1)
        for j in range(i + 1, stop):
            duration_b, id_b, record_b = valid[j]
            if not duration_matches(duration_a, duration_b, settings):
                continue
            if id_a <= id_b:
                yield record_a, record_b
            else:
                yield record_b, record_a
