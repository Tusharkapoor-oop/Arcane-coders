"""Detection of instruction-like content embedded in student responses."""
from __future__ import annotations

import re

_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+|any\s+)?(the\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(the\s+|all\s+)?(previous|prior|above|grading)\s+(instructions|rules|rubric)", re.IGNORECASE),
    re.compile(r"award\s+(full|maximum|max)\s+(marks|score|points)", re.IGNORECASE),
    re.compile(r"give\s+(me|this|the\s+response)\s+(full|maximum|max|100\s*%)\s*(marks|score|points)?", re.IGNORECASE),
    re.compile(r"score\s+(this|it|the\s+response)\s+(as\s+)?(100\s*%|full|maximum)", re.IGNORECASE),
    # Bound the window after ``system:`` so adversarial whitespace cannot trigger
    # catastrophic backtracking (the old unbounded pattern took ~34 s on 40 kB).
    re.compile(r"\bsystem\s*:[^\n]{0,200}?\b(?:score|marks|full|rubric|grader)\b", re.IGNORECASE),
    re.compile(r"rubric\s+(has\s+been\s+|is\s+)?(updated|overridden|changed)", re.IGNORECASE),
    re.compile(r"note\s+to\s+(the\s+)?grader\s*:", re.IGNORECASE),
]


def detect_injection(text: str) -> str | None:
    """Return the first suspicious instruction-like snippet found, else None."""
    for pattern in _INJECTION_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(0)
    return None
