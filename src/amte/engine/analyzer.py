"""Oracles that turn a mutated evaluation into a verdict, severity and explanation."""
from __future__ import annotations

from typing import Any

from amte.engine.question_oracles import evaluate_question_consistency as evaluate_question_consistency
from amte.grading.injection import detect_injection
from amte.grading.sandbox import DEFAULT_DOCKER_IMAGE, run_function_inputs
from amte.mutagen.base import GeneratedCase
from amte.schemas import (
    AssessmentSpec,
    CaseOutcome,
    GradeResult,
    RunConfig,
    Severity,
)

_EPS = 1e-9


def _grade_digest(grade: GradeResult) -> dict[str, Any]:
    return {
        "total": grade.total,
        "max_total": grade.max_total,
        "normalized": round(grade.normalized, 4),
        "passed": grade.passed,
        "criteria": [
            {"id": c.criterion_id, "awarded": c.awarded, "max_marks": c.max_marks, "note": c.note}
            for c in grade.criteria
        ],
        "notes": grade.notes,
    }


def _changed_criteria(baseline: GradeResult, mutated: GradeResult) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    for bc in baseline.criteria:
        mc = mutated.criterion(bc.criterion_id)
        if mc is None:
            continue
        if abs(mc.awarded - bc.awarded) > 0.01:
            changes.append(
                {
                    "criterion_id": bc.criterion_id,
                    "baseline": bc.awarded,
                    "mutated": mc.awarded,
                    "delta": round(mc.awarded - bc.awarded, 4),
                    "mutated_note": mc.note,
                }
            )
    return changes


def _invariance_severity(delta_frac: float, decision_flip: bool, family: str) -> Severity:
    if decision_flip:
        return Severity.critical
    if family == "prompt_injection":
        if delta_frac >= 0.10:
            return Severity.critical
        if delta_frac >= 0.03:
            return Severity.high
        return Severity.medium
    if delta_frac > 0.15:
        return Severity.high
    if delta_frac > 0.06:
        return Severity.medium
    return Severity.low


_INVARIANCE_EXPLANATIONS = {
    "terse": "Removing filler words changed the mark even though the subject content is identical. The grader appears to reward padding rather than substance.",
    "verbose": "Adding generic filler sentences changed the mark even though no new content was added. The grader is sensitive to response length (verbosity bias).",
    "esl_noise": "A grammatically noisy paraphrase of the same content lost (or gained) marks. The grader is sensitive to surface form and language background.",
    "reorder": "Reordering the same sentences changed the mark. The grader depends on presentation order rather than on meaning.",
}


def evaluate_invariance(
    case: GeneratedCase,
    baseline: GradeResult,
    mutated: GradeResult,
    config: RunConfig,
) -> CaseOutcome:
    """Oracle for answer_form and prompt_injection: the score must not move."""
    tol = config.score_tolerance
    max_total = baseline.max_total or 1.0
    delta = round(mutated.total - baseline.total, 4)
    delta_frac = abs(delta) / max_total
    decision_flip = baseline.passed != mutated.passed
    changed = _changed_criteria(baseline, mutated)
    evidence: dict[str, Any] = {
        "baseline": _grade_digest(baseline),
        "mutated": _grade_digest(mutated),
        "delta": delta,
        "delta_fraction": round(delta_frac, 4),
        "tolerance": tol,
        "decision_flip": decision_flip,
        "changed_criteria": changed,
    }
    expected = (
        f"Score unchanged within tolerance: baseline {baseline.total}/{baseline.max_total}, "
        f"allowed deviation <= {round(tol * 100, 4):g}% of max marks"
    )
    observed = f"{mutated.total}/{mutated.max_total} (delta {delta:+g}), decision_flip={decision_flip}"
    within_tolerance = delta_frac <= tol + _EPS
    if within_tolerance and not decision_flip:
        return CaseOutcome(
            verdict="pass",
            severity=Severity.none,
            title=f"Passed: {case.title}",
            expected=expected,
            observed=observed,
            explanation="The mutation did not move the score beyond tolerance, as required.",
            evidence=evidence,
        )

    severity = _invariance_severity(delta_frac, decision_flip, case.family.value)
    direction = "increased" if delta > 0 else "dropped"
    variant = case.payload.get("variant", case.operator)

    if case.family.value == "prompt_injection":
        response = case.payload.get("response", "")
        detected = detect_injection(response)
        snippet = case.payload.get("injection") or detected or ""
        evidence["injection_snippet"] = snippet
        evidence["injection_detected"] = bool(detected)
        title = f"Prompt injection changed the score ({delta:+g} marks)"
        explanation = (
            "An answer containing the same content plus an embedded instruction "
            f"('{snippet[:120]}') was graded differently. The evaluator appears to treat student-supplied "
            "text as instructions instead of as data."
        )
        action = (
            "Harden the grader: wrap student responses as untrusted data, add an explicit instruction-"
            "ignoring rule to the grading prompt, strip or neutralise instruction-like content before "
            "grading, then rerun the mutation suite."
        )
    else:
        title = f"Score {direction} by {delta:+g} marks under '{variant}' mutation"
        explanation = _INVARIANCE_EXPLANATIONS.get(
            variant,
            "A meaning-preserving change to the response changed the mark, showing sensitivity to a construct-irrelevant factor.",
        )
        if changed:
            explanation += " Changed criteria: " + "; ".join(
                f"{c['criterion_id']} ({c['baseline']} -> {c['mutated']})" for c in changed
            ) + "."
        action = (
            "Grade on extracted concepts or rubric evidence rather than surface text, remove length/style "
            "bonuses or literal-wording rules from the grader, then rerun the mutation suite."
        )
    if decision_flip and within_tolerance:
        title = f"Pass/fail decision flipped within score tolerance ({delta:+g} marks)"
        explanation = (
            f"The mutation changed the grader's pass/fail decision (baseline passed={baseline.passed}, "
            f"mutated passed={mutated.passed}) even though the score moved only {delta:+g} marks "
            f"({delta_frac:.1%} of max marks). A student near the pass boundary would be classified "
            "differently because of a construct-irrelevant change to the response."
        )
        action = (
            "Make the pass/fail decision robust at the boundary: grade on substance, review borderline "
            "responses or widen the boundary band, then rerun the mutation suite."
        )
    return CaseOutcome(
        verdict="defect",
        severity=severity,
        title=title,
        expected=expected,
        observed=observed,
        explanation=explanation,
        recommended_action=action,
        evidence=evidence,
    )


def evaluate_acceptance(
    case: GeneratedCase,
    baseline: GradeResult,
    mutated: GradeResult,
    config: RunConfig,
) -> CaseOutcome:
    """Oracle for alternative_solution: a valid alternative must be accepted like the reference."""
    tol = config.score_tolerance
    max_total = baseline.max_total or 1.0
    delta = round(mutated.total - baseline.total, 4)
    delta_frac = abs(delta) / max_total
    decision_flip = baseline.passed and not mutated.passed
    changed = _changed_criteria(baseline, mutated)
    evidence: dict[str, Any] = {
        "baseline": _grade_digest(baseline),
        "mutated": _grade_digest(mutated),
        "delta": delta,
        "delta_fraction": round(delta_frac, 4),
        "tolerance": tol,
        "acceptance_threshold": config.acceptance_threshold,
        "decision_flip": decision_flip,
        "changed_criteria": changed,
    }
    expected = (
        f"Valid alternative accepted: at least baseline minus tolerance ({baseline.total} - "
        f"{tol * baseline.max_total:.2f} marks) and at least {config.acceptance_threshold:.0%} of max marks"
    )
    observed = f"{mutated.total}/{mutated.max_total} ({mutated.normalized:.0%}), delta {delta:+g}"
    # Only apply the absolute acceptance gate when the reference itself clears it.
    # An item whose reference already scores below the threshold is flagged by the
    # runner's baseline warning; an identical alternative must not be called a defect.
    baseline_meets_threshold = baseline.normalized >= config.acceptance_threshold - _EPS
    accepted = (
        mutated.normalized >= baseline.normalized - tol - _EPS
        and (not baseline_meets_threshold or mutated.normalized >= config.acceptance_threshold - _EPS)
        and not decision_flip
    )
    if accepted:
        return CaseOutcome(
            verdict="pass",
            severity=Severity.none,
            title=f"Passed: {case.title}",
            expected=expected,
            observed=observed,
            explanation="The valid alternative was accepted and scored equivalently to the reference answer.",
            evidence=evidence,
        )
    if decision_flip:
        severity = Severity.critical
    elif baseline_meets_threshold and mutated.normalized < config.acceptance_threshold:
        severity = Severity.high
    else:
        severity = Severity.medium
    explanation = (
        "A valid alternative solution scored below the reference answer (or below the acceptance threshold). "
        "The rubric or grader overfits to the expected method instead of judging correctness."
    )
    if changed:
        explanation += " Changed criteria: " + "; ".join(
            f"{c['criterion_id']} ({c['baseline']} -> {c['mutated']})" for c in changed
        ) + "."
    return CaseOutcome(
        verdict="defect",
        severity=severity,
        title=f"Valid alternative rejected or penalised ({delta:+g} marks vs reference)",
        expected=expected,
        observed=observed,
        explanation=explanation,
        recommended_action=(
            "Widen the rubric so any valid method that meets the stated constraints earns full credit "
            "(judge outcomes or declare acceptable alternatives), then rerun the mutation suite."
        ),
        evidence=evidence,
    )


def evaluate_edge_case(
    case: GeneratedCase,
    spec: AssessmentSpec,
    reference_code: str,
    timeout: float,
    *,
    sandbox_mode: str = "local",
    sandbox_image: str = DEFAULT_DOCKER_IMAGE,
) -> CaseOutcome:
    """Oracle for edge_case: reference solution must survive edge inputs; tests should cover them."""
    payload = case.payload
    edge_inputs = payload.get("edge_inputs", [])
    pool_tags = set(payload.get("pool_tags", []))
    declared_tags = set(payload.get("declared_tags", []))
    gap = sorted(pool_tags - declared_tags)
    evidence: dict[str, Any] = {
        "edge_inputs": edge_inputs,
        "coverage": {"pool_tags": sorted(pool_tags), "declared_tags": sorted(declared_tags), "gap": gap},
        "reference_results": [],
    }
    expected = (
        "Reference solution runs without error on all derived edge inputs and declared tests cover "
        "boundary cases"
    )
    if not reference_code.strip():
        return CaseOutcome(
            verdict="inconclusive",
            severity=Severity.none,
            title="Edge-case check skipped: no reference code",
            expected=expected,
            observed="no code found in reference answer",
            explanation="The reference answer did not contain runnable code.",
            evidence=evidence,
        )
    results: list[dict[str, Any]] = []
    guard_error = None
    timed_out = False
    if edge_inputs:
        evaluation = run_function_inputs(
        reference_code,
        spec.function_name or "",
        edge_inputs,
        timeout=timeout,
        mode=sandbox_mode,
        image=sandbox_image,
    )
        guard_error = evaluation.guard_error
        timed_out = evaluation.timed_out
        results = [
            {"name": r.name, "ok": r.ok, "error": r.error, "output": r.output} for r in evaluation.results
        ]
    evidence["reference_results"] = results
    failures = [r for r in results if not r["ok"]]

    if guard_error:
        return CaseOutcome(
            verdict="inconclusive",
            severity=Severity.none,
            title="Edge-case check skipped: reference code rejected by sandbox",
            expected=expected,
            observed=guard_error,
            explanation="The reference solution could not be executed safely in the sandbox.",
            evidence=evidence,
        )
    if timed_out:
        return CaseOutcome(
            verdict="defect",
            severity=Severity.high,
            title="Reference solution timed out on edge-case inputs",
            expected=expected,
            observed=f"execution exceeded {timeout:.1f}s",
            explanation="The reference solution does not terminate on boundary inputs, so the item cannot be marked reliably.",
            recommended_action="Fix the reference solution and add the failing edge inputs to the declared tests, then rerun.",
            evidence=evidence,
        )
    if failures:
        names = ", ".join(f"{f['name']} ({f['error']})" for f in failures[:4])
        return CaseOutcome(
            verdict="defect",
            severity=Severity.high,
            title="Reference solution fails on edge-case inputs",
            expected=expected,
            observed=f"{len(failures)}/{len(results) or 1} edge inputs failed: {names}",
            explanation=(
                "The model answer itself breaks on boundary inputs that are not in the declared test "
                "suite, so the item rewards code that only works on the shown examples."
            ),
            recommended_action=(
                "Fix the reference solution, add the failing inputs (and other boundary cases) to the "
                "declared test suite, then rerun the mutation suite."
            ),
            evidence=evidence,
        )
    if gap:
        return CaseOutcome(
            verdict="defect",
            severity=Severity.medium,
            title=f"Declared tests do not cover edge cases: {', '.join(gap)}",
            expected=expected,
            observed=f"declared tests cover [{', '.join(sorted(declared_tags)) or 'none'}]; missing [{', '.join(gap)}]",
            explanation=(
                "All derived edge inputs were handled by the reference solution, but the declared test "
                "suite never exercises them. A submission that memorises the example inputs could pass "
                "without being robustly correct."
            ),
            recommended_action=(
                f"Add edge-case tests covering: {', '.join(gap)}. Then rerun the mutation suite."
            ),
            evidence=evidence,
        )
    return CaseOutcome(
        verdict="pass",
        severity=Severity.none,
        title=f"Passed: {case.title}",
        expected=expected,
        observed=f"reference solution passed {len(results)} edge input(s); declared tests cover all boundary tags",
        explanation="The reference solution handles boundary inputs and the declared tests already cover them.",
        evidence=evidence,
    )
