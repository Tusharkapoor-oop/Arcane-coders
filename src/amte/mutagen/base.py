"""Mutation operator base types."""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from amte.schemas import AssessmentSpec, Family
from amte.textutil import sha256_text


@dataclass(frozen=True)
class GeneratedCase:
    """One concrete, traceable mutation test case."""

    family: Family
    operator: str
    signature: str
    target: str  # "answer" | "question" | "edge_inputs"
    title: str
    description: str
    rationale: str
    expected_behavior: str
    payload: dict[str, Any]
    diff: str = ""
    trace: dict[str, Any] = field(default_factory=dict)
    payload_hash: str = ""

    def finalize(self) -> GeneratedCase:
        digest = sha256_text(json.dumps(self.payload, sort_keys=True, ensure_ascii=False, default=str))
        return GeneratedCase(
            family=self.family,
            operator=self.operator,
            signature=self.signature,
            target=self.target,
            title=self.title,
            description=self.description,
            rationale=self.rationale,
            expected_behavior=self.expected_behavior,
            payload=self.payload,
            diff=self.diff,
            trace={**self.trace, "payload_hash": digest},
            payload_hash=digest,
        )


class MutationOperator(ABC):
    family: Family
    id: str
    name: str
    description: str

    @abstractmethod
    def applicable(self, spec: AssessmentSpec) -> bool:
        raise NotImplementedError

    @abstractmethod
    def generate(self, spec: AssessmentSpec) -> list[GeneratedCase]:
        raise NotImplementedError
