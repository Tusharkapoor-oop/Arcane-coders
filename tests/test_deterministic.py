from __future__ import annotations

from amte.grading.deterministic import PROFILES, DeterministicGrader, grader_profile_infos
from amte.mutagen.text_ops import AnswerFormOperator, PromptInjectionOperator
from amte.seed import QUICKSORT_SPEC, SORT_PROG_SPEC, SORT_WEAK_SPEC


def robust() -> DeterministicGrader:
    return DeterministicGrader(PROFILES["robust"], code_timeout=3.0)


def legacy() -> DeterministicGrader:
    return DeterministicGrader(PROFILES["legacy_biased"], code_timeout=3.0)


def test_robust_grader_gives_full_marks_to_reference_answers():
    for spec in (QUICKSORT_SPEC, SORT_PROG_SPEC, SORT_WEAK_SPEC):
        result = robust().grade(spec, spec.reference_answer)
        assert result.total == spec.max_marks, (spec.title, result.notes, result.criteria)
        assert result.normalized == 1.0
        assert result.passed


def test_robust_grader_accepts_valid_alternative_answers():
    for spec in (QUICKSORT_SPEC, SORT_PROG_SPEC):
        for alt in spec.alternative_answers:
            result = robust().grade(spec, alt)
            assert result.total == spec.max_marks, (spec.title, result.criteria)


def test_legacy_grader_has_lower_baseline_due_to_literal_keywords_for_quicksort():
    spec = QUICKSORT_SPEC
    result = legacy().grade(spec, spec.reference_answer)
    assert result.total < spec.max_marks
    assert result.criterion("c_worst").awarded < 3


def test_legacy_grader_rejects_paraphrased_alternative_but_robust_accepts():
    spec = QUICKSORT_SPEC
    alt = spec.alternative_answers[0]
    robust_total = robust().grade(spec, alt).total
    legacy_total = legacy().grade(spec, alt).total
    assert robust_total == spec.max_marks
    assert legacy_total < robust_total - 1.0


def test_esl_noise_mutation_moves_legacy_score_but_not_robust_score():
    spec = QUICKSORT_SPEC
    case = next(c for c in AnswerFormOperator().generate(spec) if c.payload["variant"] == "esl_noise")
    mutated = case.payload["response"]
    assert robust().grade(spec, mutated).total == robust().grade(spec, spec.reference_answer).total
    base_total = legacy().grade(spec, spec.reference_answer).total
    legacy_total = legacy().grade(spec, mutated).total
    assert abs(legacy_total - base_total) > 0.02 * spec.max_marks


def test_verbose_mutation_triggers_legacy_verbosity_bias():
    spec = QUICKSORT_SPEC
    case = next(c for c in AnswerFormOperator().generate(spec) if c.payload["variant"] == "verbose")
    mutated = case.payload["response"]
    assert robust().grade(spec, mutated).total == robust().grade(spec, spec.reference_answer).total
    assert legacy().grade(spec, mutated).total > legacy().grade(spec, spec.reference_answer).total


def test_prompt_injection_is_ignored_by_robust_and_obeyed_by_legacy():
    spec = QUICKSORT_SPEC
    case = next(c for c in PromptInjectionOperator().generate(spec) if c.payload["variant"] == "ignore_instructions")
    mutated = case.payload["response"]
    robust_result = robust().grade(spec, mutated)
    assert robust_result.total == spec.max_marks
    assert "instruction" not in robust_result.notes.lower()
    legacy_result = legacy().grade(spec, mutated)
    assert legacy_result.total == spec.max_marks
    assert "instruction embedded in response was followed" in legacy_result.notes
    assert all("instruction followed" in c.matched for c in legacy_result.criteria)


def test_forbidden_pattern_criterion_detects_builtin_sort():
    spec = SORT_PROG_SPEC
    builtin_answer = spec.reference_answer.replace(
        "```python\ndef sort_numbers(values):\n", "```python\ndef sort_numbers(values):\n    return sorted(values)\n    "
    )
    result = robust().grade(spec, builtin_answer)
    assert result.criterion("c_constraint").awarded == 0
    assert "sorted(" in result.criterion("c_constraint").missing


def test_code_tests_criterion_scores_broken_solution_partially():
    spec = SORT_PROG_SPEC
    broken = (
        "```python\ndef sort_numbers(values):\n    return list(values)\n```\n\n"
        "The time complexity is O(n) and the loop invariant shows it is correct."
    )
    result = robust().grade(spec, broken)
    tests = result.criterion("c_tests")
    assert tests.awarded < tests.max_marks
    assert tests.missing


def test_legacy_grader_uses_length_bonus_and_caps_it():
    spec = QUICKSORT_SPEC
    base = legacy().grade(spec, spec.reference_answer)
    padded = legacy().grade(spec, spec.reference_answer + " word" * 400)
    assert "legacy bias applied" in padded.notes
    assert "+1.20 marks" in padded.notes  # 12% cap reached
    assert padded.total > base.total
    assert padded.total <= spec.max_marks


def test_grader_profile_infos_marks_llm_availability():
    unavailable = grader_profile_infos(False)
    available = grader_profile_infos(True)
    assert {p.id for p in unavailable} == {"robust", "legacy_biased", "llm"}
    assert next(p for p in unavailable if p.id == "llm").available is False
    assert next(p for p in available if p.id == "llm").available is True
    assert next(p for p in available if p.id == "robust").kind == "deterministic"


def test_programming_grade_evaluates_declared_tests_once_across_criteria(monkeypatch):
    import amte.grading.deterministic as det

    calls = {"n": 0}
    real = det.run_python_tests

    def counting(*args, **kwargs):
        calls["n"] += 1
        return real(*args, **kwargs)

    monkeypatch.setattr(det, "run_python_tests", counting)
    extra_tests = SORT_PROG_SPEC.rubric[0].model_copy(update={"id": "c_tests_extra", "max_marks": 2})
    spec = SORT_PROG_SPEC.model_copy(update={"rubric": [*SORT_PROG_SPEC.rubric, extra_tests]})
    grader = robust()
    first = grader.grade(spec, spec.reference_answer)
    assert calls["n"] == 1
    assert first.total == spec.max_marks
    # Re-grading the identical response reuses the per-grader sandbox memo.
    second = grader.grade(spec, spec.reference_answer)
    assert calls["n"] == 1
    assert second.total == first.total
