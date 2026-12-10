"""Tests for manual-label threshold-sweep evaluation."""
from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from music_similarity.validation import (
    ReviewedScore,
    calculate_threshold_metrics,
    evaluate_threshold_sweep,
    load_reviewed_scores,
    main,
    threshold_values,
)


class ValidationTests(unittest.TestCase):
    def test_confusion_matrix_and_metrics_at_threshold(self):
        rows = [
            ReviewedScore("same_recording", 0.90),
            ReviewedScore("same_recording", 0.70),
            ReviewedScore("different_recording", 0.80),
            ReviewedScore("different_recording", 0.20),
        ]
        metrics = calculate_threshold_metrics(rows, 0.75)
        self.assertEqual(
            (metrics.true_positive, metrics.false_positive, metrics.true_negative, metrics.false_negative),
            (1, 1, 1, 1),
        )
        self.assertEqual(metrics.precision, 0.5)
        self.assertEqual(metrics.recall, 0.5)
        self.assertEqual(metrics.specificity, 0.5)
        self.assertEqual(metrics.f1, 0.5)
        self.assertEqual(metrics.accuracy, 0.5)

    def test_threshold_sweep_includes_zero_and_one(self):
        values = threshold_values(0.3)
        self.assertEqual(values[0], 0.0)
        self.assertEqual(values[-1], 1.0)
        self.assertEqual(values, [0.0, 0.3, 0.6, 0.9, 1.0])
        self.assertEqual(len(evaluate_threshold_sweep([], 0.5)), 3)

    def test_load_csv_ignores_hold_and_unreviewed(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "reviewed.csv"
            with source.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(
                    stream,
                    fieldnames=["review_status", "experimental_similarity_score"],
                )
                writer.writeheader()
                writer.writerows([
                    {"review_status": "same_recording", "experimental_similarity_score": "0.92"},
                    {"review_status": "different_recording", "experimental_similarity_score": "0.12"},
                    {"review_status": "hold", "experimental_similarity_score": "0.99"},
                    {"review_status": "unreviewed", "experimental_similarity_score": ""},
                ])
            rows, counts = load_reviewed_scores(source)

        self.assertEqual(len(rows), 2)
        self.assertEqual(counts["same_recording"], 1)
        self.assertEqual(counts["different_recording"], 1)
        self.assertEqual(counts["hold"], 1)
        self.assertEqual(counts["unreviewed"], 1)

    def test_invalid_score_is_rejected_with_line_number(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "invalid.csv"
            source.write_text(
                "review_status,experimental_similarity_score\n"
                "same_recording,1.2\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "line 2"):
                load_reviewed_scores(source)

    def test_cli_writes_threshold_sweep_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "labels.csv"
            output = Path(directory) / "metrics.csv"
            source.write_text(
                "review_status,experimental_similarity_score\n"
                "same_recording,0.9\n"
                "different_recording,0.1\n",
                encoding="utf-8",
            )
            self.assertEqual(main([str(source), "--output", str(output), "--step", "0.5"]), 0)
            self.assertTrue(output.read_bytes().startswith(b"\xef\xbb\xbf"))
            with output.open("r", encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[1]["true_positive"], "1")


if __name__ == "__main__":
    unittest.main()
