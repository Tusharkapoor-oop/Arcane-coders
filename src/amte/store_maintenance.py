"""Retention/pruning, integrity checks and aggregate counts (mixin for Store)."""
from __future__ import annotations

import sqlite3
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any

# Each entry is (count_sql, delete_sql) with an identical parameter order.
# Active jobs are never pruned. Literal SQL (no interpolation) keeps bandit/static
# analysis able to prove these statements are parameterised and constant.
_PRUNE_SQL: dict[str, tuple[str, str]] = {
    "runs": (
        "SELECT COUNT(*) AS n FROM runs WHERE created_at < ? AND tenant_id = ?",
        "DELETE FROM runs WHERE created_at < ? AND tenant_id = ?",
    ),
    "audit": (
        "SELECT COUNT(*) AS n FROM audit_log WHERE at < ? AND tenant_id = ?",
        "DELETE FROM audit_log WHERE at < ? AND tenant_id = ?",
    ),
    "jobs": (
        "SELECT COUNT(*) AS n FROM jobs WHERE created_at < ? AND tenant_id = ? "
        "AND status NOT IN ('queued', 'running')",
        "DELETE FROM jobs WHERE created_at < ? AND tenant_id = ? "
        "AND status NOT IN ('queued', 'running')",
    ),
}

_COUNT_SQL: dict[str, str] = {
    "tenants": "SELECT COUNT(*) AS n FROM tenants",
    "items": "SELECT COUNT(*) AS n FROM items",
    "runs": "SELECT COUNT(*) AS n FROM runs",
    "findings": "SELECT COUNT(*) AS n FROM findings",
    "api_keys": "SELECT COUNT(*) AS n FROM api_keys",
    "active_api_keys": "SELECT COUNT(*) AS n FROM api_keys WHERE revoked_at IS NULL",
    "audit_log": "SELECT COUNT(*) AS n FROM audit_log",
    "jobs": "SELECT COUNT(*) AS n FROM jobs",
}


class MaintenanceMixin:
    """Tenant-scoped pruning plus database health and aggregate telemetry."""

    tenant_id: str

    if TYPE_CHECKING:

        def _conn(self) -> AbstractContextManager[sqlite3.Connection]: ...

        def purge_expired_sessions(self, now_epoch: float | None = None) -> int: ...

        def purge_expired_idempotency(self, now_epoch: float | None = None) -> int: ...

    def prune(
        self,
        *,
        runs_before: str | None = None,
        audit_before: str | None = None,
        jobs_before: str | None = None,
        tenant_id: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, int]:
        """Delete terminal rows older than the given ISO cutoffs (tenant-scoped by default)."""
        scope = self.tenant_id if tenant_id is None else tenant_id
        cutoffs = {"runs": runs_before, "audit": audit_before, "jobs": jobs_before}
        counts = {"runs": 0, "audit": 0, "jobs": 0}
        with self._conn() as conn:
            # Audit rows are append-only: raise the retention guard only for the
            # duration of this transaction, then lower it again before commit.
            if not dry_run and audit_before:
                conn.execute("UPDATE audit_prune_guard SET guard = 1 WHERE id = 1")
            try:
                for name, cutoff in cutoffs.items():
                    if not cutoff:
                        continue
                    count_sql, delete_sql = _PRUNE_SQL[name]
                    if dry_run:
                        row = conn.execute(count_sql, (cutoff, scope)).fetchone()
                        counts[name] = int(row["n"])
                    else:
                        cursor = conn.execute(delete_sql, (cutoff, scope))
                        counts[name] = int(cursor.rowcount or 0)
            finally:
                if not dry_run and audit_before:
                    conn.execute("UPDATE audit_prune_guard SET guard = 0 WHERE id = 1")
        if not dry_run:
            self.purge_expired_sessions()
            self.purge_expired_idempotency()
        return counts

    # ---------------------------------------------------------------- health
    def ping(self) -> bool:
        try:
            with self._conn() as conn:
                conn.execute("SELECT 1").fetchone()
                return True
        except sqlite3.Error:
            return False

    def integrity_check(self) -> dict[str, Any]:
        """Run SQLite's integrity and foreign-key checks plus a schema version read."""
        with self._conn() as conn:
            integrity_rows = conn.execute("PRAGMA integrity_check").fetchall()
            integrity = [str(row[0]) for row in integrity_rows]
            fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        ok = integrity == ["ok"] and not fk_rows
        return {
            "ok": ok,
            "schema_version": version,
            "integrity": "ok" if integrity == ["ok"] else "; ".join(integrity[:10]),
            "foreign_key_violations": len(fk_rows),
        }

    def global_counts(self) -> dict[str, int]:
        """Aggregate row counts across all tenants (no tenant identifiers exposed)."""
        with self._conn() as conn:
            counts: dict[str, int] = {}
            for name, sql in _COUNT_SQL.items():
                row = conn.execute(sql).fetchone()
                counts[name] = int(row["n"])
        return counts
