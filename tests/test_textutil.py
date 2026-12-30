from __future__ import annotations

from amte.textutil import (
    collapse_ws,
    extract_code,
    extract_prose,
    loose_normalize,
    map_prose,
    normalize_for_match,
    sha256_text,
    split_fences,
    split_sentences,
    unified_diff,
    word_count,
)

TEXT = "Intro prose.\n\n```python\ndef add(a, b):\n    return a + b\n```\n\nClosing prose."


def test_split_fences_preserves_order():
    segments = split_fences(TEXT)
    assert [kind for kind, _ in segments] == ["prose", "code", "prose"]
    assert segments[1][1].startswith("def add(a, b):")
    assert segments[2][1] == "Closing prose."


def test_extract_code_and_prose():
    code = extract_code(TEXT)
    assert "def add(a, b):" in code
    assert "Closing prose" not in code
    prose = extract_prose(TEXT)
    assert "Intro prose." in prose and "Closing prose." in prose
    assert "def add" not in prose


def test_extract_code_without_fence():
    raw = "def solve(values):\n    return sorted(values)\n"
    assert extract_code(raw, "solve").startswith("def solve")
    assert extract_code("Just some prose.", "solve") == ""
    assert extract_code("No function here", None) == ""


def test_map_prose_leaves_code_untouched():
    result = map_prose(TEXT, str.upper)
    assert "INTRO PROSE." in result
    assert "CLOSING PROSE." in result
    assert "def add(a, b):\n    return a + b" in result


def test_map_prose_without_fence_applies_to_all():
    assert map_prose("hello world", str.upper) == "HELLO WORLD"


def test_normalization_helpers():
    assert normalize_for_match("O(n log n)!") == "o n log n"
    assert loose_normalize("  A   B  ") == "a b"
    assert collapse_ws("a \n\t b") == "a b"
    assert word_count("one two three") == 3


def test_split_sentences_and_diff():
    sentences = split_sentences("First one. Second one! Third?")
    assert sentences == ["First one.", "Second one!", "Third?"]
    diff = unified_diff("a\nb", "a\nc")
    assert "-b" in diff and "+c" in diff
    assert unified_diff("same", "same") == ""


def test_sha256_is_stable():
    assert sha256_text("abc") == sha256_text("abc")
    assert sha256_text("abc") != sha256_text("abd")
    assert len(sha256_text("abc")) == 64


def test_extract_code_prefix_check_and_linear_time_on_blank_runs():
    import time

    raw = "def solve(values):\n    return sorted(values)\n"
    assert extract_code(raw) == raw.strip()
    start = time.perf_counter()
    assert extract_code("x" + "\n" * 39000 + "y", "solve") == ""
    assert time.perf_counter() - start < 2.0
