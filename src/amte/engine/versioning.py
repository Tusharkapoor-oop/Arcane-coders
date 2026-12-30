"""Structured diff between two versions of an assessment specification."""
from __future__ import annotations

from typing import Any

from amte.schemas import AssessmentSpec, SpecChange

MAX_CHANGES = 200


def _diff_value(path: str, before: Any, after: Any, out: list[SpecChange]) -> None:
    if len(out) >= MAX_CHANGES or before == after:
        return
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) | set(after)):
            child = f"{path}.{key}" if path else str(key)
            if key not in after:
                out.append(SpecChange(path=child, kind="removed", before=before[key], after=None))
            elif key not in before:
                out.append(SpecChange(path=child, kind="added", before=None, after=after[key]))
            else:
                _diff_value(child, before[key], after[key], out)
        return
    if isinstance(before, list) and isinstance(after, list):
        for index in range(max(len(before), len(after))):
            child = f"{path}[{index}]"
            if index >= len(after):
                out.append(SpecChange(path=child, kind="removed", before=before[index], after=None))
            elif index >= len(before):
                out.append(SpecChange(path=child, kind="added", before=None, after=after[index]))
            else:
                _diff_value(child, before[index], after[index], out)
        return
    out.append(SpecChange(path=path, kind="changed", before=before, after=after))


def diff_specs(before: AssessmentSpec, after: AssessmentSpec) -> list[SpecChange]:
    """Return leaf-level added/removed/changed entries between two specs."""
    out: list[SpecChange] = []
    _diff_value("", before.model_dump(mode="json"), after.model_dump(mode="json"), out)
    return out
