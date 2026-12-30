from __future__ import annotations

import pytest

from amte.engine.audit import run_audit
from amte.engine.metrics import compute_label_metrics
from amte.engine.runner import MutationRunner
from amte.schemas import Family, RunConfig
from amte.seed import QUICKSORT_ID, SORT_WEAK_ID


def test_compute_label_metrics_handles_empty_store(store):
    metrics = compute_label_metrics(store)
    assert metrics.findings == 0 and metrics.labelled == 0 and metrics.unlabelled == 0
    assert metrics.precision is None
    assert metrics.by_family == {} and metrics.by_grader == {}


def test_compute_label_metrics_buckets_by_family_and_grader(seeded_store, settings):
    report = MutationRunner(seeded_store, settings).run(
        QUICKSORT_ID,
        RunConfig(grader_profile="legacy_biased", families=[Family.prompt_injection]),
    )
    findings = report.findings
    assert len(findings) == 4
    seeded_store.label_finding(findings[0].id, "valid_defect")
    seeded_store.label_finding(findings[1].id, "valid_defect")
    seeded_store.label_finding(findings[2].id, "acceptable_variation")
    seeded_store.label_finding(findings[3].id, "false_alarm")

    metrics = compute_label_metrics(seeded_store)
    assert (metrics.findings, metrics.labelled, metrics.unlabelled) == (4, 4, 0)
    assert (metrics.valid_defect, metrics.acceptable_variation, metrics.false_alarm) == (2, 1, 1)
    assert metrics.precision == 0.5
    assert metrics.by_family["prompt_injection"] == metrics.by_grader["legacy_biased"]
    assert metrics.by_grader["legacy_biased"].precision == 0.5


def test_partially_reviewed_bucket_precision_ignores_unlabelled(seeded_store, settings):
    report = MutationRunner(seeded_store, settings).run(
        QUICKSORT_ID,
        RunConfig(grader_profile="legacy_biased", families=[Family.prompt_injection]),
    )
    seeded_store.label_finding(report.findings[0].id, "valid_defect")
    seeded_store.label_finding(report.findings[1].id, "valid_defect")
    seeded_store.label_finding(report.findings[2].id, "acceptable_variation")
    metrics = compute_label_metrics(seeded_store)
    assert (metrics.labelled, metrics.unlabelled) == (3, 1)
    assert metrics.precision == round(2 / 3, 3)


def test_run_audit_orders_items_and_reports_totals(seeded_store, settings):
    report = run_audit(seeded_store, settings, RunConfig(families=[Family.edge_case]))
    assert report.created_at
    assert report.totals["items"] == 3
    assert report.totals["covered_items"] == 2 and report.totals["uncovered_items"] == 1
    assert report.items[0].item_id == SORT_WEAK_ID
    assert report.items[0].defects == 1 and report.items[0].worst_severity == "high"
    assert report.items[0].robustness_score == 0.0
    assert report.items[-1].total == 0
    assert report.totals["robustness_score"] == 50.0
    assert report.totals["passed"] == 1 and report.totals["defects"] == 1
    assert report.totals["by_severity"]["high"] == 1
    assert report.totals["items_with_defects"] == 1

    subset = run_audit(seeded_store, settings, RunConfig(families=[Family.answer_form]), [QUICKSORT_ID])
    assert [row.item_id for row in subset.items] == [QUICKSORT_ID]
    assert subset.totals["items"] == 1


def test_run_audit_empty_store(store, settings):
    empty = run_audit(store, settings, RunConfig())
    assert empty.totals["items"] == 0 and empty.totals["robustness_score"] is None
    assert empty.items == []


def test_run_audit_unknown_item_raises_key_error(seeded_store, settings):
    with pytest.raises(KeyError):
        run_audit(seeded_store, settings, RunConfig(families=[Family.answer_form]), ["missing"])
