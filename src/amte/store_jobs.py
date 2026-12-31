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
            cancel_requested=bool(row["cancel_requested"]),
        )

    def save_job(self, job: JobInfo) -> None:
        """Insert or update a job row (status transitions are monotonic updates)."""
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO jobs (job_id, tenant_id, item_id, status, grader_profile, run_id, error, "
                "created_at, started_at, finished_at, cancel_requested) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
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
                    1 if job.cancel_requested else 0,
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

    # ------------------------------------------------- cross-process control
    def start_job(self, job_id: str) -> bool:
        """Atomically claim a queued job; False when cancelled/finished meanwhile."""
        with self._conn() as conn:
            cursor = conn.execute(
                "UPDATE jobs SET status = 'running', started_at = ? "
                "WHERE job_id = ? AND status = 'queued' AND cancel_requested = 0",
                (utc_now(), job_id),
            )
            return int(cursor.rowcount or 0) > 0

    def job_cancel_requested(self, job_id: str) -> bool:
        """True when another worker/process requested cancellation for this job."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT cancel_requested FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        return bool(row is not None and int(row["cancel_requested"]) == 1)

    def request_job_cancel(self, job_id: str, *, tenant_id: str | None = None) -> JobInfo | None:
        """Persist a cancellation request. Queued jobs cancel now; running jobs are flagged."""
        now = utc_now()
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if tenant_id is None:
                row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM jobs WHERE job_id = ? AND tenant_id = ?", (job_id, tenant_id)
                ).fetchone()
            if row is None:
                return None
            if row["status"] == "queued":
                conn.execute(
                    "UPDATE jobs SET status = 'cancelled', error = 'cancelled by request', "
                    "finished_at = ?, cancel_requested = 1, cancel_requested_at = ? WHERE job_id = ?",
                    (now, now, job_id),
                )
            elif row["status"] == "running" and int(row["cancel_requested"]) == 0:
                conn.execute(
                    "UPDATE jobs SET cancel_requested = 1, cancel_requested_at = ? WHERE job_id = ?",
                    (now, job_id),
                )
            updated = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            return self._job_from_row(updated) if updated is not None else None

    def fail_stale_jobs(self, error: str = "interrupted by server restart") -> int:
        """Resolve jobs left active by a previous process (all tenants)."""
        now = utc_now()
        with self._conn() as conn:
            cancelled = conn.execute(
                "UPDATE jobs SET status = 'cancelled', error = 'cancelled by request', finished_at = ? "
                "WHERE status IN ('queued', 'running') AND cancel_requested = 1",
                (now,),
            ).rowcount
            failed = conn.execute(
                "UPDATE jobs SET status = 'failed', error = ?, finished_at = ? "
                "WHERE status IN ('queued', 'running')",
                (error[:200], now),
            ).rowcount
            return int(cancelled or 0) + int(failed or 0)

    def count_jobs_by_status(self) -> dict[str, int]:
        counts = {status: 0 for status in _JOB_STATUSES}
        with self._conn() as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status").fetchall()
        for row in rows:
            counts[str(row["status"])] = int(row["n"])
        return counts
