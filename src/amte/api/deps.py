"""FastAPI dependencies: role checks, tenant-scoped stores, quotas and audit helpers."""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, Request

from amte.auth import Principal, Role, has_role
from amte.engine.jobs import ACTIVE_STATUSES, JobManager
from amte.store import Store


def principal_of(request: Request) -> Principal:
    who = getattr(request.state, "principal", None)
    if not isinstance(who, Principal):
        raise HTTPException(
            status_code=401, detail="authentication required", headers={"WWW-Authenticate": "Bearer"}
        )
    return who


def require_role(required: Role) -> Callable[[Request], Principal]:
    def dependency(request: Request) -> Principal:
        who = principal_of(request)
        if not has_role(who.role, required):
            raise HTTPException(status_code=403, detail="insufficient permissions for this action")
        return who

    return dependency


require_viewer = require_role(Role.viewer)
require_author = require_role(Role.author)
require_admin = require_role(Role.admin)
require_platform_admin = require_role(Role.platform_admin)


def scoped_store(store: Store, who: Principal) -> Store:
    return store.with_tenant(who.tenant_id)


def record_audit(
    store: Store,
    who: Principal,
    action: str,
    *,
    resource_type: str | None = None,
    resource_id: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    store.record_audit(
        tenant_id=who.tenant_id,
        actor=who.subject,
        actor_role=who.role.value,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        detail=detail or {},
    )


def _hours_ago_iso(hours: int) -> str:
    moment = datetime.now(UTC) - timedelta(hours=hours)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def enforce_item_quota(store: Store, who: Principal, additional: int = 1) -> None:
    tenant = store.get_tenant(who.tenant_id)
    if tenant is None or tenant.max_items <= 0:
        return
    if store.count_items(who.tenant_id) + max(0, additional) > tenant.max_items:
        raise HTTPException(status_code=429, detail="tenant quota exceeded: assessment item limit reached")


def enforce_run_quota(store: Store, who: Principal) -> None:
    tenant = store.get_tenant(who.tenant_id)
    if tenant is None or tenant.max_runs_per_day <= 0:
        return
    if store.count_runs_since(_hours_ago_iso(24), who.tenant_id) >= tenant.max_runs_per_day:
        raise HTTPException(
            status_code=429,
            detail="tenant quota exceeded: daily mutation run limit reached",
            headers={"Retry-After": "3600"},
        )


def enforce_pending_job_quota(store: Store, who: Principal, jobs: JobManager) -> None:
    tenant = store.get_tenant(who.tenant_id)
    if tenant is None or tenant.max_pending_jobs <= 0:
        return
    active = sum(
        1 for job in jobs.list_jobs(tenant_id=who.tenant_id) if job.status in ACTIVE_STATUSES
    )
    if active >= tenant.max_pending_jobs:
        raise HTTPException(
            status_code=429,
            detail="tenant quota exceeded: too many active background jobs",
            headers={"Retry-After": "5"},
        )
