"""Persistent audio file catalog and deduplicated comparison candidate queue."""
from __future__ import annotations

import json
import math
import os
import sqlite3
import zlib
from pathlib import Path
from threading import Event
from typing import Any, Callable, Iterator, Mapping, Sequence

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
                job_columns = {
                    str(row["name"])
                    for row in connection.execute("PRAGMA table_info(comparison_jobs)")
                }
                if "error_message" not in job_columns:
                    connection.execute("ALTER TABLE comparison_jobs ADD COLUMN error_message TEXT")
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_comparison_jobs_state "
                    "ON comparison_jobs(state, created_at)"
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS audio_fingerprints (
                        file_id INTEGER NOT NULL REFERENCES audio_files(file_id) ON DELETE CASCADE,
                        file_revision INTEGER NOT NULL CHECK(file_revision > 0),
                        algorithm_version TEXT NOT NULL,
                        frame_count INTEGER NOT NULL CHECK(frame_count >= 0),
                        sample_rate INTEGER NOT NULL CHECK(sample_rate > 0),
                        hop_size INTEGER NOT NULL CHECK(hop_size > 0),
                        landmark_count INTEGER NOT NULL CHECK(landmark_count >= 0),
                        compressed_payload BLOB NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY(file_id, file_revision, algorithm_version)
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS comparison_results (
                        result_id INTEGER PRIMARY KEY,
                        comparison_id INTEGER NOT NULL UNIQUE
                            REFERENCES comparison_jobs(comparison_id) ON DELETE CASCADE,
                        file_id_low INTEGER NOT NULL REFERENCES audio_files(file_id) ON DELETE CASCADE,
                        file_id_high INTEGER NOT NULL REFERENCES audio_files(file_id) ON DELETE CASCADE,
                        file_revision_low INTEGER NOT NULL,
                        file_revision_high INTEGER NOT NULL,
                        fingerprint_version TEXT NOT NULL,
                        similarity_score REAL NOT NULL CHECK(similarity_score >= 0 AND similarity_score <= 1),
                        coverage_low REAL NOT NULL CHECK(coverage_low >= 0 AND coverage_low <= 1),
                        coverage_high REAL NOT NULL CHECK(coverage_high >= 0 AND coverage_high <= 1),
                        matched_landmarks INTEGER NOT NULL CHECK(matched_landmarks >= 0),
                        alignment_offset_seconds REAL NOT NULL,
                        review_status TEXT NOT NULL DEFAULT 'unreviewed' CHECK(review_status IN ('unreviewed', 'same_recording', 'different_recording', 'hold')),
                        reviewed_at TEXT,
                        review_note TEXT,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                result_columns = {str(row["name"]) for row in connection.execute("PRAGMA table_info(comparison_results)")}
                if "review_status" not in result_columns:
                    connection.execute("ALTER TABLE comparison_results ADD COLUMN review_status TEXT NOT NULL DEFAULT 'unreviewed' CHECK(review_status IN ('unreviewed', 'same_recording', 'different_recording', 'hold'))")
                if "reviewed_at" not in result_columns:
                    connection.execute("ALTER TABLE comparison_results ADD COLUMN reviewed_at TEXT")
                if "review_note" not in result_columns:
                    connection.execute("ALTER TABLE comparison_results ADD COLUMN review_note TEXT")
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_comparison_results_review ON comparison_results(review_status, similarity_score DESC)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_comparison_results_score "
                    "ON comparison_results(similarity_score DESC, created_at DESC)"
                )
                # Cache numerical pair scores independently from the duration
                # filter that happened to select the pair for comparison.
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS comparison_cache (
                        file_id_low INTEGER NOT NULL REFERENCES audio_files(file_id) ON DELETE CASCADE,
                        file_id_high INTEGER NOT NULL REFERENCES audio_files(file_id) ON DELETE CASCADE,
                        file_revision_low INTEGER NOT NULL,
                        file_revision_high INTEGER NOT NULL,
                        fingerprint_version TEXT NOT NULL,
                        similarity_score REAL NOT NULL CHECK(similarity_score >= 0 AND similarity_score <= 1),
                        coverage_low REAL NOT NULL CHECK(coverage_low >= 0 AND coverage_low <= 1),
                        coverage_high REAL NOT NULL CHECK(coverage_high >= 0 AND coverage_high <= 1),
                        matched_landmarks INTEGER NOT NULL CHECK(matched_landmarks >= 0),
                        alignment_offset_seconds REAL NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY(
                            file_id_low, file_id_high,
                            file_revision_low, file_revision_high,
                            fingerprint_version
                        ),
                        CHECK(file_id_low < file_id_high),
                        CHECK(file_revision_low > 0 AND file_revision_high > 0)
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_comparison_cache_version "
                    "ON comparison_cache(fingerprint_version)"
                )
                # Backfill results written by older versions before this cache
                # table existed, so existing libraries are not re-compared.
                connection.execute(
                    """
                    INSERT OR IGNORE INTO comparison_cache (
                        file_id_low, file_id_high,
                        file_revision_low, file_revision_high, fingerprint_version,
                        similarity_score, coverage_low, coverage_high,
                        matched_landmarks, alignment_offset_seconds, created_at
                    )
                    SELECT
                        file_id_low, file_id_high,
                        file_revision_low, file_revision_high, fingerprint_version,
                        similarity_score, coverage_low, coverage_high,
                        matched_landmarks, alignment_offset_seconds, created_at
                    FROM comparison_results
                    """
                )
                connection.execute("PRAGMA user_version = 6")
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
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        recompute_when_size_changes: bool = True,
        recompute_when_mtime_changes: bool = True,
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
                        "SELECT file_id, file_revision, size_bytes, mtime_ns FROM audio_files WHERE canonical_path = ?",
                        (canonical,),
                    ).fetchone()
                    stored_size = size_bytes
                    stored_mtime_ns = mtime_ns
                    if previous is not None:
                        if not recompute_when_size_changes:
                            stored_size = int(previous["size_bytes"])
                        if not recompute_when_mtime_changes:
                            stored_mtime_ns = int(previous["mtime_ns"])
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
                            stored_size, stored_mtime_ns, duration, sample_rate, channels,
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
    def comparison_version(
        settings: Mapping[str, Any],
        fingerprint_version: str = "spectral-landmark-exp1",
    ) -> str:
        """Make reservations distinct when the filter or fingerprint changes."""
        values = {
            "candidate": 2,
            "fingerprint_version": str(fingerprint_version),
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
        fingerprint_version: str = "spectral-landmark-exp1",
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
        version = self.comparison_version(duration_settings, fingerprint_version)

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
                    )
                    SELECT ?, ?, ?, ?, ?, 'pending'
                    WHERE NOT EXISTS (
                        SELECT 1 FROM comparison_cache cached
                        WHERE cached.file_id_low = ?
                            AND cached.file_id_high = ?
                            AND cached.file_revision_low = ?
                            AND cached.file_revision_high = ?
                            AND cached.fingerprint_version = ?
                    )
                    """,
                    [
                        (
                            low_id, high_id, low_revision, high_revision,
                            candidate_version,
                            low_id, high_id, low_revision, high_revision,
                            str(fingerprint_version),
                        )
                        for low_id, high_id, low_revision, high_revision, candidate_version
                        in pending
                    ],
                )
                inserted += connection.total_changes - before
                # A previous interrupted run may already have left a pending
                # reservation under another filter version. Once this pair is
                # known to be cached, retire the matching stale reservation too.
                connection.executemany(
                    """
                    UPDATE comparison_jobs
                    SET state = 'cancelled',
                        error_message = 'Cached comparison result already exists',
                        updated_at = CURRENT_TIMESTAMP
                    WHERE file_id_low = ? AND file_id_high = ?
                        AND file_revision_low = ? AND file_revision_high = ?
                        AND algorithm_version = ?
                        AND state IN ('pending', 'failed')
                        AND EXISTS (
                            SELECT 1 FROM comparison_cache cached
                            WHERE cached.file_id_low = comparison_jobs.file_id_low
                                AND cached.file_id_high = comparison_jobs.file_id_high
                                AND cached.file_revision_low = comparison_jobs.file_revision_low
                                AND cached.file_revision_high = comparison_jobs.file_revision_high
                                AND cached.fingerprint_version = ?
                        )
                    """,
                    [
                        (
                            low_id, high_id, low_revision, high_revision,
                            candidate_version, str(fingerprint_version),
                        )
                        for low_id, high_id, low_revision, high_revision, candidate_version
                        in pending
                    ],
                )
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



    @staticmethod
    def _populate_scan_scope(connection: sqlite3.Connection, file_ids: Sequence[int]) -> int:
        """Create a temporary scope table so large file-ID sets avoid SQL limits."""
        connection.execute(
            "CREATE TEMP TABLE IF NOT EXISTS current_scan_file_ids (file_id INTEGER PRIMARY KEY)"
        )
        connection.execute("DELETE FROM current_scan_file_ids")
        values = sorted({int(value) for value in file_ids if int(value) > 0})
        connection.executemany(
            "INSERT OR IGNORE INTO current_scan_file_ids(file_id) VALUES (?)",
            ((value,) for value in values),
        )
        return len(values)

    def list_pending_fingerprint_files(
        self,
        file_ids: Sequence[int],
        *,
        candidate_version: str,
        fingerprint_version: str,
    ) -> list[dict[str, Any]]:
        """Return distinct current file revisions missing a fingerprint cache."""
        if not file_ids:
            return []
        connection = self._connect()
        try:
            self._populate_scan_scope(connection, file_ids)
            rows = connection.execute(
                """
                SELECT DISTINCT f.file_id, f.file_revision, f.path, f.duration_seconds
                FROM comparison_jobs j
                JOIN current_scan_file_ids scope_low
                    ON scope_low.file_id = j.file_id_low
                JOIN current_scan_file_ids scope_high
                    ON scope_high.file_id = j.file_id_high
                JOIN audio_files f
                    ON f.file_id = j.file_id_low
                    AND f.file_revision = j.file_revision_low
                LEFT JOIN audio_fingerprints fp
                    ON fp.file_id = f.file_id
                    AND fp.file_revision = f.file_revision
                    AND fp.algorithm_version = ?
                WHERE j.state = 'pending'
                    AND j.algorithm_version = ?
                    AND fp.file_id IS NULL
                UNION
                SELECT DISTINCT f.file_id, f.file_revision, f.path, f.duration_seconds
                FROM comparison_jobs j
                JOIN current_scan_file_ids scope_low
                    ON scope_low.file_id = j.file_id_low
                JOIN current_scan_file_ids scope_high
                    ON scope_high.file_id = j.file_id_high
                JOIN audio_files f
                    ON f.file_id = j.file_id_high
                    AND f.file_revision = j.file_revision_high
                LEFT JOIN audio_fingerprints fp
                    ON fp.file_id = f.file_id
                    AND fp.file_revision = f.file_revision
                    AND fp.algorithm_version = ?
                WHERE j.state = 'pending'
                    AND j.algorithm_version = ?
                    AND fp.file_id IS NULL
                ORDER BY 1
                """,
                (
                    fingerprint_version, candidate_version,
                    fingerprint_version, candidate_version,
                ),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            connection.close()

    def iter_pending_comparison_jobs(
        self,
        file_ids: Sequence[int],
        *,
        candidate_version: str,
        batch_size: int = 128,
    ) -> Iterator[dict[str, Any]]:
        """Stream pending pairs for this scan scope using bounded fetch batches."""
        if batch_size < 1:
            raise ValueError("batch_size must be at least one")
        if not file_ids:
            return
        connection = self._connect()
        try:
            self._populate_scan_scope(connection, file_ids)
            cursor = connection.execute(
                """
                SELECT
                    j.comparison_id,
                    j.file_id_low, j.file_id_high,
                    j.file_revision_low, j.file_revision_high,
                    j.algorithm_version,
                    low.path AS path_low, low.name AS name_low,
                    high.path AS path_high, high.name AS name_high
                FROM comparison_jobs j
                JOIN current_scan_file_ids scope_low
                    ON scope_low.file_id = j.file_id_low
                JOIN current_scan_file_ids scope_high
                    ON scope_high.file_id = j.file_id_high
                JOIN audio_files low
                    ON low.file_id = j.file_id_low
                    AND low.file_revision = j.file_revision_low
                JOIN audio_files high
                    ON high.file_id = j.file_id_high
                    AND high.file_revision = j.file_revision_high
                WHERE j.state = 'pending'
                    AND j.algorithm_version = ?
                ORDER BY j.comparison_id
                """,
                (candidate_version,),
            )
            while True:
                rows = cursor.fetchmany(batch_size)
                if not rows:
                    break
                for row in rows:
                    yield dict(row)
        finally:
            connection.close()

    def save_fingerprint(
        self,
        *,
        file_id: int,
        file_revision: int,
        algorithm_version: str,
        frame_count: int,
        sample_rate: int,
        hop_size: int,
        landmark_count: int,
        payload: bytes,
    ) -> None:
        """Compress and persist one versioned fingerprint."""
        compressed = zlib.compress(bytes(payload), level=6)
        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    """
                    INSERT INTO audio_fingerprints (
                        file_id, file_revision, algorithm_version,
                        frame_count, sample_rate, hop_size,
                        landmark_count, compressed_payload
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(file_id, file_revision, algorithm_version) DO UPDATE SET
                        frame_count = excluded.frame_count,
                        sample_rate = excluded.sample_rate,
                        hop_size = excluded.hop_size,
                        landmark_count = excluded.landmark_count,
                        compressed_payload = excluded.compressed_payload,
                        created_at = CURRENT_TIMESTAMP
                    """,
                    (
                        int(file_id), int(file_revision), str(algorithm_version),
                        int(frame_count), int(sample_rate), int(hop_size),
                        int(landmark_count), sqlite3.Binary(compressed),
                    ),
                )
        finally:
            connection.close()

    def load_fingerprint(
        self,
        *,
        file_id: int,
        file_revision: int,
        algorithm_version: str,
    ) -> dict[str, Any] | None:
        """Load and decompress a fingerprint for the exact file revision."""
        connection = self._connect()
        try:
            row = connection.execute(
                """
                SELECT frame_count, sample_rate, hop_size, landmark_count,
                    compressed_payload
                FROM audio_fingerprints
                WHERE file_id = ? AND file_revision = ? AND algorithm_version = ?
                """,
                (int(file_id), int(file_revision), str(algorithm_version)),
            ).fetchone()
            if row is None:
                return None
            payload = zlib.decompress(bytes(row["compressed_payload"]))
            return {
                "frame_count": int(row["frame_count"]),
                "sample_rate": int(row["sample_rate"]),
                "hop_size": int(row["hop_size"]),
                "landmark_count": int(row["landmark_count"]),
                "payload": payload,
            }
        finally:
            connection.close()

    def save_comparison_result(
        self,
        *,
        comparison_id: int,
        file_id_low: int,
        file_id_high: int,
        file_revision_low: int,
        file_revision_high: int,
        fingerprint_version: str,
        similarity_score: float,
        coverage_low: float,
        coverage_high: float,
        matched_landmarks: int,
        alignment_offset_seconds: float,
    ) -> None:
        """Persist one experimental score and mark its reservation completed."""
        values = (
            float(similarity_score), float(coverage_low), float(coverage_high),
            float(alignment_offset_seconds),
        )
        if any(not math.isfinite(value) for value in values):
            raise ValueError("Comparison result contains a non-finite number")
        if not 0 <= values[0] <= 1 or not 0 <= values[1] <= 1 or not 0 <= values[2] <= 1:
            raise ValueError("Comparison score and coverage must be within 0..1")
        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    """
                    INSERT INTO comparison_results (
                        comparison_id, file_id_low, file_id_high,
                        file_revision_low, file_revision_high, fingerprint_version,
                        similarity_score, coverage_low, coverage_high,
                        matched_landmarks, alignment_offset_seconds
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(comparison_id) DO UPDATE SET
                        file_id_low = excluded.file_id_low,
                        file_id_high = excluded.file_id_high,
                        file_revision_low = excluded.file_revision_low,
                        file_revision_high = excluded.file_revision_high,
                        fingerprint_version = excluded.fingerprint_version,
                        similarity_score = excluded.similarity_score,
                        coverage_low = excluded.coverage_low,
                        coverage_high = excluded.coverage_high,
                        matched_landmarks = excluded.matched_landmarks,
                        alignment_offset_seconds = excluded.alignment_offset_seconds,
                        created_at = CURRENT_TIMESTAMP
                    """,
                    (
                        int(comparison_id), int(file_id_low), int(file_id_high),
                        int(file_revision_low), int(file_revision_high),
                        str(fingerprint_version), values[0], values[1], values[2],
                        max(0, int(matched_landmarks)), values[3],
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO comparison_cache (
                        file_id_low, file_id_high,
                        file_revision_low, file_revision_high, fingerprint_version,
                        similarity_score, coverage_low, coverage_high,
                        matched_landmarks, alignment_offset_seconds
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(
                        file_id_low, file_id_high,
                        file_revision_low, file_revision_high, fingerprint_version
                    ) DO UPDATE SET
                        similarity_score = excluded.similarity_score,
                        coverage_low = excluded.coverage_low,
                        coverage_high = excluded.coverage_high,
                        matched_landmarks = excluded.matched_landmarks,
                        alignment_offset_seconds = excluded.alignment_offset_seconds,
                        created_at = CURRENT_TIMESTAMP
                    """,
                    (
                        int(file_id_low), int(file_id_high),
                        int(file_revision_low), int(file_revision_high),
                        str(fingerprint_version), values[0], values[1], values[2],
                        max(0, int(matched_landmarks)), values[3],
                    ),
                )
                connection.execute(
                    """
                    UPDATE comparison_jobs
                    SET state = 'completed', error_message = NULL,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE comparison_id = ?
                    """,
                    (int(comparison_id),),
                )
        finally:
            connection.close()

    def fail_comparison_job(self, comparison_id: int, error_message: str) -> None:
        """Mark one comparison reservation failed without failing other pairs."""
        connection = self._connect()
        try:
            with connection:
                connection.execute(
                    """
                    UPDATE comparison_jobs
                    SET state = 'failed', error_message = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE comparison_id = ? AND state = 'pending'
                    """,
                    (str(error_message)[:2000], int(comparison_id)),
                )
        finally:
            connection.close()

    def list_comparison_results(
        self,
        limit: int = 2000,
        *,
        fingerprint_version: str | None = None,
        min_similarity_percent: float = 0.0,
    ) -> list[dict[str, Any]]:
        """Return recent results meeting an optional minimum score threshold."""
        maximum = min(10000, max(1, int(limit)))
        try:
            minimum_similarity = float(min_similarity_percent)
            if not math.isfinite(minimum_similarity):
                minimum_similarity = 0.0
        except (TypeError, ValueError, OverflowError):
            minimum_similarity = 0.0
        minimum_similarity = min(100.0, max(0.0, minimum_similarity))
        connection = self._connect()
        try:
            rows = connection.execute(
                """
                SELECT
                    r.comparison_id, r.similarity_score,
                    r.coverage_low, r.coverage_high,
                    r.matched_landmarks, r.alignment_offset_seconds,
                    r.file_id_low, r.file_id_high,
                    r.file_revision_low, r.file_revision_high,
                    r.fingerprint_version,
                    r.review_status, r.reviewed_at, r.review_note,
                    low.name AS name_low, low.path AS path_low,
                    high.name AS name_high, high.path AS path_high,
                    low.duration_seconds AS duration_low,
                    high.duration_seconds AS duration_high,
                    low.size_bytes AS size_low,
                    high.size_bytes AS size_high
                FROM comparison_results r
                JOIN audio_files low ON low.file_id = r.file_id_low
                JOIN audio_files high ON high.file_id = r.file_id_high
                WHERE (? IS NULL OR r.fingerprint_version = ?)
                    AND r.similarity_score * 100.0 >= ?
                ORDER BY r.similarity_score DESC, r.matched_landmarks DESC,
                    r.created_at DESC
                LIMIT ?
                """,
                (
                    fingerprint_version, fingerprint_version,
                    minimum_similarity, maximum,
                ),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            connection.close()



    def delete_comparison_jobs(self, comparison_ids: Sequence[int]) -> int:
        """Remove selected comparisons while keeping audio files and fingerprints."""
        identifiers = sorted({int(value) for value in comparison_ids if int(value) > 0})
        if not identifiers:
            return 0
        connection = self._connect()
        deleted = 0
        try:
            with connection:
                for offset in range(0, len(identifiers), 800):
                    batch = identifiers[offset:offset + 800]
                    placeholders = ",".join("?" for _ in batch)
                    cached_pairs = connection.execute(
                        f"""
                        SELECT DISTINCT
                            file_id_low, file_id_high,
                            file_revision_low, file_revision_high,
                            fingerprint_version
                        FROM comparison_results
                        WHERE comparison_id IN ({placeholders})
                        """,
                        batch,
                    ).fetchall()
                    cursor = connection.execute(
                        f"DELETE FROM comparison_jobs WHERE comparison_id IN ({placeholders})",
                        batch,
                    )
                    deleted += max(0, int(cursor.rowcount))
                    # Explicitly removing a result also clears its cache, unless
                    # another legacy result row still references the same pair.
                    for cached in cached_pairs:
                        connection.execute(
                            """
                            DELETE FROM comparison_cache
                            WHERE file_id_low = ? AND file_id_high = ?
                                AND file_revision_low = ? AND file_revision_high = ?
                                AND fingerprint_version = ?
                                AND NOT EXISTS (
                                    SELECT 1 FROM comparison_results remaining
                                    WHERE remaining.file_id_low = comparison_cache.file_id_low
                                        AND remaining.file_id_high = comparison_cache.file_id_high
                                        AND remaining.file_revision_low = comparison_cache.file_revision_low
                                        AND remaining.file_revision_high = comparison_cache.file_revision_high
                                        AND remaining.fingerprint_version = comparison_cache.fingerprint_version
                                )
                            """,
                            (
                                int(cached["file_id_low"]), int(cached["file_id_high"]),
                                int(cached["file_revision_low"]), int(cached["file_revision_high"]),
                                str(cached["fingerprint_version"]),
                            ),
                        )
            return deleted
        finally:
            connection.close()

    def delete_audio_files_by_paths(self, paths: Sequence[str | os.PathLike[str]]) -> set[int]:
        """Delete indexed audio rows by path; FK cascades remove related jobs and fingerprints."""
        canonical_paths = sorted({
            self.canonical_path(path) for path in paths if os.fspath(path).strip()
        })
        if not canonical_paths:
            return set()
        connection = self._connect()
        removed_ids: set[int] = set()
        try:
            with connection:
                for canonical in canonical_paths:
                    row = connection.execute(
                        "SELECT file_id FROM audio_files WHERE canonical_path = ?",
                        (canonical,),
                    ).fetchone()
                    if row is None:
                        continue
                    file_id = int(row["file_id"])
                    connection.execute("DELETE FROM audio_files WHERE file_id = ?", (file_id,))
                    removed_ids.add(file_id)
            return removed_ids
        finally:
            connection.close()

    def set_comparison_review_status(
        self, comparison_id: int, review_status: str, *, note: str | None = None
    ) -> bool:
        """Persist a human review label without changing fingerprint scores."""
        allowed = {"unreviewed", "same_recording", "different_recording", "hold"}
        status = str(review_status)
        if status not in allowed:
            raise ValueError("Unsupported comparison review status: " + status)
        connection = self._connect()
        try:
            with connection:
                cursor = connection.execute(
                    """
                    UPDATE comparison_results
                    SET review_status = ?,
                        reviewed_at = CASE WHEN ? = 'unreviewed'
                            THEN NULL ELSE CURRENT_TIMESTAMP END,
                        review_note = ?
                    WHERE comparison_id = ?
                    """,
                    (status, status, None if note is None else str(note)[:2000], int(comparison_id)),
                )
                return cursor.rowcount > 0
        finally:
            connection.close()

    def iter_reviewed_comparison_results(
        self,
        batch_size: int = 500,
        *,
        include_hold: bool = True,
    ):
        """Yield human-reviewed comparison rows in bounded batches."""
        size = int(batch_size)
        if size < 1:
            raise ValueError("batch_size must be at least 1")
        query = """
            SELECT
                r.comparison_id,
                low.path AS path_a,
                high.path AS path_b,
                r.review_status,
                r.reviewed_at,
                r.review_note,
                r.similarity_score,
                r.coverage_low,
                r.coverage_high,
                r.matched_landmarks,
                r.alignment_offset_seconds,
                r.fingerprint_version
            FROM comparison_results r
            JOIN audio_files low ON low.file_id = r.file_id_low
            JOIN audio_files high ON high.file_id = r.file_id_high
            WHERE r.review_status != 'unreviewed'
        """
        if not include_hold:
            query += " AND r.review_status != 'hold'"
        query += " ORDER BY r.comparison_id ASC"
        connection = self._connect()
        try:
            cursor = connection.execute(query)
            while True:
                rows = cursor.fetchmany(size)
                if not rows:
                    break
                for row in rows:
                    yield dict(row)
        finally:
            connection.close()

    def count_comparison_reviews(self, review_status: str | None = None) -> int:
        """Count reviewed rows, optionally filtered by a review status."""
        connection = self._connect()
        try:
            if review_status is None:
                row = connection.execute(
                    "SELECT COUNT(*) AS total FROM comparison_results WHERE review_status != 'unreviewed'"
                ).fetchone()
            else:
                if review_status not in {"unreviewed", "same_recording", "different_recording", "hold"}:
                    raise ValueError("Unsupported comparison review status: " + str(review_status))
                row = connection.execute(
                    "SELECT COUNT(*) AS total FROM comparison_results WHERE review_status = ?",
                    (review_status,),
                ).fetchone()
            return int(row["total"])
        finally:
            connection.close()

    def count_comparison_results(self) -> int:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT COUNT(*) AS total FROM comparison_results"
            ).fetchone()
            return int(row["total"])
        finally:
            connection.close()





    def count_pending_fingerprint_files(
        self,
        file_ids: Sequence[int],
        *,
        candidate_version: str,
    ) -> int:
        """Count distinct current file revisions participating in pending pairs."""
        if not file_ids:
            return 0
        connection = self._connect()
        try:
            self._populate_scan_scope(connection, file_ids)
            row = connection.execute(
                """
                SELECT COUNT(*) AS total FROM (
                    SELECT f.file_id
                    FROM comparison_jobs j
                    JOIN current_scan_file_ids scope_low ON scope_low.file_id = j.file_id_low
                    JOIN current_scan_file_ids scope_high ON scope_high.file_id = j.file_id_high
                    JOIN audio_files f
                        ON f.file_id = j.file_id_low
                        AND f.file_revision = j.file_revision_low
                    WHERE j.state = 'pending' AND j.algorithm_version = ?
                    UNION
                    SELECT f.file_id
                    FROM comparison_jobs j
                    JOIN current_scan_file_ids scope_low ON scope_low.file_id = j.file_id_low
                    JOIN current_scan_file_ids scope_high ON scope_high.file_id = j.file_id_high
                    JOIN audio_files f
                        ON f.file_id = j.file_id_high
                        AND f.file_revision = j.file_revision_high
                    WHERE j.state = 'pending' AND j.algorithm_version = ?
                )
                """,
                (candidate_version, candidate_version),
            ).fetchone()
            return int(row["total"])
        finally:
            connection.close()

    def count_pending_comparison_jobs(
        self,
        file_ids: Sequence[int],
        *,
        candidate_version: str,
    ) -> int:
        if not file_ids:
            return 0
        connection = self._connect()
        try:
            self._populate_scan_scope(connection, file_ids)
            row = connection.execute(
                """
                SELECT COUNT(*) AS total
                FROM comparison_jobs j
                JOIN current_scan_file_ids scope_low
                    ON scope_low.file_id = j.file_id_low
                JOIN current_scan_file_ids scope_high
                    ON scope_high.file_id = j.file_id_high
                JOIN audio_files low
                    ON low.file_id = j.file_id_low
                    AND low.file_revision = j.file_revision_low
                JOIN audio_files high
                    ON high.file_id = j.file_id_high
                    AND high.file_revision = j.file_revision_high
                WHERE j.state = 'pending' AND j.algorithm_version = ?
                """,
                (candidate_version,),
            ).fetchone()
            return int(row["total"])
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
