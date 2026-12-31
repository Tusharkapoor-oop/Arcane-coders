"""Revocable browser sessions and single-use OIDC login state (mixin for Store)."""
from __future__ import annotations

import sqlite3
import time
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING

from amte.dbutil import utc_now


class SessionsMixin:
    """Persist browser session ids (hashed) and consumable OIDC state nonces."""

    tenant_id: str

    if TYPE_CHECKING:

        def _conn(self) -> AbstractContextManager[sqlite3.Connection]: ...

    # -------------------------------------------------------------- sessions
    def register_session(
        self,
        *,
        sid_hash: str,
        tenant_id: str,
        subject: str,
        role: str,
        issued_at: int,
        expires_at: int,
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO sessions (sid_hash, tenant_id, subject, role, issued_at, expires_at, revoked_at) "
                "VALUES (?, ?, ?, ?, ?, ?, NULL) "
                "ON CONFLICT(sid_hash) DO UPDATE SET tenant_id = excluded.tenant_id, "
                "subject = excluded.subject, role = excluded.role, issued_at = excluded.issued_at, "
                "expires_at = excluded.expires_at, revoked_at = NULL",
                (
                    sid_hash,
                    tenant_id,
                    subject[:200],
                    role[:40],
                    int(issued_at),
                    int(expires_at),
                ),
            )

    def session_active(self, sid_hash: str, now_epoch: float) -> bool:
        """True when the session was registered, is not revoked and has not expired."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM sessions WHERE sid_hash = ? AND revoked_at IS NULL AND expires_at > ?",
                (sid_hash, int(now_epoch)),
            ).fetchone()
        return row is not None

    def revoke_session(self, sid_hash: str) -> bool:
        with self._conn() as conn:
            cursor = conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE sid_hash = ? AND revoked_at IS NULL",
                (utc_now(), sid_hash),
            )
            return cursor.rowcount > 0

    def revoke_subject_sessions(self, tenant_id: str, subject: str) -> int:
        """Revoke every active session for one subject ("sign out everywhere")."""
        with self._conn() as conn:
            cursor = conn.execute(
                "UPDATE sessions SET revoked_at = ? "
                "WHERE tenant_id = ? AND subject = ? AND revoked_at IS NULL",
                (utc_now(), tenant_id, subject[:200]),
            )
            return int(cursor.rowcount or 0)

    def purge_expired_sessions(self, now_epoch: float | None = None) -> int:
        """Delete expired session and OIDC-state rows. Returns rows removed."""
        now = int(now_epoch if now_epoch is not None else time.time())
        with self._conn() as conn:
            sessions_removed = conn.execute(
                "DELETE FROM sessions WHERE expires_at <= ?", (now,)
            ).rowcount
            states_removed = conn.execute(
                "DELETE FROM oidc_states WHERE expires_at <= ?", (now,)
            ).rowcount
        return int(sessions_removed or 0) + int(states_removed or 0)

    # ------------------------------------------------------------ OIDC state
    def register_oidc_state(self, jti: str, expires_at: int) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO oidc_states (jti, expires_at) VALUES (?, ?) "
                "ON CONFLICT(jti) DO UPDATE SET expires_at = excluded.expires_at",
                (jti, int(expires_at)),
            )

    def consume_oidc_state(self, jti: str, now_epoch: float) -> bool:
        """Atomically consume a login state nonce. False when unknown/expired/replayed."""
        if not jti or len(jti) > 256:
            return False
        with self._conn() as conn:
            cursor = conn.execute(
                "DELETE FROM oidc_states WHERE jti = ? AND expires_at > ?",
                (jti, int(now_epoch)),
            )
            return cursor.rowcount > 0
