"""Thread-safe RAM admission control for analysis workers."""
from __future__ import annotations

import ctypes
import math
import os
import threading
import time
from pathlib import Path
from typing import Any

_MIB = 1024 * 1024
_GIB = 1024 * _MIB


class MemoryBudgetExceeded(MemoryError):
    """Raised when one reservation can never fit within the configured limit."""


def detect_available_memory_bytes() -> int:
    """Return currently available physical RAM using the platform API."""
    if os.name == "nt":
        class MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatusEx()
        status.dwLength = ctypes.sizeof(MemoryStatusEx)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            raise OSError("GlobalMemoryStatusEx failed")
        return int(status.ullAvailPhys)

    try:
        pages = int(os.sysconf("SC_AVPHYS_PAGES"))
        page_size = int(os.sysconf("SC_PAGE_SIZE"))
        available = pages * page_size
        if pages >= 0 and page_size > 0 and available > 0:
            return available
    except (AttributeError, OSError, ValueError):
        pass
    raise OSError("The operating system did not expose available physical RAM")


def calculate_auto_budget_bytes(
    available_bytes: int,
    *,
    reserve_bytes: int = 512 * _MIB,
    fraction: float = 0.5,
    maximum_bytes: int = 8 * _GIB,
) -> int:
    """Choose a conservative pipeline budget while leaving RAM for the OS/apps."""
    available = int(available_bytes)
    reserve = int(reserve_bytes)
    maximum = int(maximum_bytes)
    fraction = float(fraction)
    if available <= 0 or reserve < 0 or maximum <= 0:
        raise ValueError("Memory values must be positive (reserve may be zero)")
    if not math.isfinite(fraction) or not 0 < fraction <= 1:
        raise ValueError("fraction must be finite and between 0 and 1")

    # On low-memory machines, reserve at most half of what is currently free.
    effective_reserve = min(reserve, available // 2)
    usable_after_reserve = max(1, available - effective_reserve)
    return max(1, min(int(available * fraction), usable_after_reserve, maximum))


def resolve_memory_budget_bytes(
    mode: str = "auto",
    manual_mb: int | float = 4096,
    *,
    available_bytes: int | None = None,
) -> int:
    """Resolve the saved memory setting into one pipeline-wide byte limit."""
    selected = str(mode).lower()
    if selected == "manual":
        amount = float(manual_mb)
        if not math.isfinite(amount) or amount <= 0:
            raise ValueError("manual_mb must be positive and finite")
        return max(1, int(amount * _MIB))
    if selected != "auto":
        raise ValueError("mode must be 'auto' or 'manual'")
    available = detect_available_memory_bytes() if available_bytes is None else int(available_bytes)
    return calculate_auto_budget_bytes(available)


class MemoryReservation:
    """An idempotent lease on part of a MemoryBudget."""

    def __init__(self, budget: "MemoryBudget", amount_bytes: int) -> None:
        self._budget = budget
        self.amount_bytes = int(amount_bytes)
        self._released = False
        self._lock = threading.Lock()

    @property
    def released(self) -> bool:
        with self._lock:
            return self._released

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        self._budget._release(self.amount_bytes)

    def __enter__(self) -> "MemoryReservation":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.release()


class MemoryBudget:
    """Coordinate concurrent workers against one shared RAM budget."""

    def __init__(self, limit_bytes: int) -> None:
        limit = int(limit_bytes)
        if limit < 1:
            raise ValueError("limit_bytes must be at least one byte")
        self.limit_bytes = limit
        self._reserved_bytes = 0
        self._condition = threading.Condition()

    @classmethod
    def from_settings(
        cls,
        settings: dict[str, Any],
        *,
        available_bytes: int | None = None,
    ) -> "MemoryBudget":
        memory_settings = settings.get("memory", settings)
        limit = resolve_memory_budget_bytes(
            str(memory_settings.get("mode", "auto")),
            memory_settings.get("max_ram_mb", 4096),
            available_bytes=available_bytes,
        )
        return cls(limit)

    @property
    def reserved_bytes(self) -> int:
        with self._condition:
            return self._reserved_bytes

    @property
    def available_bytes(self) -> int:
        with self._condition:
            return self.limit_bytes - self._reserved_bytes

    def reserve(
        self,
        amount_bytes: int,
        *,
        timeout: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> MemoryReservation | None:
        """Wait for RAM capacity, or return None on timeout/cancellation."""
        amount = int(amount_bytes)
        if amount < 1:
            raise ValueError("amount_bytes must be at least one byte")
        if amount > self.limit_bytes:
            raise MemoryBudgetExceeded(
                f"Reservation of {amount} bytes exceeds the {self.limit_bytes}-byte budget"
            )
        if timeout is not None and timeout < 0:
            raise ValueError("timeout cannot be negative")

        deadline = None if timeout is None else time.monotonic() + timeout
        with self._condition:
            while self._reserved_bytes + amount > self.limit_bytes:
                if cancel_event is not None and cancel_event.is_set():
                    return None
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return None
                wait_for = 0.1 if remaining is None else min(0.1, remaining)
                if cancel_event is None and remaining is None:
                    self._condition.wait()
                else:
                    self._condition.wait(wait_for)

            if cancel_event is not None and cancel_event.is_set():
                return None
            self._reserved_bytes += amount
            return MemoryReservation(self, amount)

    def try_reserve(self, amount_bytes: int) -> MemoryReservation | None:
        """Attempt a non-blocking reservation."""
        return self.reserve(amount_bytes, timeout=0)

    def _release(self, amount_bytes: int) -> None:
        with self._condition:
            if amount_bytes > self._reserved_bytes:
                raise RuntimeError("Memory reservation accounting underflow")
            self._reserved_bytes -= amount_bytes
            self._condition.notify_all()
