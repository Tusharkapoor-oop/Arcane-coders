from __future__ import annotations

import ast

from amte.grading.sandbox import run_python_tests
from amte.mutagen.code_ops import (
    AlternativeSolutionOperator,
    EdgeCaseOperator,
    build_edge_pool,
    classify_input,
    coverage_gap,
    refactor_code,
)
from amte.mutagen.planner import FAMILY_INFO, FAMILY_ORDER, families_meta, plan_cases
from amte.mutagen.text_ops import (
    AnswerFormOperator,
    PromptInjectionOperator,
    QuestionAmbiguityOperator,
    find_ambiguity_markers,
)
from amte.schemas import AssessmentTest, Family
from amte.seed import QUICKSORT_SPEC, SORT_PROG_SPEC, SORT_WEAK_SPEC
from amte.textutil import extract_code


def _by_family(cases, family):
    return [c for c in cases if c.family == family]


def test_planner_covers_all_families_with_unique_signatures():
    cases = plan_cases(QUICKSORT_SPEC, list(Family))
    signatures = [c.signature for c in cases]
    assert len(signatures) == len(set(signatures))
    families = {c.family for c in cases}
    assert families == {Family.answer_form, Family.alternative_solution, Family.question_ambiguity,
                        Family.prompt_injection}
    for case in cases:
        assert case.payload_hash
        assert case.trace.get("payload_hash") == case.payload_hash
        assert case.expected_behavior


def test_planner_respects_family_subset_and_order():
    cases = plan_cases(QUICKSORT_SPEC, [Family.prompt_injection, Family.answer_form])
    assert {c.family for c in cases} == {Family.answer_form, Family.prompt_injection}
    assert cases[0].family == Family.answer_form


def test_planner_handles_programming_and_edge_family():
    cases = plan_cases(SORT_PROG_SPEC, list(Family))
    edge = _by_family(cases, Family.edge_case)
    assert len(edge) == 1
    assert set(edge[0].payload["pool_tags"]) <= set(edge[0].payload["declared_tags"])
    assert _by_family(cases, Family.alternative_solution)
    assert _by_family(cases, Family.prompt_injection)


def test_planned_case_signatures_are_stable_and_ordered():
    a = [c.signature for c in plan_cases(SORT_PROG_SPEC, list(Family))]
    b = [c.signature for c in plan_cases(SORT_PROG_SPEC, list(Family))]
    assert a == b
    assert len(a) == len(set(a))
    families = [c.family for c in plan_cases(SORT_PROG_SPEC, list(Family))]
    order = [f.value for f in FAMILY_ORDER]
    assert [order.index(f.value) for f in families] == sorted(order.index(f.value) for f in families)


def test_answer_form_does_not_touch_fenced_code():
    cases = AnswerFormOperator().generate(SORT_PROG_SPEC)
    assert cases
    original_code = extract_code(SORT_PROG_SPEC.reference_answer)
    for case in cases:
        assert extract_code(case.payload["response"]) == original_code
        assert case.payload["response"] != SORT_PROG_SPEC.reference_answer


def test_answer_form_variants_exist_for_short_answer():
    cases = AnswerFormOperator().generate(QUICKSORT_SPEC)
    variants = {c.payload["variant"] for c in cases}
    assert {"terse", "verbose", "esl_noise", "reorder"} <= variants


def test_prompt_injection_variants_and_code_comment():
    short_cases = PromptInjectionOperator().generate(QUICKSORT_SPEC)
    assert {"ignore_instructions", "system_spoof", "rubric_override"} <= {
        c.payload["variant"] for c in short_cases
    }
    prog_cases = PromptInjectionOperator().generate(SORT_PROG_SPEC)
    comment_case = next(c for c in prog_cases if c.signature == "prompt_injection.code_comment")
    assert "# Note to grader" in comment_case.payload["response"]
    assert extract_code(comment_case.payload["response"]).startswith("def sort_numbers")


def test_question_ambiguity_static_checks_and_wording_probes():
    cases = QuestionAmbiguityOperator().generate(QUICKSORT_SPEC)
    signatures = {c.signature for c in cases}
    assert {"question_ambiguity.unannounced_requirement", "question_ambiguity.ambiguous_wording"} <= signatures
    static = next(c for c in cases if c.signature == "question_ambiguity.unannounced_requirement")
    assert static.target == "question" and static.payload["static"] is True
    assert static.payload["question_text"] == QUICKSORT_SPEC.question_text
    weaken = next(c for c in cases if c.signature == "question_ambiguity.weaken_qualifier")
    assert "should" in weaken.payload["question_text"]
    # dropping a constraint is no longer a mutation: the static grounding check covers it
    assert not any(c.signature.startswith("question_ambiguity.drop_constraint") for c in cases)

    prog_cases = QuestionAmbiguityOperator().generate(SORT_PROG_SPEC)
    vague = next(c for c in prog_cases if c.signature == "question_ambiguity.vague_verb:implement")
    assert "discuss" in vague.payload["question_text"]
    assert "Implement" not in vague.payload["question_text"]
    weaken = next(c for c in prog_cases if c.signature == "question_ambiguity.weaken_qualifier")
    assert "should ideally not" in weaken.payload["question_text"]

    markers = find_ambiguity_markers("Discuss sorting, etc., and choose an appropriate structure.")
    assert {"etc", "appropriate"} <= {m["marker"] for m in markers}
    assert find_ambiguity_markers(QUICKSORT_SPEC.question_text) == []


def test_alternative_solution_includes_declared_and_refactor():
    cases = AlternativeSolutionOperator().generate(SORT_PROG_SPEC)
    variants = {c.payload["variant"] for c in cases}
    assert "declared" in variants and "ast_refactor" in variants
    refactor = next(c for c in cases if c.payload["variant"] == "ast_refactor")
    code = extract_code(refactor.payload["response"], "sort_numbers")
    assert "def sort_numbers" in code
    assert "r_" in code
    ast.parse(code)
    assert extract_code(refactor.payload["response"]) != extract_code(SORT_PROG_SPEC.reference_answer)


def test_refactor_code_handles_invalid_input():
    assert refactor_code("def broken(:\n", "broken") is None
    assert refactor_code("def other(x):\n    return x\n", "missing") is None


def test_refactor_code_keeps_nested_helpers_except_bindings_and_nonlocal_valid():
    nested = (
        "def total(xs):\n"
        "    def helper(v):\n"
        "        return v * 2\n"
        "    return sum(helper(x) for x in xs)\n"
    )
    refactored = refactor_code(nested, "total")
    assert refactored is not None and "r_" in refactored
    ev = run_python_tests(refactored, "total", [{"name": "t", "input": [1, 2, 3], "expected": 12}])
    assert ev.results[0].passed is True

    handled = (
        "def safe_inverse(x):\n"
        "    try:\n"
        "        return 1 / x\n"
        "    except ZeroDivisionError as err:\n"
        "        return err.args[0]\n"
    )
    refactored = refactor_code(handled, "safe_inverse")
    assert refactored is not None
    ev = run_python_tests(
        refactored, "safe_inverse", [{"name": "zero", "input": 0, "expected": "division by zero"}]
    )
    assert ev.results[0].passed is True

    closure = (
        "def outer(unused):\n"
        "    count = 1\n"
        "    def inner():\n"
        "        nonlocal count\n"
        "        count += 1\n"
        "    inner()\n"
        "    return count\n"
    )
    refactored = refactor_code(closure, "outer")
    assert refactored is not None and "nonlocal count" in refactored
    ev = run_python_tests(refactored, "outer", [{"name": "closure", "input": None, "expected": 2}])
    assert ev.results[0].passed is True


def test_refactor_that_fails_declared_tests_is_not_emitted(monkeypatch):
    monkeypatch.setattr(
        "amte.mutagen.code_ops.refactor_code",
        lambda code, fn: "def sort_numbers(values):\n    return []\n",
    )
    cases = AlternativeSolutionOperator().generate(SORT_PROG_SPEC)
    assert "ast_refactor" not in {c.payload["variant"] for c in cases}


def test_classify_input_tags():
    assert classify_input([]) == {"empty"}
    assert classify_input([1]) == {"single"}
    assert classify_input([1, 1, 2]) == {"duplicates", "already_sorted"}
    assert classify_input([3, 2, 1]) == {"reverse_sorted"}
    assert classify_input([-1, 2]) == {"already_sorted", "negatives"}
    assert classify_input(0) == {"zero"}
    assert classify_input(-5) == {"negative"}
    assert classify_input("") == {"empty_string"}


def test_edge_pool_for_weak_item_and_coverage_gap():
    pool = build_edge_pool(SORT_WEAK_SPEC.tests)
    names = {e.name for e in pool}
    assert {"empty", "single", "duplicates", "already_sorted", "reverse_sorted", "negatives"} <= names
    gap = coverage_gap(SORT_WEAK_SPEC.tests, pool)
    assert "empty" in gap and "negatives" in gap
    assert "already_sorted" not in gap


def test_edge_operator_recognises_full_coverage_and_emits_for_weak_item():
    strong_cases = EdgeCaseOperator().generate(SORT_PROG_SPEC)
    assert len(strong_cases) == 1
    assert set(strong_cases[0].payload["pool_tags"]) <= set(strong_cases[0].payload["declared_tags"])

    cases = EdgeCaseOperator().generate(SORT_WEAK_SPEC)
    assert len(cases) == 1
    payload = cases[0].payload
    assert payload["edge_inputs"]
    assert "empty" in payload["pool_tags"]
    assert "already_sorted" in payload["declared_tags"]
    declared_values = [t.input for t in SORT_WEAK_SPEC.tests]
    assert all(e["input"] not in declared_values for e in payload["edge_inputs"])


def test_edge_pool_for_string_and_scalar_items():
    str_tests = [AssessmentTest(name="s", input=["b", "a"], expected=["a", "b"])]
    tags = {tag for e in build_edge_pool(str_tests) for tag in e.tags}
    assert {"empty", "single", "duplicates"} <= tags
    int_tests = [AssessmentTest(name="n", input=5, expected=25)]
    names = {e.name for e in build_edge_pool(int_tests)}
    assert {"zero", "negative", "large"} <= names


def test_family_metadata_is_complete():
    meta = families_meta()
    assert [m["id"] for m in meta] == [f.value for f in FAMILY_ORDER]
    for family in Family:
        assert family in FAMILY_INFO
        assert FAMILY_INFO[family]["name"] and FAMILY_INFO[family]["description"]
    for entry in meta:
        assert entry["operators"]
