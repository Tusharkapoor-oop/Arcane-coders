"""Pydantic schemas for tenants, API keys, audit log entries and identity info."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from amte.schema import TENANT_ID_RE


class TenantInfo(BaseModel):
    id: str
    name: str
    created_at: str
    max_items: int
    max_runs_per_day: int
    max_pending_jobs: int


class TenantCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=TENANT_ID_RE.pattern)
    name: str = Field(min_length=1, max_length=120)
    # 0 disables the specific quota.
    max_items: int = Field(default=1000, ge=0, le=100_000)
    max_runs_per_day: int = Field(default=500, ge=0, le=100_000)
    max_pending_jobs: int = Field(default=8, ge=0, le=1000)


class TenantUpdateRequest(BaseModel):
    """Partial tenant update; omitted fields keep their current values."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    max_items: int | None = Field(default=None, ge=0, le=100_000)
    max_runs_per_day: int | None = Field(default=None, ge=0, le=100_000)
    max_pending_jobs: int | None = Field(default=None, ge=0, le=1000)


class TenantDeleteResult(BaseModel):
    """Result of tenant offboarding: per-table row counts removed."""

    deleted: bool = True
    id: str
    counts: dict[str, int] = Field(default_factory=dict)


class PruneRequest(BaseModel):
    """Delete terminal runs, audit rows and finished jobs older than N days."""

    model_config = ConfigDict(extra="forbid")

    runs_older_than_days: int | None = Field(default=None, ge=0, le=3650)
    audit_older_than_days: int | None = Field(default=None, ge=0, le=3650)
    jobs_older_than_days: int | None = Field(default=None, ge=0, le=3650)
    tenant_id: str | None = Field(default=None, pattern=TENANT_ID_RE.pattern)
    dry_run: bool = True


class PruneResult(BaseModel):
    tenant_id: str
    dry_run: bool
    runs: int = 0
    audit: int = 0
    jobs: int = 0


class ApiKeyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    role: Literal["viewer", "author", "admin"] = "author"
    # Optional TTL in days; omitted keys never expire until revoked.
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class ApiKeyRotateRequest(BaseModel):
    """Optional body for rotation: override expiry or inherit the old key's."""

    model_config = ConfigDict(extra="forbid")

    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class ApiKeyInfo(BaseModel):
    id: str
    tenant_id: str
    name: str
    prefix: str
    role: str
    created_at: str
    created_by: str | None = None
    last_used_at: str | None = None
    revoked_at: str | None = None
    expires_at: str | None = None
    rotated_from: str | None = None


class ApiKeyCreated(ApiKeyInfo):
    """Returned only once, at creation time; the secret is never stored in plaintext."""

    key: str


class ApiKeyRevoked(BaseModel):
    revoked: bool
    id: str


class AuditEntry(BaseModel):
    id: int
    tenant_id: str
    at: str
    actor: str
    actor_role: str
    action: str
    resource_type: str | None = None
    resource_id: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)
    seq: int | None = None
    chain_hash: str | None = None


class MeResponse(BaseModel):
    tenant_id: str
    subject: str
    role: str
    method: str
    auth_required: bool
    tenant: TenantInfo | None = None
