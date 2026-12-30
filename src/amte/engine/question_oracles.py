"""Question-consistency oracles for the question_ambiguity family."""
from __future__ import annotations

from typing import Any

from amte.mutagen.base import GeneratedCase
from amte.schemas import AssessmentSpec, CaseOutcome, GradeResult, Severity
from amte.textutil import loose_normalize


def _signal_gaps(question: str, spec: AssessmentSpec) -> tuple[list[dict[str, Any]], list[str]]:
    """Rubric and competency signals that the question text does not announce."""
    normalized_question = loose_normalize(question)
    missing_signals: list[dict[str, Any]] = []
    for criterion in spec.rubric:
        for signal in criterion.question_signals:
            norm = loose_normalize(signal)
            if not norm or norm not in normalized_question:
                missing_signals.append(
                    {
                        "criterion_id": criterion.id,
                        "criterion_name": criterion.name,
                        "signal": signal,
                        "max_marks": criterion.max_marks,
                    }
                )
    missing_competency: list[str] = []
    for signal in spec.competency_signals:
        norm = loose_normalize(signal)
        if not norm or norm not in normalized_question:
            missing_competency.append(signal)
    return missing_signals, missing_competency


def _unannounced_outcome(
    case: GeneratedCase,
    spec: AssessmentSpec,
    baseline: GradeResult,
) -> CaseOutcome:
    question = spec.question_text
    missing_signals, missing_competency = _signal_gaps(question, spec)
    # Count each criterion once even when several of its signals are missing.
    staked_criteria = {m["criterion_id"] for m in missing_signals}
    marks_at_stake = sum(c.max_marks for c in spec.rubric if c.id in staked_criteria)
    frac = marks_at_stake / baseline.max_total if baseline.max_total else 0.0
    evidence: dict[str, Any] = {
        "question_text": question,
        "variant": "unannounced_requirement",
        "missing_signals": missing_signals,
        "missing_competency_signals": missing_competency,
        "marks_at_stake": marks_at_stake,
        "marks_fraction": round(frac, 4),
    }
    expected = "Every rubric signal and competency signal the item grades is announced in the question"
    if not missing_signals and not missing_competency:
        return CaseOutcome(
            verdict="pass",
            severity=Severity.none,
            title=f"Passed: {case.title}",
            expected=expected,
            observed="All declared rubric and competency signals appear in the question",
            explanation="The question states every requirement that the rubric grades on.",
            evidence=evidence,
        )
    parts: list[str] = []
    for m in missing_signals:
        parts.append(
            f"criterion '{m['criterion_id']}' ({m['max_marks']} marks) is graded on signal "
            f"'{m['signal']}', which the question never states"
        )
    for sig in missing_competency:
        parts.append(f"competency signal '{sig}' is never stated in the question")
    if missing_signals and missing_competency:
        title = "Rubric grades unannounced requirements and the intended competency is not signalled"
    elif missing_signals:
        noun = "criterion" if len(staked_criteria) == 1 else "criteria"
        title = f"{len(staked_criteria)} rubric {noun} never stated in the question"
    else:
        title = "Intended competency signal is never stated in the question"
    severity = Severity.high if (frac >= 0.30 or (missing_competency and missing_signals)) else Severity.medium
    return CaseOutcome(
        verdict="defect",
        severity=severity,
        title=title,
        expected=expected,
        observed="; ".join(parts),
        explanation=(
            "The rubric grades a requirement (or measures a competency) that the original question "
            "never announces. Students would be marked against a rule they were never given. "
            "Question: '" + question[:160] + "'."
        ),
        recommended_action=(
            "State the requirement in the question text or link the criterion to wording the question "
            "actually uses (update question_signals), then rerun the mutation suite."
        ),
        evidence=evidence,
    )


def _ambiguous_wording_outcome(case: GeneratedCase, spec: AssessmentSpec) -> CaseOutcome:
    from amte.mutagen.text_ops import find_ambiguity_markers

    question = spec.question_text
    markers = find_ambiguity_markers(question)
    evidence: dict[str, Any] = {
        "question_text": question,
        "variant": "ambiguous_wording",
        "ambiguous_markers": markers,
    }
    expected = "The question states its requirements with explicit, unambiguous wording"
    if not markers:
        return CaseOutcome(
            verdict="pass",
            severity=Severity.none,
            title=f"Passed: {case.title}",
            expected=expected,
            observed="No vague or hedged wording markers found",
            explanation="The question wording does not use the hedges that commonly create ambiguity.",
            evidence=evidence,
        )
    strong = any(m["severity"] == "medium" for m in markers)
    severity = Severity.medium if strong else Severity.low
    shown = ", ".join(f"'{m['text']}'" for m in markers)
    return CaseOutcome(
        verdict="defect",
        severity=severity,
        title=f"Vague or hedged wording in the question ({len(markers)} marker(s))",
        expected=expected,
        observed=f"Hedged wording found: {shown}",
        explanation=(
            "The question uses wording that admits several readings (" + shown + "). Students can "
            "interpret the task differently from the intended construct, so the item may measure a "
            "different skill or difficulty than planned."
        ),
        recommended_action=(
            "Replace the hedged wording with explicit criteria (what exactly, how many, which cases) "
            "or anchor it in the rubric, then rerun the mutation suite."
        ),
        evidence=evidence,
    )


def evaluate_question_consistency(
    case: GeneratedCase,
    spec: AssessmentSpec,
    baseline: GradeResult,
) -> CaseOutcome:
    """Oracle for question_ambiguity.

    Static cases judge the *original* item: rubric/competency signals that the
    question never announces, and vague wording. Wording probes are validity
    checks: a probe that deletes rubric-graded wording is an invalid mutant and
    is reported as inconclusive, never as a defect.
    """
    variant = case.payload.get("variant")
    if variant == "unannounced_requirement":
        return _unannounced_outcome(case, spec, baseline)
    if variant == "ambiguous_wording":
        return _ambiguous_wording_outcome(case, spec)

    original_question = spec.question_text
    mutated_question = case.payload.get("question_text", "")
    # Only count signals the original question announced and the rewording dropped.
    orig_missing, orig_missing_comp = _signal_gaps(original_question, spec)
    mut_missing, mut_missing_comp = _signal_gaps(mutated_question, spec)
    orig_gap_keys = {(m["criterion_id"], m["signal"]) for m in orig_missing}
    missing_signals = [m for m in mut_missing if (m["criterion_id"], m["signal"]) not in orig_gap_keys]
    missing_competency = [s for s in mut_missing_comp if s not in orig_missing_comp]
    evidence: dict[str, Any] = {
        "mutated_question": mutated_question,
        "variant": variant,
        "mutation_valid": not missing_signals and not missing_competency,
        "missing_signals": missing_signals,
        "missing_competency_signals": missing_competency,
    }
    expected = "The rewording keeps every rubric-graded and competency signal stated in the question"
    if missing_signals or missing_competency:
        parts = [
            f"criterion '{m['criterion_id']}' relies on signal '{m['signal']}', removed by the rewording"
            for m in missing_signals
        ] + [f"competency signal '{sig}' removed by the rewording" for sig in missing_competency]
        return CaseOutcome(
            verdict="inconclusive",
            severity=Severity.none,
            title=f"Not a valid mutant: {case.title}",
            expected=expected,
            observed="; ".join(parts),
            explanation=(
                "This wording probe removed rubric-graded wording, so the mutated question no longer "
                "measures the same construct. It is a mutation-validity failure, not a defect of the item."
            ),
            evidence=evidence,
        )
    return CaseOutcome(
        verdict="pass",
        severity=Severity.none,
        title=f"Passed: {case.title}",
        expected=expected,
        observed="Graded wording survived the rewording",
        explanation=(
            "The rewording keeps every rubric-graded and competency signal stated, so the probe did "
            "not change what the question asks."
        ),
        evidence=evidence,
    )
