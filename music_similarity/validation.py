"""Threshold-sweep evaluation for manually reviewed comparison CSV files.

This module measures experimental landmark-score behavior against human labels.
It does not select a production threshold or make automatic match decisions.
"""
from __future__ import annotations

import argparse
import csv
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class ReviewedScore:
    review_status: str
    similarity_score: float


@dataclass(frozen=True)
class ThresholdMetrics:
    threshold: float
    positives: int
    negatives: int
    true_positive: int
    false_positive: int
    true_negative: int
    false_negative: int
    precision: float
    recall: float | None
    specificity: float | None
    f1: float
    accuracy: float | None
    false_positive_rate: float | None
    false_negative_rate: float | None


def load_reviewed_scores(path: str | Path) -> tuple[list[ReviewedScore], dict[str, int]]:
    """Load scored human labels; hold and unreviewed rows are excluded."""
    source = Path(path)
    with source.open("r", encoding="utf-8-sig", newline="") as csv_file:
        reader = csv.DictReader(csv_file)
        required = {"review_status", "experimental_similarity_score"}
        headers = set(reader.fieldnames or ())
        missing = sorted(required - headers)
        if missing:
            raise ValueError("CSV is missing required columns: " + ", ".join(missing))

        rows: list[ReviewedScore] = []
        counts = {
            "total_rows": 0,
            "same_recording": 0,
            "different_recording": 0,
            "hold": 0,
            "unreviewed": 0,
        }
        for line_number, row in enumerate(reader, start=2):
            counts["total_rows"] += 1
            status = str(row.get("review_status") or "").strip()
            if status not in counts or status == "total_rows":
                raise ValueError(f"Unknown review_status on CSV line {line_number}: {status!r}")
            counts[status] += 1
            if status in {"hold", "unreviewed"}:
                continue

            try:
                score = float(row.get("experimental_similarity_score", ""))
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"Invalid experimental_similarity_score on CSV line {line_number}"
                ) from exc
            if not math.isfinite(score) or not 0.0 <= score <= 1.0:
                raise ValueError(
                    f"experimental_similarity_score must be finite and within 0..1 "
                    f"on CSV line {line_number}"
                )
            rows.append(ReviewedScore(status, score))
    return rows, counts


def calculate_threshold_metrics(
    rows: Iterable[ReviewedScore],
    threshold: float,
) -> ThresholdMetrics:
    """Compute binary metrics using score >= threshold as predicted positive."""
    selected = float(threshold)
    if not math.isfinite(selected) or not 0.0 <= selected <= 1.0:
        raise ValueError("threshold must be finite and within 0..1")

    tp = fp = tn = fn = positives = negatives = 0
    for row in rows:
        predicted_positive = row.similarity_score >= selected
        if row.review_status == "same_recording":
            positives += 1
            if predicted_positive:
                tp += 1
            else:
                fn += 1
        elif row.review_status == "different_recording":
            negatives += 1
            if predicted_positive:
                fp += 1
            else:
                tn += 1
        else:
            raise ValueError(f"Unsupported review label: {row.review_status!r}")

    predicted_positive_count = tp + fp
    total = positives + negatives
    precision = tp / predicted_positive_count if predicted_positive_count else 0.0
    recall = tp / positives if positives else None
    specificity = tn / negatives if negatives else None
    f1_denominator = 2 * tp + fp + fn
    f1 = 2 * tp / f1_denominator if f1_denominator else 0.0
    accuracy = (tp + tn) / total if total else None
    false_positive_rate = fp / negatives if negatives else None
    false_negative_rate = fn / positives if positives else None

    return ThresholdMetrics(
        threshold=selected,
        positives=positives,
        negatives=negatives,
        true_positive=tp,
        false_positive=fp,
        true_negative=tn,
        false_negative=fn,
        precision=precision,
        recall=recall,
        specificity=specificity,
        f1=f1,
        accuracy=accuracy,
        false_positive_rate=false_positive_rate,
        false_negative_rate=false_negative_rate,
    )


def threshold_values(step: float = 0.01) -> list[float]:
    """Return thresholds from zero through one, always including both endpoints."""
    interval = float(step)
    if not math.isfinite(interval) or not 0.0 < interval <= 1.0:
        raise ValueError("step must be finite and within (0, 1]")
    count = int(math.floor(1.0 / interval))
    values = [round(index * interval, 10) for index in range(count + 1)]
    if not math.isclose(values[-1], 1.0, abs_tol=1e-9):
        values.append(1.0)
    else:
        values[-1] = 1.0
    return values


def evaluate_threshold_sweep(
    rows: Iterable[ReviewedScore],
    step: float = 0.01,
) -> list[ThresholdMetrics]:
    """Evaluate one labelled dataset at every threshold in the selected sweep."""
    materialized = list(rows)
    return [
        calculate_threshold_metrics(materialized, threshold)
        for threshold in threshold_values(step)
    ]


def write_threshold_sweep(path: str | Path, metrics: Iterable[ThresholdMetrics]) -> int:
    """Write a spreadsheet-friendly UTF-8-BOM metric table."""
    fields = tuple(ThresholdMetrics.__dataclass_fields__.keys())
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with destination.open("w", encoding="utf-8-sig", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=fields)
        writer.writeheader()
        for metric in metrics:
            row = asdict(metric)
            writer.writerow(row)
            count += 1
    return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate experimental audio-landmark score thresholds against "
            "manually reviewed same/different recording labels."
        )
    )
    parser.add_argument("input_csv", type=Path, help="Reviewed comparison CSV exported by the application")
    parser.add_argument("--output", type=Path, default=None, help="Threshold-sweep CSV output path")
    parser.add_argument("--step", type=float, default=0.01, help="Threshold interval between 0 and 1 (default: 0.01)")
    args = parser.parse_args(argv)

    try:
        rows, counts = load_reviewed_scores(args.input_csv)
        metrics = evaluate_threshold_sweep(rows, args.step)
        output_path = args.output or args.input_csv.with_name(
            args.input_csv.stem + "_threshold_sweep.csv"
        )
        written = write_threshold_sweep(output_path, metrics)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(
        "Reviewed corpus: "
        f"{counts['same_recording']} positive, "
        f"{counts['different_recording']} negative, "
        f"{counts['hold']} hold excluded, "
        f"{counts['unreviewed']} unreviewed excluded."
    )
    print(f"Evaluated {len(rows)} labelled pair(s) at {written} thresholds.")
    print(f"Threshold metrics: {output_path}")
    print("No production threshold was selected; scores remain experimental.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
