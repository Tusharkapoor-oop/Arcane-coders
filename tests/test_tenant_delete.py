"""Tenant offboarding: atomic cascade delete, safety refusals, API, CLI and audit."""
from __future__ import annotations

import json
import time
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from amte.api.app import create_app
from amte.cli import main
from amte.config import Settings
from amte.schemas import AssessmentSpec, JobInfo
from amte.store import Store, utc_now

_TENANT_TABLES = (
    "items", "item_versions", "runs", "cases", "findings", "jobs",
    "api_keys", "sessions", "idempotency_keys", "audit_log",
)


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


def _settings(tmp_path: Path, **overrides) -> Settings:
    base = {
        "db_path": tmp_path / "offboard.db",
        "frontend_dir": tmp_path / "no-frontend",
        "code_timeout_seconds": 3.0,
        "rate_limit_per_minute": 0,
    }
    base.update(overrides)
    return Settings(**base)


def _seed_tenant(store: Store, tenant_id: str) -> str:
    """Populate every tenant-owned table for ``tenant_id``; return its API key."""
    scoped = store.with_tenant(tenant_id)
    item = scoped.create_item(AssessmentSpec.model_validate(_spec()))
    now = utc_now()
    with store._conn() as conn:
        conn.execute(
            "INSERT INTO runs (id, tenant_id, item_id, item_version, created_at, config_json, "
            "grader_json, baseline_json, baseline_warning, summary_json) "
            "VALUES (?, ?, ?, 1, ?, '{}', '{}', '{}', NULL, '{}')",
            (f"run_{tenant_id}", tenant_id, item.id, now),
        )
        conn.execute(
            "INSERT INTO cases (id, tenant_id, run_id, ord, signature, family, data_json) "
            "VALUES (?, ?, ?, 0, 'sig', 'score_tolerance', '{}')",
            (f"case_{tenant_id}", tenant_id, f"run_{tenant_id}"),
        )
        conn.execute(
            "INSERT INTO findings (id, tenant_id, run_id, case_id, item_id, signature, family, "
            "severity, title, data_json) VALUES (?, ?, ?, ?, ?, 'sig', 'score_tolerance', "
            "'high', 't', '{}')",
            (f"find_{tenant_id}", tenant_id, f"run_{tenant_id}", f"case_{tenant_id}", item.id),
        )
    store.save_job(
        JobInfo(
            job_id=f"job_{tenant_id}", status="succeeded", tenant_id=tenant_id,
            item_id=item.id, grader_profile="robust", created_at=now, finished_at=now,
        )
    )
    store.register_session(
        sid_hash=(tenant_id.encode().hex() * 32)[:64], tenant_id=tenant_id, subject="u",
        role="admin", issued_at=int(time.time()), expires_at=int(time.time()) + 600,
    )
    store.reserve_idempotency(
        tenant_id=tenant_id, key=f"idem-{tenant_id}", method="POST", path="/api/items",
        request_hash="h", now_epoch=time.time(), ttl_seconds=3600,
    )
    store.record_audit(tenant_id=tenant_id, actor="u", actor_role="admin", action="test.event")
    _, key = store.create_api_key(tenant_id, "ci", "admin")
    return key


def _counts(store: Store, tenant_id: str) -> dict[str, int]:
    with store._conn() as conn:
        return {
            table: int(
                conn.execute(
                    f"SELECT COUNT(*) AS n FROM {table} WHERE tenant_id = ?", (tenant_id,)
                ).fetchone()["n"]
            )
            for table in _TENANT_TABLES
        }


def test_delete_tenant_cascades_every_table_and_preserves_other_tenants(tmp_path):
    store = Store(tmp_path / "offboard.db")
    store.create_tenant("acme", "Acme")
    store.create_tenant("other", "Other")
    acme_key = _seed_tenant(store, "acme")
    _seed_tenant(store, "other")
    default_key = _seed_tenant(store, "default")
    assert all(n == 1 for n in _counts(store, "acme").values())

    counts = store.delete_tenant("acme")
    assert counts == {
        "findings": 1, "cases": 1, "runs": 1, "item_versions": 1, "items": 1,
        "jobs": 1, "api_keys": 1, "sessions": 1, "idempotency_keys": 1,
        "audit": 1, "tenants": 1,
    }
    assert all(n == 0 for n in _counts(store, "acme").values())
    assert store.get_tenant("acme") is None
    assert store.authenticate_api_key(acme_key) is None

    # Other tenants and their credentials are untouched; integrity holds.
    assert all(n == 1 for n in _counts(store, "default").values())
    assert all(n == 1 for n in _counts(store, "other").values())
    assert store.authenticate_api_key(default_key) is not None
    health = store.integrity_check()
    assert health["ok"] and health["foreign_key_violations"] == 0
    assert store.verify_audit_chain("default")["ok"] is True

    assert store.delete_tenant("acme") is None
    with pytest.raises(ValueError, match="default tenant"):
        store.delete_tenant("default")
    assert store.get_tenant("default") is not None


def test_delete_tenant_refuses_active_jobs_without_partial_deletion(tmp_path):
    store = Store(tmp_path / "busy.db")
    store.create_tenant("busy", "Busy")
    item = store.with_tenant("busy").create_item(AssessmentSpec.model_validate(_spec()))
    store.save_job(
        JobInfo(
            job_id="job_active", status="running", tenant_id="busy", item_id=item.id,
            grader_profile="robust", created_at=utc_now(),
        )
    )
    with pytest.raises(ValueError, match="active background jobs"):
        store.delete_tenant("busy")
    assert store.get_tenant("busy") is not None
    assert _counts(store, "busy")["items"] == 1
    assert _counts(store, "busy")["jobs"] == 1

    # Once the job is terminal the tenant can be offboarded.
    store.save_job(
        JobInfo(
            job_id="job_active", status="cancelled", tenant_id="busy", item_id=item.id,
            grader_profile="robust", created_at=utc_now(), finished_at=utc_now(),
        )
    )
    counts = store.delete_tenant("busy")
    assert counts is not None and counts["jobs"] == 1 and counts["items"] == 1


# ------------------------------------------------------------------- HTTP API
def _rsa_keypair():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk.update({"kid": "kid-1", "use": "sig", "alg": "RS256"})
    return private_key, {"keys": [jwk]}


def _token(private_key, claims: dict) -> str:
    defaults = {
        "iss": "https://idp.example", "aud": "amte-api", "sub": "user-1",
        "exp": int(time.time()) + 600, "roles": ["viewer"], "tenant": "default",
    }
    defaults.update(claims)
    return jwt.encode(defaults, private_key, algorithm="RS256", headers={"kid": "kid-1"})


def _client(tmp_path: Path, private_key, jwks: dict) -> TestClient:
    settings = _settings(
        tmp_path,
        environment="development",
        oidc_issuer="https://idp.example",
        oidc_audience="amte-api",
        oidc_jwks_json=json.dumps(jwks),
    )
    return TestClient(create_app(settings))


def test_admin_delete_tenant_api_audit_and_guards(tmp_path):
    key, jwks = _rsa_keypair()
    plat = {"Authorization": "Bearer " + _token(key, {"roles": ["platform_admin"], "tenant": ""})}
    with _client(tmp_path, key, jwks) as client:
        assert client.post(
            "/api/admin/tenants", json={"id": "acme", "name": "Acme"}, headers=plat
        ).status_code == 201
        acme_admin = {"Authorization": "Bearer " + _token(key, {"roles": ["admin"], "tenant": "acme"})}
        created = client.post(
            "/api/items", json={"id": "acme-item", "spec": _spec()}, headers=acme_admin
        )
        assert created.status_code == 201
        key_body = client.post(
            "/api/admin/api-keys", json={"name": "ci", "role": "author"}, headers=acme_admin
        ).json()
        acme_key = {"X-API-Key": key_body["key"]}
        assert client.get("/api/items", headers=acme_key).status_code == 200

        assert client.delete("/api/admin/tenants/acme", headers=acme_admin).status_code == 403
        assert client.delete("/api/admin/tenants/default", headers=plat).status_code == 409
        assert client.delete("/api/admin/tenants/missing", headers=plat).status_code == 404

        # An active background job blocks offboarding with 409 until it finishes.
        store = Store(tmp_path / "offboard.db")
        store.save_job(
            JobInfo(
                job_id="job_busy", status="queued", tenant_id="acme", item_id="acme-item",
                grader_profile="robust", created_at=utc_now(),
            )
        )
        busy = client.delete("/api/admin/tenants/acme", headers=plat)
        assert busy.status_code == 409 and "active background jobs" in busy.json()["detail"]
        store.save_job(
            JobInfo(
                job_id="job_busy", status="succeeded", tenant_id="acme", item_id="acme-item",
                grader_profile="robust", created_at=utc_now(), finished_at=utc_now(),
            )
        )

        deleted = client.delete("/api/admin/tenants/acme", headers=plat)
        assert deleted.status_code == 200
        body = deleted.json()
        assert body["deleted"] is True and body["id"] == "acme"
        assert body["counts"]["items"] == 1 and body["counts"]["api_keys"] == 1
        assert body["counts"]["tenants"] == 1 and body["counts"]["jobs"] == 1

        assert client.get("/api/items", headers=acme_key).status_code == 401
        assert client.get("/api/items", headers=acme_admin).status_code == 403
        assert [t["id"] for t in client.get("/api/admin/tenants", headers=plat).json()] == ["default"]
        entries = client.get("/api/admin/audit", headers=plat).json()
        assert entries[0]["action"] == "tenant.delete"
        assert entries[0]["resource_id"] == "acme"
        assert entries[0]["detail"]["counts"]["items"] == 1
        assert client.get("/api/admin/audit/verify", headers=plat).json()["ok"] is True
        assert client.delete("/api/admin/tenants/acme", headers=plat).status_code == 404


# ------------------------------------------------------------------------ CLI
def test_cli_tenant_delete_requires_confirmation(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AMTE_DB_PATH", str(tmp_path / "cli.db"))
    assert main(["tenant-create", "acme", "--name", "Acme"]) == 0
    assert main(["key-create", "acme", "--name", "ci"]) == 0
    capsys.readouterr()

    assert main(["tenant-delete", "acme"]) == 2
    assert "--yes" in capsys.readouterr().err
    assert main(["tenant-delete", "default", "--yes"]) == 2
    assert "default tenant" in capsys.readouterr().err

    assert main(["tenant-delete", "acme", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "deleted tenant acme" in out and "api_keys=1" in out and "tenants=1" in out
    store = Store(tmp_path / "cli.db")
    assert store.get_tenant("acme") is None
    entries = store.list_audit(tenant_id="default")
    assert entries[0].action == "tenant.delete" and entries[0].resource_id == "acme"
    assert main(["tenant-delete", "acme", "--yes"]) == 1
