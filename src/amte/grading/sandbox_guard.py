"""Static AST guard for candidate code executed by the sandbox."""
from __future__ import annotations

import ast
import string
from dataclasses import dataclass, field
from typing import Any

MAX_CODE_CHARS = 20000
MAX_AST_NODES = 4000
MAX_OUTPUT_CHARS = 100_000
MAX_ERROR_CHARS = 2_000
MAX_OUTPUT_FILE_BYTES = 16_000_000

_ALLOWED_IMPORTS = {"math", "heapq", "bisect", "collections", "itertools", "functools", "typing"}

# Eval-capable functions and classes exposed by allowed stdlib modules. They are
# blocked statically (by name and attribute) and removed from the module
# namespace by the harness before candidate code runs.
_DANGEROUS_STDLIB_NAMES = {
    "ForwardRef", "get_type_hints", "TypeAliasType",
    "_eval_type", "_get_type_hints", "_type_check", "_evaluate",
}
# Names removed from allowed modules at runtime (typing is the main offender).
# ``_type_check`` is kept because typing.List[float] calls it internally; it
# only wraps strings in ForwardRef and cannot evaluate code on its own.
_SCRUB_NAMES = {"ForwardRef", "get_type_hints", "TypeAliasType", "_get_type_hints", "no_type_check_decorator"}

_BLOCKED_NAMES = {
    "eval", "exec", "compile", "open", "input", "__import__", "globals", "locals", "vars",
    "breakpoint", "exit", "quit", "help", "getattr", "setattr", "delattr", "object", "type",
    "super", "memoryview", "dir", "os", "sys", "subprocess", "socket", "shutil", "pathlib",
    "ctypes", "importlib", "builtins", "inspect", "pickle", "marshal", "threading",
    "multiprocessing", "signal", "asyncio", "http", "urllib", "requests", "tempfile", "io",
    "code", "codeop", "pkgutil", "runpy", "webbrowser", "gc", "sysconfig", "platform",
    "__builtins__", "__loader__", "__spec__", "__file__", "__package__",
} | _DANGEROUS_STDLIB_NAMES

_BLOCKED_ATTRS = {
    "gi_frame", "gi_code", "cr_frame", "cr_code", "ag_frame", "ag_code", "tb_frame",
    "f_globals", "f_builtins", "f_locals", "f_back", "f_code", "func_globals", "func_code",
    "mro",
    # module references leaked as attributes by allowed stdlib modules
    # (e.g. typing.sys, typing.types, typing.operator, collections._sys, collections.abc)
    "sys", "types", "operator", "abc", "collections", "copyreg", "functools",
    "io", "os", "importlib", "builtins", "subprocess", "ctypes", "gc", "inspect",
    "warnings", "weakref", "contextlib", "linecache", "re", "socket", "shutil",
    "pathlib", "signal", "threading", "multiprocessing",
    "_sys", "_collections_abc", "_os", "_io", "_thread", "_warnings", "_imp",
    "_frozen_importlib", "_codecs", "_locale", "_abc", "_sitebuiltins",
    "_getframe", "_current_frames", "_current_exceptions",
} | _DANGEROUS_STDLIB_NAMES


@dataclass
class TestResult:
    name: str
    passed: bool
    error: str | None = None
    output: Any = None


@dataclass
class CodeEval:
    guard_error: str | None
    timed_out: bool
    results: list[TestResult] = field(default_factory=list)
    duration_ms: int = 0


@dataclass
class InputResult:
    name: str
    ok: bool
    error: str | None = None
    output: Any = None


@dataclass
class InputEval:
    guard_error: str | None
    timed_out: bool
    results: list[InputResult] = field(default_factory=list)
    duration_ms: int = 0


def _format_string_is_safe(template: str, _depth: int = 0) -> bool:
    """True when a str.format template cannot traverse attributes or items.

    ``"{0.__globals__[__builtins__][eval]}"`` looks up attributes by name inside
    the format mini-language, bypassing AST attribute checks. Only plain field
    names (``{}``, ``{0}``, ``{name}``) and literal/nested spec fields are
    allowed; dots and brackets in a field name are rejected.
    """
    if _depth > 3:
        return False
    try:
        parsed = list(string.Formatter().parse(template))
    except ValueError:
        return False
    for _literal, field_name, format_spec, _conversion in parsed:
        if field_name is None:
            continue
        if any(ch in field_name for ch in ".[]"):
            return False
        if format_spec and "{" in format_spec and not _format_string_is_safe(format_spec, _depth + 1):
            return False
    return True


def guard_code(code: str) -> str | None:
    """Static safety check. Returns an error message or None when acceptable."""
    if not code.strip():
        return "no code found"
    if len(code) > MAX_CODE_CHARS:
        return f"code exceeds {MAX_CODE_CHARS} characters"
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"SyntaxError: {exc.msg} (line {exc.lineno})"
    except (RecursionError, MemoryError, ValueError):
        return "code is too complex for the sandbox"
    for nodes, node in enumerate(ast.walk(tree), start=1):
        if nodes > MAX_AST_NODES:
            return "code is too complex for the sandbox"
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in _ALLOWED_IMPORTS:
                    return f"import '{alias.name}' is not allowed in the sandbox"
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if node.level or root not in _ALLOWED_IMPORTS:
                return f"import from '{node.module}' is not allowed in the sandbox"
            for alias in node.names:
                if alias.name == "*":
                    return "star imports are not allowed in the sandbox"
                if alias.name.startswith("_") or alias.name in _BLOCKED_NAMES:
                    return f"import of '{alias.name}' is not allowed in the sandbox"
        elif isinstance(node, ast.Name) and node.id in _BLOCKED_NAMES:
            return f"use of '{node.id}' is not allowed in the sandbox"
        elif isinstance(node, ast.Attribute):
            attr = node.attr
            if attr.startswith("__") or attr in _BLOCKED_ATTRS:
                return f"attribute access '.{attr}' is not allowed in the sandbox"
            if attr.startswith("_"):
                # Private attributes are allowed only on the instance itself
                # (self._helper). On anything else they reach stdlib internals
                # such as typing.ForwardRef._evaluate, which evaluates code.
                base = node.value
                if not (isinstance(base, ast.Name) and base.id in {"self", "cls"}):
                    return f"attribute access '.{attr}' is not allowed in the sandbox"
            if attr == "format_map":
                return "attribute access '.format_map' is not allowed in the sandbox"
            if attr == "format":
                value = node.value
                if not (isinstance(value, ast.Constant) and isinstance(value.value, str)):
                    return "'.format' is only allowed on a literal format string in the sandbox"
                if not _format_string_is_safe(value.value):
                    return "format string attribute/index traversal is not allowed in the sandbox"
        elif isinstance(node, ast.Global):
            return "global statement is not allowed in the sandbox"
    return None
