"""Phase 2 operations: readiness, metrics, API versioning, shared limiter, retention, CLI."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from amte.api.app import create_app
from amte.api.ratelimit import SqliteRateLimiter
from amte.cli import main
from amte.config import Settings
from amte.schema import LATEST_SCHEMA_VERSION
from amte.schemas import JobInfo
from amte.store import Store, utc_now


def _settings(tmp_path: Path, **overrides) -> Settings:
    base = {
        "db_path": tmp_path / "ops.db",
        "frontend_dir": tmp_path / "no-frontend",
        "code_timeout_seconds": 3.0,
        "rate_limit_per_minute": 0,
    }
    base.update(overrides)
    return Settings(**base)


def _spec(title: str = "Explain caching") -> dict:
    return {
        "title": title,
        "question_type": "short_answer",
        "question_text": "Explain caching. You must mention latency.",
        "reference_answer": "Caching stores frequently used data to reduce latency.",
        "intended_competency": "Explain caching",
        "rubric": [
            {
                "id": "c1",
                "name": "Core idea",
                "max_marks": 4,
                "evaluation": "concepts",
                "concept_groups": [["latency"]],
                "question_signals": ["latency"],
            }
        ],
    }


def _cutoff(days: int = 30) -> str:
    moment = datetime.now(UTC) - timedelta(days=days)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


OLD = "2020-01-01T00:00:00.000Z"


def _insert_run(store: Store, run_id: str, created_at: str, tenant_id: str = "default") -> None:
    with store._conn() as conn:
        conn.execute(
            "INSERT INTO runs (id, item_id, item_version, created_at, config_json, grader_json, "
            "baseline_json, summary_json, tenant_id) VALUES (?, 'ghost', 1, ?, '{}', '{}', '{}', '{}', ?)",
            (run_id, created_at, tenant_id),
        )


def _insert_audit(store: Store, tenant_id: str, at: str) -> int:
    return store.record_audit(
        tenant_id=tenant_id, actor="tester", actor_role="admin", action="test", at=at
    )


# --------------------------------------------------------------------- config
def test_new_environment_settings_are_parsed(monkeypatch):
    monkeypatch.setenv("AMTE_SANDBOX_MODE", "DOCKER")
    monkeypatch.setenv("AMTE_SANDBOX_IMAGE", "python:3.13-slim")
    monkeypatch.setenv("AMTE_METRICS_ENABLED", "0")
    monkeypatch.setenv("AMTE_LOG_JSON", "1")
    monkeypatch.setenv("AMTE_RATE_LIMIT_BACKEND", "DB")
    monkeypatch.setenv("AMTE_RATE_LIMIT_FAIL_OPEN", "0")
    monkeypatch.setenv("AMTE_SHUTDOWN_GRACE_SECONDS", "2.5")
    monkeypatch.setenv("AMTE_OIDC_CLIENT_ID", "amte-web")
    monkeypatch.setenv("AMTE_OIDC_CLIENT_SECRET", "shh")
    monkeypatch.setenv("AMTE_OIDC_REDIRECT_URI", "https://amte.example/auth/callback")
    monkeypatch.setenv("AMTE_SESSION_SECRET", "s" * 40)
    monkeypatch.setenv("AMTE_SESSION_TTL_SECONDS", "600")
    monkeypatch.setenv("AMTE_SESSION_COOKIE_SECURE", "1")
    monkeypatch.setenv("AMTE_OIDC_ISSUER", "https://idp.example")
    settings = Settings.from_env(load_dotenv=False)
    assert settings.sandbox_mode == "docker" and settings.sandbox_image == "python:3.13-slim"
    assert settings.metrics_enabled is False and settings.log_json is True
    assert settings.rate_limit_backend == "db" and settings.shutdown_grace_seconds == 2.5
    assert settings.rate_limit_fail_open is False
    assert settings.oidc_login_configured and settings.session_cookie_secure is True
    assert settings.session_secret == "s" * 40 and settings.session_ttl_seconds == 600


def test_invalid_backend_and_sandbox_mode_are_rejected(tmp_path):
    import pytest

    with pytest.raises(ValueError, match="AMTE_RATE_LIMIT_BACKEND"):
        create_app(_settings(tmp_path, rate_limit_backend="redis"))
    with pytest.raises(ValueError, match="AMTE_SANDBOX_MODE"):
        create_app(_settings(tmp_path, sandbox_mode="firecracker"))


# ------------------------------------------------------------- probes/metrics
def test_ready_probe_is_public_and_reports_database_state(tmp_path):
    settings = _settings(tmp_path, api_key="k" * 16)
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/items").status_code == 401
        assert client.get("/api/health").status_code == 200

        ready = client.get("/api/ready")
        assert ready.status_code == 200
        body = ready.json()
        assert body["status"] == "ready"
        assert body["checks"]["database"] == "ok"
        assert body["schema_version"] == LATEST_SCHEMA_VERSION
        assert ready.headers["cache-control"] == "no-store"

        client.app.state.store.ping = lambda: False  # type: ignore[method-assign]
        down = client.get("/api/ready")
        assert down.status_code == 503
        assert down.json()["status"] == "not_ready"
        assert down.json()["checks"]["database"] == "error"


def test_prometheus_metrics_are_aggregate_only_and_can_be_disabled(tmp_path):
    with TestClient(create_app(_settings(tmp_path))) as client:
        client.get("/api/health")
        res = client.get("/metrics")
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/plain")
        text = res.text
        assert 'amte_info{version="' in text
        assert 'amte_http_requests_total{method="GET",status="200"}' in text
        assert "# TYPE amte_http_request_duration_seconds histogram" in text
        assert 'amte_http_request_duration_seconds_bucket{le="0.005"}' in text
        assert 'amte_http_request_duration_seconds_bucket{le="+Inf"}' in text
        assert "amte_http_request_duration_seconds_count " in text
        assert 'amte_db_rows{table="tenants"}' in text
        assert "amte_jobs{" in text
        # Aggregate-only: no tenant identifiers or credential material leak into metrics.
        assert "default" not in text
        assert "tenant_id" not in text

    off = _settings(tmp_path, db_path=tmp_path / "metrics-off.db", metrics_enabled=False)
    with TestClient(create_app(off)) as client:
        assert client.get("/metrics").status_code == 404
        assert client.get("/api/metrics").status_code == 200


def test_prometheus_metrics_require_authentication_when_configured(tmp_path):
    settings = _settings(tmp_path, api_key="m" * 16)
    with TestClient(create_app(settings)) as client:
        assert client.get("/metrics").status_code == 401
        allowed = client.get("/metrics", headers={"X-API-Key": "m" * 16})
        assert allowed.status_code == 200
        assert 'amte_info{version="' in allowed.text


# ------------------------------------------------------- versioning/request id
def test_api_v1_alias_request_ids_and_auth(tmp_path):
    settings = _settings(tmp_path, api_key="w" * 16, read_api_key="r" * 16)
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/meta").status_code == 401
        assert client.get("/api/v1/items", headers={"X-API-Key": "r" * 16}).status_code == 200

        meta = client.get("/api/v1/meta", headers={"X-API-Key": "r" * 16})
        assert meta.status_code == 200
        assert meta.headers["x-api-version"] == "v1"
        assert meta.headers["cache-control"] == "no-store"
        assert meta.json()["multi_tenant"] is True

        # Same request through the unversioned path is served without the version header.
        plain = client.get("/api/meta", headers={"X-API-Key": "r" * 16})
        assert plain.status_code == 200 and "x-api-version" not in plain.headers

        created = client.post(
            "/api/v1/items",
            json={"id": "v1-item", "spec": _spec("Versioned")},
            headers={"X-API-Key": "w" * 16},
        )
        assert created.status_code == 201

        echoed = client.get("/api/meta", headers={"X-API-Key": "r" * 16, "X-Request-ID": "req-abc_123"})
        assert echoed.headers["x-request-id"] == "req-abc_123"
        generated = client.get("/api/meta", headers={"X-API-Key": "r" * 16, "X-Request-ID": "bad id!"})
        assert generated.headers["x-request-id"] != "bad id!"
        assert len(generated.headers["x-request-id"]) == 32


def test_list_endpoints_support_limit_and_offset(tmp_path):
    with TestClient(create_app(_settings(tmp_path))) as client:
        for index in range(3):
            res = client.post("/api/items", json={"id": f"page-{index}", "spec": _spec(f"Page {index}")})
            assert res.status_code == 201
        everything = client.get("/api/items").json()
        assert len(everything) == 3
        page = client.get("/api/items", params={"limit": 1, "offset": 1}).json()
        assert len(page) == 1 and page[0]["id"] == everything[1]["id"]
        tail = client.get("/api/items", params={"offset": 2}).json()
        assert [item["id"] for item in tail] == [everything[2]["id"]]
        assert client.get("/api/items", params={"limit": 0}).status_code == 422
        assert client.get("/api/items", params={"limit": 501}).status_code == 422


# ---------------------------------------------------------------- rate limiter
def test_shared_sqlite_rate_limiter_works_across_instances(tmp_path):
    db = tmp_path / "limits.db"
    Store(db)  # creates the schema including the rate_limits table
    first = SqliteRateLimiter(db, 2, window_seconds=60.0)
    second = SqliteRateLimiter(db, 2, window_seconds=60.0)
    assert first.check("10.0.0.1") is None
    assert second.check("10.0.0.1") is None
    retry_after = first.check("10.0.0.1")
    assert retry_after is not None and 0 < retry_after <= 60
    assert second.check("10.0.0.2") is None
    assert SqliteRateLimiter(db, 0).check("10.0.0.1") is None


def test_db_rate_limit_is_enforced_across_app_restarts(tmp_path):
    settings = _settings(
        tmp_path, db_path=tmp_path / "rl.db", rate_limit_per_minute=2, rate_limit_backend="db"
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/meta").status_code == 200
        assert client.get("/api/meta").status_code == 200
        limited = client.get("/api/meta")
        assert limited.status_code == 429
        assert int(limited.headers["retry-after"]) >= 1
    # A fresh process (new app instance) sharing the database keeps the window.
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/meta").status_code == 429


def test_sqlite_rate_limiter_can_fail_closed(tmp_path, monkeypatch):
    import sqlite3

    db = tmp_path / "limits.db"
    Store(db)
    def broken_connect():
        raise sqlite3.OperationalError("boom")

    broken = SqliteRateLimiter(db, 5)
    monkeypatch.setattr(broken, "_connect", broken_connect)
    assert broken.check("10.0.0.1") is None  # default: availability over strictness
    strict = SqliteRateLimiter(db, 5, fail_open=False)
    monkeypatch.setattr(strict, "_connect", broken_connect)
    assert strict.check("10.0.0.1") == 1.0  # fail closed -> 429 Retry-After: 1


# ------------------------------------------------------------ retention/health
def test_prune_is_tenant_scoped_and_never_removes_active_jobs(tmp_path):
    store = Store(tmp_path / "prune.db")
    store.create_tenant("acme", "Acme")
    _insert_run(store, "run-default-old", OLD, "default")
    _insert_run(store, "run-default-new", utc_now(), "default")
    _insert_run(store, "run-acme-old", OLD, "acme")
    _insert_audit(store, "default", OLD)
    _insert_audit(store, "acme", OLD)
    store.save_job(
        JobInfo(job_id="job_done", status="succeeded", tenant_id="default", item_id="x",
                grader_profile="robust", created_at=OLD, finished_at=OLD)
    )
    store.save_job(
        JobInfo(job_id="job_active", status="queued", tenant_id="default", item_id="x",
                grader_profile="robust", created_at=OLD)
    )
    cutoff = _cutoff()
    dry = store.with_tenant("default").prune(
        runs_before=cutoff, audit_before=cutoff, jobs_before=cutoff, tenant_id="default", dry_run=True
    )
    assert dry == {"runs": 1, "audit": 1, "jobs": 1}
    assert store.with_tenant("default").get_job("job_done") is not None

    # Pruning acme leaves the default tenant's data intact.
    acme = store.with_tenant("acme").prune(
        runs_before=cutoff, audit_before=cutoff, jobs_before=cutoff, tenant_id="acme"
    )
    assert acme == {"runs": 1, "audit": 1, "jobs": 0}
    with store._conn() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM runs WHERE tenant_id = 'default'").fetchone()["n"] == 2
        assert conn.execute("SELECT COUNT(*) AS n FROM audit_log WHERE tenant_id = 'default'").fetchone()["n"] == 1

    result = store.with_tenant("default").prune(
        runs_before=cutoff, audit_before=cutoff, jobs_before=cutoff, tenant_id="default"
    )
    assert result == {"runs": 1, "audit": 1, "jobs": 1}
    assert store.with_tenant("default").get_job("job_done") is None
    assert store.with_tenant("default").get_job("job_active") is not None
    with store._conn() as conn:
        remaining = conn.execute("SELECT id FROM runs WHERE tenant_id = 'default'").fetchall()
    assert [row["id"] for row in remaining] == ["run-default-new"]


def test_integrity_check_and_global_counts(tmp_path):
    store = Store(tmp_path / "integrity.db")
    check = store.integrity_check()
    assert check == {
        "ok": True,
        "schema_version": LATEST_SCHEMA_VERSION,
        "integrity": "ok",
        "foreign_key_violations": 0,
    }
    counts = store.global_counts()
    assert counts["tenants"] == 1 and counts["jobs"] == 0 and counts["active_api_keys"] == 0
    assert set(counts) >= {"tenants", "items", "runs", "findings", "api_keys", "audit_log", "jobs"}


# ------------------------------------------------------------------------- CLI
def test_cli_check_prune_backup_restore(tmp_path, monkeypatch, capsys):
    db = tmp_path / "cli.db"
    store = Store(db)
    _insert_run(store, "run-old", OLD, "default")
    _insert_audit(store, "default", OLD)
    monkeypatch.setenv("AMTE_DB_PATH", str(db))

    assert main(["check"]) == 0
    check_out = json.loads(capsys.readouterr().out)
    assert check_out["ok"] is True and check_out["schema_version"] == LATEST_SCHEMA_VERSION

    assert main(["prune"]) == 2
    assert main(["prune", "--audit-days", "30", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "would delete" in out and "audit=1" in out
    assert main(["prune", "--runs-days", "30", "--audit-days", "30"]) == 0
    capsys.readouterr()
    with store._conn() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"] == 0
        assert conn.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"] == 0

    backup = tmp_path / "backup.db"
    assert main(["backup", str(backup)]) == 0
    assert backup.is_file()
    capsys.readouterr()

    restored = tmp_path / "restored.db"
    assert main(["restore", str(backup), str(restored)]) == 0
    assert "restored" in capsys.readouterr().out
    assert Store(restored).integrity_check()["ok"] is True
    assert main(["restore", str(backup), str(restored)]) == 2
    assert main(["restore", str(backup), str(restored), "--force"]) == 0
    assert main(["restore", str(tmp_path / "missing.db"), str(tmp_path / "other.db")]) == 1
