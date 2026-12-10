"""Tests for streaming export of human-reviewed comparisons."""
from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from music_similarity.database import AudioIndexStore
from music_similarity.review_export import CSV_FIELDS, export_reviewed_comparisons


class ReviewExportTests(unittest.TestCase):
    def _make_store(self, root: Path) -> AudioIndexStore:
        store = AudioIndexStore(root / "audio_index.sqlite3")
        indexed = store.upsert_audio_files([
            {"path": str(root / "same-a.wav"), "duration_seconds": 60.0},
            {"path": str(root / "same-b.wav"), "duration_seconds": 60.2},
            {"path": str(root / "hold-a.wav"), "duration_seconds": 61.0},
        ])
        file_ids = [int(row["file_id"]) for row in indexed]
        options = {
            "use_percent": False,
            "use_seconds": True,
            "max_seconds": 2.0,
            "combine": "AND",
        }
        inserted, _, _ = store.enqueue_duration_candidates(file_ids, options)
        self.assertEqual(inserted, 3)
        jobs = list(store.iter_pending_comparison_jobs(
            file_ids,
            candidate_version=store.comparison_version(options),
        ))
        self.assertEqual(len(jobs), 3)
        for index, job in enumerate(jobs):
            store.save_comparison_result(
                comparison_id=job["comparison_id"],
                file_id_low=job["file_id_low"],
                file_id_high=job["file_id_high"],
                file_revision_low=job["file_revision_low"],
                file_revision_high=job["file_revision_high"],
                fingerprint_version="test-fingerprint-v1",
                similarity_score=0.7 + index * 0.05,
                coverage_low=0.8,
                coverage_high=0.75,
                matched_landmarks=100 + index,
                alignment_offset_seconds=0.125,
            )
        store.set_comparison_review_status(jobs[0]["comparison_id"], "same_recording", note="검토 완료")
        store.set_comparison_review_status(jobs[1]["comparison_id"], "hold", note="추가 청취 필요")
        return store

    def test_export_includes_reviewed_rows_and_hold_by_default(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = self._make_store(root)
            output = root / "reviewed.csv"
            count = export_reviewed_comparisons(store, output, batch_size=1)

            self.assertEqual(count, 2)
            raw = output.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            with output.open("r", encoding="utf-8-sig", newline="") as csv_file:
                reader = csv.DictReader(csv_file)
                rows = list(reader)

            self.assertEqual(tuple(reader.fieldnames or ()), CSV_FIELDS)
            self.assertEqual({row["review_status"] for row in rows}, {"same_recording", "hold"})
            self.assertTrue(all(row["path_a"] and row["path_b"] for row in rows))
            self.assertTrue(all(row["fingerprint_version"] == "test-fingerprint-v1" for row in rows))
            same = next(row for row in rows if row["review_status"] == "same_recording")
            self.assertEqual(same["review_note"], "검토 완료")
            self.assertEqual(same["experimental_similarity_score"], "0.7")
            self.assertEqual(same["alignment_offset_seconds"], "0.125")

    def test_export_can_exclude_hold_and_omits_unreviewed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = self._make_store(root)
            output = root / "without-hold.csv"
            count = export_reviewed_comparisons(store, output, include_hold=False)
            self.assertEqual(count, 1)
            with output.open("r", encoding="utf-8-sig", newline="") as csv_file:
                rows = list(csv.DictReader(csv_file))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["review_status"], "same_recording")

    def test_invalid_batch_size_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = self._make_store(root)
            with self.assertRaises(ValueError):
                list(store.iter_reviewed_comparison_results(batch_size=0))


if __name__ == "__main__":
    unittest.main()
