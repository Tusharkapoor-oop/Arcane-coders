"""Pydantic schemas for assessment specifications, runs, findings and regressions."""
from __future__ import annotations

import math
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from amte.textutil import extract_code


def _reject_surrogates(value: Any) -> None:
    """Reject unpaired UTF-16 surrogates anywhere in a JSON-like value."""
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("string contains an unpaired surrogate") from exc
    elif isinstance(value, dict):
        for key, item in value.items():
            _reject_surrogates(key)
            _reject_surrogates(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_surrogates(item)


def _reject_nonfinite(value: Any) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("test input/expected must not contain NaN or Infinity")
    if isinstance(value, dict):
        for key, item in value.items():
            _reject_nonfinite(key)
            _reject_nonfinite(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_nonfinite(item)


class QuestionType(StrEnum):
    short_answer = "short_answer"
    programming = "programming"


class Family(StrEnum):
    answer_form = "answer_form"
    alternative_solution = "alternative_solution"
    question_ambiguity = "question_ambiguity"
    edge_case = "edge_case"
    prompt_injection = "prompt_injection"


class Severity(StrEnum):
    none = "none"
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


SEVERITY_ORDER = {"none": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}


class RubricCriterion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[A-Za-z0-9_\-]{1,40}$")
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=1000)
    max_marks: float = Field(gt=0, le=1000)
    evaluation: Literal["concepts", "tests", "forbidden_pattern"] = "concepts"
    # For "concepts": each inner group is an any-of list; criterion is fully met
    # when every group has at least one matching term.
    concept_groups: list[list[str]] = Field(default_factory=list)
    # For "forbidden_pattern": raw substrings that must NOT appear in the code.
    forbidden_patterns: list[str] = Field(default_factory=list)
    # Terms that must remain present in the question text to announce this criterion.
    question_signals: list[str] = Field(default_factory=list)

    @field_validator("concept_groups")
    @classmethod
    def _check_groups(cls, value: list[list[str]]) -> list[list[str]]:
        if len(value) > 20:
            raise ValueError("a concept criterion may define at most 20 groups")
        for group in value:
            if not group or len(group) > 25:
                raise ValueError("each concept group needs 1-25 terms")
            for term in group:
                if not term.strip() or len(term) > 200:
                    raise ValueError("concept terms must be 1-200 characters")
        return value

    @field_validator("forbidden_patterns", "question_signals")
    @classmethod
    def _check_terms(cls, value: list[str]) -> list[str]:
        if len(value) > 25:
            raise ValueError("at most 25 entries allowed")
        for term in value:
            if not term.strip() or len(term) > 200:
                raise ValueError("entries must be 1-200 characters")
        return value


class AssessmentTest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(default="", max_length=80)
    input: Any
    expected: Any

    @field_validator("input", "expected")
    @classmethod
    def _check_json_value(cls, value: Any) -> Any:
        _reject_nonfinite(value)
        _reject_surrogates(value)
        return value


class AssessmentSpec(BaseModel):
    """What the assessment is intended to measure and how it should be marked."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    question_type: QuestionType = QuestionType.short_answer
    question_text: str = Field(min_length=1, max_length=20000)
    reference_answer: str = Field(min_length=1, max_length=40000)
    intended_competency: str = Field(min_length=1, max_length=500)
    bloom_level: str | None = Field(default=None, max_length=60)
    rubric: list[RubricCriterion] = Field(min_length=1, max_length=40)
    constraints: list[str] = Field(default_factory=list, max_length=20)
    competency_signals: list[str] = Field(default_factory=list, max_length=20)
    acceptable_alternative_methods: list[str] = Field(default_factory=list, max_length=20)
    alternative_answers: list[str] = Field(default_factory=list, max_length=10)
    function_name: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,60}$")
    tests: list[AssessmentTest] = Field(default_factory=list, max_length=40)

    @field_validator("constraints", "competency_signals", "acceptable_alternative_methods")
    @classmethod
    def _check_string_lists(cls, value: list[str]) -> list[str]:
        for item in value:
            if not item.strip() or len(item) > 300:
                raise ValueError("entries must be 1-300 characters")
        return value

    @field_validator("alternative_answers")
    @classmethod
    def _check_alternatives(cls, value: list[str]) -> list[str]:
        for item in value:
            if not item.strip() or len(item) > 40000:
                raise ValueError("alternative answers must be non-empty and <= 40000 chars")
        return value

    @model_validator(mode="after")
    def _check_consistency(self) -> AssessmentSpec:
        _reject_surrogates(self.model_dump())
        ids = [c.id for c in self.rubric]
        if len(ids) != len(set(ids)):
            raise ValueError("rubric criterion ids must be unique")
        for criterion in self.rubric:
            if criterion.evaluation == "concepts" and not criterion.concept_groups:
                raise ValueError(f"criterion '{criterion.id}' uses concepts evaluation and needs concept_groups")
            if criterion.evaluation == "forbidden_pattern" and not criterion.forbidden_patterns:
                raise ValueError(f"criterion '{criterion.id}' needs forbidden_patterns")
            if criterion.evaluation == "tests" and self.question_type != QuestionType.programming:
                raise ValueError("the 'tests' evaluation is only valid for programming items")
            if criterion.evaluation == "forbidden_pattern" and self.question_type != QuestionType.programming:
                raise ValueError("the 'forbidden_pattern' evaluation is only valid for programming items")
        effective_names = [t.name.strip() or f"test_{i + 1}" for i, t in enumerate(self.tests)]
        if len(effective_names) != len(set(effective_names)):
            raise ValueError(
                "declared test names must be unique (blank names default to test_1, test_2, ...)"
            )
        if self.question_type == QuestionType.programming:
            if not self.function_name:
                raise ValueError("programming items require function_name")
            if not any(c.evaluation == "tests" for c in self.rubric):
                raise ValueError("programming items need at least one 'tests' rubric criterion")
            if not self.tests:
                raise ValueError("programming items need at least one declared test")
            code = extract_code(self.reference_answer, self.function_name)
            if not code:
                raise ValueError("reference_answer must contain a fenced code block with the implementation")
            try:
                compile(code, "<reference>", "exec")
            except (SyntaxError, RecursionError, MemoryError, ValueError, OverflowError) as exc:
                detail = getattr(exc, "msg", str(exc))
                raise ValueError(f"reference_answer code does not parse: {detail}") from exc
            from amte.grading.sandbox import guard_code

            guard_error = guard_code(code)
            if guard_error:
                raise ValueError(f"reference_answer code is not safe to execute: {guard_error}")
        return self

    @property
    def max_marks(self) -> float:
        return float(sum(c.max_marks for c in self.rubric))


class CriterionScore(BaseModel):
    criterion_id: str
    awarded: float
    max_marks: float
    matched: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    note: str = ""


class GradeResult(BaseModel):
    adapter: str
    adapter_version: str
    total: float
    max_total: float
    normalized: float
    passed: bool
    criteria: list[CriterionScore] = Field(default_factory=list)
    notes: str = ""

    def criterion(self, criterion_id: str) -> CriterionScore | None:
        for item in self.criteria:
            if item.criterion_id == criterion_id:
                return item
        return None


class GraderProfileInfo(BaseModel):
    id: str
    name: str
    description: str
    kind: Literal["deterministic", "demo_biased", "llm"]
    available: bool = True


class RunConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    families: list[Family] = Field(default_factory=lambda: list(Family))
    grader_profile: str = Field(default="robust", pattern=r"^[a-z0-9_\-]{1,40}$")
    score_tolerance: float = Field(default=0.02, ge=0.0, le=0.5)
    acceptance_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    pass_threshold: float = Field(default=0.6, ge=0.0, le=1.0)

    @field_validator("families")
    @classmethod
    def _dedupe_families(cls, value: list[Family]) -> list[Family]:
        seen: list[Family] = []
        for fam in value:
            if fam not in seen:
                seen.append(fam)
        if not seen:
            raise ValueError("select at least one mutation family")
        return seen


class CaseOutcome(BaseModel):
    verdict: Literal["pass", "defect", "inconclusive"]
    severity: Severity = Severity.none
    title: str
    expected: str
    observed: str
    explanation: str
    recommended_action: str = ""
    evidence: dict[str, Any] = Field(default_factory=dict)


class CaseResult(BaseModel):
    id: str
    signature: str
    family: Family
    operator: str
    target: str
    title: str
    description: str
    rationale: str
    expected_behavior: str
    payload: dict[str, Any]
    diff: str = ""
    trace: dict[str, Any] = Field(default_factory=dict)
    payload_hash: str = ""
    outcome: CaseOutcome
    finding_id: str | None = None


class Finding(BaseModel):
    id: str
    run_id: str
    case_id: str
    item_id: str
    signature: str
    family: Family
    severity: Severity
    title: str
    expected: str
    observed: str
    explanation: str
    recommended_action: str
    evidence: dict[str, Any] = Field(default_factory=dict)
    label: Literal["valid_defect", "acceptable_variation", "false_alarm"] | None = None
    label_note: str | None = None
    labeled_at: str | None = None
    labeled_by: str | None = None


class RunSummary(BaseModel):
    run_id: str
    item_id: str
    item_version: int
    created_at: str
    grader_name: str
    grader_profile: str
    families: list[Family]
    total: int
    passed: int
    defects: int
    inconclusive: int
    by_severity: dict[str, int]
    labels: dict[str, int]


class RunReport(BaseModel):
    run_id: str
    item_id: str
    item_version: int
    created_at: str
    config: RunConfig
    grader: GraderProfileInfo
    baseline: GradeResult
    baseline_warning: str | None = None
    summary: dict[str, Any]
    cases: list[CaseResult]
    findings: list[Finding]


class ItemRecord(BaseModel):
    id: str
    version: int
    spec: AssessmentSpec
    created_at: str
    updated_at: str


class ItemSummary(BaseModel):
    id: str
    title: str
    question_type: QuestionType
    intended_competency: str
    version: int
    updated_at: str
    run_count: int = 0


class ItemVersionInfo(BaseModel):
    version: int
    created_at: str


class FindingLabelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Literal["valid_defect", "acceptable_variation", "false_alarm"]
    note: str = Field(default="", max_length=1000)

    @field_validator("note")
    @classmethod
    def _check_note_unicode(cls, value: str) -> str:
        _reject_surrogates(value)
        return value


class RegressionItem(BaseModel):
    signature: str
    family: str
    title: str
    status: Literal["resolved", "persisting", "new", "still_passing", "added", "removed", "inconclusive"]
    base_verdict: str | None = None
    candidate_verdict: str | None = None
    base_severity: str | None = None
    candidate_severity: str | None = None


class RegressionReport(BaseModel):
    item_id: str
    base_run_id: str
    candidate_run_id: str
    base_created_at: str
    candidate_created_at: str
    item_version_changed: bool
    config_changed: bool
    summary: dict[str, int]
    items: list[RegressionItem]


class SeedResponse(BaseModel):
    created: list[str]
    skipped: list[str]

class MetricBucket(BaseModel):
    findings: int = 0
    labelled: int = 0
    unlabelled: int = 0
    valid_defect: int = 0
    acceptable_variation: int = 0
    false_alarm: int = 0
    precision: float | None = None

class LabelMetrics(BaseModel):
    """Faculty-review precision record aggregated over every stored run."""

    findings: int = 0
    labelled: int = 0
    unlabelled: int = 0
    valid_defect: int = 0
    acceptable_variation: int = 0
    false_alarm: int = 0
    precision: float | None = None
    by_family: dict[str, MetricBucket] = Field(default_factory=dict)
    by_grader: dict[str, MetricBucket] = Field(default_factory=dict)

class AuditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_ids: list[str] | None = Field(default=None, max_length=200)
    config: RunConfig = Field(default_factory=RunConfig)

    @field_validator("item_ids")
    @classmethod
    def _check_item_ids(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and not value:
            raise ValueError("item_ids must be omitted (all assessments) or contain at least one id")
        return value

class AuditItemResult(BaseModel):
    item_id: str
    title: str
    question_type: QuestionType
    version: int
    run_id: str
    robustness_score: float
    total: int
    passed: int
    defects: int
    inconclusive: int
    worst_severity: str | None = None

class AuditReport(BaseModel):
    created_at: str
    config: RunConfig
    totals: dict[str, Any]
    items: list[AuditItemResult]

class SpecChange(BaseModel):
    path: str
    kind: Literal["added", "removed", "changed"]
    before: Any = None
    after: Any = None

class VersionDiff(BaseModel):
    item_id: str
    from_version: int
    to_version: int
    changes: list[SpecChange]

class JobInfo(BaseModel):
    job_id: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    tenant_id: str = "default"
    item_id: str
    grader_profile: str
    run_id: str | None = None
    error: str | None = None
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    cancel_requested: bool = False


