"""Background scheduling of duration-qualified audio comparison candidates."""
from __future__ import annotations

import logging
from pathlib import Path
from threading import Event
from typing import Any

from PySide6.QtCore import QThread, Signal

from .database import AudioIndexStore

logger = logging.getLogger(__name__)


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

    def cancel(self) -> None:
        self._cancelled.set()

    def run(self) -> None:
        try:
            store = AudioIndexStore(self.database_path)
            inserted, considered, cancelled = store.enqueue_duration_candidates(
                self.file_ids,
                self.duration_settings,
                cancel_event=self._cancelled,
                progress_callback=lambda processed, new: self.progress.emit(processed, new),
            )
            self.completed.emit(inserted, considered, cancelled)
        except Exception as exc:
            logger.exception("Could not create duration-qualified comparison candidates")
            self.failed.emit(str(exc))
            self.completed.emit(0, 0, True)
