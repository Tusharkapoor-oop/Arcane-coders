"""Core API routes for AMTE: tenant-scoped items, runs, findings, metrics and audit."""
from __future__ import annotations

import csv
import io
import sqlite3
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from amte import __version__
from amte.api.deps import (
    enforce_item_quota,
    enforce_pending_job_quota,
    enforce_run_quota,
    record_audit,
    require_admin,
    require_author,
    require_viewer,
    scoped_store,
)
from amte.api.security import csv_safe
from amte.auth import Principal
from amte.config import Settings
from amte.engine.audit import run_audit
from amte.engine.jobs import JobManager, JobQueueFullError
from amte.engine.metrics import compute_label_metrics
from amte.engine.regression import build_regression
from amte.engine.runner import MutationRunner
from amte.engine.versioning import diff_specs
from amte.grading.base import GraderError
from amte.grading.deterministic import grader_profile_infos
from amte.mutagen.planner import families_meta
from amte.schemas import (
    AssessmentSpec,
    AuditReport,
    AuditRequest,
    Finding,
    FindingLabelRequest,
    ItemRecord,
    ItemSummary,
    ItemVersionInfo,
    LabelMetrics,
    RegressionReport,
    RunConfig,
    RunReport,
    RunSummary,
    SeedResponse,
    VersionDiff,
)
from amte.seed import seed_demo_items
from amte.store import Store, utc_now
from amte.transfer_schemas import ImportRequest, ImportResult, ItemExport, ItemsExport


class ItemCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9_\-]{1,63}$")
    spec: AssessmentSpec


def register_routes(
    app: FastAPI,
    *,
    store: Store,
    settings: Settings,
    jobs: JobManager,
) -> None:
    # ------------------------------------------------------------- diagnostics
    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return Response(status_code=204)

    @app.get("/api/meta")
    def meta(who: Principal = Depends(require_viewer)) -> dict:
        tenant = store.get_tenant(who.tenant_id)
        return {
            "version": __version__,
            "families": families_meta(),
            "grader_profiles": [p.model_dump() for p in grader_profile_infos(settings.llm_configured)],
            "question_types": ["short_answer", "programming"],
            "llm_configured": settings.llm_configured,
            "auth_required": settings.auth_configured,
            "background_jobs": True,
            "multi_tenant": True,
            "tenant_id": who.tenant_id,
            "role": who.role.value,
            "tenant": tenant.model_dump() if tenant else None,
        }

    @app.post("/api/seed", response_model=SeedResponse)
    def seed(who: Principal = Depends(require_author)) -> SeedResponse:
        scoped = scoped_store(store, who)
        result = seed_demo_items(scoped)
        record_audit(
            scoped,
            who,
            "items.seed",
            detail={"created": len(result.created), "skipped": len(result.skipped)},
        )
        return result

    # ------------------------------------------------------------------- items
    @app.get("/api/items", response_model=list[ItemSummary])
    def list_items(
        limit: int | None = Query(default=None, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        who: Principal = Depends(require_viewer),
    ) -> list[ItemSummary]:
        items = scoped_store(store, who).list_items()
        if limit is None and offset == 0:
            return items
        return items[offset:] if limit is None else items[offset : offset + limit]

    @app.post("/api/items", response_model=ItemRecord, status_code=201)
    def create_item(req: ItemCreateRequest, who: Principal = Depends(require_author)) -> ItemRecord:
        scoped = scoped_store(store, who)
        enforce_item_quota(scoped, who, 1)
        try:
            record = scoped.create_item(req.spec, item_id=req.id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except sqlite3.IntegrityError as exc:  # concurrent create with the same id
            raise HTTPException(status_code=409, detail="item already exists") from exc
        record_audit(
            scoped, who, "item.create", resource_type="item", resource_id=record.id,
            detail={"version": record.version},
        )
        return record

    @app.post("/api/items/import", response_model=ImportResult)
    def import_items(req: ImportRequest, who: Principal = Depends(require_author)) -> ImportResult:
        scoped = scoped_store(store, who)
        new_count = sum(1 for entry in req.items if not (entry.id and scoped.item_exists(entry.id)))
        enforce_item_quota(scoped, who, new_count)
        created: list[str] = []
        skipped: list[str] = []
        for entry in req.items:
            if entry.id and scoped.item_exists(entry.id):
                skipped.append(entry.id)
                continue
            try:
                record = scoped.create_item(entry.spec, item_id=entry.id)
            except (ValueError, sqlite3.IntegrityError):
                if entry.id:
                    skipped.append(entry.id)
                    continue
                raise HTTPException(
                    status_code=409, detail="could not allocate an assessment id; retry"
                ) from None
            created.append(record.id)
        record_audit(
            scoped, who, "items.import", detail={"created": len(created), "skipped": len(skipped)}
        )
        return ImportResult(created=created, skipped=skipped)

    @app.get("/api/export", response_model=ItemsExport)
    def export_all(who: Principal = Depends(require_viewer)) -> ItemsExport:
        scoped = scoped_store(store, who)
        exports: list[ItemExport] = []
        now = utc_now()
        for summary in scoped.list_items():
            record = scoped.get_item(summary.id)
            if record is not None:
                exports.append(
                    ItemExport(item_id=record.id, version=record.version, exported_at=now, spec=record.spec)
                )
        record_audit(scoped, who, "items.export", detail={"count": len(exports)})
        return ItemsExport(exported_at=now, items=exports)

    @app.get("/api/items/{item_id}/export", response_model=ItemExport)
    def export_item(item_id: str, who: Principal = Depends(require_viewer)) -> ItemExport:
        scoped = scoped_store(store, who)
        record = scoped.get_item(item_id)
        if record is None:
            raise HTTPException(status_code=404, detail="assessment not found")
        record_audit(scoped, who, "item.export", resource_type="item", resource_id=item_id)
        return ItemExport(
            item_id=record.id, version=record.version, exported_at=utc_now(), spec=record.spec
        )

    @app.get("/api/items/{item_id}", response_model=ItemRecord)
    def get_item(
        item_id: str, version: int | None = Query(default=None, ge=1),
        who: Principal = Depends(require_viewer),
    ) -> ItemRecord:
        scoped = scoped_store(store, who)
        record = scoped.get_item(item_id, version)
        if record is None:
            if version is not None and scoped.get_item(item_id) is not None:
                raise HTTPException(status_code=404, detail="assessment version not found")
            raise HTTPException(status_code=404, detail="assessment not found")
        return record

    @app.put("/api/items/{item_id}", response_model=ItemRecord)
    def update_item(
        item_id: str, spec: AssessmentSpec, who: Principal = Depends(require_author)
    ) -> ItemRecord:
        scoped = scoped_store(store, who)
        try:
            record = scoped.update_item(item_id, spec)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="assessment not found") from exc
        except sqlite3.IntegrityError as exc:
            raise HTTPException(status_code=409, detail="concurrent update; retry") from exc
        record_audit(
            scoped, who, "item.update", resource_type="item", resource_id=item_id,
            detail={"version": record.version},
        )
        return record

    @app.delete("/api/items/{item_id}")
    def delete_item(item_id: str, who: Principal = Depends(require_admin)) -> dict[str, bool]:
        scoped = scoped_store(store, who)
        if not scoped.delete_item(item_id):
            raise HTTPException(status_code=404, detail="assessment not found")
        record_audit(scoped, who, "item.delete", resource_type="item", resource_id=item_id)
        return {"deleted": True}

    @app.get("/api/items/{item_id}/versions", response_model=list[ItemVersionInfo])
    def list_versions(item_id: str, who: Principal = Depends(require_viewer)) -> list[ItemVersionInfo]:
        scoped = scoped_store(store, who)
        if not scoped.item_exists(item_id):
            raise HTTPException(status_code=404, detail="assessment not found")
        return scoped.list_versions(item_id)

    @app.get("/api/items/{item_id}/diff", response_model=VersionDiff)
    def diff_versions(
        item_id: str,
        from_version: int | None = Query(default=None, ge=1),
        to_version: int | None = Query(default=None, ge=1),
        who: Principal = Depends(require_viewer),
    ) -> VersionDiff:
        scoped = scoped_store(store, who)
        versions = [v.version for v in scoped.list_versions(item_id)]
        if not versions:
            raise HTTPException(status_code=404, detail="assessment not found")
        if from_version is None and to_version is None:
            if len(versions) < 2:
                raise HTTPException(
                    status_code=400, detail="at least two versions are required for a diff"
                )
            from_version, to_version = versions[-2], versions[-1]
        elif from_version is None:
            if to_version not in versions:
                raise HTTPException(status_code=404, detail="assessment version not found")
            idx = versions.index(to_version)
            if idx == 0:
                raise HTTPException(status_code=400, detail="no earlier version to diff against")
            from_version = versions[idx - 1]
        elif to_version is None:
            if from_version not in versions:
                raise HTTPException(status_code=404, detail="assessment version not found")
            idx = versions.index(from_version)
            if idx == len(versions) - 1:
                raise HTTPException(status_code=400, detail="version is the latest; no later version to diff")
            to_version = versions[idx + 1]
        if from_version not in versions or to_version not in versions:
            raise HTTPException(status_code=404, detail="assessment version not found")
        if from_version == to_version:
            raise HTTPException(status_code=400, detail="from_version and to_version must differ")
        before = scoped.get_item(item_id, from_version)
        after = scoped.get_item(item_id, to_version)
        if before is None or after is None:  # defensive: versions listed above must resolve
            raise HTTPException(status_code=404, detail="assessment version not found")
        return VersionDiff(
            item_id=item_id,
            from_version=from_version,
            to_version=to_version,
            changes=diff_specs(before.spec, after.spec),
        )

    # -------------------------------------------------------------------- runs
    @app.post("/api/items/{item_id}/runs", response_model=None)
    def create_run(
        item_id: str,
        config: RunConfig,
        background: bool = Query(default=False),
        who: Principal = Depends(require_author),
    ) -> Any:
        scoped = scoped_store(store, who)
        if not scoped.item_exists(item_id):
            raise HTTPException(status_code=404, detail="assessment not found")
        enforce_run_quota(scoped, who)
        runner = MutationRunner(scoped, settings)
        if background:
            enforce_pending_job_quota(scoped, who, jobs)

            def work() -> RunReport:
                report = runner.run(item_id, config)
                record_audit(
                    scoped, who, "run.create", resource_type="run", resource_id=report.run_id,
                    detail={"item_id": item_id, "background": True},
                )
                return report

            try:
                job = jobs.submit(item_id, config, work, tenant_id=who.tenant_id)
            except JobQueueFullError as exc:
                raise HTTPException(
                    status_code=503,
                    detail="background job queue is full; retry later",
                    headers={"Retry-After": "5"},
                ) from exc
            return JSONResponse(status_code=202, content=job.model_dump(mode="json"))
        try:
            report = runner.run(item_id, config)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="assessment not found") from exc
        except GraderError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        record_audit(
            scoped, who, "run.create", resource_type="run", resource_id=report.run_id,
            detail={"item_id": item_id},
        )
        return report

    @app.get("/api/items/{item_id}/runs", response_model=list[RunSummary])
    def list_runs(
        item_id: str,
        limit: int | None = Query(default=None, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        who: Principal = Depends(require_viewer),
    ) -> list[RunSummary]:
        scoped = scoped_store(store, who)
        if not scoped.item_exists(item_id):
            raise HTTPException(status_code=404, detail="assessment not found")
        runs = scoped.list_runs(item_id)
        if limit is None and offset == 0:
            return runs
        return runs[offset:] if limit is None else runs[offset : offset + limit]

    @app.get("/api/runs/{run_id}", response_model=RunReport)
    def get_run(run_id: str, who: Principal = Depends(require_viewer)) -> RunReport:
        report = scoped_store(store, who).get_run(run_id)
        if report is None:
            raise HTTPException(status_code=404, detail="run not found")
        return report

    @app.delete("/api/runs/{run_id}")
    def delete_run(run_id: str, who: Principal = Depends(require_admin)) -> dict[str, bool]:
        scoped = scoped_store(store, who)
        if not scoped.delete_run(run_id):
            raise HTTPException(status_code=404, detail="run not found")
        record_audit(scoped, who, "run.delete", resource_type="run", resource_id=run_id)
        return {"deleted": True}

    @app.get("/api/runs/{run_id}/export")
    def export_run(
        run_id: str, format: str = Query(default="json", pattern="^(json|csv)$"),
        who: Principal = Depends(require_viewer),
    ) -> Response:
        scoped = scoped_store(store, who)
        report = scoped.get_run(run_id)
        if report is None:
            raise HTTPException(status_code=404, detail="run not found")
        record_audit(
            scoped, who, "run.export", resource_type="run", resource_id=run_id, detail={"format": format}
        )
        if format == "json":
            return Response(
                content=report.model_dump_json(indent=2),
                media_type="application/json",
                headers={"Content-Disposition": f'attachment; filename="{run_id}.json"'},
            )
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            ["signature", "family", "severity", "title", "expected", "observed", "explanation",
             "recommended_action", "label", "label_note", "labeled_by"]
        )
        for finding in report.findings:
            writer.writerow(
                [
                    csv_safe(finding.signature),
                    csv_safe(finding.family.value),
                    csv_safe(finding.severity.value),
                    csv_safe(finding.title),
                    csv_safe(finding.expected),
                    csv_safe(finding.observed),
                    csv_safe(finding.explanation),
                    csv_safe(finding.recommended_action),
                    csv_safe(finding.label or ""),
                    csv_safe(finding.label_note or ""),
                    csv_safe(finding.labeled_by or ""),
                ]
            )
        if not report.findings:
            writer.writerow(
                ["no_findings", "", "", "The run produced no defects", "", "", "", "", "", "", ""]
            )
        return Response(
            content=buffer.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{run_id}.csv"'},
        )

    # ---------------------------------------------------------------- findings
    @app.post("/api/findings/{finding_id}/label", response_model=Finding)
    def label_finding(
        finding_id: str, req: FindingLabelRequest, who: Principal = Depends(require_author)
    ) -> Finding:
        scoped = scoped_store(store, who)
        try:
            updated = scoped.label_finding(finding_id, req.label, req.note, labeled_by=who.subject)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="finding not found")
        record_audit(
            scoped, who, "finding.label", resource_type="finding", resource_id=finding_id,
            detail={"label": req.label},
        )
        return updated

    # -------------------------------------------------------------- regression
    @app.get("/api/items/{item_id}/regression", response_model=RegressionReport)
    def regression(
        item_id: str,
        base: str | None = Query(default=None),
        candidate: str | None = Query(default=None),
        who: Principal = Depends(require_viewer),
    ) -> RegressionReport:
        scoped = scoped_store(store, who)
        if not scoped.item_exists(item_id):
            raise HTTPException(status_code=404, detail="assessment not found")
        runs = scoped.list_runs(item_id)
        ids = [r.run_id for r in runs]
        if base is None and candidate is None:
            if len(runs) < 2:
                raise HTTPException(status_code=400, detail="at least two runs are required for a regression comparison")
            base, candidate = ids[-2], ids[-1]
        elif base is None:
            if candidate not in ids:
                raise HTTPException(status_code=404, detail="run not found for this assessment")
            idx = ids.index(candidate)
            if idx == 0:
                raise HTTPException(status_code=400, detail="candidate run has no earlier run to compare against")
            base = ids[idx - 1]
        elif candidate is None:
            if base not in ids:
                raise HTTPException(status_code=404, detail="run not found for this assessment")
            idx = ids.index(base)
            if idx == len(ids) - 1:
                raise HTTPException(status_code=400, detail="base run is the latest run; no later run to compare against")
            candidate = ids[idx + 1]
        known = set(ids)
        if base not in known or candidate not in known:
            raise HTTPException(status_code=404, detail="run not found for this assessment")
        if base == candidate:
            raise HTTPException(status_code=400, detail="base and candidate runs must differ")
        try:
            # Read-only: regression reports are derived, so a GET never writes.
            return build_regression(scoped, base, candidate)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # -------------------------------------------------------- metrics and audit
    @app.get("/api/metrics", response_model=LabelMetrics)
    def metrics(who: Principal = Depends(require_viewer)) -> LabelMetrics:
        return compute_label_metrics(scoped_store(store, who))

    @app.post("/api/audit", response_model=AuditReport)
    def audit(
        req: AuditRequest | None = None, who: Principal = Depends(require_author)
    ) -> AuditReport:
        scoped = scoped_store(store, who)
        request = req or AuditRequest()
        try:
            report = run_audit(scoped, settings, request.config, request.item_ids)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=f"assessment not found: {exc.args[0]}") from exc
        except GraderError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        record_audit(scoped, who, "audit.run", detail={"items": len(report.items)})
        return report
