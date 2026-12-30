from __future__ import annotations

import pytest

from amte.grading.sandbox import (
    MAX_CODE_CHARS,
    guard_code,
    run_function_inputs,
    run_python_tests,
)

GOOD_CODE = "def double(values):\n    return [v * 2 for v in values]\n"
TESTS = [
    {"name": "basic", "input": [1, 2], "expected": [2, 4]},
    {"name": "empty", "input": [], "expected": []},
]


@pytest.mark.parametrize(
    "code",
    [
        "",
        "   \n",
        "import os\nos.system('echo hi')",
        "from subprocess import run\nrun(['whoami'])",
        "import socket",
        "def f(x):\n    return eval('x')",
        "def f(x):\n    return open('secret.txt').read()",
        "def f(x):\n    return ().__class__.__bases__[0].__subclasses__()",
        "def f(x):\n    global counter\n    counter = 1",
        "def f(x):\n    return getattr(x, 'real')",
        "def f(x):\n    return __import__('os')",
        "def broken(:\n    pass",
        "x = 1\n" * 3000,
        "x = '" + "a" * (MAX_CODE_CHARS + 1) + "'",
    ],
)
def test_guard_code_blocks_dangerous_or_invalid_code(code: str):
    assert guard_code(code) is not None


def test_guard_code_allows_safe_code_and_whitelisted_imports():
    assert guard_code(GOOD_CODE) is None
    safe = "import math\nimport heapq\n\ndef f(values):\n    return math.floor(values[0])\n"
    assert guard_code(safe) is None
    assert guard_code("from collections import Counter\n\ndef f(v):\n    return len(v)\n") is None


def test_run_python_tests_passes_and_fails_correctly():
    ok = run_python_tests(GOOD_CODE, "double", TESTS, timeout=5.0)
    assert ok.guard_error is None and not ok.timed_out
    assert [r.passed for r in ok.results] == [True, True]

    wrong = run_python_tests("def double(values):\n    return values\n", "double", TESTS, timeout=5.0)
    assert [r.passed for r in wrong.results] == [False, True]
    assert "expected [2, 4], got [1, 2]" in wrong.results[0].error


def test_run_python_tests_reports_guard_errors_and_missing_functions():
    blocked = run_python_tests("import os\ndef double(v):\n    return v\n", "double", TESTS, timeout=5.0)
    assert blocked.guard_error is not None
    assert all(not r.passed for r in blocked.results)

    missing = run_python_tests("def other(v):\n    return v\n", "double", TESTS, timeout=5.0)
    assert missing.guard_error is None
    assert all("not found" in r.error for r in missing.results)


def test_run_python_tests_reports_runtime_exceptions():
    code = "def double(values):\n    raise ValueError('boom')\n"
    evaluation = run_python_tests(code, "double", TESTS, timeout=5.0)
    assert all(not r.passed for r in evaluation.results)
    assert "ValueError: boom" in evaluation.results[0].error


def test_run_python_tests_enforces_timeout():
    code = "def double(values):\n    while True:\n        pass\n"
    evaluation = run_python_tests(code, "double", TESTS, timeout=1.0)
    assert evaluation.timed_out is True
    assert all(r.passed is False for r in evaluation.results)


def test_run_python_tests_distinguishes_bool_from_int():
    code = "def double(values):\n    return True\n"
    tests = [{"name": "bool_vs_int", "input": 1, "expected": 1}]
    evaluation = run_python_tests(code, "double", tests, timeout=5.0)
    assert evaluation.results[0].passed is False


def test_run_function_inputs_reports_errors_per_input():
    code = (
        "def first(values):\n"
        "    return values[0]\n"
    )
    inputs = [{"name": "empty", "input": []}, {"name": "single", "input": [4]}]
    evaluation = run_function_inputs(code, "first", inputs, timeout=5.0)
    assert evaluation.guard_error is None
    by_name = {r.name: r for r in evaluation.results}
    assert by_name["empty"].ok is False
    assert "IndexError" in by_name["empty"].error
    assert by_name["single"].ok is True
    assert by_name["single"].output == 4


def test_run_function_inputs_cannot_be_used_to_exfiltrate_environment():
    code = "import os\ndef f(values):\n    return os.environ\n"
    evaluation = run_function_inputs(code, "f", [{"name": "x", "input": 1}], timeout=5.0)
    assert evaluation.guard_error is not None
    assert "not allowed" in evaluation.guard_error


def test_bool_int_shape_check_is_recursive():
    nested_bool = run_python_tests(
        "def f(values):\n    return [True, {'k': False}]\n",
        "f",
        [{"name": "nested_bool", "input": None, "expected": [1, {"k": 0}]}],
        timeout=5.0,
    )
    assert nested_bool.results[0].passed is False

    nested_ok = run_python_tests(
        "def f(values):\n    return [1, {'k': 0}]\n",
        "f",
        [{"name": "nested_int", "input": None, "expected": [1, {"k": 0}]}],
        timeout=5.0,
    )
    assert nested_ok.results[0].passed is True
