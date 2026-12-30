from __future__ import annotations

import pytest

from amte.grading.sandbox import (
    MAX_ERROR_CHARS,
    _format_string_is_safe,
    guard_code,
    run_function_inputs,
    run_python_tests,
)


@pytest.mark.parametrize(
    "code",
    [
        # stdlib module references that used to leak os/sys through typing/collections
        "import typing\ndef f(v):\n    return typing.sys.modules\n",
        "import typing\ndef f(v):\n    return typing.types\n",
        "import typing\ndef f(v):\n    return typing.operator.attrgetter\n",
        "import collections\ndef f(v):\n    return collections._sys.modules\n",
        "import collections\ndef f(v):\n    return collections.abc.sys.modules\n",
        "from collections import abc\ndef f(v):\n    return abc.sys.modules\n",
        # str.format mini-language attribute / index traversal
        'def f(v):\n    return "{0.__class__.__bases__[0].__subclasses__()}".format(())\n',
        'def helper():\n    pass\ndef f(v):\n    return "{0.__globals__[__builtins__][eval]}".format(helper)\n',
        'def f(v):\n    return "{0[missing]}".format(v)\n',
        'def f(v):\n    return "{0:{1.__class__}}".format(1, 2)\n',
        'def helper():\n    pass\ndef f(v):\n    return str.format("{0.__class__}", v)\n',
        'def helper():\n    pass\ndef f(v):\n    t = "{0.__globals__}"\n    return t.format(helper)\n',
        'def f(v):\n    return "{0.__class__}".format_map({})\n',
        'def f(v):\n    return str.format_map("{0}", {})\n',
        # class hierarchy introspection
        "def f(v):\n    return int.mro()\n",
        "def f(v):\n    return Exception.mro()\n",
        # typing.ForwardRef._evaluate gadget (eval() on attacker-controlled text)
        "from typing import ForwardRef as F\ndef f(v):\n    return F('1+1')._evaluate({}, {}, (), recursive_guard=frozenset())\n",
        "import typing\ndef f(v):\n    return typing.ForwardRef('1+1')._evaluate({}, {}, (), recursive_guard=frozenset())\n",
        "import typing\ndef f(v):\n    return typing.ForwardRef\n",
        "import typing\ndef f(v):\n    return typing.get_type_hints(f)\n",
        "import typing\ndef f(v):\n    return typing._eval_type(typing.ForwardRef('1'), {}, {})\n",
        "from typing import *\ndef f(v):\n    return v\n",
        "from collections import _sys\ndef f(v):\n    return _sys.modules\n",
        "import collections\ndef f(v):\n    return collections.abc.sys.modules\n",
        # private attribute access on anything other than self/cls
        "def helper():\n    pass\ndef f(v):\n    return helper.__call__\n",
        "def f(v):\n    return []._x\n",
        "import typing\ndef f(v):\n    return typing.List._name\n",
    ],
)
def test_guard_blocks_escape_attempts(code: str):
    assert guard_code(code) is not None


@pytest.mark.parametrize(
    "code",
    [
        'def f(v):\n    return "{}".format(v)\n',
        'def f(v):\n    return "{0} and {1}".format(v, v)\n',
        'def f(v):\n    return "{0:.2f}".format(v)\n',
        'def f(v):\n    return "{0!r}".format(v)\n',
        'def f(v):\n    return "{0:{1}}".format(v, ".3f")\n',
        'def f(v):\n    return "{{literal}} {}".format(v)\n',
        'def f(v):\n    return " ".join(str(x) for x in v)\n',
        "class Box:\n    def __init__(self, value):\n        self.value = value\n\n    def _helper(self):\n        return self.value\n\n    def get(self):\n        return self._helper()\n\n\ndef f(v):\n    return Box(v).get()\n",
    ],
)
def test_guard_allows_safe_formatting_and_private_user_attributes(code: str):
    assert guard_code(code) is None


def test_format_string_safety_checker_behaviour():
    assert _format_string_is_safe("{} {0} {name} {0!r} {0:.2f} {{escaped}}")
    assert _format_string_is_safe("{0:{1}}")
    assert not _format_string_is_safe("{0.__class__}")
    assert not _format_string_is_safe("{0[0]}")
    assert not _format_string_is_safe("{0:{1.__class__}}")
    assert not _format_string_is_safe("{unclosed")
    assert not _format_string_is_safe("{0:{1:{2:{3:{4}}}}}")


def test_escape_code_never_executes_inside_the_sandbox():
    code = 'def f(v):\n    return "{0.__class__.__mro__}".format(v)\n'
    evaluation = run_function_inputs(code, "f", [{"name": "x", "input": 1}], timeout=5.0)
    assert evaluation.guard_error is not None
    assert evaluation.results[0].ok is False


def test_typing_import_still_works_for_annotated_solutions():
    code = (
        "import typing\n"
        "import math\n"
        "import heapq\n"
        "import collections\n\n\n"
        "def f(values: typing.List[float]) -> float:\n"
        "    best = -math.inf\n"
        "    counts = collections.Counter(str(v) for v in values)\n"
        "    heap = [-v for v in values]\n"
        "    heapq.heapify(heap)\n"
        "    if heap:\n"
        "        best = -heap[0]\n"
        "    return best + 0 * len(counts)\n"
    )
    evaluation = run_function_inputs(code, "f", [{"name": "x", "input": [1, 5, 2]}], timeout=5.0)
    assert evaluation.guard_error is None, evaluation.guard_error
    assert evaluation.results[0].ok is True
    assert evaluation.results[0].output == 5


def test_oversized_output_is_refused_without_returning_it():
    code = "def f(v):\n    return [0] * 1_000_000\n"
    evaluation = run_function_inputs(code, "f", [{"name": "big", "input": 1}], timeout=10.0)
    assert evaluation.guard_error is None
    assert evaluation.results[0].ok is False
    assert "too large" in evaluation.results[0].error
    assert evaluation.results[0].output is None


def test_oversized_output_in_declared_tests_fails_the_test():
    code = "def double(v):\n    return ['x' * 1000] * 5000\n"
    evaluation = run_python_tests(
        code, "double", [{"name": "big", "input": 1, "expected": 2}], timeout=10.0
    )
    assert evaluation.guard_error is None
    assert evaluation.results[0].passed is False
    assert "too large" in evaluation.results[0].error


def test_long_error_messages_are_truncated():
    code = "def f(v):\n    raise ValueError('boom ' * 50_000)\n"
    evaluation = run_function_inputs(code, "f", [{"name": "x", "input": 1}], timeout=5.0)
    error = evaluation.results[0].error
    assert error.startswith("ValueError: boom")
    assert len(error) <= MAX_ERROR_CHARS + len("ValueError: ")


def test_forwardref_evaluate_poc_cannot_touch_the_filesystem(tmp_path):
    target = tmp_path / "pwned.txt"
    code = (
        "from typing import ForwardRef as F\n"
        "try:\n"
        f"    F(\"(__import__('builtins').open({str(target)!r}, 'w').write('x'), int)[1]\")._evaluate({{}}, {{}}, (), recursive_guard=frozenset())\n"
        "except Exception:\n"
        "    pass\n"
        "def f(x):\n"
        "    return x\n"
    )
    evaluation = run_function_inputs(code, "f", [{"name": "x", "input": 1}], timeout=5.0)
    assert evaluation.guard_error is not None
    assert evaluation.results[0].ok is False
    assert not target.exists()


def test_huge_allocation_is_stopped_by_resource_limits():
    code = "def f(v):\n    return len([0] * 400_000_000)\n"
    evaluation = run_function_inputs(code, "f", [{"name": "mem", "input": 1}], timeout=10.0)
    assert evaluation.guard_error is None
    assert evaluation.results[0].ok is False
    assert evaluation.timed_out or "MemoryError" in (evaluation.results[0].error or "")


def test_unserialisable_return_value_is_reported_cleanly():
    code = "def f(v):\n    return {1, 2, 3}\n"
    evaluation = run_function_inputs(code, "f", [{"name": "x", "input": 1}], timeout=5.0)
    assert evaluation.results[0].ok is False
    assert "TypeError" in evaluation.results[0].error
