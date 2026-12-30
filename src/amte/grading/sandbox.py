"""Isolated execution of candidate Python code for programming assessments.

Defence in depth (prototype-grade, not a hostile-code guarantee):
1. Static AST guard rejects dangerous imports, calls, dunder/frame attribute
   access, ``str.format`` attribute/index traversal and module references
   leaked by allowed stdlib modules.
2. The harness scrubs module references from allowed stdlib modules before
   candidate code runs, caps output/error sizes and applies POSIX resource
   limits where available.
3. Execution happens in a separate, isolated (`python -I`) subprocess with a
   clean environment, a scratch working directory, a hard timeout and no
   inherited stdio. In production this should be replaced by a container or
   gVisor-style sandbox; the adapter interface stays the same.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from amte.grading import sandbox_guard as _guard
from amte.grading.sandbox_windows import run_with_job_object

# Re-export the guard's names so existing imports from this module keep working.
_ALLOWED_IMPORTS = _guard._ALLOWED_IMPORTS
_BLOCKED_ATTRS = _guard._BLOCKED_ATTRS
_BLOCKED_NAMES = _guard._BLOCKED_NAMES
_DANGEROUS_STDLIB_NAMES = _guard._DANGEROUS_STDLIB_NAMES
_SCRUB_NAMES = _guard._SCRUB_NAMES
MAX_AST_NODES = _guard.MAX_AST_NODES
MAX_CODE_CHARS = _guard.MAX_CODE_CHARS
MAX_ERROR_CHARS = _guard.MAX_ERROR_CHARS
MAX_OUTPUT_CHARS = _guard.MAX_OUTPUT_CHARS
MAX_OUTPUT_FILE_BYTES = _guard.MAX_OUTPUT_FILE_BYTES
CodeEval = _guard.CodeEval
InputEval = _guard.InputEval
InputResult = _guard.InputResult
TestResult = _guard.TestResult
_format_string_is_safe = _guard._format_string_is_safe
guard_code = _guard.guard_code

_HARNESS = r'''
import importlib.util
import json
import sys

MAX_OUTPUT_CHARS = __MAX_OUTPUT_CHARS__
MAX_ERROR_CHARS = __MAX_ERROR_CHARS__
ALLOWED_MODULES = (
    "math", "heapq", "bisect", "collections", "collections.abc",
    "itertools", "functools", "typing",
)
SCRUB_NAMES = __SCRUB_NAMES__


class _CappedWriter:
    """File-like sink for json.dump that refuses oversized output without
    building the whole serialized string in memory."""

    def __init__(self, limit):
        self.limit = limit
        self.parts = []
        self.size = 0

    def write(self, chunk):
        self.size += len(chunk)
        if self.size > self.limit:
            raise ValueError("output is too large to evaluate")
        self.parts.append(chunk)


def _serialize(output):
    writer = _CappedWriter(MAX_OUTPUT_CHARS)
    json.dump(output, writer)
    return "".join(writer.parts)


def _describe(exc):
    return ("%s: %s" % (type(exc).__name__, exc))[:MAX_ERROR_CHARS]


def _limit_resources():
    try:
        import resource
    except Exception:
        return  # Windows: the parent timeout is the only hard limit
    for name, value in (("RLIMIT_AS", 1024 * 1024 * 1024), ("RLIMIT_FSIZE", 32 * 1024 * 1024)):
        limit = getattr(resource, name, None)
        if limit is None:
            continue
        try:
            soft, hard = resource.getrlimit(limit)
            target = value if hard == resource.RLIM_INFINITY else min(value, hard)
            resource.setrlimit(limit, (target, target))
        except (ValueError, OSError):
            pass


def _scrub_modules():
    """Remove module references (typing.sys, collections._sys, ...) from the
    allowed stdlib modules before candidate code runs."""
    module_type = type(sys)
    safe = set(ALLOWED_MODULES)
    for name in ALLOWED_MODULES:
        try:
            importlib.import_module(name)
        except Exception:
            continue
        mod = sys.modules.get(name)
        if mod is None:
            continue
        try:
            namespace = vars(mod)
        except TypeError:
            continue
        for attr in list(namespace):
            if attr in SCRUB_NAMES:
                try:
                    delattr(mod, attr)
                except (AttributeError, TypeError):
                    pass
                continue
            value = namespace.get(attr)
            if isinstance(value, module_type):
                referenced = getattr(value, "__name__", None)
                if referenced not in safe:
                    try:
                        delattr(mod, attr)
                    except (AttributeError, TypeError):
                        pass


def main():
    _limit_resources()
    _scrub_modules()
    job_path, out_path = sys.argv[1], sys.argv[2]
    with open(job_path, "r", encoding="utf-8") as fh:
        job = json.load(fh)
    results = []
    module = None
    load_error = None
    try:
        spec = importlib.util.spec_from_file_location("candidate", job["candidate_path"])
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except BaseException as exc:  # noqa: BLE001 - report any failure to the caller
        load_error = _describe(exc)
    fn = getattr(module, job["function_name"], None) if module is not None else None
    if module is not None and not callable(fn):
        load_error = load_error or ("function '%s' not found" % job["function_name"])
    for item in job["tests"]:
        if load_error:
            results.append({"name": item["name"], "ok": False, "output_json": None, "error": load_error})
            continue
        try:
            output = fn(item["input"])
            serialized = _serialize(output)
            results.append({"name": item["name"], "ok": True, "output_json": serialized, "error": None})
        except BaseException as exc:  # noqa: BLE001
            results.append(
                {"name": item["name"], "ok": False, "output_json": None, "error": _describe(exc)}
            )
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump({"results": results}, fh)


main()
'''


def _subprocess_env(tmpdir: str) -> dict[str, str]:
    env = {
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "WINDIR": os.environ.get("WINDIR", ""),
        "PATH": os.environ.get("PATH", ""),
        "TEMP": tmpdir,
        "TMP": tmpdir,
        "PYTHONIOENCODING": "utf-8",
    }
    return {k: v for k, v in env.items() if v}


DEFAULT_DOCKER_IMAGE = "python:3.12-alpine"


def normalize_sandbox_mode(mode: str | None) -> str:
    value = (mode or "local").strip().lower()
    if value not in {"local", "docker"}:
        raise ValueError("sandbox mode must be 'local' or 'docker'")
    return value


def _sandbox_python() -> str:
    """Interpreter used for the harness: the base executable, never a venv shim.

    On Windows a virtualenv's ``python.exe`` is a launcher that spawns the real
    interpreter as a child process, which the single-process Job Object blocks.
    The harness only uses the standard library, so the base interpreter is safe
    and avoids that extra process (and the venv's site-packages).
    """
    base = getattr(sys, "_base_executable", None)
    if isinstance(base, str) and base and Path(base).is_file():
        return base
    return sys.executable


def _execute(
    code: str,
    function_name: str,
    tests: list[dict[str, Any]],
    timeout: float,
    *,
    mode: str = "local",
    image: str = DEFAULT_DOCKER_IMAGE,
) -> tuple[bool, str | None, list[dict[str, Any]]]:
    """Run the harness in an isolated subprocess. Returns (timed_out, error, raw_results)."""
    if normalize_sandbox_mode(mode) == "docker":
        from amte.grading.sandbox_docker import execute_in_docker

        return execute_in_docker(code, function_name, tests, timeout, image=image)
    tmpdir = tempfile.mkdtemp(prefix="amte_sandbox_")
    try:
        cand_path = Path(tmpdir) / "candidate.py"
        harness_path = Path(tmpdir) / "harness.py"
        job_path = Path(tmpdir) / "job.json"
        out_path = Path(tmpdir) / "out.json"
        cand_path.write_text(code, encoding="utf-8")
        harness_source = (
            _HARNESS.replace("__MAX_OUTPUT_CHARS__", str(MAX_OUTPUT_CHARS))
            .replace("__MAX_ERROR_CHARS__", str(MAX_ERROR_CHARS))
            .replace("__SCRUB_NAMES__", repr(sorted(_SCRUB_NAMES)))
        )
        harness_path.write_text(harness_source, encoding="utf-8")
        job = {"candidate_path": str(cand_path), "function_name": function_name, "tests": tests}
        job_path.write_text(json.dumps(job), encoding="utf-8")
        argv = [_sandbox_python(), "-I", str(harness_path), str(job_path), str(out_path)]
        kwargs: dict[str, Any] = {
            "cwd": tmpdir,
            "env": _subprocess_env(tmpdir),
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        handled, job_timed_out, job_error, job_code = run_with_job_object(argv, kwargs, timeout)
        if not handled:
            try:
                returncode = subprocess.run(argv, timeout=timeout, check=False, **kwargs).returncode
            except subprocess.TimeoutExpired:
                return True, None, []
            except Exception as exc:  # noqa: BLE001
                return False, f"could not start sandbox: {exc}", []
        elif job_timed_out:
            return True, None, []
        elif job_error:
            return False, job_error, []
        else:
            returncode = job_code if job_code is not None else -1
        if not out_path.is_file():
            return False, f"execution failed (exit code {returncode}) with no output", []
        try:
            if out_path.stat().st_size > MAX_OUTPUT_FILE_BYTES:
                return False, "sandbox output is too large to read", []
            payload = json.loads(out_path.read_text(encoding="utf-8"))
            return False, None, list(payload.get("results", []))
        except (OSError, ValueError) as exc:
            return False, f"could not read sandbox output: {exc}", []
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def run_python_tests(
    code: str,
    function_name: str,
    tests: list[dict[str, Any]],
    timeout: float = 4.0,
    *,
    mode: str = "local",
    image: str = DEFAULT_DOCKER_IMAGE,
) -> CodeEval:
    """Run declared tests (`{"name", "input", "expected"}`) against candidate code."""
    guard_error = guard_code(code)
    if guard_error:
        return CodeEval(
            guard_error=guard_error,
            timed_out=False,
            results=[TestResult(name=t["name"], passed=False, error=guard_error) for t in tests],
        )
    start = time.perf_counter()
    timed_out, error, raw = _execute(code, function_name, tests, timeout, mode=mode, image=image)
    duration_ms = int((time.perf_counter() - start) * 1000)
    if timed_out:
        return CodeEval(
            guard_error=None,
            timed_out=True,
            results=[TestResult(name=t["name"], passed=False, error=f"timed out after {timeout}s") for t in tests],
            duration_ms=duration_ms,
        )
    if error:
        return CodeEval(
            guard_error=None,
            timed_out=False,
            results=[TestResult(name=t["name"], passed=False, error=error) for t in tests],
            duration_ms=duration_ms,
        )
    results: list[TestResult] = []
    # Match results positionally: the harness executes the tests in order, and
    # names may collide or be blank.
    for index, t in enumerate(tests):
        r = raw[index] if index < len(raw) else None
        if r is None:
            results.append(TestResult(name=t["name"], passed=False, error="no result returned"))
            continue
        if not r.get("ok"):
            results.append(TestResult(name=t["name"], passed=False, error=r.get("error") or "execution error"))
            continue
        raw_output = r.get("output_json")
        if not isinstance(raw_output, str):
            results.append(TestResult(name=t["name"], passed=False, error="unparseable output"))
            continue
        try:
            output = json.loads(raw_output)
        except ValueError:
            results.append(TestResult(name=t["name"], passed=False, error="unparseable output"))
            continue
        passed = output == t["expected"] and _same_type_shape(output, t["expected"])
        err = None if passed else f"expected {t['expected']!r}, got {output!r}"
        results.append(TestResult(name=t["name"], passed=passed, error=err, output=output))
    return CodeEval(guard_error=None, timed_out=False, results=results, duration_ms=duration_ms)


def _same_type_shape(output: Any, expected: Any) -> bool:
    """Guard against True == 1 style accidents at any nesting depth."""
    if isinstance(expected, bool) or isinstance(output, bool):
        return type(output) is type(expected)
    if isinstance(expected, list) and isinstance(output, list):
        return len(output) == len(expected) and all(
            _same_type_shape(o, e) for o, e in zip(output, expected, strict=False)
        )
    if isinstance(expected, dict) and isinstance(output, dict):
        return expected.keys() == output.keys() and all(
            _same_type_shape(output[key], expected[key]) for key in expected
        )
    return True


def run_function_inputs(
    code: str,
    function_name: str,
    inputs: list[dict[str, Any]],
    timeout: float = 4.0,
    *,
    mode: str = "local",
    image: str = DEFAULT_DOCKER_IMAGE,
) -> InputEval:
    """Run candidate code on inputs (`{"name", "input"}`) and report errors/outputs."""
    guard_error = guard_code(code)
    if guard_error:
        return InputEval(
            guard_error=guard_error,
            timed_out=False,
            results=[InputResult(name=i["name"], ok=False, error=guard_error) for i in inputs],
        )
    start = time.perf_counter()
    timed_out, error, raw = _execute(code, function_name, inputs, timeout, mode=mode, image=image)
    duration_ms = int((time.perf_counter() - start) * 1000)
    if timed_out:
        return InputEval(
            guard_error=None,
            timed_out=True,
            results=[InputResult(name=i["name"], ok=False, error=f"timed out after {timeout}s") for i in inputs],
            duration_ms=duration_ms,
        )
    if error:
        return InputEval(
            guard_error=None,
            timed_out=False,
            results=[InputResult(name=i["name"], ok=False, error=error) for i in inputs],
            duration_ms=duration_ms,
        )
    results: list[InputResult] = []
    # Positional matching (see run_python_tests): duplicate input names are legal.
    for index, item in enumerate(inputs):
        r = raw[index] if index < len(raw) else None
        if r is None or not r.get("ok"):
            results.append(InputResult(name=item["name"], ok=False, error=(r or {}).get("error") or "no result returned"))
            continue
        raw_output = r.get("output_json")
        try:
            output = json.loads(raw_output) if isinstance(raw_output, str) else raw_output
        except ValueError:
            output = raw_output
        results.append(InputResult(name=item["name"], ok=True, output=output))
    return InputEval(guard_error=None, timed_out=False, results=results, duration_ms=duration_ms)
