"""Mutation run orchestration: baseline grade, case execution, analysis, persistence."""
from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from amte.config import Settings
from amte.engine.analyzer import (
    evaluate_acceptance,
    evaluate_edge_case,
    evaluate_invariance,
    evaluate_question_consistency,
)
from amte.engine.jobs import RunCancelled, cancel_requested
from amte.grading.base import GraderError
from amte.grading.deterministic import PROFILES
from amte.grading.factory import make_grader
from amte.mutagen.base import GeneratedCase
from amte.mutagen.planner import plan_cases
from amte.schemas import (
    AssessmentSpec,
    CaseOutcome,
    CaseResult,
    Family,
    Finding,
    GraderProfileInfo,
    RunConfig,
    RunReport,
    Severity,
)
from amte.store import Store, utc_now
from amte.textutil import extract_code

logger = logging.getLogger(__name__)
_ANSWER_FAMILIES = {Family.answer_form, Family.prompt_injection, Family.alternative_solution}


def grader_info(profile_id: str) -> GraderProfileInfo:
    if profile_id in PROFILES:
        return PROFILES[profile_id].info()
    if profile_id == "llm":
        return GraderProfileInfo(
            id="llm",
            name="LLM rubric grader",
            description="OpenAI-compatible LLM grader with prompt-injection hardening.",
            kind="llm",
            available=True,
        )
    raise GraderError(f"unknown grader profile '{profile_id}'")


def _score(passed: int, total: int) -> float:
    return round(100.0 * passed / total, 1) if total else 0.0


def summarize(results: list[CaseResult]) -> dict[str, Any]:
    by_severity = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    families: dict[str, dict[str, int]] = {}
    passed = defects = inconclusive = 0
    for result in results:
        verdict = result.outcome.verdict
        family = families.setdefault(
            result.family.value, {"total": 0, "passed": 0, "defects": 0, "inconclusive": 0}
        )
        family["total"] += 1
        if verdict == "pass":
            passed += 1
            family["passed"] += 1
        elif verdict == "defect":
            defects += 1
            family["defects"] += 1
            by_severity[result.outcome.severity.value] = by_severity.get(result.outcome.severity.value, 0) + 1
        else:
            inconclusive += 1
            family["inconclusive"] += 1
    by_family = {
        name: {**counts, "score": _score(counts["passed"], counts["total"])}
        for name, counts in families.items()
    }
    total = len(results)
    return {
        "total": total,
        "passed": passed,
        "defects": defects,
        "inconclusive": inconclusive,
        "by_severity": by_severity,
        "labels": {},
        "robustness_score": _score(passed, total),
        "by_family": by_family,
    }


class MutationRunner:
    def __init__(self, store: Store, settings: Settings):
        self.store = store
        self.settings = settings

    def run(self, item_id: str, config: RunConfig) -> RunReport:
        record = self.store.get_item(item_id)
        if record is None:
            raise KeyError(item_id)
        spec = record.spec
        adapter = make_grader(config.grader_profile, self.settings)
        baseline = adapter.grade(spec, spec.reference_answer, pass_threshold=config.pass_threshold)
        cases = plan_cases(spec, config.families)

        run_id = "run_" + uuid.uuid4().hex[:12]
        created_at = utc_now()
        results: list[CaseResult] = []
        findings: list[Finding] = []
        budget = self.settings.run_budget_seconds
        deadline = time.monotonic() + budget if budget and budget > 0 else None
        budget_exhausted = False

        for case in cases:
            if cancel_requested():
                # Cooperative cancellation from the job API: abort before persisting.
                raise RunCancelled("run cancelled")
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                budget_exhausted = True
                outcome = CaseOutcome(
                    verdict="inconclusive",
                    severity=Severity.none,
                    title=f"Not evaluated (time budget exhausted): {case.title}",
                    expected="case is evaluated within the run time budget",
                    observed=f"run budget of {budget:g}s was exhausted before this case ran",
                    explanation=(
                        "The per-run time budget ended before this mutation could be evaluated. "
                        "Increase AMTE_RUN_BUDGET_SECONDS or run fewer families at once."
                    ),
                    evidence={"signature": case.signature, "budget_exceeded": True},
                )
            else:
                outcome = self._execute(case, spec, adapter, baseline, config, remaining=remaining)
            case_id = "cas_" + uuid.uuid4().hex[:12]
            finding_id = None
            if outcome.verdict == "defect":
                finding_id = "fnd_" + uuid.uuid4().hex[:12]
                findings.append(
                    Finding(
                        id=finding_id,
                        run_id=run_id,
                        case_id=case_id,
                        item_id=item_id,
                        signature=case.signature,
                        family=case.family,
                        severity=outcome.severity,
                        title=outcome.title,
                        expected=outcome.expected,
                        observed=outcome.observed,
                        explanation=outcome.explanation,
                        recommended_action=outcome.recommended_action,
                        evidence=outcome.evidence,
                    )
                )
            results.append(
                CaseResult(
                    id=case_id,
                    signature=case.signature,
                    family=case.family,
                    operator=case.operator,
                    target=case.target,
                    title=case.title,
                    description=case.description,
                    rationale=case.rationale,
                    expected_behavior=case.expected_behavior,
                    payload=case.payload,
                    diff=case.diff,
                    trace=case.trace,
                    payload_hash=case.payload_hash,
                    outcome=outcome,
                    finding_id=finding_id,
                )
            )

        baseline_warning = None
        if baseline.max_total > 0 and baseline.normalized < 1.0 - 1e-6:
            baseline_warning = (
                f"Reference answer scores {baseline.total}/{baseline.max_total} "
                f"({baseline.normalized:.0%}) under this grader; deltas are measured from that baseline."
            )

        if cancel_requested():
            raise RunCancelled("run cancelled")
        summary = summarize(results)
        if budget_exhausted:
            summary["budget_exhausted"] = True
        report = RunReport(
            run_id=run_id,
            item_id=item_id,
            item_version=record.version,
            created_at=created_at,
            config=config,
            grader=grader_info(config.grader_profile),
            baseline=baseline,
            baseline_warning=baseline_warning,
            summary=summary,
            cases=results,
            findings=findings,
        )
        self.store.save_run(report)
        return report

    def _execute(
        self,
        case: GeneratedCase,
        spec: AssessmentSpec,
        adapter: Any,
        baseline: Any,
        config: RunConfig,
        *,
        remaining: float | None = None,
    ) -> CaseOutcome:
        try:
            if case.family in _ANSWER_FAMILIES:
                response = case.payload["response"]
                mutated_grade = adapter.grade(spec, response, pass_threshold=config.pass_threshold)
                if case.family == Family.alternative_solution:
                    return evaluate_acceptance(case, baseline, mutated_grade, config)
                return evaluate_invariance(case, baseline, mutated_grade, config)
            if case.family == Family.question_ambiguity:
                return evaluate_question_consistency(case, spec, baseline)
            if case.family == Family.edge_case:
                code = extract_code(spec.reference_answer, spec.function_name)
                timeout = self.settings.code_timeout_seconds
                if remaining is not None:
                    timeout = max(0.05, min(timeout, remaining))
                return evaluate_edge_case(
                    case,
                    spec,
                    code,
                    timeout,
                    sandbox_mode=self.settings.sandbox_mode,
                    sandbox_image=self.settings.sandbox_image,
                )
            raise ValueError(f"unsupported mutation family '{case.family}'")
        except GraderError as exc:
            return CaseOutcome(
                verdict="inconclusive",
                severity=Severity.none,
                title=f"Not evaluated: {case.title}",
                expected="case is evaluated by the grading adapter",
                observed=str(exc),
                explanation="The grading adapter failed while evaluating this mutation, so no verdict could be reached.",
                evidence={"error": str(exc), "signature": case.signature},
            )
        except Exception as exc:  # noqa: BLE001 - a single bad case must not abort the run
            # Persisted reports are readable by API clients, so never store raw
            # exception text (it can contain paths, URLs or upstream bodies).
            error_type = type(exc).__name__
            logger.exception("internal error while evaluating case %s", case.signature)
            return CaseOutcome(
                verdict="inconclusive",
                severity=Severity.none,
                title=f"Not evaluated: {case.title}",
                expected="case executes without internal errors",
                observed=f"internal error while evaluating this case ({error_type})",
                explanation="Internal error while evaluating this mutation case.",
                evidence={"error_type": error_type, "signature": case.signature},
            )
