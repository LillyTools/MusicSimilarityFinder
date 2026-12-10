"""Tests for persistent audio indexing and unique comparison candidates."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from music_similarity.database import AudioIndexStore


class AudioIndexStoreTests(unittest.TestCase):
    def test_upsert_keeps_stable_id_and_increments_revision_on_metadata_change(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "audio_index.sqlite3"
            path = root / "song.mp3"
            store = AudioIndexStore(database)
            first = store.upsert_audio_files([{
                "path": str(path), "size": 1200, "mtime_ns": 10,
                "duration_seconds": 100.0, "sample_rate": 44100, "channels": 2,
            }])[0]
            reopened = AudioIndexStore(database)
            unchanged = reopened.upsert_audio_files([{
                "path": str(path), "size": 1200, "mtime_ns": 10,
                "duration_seconds": 100.0, "sample_rate": 44100, "channels": 2,
            }])[0]
            changed = reopened.upsert_audio_files([{
                "path": str(path), "size": 1400, "mtime_ns": 20,
                "duration_seconds": 101.0, "sample_rate": 48000, "channels": 2,
            }])[0]

            self.assertEqual(first["file_id"], unchanged["file_id"])
            self.assertEqual(unchanged["file_revision"], 1)
            self.assertEqual(changed["file_id"], first["file_id"])
            self.assertEqual(changed["file_revision"], 2)
            self.assertEqual(reopened.count_files(), 1)

    def test_duration_candidates_are_unique_across_repeated_scans(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            rows = []
            for name, duration in (("a.wav", 100.0), ("b.wav", 102.0), ("c.wav", 104.0)):
                rows.append({
                    "path": str(root / name), "duration_seconds": duration,
                    "size": 100, "mtime_ns": 1,
                })
            indexed = store.upsert_audio_files(rows)
            ids = [row["file_id"] for row in indexed]
            settings = {
                "use_percent": False, "use_seconds": True,
                "max_seconds": 2.0, "combine": "AND",
            }

            first_inserted, first_considered, cancelled = store.enqueue_duration_candidates(ids, settings)
            second_inserted, second_considered, second_cancelled = store.enqueue_duration_candidates(
                list(reversed(ids)), settings
            )

            self.assertFalse(cancelled)
            self.assertFalse(second_cancelled)
            self.assertEqual(first_considered, 2)
            self.assertEqual(first_inserted, 2)
            self.assertEqual(second_considered, 2)
            self.assertEqual(second_inserted, 0)
            self.assertEqual(store.count_comparison_jobs(), 2)
            self.assertEqual(store.count_comparison_jobs("pending"), 2)

    def test_changed_file_revision_can_be_queued_again(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            first = store.upsert_audio_files([
                {"path": str(root / "one.wav"), "duration_seconds": 60, "size": 100, "mtime_ns": 1},
                {"path": str(root / "two.wav"), "duration_seconds": 61, "size": 100, "mtime_ns": 1},
            ])
            filter_settings = {
                "use_percent": False, "use_seconds": True,
                "max_seconds": 2.0, "combine": "AND",
            }
            ids = [row["file_id"] for row in first]
            inserted, _, _ = store.enqueue_duration_candidates(ids, filter_settings)
            self.assertEqual(inserted, 1)

            store.upsert_audio_files([
                {"path": str(root / "one.wav"), "duration_seconds": 60, "size": 101, "mtime_ns": 2},
            ])
            inserted_again, _, _ = store.enqueue_duration_candidates(ids, filter_settings)
            self.assertEqual(inserted_again, 1)
            self.assertEqual(store.count_comparison_jobs(), 2)
            self.assertEqual(store.count_comparison_jobs("cancelled"), 1)
            self.assertEqual(store.count_comparison_jobs("pending"), 1)

    def test_filter_version_changes_create_distinct_reservations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            indexed = store.upsert_audio_files([
                {"path": str(root / "a.wav"), "duration_seconds": 100},
                {"path": str(root / "b.wav"), "duration_seconds": 102},
            ])
            ids = [row["file_id"] for row in indexed]
            base = {
                "use_percent": False, "use_seconds": True,
                "max_seconds": 2.0, "combine": "AND",
            }
            self.assertEqual(store.enqueue_duration_candidates(ids, base)[0], 1)
            changed = dict(base, max_seconds=3.0)
            self.assertEqual(store.enqueue_duration_candidates(ids, changed)[0], 1)
            self.assertEqual(store.count_comparison_jobs(), 2)

    def test_cancellation_stops_pair_insertion(self):
        import threading

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            indexed = store.upsert_audio_files([
                {"path": str(root / "a.wav"), "duration_seconds": 30},
                {"path": str(root / "b.wav"), "duration_seconds": 31},
            ])
            cancel = threading.Event()
            cancel.set()
            inserted, considered, cancelled = store.enqueue_duration_candidates(
                [row["file_id"] for row in indexed],
                {"use_seconds": False, "use_percent": False},
                cancel_event=cancel,
            )
            self.assertEqual((inserted, considered), (0, 0))
            self.assertTrue(cancelled)


if __name__ == "__main__":
    unittest.main()
