"""Bounded in-process task queue with producer back-pressure."""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Deque, Generic, TypeVar

T = TypeVar("T")


class BoundedTaskQueue(Generic[T]):
    """A closeable bounded queue; put() blocks instead of growing without limit.

    close() stops new submissions but allows workers to drain queued tasks.
    close(discard_pending=True) explicitly drops queued (not in-flight) tasks.
    """

    def __init__(self, maxsize: int) -> None:
        maximum = int(maxsize)
        if maximum < 1:
            raise ValueError("maxsize must be at least one")
        self.maxsize = maximum
        self._items: Deque[T] = deque()
        self._condition = threading.Condition()
        self._closed = False
        self._unfinished_tasks = 0

    @property
    def closed(self) -> bool:
        with self._condition:
            return self._closed

    def qsize(self) -> int:
        with self._condition:
            return len(self._items)

    def put(
        self,
        item: T,
        *,
        timeout: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> bool:
        """Submit one item; return False when closed, cancelled, or timed out."""
        if item is None:
            raise ValueError("None is reserved as the end-of-queue result")
        if timeout is not None and timeout < 0:
            raise ValueError("timeout cannot be negative")
        deadline = None if timeout is None else time.monotonic() + timeout

        with self._condition:
            while len(self._items) >= self.maxsize:
                if self._closed or (cancel_event is not None and cancel_event.is_set()):
                    return False
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                wait_for = 0.1 if remaining is None else min(0.1, remaining)
                if cancel_event is None and remaining is None:
                    self._condition.wait()
                else:
                    self._condition.wait(wait_for)

            if self._closed or (cancel_event is not None and cancel_event.is_set()):
                return False
            self._items.append(item)
            self._unfinished_tasks += 1
            self._condition.notify_all()
            return True

    def get(
        self,
        *,
        timeout: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> T | None:
        """Fetch one item; return None when closed/empty, cancelled, or timed out."""
        if timeout is not None and timeout < 0:
            raise ValueError("timeout cannot be negative")
        deadline = None if timeout is None else time.monotonic() + timeout

        with self._condition:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    return None
                if self._items:
                    item = self._items.popleft()
                    self._condition.notify_all()
                    return item
                if self._closed:
                    return None
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return None
                wait_for = 0.1 if remaining is None else min(0.1, remaining)
                if cancel_event is None and remaining is None:
                    self._condition.wait()
                else:
                    self._condition.wait(wait_for)

    def task_done(self) -> None:
        with self._condition:
            if self._unfinished_tasks <= 0:
                raise ValueError("task_done() called too many times")
            self._unfinished_tasks -= 1
            if self._unfinished_tasks == 0:
                self._condition.notify_all()

    def join(self, timeout: float | None = None) -> bool:
        """Wait for all accepted tasks to be marked done."""
        if timeout is not None and timeout < 0:
            raise ValueError("timeout cannot be negative")
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._condition:
            while self._unfinished_tasks:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True

    def close(self, *, discard_pending: bool = False) -> None:
        """Stop submissions and wake waiters, optionally discarding queued tasks."""
        with self._condition:
            if self._closed:
                return
            self._closed = True
            if discard_pending:
                dropped = len(self._items)
                self._items.clear()
                self._unfinished_tasks -= dropped
                if self._unfinished_tasks == 0:
                    self._condition.notify_all()
            self._condition.notify_all()
