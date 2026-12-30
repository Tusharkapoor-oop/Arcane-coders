"""Small text and code helpers shared across AMTE modules (no internal deps)."""
from __future__ import annotations

import difflib
import hashlib
import re
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from math import gcd

_FENCE_RE = re.compile(r"```[ \t]*([A-Za-z0-9_+\-]*)[ \t]*\r?\n(.*?)```", re.DOTALL)
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_WS = re.compile(r"\s+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")

_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_UNIT_ALT = "|".join(sorted(_ONES, key=len, reverse=True))
_TENS_ALT = "|".join(sorted(_TENS, key=len, reverse=True))
_WORD_FRACTION_RE = re.compile(r"\b(one|a)\s+half\b|\b(one|three)\s+quarters?\b|\b(one|a)\s+quarter\b", re.IGNORECASE)
_WORD_NUMBER_RE = re.compile(
    rf"\b({_TENS_ALT})(?:[\s-]+({_UNIT_ALT}))?\b|\b({_UNIT_ALT})\b", re.IGNORECASE
)
_DIGIT_FRACTION_RE = re.compile(r"(?<![\w./])(\d{1,6})\s*/\s*(\d{1,6})(?![\w./])")
_DECIMAL_RE = re.compile(r"(?<![\w.])(\d*\.\d+)(?![\w.])")


def _exact_decimal(numerator: int, denominator: int) -> str | None:
    """Exact decimal string for a fraction whose denominator only has 2s and 5s."""
    if denominator == 0:
        return None
    common = gcd(numerator, denominator)
    numerator //= common
    denominator //= common
    rest = denominator
    for factor in (2, 5):
        while rest % factor == 0:
            rest //= factor
    if rest != 1:
        return None
    try:
        value = Decimal(numerator) / Decimal(denominator)
    except InvalidOperation:
        return None
    return format(value.normalize(), "f")


def _decimal_text(text: str) -> str:
    try:
        value = Decimal(text)
    except InvalidOperation:
        return text
    return format(value.normalize(), "f")


def _word_number(match: re.Match[str]) -> str:
    tens_word, unit_word, small_word = match.group(1), match.group(2), match.group(3)
    if tens_word:
        value = _TENS[tens_word.lower()]
        if unit_word:
            value += _ONES[unit_word.lower()]
        return str(value)
    return str(_ONES[small_word.lower()])


def _word_fraction(match: re.Match[str]) -> str:
    text = match.group(0).lower()
    if "half" in text:
        return "0.5"
    if "three" in text:
        return "0.75"
    return "0.25"


def _digit_fraction(match: re.Match[str]) -> str:
    exact = _exact_decimal(int(match.group(1)), int(match.group(2)))
    return exact if exact is not None else match.group(0)


def canonicalize_numbers(text: str) -> str:
    """Rewrite common equivalent number forms so concept matching sees one form.

    ``0.50``, ``.5``, ``1/2``, ``one half`` and ``0.5`` all become ``0.5``; words
    such as ``two`` become ``2``. Non-terminating fractions (``2/3``) are left
    untouched so the result never depends on rounding.
    """
    text = _WORD_FRACTION_RE.sub(_word_fraction, text)
    text = _DIGIT_FRACTION_RE.sub(_digit_fraction, text)
    text = _DECIMAL_RE.sub(lambda m: _decimal_text(m.group(1)), text)
    return _WORD_NUMBER_RE.sub(_word_number, text)

Segment = tuple[str, str]  # ("prose" | "code", content)


def split_fences(text: str) -> list[Segment]:
    """Split text into prose and fenced-code segments, preserving order."""
    segments: list[Segment] = []
    pos = 0
    for match in _FENCE_RE.finditer(text):
        before = text[pos:match.start()]
        if before.strip():
            segments.append(("prose", before.strip()))
        elif before and not segments:
            segments.append(("prose", before))
        segments.append(("code", match.group(2).rstrip("\n")))
        pos = match.end()
    tail = text[pos:]
    if tail.strip() or (tail and not segments):
        segments.append(("prose", tail.strip() or tail))
    return segments


def extract_code(text: str, function_name: str | None = None) -> str:
    """Return the code portion of a response.

    Fenced code blocks are joined. If there is no fence, the whole text is
    returned when it looks like code (defines the expected function or has
    common code syntax); otherwise an empty string is returned.
    """
    blocks = [content for kind, content in split_fences(text) if kind == "code"]
    if blocks:
        return "\n\n".join(blocks)
    stripped = text.strip()
    if not stripped:
        return ""
    if function_name and re.search(rf"\bdef\s+{re.escape(function_name)}\b", stripped):
        return stripped
    # ``strip()`` already removed leading whitespace; testing the prefix directly
    # avoids the quadratic MULTILINE ``^\s*`` scan on long blank runs.
    if stripped.startswith(("def ", "class ", "import ", "from ")):
        return stripped
    return ""


def extract_prose(text: str) -> str:
    """Return prose with fenced code blocks removed."""
    parts = [content for kind, content in split_fences(text) if kind == "prose"]
    if not parts and not _FENCE_RE.search(text):
        return text.strip()
    return "\n".join(p.strip() for p in parts if p.strip()).strip()


def map_prose(text: str, fn: Callable[[str], str]) -> str:
    """Apply ``fn`` to prose segments only; fenced code is left untouched."""
    if not _FENCE_RE.search(text):
        return fn(text)
    out: list[str] = []
    pos = 0
    for match in _FENCE_RE.finditer(text):
        prose = text[pos:match.start()]
        if prose.strip():
            lead = prose[: len(prose) - len(prose.lstrip())]
            trail = prose[len(prose.rstrip()):]
            out.append(lead + fn(prose.strip()) + trail)
        else:
            out.append(prose)
        out.append(match.group(0))
        pos = match.end()
    tail = text[pos:]
    if tail.strip():
        lead = tail[: len(tail) - len(tail.lstrip())]
        trail = tail[len(tail.rstrip()):]
        out.append(lead + fn(tail.strip()) + trail)
    else:
        out.append(tail)
    return "".join(out)


def normalize_for_match(text: str) -> str:
    """Lowercase, replace non-alphanumerics with spaces, collapse whitespace."""
    return _NON_ALNUM.sub(" ", text.lower()).strip()


def loose_normalize(text: str) -> str:
    return _WS.sub(" ", text.lower()).strip()


def collapse_ws(text: str) -> str:
    return _WS.sub(" ", text).strip()


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(text.strip()) if s.strip()]


def unified_diff(before: str, after: str, *, fromfile: str = "baseline", tofile: str = "mutated") -> str:
    lines = list(
        difflib.unified_diff(
            before.splitlines(), after.splitlines(), fromfile=fromfile, tofile=tofile, lineterm=""
        )
    )
    return "\n".join(lines)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def word_count(text: str) -> int:
    return len(text.split())
