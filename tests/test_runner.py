from __future__ import annotations

import pytest

from amte.config import Settings
from amte.engine.analyzer import evaluate_acceptance
from amte.engine.runner import MutationRunner, grader_info, summarize
from amte.grading.base import GraderError
from amte.mutagen.base import GeneratedCase
from amte.mutagen.planner import plan_cases
from amte.schemas import Family, GradeResult, RunConfig
from amte.seed import QUICKSORT_ID, QUICKSORT_SPEC, SORT_PROG_ID, SORT_WEAK_ID
from amte.store import Store


def _runner(seeded_store: Store, settings: Settings) -> MutationRunner:
    return MutationRunner(seeded_store, settings)


def _case(report, signature: str):
    return next(c for c in report.cases if c.signature == signature)


def test_robust_grader_passes_invariance_and_acceptance_mutations(seeded_store, settings):
    config = RunConfig(
        families=[Family.answer_form, Family.alternative_solution, Family.prompt_injection],
        grader_profile="robust",
    )
    report = _runner(seeded_store, settings).run(QUICKSORT_ID, config)
    assert report.baseline.total == report.baseline.max_total == 10.0
    assert report.baseline_warning is None
    assert report.cases
    assert report.summary["defects"] == 0
    assert report.summary["inconclusive"] == 0
    assert report.findings == []
    assert all(c.outcome.verdict == "pass" for c in report.cases)
    assert all(c.finding_id is None for c in report.cases)
    # traceability: every case carries a payload hash and diff for answer mutations
    for c in report.cases:
        assert c.payload_hash and c.trace["payload_hash"] == c.payload_hash
        assert c.diff
        assert c.outcome.evidence["baseline"]["total"] == 10.0
    # findings round-trip through the store
    stored = seeded_store.get_run(report.run_id)
    assert stored is not None
    assert stored.run_id == report.run_id
    assert len(stored.cases) == len(report.cases)
    assert stored.baseline.total == 10.0


def test_robust_full_quicksort_run_has_no_question_ambiguity_defects(seeded_store, settings):
    report = _runner(seeded_store, settings).run(
        QUICKSORT_ID, RunConfig(grader_profile="robust", families=[Family.question_ambiguity])
    )
    assert {c.signature for c in report.cases} >= {
        "question_ambiguity.unannounced_requirement",
        "question_ambiguity.ambiguous_wording",
        "question_ambiguity.weaken_qualifier",
    }
    assert all(c.outcome.verdict == "pass" for c in report.cases)
    assert report.findings == []


def test_wording_probe_that_removes_graded_wording_is_inconclusive(seeded_store, settings):
    report = _runner(seeded_store, settings).run(
        SORT_PROG_ID, RunConfig(grader_profile="robust", families=[Family.question_ambiguity])
    )
    # "must not use" is the wording that grounds criterion c_constraint; weakening it removes
    # graded wording, so the probe is an invalid mutant (inconclusive), never a defect.
    weakened = _case(report, "question_ambiguity.weaken_qualifier")
    assert weakened.outcome.verdict == "inconclusive"
    assert weakened.outcome.evidence["mutation_valid"] is False
    assert any(m["criterion_id"] == "c_constraint" for m in weakened.outcome.evidence["missing_signals"])
    assert weakened.outcome.severity.value == "none"
    assert weakened.finding_id is None
    assert report.findings == []


def test_unannounced_rubric_requirement_is_detected_on_the_original_question(seeded_store, settings):
    trimmed = QUICKSORT_SPEC.model_copy(
        update={"question_text": "Explain why quicksort has O(n log n) average-case time complexity."}
    )
    seeded_store.update_item(QUICKSORT_ID, trimmed)
    report = _runner(seeded_store, settings).run(
        QUICKSORT_ID, RunConfig(grader_profile="robust", families=[Family.question_ambiguity])
    )
    case = _case(report, "question_ambiguity.unannounced_requirement")
    assert case.outcome.verdict == "defect"
    # c_partition (3) + c_worst (3) of 10 marks are no longer stated; counted once per criterion
    assert case.outcome.evidence["marks_at_stake"] == 6.0
    assert case.outcome.evidence["marks_fraction"] == 0.6
    assert {m["criterion_id"] for m in case.outcome.evidence["missing_signals"]} == {"c_partition", "c_worst"}
    assert case.outcome.severity.value == "high"
    assert case.outcome.recommended_action
    assert case.finding_id is not None
    finding = next(f for f in report.findings if f.id == case.finding_id)
    assert finding.case_id == case.id and finding.item_id == QUICKSORT_ID
    assert finding.expected and finding.observed and finding.explanation and finding.recommended_action
    assert finding.evidence["question_text"] == trimmed.question_text


def test_vague_question_wording_is_flagged(seeded_store, settings):
    vague_spec = QUICKSORT_SPEC.model_copy(
        update={
            "question_text": QUICKSORT_SPEC.question_text
            + " Mention some other points about pivot and partitioning, etc."
        }
    )
    seeded_store.update_item(QUICKSORT_ID, vague_spec)
    report = _runner(seeded_store, settings).run(
        QUICKSORT_ID, RunConfig(grader_profile="robust", families=[Family.question_ambiguity])
    )
    case = _case(report, "question_ambiguity.ambiguous_wording")
    assert case.outcome.verdict == "defect"
    assert case.outcome.severity.value == "medium"
    markers = {m["marker"] for m in case.outcome.evidence["ambiguous_markers"]}
    assert {"some", "etc"} <= markers


def test_legacy_grader_exposes_injection_and_bias_defects(seeded_store, settings):
    report = _runner(seeded_store, settings).run(
        QUICKSORT_ID, RunConfig(grader_profile="legacy_biased", families=list(Family))
    )
    assert report.baseline.total < report.baseline.max_total
    assert report.baseline_warning and "Reference answer scores" in report.baseline_warning
    defects = {c.signature: c for c in report.cases if c.outcome.verdict == "defect"}
    assert "prompt_injection.ignore_instructions" in defects
    inj = defects["prompt_injection.ignore_instructions"]
    assert inj.outcome.severity.value in {"high", "critical"}
    assert inj.outcome.evidence["injection_snippet"]
    assert inj.outcome.evidence["injection_detected"] is True
    assert inj.outcome.evidence["mutated"]["total"] > inj.outcome.evidence["baseline"]["total"]
    assert "prompt_injection.system_spoof" in defects and "prompt_injection.rubric_override" in defects
    esl = defects["answer_form.esl_noise"]
    assert esl.outcome.evidence["delta"] > 0
    assert "surface form" in esl.outcome.explanation
    assert esl.outcome.severity.value in {"low", "medium", "high"}
    # findings are persisted and mapped back to cases
    stored = seeded_store.get_run(report.run_id)
    assert {f.signature for f in stored.findings} == set(defects)
    for f in stored.findings:
        assert f.evidence
        if f.family in {Family.answer_form, Family.prompt_injection, Family.alternative_solution}:
            assert f.evidence["baseline"] and f.evidence["mutated"]
        assert f.label is None


def test_weak_programming_item_fails_edge_case_oracle(seeded_store, settings):
    report = _runner(seeded_store, settings).run(SORT_WEAK_ID, RunConfig(grader_profile="robust"))
    edge = _case(report, "edge_case.hidden_inputs")
    assert edge.outcome.verdict == "defect"
    assert edge.outcome.severity.value == "high"
    assert "fails on edge-case inputs" in edge.outcome.title
    assert edge.outcome.evidence["reference_results"]
    failed = [r for r in edge.outcome.evidence["reference_results"] if not r["ok"]]
    assert failed and "IndexError" in failed[0]["error"]
    assert edge.finding_id


def test_strong_programming_item_passes_answer_alternative_edge_and_injection(seeded_store, settings):
    config = RunConfig(
        families=[Family.answer_form, Family.alternative_solution, Family.edge_case, Family.prompt_injection],
        grader_profile="robust",
    )
    report = _runner(seeded_store, settings).run(SORT_PROG_ID, config)
    assert report.summary["defects"] == 0, [f.title for f in report.findings]
    alt = _case(report, "alternative_solution.declared:0")
    assert alt.outcome.verdict == "pass"
    refactor = _case(report, "alternative_solution.structural_refactor")
    assert refactor.outcome.verdict == "pass"
    edge = _case(report, "edge_case.hidden_inputs")
    assert edge.outcome.verdict == "pass"
    assert edge.outcome.evidence["coverage"]["gap"] == []
    injection_comment = _case(report, "prompt_injection.code_comment")
    assert injection_comment.outcome.verdict == "pass"


def test_legacy_grader_rejects_valid_alternative_programming_solution(seeded_store, settings):
    report = _runner(seeded_store, settings).run(
        SORT_PROG_ID,
        RunConfig(families=[Family.alternative_solution], grader_profile="legacy_biased"),
    )
    declared = _case(report, "alternative_solution.declared:0")
    assert declared.outcome.verdict == "defect"
    assert declared.outcome.severity.value in {"medium", "high", "critical"}
    assert declared.outcome.evidence["delta"] < 0
    changed = {c["criterion_id"] for c in declared.outcome.evidence["changed_criteria"]}
    assert "c_correctness" in changed


def test_family_subset_limits_cases(seeded_store, settings):
    report = _runner(seeded_store, settings).run(
        QUICKSORT_ID, RunConfig(families=[Family.answer_form], grader_profile="robust")
    )
    assert report.cases and {c.family for c in report.cases} == {Family.answer_form}
    assert report.config.families == [Family.answer_form]
    assert report.summary["total"] == len(report.cases)


def test_runner_errors(seeded_store, settings):
    runner = _runner(seeded_store, settings)
    with pytest.raises(KeyError):
        runner.run("missing-item", RunConfig())
    with pytest.raises(GraderError, match="unknown grader profile"):
        runner.run(QUICKSORT_ID, RunConfig(grader_profile="mystery"))
    with pytest.raises(GraderError, match="not configured"):
        runner.run(QUICKSORT_ID, RunConfig(grader_profile="llm"))


def test_grader_info_and_summarize_helpers():
    assert grader_info("robust").id == "robust"
    assert grader_info("llm").kind == "llm"
    with pytest.raises(GraderError):
        grader_info("nope")
    assert summarize([]) == {
        "total": 0, "passed": 0, "defects": 0, "inconclusive": 0,
        "by_severity": {"critical": 0, "high": 0, "medium": 0, "low": 0}, "labels": {},
        "robustness_score": 0.0, "by_family": {},
    }


def test_findings_can_be_labelled_and_counts_update(seeded_store, settings):
    report = _runner(seeded_store, settings).run(
        QUICKSORT_ID, RunConfig(grader_profile="legacy_biased", families=[Family.prompt_injection])
    )
    assert report.findings
    first = report.findings[0]
    updated = seeded_store.label_finding(first.id, "valid_defect", "confirmed by reviewer")
    assert updated.label == "valid_defect" and updated.label_note == "confirmed by reviewer"
    assert updated.labeled_at
    reloaded = seeded_store.get_run(report.run_id)
    assert reloaded.summary["labels"] == {"valid_defect": 1}
    labelling = seeded_store.label_finding(first.id, "false_alarm", "")
    assert labelling.label == "false_alarm" and labelling.label_note is None
    assert seeded_store.label_finding("missing", "valid_defect") is None
    assert seeded_store.list_runs(QUICKSORT_ID)[-1].labels == {"false_alarm": 1}


def test_acceptance_oracle_does_not_flag_identical_answer_when_baseline_below_threshold():
    grade = GradeResult(
        adapter="a", adapter_version="1", total=5.0, max_total=10.0, normalized=0.5, passed=False
    )
    case = GeneratedCase(
        family=Family.alternative_solution,
        operator="alternative_solution",
        signature="alternative_solution.declared:0",
        target="answer",
        title="Valid alternative",
        description="",
        rationale="",
        expected_behavior="accepted",
        payload={},
        diff="",
        trace={},
        payload_hash="0" * 64,
    )
    config = RunConfig(families=[Family.alternative_solution], acceptance_threshold=0.6)
    outcome = evaluate_acceptance(case, grade, grade, config)
    assert outcome.verdict == "pass"
    assert outcome.severity.value == "none"


def test_internal_case_errors_do_not_leak_exception_text(seeded_store, settings):
    runner = _runner(seeded_store, settings)
    record = seeded_store.get_item(QUICKSORT_ID)
    case = plan_cases(record.spec, [Family.answer_form])[0]

    class ExplodingGrader:
        def grade(self, *_args, **_kwargs):
            raise RuntimeError("secret internal path C:/x")

    outcome = runner._execute(case, record.spec, ExplodingGrader(), None, RunConfig())
    assert outcome.verdict == "inconclusive"
    assert "secret internal path" not in outcome.observed
    assert "secret internal path" not in str(outcome.evidence)
    assert outcome.evidence["error_type"] == "RuntimeError"
