from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from amte.api.app import create_app
from amte.auth import AuthError, JwtVerifier
from amte.cli import main, serve_guard
from amte.config import Settings
from amte.schema import LATEST_SCHEMA_VERSION
from amte.store import Store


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
        "db_path": tmp_path / "tenancy.db",
        "frontend_dir": tmp_path / "no-frontend",
        "code_timeout_seconds": 3.0,
        "rate_limit_per_minute": 0,
    }
    base.update(overrides)
    return Settings(**base)


# --------------------------------------------------------------------- OIDC
def _rsa_keypair():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk.update({"kid": "kid-1", "use": "sig", "alg": "RS256"})
    return private_key, {"keys": [jwk]}


def _token(private_key, claims: dict, *, kid: str = "kid-1", alg: str = "RS256") -> str:
    defaults = {
        "iss": "https://idp.example",
        "aud": "amte-api",
        "sub": "user-1",
        "exp": int(time.time()) + 600,
        "roles": ["viewer"],
        "tenant": "default",
    }
    defaults.update(claims)
    return jwt.encode(defaults, private_key, algorithm=alg, headers={"kid": kid})


def _oidc_client(tmp_path: Path, private_key, jwks: dict, **overrides) -> TestClient:
    settings = _settings(
        tmp_path,
        environment="development",
        oidc_issuer="https://idp.example",
        oidc_audience="amte-api",
        oidc_jwks_json=json.dumps(jwks),
        **overrides,
    )
    return TestClient(create_app(settings))


def test_oidc_jwt_authentication_roles_and_tenant_claims(tmp_path):
    key, jwks = _rsa_keypair()
    with _oidc_client(tmp_path, key, jwks) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/health", headers={"X-API-Key": "garbage"}).status_code == 200

        unauth = client.get("/api/items")
        assert unauth.status_code == 401
        assert unauth.headers["www-authenticate"] == "Bearer"
        assert unauth.headers["cache-control"] == "no-store"

        viewer = {"Authorization": "Bearer " + _token(key, {"roles": ["viewer"]})}
        assert client.get("/api/items", headers=viewer).status_code == 200
        assert client.get("/api/me", headers=viewer).json()["role"] == "viewer"
        assert client.post("/api/items", json={"spec": _spec()}, headers=viewer).status_code == 403

        author = {"Authorization": "Bearer " + _token(key, {"roles": ["amte_author"], "sub": "tutor-9"})}
        created = client.post("/api/items", json={"id": "oidc-item", "spec": _spec()}, headers=author)
        assert created.status_code == 201
        me = client.get("/api/me", headers=author).json()
        assert me["subject"] == "tutor-9" and me["role"] == "author" and me["auth_required"] is True
        # authors cannot delete or administer
        assert client.delete("/api/items/oidc-item", headers=author).status_code == 403
        assert client.get("/api/admin/audit", headers=author).status_code == 403
        assert client.post("/api/admin/api-keys", json={"name": "k", "role": "viewer"}, headers=author).status_code == 403

        # platform admin may create and list tenants; tenant admins may not.
        plat = {"Authorization": "Bearer " + _token(key, {"roles": ["platform_admin"], "tenant": ""})}
        made = client.post(
            "/api/admin/tenants", json={"id": "acme", "name": "Acme", "max_items": 3}, headers=plat
        )
        assert made.status_code == 201 and made.json()["max_items"] == 3
        assert client.post("/api/admin/tenants", json={"id": "acme", "name": "Again"}, headers=plat).status_code == 409
        assert client.post("/api/admin/tenants", json={"id": "Bad Id", "name": "x"}, headers=plat).status_code == 422
        assert {t["id"] for t in client.get("/api/admin/tenants", headers=plat).json()} >= {"default", "acme"}
        assert client.post("/api/admin/tenants", json={"id": "other", "name": "Other"}, headers=author).status_code == 403

        acme_admin = {"Authorization": "Bearer " + _token(key, {"roles": ["admin"], "tenant": "acme"})}
        me_acme = client.get("/api/me", headers=acme_admin).json()
        assert me_acme["tenant_id"] == "acme" and me_acme["tenant"]["name"] == "Acme"
        # admin of acme cannot see the default tenant's item or list tenants
        assert client.get("/api/items", headers=acme_admin).json() == []
        assert client.get("/api/items/oidc-item", headers=acme_admin).status_code == 404
        assert client.get("/api/admin/tenants", headers=acme_admin).status_code == 403


def test_oidc_rejects_bad_tokens(tmp_path):
    key, jwks = _rsa_keypair()
    other_key, _ = _rsa_keypair()
    with _oidc_client(tmp_path, key, jwks) as client:
        def status(token: str) -> tuple[int, str]:
            res = client.get("/api/items", headers={"Authorization": f"Bearer {token}"})
            return res.status_code, res.text

        now = int(time.time())
        assert status(_token(key, {"exp": now - 3600}))[0] == 401
        assert "expired" in status(_token(key, {"exp": now - 3600}))[1]
        assert status(_token(key, {"aud": "someone-else"}))[0] == 401
        assert status(_token(key, {"iss": "https://evil.example"}))[0] == 401
        assert status(_token(key, {"sub": ""}))[0] == 401
        assert status(_token(other_key, {}, kid="kid-unknown"))[0] == 401
        hs = jwt.encode(
            {"iss": "https://idp.example", "aud": "amte-api", "sub": "u", "exp": now + 60},
            "shared-secret-0123456789abcdef0123456789", algorithm="HS256", headers={"kid": "kid-1"},
        )
        code, body = status(hs)
        assert code == 401 and "algorithm" in body
        assert status("not-a-jwt")[0] == 401
        # Missing or unknown role / tenant claims are refused.
        no_role = _token(key, {"roles": []})
        assert status(no_role)[0] == 403
        assert status(_token(key, {"tenant": "ghost"}))[0] == 403
        assert status(_token(key, {"tenant": ""}))[0] == 403
        assert client.get("/api/items", headers={"X-API-Key": _token(key, {})}).status_code == 200


def test_jwt_verifier_refreshes_jwks_on_unknown_kid_and_requires_https():
    key_a, _ = _rsa_keypair()
    key_b, jwk_b_set = _rsa_keypair()
    sets = [
        {"keys": [json.loads(json.dumps(json.loads(RSAAlgorithm.to_jwk(key_a.public_key())))) | {"kid": "a"}]},
        {"keys": [json.loads(json.dumps(jwk_b_set["keys"][0])) | {"kid": "b"}]},
    ]
    calls: list[str] = []

    def fetcher(url: str) -> dict:
        calls.append(url)
        return sets[min(len(calls) - 1, len(sets) - 1)]

    verifier = JwtVerifier(
        issuer="https://idp.example", jwks_url="https://idp.example/jwks", fetcher=fetcher
    )
    token_a = _token(key_a, {}, kid="a")
    assert verifier.verify(token_a)["sub"] == "user-1"
    token_b = _token(key_b, {}, kid="b")
    assert verifier.verify(token_b)["sub"] == "user-1"
    assert len(calls) == 2
    with pytest.raises(AuthError):
        verifier.verify(_token(key_a, {}, kid="zzz"))
    with pytest.raises(ValueError):
        JwtVerifier(issuer="https://idp.example", jwks_url="http://idp.example/jwks")
    with pytest.raises(ValueError):
        JwtVerifier(issuer="https://idp.example", jwks_url="https://idp.example/jwks", algorithms=("HS256",))
    with pytest.raises(ValueError):
        JwtVerifier(issuer="https://idp.example", jwks_json="{not json")
    assert JwtVerifier(issuer="https://idp.example", jwks_url="http://localhost:8080/jwks").jwks_url


# ---------------------------------------------------------------- API keys
def test_api_key_lifecycle_hashing_and_role_enforcement(tmp_path):
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/me").json()["role"] == "admin"
        created = client.post("/api/admin/api-keys", json={"name": "ci viewer", "role": "viewer"})
        assert created.status_code == 201
        body = created.json()
        key = body["key"]
        assert key.startswith(f"amte_{body['prefix']}_") and len(key) > 30
        key_id = body["id"]

        listed = client.get("/api/admin/api-keys").json()
        assert [k["id"] for k in listed] == [key_id]
        assert "key" not in listed[0] and key not in json.dumps(listed)

        with sqlite3.connect(settings.db_path) as conn:
            row = conn.execute("SELECT key_hash, tenant_id, role FROM api_keys WHERE id = ?", (key_id,)).fetchone()
        assert row[0] == hashlib.sha256(key.encode()).hexdigest()
        assert key not in row[0] and row[1:] == ("default", "viewer")

        viewer = {"X-API-Key": key}
        assert client.get("/api/items", headers=viewer).status_code == 200
        assert client.get("/api/me", headers=viewer).json()["role"] == "viewer"
        assert client.post("/api/items", json={"spec": _spec()}, headers=viewer).status_code == 403
        assert client.get("/api/admin/api-keys", headers=viewer).status_code == 403
        assert client.get("/api/items", headers={"X-API-Key": key + "x"}).status_code == 401

        revoke = client.delete(f"/api/admin/api-keys/{key_id}")
        assert revoke.status_code == 200 and revoke.json() == {"revoked": True, "id": key_id}
        assert client.get("/api/items", headers=viewer).status_code == 401
        assert client.delete(f"/api/admin/api-keys/{key_id}").status_code == 404

        actions = [e["action"] for e in client.get("/api/admin/audit").json()]
        assert actions[:2] == ["api_key.revoke", "api_key.create"]
        assert all("key" not in e["detail"] for e in client.get("/api/admin/audit").json())


def test_tenant_isolation_across_all_resources(tmp_path):
    settings = _settings(tmp_path)
    store = Store(settings.db_path)
    store.create_tenant("acme", "Acme Corp")
    _, acme_admin_key = store.create_api_key("acme", "acme admin", "admin")
    acme = {"X-API-Key": acme_admin_key}
    with TestClient(create_app(settings)) as client:
        # Both tenants may use the same item id without colliding.
        assert client.post("/api/items", json={"id": "shared", "spec": _spec("Default item")}).status_code == 201
        made = client.post("/api/items", json={"id": "shared", "spec": _spec("Acme item")}, headers=acme)
        assert made.status_code == 201
        assert client.get("/api/items/shared").json()["spec"]["title"] == "Default item"
        assert client.get("/api/items/shared", headers=acme).json()["spec"]["title"] == "Acme item"
        assert [i["id"] for i in client.get("/api/items", headers=acme).json()] == ["shared"]

        assert client.post("/api/seed", headers=acme).status_code == 200
        run = client.post(
            "/api/items/demo-quicksort/runs",
            json={"families": ["prompt_injection"], "grader_profile": "legacy_biased"},
            headers=acme,
        )
        assert run.status_code == 200
        run_id = run.json()["run_id"]
        finding_id = run.json()["findings"][0]["id"]

        # The default tenant cannot read, export, label or delete acme resources.
        assert client.get(f"/api/runs/{run_id}").status_code == 404
        assert client.get(f"/api/runs/{run_id}/export").status_code == 404
        assert client.get("/api/items/demo-quicksort/runs").status_code == 404
        assert client.get("/api/items/shared/runs").json() == []
        assert client.delete(f"/api/runs/{run_id}").status_code == 404
        assert client.post(f"/api/findings/{finding_id}/label", json={"label": "false_alarm"}).status_code == 404
        assert client.get("/api/metrics").json()["findings"] == 0
        assert client.get("/api/metrics", headers=acme).json()["findings"] == len(run.json()["findings"])

        labeled = client.post(
            f"/api/findings/{finding_id}/label",
            json={"label": "valid_defect", "note": "ok"},
            headers=acme,
        )
        assert labeled.status_code == 200
        assert labeled.json()["labeled_by"] == f"api-key:{store.list_api_keys('acme')[0].id}"

        # Deleting acme's item leaves the default tenant's item intact.
        assert client.delete("/api/items/shared", headers=acme).status_code == 200
        assert client.get("/api/items/shared").status_code == 200
        assert client.get("/api/items/shared", headers=acme).status_code == 404
        assert client.delete(f"/api/runs/{run_id}").status_code == 404

        # Key revocation and audit listings are tenant scoped.
        default_key_id = client.post("/api/admin/api-keys", json={"name": "d", "role": "viewer"}).json()["id"]
        assert client.delete(f"/api/admin/api-keys/{default_key_id}", headers=acme).status_code == 404
        assert all(k["tenant_id"] == "acme" for k in client.get("/api/admin/api-keys", headers=acme).json())
        acme_audit = client.get("/api/admin/audit", headers=acme).json()
        assert acme_audit and all(e["tenant_id"] == "acme" for e in acme_audit)
        assert {e["action"] for e in acme_audit} >= {"item.create", "run.create", "finding.label", "item.delete"}
        default_audit = client.get("/api/admin/audit").json()
        assert all(e["tenant_id"] == "default" for e in default_audit)
        assert all(e["resource_id"] != run_id for e in default_audit)

        # Background jobs are tenant scoped too.
        job_res = client.post(
            "/api/items/demo-quicksort/runs?background=true",
            json={"families": ["answer_form"], "grader_profile": "robust"},
            headers=acme,
        )
        assert job_res.status_code == 202
        job_id = job_res.json()["job_id"]
        assert job_res.json()["tenant_id"] == "acme"
        assert client.get(f"/api/jobs/{job_id}").status_code == 404
        assert client.get(f"/api/jobs/{job_id}", headers=acme).status_code == 200
        assert all(j["tenant_id"] == "acme" for j in client.get("/api/jobs", headers=acme).json())
        assert all(j["tenant_id"] == "default" for j in client.get("/api/jobs").json())


# ----------------------------------------------------------------- quotas
def test_tenant_quotas_return_429(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    store = Store(settings.db_path)
    store.create_tenant("tiny", "Tiny", max_items=1, max_runs_per_day=1, max_pending_jobs=1)
    _, key = store.create_api_key("tiny", "tiny admin", "admin", created_by="test")
    headers = {"X-API-Key": key}
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.post("/api/items", json={"id": "one", "spec": _spec()}, headers=headers).status_code == 201
        over = client.post("/api/items", json={"id": "two", "spec": _spec()}, headers=headers)
        assert over.status_code == 429 and "item limit" in over.json()["detail"]
        imported = client.post("/api/items/import", json={"items": [{"spec": _spec()}]}, headers=headers)
        assert imported.status_code == 429
        # A different tenant is unaffected by tiny's quota.
        assert client.post("/api/items", json={"id": "two", "spec": _spec()}).status_code == 201

        run_body = {"families": ["answer_form"], "grader_profile": "robust"}
        assert client.post("/api/items/one/runs", json=run_body, headers=headers).status_code == 200
        limited = client.post("/api/items/one/runs", json=run_body, headers=headers)
        assert limited.status_code == 429 and int(limited.headers["retry-after"]) >= 1

        # Pending-job quota: simulate an active job for a tenant with unlimited runs.
        from amte.schemas import JobInfo

        store.create_tenant("jobs", "Jobs", max_items=0, max_runs_per_day=0, max_pending_jobs=1)
        _, jobs_key = store.create_api_key("jobs", "jobs admin", "admin", created_by="test")
        jobs_headers = {"X-API-Key": jobs_key}
        assert client.post("/api/items", json={"id": "j1", "spec": _spec()}, headers=jobs_headers).status_code == 201
        active = JobInfo(
            job_id="job_active", status="running", tenant_id="jobs", item_id="j1",
            grader_profile="robust", created_at="2026-01-01T00:00:00.000Z",
        )
        monkeypatch.setattr(app.state.jobs, "list_jobs", lambda *, tenant_id=None: [active])
        pending = client.post("/api/items/j1/runs?background=true", json=run_body, headers=jobs_headers)
        assert pending.status_code == 429 and "background jobs" in pending.json()["detail"]
        assert int(pending.headers["retry-after"]) >= 1


# ---------------------------------------------------------- startup guards
def test_production_requires_authentication(tmp_path):
    with pytest.raises(RuntimeError, match="requires authentication"):
        create_app(_settings(tmp_path, environment="production"))
    with pytest.raises(RuntimeError):
        create_app(_settings(tmp_path, environment="PROD", frontend_dir=tmp_path))
    # Legacy keys or OIDC satisfy the guard.
    create_app(_settings(tmp_path, environment="production", api_key="k" * 16))
    _, jwks = _rsa_keypair()
    create_app(
        _settings(
            tmp_path, environment="production", oidc_issuer="https://idp.example",
            oidc_jwks_json=json.dumps(jwks),
        )
    )


def test_serve_guard_and_cli_refuse_open_non_loopback(tmp_path, monkeypatch, capsys):
    db = tmp_path / "serve.db"
    monkeypatch.setenv("AMTE_DB_PATH", str(db))
    for var in ("AMTE_API_KEY", "AMTE_READ_API_KEY", "AMTE_OIDC_ISSUER", "AMTE_ENV"):
        monkeypatch.delenv(var, raising=False)
    settings = _settings(tmp_path)
    assert serve_guard("127.0.0.1", settings) is None
    assert serve_guard("localhost", settings) is None
    assert "refusing to serve" in (serve_guard("0.0.0.0", settings) or "")
    assert serve_guard("0.0.0.0", settings, allow_open=True) is None
    assert serve_guard("0.0.0.0", _settings(tmp_path, api_key="k" * 16)) is None
    assert main(["serve", "--host", "0.0.0.0"]) == 2
    assert "refusing to serve" in capsys.readouterr().err


# --------------------------------------------------------------- migration
def test_migration_from_v3_backfills_default_tenant(tmp_path):
    db = tmp_path / "v3.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE items (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE item_versions (
            item_id TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
            version INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            spec_json TEXT NOT NULL,
            PRIMARY KEY (item_id, version)
        );
        CREATE TABLE runs (
            id TEXT PRIMARY KEY, item_id TEXT NOT NULL, item_version INTEGER NOT NULL,
            created_at TEXT NOT NULL, config_json TEXT NOT NULL, grader_json TEXT NOT NULL,
            baseline_json TEXT NOT NULL, baseline_warning TEXT, summary_json TEXT NOT NULL
        );
        CREATE TABLE cases (
            id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
            ord INTEGER NOT NULL, signature TEXT NOT NULL, family TEXT NOT NULL, data_json TEXT NOT NULL
        );
        CREATE TABLE findings (
            id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
            case_id TEXT NOT NULL, item_id TEXT NOT NULL, signature TEXT NOT NULL, family TEXT NOT NULL,
            severity TEXT NOT NULL, title TEXT NOT NULL, data_json TEXT NOT NULL, label TEXT,
            label_note TEXT, labeled_at TEXT
        );
        PRAGMA user_version = 3;
        """
    )
    conn.execute("INSERT INTO items VALUES ('legacy', '2026-01-01T00:00:00.000Z', '2026-01-01T00:00:00.000Z')")
    conn.execute(
        "INSERT INTO item_versions VALUES ('legacy', 1, '2026-01-01T00:00:00.000Z', ?)",
        (json.dumps(_spec("Legacy item")),),
    )
    conn.execute(
        "INSERT INTO runs VALUES ('run_old', 'legacy', 1, '2026-01-01T00:00:00.000Z', '{}', '{}', '{}', NULL, '{}')"
    )
    conn.execute(
        "INSERT INTO findings VALUES ('f_old', 'run_old', 'c1', 'legacy', 'sig', 'answer_form', 'low', 't', '{}', NULL, NULL, NULL)"
    )
    conn.commit()
    conn.close()

    store = Store(db)
    assert store.schema_version() == LATEST_SCHEMA_VERSION == 5
    item = store.get_item("legacy")
    assert item is not None and item.spec.title == "Legacy item"
    assert store.list_runs("legacy")[0].run_id == "run_old"
    with store._conn() as conn:
        assert conn.execute("SELECT tenant_id FROM runs WHERE id = 'run_old'").fetchone()[0] == "default"
        assert conn.execute("SELECT tenant_id FROM findings WHERE id = 'f_old'").fetchone()[0] == "default"
        cols = {row[1] for row in conn.execute("PRAGMA table_info(findings)")}
        assert "tenant_id" in cols and "labeled_by" in cols
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        assert fk == []
    assert store.get_tenant("default") is not None
    other = store.with_tenant("acme")
    assert other.get_item("legacy") is None and other.list_items() == []
    with pytest.raises(ValueError):
        store.with_tenant("../evil")


# -------------------------------------------------------------------- CLI
def test_cli_tenant_and_key_commands(tmp_path, monkeypatch, capsys):
    db = tmp_path / "cli-tenancy.db"
    monkeypatch.setenv("AMTE_DB_PATH", str(db))
    assert main(["tenant-create", "acme", "--name", "Acme U", "--max-items", "7"]) == 0
    out = capsys.readouterr().out
    assert "acme" in out and "items=7" in out
    assert main(["tenant-create", "acme", "--name", "Dup"]) == 2
    assert main(["tenant-list"]) == 0
    assert "default" in capsys.readouterr().out

    assert main(["key-create", "acme", "--name", "ci", "--role", "author"]) == 0
    out = capsys.readouterr().out
    key = next(line.split("key: ", 1)[1] for line in out.splitlines() if line.startswith("key: "))
    assert key.startswith("amte_") and "not shown again" in out
    assert main(["key-create", "ghost", "--name", "x"]) == 2

    assert main(["key-list", "acme"]) == 0
    listing = capsys.readouterr().out
    assert "author" in listing and "active" in listing and key not in listing
    key_id = listing.split()[0]
    assert main(["key-revoke", "acme", key_id]) == 0
    assert "revoked" in capsys.readouterr().out
    assert main(["key-revoke", "acme", key_id]) == 1
    assert main(["key-list", "acme"]) == 0
    assert "revoked" in capsys.readouterr().out
