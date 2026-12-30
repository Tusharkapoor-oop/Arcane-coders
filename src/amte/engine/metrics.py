"""Faculty-review precision metrics aggregated across stored runs."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from amte.schemas import LabelMetrics, MetricBucket
from amte.store import Store

_REVIEWED_LABELS = ("valid_defect", "acceptable_variation", "false_alarm")


def _precision(bucket: MetricBucket) -> float | None:
    reviewed = bucket.valid_defect + bucket.acceptable_variation + bucket.false_alarm
    if not reviewed:
        return None
    return round(bucket.valid_defect / reviewed, 3)


def _bucket(rows: Iterable[dict[str, Any]]) -> MetricBucket:
    bucket = MetricBucket()
    for row in rows:
        bucket.findings += 1
        label = row.get("label")
        if label in _REVIEWED_LABELS:
            bucket.labelled += 1
            setattr(bucket, label, getattr(bucket, label) + 1)
        else:
            bucket.unlabelled += 1
    bucket.precision = _precision(bucket)
    return bucket


def _merge(buckets: Iterable[MetricBucket]) -> MetricBucket:
    merged = MetricBucket()
    for bucket in buckets:
        merged.findings += bucket.findings
        merged.labelled += bucket.labelled
        merged.unlabelled += bucket.unlabelled
        merged.valid_defect += bucket.valid_defect
        merged.acceptable_variation += bucket.acceptable_variation
        merged.false_alarm += bucket.false_alarm
    merged.precision = _precision(merged)
    return merged


def compute_label_metrics(store: Store) -> LabelMetrics:
    rows = store.finding_label_rows()
    by_family: dict[str, MetricBucket] = {}
    by_grader: dict[str, MetricBucket] = {}
    for family in sorted({r["family"] for r in rows}):
        by_family[family] = _bucket(r for r in rows if r["family"] == family)
    for grader in sorted({r["grader_profile"] for r in rows}):
        by_grader[grader] = _bucket(r for r in rows if r["grader_profile"] == grader)
    overall = _merge(by_family.values())
    return LabelMetrics(
        findings=overall.findings,
        labelled=overall.labelled,
        unlabelled=overall.unlabelled,
        valid_defect=overall.valid_defect,
        acceptable_variation=overall.acceptable_variation,
        false_alarm=overall.false_alarm,
        precision=overall.precision,
        by_family=by_family,
        by_grader=by_grader,
    )
