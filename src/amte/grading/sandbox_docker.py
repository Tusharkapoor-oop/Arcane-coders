"""Optional container-isolated sandbox runner (``AMTE_SANDBOX_MODE=docker``).

The default sandbox runs candidate code in a hardened local subprocess. This
module instead executes the same harness inside a locked-down container:

* no network (``--network none``),
* read-only root filesystem, all Linux capabilities dropped,
* memory / CPU / PID limits and ``no-new-privileges``,
* only the per-execution temp directory is bind-mounted (at ``/work``).

It is opt-in because it requires a working Docker (or compatible) CLI and a
pre-pulled image that contains Python. When the CLI is missing the runner fails
closed (the evaluation reports an error) instead of silently falling back to
local execution.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from amte.grading.sandbox import (
    _HARNESS,
    _SCRUB_NAMES,
    DEFAULT_DOCKER_IMAGE,
    MAX_ERROR_CHARS,
    MAX_OUTPUT_CHARS,
    MAX_OUTPUT_FILE_BYTES,
)

_MAX_ERROR_DETAIL_CHARS = 600
# Container-internal tmpfs mount point (never a host temp directory).
_CONTAINER_TMPFS = "/tmp:rw,size=16m,noexec"  # nosec B108


def docker_available() -> bool:
    """True when a docker CLI is present on PATH (does not check the daemon)."""
    return shutil.which("docker") is not None


def build_docker_command(tmpdir: str, image: str = DEFAULT_DOCKER_IMAGE) -> list[str]:
    """Build the ``docker run`` argument vector for one sandbox execution."""
    return [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--memory",
        "256m",
        "--memory-swap",
        "256m",
        "--cpus",
        "1",
        "--pids-limit",
        "64",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--tmpfs",
        _CONTAINER_TMPFS,
        "-v",
        f"{tmpdir}:/work",
        "-w",
        "/work",
        image,
        "python",
        "-I",
        "/work/harness.py",
        "/work/job.json",
        "/work/out.json",
    ]


def _harness_source() -> str:
    return (
        _HARNESS.replace("__MAX_OUTPUT_CHARS__", str(MAX_OUTPUT_CHARS))
        .replace("__MAX_ERROR_CHARS__", str(MAX_ERROR_CHARS))
        .replace("__SCRUB_NAMES__", repr(sorted(_SCRUB_NAMES)))
    )


def execute_in_docker(
    code: str,
    function_name: str,
    tests: list[dict[str, Any]],
    timeout: float,
    *,
    image: str = DEFAULT_DOCKER_IMAGE,
) -> tuple[bool, str | None, list[dict[str, Any]]]:
    """Run the harness inside a container. Returns (timed_out, error, raw_results)."""
    if not docker_available():
        return False, "docker sandbox is not available on this host", []
    tmpdir = tempfile.mkdtemp(prefix="amte_sandbox_")
    try:
        (Path(tmpdir) / "candidate.py").write_text(code, encoding="utf-8")
        (Path(tmpdir) / "harness.py").write_text(_harness_source(), encoding="utf-8")
        job = {"candidate_path": "/work/candidate.py", "function_name": function_name, "tests": tests}
        (Path(tmpdir) / "job.json").write_text(json.dumps(job), encoding="utf-8")
        argv = build_docker_command(tmpdir, image)
        try:
            proc = subprocess.run(
                argv,
                timeout=timeout + 10.0,
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
        except subprocess.TimeoutExpired:
            return True, None, []
        except OSError as exc:
            return False, f"could not start docker sandbox: {exc}", []
        out_path = Path(tmpdir) / "out.json"
        if not out_path.is_file():
            detail = ""
            stderr = proc.stderr or b""
            if stderr:
                detail = ": " + stderr.decode("utf-8", "replace").strip()[: _MAX_ERROR_DETAIL_CHARS]
            return False, f"docker sandbox exited with code {proc.returncode} and no output{detail}", []
        try:
            if out_path.stat().st_size > MAX_OUTPUT_FILE_BYTES:
                return False, "sandbox output is too large to read", []
            payload = json.loads(out_path.read_text(encoding="utf-8"))
            return False, None, list(payload.get("results", []))
        except (OSError, ValueError) as exc:
            return False, f"could not read sandbox output: {exc}", []
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
