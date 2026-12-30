from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from amte.api.app import create_app
from amte.config import Settings
from amte.seed import QUICKSORT_ID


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
        db_path=tmp_path / "hardening.db",
        frontend_dir=tmp_path / "no-frontend",
        code_timeout_seconds=3.0,
        **overrides,
    )
    return TestClient(create_app(settings))


def test_api_key_auth_enforces_read_and_write_scopes(tmp_path):
    with _client(tmp_path, api_key="write-secret", read_api_key="read-secret") as client:
        assert client.get("/api/health").status_code == 200
        unauth = client.get("/api/items")
        assert unauth.status_code == 401
        assert unauth.headers["www-authenticate"] == "Bearer"
        assert "write-secret" not in unauth.text and "read-secret" not in unauth.text

        assert client.get("/api/items", headers={"X-API-Key": "read-secret"}).status_code == 200
        assert client.get("/api/items", headers={"Authorization": "Bearer read-secret"}).status_code == 200
        assert client.get("/api/items", headers={"X-API-Key": "wrong"}).status_code == 401

        # A read key must not authorise mutations.
        denied = client.post("/api/items", json={"id": "nope", "spec": _spec()}, headers={"X-API-Key": "read-secret"})
        assert denied.status_code == 401
        created = client.post(
            "/api/items", json={"id": "ok-item", "spec": _spec()}, headers={"X-API-Key": "write-secret"}
        )
        assert created.status_code == 201
        assert client.get("/api/items/ok-item", headers={"X-API-Key": "write-secret"}).status_code == 200


def test_read_only_key_cannot_write_when_no_write_key_is_set(tmp_path):
    with _client(tmp_path, read_api_key="read-secret") as client:
        assert client.get("/api/items", headers={"X-API-Key": "read-secret"}).status_code == 200
        assert client.post(
            "/api/items", json={"id": "nope", "spec": _spec()}, headers={"X-API-Key": "read-secret"}
        ).status_code == 401


def test_rate_limiter_returns_429_with_retry_after(tmp_path):
    with _client(tmp_path, rate_limit_per_minute=3) as client:
        for _ in range(3):
            assert client.get("/api/meta").status_code == 200
        limited = client.get("/api/meta")
        assert limited.status_code == 429
        assert int(limited.headers["retry-after"]) >= 1
        assert limited.headers["cache-control"] == "no-store"


def test_rate_limiter_can_be_disabled(tmp_path):
    with _client(tmp_path, rate_limit_per_minute=0) as client:
        for _ in range(10):
            assert client.get("/api/meta").status_code == 200


def test_cross_site_writes_are_blocked_but_same_origin_allowed(tmp_path):
    with _client(tmp_path) as client:
        evil = {"Origin": "https://evil.example"}
        cross = client.post("/api/items", json={"id": "x-site", "spec": _spec()}, headers=evil)
        assert cross.status_code == 403 and cross.headers["x-frame-options"] == "DENY"
        fetch_site = client.post(
            "/api/items", json={"id": "x-site", "spec": _spec()}, headers={"Sec-Fetch-Site": "cross-site"}
        )
        assert fetch_site.status_code == 403
        null_origin = client.post(
            "/api/items", json={"id": "x-site", "spec": _spec()}, headers={"Origin": "null"}
        )
        assert null_origin.status_code == 403
        same = client.post(
            "/api/items",
            json={"id": "x-site", "spec": _spec()},
            headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
        )
        assert same.status_code == 201
        # GET requests are not blocked by origin checks (they have no side effects).
        assert client.get("/api/items", headers=evil).status_code == 200


def test_security_headers_include_cache_and_permissions_policy(client):
    res = client.get("/api/meta")
    assert res.headers["cache-control"] == "no-store"
    assert "camera=()" in res.headers["permissions-policy"]
    assert res.headers["cross-origin-opener-policy"] == "same-origin"
    page = client.get("/does-not-exist")
    assert page.status_code in (404, 405) or "cache-control" in page.headers


def test_background_runs_execute_and_report_status(seeded_client):
    res = seeded_client.post(
        f"/api/items/{QUICKSORT_ID}/runs",
        params={"background": "true"},
        json={"families": ["answer_form"], "grader_profile": "robust"},
    )
    assert res.status_code == 202
    job = res.json()
    assert job["status"] in {"queued", "running", "succeeded"}
    assert job["job_id"].startswith("job_")

    deadline = time.time() + 20
    current = job
    while current["status"] in {"queued", "running"} and time.time() < deadline:
        time.sleep(0.05)
        current = seeded_client.get(f"/api/jobs/{job['job_id']}").json()
    assert current["status"] == "succeeded", current
    assert current["run_id"] and current["started_at"] and current["finished_at"]
    report = seeded_client.get(f"/api/runs/{current['run_id']}")
    assert report.status_code == 200 and report.json()["item_id"] == QUICKSORT_ID
    jobs = seeded_client.get("/api/jobs").json()
    assert any(j["job_id"] == job["job_id"] for j in jobs)
    assert seeded_client.get("/api/jobs/job_missing").status_code == 404


def test_background_run_validates_item_before_queueing(seeded_client):
    res = seeded_client.post(
        "/api/items/unknown-item/runs", params={"background": "true"}, json={"families": ["answer_form"]}
    )
    assert res.status_code == 404


def test_export_import_round_trip(tmp_path):
    with _client(tmp_path) as client:
        created = client.post("/api/items", json={"id": "export-me", "spec": _spec("Export me")})
        assert created.status_code == 201
        exported = client.get("/api/items/export-me/export")
        assert exported.status_code == 200
        payload = exported.json()
        assert payload["amte_export"] == 1 and payload["item_id"] == "export-me"
        spec = payload["spec"]

        everything = client.get("/api/export").json()
        assert everything["amte_export"] == 1 and len(everything["items"]) == 1

        imported = client.post(
            "/api/items/import",
            json={
                "items": [
                    {"id": "export-me", "spec": spec},
                    {"id": "copy-of-export", "spec": spec},
                ]
            },
        )
        assert imported.status_code == 200
        assert imported.json() == {"created": ["copy-of-export"], "skipped": ["export-me"]}
        assert client.get("/api/items/copy-of-export").json()["spec"]["title"] == "Export me"

        bad = client.post("/api/items/import", json={"items": []})
        assert bad.status_code == 422
        assert client.post(
            "/api/items/import", json={"items": [{"id": "Bad ID!", "spec": spec}]}
        ).status_code == 422
        assert client.get("/api/items/missing/export").status_code == 404


def test_version_diff_reports_structured_changes(tmp_path):
    with _client(tmp_path) as client:
        assert client.post("/api/items", json={"id": "diff-item", "spec": _spec()}).status_code == 201
        assert client.get("/api/items/diff-item/diff").status_code == 400
        updated = _spec("Explain caching clearly")
        updated["rubric"][0]["max_marks"] = 5
        assert client.put("/api/items/diff-item", json=updated).status_code == 200

        diff = client.get("/api/items/diff-item/diff")
        assert diff.status_code == 200
        body = diff.json()
        assert (body["from_version"], body["to_version"]) == (1, 2)
        changes = {c["path"]: c for c in body["changes"]}
        assert changes["title"]["kind"] == "changed"
        assert changes["title"]["before"] == "Explain caching"
        assert changes["title"]["after"] == "Explain caching clearly"
        assert changes["rubric[0].max_marks"]["before"] == 4

        explicit = client.get("/api/items/diff-item/diff", params={"from_version": 1, "to_version": 2})
        assert explicit.status_code == 200
        assert client.get("/api/items/diff-item/diff", params={"from_version": 2, "to_version": 2}).status_code == 400
        assert client.get("/api/items/diff-item/diff", params={"from_version": 9, "to_version": 2}).status_code == 404
        assert client.get("/api/items/missing/diff").status_code == 404


def test_job_manager_records_failures_without_leaking_details():
    from amte.engine.jobs import JobManager
    from amte.schemas import RunConfig

    jobs = JobManager(max_workers=1)
    config = RunConfig()

    def boom() -> None:
        raise RuntimeError("secret internal path C:/x")

    failed = jobs.submit("item", config, boom)
    deadline = time.time() + 5
    current = jobs.get(failed.job_id)
    while current and current.status in {"queued", "running"} and time.time() < deadline:
        time.sleep(0.02)
        current = jobs.get(failed.job_id)
    jobs.shutdown()
    assert current is not None and current.status == "failed"
    assert current.error == "internal error while running mutations"
    assert "secret internal path" not in (current.error or "")


def test_non_ascii_api_key_header_is_rejected_cleanly(tmp_path):
    with _client(tmp_path, api_key="write-secret") as client:
        key_header = [(b"x-api-key", "clé".encode())]
        res = client.get("/api/items", headers=key_header)
        assert res.status_code == 401
        assert res.headers["www-authenticate"] == "Bearer"
        assert res.headers["x-content-type-options"] == "nosniff"
        bearer = [(b"authorization", b"Bearer " + "café".encode())]
        assert client.get("/api/items", headers=bearer).status_code == 401
        # A correctly encoded key still authenticates.
        assert client.get("/api/items", headers={"X-API-Key": "write-secret"}).status_code == 200


def test_rate_limiter_eviction_keeps_existing_counters():
    from amte.api.security import RateLimiter

    limiter = RateLimiter(limit_per_minute=2, max_clients=2)
    assert limiter.check("a") is None
    assert limiter.check("a") is None
    assert limiter.check("a") is not None
    assert limiter.check("b") is None
    assert limiter.check("c") is None  # evicts the single oldest bucket ("a")
    assert limiter.check("b") is None
    assert limiter.check("b") is not None  # "b" counter survived the new client


def test_job_queue_is_bounded_and_rejects_when_full():
    import threading
    from types import SimpleNamespace

    from amte.engine.jobs import JobManager, JobQueueFullError
    from amte.schemas import RunConfig

    gate = threading.Event()
    release = threading.Event()
    jobs = JobManager(max_workers=1, max_pending=2)
    config = RunConfig()

    def work() -> SimpleNamespace:
        gate.set()
        release.wait(5)
        return SimpleNamespace(run_id="run_test")

    first = jobs.submit("item", config, work)
    assert gate.wait(5)
    second = jobs.submit("item", config, work)
    with pytest.raises(JobQueueFullError):
        jobs.submit("item", config, work)
    release.set()
    deadline = time.time() + 5
    while time.time() < deadline:
        current = jobs.get(second.job_id)
        if current and current.status not in {"queued", "running"}:
            break
        time.sleep(0.02)
    assert jobs.get(first.job_id).status == "succeeded"
    assert jobs.get(second.job_id).status == "succeeded"
    jobs.shutdown()
    with pytest.raises(JobQueueFullError):
        jobs.submit("item", config, work)


def test_background_run_returns_503_when_queue_is_full(tmp_path, monkeypatch):
    from amte.engine.jobs import JobQueueFullError

    with _client(tmp_path) as client:
        assert client.post("/api/seed").status_code == 200

        def full(*_args, **_kwargs):
            raise JobQueueFullError("background job queue is full")

        monkeypatch.setattr(client.app.state.jobs, "submit", full)
        res = client.post(
            f"/api/items/{QUICKSORT_ID}/runs",
            params={"background": "true"},
            json={"families": ["answer_form"], "grader_profile": "robust"},
        )
        assert res.status_code == 503
        assert res.headers["retry-after"] == "5"
        assert res.headers["cache-control"] == "no-store"
        assert "traceback" not in res.text.lower()


@pytest.fixture()
def noop():
    return None
