"""Small shared helpers for the SQLite persistence layer."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def dumps(value: Any) -> str:
    # ASCII escaping keeps storage safe even if a caller bypasses schema validation
    # with a lone surrogate; json.loads restores the original characters.
    return json.dumps(value, ensure_ascii=True, sort_keys=True, default=str)


def clean_text(value: str, field: str, max_length: int) -> str:
    """Strip and validate a short display name; reject empty, overlong or surrogate text."""
    text = (value or "").strip()
    if not text or len(text) > max_length:
        raise ValueError(f"{field} must be 1-{max_length} characters")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{field} contains an unpaired surrogate") from exc
    return text
