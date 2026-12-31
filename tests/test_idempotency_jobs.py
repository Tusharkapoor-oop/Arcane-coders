"""Idempotent unsafe requests, cross-worker job cancellation and the tenant SQL guard."""
from __future__ import annotations

import ast
import re
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from amte.api.app import create_app
from amte.config import Settings
from amte.engine.jobs import JobManager, cancel_requested
from amte.schema import _MIGRATIONS, LATEST_SCHEMA_VERSION
from amte.schemas import JobInfo, RunConfig
from amte.store import Store, utc_now

OLD = "2020-01-01T00:00:00.000Z"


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


def _client(tmp_path: Path, **overrides) -> TestClient:
    settings = Settings(
        db_path=tmp_path / "idempotency.db",
        frontend_dir=tmp_path / "no-frontend",
        code_timeout_seconds=3.0,
        rate_limit_per_minute=0,
        **overrides,
    )
    return TestClient(create_app(settings))


# ------------------------------------------------------------ idempotency API
def test_idempotency_key_replays_and_rejects_conflicts(tmp_path):
    with _client(tmp_path, api_key="write-secret") as client:
        headers = {"X-API-Key": "write-secret"}
        key = "idem-item-0001"
        body = {"id": "idem-item", "spec": _spec()}
        first = client.post("/api/items", json=body, headers={**headers, "Idempotency-Key": key})
        assert first.status_code == 201
        assert "idempotency-replayed" not in first.headers

        replay = client.post("/api/items", json=body, headers={**headers, "Idempotency-Key": key})
        assert replay.status_code == 201
        assert replay.json() == first.json()
        assert replay.headers.get("idempotency-replayed") == "true"
        assert [item["id"] for item in client.get("/api/items", headers=headers).json()] == [
            "idem-item"
        ]

        # Reusing a key for a different request is refused and never reaches the route.
        conflict = client.post(
            "/api/items",
            json={"id": "other-item", "spec": _spec("Other")},
            headers={**headers, "Idempotency-Key": key},
        )
        assert conflict.status_code == 409
        assert "detail" in conflict.json()
        assert client.get("/api/items/other-item", headers=headers).status_code == 404

        # Malformed keys are rejected before any work happens.
        bad = client.post("/api/items", json=body, headers={**headers, "Idempotency-Key": "short"})
        assert bad.status_code == 400

        # Safe methods ignore the header entirely.
        listed = client.get("/api/items", headers={**headers, "Idempotency-Key": key})
        assert listed.status_code == 200


def test_failed_request_releases_the_idempotency_reservation(tmp_path):
    with _client(tmp_path, api_key="write-secret") as client:
        headers = {"X-API-Key": "write-secret", "Idempotency-Key": "idem-retry-0001"}
        invalid = client.post("/api/items", json={"id": "retry-item"}, headers=headers)
        assert invalid.status_code == 422
        retried = client.post(
            "/api/items", json={"id": "retry-item", "spec": _spec("Retry")}, headers=headers
        )
        assert retried.status_code == 201


def test_idempotency_records_are_tenant_scoped_and_expire(tmp_path):
    store = Store(tmp_path / "idem.db")
    args = {
        "key": "same-key-1234",
        "method": "POST",
        "path": "/api/items",
        "request_hash": "hash",
        "now_epoch": 1000.0,
        "ttl_seconds": 60.0,
    }
    assert store.reserve_idempotency(tenant_id="acme", **args)[0] == "reserved"
    assert store.reserve_idempotency(tenant_id="acme", **args)[0] == "in_progress"
    assert store.reserve_idempotency(tenant_id="default", **args)[0] == "reserved"
    assert store.reserve_idempotency(tenant_id="acme", **{**args, "request_hash": "x"})[0] == (
        "conflict"
    )

    assert store.complete_idempotency(
        tenant_id="acme",
        key="same-key-1234",
        status_code=201,
        response_body=b'{"ok":true}',
        response_headers={"content-type": "application/json"},
    )
    outcome, record = store.reserve_idempotency(tenant_id="acme", **args)
    assert outcome == "replay" and record is not None
    assert record["status"] == 201 and record["body"] == b'{"ok":true}'
    assert record["headers"]["content-type"] == "application/json"

    # Both records have expired; purging makes the keys reusable.
    assert store.purge_expired_idempotency(now_epoch=2000.0) == 2
    assert store.reserve_idempotency(tenant_id="acme", **args)[0] == "reserved"


# ------------------------------------------------------- cross-worker cancel
def _wait_for(manager: JobManager, job_id: str, statuses: set[str], timeout: float = 5.0) -> JobInfo:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        info = manager.get(job_id)
        if info is not None and info.status in statuses:
            return info
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not reach {statuses}")


def test_cancel_from_another_job_manager_stops_a_running_job(tmp_path):
    store = Store(tmp_path / "jobs.db")
    worker = JobManager(max_workers=1, store=store)
    control = JobManager(max_workers=1, store=store)
    entered = threading.Event()

    def work():
        entered.set()
        deadline = time.monotonic() + 10
        while not cancel_requested() and time.monotonic() < deadline:
            time.sleep(0.01)
        return SimpleNamespace(run_id="never")

    try:
        job = worker.submit("item-1", RunConfig(), work, tenant_id="acme")
        assert entered.wait(5)
        assert control.get(job.job_id, tenant_id="acme").status == "running"
        # Tenant scoping still applies to the out-of-process cancellation call.
        assert control.cancel(job.job_id, tenant_id="default") is None
        requested = control.cancel(job.job_id, tenant_id="acme")
        assert requested is not None and requested.cancel_requested is True
        done = _wait_for(worker, job.job_id, {"cancelled", "failed", "succeeded"})
        assert done.status == "cancelled"
        assert store.get_job(job.job_id).status == "cancelled"
    finally:
        worker.shutdown()
        control.shutdown()


def test_queued_job_cancelled_externally_is_not_started(tmp_path):
    store = Store(tmp_path / "queued.db")
    store.save_job(
        JobInfo(
            job_id="job_q",
            status="queued",
            tenant_id="acme",
            item_id="item-1",
            grader_profile="robustness",
            created_at=utc_now(),
        )
    )
    cancelled = store.request_job_cancel("job_q", tenant_id="acme")
    assert cancelled is not None and cancelled.status == "cancelled"
    assert cancelled.cancel_requested is True
    assert store.start_job("job_q") is False
    assert store.job_cancel_requested("job_q") is True
    assert store.request_job_cancel("job_q", tenant_id="acme").status == "cancelled"
    assert store.request_job_cancel("missing-job", tenant_id="acme") is None


def test_recover_prefers_cancel_for_flagged_stale_jobs(tmp_path):
    store = Store(tmp_path / "recover.db")
    now = utc_now()
    for job_id in ("job_plain", "job_flagged"):
        store.save_job(
            JobInfo(
                job_id=job_id,
                status="running",
                tenant_id="default",
                item_id="item-1",
                grader_profile="robustness",
                created_at=now,
                started_at=now,
            )
        )
    assert store.request_job_cancel("job_flagged") is not None
    assert store.fail_stale_jobs() == 2
    flagged = store.get_job("job_flagged")
    plain = store.get_job("job_plain")
    assert flagged is not None and flagged.status == "cancelled"
    assert plain is not None and plain.status == "failed" and plain.error


# ------------------------------------------------------- migration + SQL guard
def test_migrations_chain_upgrades_a_v6_database(tmp_path):
    db = tmp_path / "v6.db"
    conn = sqlite3.connect(db)
    for version, statements in _MIGRATIONS:
        if version > 6:
            break
        for statement in statements:
            conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {version}")
    conn.execute(
        "INSERT INTO jobs (job_id, tenant_id, item_id, status, grader_profile, created_at) "
        "VALUES ('legacy_job', 'default', 'item-1', 'succeeded', 'robustness', ?)",
        (OLD,),
    )
    conn.commit()
    conn.close()

    store = Store(db)
    assert store.schema_version() == LATEST_SCHEMA_VERSION >= 7
    job = store.get_job("legacy_job")
    assert job is not None and job.status == "succeeded" and job.cancel_requested is False
    with store._conn() as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
    assert "idempotency_keys" in tables
    assert {"cancel_requested", "cancel_requested_at"} <= columns


_TENANT_TABLES = ("items", "item_versions", "runs", "cases", "findings")
# Aggregate telemetry counts are intentionally global (no tenant identifiers exposed).
_GLOBAL_AGGREGATES = {
    "SELECT COUNT(*) AS n FROM items",
    "SELECT COUNT(*) AS n FROM runs",
    "SELECT COUNT(*) AS n FROM findings",
}


def test_every_store_query_on_tenant_tables_filters_by_tenant():
    """Static guard: tenant-scoped SQL in store modules must filter on tenant_id."""
    root = Path(__file__).resolve().parents[1] / "src" / "amte"
    offenders: list[str] = []
    for path in sorted(root.glob("store*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            sql = " ".join(node.value.split())
            upper = sql.upper()
            if not any(keyword in upper for keyword in ("SELECT ", "INSERT ", "UPDATE ", "DELETE ")):
                continue
            if not any(re.search(rf"\b{table}\b", sql) for table in _TENANT_TABLES):
                continue
            if "tenant_id" in sql or sql in _GLOBAL_AGGREGATES:
                continue
            offenders.append(f"{path.name}:{node.lineno}: {sql[:120]}")
    assert offenders == []
