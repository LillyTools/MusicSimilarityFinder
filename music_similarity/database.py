"""Persistent audio file catalog and deduplicated comparison candidate queue."""
from __future__ import annotations

import json
import math
import os
import sqlite3
from pathlib import Path
from threading import Event
from typing import Any, Callable, Mapping, Sequence

from .duration_filter import generate_candidate_pairs


class AudioIndexStore:
    """SQLite catalog with stable file IDs and canonical comparison-pair keys."""

    def __init__(self, database_path: str | os.PathLike[str]) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @staticmethod
    def canonical_path(path: str | os.PathLike[str]) -> str:
        absolute = os.path.abspath(os.path.expanduser(os.fspath(path)))
        return os.path.normcase(os.path.normpath(os.path.realpath(absolute)))

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.database_path), timeout=20.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 20000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            with connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS audio_files (
                        file_id INTEGER PRIMARY KEY,
                        canonical_path TEXT NOT NULL UNIQUE,
                        path TEXT NOT NULL,
                        name TEXT NOT NULL,
                        folder TEXT NOT NULL,
                        extension TEXT NOT NULL,
                        size_bytes INTEGER NOT NULL DEFAULT 0 CHECK(size_bytes >= 0),
                        mtime_ns INTEGER NOT NULL DEFAULT 0,
                        duration_seconds REAL,
                        sample_rate INTEGER,
                        channels INTEGER,
                        file_revision INTEGER NOT NULL DEFAULT 1 CHECK(file_revision > 0),
                        first_indexed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        last_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                columns = {
                    str(row["name"])
                    for row in connection.execute("PRAGMA table_info(audio_files)")
                }
                if "file_revision" not in columns:
                    connection.execute(
                        "ALTER TABLE audio_files ADD COLUMN file_revision INTEGER NOT NULL DEFAULT 1"
                    )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_audio_files_duration "
                    "ON audio_files(duration_seconds)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_audio_files_folder "
                    "ON audio_files(folder)"
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS comparison_jobs (
                        comparison_id INTEGER PRIMARY KEY,
                        file_id_low INTEGER NOT NULL REFERENCES audio_files(file_id) ON DELETE CASCADE,
                        file_id_high INTEGER NOT NULL REFERENCES audio_files(file_id) ON DELETE CASCADE,
                        file_revision_low INTEGER NOT NULL,
                        file_revision_high INTEGER NOT NULL,
                        algorithm_version TEXT NOT NULL,
                        state TEXT NOT NULL DEFAULT 'pending'
                            CHECK(state IN ('pending', 'running', 'completed', 'failed', 'cancelled')),
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        CHECK(file_id_low < file_id_high),
                        CHECK(file_revision_low > 0 AND file_revision_high > 0),
                        UNIQUE(
                            file_id_low, file_id_high,
                            file_revision_low, file_revision_high,
                            algorithm_version
                        )
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_comparison_jobs_state "
                    "ON comparison_jobs(state, created_at)"
                )
                connection.execute("PRAGMA user_version = 2")
        finally:
            connection.close()

    @staticmethod
    def _optional_int(value: Any) -> int | None:
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError, OverflowError):
            return None

    @staticmethod
    def _optional_duration(value: Any) -> float | None:
        if value is None:
            return None
        try:
            duration = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return duration if math.isfinite(duration) and duration >= 0 else None

    def upsert_audio_files(
        self, rows: Sequence[Mapping[str, Any]]
    ) -> list[dict[str, Any]]:
        """Persist a scan batch and return rows enriched with stable file IDs."""
        if not rows:
            return []
        connection = self._connect()
        indexed: list[dict[str, Any]] = []
        try:
            with connection:
                for source in rows:
                    row = dict(source)
                    path = os.path.abspath(os.path.expanduser(os.fspath(row["path"])))
                    canonical = self.canonical_path(path)
                    name = str(row.get("name") or os.path.basename(path))
                    folder = os.path.dirname(path)
                    extension = str(row.get("extension") or Path(path).suffix.lower())
                    try:
                        size_bytes = max(0, int(row.get("size", 0) or 0))
                    except (TypeError, ValueError, OverflowError):
                        size_bytes = 0
                    try:
                        mtime_ns = int(row.get("mtime_ns", 0) or 0)
                    except (TypeError, ValueError, OverflowError):
                        mtime_ns = 0
                    duration = self._optional_duration(row.get("duration_seconds"))
                    sample_rate = self._optional_int(row.get("sample_rate"))
                    channels = self._optional_int(row.get("channels"))

                    previous = connection.execute(
                        "SELECT file_id, file_revision FROM audio_files WHERE canonical_path = ?",
                        (canonical,),
                    ).fetchone()
                    connection.execute(
                        """
                        INSERT INTO audio_files (
                            canonical_path, path, name, folder, extension,
                            size_bytes, mtime_ns, duration_seconds, sample_rate, channels
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(canonical_path) DO UPDATE SET
                            file_revision = audio_files.file_revision + CASE WHEN
                                audio_files.size_bytes != excluded.size_bytes
                                OR audio_files.mtime_ns != excluded.mtime_ns
                                OR COALESCE(audio_files.duration_seconds, -1.0)
                                    != COALESCE(excluded.duration_seconds, -1.0)
                                OR COALESCE(audio_files.sample_rate, -1)
                                    != COALESCE(excluded.sample_rate, -1)
                                OR COALESCE(audio_files.channels, -1)
                                    != COALESCE(excluded.channels, -1)
                            THEN 1 ELSE 0 END,
                            path = excluded.path,
                            name = excluded.name,
                            folder = excluded.folder,
                            extension = excluded.extension,
                            size_bytes = excluded.size_bytes,
                            mtime_ns = excluded.mtime_ns,
                            duration_seconds = excluded.duration_seconds,
                            sample_rate = excluded.sample_rate,
                            channels = excluded.channels,
                            last_seen_at = CURRENT_TIMESTAMP
                        """,
                        (
                            canonical, path, name, folder, extension,
                            size_bytes, mtime_ns, duration, sample_rate, channels,
                        ),
                    )
                    found = connection.execute(
                        "SELECT file_id, file_revision FROM audio_files WHERE canonical_path = ?",
                        (canonical,),
                    ).fetchone()
                    if found is None:
                        raise sqlite3.IntegrityError("Could not retrieve indexed file: " + path)
                    row.update(
                        {
                            "file_id": int(found["file_id"]),
                            "file_revision": int(found["file_revision"]),
                            "path": path,
                            "name": name,
                            "folder": folder,
                            "extension": extension,
                            "size": size_bytes,
                            "mtime_ns": mtime_ns,
                            "duration_seconds": duration,
                            "sample_rate": sample_rate,
                            "channels": channels,
                        }
                    )
                    if previous is not None and int(found["file_revision"]) > int(previous["file_revision"]):
                        connection.execute(
                            "UPDATE comparison_jobs SET state = 'cancelled', updated_at = CURRENT_TIMESTAMP "
                            "WHERE state = 'pending' AND (file_id_low = ? OR file_id_high = ?)",
                            (int(found["file_id"]), int(found["file_id"])),
                        )
                    indexed.append(row)
            return indexed
        finally:
            connection.close()

    @staticmethod
    def comparison_version(settings: Mapping[str, Any]) -> str:
        """Make candidate reservations distinct when duration-filter settings change."""
        values = {
            "candidate": 1,
            "use_percent": bool(settings.get("use_percent", False)),
            "max_percent": float(settings.get("max_percent", 0.0)),
            "use_seconds": bool(settings.get("use_seconds", False)),
            "max_seconds": float(settings.get("max_seconds", 0.0)),
            "combine": str(settings.get("combine", "AND")).upper(),
        }
        if not math.isfinite(values["max_percent"]):
            values["max_percent"] = 0.0
        if not math.isfinite(values["max_seconds"]):
            values["max_seconds"] = 0.0
        return "duration-candidate-v1:" + json.dumps(
            values, sort_keys=True, separators=(",", ":")
        )

    def enqueue_duration_candidates(
        self,
        file_ids: Sequence[int],
        duration_settings: Mapping[str, Any],
        *,
        batch_size: int = 500,
        cancel_event: Event | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
        checkpoint_callback: Callable[[], bool] | None = None,
    ) -> tuple[int, int, bool]:
        """Stream duration-qualified candidate pairs into SQLite with unique keys.

        Returns (newly_inserted, considered, cancelled). Pair rows are never
        accumulated as one all-pairs list. Only one bounded insert batch exists.
        """
        if batch_size < 1:
            raise ValueError("batch_size must be at least one")
        normalized_ids = sorted({int(value) for value in file_ids if int(value) > 0})
        if len(normalized_ids) < 2:
            return 0, 0, bool(cancel_event and cancel_event.is_set())

        connection = self._connect()
        records: list[dict[str, Any]] = []
        inserted = 0
        considered = 0
        pending: list[tuple[int, int, int, int, str]] = []
        version = self.comparison_version(duration_settings)

        def flush() -> None:
            nonlocal inserted
            if not pending:
                return
            before = connection.total_changes
            with connection:
                connection.executemany(
                    """
                    INSERT OR IGNORE INTO comparison_jobs (
                        file_id_low, file_id_high,
                        file_revision_low, file_revision_high,
                        algorithm_version, state
                    ) VALUES (?, ?, ?, ?, ?, 'pending')
                    """,
                    pending,
                )
            inserted += connection.total_changes - before
            pending.clear()

        try:
            # Stay below SQLite's common 999 bind-parameter limit.
            for offset in range(0, len(normalized_ids), 800):
                if cancel_event is not None and cancel_event.is_set():
                    return inserted, considered, True
                if checkpoint_callback is not None and not checkpoint_callback():
                    return inserted, considered, bool(cancel_event and cancel_event.is_set())
                group = normalized_ids[offset:offset + 800]
                placeholders = ",".join("?" for _ in group)
                rows = connection.execute(
                    "SELECT file_id, duration_seconds, file_revision "
                    f"FROM audio_files WHERE file_id IN ({placeholders})",
                    group,
                ).fetchall()
                records.extend(dict(row) for row in rows)

            for file_a, file_b in generate_candidate_pairs(records, duration_settings):
                if cancel_event is not None and cancel_event.is_set():
                    break
                if checkpoint_callback is not None and not checkpoint_callback():
                    break
                id_a = int(file_a["file_id"])
                id_b = int(file_b["file_id"])
                if id_a == id_b:
                    continue
                if id_a < id_b:
                    low, high = file_a, file_b
                else:
                    low, high = file_b, file_a
                pending.append(
                    (
                        int(low["file_id"]),
                        int(high["file_id"]),
                        int(low["file_revision"]),
                        int(high["file_revision"]),
                        version,
                    )
                )
                considered += 1
                if len(pending) >= batch_size:
                    flush()
                    if progress_callback is not None:
                        progress_callback(considered, inserted)
            flush()
            if progress_callback is not None:
                progress_callback(considered, inserted)
            cancelled = bool(cancel_event is not None and cancel_event.is_set())
            return inserted, considered, cancelled
        finally:
            connection.close()

    def count_files(self) -> int:
        connection = self._connect()
        try:
            row = connection.execute("SELECT COUNT(*) AS total FROM audio_files").fetchone()
            return int(row["total"])
        finally:
            connection.close()

    def count_comparison_jobs(self, state: str | None = None) -> int:
        connection = self._connect()
        try:
            if state is None:
                row = connection.execute(
                    "SELECT COUNT(*) AS total FROM comparison_jobs"
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT COUNT(*) AS total FROM comparison_jobs WHERE state = ?",
                    (state,),
                ).fetchone()
            return int(row["total"])
        finally:
            connection.close()

    def get_record(self, path: str | os.PathLike[str]) -> dict[str, Any] | None:
        canonical = self.canonical_path(path)
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM audio_files WHERE canonical_path = ?",
                (canonical,),
            ).fetchone()
            return dict(row) if row is not None else None
        finally:
            connection.close()
