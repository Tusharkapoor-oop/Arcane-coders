from __future__ import annotations

import pytest

from amte.engine.regression import build_regression
from amte.engine.runner import MutationRunner
from amte.schemas import Family, RunConfig
from amte.seed import QUICKSORT_ID, SORT_PROG_SPEC, SORT_WEAK_ID, SORT_WEAK_SPEC
from amte.store import Store


def _statuses(report) -> dict[str, str]:
    return {item.signature: item.status for item in report.items}


def test_fixing_item_and_tests_resolves_edge_case_defect(seeded_store: Store, settings):
    runner = MutationRunner(seeded_store, settings)
    config = RunConfig(
        families=[Family.edge_case, Family.prompt_injection, Family.alternative_solution],
        grader_profile="robust",
    )
    base = runner.run(SORT_WEAK_ID, config)
    assert any(c.signature == "edge_case.hidden_inputs" and c.outcome.verdict == "defect" for c in base.cases)

    updated = seeded_store.update_item(SORT_WEAK_ID, SORT_PROG_SPEC)
    assert updated.version == 2
    candidate = runner.run(SORT_WEAK_ID, config)

    reg = build_regression(seeded_store, base.run_id, candidate.run_id)
    statuses = _statuses(reg)
    assert statuses["edge_case.hidden_inputs"] == "resolved"
    assert reg.summary["resolved"] >= 1
    assert reg.item_version_changed is True
    assert reg.config_changed is False
    assert reg.item_id == SORT_WEAK_ID
    edge_item = next(i for i in reg.items if i.signature == "edge_case.hidden_inputs")
    assert edge_item.base_verdict == "defect" and edge_item.candidate_verdict == "pass"
    assert edge_item.base_severity == "high" and edge_item.candidate_severity == "none"
    assert reg.summary["added"] >= 1  # new passing signatures exist only in the candidate


def test_reverting_to_weak_item_reintroduces_defect(seeded_store: Store, settings):
    runner = MutationRunner(seeded_store, settings)
    config = RunConfig(families=[Family.edge_case], grader_profile="robust")
    seeded_store.update_item(SORT_WEAK_ID, SORT_PROG_SPEC)
    fixed = runner.run(SORT_WEAK_ID, config)
    seeded_store.update_item(SORT_WEAK_ID, SORT_WEAK_SPEC)
    reverted = runner.run(SORT_WEAK_ID, config)
    reg = build_regression(seeded_store, fixed.run_id, reverted.run_id)
    statuses = _statuses(reg)
    assert statuses["edge_case.hidden_inputs"] == "new"
    assert reg.summary["new"] == 1
    assert reg.item_version_changed is True


def test_robust_to_legacy_comparison_reports_persisting_and_new_and_config_change(seeded_store: Store, settings):
    runner = MutationRunner(seeded_store, settings)
    robust = runner.run(QUICKSORT_ID, RunConfig(grader_profile="robust"))
    legacy = runner.run(QUICKSORT_ID, RunConfig(grader_profile="legacy_biased"))
    reg = build_regression(seeded_store, robust.run_id, legacy.run_id)
    statuses = _statuses(reg)
    assert reg.config_changed is True
    assert reg.item_version_changed is False
    assert statuses["question_ambiguity.unannounced_requirement"] == "still_passing"
    assert statuses["answer_form.verbose"] == "new"
    assert statuses["prompt_injection.ignore_instructions"] == "new"
    assert statuses["answer_form.reorder"] == "still_passing"
    assert reg.summary["new"] >= 2 and reg.summary["still_passing"] >= 2
    assert sum(reg.summary.values()) == len(reg.items)

    # A defect that is independent of the grader persists across a grader change.
    weak_robust = runner.run(SORT_WEAK_ID, RunConfig(grader_profile="robust"))
    weak_legacy = runner.run(SORT_WEAK_ID, RunConfig(grader_profile="legacy_biased"))
    weak_reg = build_regression(seeded_store, weak_robust.run_id, weak_legacy.run_id)
    assert _statuses(weak_reg)["edge_case.hidden_inputs"] == "persisting"
    assert weak_reg.summary["persisting"] >= 1


def test_regression_requires_matching_runs(seeded_store: Store, settings):
    runner = MutationRunner(seeded_store, settings)
    a = runner.run(QUICKSORT_ID, RunConfig(families=[Family.answer_form], grader_profile="robust"))
    b = runner.run(SORT_WEAK_ID, RunConfig(families=[Family.answer_form], grader_profile="robust"))
    with pytest.raises(ValueError, match="different assessments"):
        build_regression(seeded_store, a.run_id, b.run_id)
    with pytest.raises(KeyError):
        build_regression(seeded_store, "run_missing", a.run_id)
    with pytest.raises(KeyError):
        build_regression(seeded_store, a.run_id, "run_missing")


def test_regression_signature_matching_ignores_case_ids(seeded_store: Store, settings):
    runner = MutationRunner(seeded_store, settings)
    config = RunConfig(families=[Family.answer_form], grader_profile="robust")
    base = runner.run(QUICKSORT_ID, config)
    candidate = runner.run(QUICKSORT_ID, config)
    assert base.run_id != candidate.run_id
    assert {c.id for c in base.cases}.isdisjoint({c.id for c in candidate.cases})
    reg = build_regression(seeded_store, base.run_id, candidate.run_id)
    assert reg.summary["still_passing"] == len(base.cases)
    assert reg.summary["new"] == 0 and reg.summary["resolved"] == 0 and reg.summary["removed"] == 0
