from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_DIR = PROJECT_ROOT / "src" / "amte" / "frontend"
NODE = shutil.which("node")


def _node(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [NODE, *args],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=90,
    )


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_frontend_modules_parse_cleanly():
    files = sorted(FRONTEND_DIR.rglob("*.js"))
    assert files, "frontend sources should exist"
    for path in files:
        result = _node("--check", str(path))
        assert result.returncode == 0, f"{path.name} failed to parse:\n{result.stderr}"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_frontend_logic_unit_tests_pass():
    test_files = sorted((PROJECT_ROOT / "tests" / "frontend").glob("*.test.mjs"))
    assert test_files, "frontend unit tests should exist"
    result = _node("--test", *(str(path) for path in test_files))
    assert result.returncode == 0, result.stdout + "\n" + result.stderr
    assert "fail 0" in result.stdout


def test_frontend_index_references_every_boot_control():
    html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    for control_id in ("btn-seed", "btn-new", "btn-metrics", "btn-audit", "btn-key"):
        assert f'id="{control_id}"' in html
    assert 'id="run-status"' in html
    assert 'aria-live="polite"' in html


def test_mobile_and_reduced_motion_styles():
    css = (FRONTEND_DIR / "styles.css").read_text(encoding="utf-8")
    assert "min-height: 44px" in css
    assert "prefers-reduced-motion: reduce" in css
