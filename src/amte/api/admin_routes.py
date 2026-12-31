"""Administration routes: tenants, tenant API keys, audit log and caller identity."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query

from amte.admin_schemas import (
    ApiKeyCreated,
    ApiKeyCreateRequest,
    ApiKeyInfo,
    ApiKeyRevoked,
    ApiKeyRotateRequest,
    AuditEntry,
    MeResponse,
    PruneRequest,
    PruneResult,
    TenantCreateRequest,
    TenantDeleteResult,
    TenantInfo,
    TenantUpdateRequest,
)
from amte.api.deps import (
    record_audit,
    require_admin,
    require_platform_admin,
    require_viewer,
    scoped_store,
)
from amte.auth import Principal
from amte.config import Settings
from amte.store import Store


def register_admin_routes(app: FastAPI, *, store: Store, settings: Settings) -> None:
    @app.get("/api/me", response_model=MeResponse)
    def me(who: Principal = Depends(require_viewer)) -> MeResponse:
        return MeResponse(
            tenant_id=who.tenant_id,
            subject=who.subject,
            role=who.role.value,
            method=who.method,
            auth_required=settings.auth_configured,
            tenant=store.get_tenant(who.tenant_id),
        )

    # -------------------------------------------------------------- audit log
    @app.get("/api/admin/audit", response_model=list[AuditEntry])
    def admin_audit(
        limit: int = Query(default=100, ge=1, le=500),
        before_id: int | None = Query(default=None, ge=1),
        action: str | None = Query(default=None, max_length=80),
        who: Principal = Depends(require_admin),
    ) -> list[AuditEntry]:
        return scoped_store(store, who).list_audit(limit=limit, before_id=before_id, action=action)

    @app.get("/api/admin/audit/verify")
    def admin_audit_verify(who: Principal = Depends(require_admin)) -> dict[str, Any]:
        # Tenant admins verify their own chain; platform admins verify every tenant.
        target = None if who.role.value == "platform_admin" else who.tenant_id
        return store.verify_audit_chain(target)

    # --------------------------------------------------------------- API keys
    @app.get("/api/admin/api-keys", response_model=list[ApiKeyInfo])
    def list_api_keys(who: Principal = Depends(require_admin)) -> list[ApiKeyInfo]:
        return scoped_store(store, who).list_api_keys()

    @app.post("/api/admin/api-keys", response_model=ApiKeyCreated, status_code=201)
    def create_api_key(
        req: ApiKeyCreateRequest, who: Principal = Depends(require_admin)
    ) -> ApiKeyCreated:
        scoped = scoped_store(store, who)
        try:
            info, plaintext = scoped.create_api_key(
                who.tenant_id,
                req.name,
                req.role,
                created_by=who.subject,
                expires_in_days=req.expires_in_days,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="tenant not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        record_audit(
            scoped, who, "api_key.create", resource_type="api_key", resource_id=info.id,
            detail={"name": info.name, "role": info.role, "prefix": info.prefix,
                    "expires_at": info.expires_at},
        )
        return ApiKeyCreated(**info.model_dump(), key=plaintext)

    @app.delete("/api/admin/api-keys/{key_id}", response_model=ApiKeyRevoked)
    def revoke_api_key(key_id: str, who: Principal = Depends(require_admin)) -> ApiKeyRevoked:
        scoped = scoped_store(store, who)
        if not scoped.revoke_api_key(key_id):
            raise HTTPException(status_code=404, detail="API key not found")
        record_audit(
            scoped, who, "api_key.revoke", resource_type="api_key", resource_id=key_id
        )
        return ApiKeyRevoked(revoked=True, id=key_id)

    @app.post("/api/admin/api-keys/{key_id}/rotate", response_model=ApiKeyCreated, status_code=201)
    def rotate_api_key(
        key_id: str,
        req: ApiKeyRotateRequest | None = None,
        who: Principal = Depends(require_admin),
    ) -> ApiKeyCreated:
        """Issue a replacement key and revoke the old one in one transaction."""
        scoped = scoped_store(store, who)
        try:
            rotated = scoped.rotate_api_key(
                key_id,
                created_by=who.subject,
                expires_in_days=req.expires_in_days if req is not None else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if rotated is None:
            raise HTTPException(status_code=404, detail="API key not found")
        info, plaintext = rotated
        record_audit(
            scoped, who, "api_key.rotate", resource_type="api_key", resource_id=info.id,
            detail={"rotated_from": key_id, "name": info.name, "role": info.role,
                    "prefix": info.prefix, "expires_at": info.expires_at},
        )
        return ApiKeyCreated(**info.model_dump(), key=plaintext)

    # ---------------------------------------------------------------- tenants
    @app.get("/api/admin/tenants", response_model=list[TenantInfo])
    def list_tenants(who: Principal = Depends(require_platform_admin)) -> list[TenantInfo]:
        return store.list_tenants()

    @app.post("/api/admin/tenants", response_model=TenantInfo, status_code=201)
    def create_tenant(
        req: TenantCreateRequest, who: Principal = Depends(require_platform_admin)
    ) -> TenantInfo:
        try:
            tenant = store.create_tenant(
                req.id,
                req.name,
                max_items=req.max_items,
                max_runs_per_day=req.max_runs_per_day,
                max_pending_jobs=req.max_pending_jobs,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        store.record_audit(
            tenant_id=tenant.id,
            actor=who.subject,
            actor_role=who.role.value,
            action="tenant.create",
            resource_type="tenant",
            resource_id=tenant.id,
            detail={
                "name": tenant.name,
                "max_items": tenant.max_items,
                "max_runs_per_day": tenant.max_runs_per_day,
                "max_pending_jobs": tenant.max_pending_jobs,
                "created_by_tenant": who.tenant_id,
            },
        )
        return tenant

    @app.get("/api/admin/tenants/{tenant_id}", response_model=TenantInfo)
    def get_tenant(
        tenant_id: str, who: Principal = Depends(require_platform_admin)
    ) -> TenantInfo:
        tenant = store.get_tenant(tenant_id)
        if tenant is None:
            raise HTTPException(status_code=404, detail="tenant not found")
        return tenant

    @app.patch("/api/admin/tenants/{tenant_id}", response_model=TenantInfo)
    def update_tenant(
        tenant_id: str,
        req: TenantUpdateRequest,
        who: Principal = Depends(require_platform_admin),
    ) -> TenantInfo:
        """Update tenant display name and/or quotas (platform admins only)."""
        try:
            tenant = store.update_tenant(
                tenant_id,
                name=req.name,
                max_items=req.max_items,
                max_runs_per_day=req.max_runs_per_day,
                max_pending_jobs=req.max_pending_jobs,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if tenant is None:
            raise HTTPException(status_code=404, detail="tenant not found")
        changes = req.model_dump(exclude_none=True)
        store.record_audit(
            tenant_id=tenant.id,
            actor=who.subject,
            actor_role=who.role.value,
            action="tenant.update",
            resource_type="tenant",
            resource_id=tenant.id,
            detail={"changes": changes, "updated_by_tenant": who.tenant_id},
        )
        return tenant

    @app.delete("/api/admin/tenants/{tenant_id}", response_model=TenantDeleteResult)
    def delete_tenant(
        tenant_id: str, who: Principal = Depends(require_platform_admin)
    ) -> TenantDeleteResult:
        """Offboard a tenant: atomically delete its items, runs, keys, sessions and audit rows."""
        if tenant_id == who.tenant_id:
            raise HTTPException(
                status_code=409, detail="cannot delete the tenant you are acting in"
            )
        try:
            counts = store.delete_tenant(tenant_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if counts is None:
            raise HTTPException(status_code=404, detail="tenant not found")
        # The deleted tenant's audit chain is gone; record the offboarding in
        # the caller's tenant chain instead.
        store.record_audit(
            tenant_id=who.tenant_id,
            actor=who.subject,
            actor_role=who.role.value,
            action="tenant.delete",
            resource_type="tenant",
            resource_id=tenant_id,
            detail={"counts": counts},
        )
        return TenantDeleteResult(deleted=True, id=tenant_id, counts=counts)

    # ----------------------------------------------------------- maintenance
    @app.post("/api/admin/maintenance/prune", response_model=list[PruneResult])
    def prune(
        req: PruneRequest, who: Principal = Depends(require_platform_admin)
    ) -> list[PruneResult]:
        """Delete old terminal runs, audit entries and finished jobs (dry-run by default)."""
        now = datetime.now(UTC)
        cutoffs = {
            "runs_before": _cutoff(now, req.runs_older_than_days),
            "audit_before": _cutoff(now, req.audit_older_than_days),
            "jobs_before": _cutoff(now, req.jobs_older_than_days),
        }
        if not any(cutoffs.values()):
            raise HTTPException(status_code=422, detail="set at least one *_older_than_days value")
        if req.tenant_id is not None:
            if store.get_tenant(req.tenant_id) is None:
                raise HTTPException(status_code=404, detail="tenant not found")
            targets = [req.tenant_id]
        else:
            targets = [tenant.id for tenant in store.list_tenants()]
        results: list[PruneResult] = []
        for target in targets:
            counts = store.with_tenant(target).prune(
                runs_before=cutoffs["runs_before"],
                audit_before=cutoffs["audit_before"],
                jobs_before=cutoffs["jobs_before"],
                tenant_id=target,
                dry_run=req.dry_run,
            )
            results.append(PruneResult(tenant_id=target, dry_run=req.dry_run, **counts))
            if not req.dry_run and any(counts.values()):
                store.record_audit(
                    tenant_id=target,
                    actor=who.subject,
                    actor_role=who.role.value,
                    action="maintenance.prune",
                    resource_type="tenant",
                    resource_id=target,
                    detail={"counts": counts},
                )
        return results


def _cutoff(now: datetime, days: int | None) -> str | None:
    """ISO-8601 UTC cutoff matching ``dbutil.utc_now`` formatting, or None."""
    if days is None:
        return None
    moment = now - timedelta(days=days)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")
