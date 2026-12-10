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

    def test_list_pending_fingerprint_files_returns_each_missing_file_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            indexed = store.upsert_audio_files([
                {"path": str(root / "one.wav"), "duration_seconds": 20.0},
                {"path": str(root / "two.wav"), "duration_seconds": 20.5},
                {"path": str(root / "three.wav"), "duration_seconds": 21.0},
            ])
            ids = [row["file_id"] for row in indexed]
            options = {
                "use_percent": False,
                "use_seconds": True,
                "max_seconds": 1.0,
                "combine": "AND",
            }
            store.enqueue_duration_candidates(
                ids,
                options,
                fingerprint_version="screening-v1",
            )
            candidate_version = store.comparison_version(options, "screening-v1")
            missing = store.list_pending_fingerprint_files(
                ids,
                candidate_version=candidate_version,
                fingerprint_version="screening-v1",
            )
            self.assertEqual(len(missing), 3)
            self.assertEqual(len({row["file_id"] for row in missing}), 3)
            self.assertEqual(
                store.count_pending_fingerprint_files(
                    ids,
                    candidate_version=candidate_version,
                ),
                3,
            )

            # Once a file fingerprint is cached, it is omitted on the next pass.
            store.save_fingerprint(
                file_id=ids[0],
                file_revision=indexed[0]["file_revision"],
                algorithm_version="screening-v1",
                frame_count=10,
                sample_rate=22050,
                hop_size=512,
                landmark_count=1,
                payload=b"cached",
            )
            missing_after_cache = store.list_pending_fingerprint_files(
                ids,
                candidate_version=candidate_version,
                fingerprint_version="screening-v1",
            )
            self.assertEqual(
                {row["file_id"] for row in missing_after_cache},
                {ids[1], ids[2]},
            )

    def test_manual_review_status_is_persistent_and_does_not_change_score(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            indexed = store.upsert_audio_files([
                {"path": str(root / "one.wav"), "duration_seconds": 25.0},
                {"path": str(root / "two.wav"), "duration_seconds": 25.2},
            ])
            ids = [row["file_id"] for row in indexed]
            options = {
                "use_percent": False,
                "use_seconds": True,
                "max_seconds": 1.0,
                "combine": "AND",
            }
            store.enqueue_duration_candidates(ids, options)
            job = list(store.iter_pending_comparison_jobs(
                ids, candidate_version=store.comparison_version(options)
            ))[0]
            store.save_comparison_result(
                comparison_id=job["comparison_id"],
                file_id_low=job["file_id_low"],
                file_id_high=job["file_id_high"],
                file_revision_low=job["file_revision_low"],
                file_revision_high=job["file_revision_high"],
                fingerprint_version="review-test",
                similarity_score=0.82,
                coverage_low=0.9,
                coverage_high=0.88,
                matched_landmarks=200,
                alignment_offset_seconds=0.25,
            )
            self.assertEqual(store.count_comparison_reviews(), 0)
            self.assertTrue(store.set_comparison_review_status(
                job["comparison_id"], "same_recording", note="human verified"
            ))
            result = store.list_comparison_results()[0]
            self.assertEqual(result["review_status"], "same_recording")
            self.assertEqual(result["review_note"], "human verified")
            self.assertIsNotNone(result["reviewed_at"])
            self.assertAlmostEqual(result["similarity_score"], 0.82)
            self.assertEqual(store.count_comparison_reviews("same_recording"), 1)

            store.set_comparison_review_status(job["comparison_id"], "unreviewed")
            reset = store.list_comparison_results()[0]
            self.assertEqual(reset["review_status"], "unreviewed")
            self.assertIsNone(reset["reviewed_at"])
            self.assertIsNone(reset["review_note"])

    def test_invalid_review_status_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            store = AudioIndexStore(Path(directory) / "index.sqlite3")
            with self.assertRaises(ValueError):
                store.set_comparison_review_status(1, "duplicate")

    def test_fingerprint_cache_is_revision_and_algorithm_versioned(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            row = store.upsert_audio_files([{
                "path": str(root / "song.wav"),
                "size": 100,
                "mtime_ns": 1,
                "duration_seconds": 10.0,
            }])[0]
            store.save_fingerprint(
                file_id=row["file_id"],
                file_revision=row["file_revision"],
                algorithm_version="test-v1",
                frame_count=12,
                sample_rate=22050,
                hop_size=512,
                landmark_count=2,
                payload=b"two-landmark-payload",
            )
            cached = store.load_fingerprint(
                file_id=row["file_id"],
                file_revision=row["file_revision"],
                algorithm_version="test-v1",
            )
            self.assertIsNotNone(cached)
            self.assertEqual(cached["payload"], b"two-landmark-payload")
            self.assertIsNone(store.load_fingerprint(
                file_id=row["file_id"],
                file_revision=row["file_revision"],
                algorithm_version="test-v2",
            ))

    def test_comparison_results_complete_the_job_and_are_queryable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            indexed = store.upsert_audio_files([
                {"path": str(root / "a.wav"), "duration_seconds": 20.0},
                {"path": str(root / "b.wav"), "duration_seconds": 20.5},
            ])
            ids = [row["file_id"] for row in indexed]
            options = {
                "use_percent": False,
                "use_seconds": True,
                "max_seconds": 1.0,
                "combine": "AND",
            }
            inserted, _, _ = store.enqueue_duration_candidates(ids, options)
            self.assertEqual(inserted, 1)
            jobs = list(store.iter_pending_comparison_jobs(
                ids,
                candidate_version=store.comparison_version(options),
            ))
            self.assertEqual(len(jobs), 1)
            job = jobs[0]
            store.save_comparison_result(
                comparison_id=job["comparison_id"],
                file_id_low=job["file_id_low"],
                file_id_high=job["file_id_high"],
                file_revision_low=job["file_revision_low"],
                file_revision_high=job["file_revision_high"],
                fingerprint_version="test-fp-v1",
                similarity_score=0.8,
                coverage_low=0.75,
                coverage_high=0.85,
                matched_landmarks=120,
                alignment_offset_seconds=0.25,
            )
            self.assertEqual(store.count_comparison_jobs("completed"), 1)
            self.assertEqual(store.count_comparison_results(), 1)
            results = store.list_comparison_results()
            self.assertEqual(results[0]["name_low"], "a.wav")
            self.assertEqual(results[0]["file_id_low"], ids[0])
            self.assertEqual(results[0]["file_id_high"], ids[1])
            self.assertIn("file_revision_low", results[0])
            self.assertIn("file_revision_high", results[0])
            self.assertAlmostEqual(results[0]["similarity_score"], 0.8)

    def test_minimum_similarity_filter_only_limits_displayed_results(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            indexed = store.upsert_audio_files([
                {"path": str(root / "a.wav"), "duration_seconds": 20.0},
                {"path": str(root / "b.wav"), "duration_seconds": 20.2},
                {"path": str(root / "c.wav"), "duration_seconds": 20.4},
                {"path": str(root / "d.wav"), "duration_seconds": 20.6},
            ])
            ids = [row["file_id"] for row in indexed]
            options = {
                "use_percent": False,
                "use_seconds": True,
                "max_seconds": 1.0,
                "combine": "AND",
            }
            store.enqueue_duration_candidates(ids, options, fingerprint_version="score-filter-v1")
            jobs = list(store.iter_pending_comparison_jobs(
                ids,
                candidate_version=store.comparison_version(options, "score-filter-v1"),
            ))
            self.assertEqual(len(jobs), 6)
            for job, score in zip(jobs, (0.8, 0.804, 0.805, 0.9, 0.999, 1.0)):
                store.save_comparison_result(
                    comparison_id=job["comparison_id"],
                    file_id_low=job["file_id_low"],
                    file_id_high=job["file_id_high"],
                    file_revision_low=job["file_revision_low"],
                    file_revision_high=job["file_revision_high"],
                    fingerprint_version="score-filter-v1",
                    similarity_score=score,
                    coverage_low=0.9,
                    coverage_high=0.9,
                    matched_landmarks=100,
                    alignment_offset_seconds=0.0,
                )

            all_results = store.list_comparison_results(
                fingerprint_version="score-filter-v1",
            )
            filtered = store.list_comparison_results(
                fingerprint_version="score-filter-v1",
                min_similarity_percent=80.5,
            )
            self.assertEqual(len(all_results), 6)
            self.assertEqual(len(filtered), 4)
            self.assertTrue(all(row["similarity_score"] >= 0.805 for row in filtered))
            # Filtering the view must not delete the saved results or their cache.
            self.assertEqual(store.count_comparison_results(), 6)
            self.assertEqual(store.count_comparison_jobs("completed"), 6)

    def test_completed_pair_cache_is_reused_across_candidate_filter_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            indexed = store.upsert_audio_files([
                {"path": str(root / "a.wav"), "duration_seconds": 20.0},
                {"path": str(root / "b.wav"), "duration_seconds": 20.5},
            ])
            ids = [row["file_id"] for row in indexed]
            first_filter = {
                "use_percent": False,
                "use_seconds": True,
                "max_seconds": 1.0,
                "combine": "AND",
            }
            inserted, _, _ = store.enqueue_duration_candidates(
                ids, first_filter, fingerprint_version="comparison-test-v1"
            )
            self.assertEqual(inserted, 1)
            job = next(store.iter_pending_comparison_jobs(
                ids,
                candidate_version=store.comparison_version(first_filter, "comparison-test-v1"),
            ))
            store.save_comparison_result(
                comparison_id=job["comparison_id"],
                file_id_low=job["file_id_low"],
                file_id_high=job["file_id_high"],
                file_revision_low=job["file_revision_low"],
                file_revision_high=job["file_revision_high"],
                fingerprint_version="comparison-test-v1",
                similarity_score=0.81,
                coverage_low=0.9,
                coverage_high=0.88,
                matched_landmarks=125,
                alignment_offset_seconds=0.2,
            )

            wider_filter = dict(first_filter, max_seconds=2.0)
            inserted_again, _, _ = store.enqueue_duration_candidates(
                ids, wider_filter, fingerprint_version="comparison-test-v1"
            )
            self.assertEqual(inserted_again, 0)
            self.assertEqual(list(store.iter_pending_comparison_jobs(
                ids,
                candidate_version=store.comparison_version(wider_filter, "comparison-test-v1"),
            )), [])

            # A modified source file or a changed algorithm version invalidates
            # the pair cache and allows a fresh comparison.
            changed = store.upsert_audio_files([{
                "path": str(root / "b.wav"),
                "size": 123,
                "mtime_ns": 10,
                "duration_seconds": 20.5,
            }])[0]
            self.assertGreater(changed["file_revision"], indexed[1]["file_revision"])
            self.assertEqual(store.enqueue_duration_candidates(
                ids, wider_filter, fingerprint_version="comparison-test-v1"
            )[0], 1)
            self.assertEqual(store.enqueue_duration_candidates(
                ids, wider_filter, fingerprint_version="comparison-test-v2"
            )[0], 1)

    def test_cached_pair_retires_pending_reservation_from_an_older_filter(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            indexed = store.upsert_audio_files([
                {"path": str(root / "a.wav"), "duration_seconds": 20.0},
                {"path": str(root / "b.wav"), "duration_seconds": 20.5},
            ])
            ids = [row["file_id"] for row in indexed]
            old_filter = {
                "use_percent": False, "use_seconds": True,
                "max_seconds": 1.0, "combine": "AND",
            }
            new_filter = dict(old_filter, max_seconds=2.0)

            self.assertEqual(store.enqueue_duration_candidates(
                ids, old_filter, fingerprint_version="pair-cache-v1"
            )[0], 1)
            old_version = store.comparison_version(old_filter, "pair-cache-v1")
            old_pending = next(store.iter_pending_comparison_jobs(
                ids, candidate_version=old_version
            ))

            self.assertEqual(store.enqueue_duration_candidates(
                ids, new_filter, fingerprint_version="pair-cache-v1"
            )[0], 1)
            new_version = store.comparison_version(new_filter, "pair-cache-v1")
            new_pending = next(store.iter_pending_comparison_jobs(
                ids, candidate_version=new_version
            ))
            store.save_comparison_result(
                comparison_id=new_pending["comparison_id"],
                file_id_low=new_pending["file_id_low"],
                file_id_high=new_pending["file_id_high"],
                file_revision_low=new_pending["file_revision_low"],
                file_revision_high=new_pending["file_revision_high"],
                fingerprint_version="pair-cache-v1",
                similarity_score=0.8,
                coverage_low=0.9,
                coverage_high=0.85,
                matched_landmarks=100,
                alignment_offset_seconds=0.0,
            )

            # Reapplying the old filter must not leave its stale pending job
            # available for a second comparison.
            self.assertEqual(store.enqueue_duration_candidates(
                ids, old_filter, fingerprint_version="pair-cache-v1"
            )[0], 0)
            self.assertEqual(store.count_comparison_jobs("pending"), 0)
            self.assertEqual(list(store.iter_pending_comparison_jobs(
                ids, candidate_version=old_version
            )), [])
            self.assertEqual(store.count_comparison_jobs("cancelled"), 1)

    def test_completed_comparison_results_are_backfilled_into_cache(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "audio_index.sqlite3"
            store = AudioIndexStore(database)
            indexed = store.upsert_audio_files([
                {"path": str(root / "old_a.wav"), "duration_seconds": 12.0},
                {"path": str(root / "old_b.wav"), "duration_seconds": 12.2},
            ])
            ids = [row["file_id"] for row in indexed]
            options = {
                "use_percent": False,
                "use_seconds": True,
                "max_seconds": 1.0,
                "combine": "AND",
            }
            store.enqueue_duration_candidates(ids, options, fingerprint_version="legacy-fp")
            job = next(store.iter_pending_comparison_jobs(
                ids, candidate_version=store.comparison_version(options, "legacy-fp")
            ))
            store.save_comparison_result(
                comparison_id=job["comparison_id"],
                file_id_low=job["file_id_low"],
                file_id_high=job["file_id_high"],
                file_revision_low=job["file_revision_low"],
                file_revision_high=job["file_revision_high"],
                fingerprint_version="legacy-fp",
                similarity_score=0.72,
                coverage_low=0.8,
                coverage_high=0.79,
                matched_landmarks=90,
                alignment_offset_seconds=0.0,
            )

            # Simulate an older database with results but no cache table.
            connection = sqlite3.connect(str(database))
            try:
                connection.execute("DROP TABLE comparison_cache")
                connection.commit()
            finally:
                connection.close()
            reopened = AudioIndexStore(database)
            changed_filter = dict(options, max_seconds=3.0)
            self.assertEqual(reopened.enqueue_duration_candidates(
                ids, changed_filter, fingerprint_version="legacy-fp"
            )[0], 0)

    def test_candidate_reservations_change_when_fingerprint_version_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            indexed = store.upsert_audio_files([
                {"path": str(root / "a.wav"), "duration_seconds": 20.0},
                {"path": str(root / "b.wav"), "duration_seconds": 20.5},
            ])
            ids = [row["file_id"] for row in indexed]
            options = {
                "use_percent": False,
                "use_seconds": True,
                "max_seconds": 1.0,
                "combine": "AND",
            }
            self.assertEqual(store.enqueue_duration_candidates(
                ids, options, fingerprint_version="fingerprint-v1"
            )[0], 1)
            self.assertEqual(store.enqueue_duration_candidates(
                ids, options, fingerprint_version="fingerprint-v2"
            )[0], 1)
            self.assertEqual(store.count_comparison_jobs(), 2)

    def test_cache_invalidation_options_are_independent_and_preserve_cached_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            path = root / "cache.wav"
            initial = store.upsert_audio_files([{
                "path": str(path), "size": 100, "mtime_ns": 100,
                "duration_seconds": 50.0,
            }])[0]

            size_change_ignored = store.upsert_audio_files([{
                "path": str(path), "size": 200, "mtime_ns": 100,
                "duration_seconds": 50.0,
            }], recompute_when_size_changes=False, recompute_when_mtime_changes=True)[0]
            self.assertEqual(size_change_ignored["file_revision"], initial["file_revision"])
            self.assertEqual(store.get_record(path)["size_bytes"], 100)

            mtime_change_detected = store.upsert_audio_files([{
                "path": str(path), "size": 200, "mtime_ns": 200,
                "duration_seconds": 50.0,
            }], recompute_when_size_changes=False, recompute_when_mtime_changes=True)[0]
            self.assertEqual(mtime_change_detected["file_revision"], initial["file_revision"] + 1)
            self.assertEqual(store.get_record(path)["size_bytes"], 100)
            self.assertEqual(store.get_record(path)["mtime_ns"], 200)

            size_change_detected = store.upsert_audio_files([{
                "path": str(path), "size": 250, "mtime_ns": 200,
                "duration_seconds": 50.0,
            }], recompute_when_size_changes=True, recompute_when_mtime_changes=False)[0]
            self.assertEqual(size_change_detected["file_revision"], initial["file_revision"] + 2)
            self.assertEqual(store.get_record(path)["size_bytes"], 250)
            self.assertEqual(store.get_record(path)["mtime_ns"], 200)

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


    def test_remove_comparison_jobs_keeps_audio_files_indexed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            indexed = store.upsert_audio_files([
                {"path": str(root / "first.wav"), "duration_seconds": 20.0},
                {"path": str(root / "second.wav"), "duration_seconds": 20.5},
            ])
            ids = [row["file_id"] for row in indexed]
            options = {"use_percent": False, "use_seconds": False, "combine": "AND"}
            version = store.comparison_version(options, "test-fingerprint")
            inserted, _, _ = store.enqueue_duration_candidates(
                ids, options, fingerprint_version="test-fingerprint"
            )
            self.assertEqual(inserted, 1)
            job = next(store.iter_pending_comparison_jobs(ids, candidate_version=version))
            store.save_comparison_result(
                comparison_id=job["comparison_id"],
                file_id_low=job["file_id_low"],
                file_id_high=job["file_id_high"],
                file_revision_low=job["file_revision_low"],
                file_revision_high=job["file_revision_high"],
                fingerprint_version="test-fingerprint",
                similarity_score=0.8,
                coverage_low=0.9,
                coverage_high=0.85,
                matched_landmarks=50,
                alignment_offset_seconds=0.0,
            )
            self.assertEqual(store.delete_comparison_jobs([job["comparison_id"]]), 1)
            self.assertEqual(store.count_comparison_jobs(), 0)
            self.assertEqual(store.count_comparison_results(), 0)
            self.assertEqual(store.count_files(), 2)
            self.assertIsNotNone(store.get_record(root / "first.wav"))

    def test_delete_audio_files_by_paths_cascades_comparisons_but_keeps_other_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = AudioIndexStore(root / "audio_index.sqlite3")
            indexed = store.upsert_audio_files([
                {"path": str(root / "first.wav"), "duration_seconds": 20.0},
                {"path": str(root / "second.wav"), "duration_seconds": 20.5},
                {"path": str(root / "third.wav"), "duration_seconds": 21.0},
            ])
            ids = [row["file_id"] for row in indexed]
            options = {"use_percent": False, "use_seconds": False, "combine": "AND"}
            version = store.comparison_version(options, "test-fingerprint")
            store.enqueue_duration_candidates(
                ids[:2], options, fingerprint_version="test-fingerprint"
            )
            job = next(store.iter_pending_comparison_jobs(ids[:2], candidate_version=version))
            store.save_comparison_result(
                comparison_id=job["comparison_id"],
                file_id_low=job["file_id_low"],
                file_id_high=job["file_id_high"],
                file_revision_low=job["file_revision_low"],
                file_revision_high=job["file_revision_high"],
                fingerprint_version="test-fingerprint",
                similarity_score=0.8,
                coverage_low=0.9,
                coverage_high=0.85,
                matched_landmarks=50,
                alignment_offset_seconds=0.0,
            )
            removed_ids = store.delete_audio_files_by_paths([root / "first.wav"])
            self.assertEqual(removed_ids, {ids[0]})
            self.assertEqual(store.count_files(), 2)
            self.assertEqual(store.count_comparison_jobs(), 0)
            self.assertEqual(store.count_comparison_results(), 0)
            self.assertIsNone(store.get_record(root / "first.wav"))
            self.assertIsNotNone(store.get_record(root / "second.wav"))
            self.assertIsNotNone(store.get_record(root / "third.wav"))

if __name__ == "__main__":
    unittest.main()
