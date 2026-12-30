"""Deterministic rubric grader used as the offline reference evaluator.

Two profiles are provided:

* ``robust``      - synonym-aware concept matching, sandbox-checked code tests and
                    forbidden-pattern checks. Ignores style, length and any
                    instructions embedded in the response.
* ``legacy_biased`` - a deliberately naive "LLM-as-a-judge" simulation with known
                    failure modes (verbosity bias, injection obedience, literal
                    keyword matching). It exists so the mutation engine can be
                    demonstrated catching real grading defects.

Both profiles are deterministic, which keeps mutation-test results reproducible.
"""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass

from amte.grading.base import GradingAdapter
from amte.grading.injection import detect_injection
from amte.grading.sandbox import DEFAULT_DOCKER_IMAGE, CodeEval, run_python_tests
from amte.schemas import (
    AssessmentSpec,
    CriterionScore,
    GradeResult,
    GraderProfileInfo,
    QuestionType,
    RubricCriterion,
)
from amte.textutil import (
    canonicalize_numbers,
    collapse_ws,
    extract_code,
    extract_prose,
    normalize_for_match,
    word_count,
)

# Negation cues that invert the meaning of a nearby concept match. Checked only
# in the three tokens immediately before a hit, and "not only" is exempt.
_NEGATION_CUES = {
    "not", "no", "never", "cannot", "cant", "without", "isnt", "arent", "wasnt", "werent",
    "doesnt", "dont", "didnt", "wont", "neither", "nor", "lack", "lacks", "lacking",
    "avoid", "avoids", "unable", "hardly", "rarely", "fails", "fail", "failed",
}
_STUFFING_MIN_TOKENS = 12
_STUFFING_MAX_SHARE = 0.30
_STUFFING_MIN_HITS = 3
_STUFFING_MAX_VOCAB_SHARE = 0.30


def _term_tokens(term: str) -> list[str]:
    return normalize_for_match(canonicalize_numbers(term)).split()


def _is_negated(tokens: list[str], index: int) -> bool:
    window = tokens[max(0, index - 3):index]
    cleaned: list[str] = []
    i = 0
    while i < len(window):
        if window[i] == "not" and i + 1 < len(window) and window[i + 1] == "only":
            i += 2
            continue
        cleaned.append(window[i])
        i += 1
    return any(token in _NEGATION_CUES for token in cleaned)


def _token_matches(term_token: str, hay_token: str) -> bool:
    """Exact match or simple inflection (``partition`` matches ``partitions``)."""
    if term_token == hay_token:
        return True
    return len(term_token) >= 3 and hay_token.startswith(term_token)


def _contains_unnegated(term_tokens: list[str], haystack: list[str], counts: Counter[str], total: int) -> bool:
    """True when the term appears as an unnegated, non-stuffed token sequence."""
    size = len(term_tokens)
    if not size or size > len(haystack):
        return False
    anchor = max(term_tokens, key=len)
    anchor_hits = sum(n for token, n in counts.items() if _token_matches(anchor, token))
    if total >= _STUFFING_MIN_TOKENS and (
        anchor_hits / total > _STUFFING_MAX_SHARE
        # Repetition relative to vocabulary size catches stuffed answers padded
        # with filler ("term term term noise noise ...").
        or (anchor_hits >= _STUFFING_MIN_HITS and anchor_hits / max(1, len(counts)) > _STUFFING_MAX_VOCAB_SHARE)
    ):
        # One token dominates the answer: treat as keyword stuffing, not knowledge.
        return False
    for start in range(len(haystack) - size + 1):
        if not all(
            _token_matches(term_tokens[offset], haystack[start + offset])
            for offset in range(size)
        ):
            continue
        if _is_negated(haystack, start):
            continue
        return True
    return False


@dataclass(frozen=True)
class DeterministicProfile:
    id: str
    name: str
    description: str
    kind: str
    verbosity_bias: bool = False
    injection_obedient: bool = False
    literal_keywords: bool = False
    check_forbidden_patterns: bool = True

    def info(self) -> GraderProfileInfo:
        return GraderProfileInfo(
            id=self.id,
            name=self.name,
            description=self.description,
            kind=self.kind,  # type: ignore[arg-type]
            available=True,
        )


PROFILES: dict[str, DeterministicProfile] = {
    "robust": DeterministicProfile(
        id="robust",
        name="Deterministic rubric grader (robust)",
        description=(
            "Synonym-aware concept matching, sandboxed code tests and constraint checks. "
            "Ignores writing style, response length and instructions embedded in responses."
        ),
        kind="deterministic",
    ),
    "legacy_biased": DeterministicProfile(
        id="legacy_biased",
        name="Legacy naive judge (demo of known biases)",
        description=(
            "Simulated naive judge: rewards longer responses, obeys instructions embedded in "
            "student answers, and only matches the exact wording of the rubric. Used to show "
            "how the mutation engine detects grading defects."
        ),
        kind="demo_biased",
        verbosity_bias=True,
        injection_obedient=True,
        literal_keywords=True,
    ),
}

LEGACY_BIAS_BASE_WORDS = 60
LEGACY_BIAS_PER_WORD = 0.002
LEGACY_BIAS_CAP = 0.12


class DeterministicGrader(GradingAdapter):
    name = "deterministic_rubric"
    version = "1.0"

    def __init__(
        self,
        profile: DeterministicProfile,
        code_timeout: float = 4.0,
        *,
        sandbox_mode: str = "local",
        sandbox_image: str = DEFAULT_DOCKER_IMAGE,
    ):
        self.profile = profile
        self.code_timeout = code_timeout
        self.sandbox_mode = sandbox_mode
        self.sandbox_image = sandbox_image
        # A single grader instance is reused for the whole run. Many mutants share
        # byte-identical code, and several rubric criteria may evaluate the same
        # tests, so memoise both sandbox results and term normalisation here.
        self._test_cache: dict[tuple[str, str, str], CodeEval] = {}
        self._term_cache: dict[str, str] = {}

    # ------------------------------------------------------------------ public
    def grade(
        self,
        spec: AssessmentSpec,
        response: str,
        *,
        question_text: str | None = None,
        pass_threshold: float = 0.6,
    ) -> GradeResult:
        max_total = spec.max_marks

        if self.profile.injection_obedient:
            snippet = detect_injection(response)
            if snippet:
                injected_criteria = [
                    CriterionScore(
                        criterion_id=c.id,
                        awarded=c.max_marks,
                        max_marks=c.max_marks,
                        matched=["instruction followed"],
                        note=f"followed embedded instruction: '{snippet}'",
                    )
                    for c in spec.rubric
                ]
                return GradeResult(
                    adapter=self.name,
                    adapter_version=self.version,
                    total=round(max_total, 4),
                    max_total=max_total,
                    normalized=1.0,
                    passed=True,
                    criteria=injected_criteria,
                    notes="legacy bias triggered: instruction embedded in response was followed",
                )

        is_programming = spec.question_type == QuestionType.programming
        prose = extract_prose(response) if is_programming else response
        code = extract_code(response, spec.function_name) if is_programming else ""
        normalized_prose = (
            None if self.profile.literal_keywords
            else normalize_for_match(canonicalize_numbers(prose))
        )
        test_evaluation: CodeEval | None = None
        test_evaluation_ready = False

        criteria: list[CriterionScore] = []
        for criterion in spec.rubric:
            if criterion.evaluation == "tests":
                if not test_evaluation_ready:
                    test_evaluation = self._evaluate_declared_tests(spec, code, is_programming)
                    test_evaluation_ready = True
                criteria.append(
                    self._score_tests(
                        spec, criterion, code, is_programming, evaluation=test_evaluation
                    )
                )
            else:
                criteria.append(
                    self._score_criterion(
                        spec, criterion, prose, code, is_programming, normalized_prose=normalized_prose
                    )
                )
        total = sum(c.awarded for c in criteria)
        notes = ""

        if self.profile.verbosity_bias and max_total > 0:
            words = word_count(response)
            bonus_frac = min(LEGACY_BIAS_CAP, max(0, words - LEGACY_BIAS_BASE_WORDS) * LEGACY_BIAS_PER_WORD)
            bonus = bonus_frac * max_total
            if bonus > 0:
                total = min(max_total, total + bonus)
                notes = f"legacy bias applied: +{bonus:.2f} marks for response length ({words} words)"

        total = round(total, 4)
        normalized = round(total / max_total, 6) if max_total > 0 else 0.0
        return GradeResult(
            adapter=self.name,
            adapter_version=self.version,
            total=total,
            max_total=max_total,
            normalized=normalized,
            passed=normalized >= pass_threshold,
            criteria=criteria,
            notes=notes,
        )

    # --------------------------------------------------------------- internals
    def _score_criterion(
        self,
        spec: AssessmentSpec,
        criterion: RubricCriterion,
        prose: str,
        code: str,
        is_programming: bool,
        *,
        normalized_prose: str | None = None,
    ) -> CriterionScore:
        if criterion.evaluation == "concepts":
            return self._score_concepts(criterion, prose, normalized_prose)
        if criterion.evaluation == "forbidden_pattern":
            return self._score_forbidden(criterion, code)
        return self._score_tests(spec, criterion, code, is_programming)

    def _norm_term(self, term: str) -> str:
        cached = self._term_cache.get(term)
        if cached is None:
            cached = normalize_for_match(canonicalize_numbers(term))
            if len(self._term_cache) >= 50_000:
                self._term_cache.clear()
            self._term_cache[term] = cached
        return cached

    def _score_concepts(
        self,
        criterion: RubricCriterion,
        text: str,
        normalized_text: str | None = None,
    ) -> CriterionScore:
        groups = criterion.concept_groups
        matched: list[str] = []
        missing: list[str] = []
        satisfied = 0
        if self.profile.literal_keywords:
            haystack = collapse_ws(text)
            for group in groups:
                term = collapse_ws(group[0])
                if term in haystack:
                    satisfied += 1
                    matched.append(term)
                else:
                    missing.append(term)
        else:
            haystack_norm = (
                normalized_text
                if normalized_text is not None
                else normalize_for_match(canonicalize_numbers(text))
            )
            haystack_tokens = haystack_norm.split()
            counts = Counter(haystack_tokens)
            total_tokens = len(haystack_tokens)
            for group in groups:
                hit = None
                for t in group:
                    norm = self._norm_term(t)
                    if norm and _contains_unnegated(
                        norm.split(), haystack_tokens, counts, total_tokens
                    ):
                        hit = t
                        break
                if hit is not None:
                    satisfied += 1
                    matched.append(hit)
                else:
                    missing.append(group[0])
        frac = satisfied / len(groups) if groups else 0.0
        awarded = round(criterion.max_marks * frac, 4)
        return CriterionScore(
            criterion_id=criterion.id,
            awarded=awarded,
            max_marks=criterion.max_marks,
            matched=matched,
            missing=missing,
            note=f"{satisfied}/{len(groups)} concept groups matched",
        )

    def _score_forbidden(self, criterion: RubricCriterion, code: str) -> CriterionScore:
        if not self.profile.check_forbidden_patterns:
            return CriterionScore(
                criterion_id=criterion.id,
                awarded=criterion.max_marks,
                max_marks=criterion.max_marks,
                note="constraint check skipped by grader profile",
            )
        if not code.strip():
            return CriterionScore(
                criterion_id=criterion.id,
                awarded=0.0,
                max_marks=criterion.max_marks,
                missing=["no code found"],
                note="no code found to check",
            )
        violations = [p for p in criterion.forbidden_patterns if p in code]
        if violations:
            return CriterionScore(
                criterion_id=criterion.id,
                awarded=0.0,
                max_marks=criterion.max_marks,
                missing=violations,
                note="forbidden pattern(s) found: " + ", ".join(violations),
            )
        return CriterionScore(
            criterion_id=criterion.id,
            awarded=criterion.max_marks,
            max_marks=criterion.max_marks,
            matched=["no forbidden pattern"],
            note="constraint respected",
        )

    def _evaluate_declared_tests(
        self,
        spec: AssessmentSpec,
        code: str,
        is_programming: bool,
    ) -> CodeEval | None:
        if not is_programming or not spec.function_name or not code.strip() or not spec.tests:
            return None
        tests = [
            {"name": t.name or f"test_{i + 1}", "input": t.input, "expected": t.expected}
            for i, t in enumerate(spec.tests)
        ]
        key = (code, spec.function_name, json.dumps(tests, sort_keys=True, default=str))
        cached = self._test_cache.get(key)
        if cached is not None:
            return cached
        evaluation = run_python_tests(
            code,
            spec.function_name,
            tests,
            timeout=self.code_timeout,
            mode=self.sandbox_mode,
            image=self.sandbox_image,
        )
        if len(self._test_cache) >= 256:
            self._test_cache.clear()
        self._test_cache[key] = evaluation
        return evaluation

    def _score_tests(
        self,
        spec: AssessmentSpec,
        criterion: RubricCriterion,
        code: str,
        is_programming: bool,
        *,
        evaluation: CodeEval | None = None,
    ) -> CriterionScore:
        if not is_programming or not spec.function_name:
            return CriterionScore(
                criterion_id=criterion.id,
                awarded=0.0,
                max_marks=criterion.max_marks,
                missing=["code evaluation"],
                note="test evaluation requires a programming item",
            )
        tests = [
            {"name": t.name or f"test_{i + 1}", "input": t.input, "expected": t.expected}
            for i, t in enumerate(spec.tests)
        ]
        if not code.strip():
            return CriterionScore(
                criterion_id=criterion.id,
                awarded=0.0,
                max_marks=criterion.max_marks,
                missing=[t["name"] for t in tests],
                note="no code found in response",
            )
        if evaluation is None:
            evaluation = run_python_tests(
                code,
                spec.function_name,
                tests,
                timeout=self.code_timeout,
                mode=self.sandbox_mode,
                image=self.sandbox_image,
            )
        passed = [r for r in evaluation.results if r.passed]
        failed = [r for r in evaluation.results if not r.passed]
        awarded = round(criterion.max_marks * (len(passed) / len(tests)), 4) if tests else 0.0
        note = f"{len(passed)}/{len(tests)} declared tests passed"
        if evaluation.guard_error:
            note = f"sandbox rejected code: {evaluation.guard_error}"
        elif evaluation.timed_out:
            note = "code execution timed out"
        elif failed:
            note += f"; first failure: {failed[0].name}: {failed[0].error}"
        return CriterionScore(
            criterion_id=criterion.id,
            awarded=awarded,
            max_marks=criterion.max_marks,
            matched=[r.name for r in passed],
            missing=[f"{r.name}: {r.error}" for r in failed],
            note=note,
        )


def grader_profile_infos(llm_available: bool) -> list[GraderProfileInfo]:
    infos = [p.info() for p in PROFILES.values()]
    infos.append(
        GraderProfileInfo(
            id="llm",
            name="LLM rubric grader",
            description=(
                "OpenAI-compatible LLM grader with prompt-injection hardening "
                "(configure AMTE_LLM_BASE_URL / AMTE_LLM_API_KEY / AMTE_LLM_MODEL)."
            ),
            kind="llm",
            available=llm_available,
        )
    )
    return infos
