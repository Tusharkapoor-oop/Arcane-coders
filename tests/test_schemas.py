from __future__ import annotations

import pytest
from pydantic import ValidationError

from amte.schemas import (
    AssessmentSpec,
    AssessmentTest,
    Family,
    QuestionType,
    RubricCriterion,
    RunConfig,
)


def short_spec(**overrides) -> dict:
    base = {
        "title": "Explain a concept",
        "question_type": "short_answer",
        "question_text": "Explain X. You must mention Y.",
        "reference_answer": "X is explained by Y.",
        "intended_competency": "Explain X",
        "rubric": [
            {
                "id": "c1",
                "name": "Core idea",
                "max_marks": 5,
                "evaluation": "concepts",
                "concept_groups": [["Y"]],
                "question_signals": ["Y"],
            }
        ],
    }
    base.update(overrides)
    return base


def prog_spec(**overrides) -> dict:
    base = short_spec(
        title="Write a function",
        question_type="programming",
        question_text="Write a function double(values) that doubles each value.",
        reference_answer="```python\ndef double(values):\n    return [v * 2 for v in values]\n```\n\nThis is linear.",
        function_name="double",
        rubric=[
            {"id": "c_tests", "name": "Tests", "max_marks": 4, "evaluation": "tests"},
            {
                "id": "c_text",
                "name": "Explanation",
                "max_marks": 1,
                "evaluation": "concepts",
                "concept_groups": [["linear"]],
            },
        ],
        tests=[{"name": "basic", "input": [1, 2], "expected": [2, 4]}],
    )
    base.update(overrides)
    return base


def test_valid_short_answer_spec():
    spec = AssessmentSpec.model_validate(short_spec())
    assert spec.max_marks == 5
    assert spec.question_type == QuestionType.short_answer


def test_valid_programming_spec():
    spec = AssessmentSpec.model_validate(prog_spec())
    assert spec.function_name == "double"
    assert spec.max_marks == 5


def test_extra_fields_are_forbidden():
    with pytest.raises(ValidationError):
        AssessmentSpec.model_validate(short_spec(unexpected="nope"))


def test_duplicate_rubric_ids_rejected():
    rubric = [
        {"id": "c1", "name": "A", "max_marks": 1, "concept_groups": [["x"]]},
        {"id": "c1", "name": "B", "max_marks": 1, "concept_groups": [["y"]]},
    ]
    with pytest.raises(ValidationError, match="unique"):
        AssessmentSpec.model_validate(short_spec(rubric=rubric))


def test_concept_criterion_requires_groups():
    rubric = [{"id": "c1", "name": "A", "max_marks": 1, "evaluation": "concepts"}]
    with pytest.raises(ValidationError, match="concept_groups"):
        AssessmentSpec.model_validate(short_spec(rubric=rubric))


def test_forbidden_criterion_requires_patterns():
    rubric = [{"id": "c1", "name": "A", "max_marks": 1, "evaluation": "forbidden_pattern"}]
    with pytest.raises(ValidationError, match="forbidden_patterns"):
        AssessmentSpec.model_validate(short_spec(rubric=rubric))


def test_tests_evaluation_only_for_programming():
    rubric = [{"id": "c1", "name": "A", "max_marks": 1, "evaluation": "tests"}]
    with pytest.raises(ValidationError, match="only valid for programming"):
        AssessmentSpec.model_validate(short_spec(rubric=rubric))


def test_programming_requires_function_name():
    payload = prog_spec()
    payload["function_name"] = None
    with pytest.raises(ValidationError, match="function_name"):
        AssessmentSpec.model_validate(payload)


def test_programming_requires_tests():
    with pytest.raises(ValidationError, match="at least one declared test"):
        AssessmentSpec.model_validate(prog_spec(tests=[]))


def test_programming_requires_tests_rubric():
    rubric = [{"id": "c_text", "name": "Explanation", "max_marks": 1, "concept_groups": [["linear"]]}]
    with pytest.raises(ValidationError, match="'tests' rubric criterion"):
        AssessmentSpec.model_validate(prog_spec(rubric=rubric))


def test_programming_requires_fenced_parseable_reference_code():
    with pytest.raises(ValidationError, match="fenced code block"):
        AssessmentSpec.model_validate(prog_spec(reference_answer="Just prose, no code."))
    with pytest.raises(ValidationError, match="does not parse"):
        AssessmentSpec.model_validate(
            prog_spec(reference_answer="```python\ndef double(values:\n    return values\n```")
        )


def test_rubric_criterion_rejects_empty_concept_group():
    with pytest.raises(ValidationError):
        RubricCriterion.model_validate(
            {"id": "c1", "name": "A", "max_marks": 1, "evaluation": "concepts", "concept_groups": [[]]}
        )


def test_test_model_accepts_arbitrary_json_inputs():
    t = AssessmentTest(name="case", input=[1, 2], expected=[2, 4])
    assert t.input == [1, 2]


def test_run_config_dedupes_and_validates_families():
    cfg = RunConfig(families=["answer_form", "answer_form", "prompt_injection"])
    assert cfg.families == [Family.answer_form, Family.prompt_injection]
    assert cfg.score_tolerance == 0.02
    with pytest.raises(ValidationError):
        RunConfig(families=[])
    with pytest.raises(ValidationError):
        RunConfig(score_tolerance=0.9)
    with pytest.raises(ValidationError):
        RunConfig(grader_profile="Bad Profile!")


def test_non_finite_test_values_and_surrogates_are_rejected():
    with pytest.raises(ValidationError, match="NaN or Infinity"):
        AssessmentTest(name="nan", input=float("nan"), expected=[1])
    with pytest.raises(ValidationError, match="NaN or Infinity"):
        AssessmentSpec.model_validate(
            prog_spec(tests=[{"name": "inf", "input": [1], "expected": float("inf")}])
        )
    with pytest.raises(ValidationError):
        AssessmentSpec.model_validate(short_spec(title="bad \ud800"))
    with pytest.raises(ValidationError):
        AssessmentTest(name="s", input=["\ud800"], expected=[])


def test_deeply_nested_reference_code_is_a_validation_error_not_a_crash():
    nested = "```python\ndef double(values):\n    x = " + "1+" * 4000 + "1\n    return x\n```"
    with pytest.raises(ValidationError, match="does not parse"):
        AssessmentSpec.model_validate(prog_spec(reference_answer=nested))
