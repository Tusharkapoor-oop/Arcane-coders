"""Idempotency-Key reservation/replay store (mixin for :class:`amte.store.Store`)."""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any

from amte.dbutil import utc_now


class IdempotencyMixin:
    """Persist in-flight requests and replayable responses keyed by tenant + key."""

    tenant_id: str

    if TYPE_CHECKING:

        def _conn(self) -> AbstractContextManager[sqlite3.Connection]: ...

    def reserve_idempotency(
        self,
        *,
        tenant_id: str,
        key: str,
        method: str,
        path: str,
        request_hash: str,
        now_epoch: float,
        ttl_seconds: float,
    ) -> tuple[str, dict[str, Any] | None]:
        """Reserve ``key`` or classify an existing record.

        Returns ``("reserved", None)`` for a new key, ``("replay", record)`` for
        a completed identical request, ``("in_progress", None)`` while the first
        request is still running, and ``("conflict", None)`` when the key was
        already used for a different method/path/body.
        """
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "DELETE FROM idempotency_keys WHERE tenant_id = ? AND idem_key = ? AND expires_at <= ?",
                (tenant_id, key, now_epoch),
            )
            row = conn.execute(
                "SELECT * FROM idempotency_keys WHERE tenant_id = ? AND idem_key = ?",
                (tenant_id, key),
            ).fetchone()
            if row is not None:
                if (
                    row["method"] != method
                    or row["path"] != path
                    or row["request_hash"] != request_hash
                ):
                    return "conflict", None
                if row["status_code"] is None:
                    return "in_progress", None
                try:
                    headers = json.loads(row["response_headers"] or "{}")
                except ValueError:
                    headers = {}
                body = row["response_body"]
                record = {
                    "status": int(row["status_code"]),
                    "body": bytes(body) if body is not None else b"",
                    "headers": headers if isinstance(headers, dict) else {},
                }
                return "replay", record
            conn.execute(
                "INSERT INTO idempotency_keys (tenant_id, idem_key, method, path, request_hash, "
                "status_code, response_body, response_headers, created_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL, ?, ?)",
                (tenant_id, key, method, path, request_hash, utc_now(), now_epoch + ttl_seconds),
            )
            return "reserved", None

    def complete_idempotency(
        self,
        *,
        tenant_id: str,
        key: str,
        status_code: int,
        response_body: bytes,
        response_headers: dict[str, str],
    ) -> bool:
        """Attach the final response to a reserved key so later calls replay it."""
        with self._conn() as conn:
            cursor = conn.execute(
                "UPDATE idempotency_keys SET status_code = ?, response_body = ?, response_headers = ? "
                "WHERE tenant_id = ? AND idem_key = ? AND status_code IS NULL",
                (
                    int(status_code),
                    sqlite3.Binary(response_body),
                    json.dumps(response_headers, sort_keys=True),
                    tenant_id,
                    key,
                ),
            )
            return int(cursor.rowcount or 0) > 0

    def release_idempotency(self, *, tenant_id: str, key: str) -> None:
        """Drop an unfinished reservation (failed/uncacheable response) so retries work."""
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM idempotency_keys WHERE tenant_id = ? AND idem_key = ? AND status_code IS NULL",
                (tenant_id, key),
            )

    def purge_expired_idempotency(self, now_epoch: float | None = None) -> int:
        now = float(now_epoch if now_epoch is not None else time.time())
        with self._conn() as conn:
            cursor = conn.execute("DELETE FROM idempotency_keys WHERE expires_at <= ?", (now,))
            return int(cursor.rowcount or 0)
