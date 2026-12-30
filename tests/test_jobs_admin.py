"""Durable job journal, cancellation, admin quota edits, sandbox mode and log redaction."""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from amte.api.app import create_app
from amte.config import Settings
from amte.engine.jobs import (
    JobManager,
    RunCancelled,
    cancel_requested,
)
from amte.grading.base import GraderError
from amte.grading.factory import make_grader
from amte.grading.sandbox import normalize_sandbox_mode, run_python_tests
from amte.grading.sandbox_docker import build_docker_command, execute_in_docker
from amte.schemas import JobInfo, RunConfig
from amte.seed import QUICKSORT_ID
from amte.store import Store, utc_now

OLD = "2020-01-01T00:00:00.000Z"


def _settings(tmp_path: Path, **overrides) -> Settings:
    base = {
        "db_path": tmp_path / "jobs.db",
        "frontend_dir": tmp_path / "no-frontend",
        "code_timeout_seconds": 3.0,
        "rate_limit_per_minute": 0,
    }
    base.update(overrides)
    return Settings(**base)


def _wait_for(manager: JobManager, job_id: str, statuses: set[str], timeout: float = 10.0) -> JobInfo:
    deadline = time.time() + timeout
    current = manager.get(job_id)
    while time.time() < deadline:
        current = manager.get(job_id)
        if current is not None and current.status in statuses:
            return current
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not reach {statuses}; last={current!r}")


# -------------------------------------------------------------- durable jobs
def test_job_journal_persists_transitions_and_recovers_after_restart(tmp_path):
    store = Store(tmp_path / "journal.db")
    manager = JobManager(max_workers=1, store=store)
    job = manager.submit(
        "item-1", RunConfig(), lambda: SimpleNamespace(run_id="run_ok"), tenant_id="acme"
    )
    done = _wait_for(manager, job.job_id, {"succeeded"})
    assert done.run_id == "run_ok" and done.tenant_id == "acme"
    stored = store.get_job(job.job_id)
    assert stored is not None and stored.status == "succeeded" and stored.run_id == "run_ok"
    assert stored.tenant_id == "acme" and stored.started_at and stored.finished_at
    assert [j.job_id for j in store.list_jobs(tenant_id="acme")] == [job.job_id]
    assert store.list_jobs(tenant_id="default") == []
    assert store.get_job(job.job_id, tenant_id="default") is None
    manager.shutdown()

    # Simulate a crash leaving active rows behind; a fresh process recovers them.
    store.save_job(
        JobInfo(job_id="job_orphan_q", status="queued", tenant_id="default", item_id="x",
                grader_profile="robust", created_at=utc_now())
    )
    store.save_job(
        JobInfo(job_id="job_orphan_r", status="running", tenant_id="default", item_id="x",
                grader_profile="robust", created_at=utc_now())
    )
    fresh = JobManager(max_workers=1, store=store)
    assert fresh.recover_interrupted() == 2
    for job_id in ("job_orphan_q", "job_orphan_r"):
        recovered = fresh.get(job_id)
        assert recovered is not None and recovered.status == "failed"
        assert "restart" in (recovered.error or "")
    assert fresh.recover_interrupted() == 0
    assert fresh.cancel("job_orphan_q") == store.get_job("job_orphan_q")
    assert fresh.get("job_missing") is None and fresh.cancel("job_missing") is None
    fresh.shutdown()


def test_queued_job_is_cancelled_before_it_runs(tmp_path):
    store = Store(tmp_path / "cancel.db")
    manager = JobManager(max_workers=1, store=store)
    started, release = threading.Event(), threading.Event()
    ran_second = threading.Event()

    def first_work():
        started.set()
        release.wait(5)
        return SimpleNamespace(run_id="run_first")

    def second_work():
        ran_second.set()
        return SimpleNamespace(run_id="run_second")

    first = manager.submit("item", RunConfig(), first_work, tenant_id="default")
    assert started.wait(5)
    second = manager.submit("item", RunConfig(), second_work, tenant_id="default")
    cancelled = manager.cancel(second.job_id, tenant_id="default")
    assert cancelled is not None and cancelled.status == "cancelled"
    assert cancelled.error == "cancelled by request"
    assert store.get_job(second.job_id).status == "cancelled"
    # Wrong tenant cannot cancel or read the job.
    assert manager.cancel(first.job_id, tenant_id="acme") is None
    assert manager.get(first.job_id, tenant_id="acme") is None
    release.set()
    assert _wait_for(manager, first.job_id, {"succeeded"}).run_id == "run_first"
    assert not ran_second.is_set()
    assert manager.list_jobs(tenant_id="default")[0].job_id == first.job_id
    manager.shutdown()


def test_running_job_stops_cooperatively_via_run_cancelled(tmp_path):
    store = Store(tmp_path / "coop.db")
    manager = JobManager(max_workers=1, store=store)
    started = threading.Event()

    def cancellable_work():
        started.set()
        while not cancel_requested():
            time.sleep(0.01)
        raise RunCancelled()

    job = manager.submit("item", RunConfig(), cancellable_work, tenant_id="default")
    assert started.wait(5)
    manager.cancel(job.job_id, tenant_id="default")
    finished = _wait_for(manager, job.job_id, {"cancelled", "failed", "succeeded"})
    assert finished.status == "cancelled"
    assert finished.error == "cancelled by request" and finished.finished_at
    assert store.get_job(job.job_id).status == "cancelled"
    # Cancelling an already-finished job is a no-op that returns current state.
    again = manager.cancel(job.job_id, tenant_id="default")
    assert again is not None and again.status == "cancelled"
    manager.shutdown()


def test_shutdown_cancels_queued_jobs_and_rejects_new_work(tmp_path):
    from amte.engine.jobs import JobQueueFullError

    manager = JobManager(max_workers=1)
    started, release = threading.Event(), threading.Event()

    def blocker():
        started.set()
        release.wait(5)
        return SimpleNamespace(run_id="run_block")

    manager.submit("item", RunConfig(), blocker)
    assert started.wait(5)
    queued = manager.submit("item", RunConfig(), lambda: SimpleNamespace(run_id="run_never"))
    manager.shutdown(timeout=0.01)
    assert manager.get(queued.job_id).status == "cancelled"
    release.set()
    with pytest.raises(JobQueueFullError):
        manager.submit("item", RunConfig(), lambda: SimpleNamespace(run_id="run_late"))


# ------------------------------------------------------------- API job routes
def test_job_routes_are_tenant_scoped_and_audit_cancellation(tmp_path):
    settings = _settings(tmp_path, api_key="d" * 16)
    store = Store(settings.db_path)
    store.create_tenant("acme", "Acme")
    _, acme_key = store.create_api_key("acme", "acme-worker", "author")
    default_headers = {"X-API-Key": "d" * 16}
    acme_headers = {"X-API-Key": acme_key}
    with TestClient(create_app(settings)) as client:
        store.save_job(
            JobInfo(job_id="job_done", status="succeeded", tenant_id="default", item_id=QUICKSORT_ID,
                    grader_profile="robust", created_at=utc_now())
        )
        assert [j["job_id"] for j in client.get("/api/jobs", headers=default_headers).json()] == ["job_done"]
        assert client.get("/api/jobs/job_done", headers=acme_headers).status_code == 404
        assert client.get("/api/jobs", headers=acme_headers).json() == []
        assert client.delete("/api/jobs/job_done", headers=acme_headers).status_code == 404
        assert client.get("/api/jobs/missing", headers=default_headers).status_code == 404

        # A running in-memory job is cancellable through DELETE and audited.
        gate, release = threading.Event(), threading.Event()

        def work():
            gate.set()
            release.wait(5)
            return SimpleNamespace(run_id="run_cancel")

        job = client.app.state.jobs.submit(QUICKSORT_ID, RunConfig(), work, tenant_id="default")
        assert gate.wait(5)
        res = client.delete(f"/api/jobs/{job.job_id}", headers=default_headers)
        assert res.status_code == 200
        assert res.json()["status"] in {"running", "cancelled"}
        release.set()
        deadline = time.time() + 10
        while time.time() < deadline:
            current = client.get(f"/api/jobs/{job.job_id}", headers=default_headers).json()
            if current["status"] not in {"queued", "running"}:
                break
            time.sleep(0.02)
        assert current["status"] == "cancelled"
        audit = client.get("/api/admin/audit", params={"action": "job.cancel"}, headers=default_headers)
        assert audit.status_code == 200 and audit.json()[0]["resource_id"] == job.job_id

        # Viewers cannot cancel jobs.
        _, viewer_key = store.create_api_key("acme", "viewer", "viewer")
        viewer = {"X-API-Key": viewer_key}
        assert client.delete(f"/api/jobs/{job.job_id}", headers=viewer).status_code == 403


# ----------------------------------------------------- admin quota edits/prune
def _rsa_keypair():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk.update({"kid": "kid-1", "use": "sig", "alg": "RS256"})
    return private_key, {"keys": [jwk]}


def _token(private_key, claims: dict) -> str:
    defaults = {
        "iss": "https://idp.example",
        "aud": "amte-api",
        "sub": "platform-1",
        "exp": int(time.time()) + 600,
        "roles": ["platform_admin"],
        "tenant": "",
    }
    defaults.update(claims)
    return jwt.encode(defaults, private_key, algorithm="RS256", headers={"kid": "kid-1"})


def _platform_client(tmp_path: Path) -> TestClient:
    key, jwks = _rsa_keypair()
    settings = _settings(
        tmp_path,
        environment="development",
        oidc_issuer="https://idp.example",
        oidc_audience="amte-api",
        oidc_jwks_json=json.dumps(jwks),
    )
    client = TestClient(create_app(settings))
    client.headers.update({"Authorization": "Bearer " + _token(key, {})})
    return client


def test_admin_can_patch_tenant_quotas_with_audit(tmp_path):
    with _platform_client(tmp_path) as client:
        created = client.post("/api/admin/tenants", json={"id": "acme", "name": "Acme"})
        assert created.status_code == 201
        patched = client.patch(
            "/api/admin/tenants/acme",
            json={"name": "Acme Corp", "max_items": 7, "max_runs_per_day": 11, "max_pending_jobs": 2},
        )
        assert patched.status_code == 200
        body = patched.json()
        assert body["name"] == "Acme Corp"
        assert (body["max_items"], body["max_runs_per_day"], body["max_pending_jobs"]) == (7, 11, 2)
        # Omitted fields keep their values.
        partial = client.patch("/api/admin/tenants/acme", json={"max_items": 9})
        assert partial.status_code == 200 and partial.json()["max_runs_per_day"] == 11
        assert client.patch("/api/admin/tenants/missing", json={"max_items": 1}).status_code == 404
        assert client.patch("/api/admin/tenants/acme", json={"max_items": -1}).status_code == 422
        assert client.patch("/api/admin/tenants/acme", json={"name": ""}).status_code == 422
        assert client.patch("/api/admin/tenants/acme", json={"unknown": 1}).status_code == 422
        # Tenant administration is audited in the target tenant's audit log.
        audit = client.app.state.store.with_tenant("acme").list_audit(action="tenant.update")
        assert len(audit) == 2
        assert audit[0].resource_id == "acme" and audit[0].tenant_id == "acme"


def test_admin_prune_endpoint_dry_run_then_delete(tmp_path):
    with _platform_client(tmp_path) as client:
        store: Store = client.app.state.store
        with store._conn() as conn:
            conn.execute(
                "INSERT INTO runs (id, item_id, item_version, created_at, config_json, grader_json, "
                "baseline_json, summary_json, tenant_id) VALUES ('run_old', 'ghost', 1, ?, '{}', '{}', '{}', '{}', 'default')",
                (OLD,),
            )
        store.record_audit(tenant_id="default", actor="tester", actor_role="admin", action="old")
        with store._conn() as conn:
            conn.execute("UPDATE audit_log SET at = ? WHERE action = 'old'", (OLD,))
        store.save_job(
            JobInfo(job_id="job_old_done", status="succeeded", tenant_id="default", item_id="x",
                    grader_profile="robust", created_at=OLD, finished_at=OLD)
        )
        store.save_job(
            JobInfo(job_id="job_old_active", status="running", tenant_id="default", item_id="x",
                    grader_profile="robust", created_at=OLD)
        )

        empty = client.post("/api/admin/maintenance/prune", json={})
        assert empty.status_code == 422
        unknown = client.post(
            "/api/admin/maintenance/prune", json={"runs_older_than_days": 1, "tenant_id": "nope"}
        )
        assert unknown.status_code == 404

        dry = client.post(
            "/api/admin/maintenance/prune",
            json={"runs_older_than_days": 30, "audit_older_than_days": 30,
                  "jobs_older_than_days": 30, "tenant_id": "default", "dry_run": True},
        )
        assert dry.status_code == 200
        assert dry.json() == [{"tenant_id": "default", "dry_run": True, "runs": 1, "audit": 1, "jobs": 1}]
        assert store.get_job("job_old_done") is not None

        real = client.post(
            "/api/admin/maintenance/prune",
            json={"runs_older_than_days": 30, "audit_older_than_days": 30,
                  "jobs_older_than_days": 30, "tenant_id": "default", "dry_run": False},
        )
        assert real.status_code == 200
        counts = real.json()[0]
        assert counts["runs"] == 1 and counts["audit"] == 1 and counts["jobs"] == 1
        assert store.get_job("job_old_done") is None
        assert store.get_job("job_old_active") is not None
        audit = client.get("/api/admin/audit", params={"action": "maintenance.prune"}).json()
        assert len(audit) >= 1


def test_prune_endpoint_requires_platform_admin(tmp_path):
    settings = _settings(tmp_path, api_key="k" * 16)
    with TestClient(create_app(settings)) as client:
        res = client.post(
            "/api/admin/maintenance/prune",
            json={"runs_older_than_days": 30},
            headers={"X-API-Key": "k" * 16},
        )
        assert res.status_code == 403


# -------------------------------------------------------------------- sandbox
def test_docker_sandbox_command_is_locked_down_and_fails_closed(tmp_path, monkeypatch):
    argv = build_docker_command(str(tmp_path), "python:3.12-alpine")
    joined = " ".join(argv)
    for flag in ("--network none", "--read-only", "--cap-drop ALL", "--security-opt no-new-privileges",
                 "--pids-limit 64", "--memory 256m", "--rm", "python:3.12-alpine", "-I"):
        assert flag in joined
    assert f"{tmp_path}:/work" in argv and argv[-1] == "/work/out.json"
    assert argv[0] == "docker"

    assert normalize_sandbox_mode("LOCAL") == "local"
    assert normalize_sandbox_mode("docker") == "docker"
    with pytest.raises(ValueError, match="sandbox mode"):
        normalize_sandbox_mode("firecracker")

    monkeypatch.setattr("amte.grading.sandbox_docker.docker_available", lambda: False)
    timed_out, error, raw = execute_in_docker("def f():\n    return 1\n", "f", [{"name": "t", "input": 1}], 2.0)
    assert timed_out is False and raw == [] and "not available" in (error or "")

    # Grader construction in docker mode fails closed when docker is missing.
    docker_settings = _settings(tmp_path, sandbox_mode="docker")
    with pytest.raises(GraderError, match="docker"):
        make_grader("robust", docker_settings)
    # Local mode still builds a grader and executes code normally.
    local = make_grader("robust", _settings(tmp_path, sandbox_mode="local"))
    assert local is not None

    code = "def double(x):\n    return x * 2\n"
    ok = run_python_tests(code, "double", [{"name": "one", "input": 5, "expected": 10}], timeout=3.0)
    assert ok.results and ok.results[0].passed
    blocked = run_python_tests(
        code, "double", [{"name": "one", "input": 5, "expected": 10}], timeout=3.0, mode="docker"
    )
    assert blocked.results and not blocked.results[0].passed
    assert "not available" in (blocked.results[0].error or "")


# ---------------------------------------------------------------- access logs
def test_access_logs_redact_query_strings_and_credentials(tmp_path, monkeypatch, caplog):
    from amte.api.app import create_app as build_app

    settings = _settings(tmp_path, api_key="s" * 16, log_json=True, environment="production")
    with caplog.at_level(logging.INFO, logger="amte.access"), TestClient(build_app(settings)) as client:
        res = client.get(
            "/api/meta?token=super-secret-value",
            headers={"X-API-Key": "s" * 16, "Authorization": "Bearer another-secret"},
        )
        assert res.status_code == 200
        assert res.headers["x-request-id"]
    records = [r for r in caplog.records if r.name == "amte.access"]
    assert records
    payload = json.loads(records[-1].getMessage())
    assert payload["event"] == "http_request"
    assert payload["path"] == "/api/meta" and payload["status"] == 200
    assert payload["tenant_id"] == "default" and payload["auth_method"] == "legacy"
    blob = records[-1].getMessage()
    assert "super-secret-value" not in blob
    assert "s" * 16 not in blob and "another-secret" not in blob
    assert "api_key" not in blob.lower()


def test_access_log_path_cannot_inject_control_characters(caplog):
    from amte.observability import log_access

    with caplog.at_level(logging.INFO, logger="amte.access"):
        log_access(
            request_id="r1",
            method="GET",
            path="/api/meta\nforged level=CRITICAL",
            status=200,
            duration_ms=1.0,
        )
    record = [r for r in caplog.records if r.name == "amte.access"][-1]
    message = record.getMessage()
    assert "\n" not in message and "\r" not in message
    assert "forged" in message and "?" in message
