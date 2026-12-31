"""API-key expiry, rotation lineage and the v7 -> v8 schema migration."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from amte.api.app import create_app
from amte.cli import main
from amte.config import Settings
from amte.schema import _MIGRATIONS, LATEST_SCHEMA_VERSION
from amte.store import Store

OLD = "2020-01-01T00:00:00.000Z"


def _settings(tmp_path: Path, **overrides) -> Settings:
    base = {
        "db_path": tmp_path / "keys.db",
        "frontend_dir": tmp_path / "no-frontend",
        "code_timeout_seconds": 3.0,
        "rate_limit_per_minute": 0,
    }
    base.update(overrides)
    return Settings(**base)


# ------------------------------------------------------------- store behaviour
def test_api_key_expiry_is_stored_enforced_and_not_counted_when_expired(tmp_path):
    store = Store(tmp_path / "keys.db")
    info, key = store.create_api_key("default", "temporary", "author", expires_in_days=7)
    assert info.expires_at is not None and info.expires_at > "2026"
    assert info.rotated_from is None
    assert store.authenticate_api_key(key) is not None
    for bad_days in (0, 4000):
        with pytest.raises(ValueError, match="expiry"):
            store.create_api_key("default", "bad", "author", expires_in_days=bad_days)

    # Expired keys stop authenticating and free their slot in the active-key quota.
    with store._conn() as conn:
        conn.execute("UPDATE api_keys SET expires_at = ? WHERE id = ?", (OLD, info.id))
    assert store.authenticate_api_key(key) is None
    assert store.list_api_keys()[0].expires_at == OLD
    for index in range(100):
        store.create_api_key("default", f"active-{index}", "viewer", expires_in_days=1)
    with pytest.raises(ValueError, match="too many active"):
        store.create_api_key("default", "overflow", "viewer")


def test_rotate_replaces_secret_atomically_and_preserves_lineage(tmp_path):
    store = Store(tmp_path / "rotate.db")
    store.create_tenant("acme", "Acme")
    original, old_key = store.create_api_key(
        "default", "ci", "admin", expires_in_days=30, created_by="tester"
    )
    rotated = store.rotate_api_key(original.id)
    assert rotated is not None
    new_info, new_key = rotated
    assert new_info.id != original.id and new_info.rotated_from == original.id
    assert new_info.role == "admin" and new_info.name == "ci"
    assert new_info.expires_at == original.expires_at and new_key != old_key
    assert store.authenticate_api_key(old_key) is None
    auth = store.authenticate_api_key(new_key)
    assert auth is not None and auth.tenant_id == "default" and auth.role == "admin"

    # Revoked keys cannot rotate again; unknown and other-tenant ids return None.
    with pytest.raises(ValueError, match="revoked"):
        store.rotate_api_key(original.id)
    assert store.rotate_api_key("key_missing") is None
    other, _ = store.create_api_key("acme", "other", "viewer")
    assert store.rotate_api_key(other.id) is None

    # An explicit expiry overrides the inherited one; rotating an expired key
    # without an override drops the stale expiry.
    override = store.rotate_api_key(new_info.id, expires_in_days=1)
    assert override is not None
    assert override[0].rotated_from == new_info.id
    assert override[0].expires_at is not None and override[0].expires_at < original.expires_at
    with store._conn() as conn:
        conn.execute("UPDATE api_keys SET expires_at = ? WHERE id = ?", (OLD, override[0].id))
    renewed = store.rotate_api_key(override[0].id)
    assert renewed is not None and renewed[0].expires_at is None
    assert store.authenticate_api_key(renewed[1]) is not None


# ------------------------------------------------------------------- HTTP API
def test_admin_rotation_api_and_audit(tmp_path):
    with TestClient(create_app(_settings(tmp_path))) as client:
        created = client.post(
            "/api/admin/api-keys",
            json={"name": "ci", "role": "author", "expires_in_days": 30},
        )
        assert created.status_code == 201
        body = created.json()
        assert body["expires_at"] and body["rotated_from"] is None
        old = {"X-API-Key": body["key"]}
        assert client.get("/api/me", headers=old).status_code == 200

        bad = client.post("/api/admin/api-keys", json={"name": "bad", "expires_in_days": 0})
        assert bad.status_code == 422

        rotated = client.post(
            f"/api/admin/api-keys/{body['id']}/rotate", json={"expires_in_days": 1}
        )
        assert rotated.status_code == 201
        new = rotated.json()
        assert new["id"] != body["id"] and new["rotated_from"] == body["id"]
        assert new["key"] != body["key"] and new["expires_at"] != body["expires_at"]
        assert client.get("/api/me", headers=old).status_code == 401
        assert client.get("/api/me", headers={"X-API-Key": new["key"]}).status_code == 200

        # Rotating with no body inherits the previous key's expiry.
        again = client.post(f"/api/admin/api-keys/{new['id']}/rotate")
        assert again.status_code == 201
        assert again.json()["expires_at"] == new["expires_at"]

        assert client.post(f"/api/admin/api-keys/{body['id']}/rotate").status_code == 409
        assert client.post("/api/admin/api-keys/key_missing/rotate").status_code == 404

        entries = client.get("/api/admin/audit").json()
        actions = [entry["action"] for entry in entries]
        assert actions[0] == "api_key.rotate" and "api_key.create" in actions
        assert all("key" not in entry["detail"] for entry in entries)
        assert entries[0]["detail"]["rotated_from"] == new["id"]


def test_rotation_is_tenant_scoped(tmp_path):
    settings = _settings(tmp_path)
    store = Store(settings.db_path)
    store.create_tenant("acme", "Acme Corp")
    _, acme_key = store.create_api_key("acme", "acme admin", "admin")
    with TestClient(create_app(settings)) as client:
        default_id = client.post(
            "/api/admin/api-keys", json={"name": "d", "role": "viewer"}
        ).json()["id"]
        acme = {"X-API-Key": acme_key}
        assert client.post(f"/api/admin/api-keys/{default_id}/rotate", headers=acme).status_code == 404
        mine = client.post("/api/admin/api-keys", json={"name": "a", "role": "viewer"}, headers=acme)
        rotated = client.post(f"/api/admin/api-keys/{mine.json()['id']}/rotate", headers=acme)
        assert rotated.status_code == 201 and rotated.json()["tenant_id"] == "acme"


# ------------------------------------------------------------------------ CLI
def test_cli_key_create_rotate_and_list(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AMTE_DB_PATH", str(tmp_path / "cli.db"))
    assert main(["tenant-create", "acme", "--name", "Acme"]) == 0
    assert main([
        "key-create", "acme", "--name", "ci", "--role", "admin", "--expires-in-days", "30",
    ]) == 0
    out = capsys.readouterr().out
    assert "expires:" in out
    old_key = next(line for line in out.splitlines() if line.startswith("key: ")).split(": ", 1)[1]
    store = Store(tmp_path / "cli.db")
    key_id = store.list_api_keys("acme")[0].id

    assert main(["key-rotate", "acme", key_id]) == 0
    out = capsys.readouterr().out
    new_key = next(line for line in out.splitlines() if line.startswith("key: ")).split(": ", 1)[1]
    assert new_key != old_key
    assert store.authenticate_api_key(old_key) is None
    assert store.authenticate_api_key(new_key) is not None

    assert main(["key-list", "acme"]) == 0
    assert "expires=" in capsys.readouterr().out
    assert main(["key-rotate", "acme", "key_missing"]) == 1
    assert main(["key-rotate", "acme", key_id]) == 2  # revoked keys cannot rotate


# ------------------------------------------------------------------ migration
def test_migrations_chain_upgrades_a_v7_database(tmp_path):
    db = tmp_path / "v7.db"
    conn = sqlite3.connect(db)
    for version, statements in _MIGRATIONS:
        if version > 7:
            break
        for statement in statements:
            conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {version}")
    conn.execute(
        "INSERT INTO api_keys (id, tenant_id, name, prefix, key_hash, role, created_at) "
        "VALUES ('key_legacy', 'default', 'legacy', 'abcd1234', ?, 'viewer', ?)",
        ("a" * 64, OLD),
    )
    conn.commit()
    conn.close()

    store = Store(db)
    assert store.schema_version() == LATEST_SCHEMA_VERSION >= 8
    keys = store.list_api_keys("default")
    assert [key.id for key in keys] == ["key_legacy"]
    assert keys[0].expires_at is None and keys[0].rotated_from is None
    assert keys[0].role == "viewer" and keys[0].revoked_at is None
    with store._conn() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(api_keys)")}
        indexes = {row["name"] for row in conn.execute("PRAGMA index_list(api_keys)")}
    assert {"expires_at", "rotated_from"} <= columns
    assert "idx_api_keys_expires" in indexes
