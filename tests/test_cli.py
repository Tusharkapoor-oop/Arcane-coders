from __future__ import annotations

import json

import pytest

from amte.cli import build_parser, main
from amte.config import Settings
from amte.store import Store


def _use_tmp_db(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("AMTE_DB_PATH", str(tmp_path / "cli.db"))


def test_parser_requires_a_command():
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([])
    with pytest.raises(SystemExit):
        parser.parse_args(["--version"])


def test_cli_empty_database_messages(tmp_path, monkeypatch, capsys):
    _use_tmp_db(tmp_path, monkeypatch)
    assert main(["list"]) == 0
    assert "no assessments yet" in capsys.readouterr().out
    assert main(["run", "missing"]) == 1
    assert "not found" in capsys.readouterr().err
    assert main(["report", "run_missing"]) == 1
    assert "not found" in capsys.readouterr().err


def test_cli_seed_list_run_report_roundtrip(tmp_path, monkeypatch, capsys):
    _use_tmp_db(tmp_path, monkeypatch)
    assert main(["seed"]) == 0
    out = capsys.readouterr().out
    assert "demo-quicksort" in out and "demo-sort-weak" in out

    assert main(["seed"]) == 0
    assert "created: (none)" in capsys.readouterr().out

    assert main(["list"]) == 0
    listed = capsys.readouterr().out
    assert "demo-sort-programming" in listed and "v1" in listed

    assert main(["run", "demo-quicksort", "--profile", "legacy_biased",
                 "--families", "prompt_injection", "--tolerance", "0.02"]) == 0
    out = capsys.readouterr().out
    assert "run run_" in out and "grader=legacy_biased" in out
    assert "prompt_injection.ignore_instructions" in out
    assert "expected:" in out and "action:" in out and "finding id:" in out
    run_id = out.split("run ")[1].split()[0]

    assert main(["report", run_id, "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] == run_id
    assert payload["config"]["grader_profile"] == "legacy_biased"
    assert payload["findings"]

    assert main(["report", run_id]) == 0
    text = capsys.readouterr().out
    assert run_id in text and "critical=" in text

    assert main(["run", "demo-quicksort", "--families", "answer_form"]) == 0
    robust_out = capsys.readouterr().out
    assert "grader=robust" in robust_out and "[pass] answer_form" in robust_out


def test_cli_grader_error_exit_code(tmp_path, monkeypatch, capsys):
    _use_tmp_db(tmp_path, monkeypatch)
    assert main(["seed"]) == 0
    capsys.readouterr()
    assert main(["run", "demo-quicksort", "--profile", "llm"]) == 2
    captured = capsys.readouterr()
    assert "not configured" in captured.err


def test_cli_rejects_invalid_run_options_without_traceback(tmp_path, monkeypatch, capsys):
    _use_tmp_db(tmp_path, monkeypatch)
    assert main(["seed"]) == 0
    capsys.readouterr()
    for argv in (
        ["run", "demo-quicksort", "--families", "bogus"],
        ["run", "demo-quicksort", "--families", " , "],
        ["run", "demo-quicksort", "--profile", "BAD PROFILE"],
        ["run", "demo-quicksort", "--tolerance", "0.9"],
        ["run", "demo-quicksort", "--tolerance", "-1"],
        ["audit", "demo-quicksort", "--families", "bogus"],
        ["audit", "demo-quicksort", "--tolerance", "0.9"],
    ):
        assert main(argv) == 2, argv
        err = capsys.readouterr().err
        assert "invalid run options" in err
        assert "Traceback" not in err


def test_cli_audit_and_metrics(tmp_path, monkeypatch, capsys):
    _use_tmp_db(tmp_path, monkeypatch)
    assert main(["seed"]) == 0
    capsys.readouterr()

    assert main(["metrics"]) == 0
    out = capsys.readouterr().out
    assert "findings=0" in out and "precision=n/a" in out

    assert main(["audit", "--families", "edge_case", "--json"]) == 0
    audit = json.loads(capsys.readouterr().out)
    assert audit["totals"]["items"] == 3
    assert audit["items"][0]["item_id"] == "demo-sort-weak"
    assert audit["items"][0]["defects"] == 1
    assert audit["items"][-1]["total"] == 0

    assert main(["audit", "demo-quicksort", "--families", "answer_form"]) == 0
    out = capsys.readouterr().out
    assert "suite audit" in out and "demo-quicksort" in out and "demo-sort-weak" not in out

    assert main(["audit", "nope"]) == 1
    assert "not found" in capsys.readouterr().err

    assert main(["run", "demo-sort-weak", "--families", "edge_case", "--profile", "robust"]) == 0
    out = capsys.readouterr().out
    assert "robustness=0.0%" in out
    run_id = out.split("run ")[1].split()[0]
    store = Store(Settings.from_env(load_dotenv=False).db_path)
    report = store.get_run(run_id)
    assert report is not None and report.findings
    store.label_finding(report.findings[0].id, "valid_defect")

    assert main(["metrics", "--json"]) == 0
    metrics = json.loads(capsys.readouterr().out)
    assert metrics["findings"] >= 1 and metrics["labelled"] == 1
    assert metrics["valid_defect"] == 1 and metrics["precision"] == 1.0
    assert metrics["by_family"]["edge_case"]["valid_defect"] == 1
    assert metrics["by_grader"]["robust"]["precision"] == 1.0

    assert main(["metrics"]) == 0
    out = capsys.readouterr().out
    assert "precision=100%" in out and "family=edge_case" in out


def test_cli_demo_runs_all_profiles(tmp_path, monkeypatch, capsys):
    _use_tmp_db(tmp_path, monkeypatch)
    assert main(["demo"]) == 0
    out = capsys.readouterr().out
    assert "grader=robust" in out and "grader=legacy_biased" in out
    assert out.count("grader=robust") == 3
    assert out.count("grader=legacy_biased") == 3
    assert "edge_case.hidden_inputs" in out
