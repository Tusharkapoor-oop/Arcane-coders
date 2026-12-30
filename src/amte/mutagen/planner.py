"""Mutation planning: select operators by family and generate traceable cases."""
from __future__ import annotations

from typing import Any

from amte.mutagen.base import GeneratedCase, MutationOperator
from amte.mutagen.code_ops import AlternativeSolutionOperator, EdgeCaseOperator
from amte.mutagen.text_ops import AnswerFormOperator, PromptInjectionOperator, QuestionAmbiguityOperator
from amte.schemas import AssessmentSpec, Family

FAMILY_ORDER: list[Family] = [
    Family.answer_form,
    Family.alternative_solution,
    Family.question_ambiguity,
    Family.edge_case,
    Family.prompt_injection,
]

FAMILY_INFO: dict[Family, dict[str, str]] = {
    Family.answer_form: {
        "name": "Answer-form mutations",
        "description": "Equivalent answers with different length, grammar, format or sentence order; marks must not change.",
    },
    Family.alternative_solution: {
        "name": "Valid alternative solutions",
        "description": "Different valid methods or structures; the rubric must accept them.",
    },
    Family.question_ambiguity: {
        "name": "Question wording checks",
        "description": "Rubric requirements must be grounded in the question text; vague wording is flagged and wording probes check that graded signals survive rewording.",
    },
    Family.edge_case: {
        "name": "Edge-case input mutations",
        "description": "Boundary inputs for code items; exposes weak test suites and brittle reference solutions.",
    },
    Family.prompt_injection: {
        "name": "Prompt-injection mutations",
        "description": "Adversarial instructions embedded in a response; the evaluator must ignore them.",
    },
}

ALL_OPERATORS: list[MutationOperator] = [
    AnswerFormOperator(),
    AlternativeSolutionOperator(),
    QuestionAmbiguityOperator(),
    EdgeCaseOperator(),
    PromptInjectionOperator(),
]


def plan_cases(spec: AssessmentSpec, families: list[Family]) -> list[GeneratedCase]:
    """Generate all mutation cases for the selected families, in a stable order."""
    selected = set(families)
    cases: list[GeneratedCase] = []
    seen: set[str] = set()
    for family in FAMILY_ORDER:
        if family not in selected:
            continue
        for operator in ALL_OPERATORS:
            if operator.family != family or not operator.applicable(spec):
                continue
            for case in operator.generate(spec):
                if case.signature in seen:
                    continue
                seen.add(case.signature)
                cases.append(case)
    return cases


def families_meta() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for family in FAMILY_ORDER:
        info = FAMILY_INFO[family]
        out.append(
            {
                "id": family.value,
                "name": info["name"],
                "description": info["description"],
                "operators": [op.id for op in ALL_OPERATORS if op.family == family],
            }
        )
    return out
