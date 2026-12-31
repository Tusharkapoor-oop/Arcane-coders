"""Tenant-scoped API keys: hashed storage, expiry and rotation (mixin for Store)."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import uuid
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from amte.admin_schemas import ApiKeyInfo
from amte.dbutil import clean_text as _clean_text
from amte.dbutil import utc_now

_KEY_ROLES = {"viewer", "author", "admin"}
_MAX_ACTIVE_KEYS_PER_TENANT = 100
_MAX_EXPIRY_DAYS = 3650
_LAST_USED_REFRESH_SECONDS = 300.0
_API_KEY_PREFIX = "amte_"


def hash_api_key(key: str) -> str:
    """API keys are 256-bit random tokens; a plain SHA-256 index is sufficient."""
    return hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()


@dataclass(frozen=True)
class ApiKeyAuth:
    tenant_id: str
    key_id: str
    name: str
    role: str


def _expiry_from_days(days: int | None) -> str | None:
    """Convert a TTL in days into the ISO-8601 UTC timestamp stored in ``api_keys``."""
    if days is None:
        return None
    days = int(days)
    if days < 1 or days > _MAX_EXPIRY_DAYS:
        raise ValueError(f"API key expiry must be 1-{_MAX_EXPIRY_DAYS} days")
    moment = datetime.now(UTC) + timedelta(days=days)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _new_key_material() -> tuple[str, str, str]:
    prefix = secrets.token_hex(4)
    plaintext = f"{_API_KEY_PREFIX}{prefix}_{secrets.token_urlsafe(32)}"
    return prefix, plaintext, "key_" + uuid.uuid4().hex[:12]


class ApiKeysMixin:
    """Hashed API-key lifecycle: create (optional expiry), list, revoke, rotate, verify."""

    tenant_id: str

    if TYPE_CHECKING:

        def _conn(self) -> AbstractContextManager[sqlite3.Connection]: ...

    @staticmethod
    def _api_key_from_row(row: sqlite3.Row) -> ApiKeyInfo:
        return ApiKeyInfo(
            id=row["id"],
            tenant_id=row["tenant_id"],
            name=row["name"],
            prefix=row["prefix"],
            role=row["role"],
            created_at=row["created_at"],
            created_by=row["created_by"],
            last_used_at=row["last_used_at"],
            revoked_at=row["revoked_at"],
            expires_at=row["expires_at"],
            rotated_from=row["rotated_from"],
        )

    def create_api_key(
        self,
        tenant_id: str,
        name: str,
        role: str,
        *,
        created_by: str | None = None,
        expires_in_days: int | None = None,
        rotated_from: str | None = None,
    ) -> tuple[ApiKeyInfo, str]:
        """Create a tenant-scoped key. The plaintext is returned once and never stored."""
        if role not in _KEY_ROLES:
            raise ValueError(f"invalid API key role: {role!r}")
        clean_name = _clean_text(name, "API key name", 120)
        expires_at = _expiry_from_days(expires_in_days)
        prefix, plaintext, key_id = _new_key_material()
        now = utc_now()
        with self._conn() as conn:
            if not conn.execute("SELECT 1 FROM tenants WHERE id = ?", (tenant_id,)).fetchone():
                raise KeyError(tenant_id)
            active = conn.execute(
                "SELECT COUNT(*) AS n FROM api_keys WHERE tenant_id = ? AND revoked_at IS NULL "
                "AND (expires_at IS NULL OR expires_at > ?)",
                (tenant_id, now),
            ).fetchone()["n"]
            if int(active) >= _MAX_ACTIVE_KEYS_PER_TENANT:
                raise ValueError("tenant has too many active API keys; revoke unused keys first")
            conn.execute(
                "INSERT INTO api_keys (id, tenant_id, name, prefix, key_hash, role, created_at, "
                "created_by, expires_at, rotated_from) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (key_id, tenant_id, clean_name, prefix, hash_api_key(plaintext), role, now,
                 created_by, expires_at, rotated_from),
            )
        info = ApiKeyInfo(
            id=key_id,
            tenant_id=tenant_id,
            name=clean_name,
            prefix=prefix,
            role=role,
            created_at=now,
            created_by=created_by,
            last_used_at=None,
            revoked_at=None,
            expires_at=expires_at,
            rotated_from=rotated_from,
        )
        return info, plaintext

    def list_api_keys(self, tenant_id: str | None = None) -> list[ApiKeyInfo]:
        scope = self.tenant_id if tenant_id is None else tenant_id
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM api_keys WHERE tenant_id = ? ORDER BY created_at ASC, rowid ASC", (scope,)
            ).fetchall()
        return [self._api_key_from_row(row) for row in rows]

    def revoke_api_key(self, key_id: str, tenant_id: str | None = None) -> bool:
        scope = self.tenant_id if tenant_id is None else tenant_id
        now = utc_now()
        with self._conn() as conn:
            cursor = conn.execute(
                "UPDATE api_keys SET revoked_at = ? WHERE id = ? AND tenant_id = ? AND revoked_at IS NULL",
                (now, key_id, scope),
            )
            return cursor.rowcount > 0

    def rotate_api_key(
        self,
        key_id: str,
        tenant_id: str | None = None,
        *,
        created_by: str | None = None,
        expires_in_days: int | None = None,
    ) -> tuple[ApiKeyInfo, str] | None:
        """Replace an active key with a fresh secret, revoking the old key atomically.

        Returns ``None`` when the key does not exist in the tenant. Raises
        ``ValueError`` when the key was already revoked. Without
        ``expires_in_days`` the new key keeps the old key's expiry when that is
        still in the future (otherwise it does not expire).
        """
        scope = self.tenant_id if tenant_id is None else tenant_id
        explicit_expiry = _expiry_from_days(expires_in_days)
        prefix, plaintext, new_id = _new_key_material()
        now = utc_now()
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM api_keys WHERE id = ? AND tenant_id = ?", (key_id, scope)
            ).fetchone()
            if row is None:
                return None
            if row["revoked_at"] is not None:
                raise ValueError("API key is revoked and cannot be rotated")
            if expires_in_days is not None:
                expires_at = explicit_expiry
            else:
                old_expiry = row["expires_at"]
                expires_at = old_expiry if old_expiry and str(old_expiry) > now else None
            conn.execute(
                "UPDATE api_keys SET revoked_at = ? WHERE id = ? AND tenant_id = ? AND revoked_at IS NULL",
                (now, key_id, scope),
            )
            conn.execute(
                "INSERT INTO api_keys (id, tenant_id, name, prefix, key_hash, role, created_at, "
                "created_by, expires_at, rotated_from) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_id, scope, row["name"], prefix, hash_api_key(plaintext), row["role"], now,
                 created_by, expires_at, key_id),
            )
            cursor = conn.execute("SELECT * FROM api_keys WHERE id = ?", (new_id,)).fetchone()
        return self._api_key_from_row(cursor), plaintext

    def authenticate_api_key(self, presented: str) -> ApiKeyAuth | None:
        """Resolve a presented key to its tenant and role (cross-tenant lookup by hash)."""
        if not presented or len(presented) > 512:
            return None
        digest = hash_api_key(presented)
        now = utc_now()
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM api_keys WHERE key_hash = ?", (digest,)).fetchone()
            if row is None or row["revoked_at"] is not None:
                return None
            if not hmac.compare_digest(str(row["key_hash"]), digest):
                return None
            expires_at = row["expires_at"]
            if expires_at is not None and str(expires_at) <= now:
                return None
            last_used = row["last_used_at"]
            if last_used is None or _is_stale(last_used, now):
                conn.execute("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (now, row["id"]))
        return ApiKeyAuth(
            tenant_id=row["tenant_id"], key_id=row["id"], name=row["name"], role=row["role"]
        )


def _is_stale(last_used_iso: str, now_iso: str) -> bool:
    # Both values use utc_now()'s fixed-width ISO-8601 UTC format, so string
    # comparison is chronological. Fall back to refreshing on malformed values.
    try:
        last_epoch = _iso_epoch(last_used_iso)
        now_epoch = _iso_epoch(now_iso)
    except ValueError:
        return True
    return (now_epoch - last_epoch) >= _LAST_USED_REFRESH_SECONDS


def _iso_epoch(value: str) -> float:
    return datetime.fromisoformat(value).timestamp()
