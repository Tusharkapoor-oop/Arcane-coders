"""Durable background-job journal (mixin for :class:`amte.store.Store`)."""
from __future__ import annotations

import sqlite3
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING

from amte.dbutil import utc_now
from amte.schemas import JobInfo

ACTIVE_JOB_STATUSES = ("queued", "running")
_JOB_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")


class JobsMixin:
    """Persist job status transitions so clients can query them across restarts."""

    tenant_id: str

    if TYPE_CHECKING:

        def _conn(self) -> AbstractContextManager[sqlite3.Connection]: ...

    @staticmethod
    def _job_from_row(row: sqlite3.Row) -> JobInfo:
        return JobInfo(
            job_id=row["job_id"],
            status=row["status"],
            tenant_id=row["tenant_id"],
            item_id=row["item_id"],
            grader_profile=row["grader_profile"],
            run_id=row["run_id"],
            error=row["error"],
            created_at=row["created_at"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
        )

    def save_job(self, job: JobInfo) -> None:
        """Insert or update a job row (status transitions are monotonic updates)."""
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO jobs (job_id, tenant_id, item_id, status, grader_profile, run_id, error, "
                "created_at, started_at, finished_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(job_id) DO UPDATE SET status = excluded.status, run_id = excluded.run_id, "
                "error = excluded.error, started_at = excluded.started_at, finished_at = excluded.finished_at",
                (
                    job.job_id,
                    job.tenant_id,
                    job.item_id,
                    job.status,
                    job.grader_profile,
                    job.run_id,
                    job.error,
                    job.created_at,
                    job.started_at,
                    job.finished_at,
                ),
            )

    def get_job(self, job_id: str, *, tenant_id: str | None = None) -> JobInfo | None:
        """Fetch one job; ``tenant_id=None`` looks across tenants (ids are globally unique)."""
        with self._conn() as conn:
            if tenant_id is None:
                row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM jobs WHERE job_id = ? AND tenant_id = ?", (job_id, tenant_id)
                ).fetchone()
        return self._job_from_row(row) if row is not None else None

    def list_jobs(self, *, tenant_id: str | None = None, limit: int = 200) -> list[JobInfo]:
        """Return the most recent ``limit`` jobs (optionally tenant-scoped), oldest first."""
        safe_limit = max(1, min(int(limit), 1000))
        # The outer query runs against a derived table, which does not expose
        # SQLite's implicit rowid, so carry it through as an explicit column.
        with self._conn() as conn:
            if tenant_id is None:
                rows = conn.execute(
                    "SELECT * FROM (SELECT *, rowid AS _rid FROM jobs "
                    "ORDER BY created_at DESC, rowid DESC LIMIT ?) ORDER BY created_at ASC, _rid ASC",
                    (safe_limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM (SELECT *, rowid AS _rid FROM jobs WHERE tenant_id = ? "
                    "ORDER BY created_at DESC, rowid DESC LIMIT ?) ORDER BY created_at ASC, _rid ASC",
                    (tenant_id, safe_limit),
                ).fetchall()
        return [self._job_from_row(row) for row in rows]

    def fail_stale_jobs(self, error: str = "interrupted by server restart") -> int:
        """Mark jobs left queued/running by a previous process as failed (all tenants)."""
        now = utc_now()
        with self._conn() as conn:
            cursor = conn.execute(
                "UPDATE jobs SET status = 'failed', error = ?, finished_at = ? "
                "WHERE status IN ('queued', 'running')",
                (error[:200], now),
            )
            return int(cursor.rowcount or 0)

    def count_jobs_by_status(self) -> dict[str, int]:
        counts = {status: 0 for status in _JOB_STATUSES}
        with self._conn() as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status").fetchall()
        for row in rows:
            counts[str(row["status"])] = int(row["n"])
        return counts
