"""Tenant and audit-log persistence (mixin for :class:`amte.store.Store`).

API-key hashing, expiry and rotation live in :mod:`amte.store_apikeys`.
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any

from amte.admin_schemas import AuditEntry, TenantInfo
from amte.audit_chain import GENESIS, compute_chain_hash, verify_chain
from amte.dbutil import clean_text, dumps, utc_now
from amte.schema import (
    DEFAULT_MAX_ITEMS,
    DEFAULT_MAX_PENDING_JOBS,
    DEFAULT_MAX_RUNS_PER_DAY,
    DEFAULT_TENANT,
    TENANT_ID_RE,
)

# Tenant offboarding deletes every tenant-owned row in FK-safe order. Literal,
# parameterised SQL keeps bandit/static analysis able to verify the statements.
_TENANT_DELETE_SQL: tuple[tuple[str, str], ...] = (
    ("findings", "DELETE FROM findings WHERE tenant_id = ?"),
    ("cases", "DELETE FROM cases WHERE tenant_id = ?"),
    ("runs", "DELETE FROM runs WHERE tenant_id = ?"),
    ("item_versions", "DELETE FROM item_versions WHERE tenant_id = ?"),
    ("items", "DELETE FROM items WHERE tenant_id = ?"),
    ("jobs", "DELETE FROM jobs WHERE tenant_id = ?"),
    ("api_keys", "DELETE FROM api_keys WHERE tenant_id = ?"),
    ("sessions", "DELETE FROM sessions WHERE tenant_id = ?"),
    ("idempotency_keys", "DELETE FROM idempotency_keys WHERE tenant_id = ?"),
)


class TenancyMixin:
    """Tenant CRUD and the append-only, hash-chained audit log."""

    tenant_id: str
    audit_env_key: bytes | None

    if TYPE_CHECKING:

        def _conn(self) -> AbstractContextManager[sqlite3.Connection]: ...

    # ---------------------------------------------------------------- tenants
    @staticmethod
    def _tenant_from_row(row: sqlite3.Row) -> TenantInfo:
        return TenantInfo(
            id=row["id"],
            name=row["name"],
            created_at=row["created_at"],
            max_items=int(row["max_items"]),
            max_runs_per_day=int(row["max_runs_per_day"]),
            max_pending_jobs=int(row["max_pending_jobs"]),
        )

    def list_tenants(self) -> list[TenantInfo]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM tenants ORDER BY created_at ASC, id ASC").fetchall()
        return [self._tenant_from_row(row) for row in rows]

    def get_tenant(self, tenant_id: str) -> TenantInfo | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()
        return self._tenant_from_row(row) if row else None

    def tenant_exists(self, tenant_id: str) -> bool:
        return self.get_tenant(tenant_id) is not None

    def create_tenant(
        self,
        tenant_id: str,
        name: str,
        *,
        max_items: int = DEFAULT_MAX_ITEMS,
        max_runs_per_day: int = DEFAULT_MAX_RUNS_PER_DAY,
        max_pending_jobs: int = DEFAULT_MAX_PENDING_JOBS,
    ) -> TenantInfo:
        if not isinstance(tenant_id, str) or not TENANT_ID_RE.match(tenant_id):
            raise ValueError("tenant id must match ^[a-z0-9][a-z0-9_-]{1,63}$")
        clean_name = clean_text(name, "tenant name", 120)
        now = utc_now()
        with self._conn() as conn:
            if conn.execute("SELECT 1 FROM tenants WHERE id = ?", (tenant_id,)).fetchone():
                raise ValueError(f"tenant '{tenant_id}' already exists")
            conn.execute(
                "INSERT INTO tenants (id, name, created_at, max_items, max_runs_per_day, max_pending_jobs) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (tenant_id, clean_name, now, max(0, int(max_items)), max(0, int(max_runs_per_day)),
                 max(0, int(max_pending_jobs))),
            )
        return TenantInfo(
            id=tenant_id,
            name=clean_name,
            created_at=now,
            max_items=max(0, int(max_items)),
            max_runs_per_day=max(0, int(max_runs_per_day)),
            max_pending_jobs=max(0, int(max_pending_jobs)),
        )

    def update_tenant(
        self,
        tenant_id: str,
        *,
        name: str | None = None,
        max_items: int | None = None,
        max_runs_per_day: int | None = None,
        max_pending_jobs: int | None = None,
    ) -> TenantInfo | None:
        """Update a tenant's name and/or quotas. Returns None when the tenant does not exist."""
        clean_name = clean_text(name, "tenant name", 120) if name is not None else None
        with self._conn() as conn:
            cursor = conn.execute(
                "UPDATE tenants SET name = COALESCE(?, name), max_items = COALESCE(?, max_items), "
                "max_runs_per_day = COALESCE(?, max_runs_per_day), "
                "max_pending_jobs = COALESCE(?, max_pending_jobs) WHERE id = ?",
                (
                    clean_name,
                    None if max_items is None else max(0, int(max_items)),
                    None if max_runs_per_day is None else max(0, int(max_runs_per_day)),
                    None if max_pending_jobs is None else max(0, int(max_pending_jobs)),
                    tenant_id,
                ),
            )
            if cursor.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()
        return self._tenant_from_row(row) if row else None

    def delete_tenant(self, tenant_id: str) -> dict[str, int] | None:
        """Offboard a tenant: delete every tenant-owned row in one transaction.

        Returns per-table deletion counts, or None when the tenant does not
        exist. The built-in ``default`` tenant and tenants with active
        background jobs are refused with ``ValueError``.
        """
        if tenant_id == DEFAULT_TENANT:
            raise ValueError("the default tenant cannot be deleted")
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            exists = conn.execute(
                "SELECT 1 FROM tenants WHERE id = ?", (tenant_id,)
            ).fetchone()
            if exists is None:
                return None
            active = conn.execute(
                "SELECT COUNT(*) AS n FROM jobs WHERE tenant_id = ? "
                "AND status IN ('queued', 'running')",
                (tenant_id,),
            ).fetchone()
            if int(active["n"]) > 0:
                raise ValueError(
                    "tenant has active background jobs; wait for them to finish or cancel them"
                )
            counts: dict[str, int] = {}
            for name, delete_sql in _TENANT_DELETE_SQL:
                cursor = conn.execute(delete_sql, (tenant_id,))
                counts[name] = int(cursor.rowcount or 0)
            # The audit table is append-only; raise the retention guard only for
            # the duration of this transaction, then lower it again before commit.
            conn.execute("UPDATE audit_prune_guard SET guard = 1 WHERE id = 1")
            try:
                cursor = conn.execute(
                    "DELETE FROM audit_log WHERE tenant_id = ?", (tenant_id,)
                )
                counts["audit"] = int(cursor.rowcount or 0)
            finally:
                conn.execute("UPDATE audit_prune_guard SET guard = 0 WHERE id = 1")
            conn.execute("DELETE FROM tenants WHERE id = ?", (tenant_id,))
            counts["tenants"] = 1
        return counts

    # -------------------------------------------------------------- audit log
    def _audit_key(self, conn: sqlite3.Connection) -> bytes:
        if self.audit_env_key:
            return self.audit_env_key
        row = conn.execute("SELECT key_hex FROM audit_key WHERE id = 1").fetchone()
        if row is not None:
            return bytes.fromhex(str(row["key_hex"]))
        conn.execute(
            "INSERT OR IGNORE INTO audit_key (id, key_hex) VALUES (1, ?)",
            (secrets.token_hex(32),),
        )
        row = conn.execute("SELECT key_hex FROM audit_key WHERE id = 1").fetchone()
        return bytes.fromhex(str(row["key_hex"]))

    def record_audit(
        self,
        *,
        actor: str,
        actor_role: str,
        action: str,
        resource_type: str | None = None,
        resource_id: str | None = None,
        detail: dict[str, Any] | None = None,
        tenant_id: str | None = None,
        at: str | None = None,
    ) -> int:
        scope = self.tenant_id if tenant_id is None else tenant_id
        now = at or utc_now()
        actor_text = actor[:200]
        role_text = actor_role[:40]
        action_text = action[:80]
        detail_json = dumps(detail or {})
        with self._conn() as conn:
            # Serialise per-tenant sequence allocation and link to the chain head.
            conn.execute("BEGIN IMMEDIATE")
            prev = conn.execute(
                "SELECT seq, chain_hash FROM audit_log "
                "WHERE tenant_id = ? AND seq IS NOT NULL ORDER BY seq DESC LIMIT 1",
                (scope,),
            ).fetchone()
            seq = (int(prev["seq"]) if prev is not None else 0) + 1
            prev_hash = (
                str(prev["chain_hash"])
                if prev is not None and prev["chain_hash"]
                else GENESIS
            )
            chain = compute_chain_hash(
                self._audit_key(conn),
                prev_hash=prev_hash,
                seq=seq,
                tenant_id=scope,
                at=now,
                actor=actor_text,
                actor_role=role_text,
                action=action_text,
                resource_type=resource_type,
                resource_id=resource_id,
                detail_json=detail_json,
            )
            cursor = conn.execute(
                "INSERT INTO audit_log (tenant_id, at, actor, actor_role, action, resource_type, "
                "resource_id, detail_json, seq, chain_hash, prev_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (scope, now, actor_text, role_text, action_text, resource_type, resource_id,
                 detail_json, seq, chain, prev_hash),
            )
            return int(cursor.lastrowid or 0)

    def verify_audit_chain(self, tenant_id: str | None = None) -> dict[str, Any]:
        """Verify the tamper-evident audit chain for one tenant or all tenants."""
        with self._conn() as conn:
            if tenant_id is None:
                scope_rows = conn.execute(
                    "SELECT DISTINCT tenant_id FROM audit_log ORDER BY tenant_id"
                ).fetchall()
                scopes = [str(row["tenant_id"]) for row in scope_rows]
            else:
                scopes = [tenant_id]
            key = self._audit_key(conn)
            results: dict[str, Any] = {}
            all_ok = True
            for scope in scopes:
                legacy = int(
                    conn.execute(
                        "SELECT COUNT(*) AS n FROM audit_log WHERE tenant_id = ? AND seq IS NULL",
                        (scope,),
                    ).fetchone()["n"]
                )
                chain_rows = conn.execute(
                    "SELECT seq, tenant_id, at, actor, actor_role, action, resource_type, "
                    "resource_id, detail_json, prev_hash, chain_hash FROM audit_log "
                    "WHERE tenant_id = ? AND seq IS NOT NULL ORDER BY seq ASC",
                    (scope,),
                ).fetchall()
                result = verify_chain(key, [dict(row) for row in chain_rows])
                result["legacy_rows"] = legacy
                result["tenant_id"] = scope
                results[scope] = result
                all_ok = all_ok and bool(result["ok"])
        return {"ok": all_ok, "tenants": results}

    def list_audit(
        self,
        *,
        limit: int = 100,
        before_id: int | None = None,
        action: str | None = None,
        tenant_id: str | None = None,
    ) -> list[AuditEntry]:
        scope = self.tenant_id if tenant_id is None else tenant_id
        safe_limit = max(1, min(int(limit), 500))
        sql = "SELECT * FROM audit_log WHERE tenant_id = ?"
        params: list[Any] = [scope]
        if before_id is not None:
            sql += " AND id < ?"
            params.append(int(before_id))
        if action:
            sql += " AND action = ?"
            params.append(action)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(safe_limit)
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        out: list[AuditEntry] = []
        for row in rows:
            try:
                detail = json.loads(row["detail_json"])
            except (TypeError, ValueError):
                detail = {}
            out.append(
                AuditEntry(
                    id=int(row["id"]),
                    tenant_id=row["tenant_id"],
                    at=row["at"],
                    actor=row["actor"],
                    actor_role=row["actor_role"],
                    action=row["action"],
                    resource_type=row["resource_type"],
                    resource_id=row["resource_id"],
                    detail=detail if isinstance(detail, dict) else {},
                    seq=int(row["seq"]) if row["seq"] is not None else None,
                    chain_hash=row["chain_hash"],
                )
            )
        return out

    # ----------------------------------------------------------------- counts
    def count_items(self, tenant_id: str | None = None) -> int:
        scope = self.tenant_id if tenant_id is None else tenant_id
        with self._conn() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM items WHERE tenant_id = ?", (scope,)).fetchone()
        return int(row["n"])

    def count_runs_since(self, since_iso: str, tenant_id: str | None = None) -> int:
        scope = self.tenant_id if tenant_id is None else tenant_id
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM runs WHERE tenant_id = ? AND created_at >= ?", (scope, since_iso)
            ).fetchone()
        return int(row["n"])
