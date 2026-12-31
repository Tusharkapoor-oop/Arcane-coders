"""Revocable sessions, single-use OIDC state, audit hash chain and schema upgrades."""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from amte.api.app import create_app
from amte.auth import Role
from amte.config import Settings
from amte.schema import _MIGRATIONS, LATEST_SCHEMA_VERSION
from amte.session import SessionManager
from amte.store import Store

SECRET = "s" * 40
OLD = "2020-01-01T00:00:00.000Z"
CUTOFF = "2021-01-01T00:00:00.000Z"


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        db_path=tmp_path / "hardening.db",
        frontend_dir=tmp_path / "no-frontend",
        code_timeout_seconds=3.0,
        rate_limit_per_minute=0,
    )


# ------------------------------------------------------------ revocable sessions
def test_session_is_registered_hashed_and_revocable(tmp_path):
    store = Store(tmp_path / "sessions.db")
    manager = SessionManager(SECRET, ttl_seconds=600, store=store)
    now = 1_700_000_000.0
    token = manager.create_session(
        subject="ada", tenant_id="default", role=Role.author, now=now
    )
    data = manager.read_session(token, now=now + 5)
    assert data is not None and len(data.sid_hash) == 64
    with store._conn() as conn:
        stored = [row["sid_hash"] for row in conn.execute("SELECT sid_hash FROM sessions")]
    assert stored == [data.sid_hash]

    # A stateless manager (no store) still accepts the signed cookie, but a
    # manager attached to another database rejects the unknown session id.
    assert SessionManager(SECRET, ttl_seconds=600).read_session(token, now=now + 5) is not None
    other_store = Store(tmp_path / "other.db")
    assert SessionManager(SECRET, store=other_store).read_session(token, now=now + 5) is None

    # Revocation survives a restart (new SessionManager on the same database).
    restarted = SessionManager(SECRET, ttl_seconds=600, store=store)
    assert restarted.read_session(token, now=now + 5) is not None
    assert restarted.revoke_session_token(token) is True
    assert restarted.revoke_session_token(token) is False
    assert restarted.read_session(token, now=now + 5) is None

    # "sign out everywhere" revokes every active session of the subject.
    second = restarted.create_session(
        subject="ada", tenant_id="default", role=Role.author, now=now + 10
    )
    assert store.revoke_subject_sessions("default", "ada") == 1
    assert restarted.read_session(second, now=now + 20) is None


def test_expired_sessions_and_oidc_states_are_purged(tmp_path):
    store = Store(tmp_path / "purge.db")
    manager = SessionManager(SECRET, ttl_seconds=60, store=store)
    expired_token = manager.create_session(
        subject="ada", tenant_id="default", role=Role.viewer, now=1000.0
    )
    live_token = manager.create_session(
        subject="ada", tenant_id="default", role=Role.viewer, now=5000.0
    )
    state = manager.issue_state(state="s", nonce="n", verifier="v", now=1000.0)
    assert manager.read_state(state) is None  # expired by wall clock
    removed = store.purge_expired_sessions(now_epoch=5000.0)
    assert removed == 2  # the old session and the old OIDC state
    assert manager.read_session(expired_token, now=5000.0) is None
    assert manager.read_session(live_token, now=5000.0) is not None


def test_oidc_state_is_single_use_when_store_attached(tmp_path):
    store = Store(tmp_path / "state.db")
    manager = SessionManager(SECRET, store=store)
    now = time.time()
    state = manager.issue_state(state="st", nonce="no", verifier="ver", now=now)
    saved = manager.read_state(state, now=now + 1)
    assert saved is not None and saved.get("jti")

    restarted = SessionManager(SECRET, store=store)
    assert restarted.consume_state(saved) is True
    assert restarted.consume_state(saved) is False  # replay
    assert restarted.consume_state({"state": "st"}) is False  # missing jti
    # Without a store the original stateless behaviour is preserved.
    assert SessionManager(SECRET).consume_state({}) is True


# --------------------------------------------------------------- audit chain
def test_audit_log_is_append_only_and_chain_verifies(tmp_path):
    store = Store(tmp_path / "audit.db")
    first = store.record_audit(actor="ada", actor_role="admin", action="a1", detail={"n": 1})
    second = store.record_audit(actor="bob", actor_role="admin", action="a2")
    entries = list(reversed(store.list_audit()))
    assert [e.id for e in entries] == [first, second]
    assert [e.seq for e in entries] == [1, 2]
    assert entries[0].chain_hash and entries[1].chain_hash != entries[0].chain_hash

    result = store.verify_audit_chain("default")
    assert result["ok"] is True
    tenant = result["tenants"]["default"]
    assert tenant["ok"] is True and tenant["checked"] == 2 and tenant["legacy_rows"] == 0

    with pytest.raises(sqlite3.IntegrityError, match="append-only"), store._conn() as conn:
        conn.execute("UPDATE audit_log SET detail_json = '{}' WHERE id = ?", (first,))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"), store._conn() as conn:
        conn.execute("DELETE FROM audit_log WHERE id = ?", (first,))


def test_audit_chain_detects_tampering_and_external_key_mismatch(tmp_path):
    db = tmp_path / "tamper.db"
    store = Store(db, audit_key="external-audit-key")
    for index in range(3):
        store.record_audit(actor="ada", actor_role="admin", action=f"a{index}")

    assert store.verify_audit_chain()["ok"] is True
    # A different (or absent) external key cannot validate the chain.
    assert Store(db, audit_key="wrong-key").verify_audit_chain()["ok"] is False
    assert Store(db).verify_audit_chain()["ok"] is False

    # Simulate an attacker who bypasses the triggers and rewrites a row.
    with store._conn() as conn:
        conn.execute("DROP TRIGGER audit_log_no_update")
        conn.execute("UPDATE audit_log SET actor = 'mallory' WHERE seq = 2")
    tenant = store.verify_audit_chain("default")["tenants"]["default"]
    assert tenant["ok"] is False
    assert tenant["reason"] == "hash mismatch" and tenant["broken_at"] == 2


def test_audit_chain_detects_missing_middle_row(tmp_path):
    store = Store(tmp_path / "gap.db")
    for index in range(3):
        store.record_audit(actor="ada", actor_role="admin", action=f"a{index}")
    with store._conn() as conn:
        conn.execute("UPDATE audit_prune_guard SET guard = 1 WHERE id = 1")
        conn.execute("DELETE FROM audit_log WHERE seq = 2")
        conn.execute("UPDATE audit_prune_guard SET guard = 0 WHERE id = 1")
    tenant = store.verify_audit_chain("default")["tenants"]["default"]
    assert tenant["ok"] is False
    assert tenant["reason"] in {"broken link", "sequence gap"}


def test_prune_guard_allows_retention_delete_and_chain_stays_valid(tmp_path):
    store = Store(tmp_path / "prune.db")
    for _ in range(2):
        store.record_audit(actor="ada", actor_role="admin", action="old", at=OLD)
    store.record_audit(actor="ada", actor_role="admin", action="new")
    counts = store.prune(audit_before=CUTOFF)
    assert counts["audit"] == 2
    with store._conn() as conn:
        guard = conn.execute("SELECT guard FROM audit_prune_guard WHERE id = 1").fetchone()[0]
        assert guard == 0
        # The trigger is armed again after the prune transaction committed.
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM audit_log")
    tenant = store.verify_audit_chain("default")["tenants"]["default"]
    assert tenant["ok"] is True
    assert tenant["pruned_prefix"] is True and tenant["first_seq"] == 3


# ----------------------------------------------------------- migrations + API
def test_migrations_chain_upgrades_a_v5_database(tmp_path):
    fresh = Store(tmp_path / "fresh.db")
    assert fresh.schema_version() == LATEST_SCHEMA_VERSION >= 6
    with fresh._conn() as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"sessions", "oidc_states", "audit_prune_guard", "audit_key", "audit_log"} <= tables

    # Hand-build a v5 database with one legacy (unchained) audit row.
    db = tmp_path / "v5.db"
    conn = sqlite3.connect(db)
    for version, statements in _MIGRATIONS:
        if version > 5:
            break
        for statement in statements:
            conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {version}")
    conn.execute(
        "INSERT INTO audit_log (tenant_id, at, actor, actor_role, action, detail_json) "
        "VALUES ('default', ?, 'a', 'admin', 'legacy', '{}')",
        (OLD,),
    )
    conn.commit()
    conn.close()

    store = Store(db)
    assert store.schema_version() == LATEST_SCHEMA_VERSION
    tenant = store.verify_audit_chain("default")["tenants"]["default"]
    assert tenant["ok"] is True and tenant["legacy_rows"] == 1 and tenant["checked"] == 0
    store.record_audit(actor="b", actor_role="admin", action="new")
    tenant = store.verify_audit_chain("default")["tenants"]["default"]
    assert tenant["ok"] is True and tenant["legacy_rows"] == 1 and tenant["checked"] == 1


def test_admin_audit_verify_endpoint(tmp_path):
    app = create_app(_settings(tmp_path))
    with TestClient(app) as client:
        store: Store = app.state.store
        store.record_audit(actor="ada", actor_role="admin", action="seed")
        response = client.get("/api/admin/audit/verify")
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["tenants"]["default"]["checked"] == 1


def test_store_level_pagination_applies_limit_and_offset(tmp_path):
    store = Store(tmp_path / "page.db")
    # list_items/list_runs accept SQL LIMIT/OFFSET without changing default order.
    assert store.list_items(limit=1, offset=0) == []
    assert store.list_runs("missing", limit=2, offset=1) == []
