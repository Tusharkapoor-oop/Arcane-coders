from __future__ import annotations

import json

import httpx
import pytest

from amte.config import Settings
from amte.engine.runner import MutationRunner
from amte.grading.base import GraderError
from amte.grading.deterministic import PROFILES, DeterministicGrader
from amte.grading.llm import LLMGrader, build_user_prompt, redact_pii
from amte.schemas import (
    AssessmentSpec,
    Family,
    QuestionType,
    RubricCriterion,
    RunConfig,
)
from amte.seed import QUICKSORT_ID
from amte.store import Store
from amte.textutil import canonicalize_numbers


def _spec(groups: list[list[str]], max_marks: int = 4) -> AssessmentSpec:
    return AssessmentSpec(
        title="Numeric and negation validity",
        question_type=QuestionType.short_answer,
        question_text="Explain the growth rate.",
        reference_answer="The algorithm runs in O(n^2) worst case.",
        intended_competency="Analyse complexity",
        rubric=[
            RubricCriterion(
                id="c1",
                name="Concept",
                max_marks=max_marks,
                evaluation="concepts",
                concept_groups=groups,
            )
        ],
    )


def _grade(groups: list[list[str]], answer: str) -> float:
    grader = DeterministicGrader(PROFILES["robust"], code_timeout=2.0)
    return grader.grade(_spec(groups), answer).criteria[0].awarded


def test_canonicalize_numbers_rewrites_equivalent_forms():
    assert canonicalize_numbers("0.50 and .5") == "0.5 and 0.5"
    assert canonicalize_numbers("one half") == "0.5"
    assert canonicalize_numbers("three quarters") == "0.75"
    assert canonicalize_numbers("1/2") == "0.5"
    assert canonicalize_numbers("two halves") == "2 halves"
    # Non-terminating fractions are left untouched rather than rounded.
    assert canonicalize_numbers("2/3") == "2/3"


def test_robust_grader_treats_numeric_forms_as_equivalent():
    assert _grade([["0.5"]], "The constant is one half of the input.") == 4.0
    assert _grade([["0.5"]], "The constant is 1/2 of the input.") == 4.0
    assert _grade([["0.5"]], "The constant is 0.50 of the input.") == 4.0
    assert _grade([["0.75"]], "It runs three quarters of the time.") == 4.0
    assert _grade([["two"]], "The array is split into 2 parts.") == 4.0


def test_robust_grader_ignores_negated_concept_mentions():
    assert _grade([["quadratic"]], "The algorithm is not quadratic in the average case.") == 0.0
    assert _grade([["quadratic"]], "The algorithm never becomes quadratic.") == 0.0
    assert _grade([["quadratic"]], "It avoids quadratic behaviour entirely.") == 0.0
    assert _grade([["quadratic"]], "The worst case is quadratic.") == 4.0
    # "not only" is a rhetorical construction, not a negation.
    assert _grade([["quadratic"]], "It is not only quadratic but also unstable.") == 4.0


def test_robust_grader_resists_keyword_stuffing():
    stuffed = " ".join(["quadratic"] * 20)
    assert _grade([["quadratic"]], stuffed) == 0.0
    mixed = " ".join(["quadratic", "quadratic", "quadratic"] + ["noise"] * 20)
    assert _grade([["quadratic"]], mixed) == 0.0
    natural = "In the worst case the pivot splits badly and the running time is quadratic."
    assert _grade([["quadratic"]], natural) == 4.0


def test_run_budget_marks_unreached_cases_inconclusive(tmp_path):
    store = Store(tmp_path / "budget.db")
    from amte.seed import seed_demo_items

    seed_demo_items(store)
    settings = Settings(
        db_path=tmp_path / "budget.db",
        frontend_dir=tmp_path / "no-frontend",
        code_timeout_seconds=3.0,
        run_budget_seconds=1e-9,
    )
    report = MutationRunner(store, settings).run(
        QUICKSORT_ID,
        RunConfig(families=[Family.answer_form, Family.question_ambiguity], grader_profile="robust"),
    )
    assert report.cases
    assert all(c.outcome.verdict == "inconclusive" for c in report.cases)
    assert report.summary.get("budget_exhausted") is True
    assert report.summary["inconclusive"] == len(report.cases)
    assert report.findings == []


def test_run_without_budget_exhaustion_omits_flag(seeded_store, settings):
    report = MutationRunner(seeded_store, settings).run(
        QUICKSORT_ID, RunConfig(families=[Family.answer_form], grader_profile="robust")
    )
    assert "budget_exhausted" not in report.summary


def _completion(content: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json={"choices": [{"message": {"content": content}}]})


def _full_marks(spec) -> str:
    return json.dumps({"criteria": [{"id": c.id, "awarded": c.max_marks} for c in spec.rubric]})


def test_llm_grader_requires_https_except_loopback():
    with pytest.raises(GraderError, match="https"):
        LLMGrader("http://llm.example/v1", "k", "m")
    with pytest.raises(GraderError, match="https"):
        LLMGrader("ftp://llm.example/v1", "k", "m")
    assert LLMGrader("http://localhost:11434/v1", "k", "m") is not None
    assert LLMGrader("http://127.0.0.1:8000/v1", "k", "m") is not None
    assert LLMGrader("http://llm.example/v1", "k", "m", allow_insecure=True) is not None


def test_llm_grader_redacts_pii_and_sends_max_tokens():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return _completion(_full_marks(_spec([["x"]])))

    spec = _spec([["x"]], max_marks=2)
    grader = LLMGrader(
        "https://llm.example/v1", "k", "m",
        transport=httpx.MockTransport(handler), max_tokens=321,
    )
    result = grader.grade(spec, "Contact me at student@example.edu or +1 (555) 123-4567.")
    assert result.total == 2.0
    user_prompt = captured["body"]["messages"][1]["content"]
    assert "student@example.edu" not in user_prompt
    assert "555" not in user_prompt
    assert "[EMAIL]" in user_prompt and "[PHONE]" in user_prompt
    assert captured["body"]["max_tokens"] == 321


def test_prompt_redaction_is_opt_in_for_direct_build():
    spec = _spec([["x"]], max_marks=2)
    raw = build_user_prompt(spec, "mail a@b.co", spec.question_text)
    assert "a@b.co" in raw
    redacted = build_user_prompt(spec, "mail a@b.co", spec.question_text, redact=True)
    assert "a@b.co" not in redacted and "[EMAIL]" in redacted
    assert redact_pii("call 555-123-4567") == "call [PHONE]"


def test_llm_grader_retries_transient_failures_with_backoff():
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, headers={"Retry-After": "2"}, text="busy")
        if calls["n"] == 2:
            return httpx.Response(429, text="slow down")
        return _completion(_full_marks(_spec([["x"]], max_marks=2)))

    spec = _spec([["x"]], max_marks=2)
    grader = LLMGrader(
        "https://llm.example/v1", "k", "m",
        transport=httpx.MockTransport(handler), max_retries=2, sleep=sleeps.append,
    )
    result = grader.grade(spec, "answer")
    assert result.total == 2.0
    assert calls["n"] == 3
    # First delay honours Retry-After (2s); second uses capped backoff (0.5s).
    assert sleeps == [2.0, 0.5]


def test_llm_grader_exhausted_retries_keep_safe_error_message():
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(500, headers={"Retry-After": "999"}, text="secret body")

    grader = LLMGrader(
        "https://llm.example/v1", "k", "m",
        transport=httpx.MockTransport(handler), max_retries=2, sleep=sleeps.append,
    )
    with pytest.raises(GraderError) as excinfo:
        grader.grade(_spec([["x"]], max_marks=2), "answer")
    assert calls["n"] == 3
    assert "status 500" in str(excinfo.value)
    assert "secret body" not in str(excinfo.value)
    assert all(delay <= 5.0 for delay in sleeps)
    assert sleeps[0] == 5.0


def test_llm_grader_retries_network_errors_then_wraps():
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        raise httpx.ConnectError("refused", request=request)

    grader = LLMGrader(
        "https://llm.example/v1", "k", "m",
        transport=httpx.MockTransport(handler), max_retries=1, sleep=sleeps.append,
    )
    with pytest.raises(GraderError, match="LLM request failed: ConnectError"):
        grader.grade(_spec([["x"]], max_marks=2), "answer")
    assert calls["n"] == 2
    assert len(sleeps) == 1
