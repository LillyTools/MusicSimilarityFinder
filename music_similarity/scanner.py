"""Background scanner for supported audio files."""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .i18n import tr

logger = logging.getLogger(__name__)


def read_audio_metadata(path: str) -> dict:
    """Read duration and stream properties only; never use tags for matching."""
    try:
        from mutagen import File as MutagenFile

        audio = MutagenFile(path, easy=False)
        info = getattr(audio, "info", None) if audio is not None else None
        if info is None:
            return {"duration_seconds": None, "sample_rate": None, "channels": None}
        length = getattr(info, "length", None)
        duration = float(length) if length is not None else None
        if duration is not None and (duration <= 0 or duration != duration):
            duration = None
        return {
            "duration_seconds": duration,
            "sample_rate": getattr(info, "sample_rate", None),
            "channels": getattr(info, "channels", None),
        }
    except Exception as exc:
        logger.debug("Could not read audio stream metadata for %s: %s", path, exc)
        return {"duration_seconds": None, "sample_rate": None, "channels": None}


AUDIO_EXTENSIONS = {
    ".mp3", ".flac", ".wav", ".wave", ".m4a", ".m4b", ".aac",
    ".ogg", ".oga", ".opus", ".wma", ".aiff", ".aif", ".ape",
    ".wv", ".mpc", ".au",
}


def _directory_identity(path: str, stat_result: os.stat_result) -> tuple:
    inode = getattr(stat_result, "st_ino", 0)
    device = getattr(stat_result, "st_dev", 0)
    if inode:
        return ("inode", device, inode)
    return ("path", os.path.normcase(os.path.realpath(path)))


def _file_identity(path: str, stat_result: os.stat_result) -> tuple:
    inode = getattr(stat_result, "st_ino", 0)
    device = getattr(stat_result, "st_dev", 0)
    if inode:
        return ("inode", device, inode)
    return ("path", os.path.normcase(os.path.realpath(path)))


class ScanWorker(QThread):
    files_batch = Signal(list)
    progress = Signal(str, int, int)
    scan_finished = Signal(int, int, int)
    scan_error = Signal(str)

    def __init__(
        self,
        roots: list[str],
        include_subfolders: bool = True,
        include_symlinks: bool = False,
        language: str = "en",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.roots = list(roots)
        self.include_subfolders = include_subfolders
        self.include_symlinks = include_symlinks
        self.language = language
        self._cancelled = threading.Event()
        self._pause_condition = threading.Condition()
        self._paused = False

    def cancel(self) -> None:
        self._cancelled.set()
        self.resume()

    def pause(self) -> None:
        with self._pause_condition:
            self._paused = True

    def resume(self) -> None:
        with self._pause_condition:
            self._paused = False
            self._pause_condition.notify_all()

    def _checkpoint(self) -> bool:
        with self._pause_condition:
            while self._paused and not self._cancelled.is_set():
                self._pause_condition.wait(timeout=0.25)
        return not self._cancelled.is_set()

    def run(self) -> None:
        discovered = 0
        errors = 0
        directories = 0
        batch: list[dict] = []
        seen_directories: set[tuple] = set()
        seen_files: set[tuple] = set()
        batch_size = 64

        try:
            for root in self.roots:
                if not self._checkpoint():
                    break
                root_path = os.path.abspath(os.path.expanduser(root))
                if not os.path.isdir(root_path):
                    errors += 1
                    self.scan_error.emit(tr("missing_search_folder", self.language, path=root))
                    continue
                if os.path.islink(root_path) and not self.include_symlinks:
                    errors += 1
                    self.scan_error.emit(tr("symlink_excluded", self.language, path=root))
                    continue

                stack = [root_path]
                while stack and self._checkpoint():
                    current = stack.pop()
                    try:
                        current_stat = os.stat(current, follow_symlinks=True)
                        identity = _directory_identity(current, current_stat)
                        if identity in seen_directories:
                            continue
                        seen_directories.add(identity)
                        directories += 1
                    except OSError as exc:
                        errors += 1
                        self.scan_error.emit(tr("folder_access_failed", self.language, path=current, error=exc))
                        continue

                    self.progress.emit(current, directories, discovered)
                    try:
                        with os.scandir(current) as iterator:
                            for entry in iterator:
                                if not self._checkpoint():
                                    break
                                try:
                                    is_link = entry.is_symlink()
                                    if is_link and not self.include_symlinks:
                                        continue

                                    if entry.is_dir(follow_symlinks=self.include_symlinks):
                                        if self.include_subfolders:
                                            stack.append(entry.path)
                                        continue

                                    if not entry.is_file(follow_symlinks=self.include_symlinks):
                                        continue
                                    extension = Path(entry.name).suffix.lower()
                                    if extension not in AUDIO_EXTENSIONS:
                                        continue

                                    stat_result = entry.stat(follow_symlinks=True)
                                    file_identity = _file_identity(entry.path, stat_result)
                                    if file_identity in seen_files:
                                        continue
                                    seen_files.add(file_identity)

                                    absolute_path = os.path.abspath(entry.path)
                                    audio_metadata = read_audio_metadata(absolute_path)
                                    batch.append({
                                        "name": entry.name,
                                        "path": absolute_path,
                                        "folder": os.path.dirname(absolute_path),
                                        "extension": extension,
                                        "size": int(stat_result.st_size),
                                        "mtime_ns": int(getattr(
                                            stat_result, "st_mtime_ns",
                                            int(stat_result.st_mtime * 1_000_000_000)
                                        )),
                                        **audio_metadata,
                                    })
                                    discovered += 1

                                    if len(batch) >= batch_size:
                                        self.files_batch.emit(batch)
                                        batch = []
                                        self.progress.emit(current, directories, discovered)
                                except OSError as exc:
                                    errors += 1
                                    self.scan_error.emit(tr("file_access_failed", self.language, path=entry.path, error=exc))
                    except OSError as exc:
                        errors += 1
                        self.scan_error.emit(tr("directory_read_failed", self.language, path=current, error=exc))

            if batch:
                self.files_batch.emit(batch)
        except Exception as exc:
            logger.exception("Unexpected error while scanning folders")
            errors += 1
            self.scan_error.emit(tr("unexpected_scan_error", self.language, error=exc))
        finally:
            self.scan_finished.emit(discovered, errors, directories)
