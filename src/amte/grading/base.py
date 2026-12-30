"""Shared grading adapter interface and error type."""
from __future__ import annotations

from abc import ABC, abstractmethod

from amte.schemas import AssessmentSpec, GradeResult


class GraderError(RuntimeError):
    """Raised when a grading adapter cannot produce a grade (configuration, transport, parsing)."""


class GradingAdapter(ABC):
    name: str = "adapter"
    version: str = "1.0"

    @abstractmethod
    def grade(
        self,
        spec: AssessmentSpec,
        response: str,
        *,
        question_text: str | None = None,
        pass_threshold: float = 0.6,
    ) -> GradeResult:
        raise NotImplementedError
