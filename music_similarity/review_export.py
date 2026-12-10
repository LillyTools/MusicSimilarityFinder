"""CSV export for manually reviewed audio comparison results."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .database import AudioIndexStore


CSV_FIELDS = (
    "comparison_id",
    "path_a",
    "path_b",
    "review_status",
    "reviewed_at",
    "review_note",
    "experimental_similarity_score",
    "coverage_a",
    "coverage_b",
    "matched_landmarks",
    "alignment_offset_seconds",
    "fingerprint_version",
)


def export_reviewed_comparisons(
    store: AudioIndexStore,
    output_path: str | Path,
    *,
    include_hold: bool = True,
    batch_size: int = 500,
) -> int:
    """Stream reviewed comparisons to a UTF-8-BOM CSV and return the row count."""
    destination = Path(output_path)
    exported = 0
    with destination.open("w", encoding="utf-8-sig", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in store.iter_reviewed_comparison_results(
            batch_size=batch_size,
            include_hold=include_hold,
        ):
            writer.writerow({
                "comparison_id": row["comparison_id"],
                "path_a": row["path_a"],
                "path_b": row["path_b"],
                "review_status": row["review_status"],
                "reviewed_at": row["reviewed_at"],
                "review_note": row["review_note"],
                "experimental_similarity_score": row["similarity_score"],
                "coverage_a": row["coverage_low"],
                "coverage_b": row["coverage_high"],
                "matched_landmarks": row["matched_landmarks"],
                "alignment_offset_seconds": row["alignment_offset_seconds"],
                "fingerprint_version": row["fingerprint_version"],
            })
            exported += 1
    return exported
