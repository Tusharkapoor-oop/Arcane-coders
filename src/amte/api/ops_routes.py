"""Operational routes: health, readiness, Prometheus metrics and background jobs."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.responses import JSONResponse

from amte import __version__
from amte.api.deps import record_audit, require_author, require_viewer, scoped_store
from amte.auth import Principal
from amte.config import Settings
from amte.engine.jobs import JobManager
from amte.observability import Metrics
from amte.schemas import JobInfo
from amte.store import Store


def register_ops_routes(
    app: FastAPI,
    *,
    store: Store,
    settings: Settings,
    jobs: JobManager,
    metrics: Metrics,
) -> None:
    # ------------------------------------------------------------- diagnostics
    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "AMTE", "version": __version__}

    @app.get("/api/ready")
    def ready() -> JSONResponse:
        """Readiness probe: the database must accept queries and report a schema version."""
        try:
            ok = store.ping()
            schema_version = store.schema_version() if ok else None
        except Exception:  # noqa: BLE001 - a readiness probe must answer, never raise
            ok = False
            schema_version = None
        if not ok:
            return JSONResponse(
                status_code=503,
                content={"status": "not_ready", "checks": {"database": "error"}},
            )
        return JSONResponse(
            status_code=200,
            content={"status": "ready", "checks": {"database": "ok"}, "schema_version": schema_version},
        )

    if settings.metrics_enabled:

        @app.get("/metrics", include_in_schema=False)
        def prometheus_metrics() -> Response:
            """Aggregate-only Prometheus metrics (no tenant identifiers or secrets)."""
            try:
                counts = store.global_counts()
                job_statuses = store.count_jobs_by_status()
            except Exception:  # noqa: BLE001 - scrape must still return process metrics
                counts, job_statuses = None, None
            body = metrics.render(version=__version__, counts=counts, job_statuses=job_statuses)
            return Response(content=body, media_type="text/plain; version=0.0.4; charset=utf-8")

    # -------------------------------------------------------------------- jobs
    @app.get("/api/jobs", response_model=list[JobInfo])
    def list_jobs(who: Principal = Depends(require_viewer)) -> list[JobInfo]:
        return jobs.list_jobs(tenant_id=who.tenant_id)

    @app.get("/api/jobs/{job_id}", response_model=JobInfo)
    def get_job(job_id: str, who: Principal = Depends(require_viewer)) -> JobInfo:
        job = jobs.get(job_id, tenant_id=who.tenant_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        return job

    @app.delete("/api/jobs/{job_id}", response_model=JobInfo)
    def cancel_job(job_id: str, who: Principal = Depends(require_author)) -> JobInfo:
        """Cancel a queued or running background job (cooperative for running jobs)."""
        job = jobs.cancel(job_id, tenant_id=who.tenant_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        record_audit(
            scoped_store(store, who),
            who,
            "job.cancel",
            resource_type="job",
            resource_id=job_id,
            detail={"status": job.status},
        )
        return job
