"""Bounded, durable background execution of mutation runs for the HTTP API."""
from __future__ import annotations

import contextvars
import logging
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as futures_wait
from typing import Protocol

from amte.grading.base import GraderError
from amte.schemas import JobInfo, RunConfig, RunReport
from amte.store import Store, utc_now

logger = logging.getLogger(__name__)
ACTIVE_STATUSES = {"queued", "running"}
TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}


class _Cancellable(Protocol):
    def is_set(self) -> bool: ...


class _DbCancelFlag:
    """Local cancel event plus a throttled database poll (cross-process cancel)."""

    _DB_POLL_SECONDS = 0.2

    def __init__(self, event: threading.Event, store: Store | None, job_id: str) -> None:
        self._event = event
        self._store = store
        self._job_id = job_id
        self._next_poll = 0.0
        self._db_cancelled = False

    def is_set(self) -> bool:
        if self._event.is_set() or self._db_cancelled:
            return True
        if self._store is None:
            return False
        now = time.monotonic()
        if now < self._next_poll:
            return False
        self._next_poll = now + self._DB_POLL_SECONDS
        try:
            if self._store.job_cancel_requested(self._job_id):
                self._db_cancelled = True
                self._event.set()
                return True
        except Exception:  # noqa: BLE001 - a cancel poll must never crash a run
            logger.exception("could not poll cancel flag for job %s", self._job_id)
        return False


# Cooperative cancellation: the worker thread sets this context variable before
# invoking the job's work callable; the runner checks ``cancel_requested()``
# between mutation cases and aborts with ``RunCancelled``.
_cancel_event: contextvars.ContextVar[_Cancellable | None] = contextvars.ContextVar(
    "amte_job_cancel", default=None
)


def cancel_requested() -> bool:
    """True when the run executing on this thread has been cancelled."""
    flag = _cancel_event.get()
    return flag is not None and flag.is_set()


class RunCancelled(Exception):
    """Raised inside a running job when the caller cancelled it."""


class JobQueueFullError(RuntimeError):
    """Raised when a background job cannot be accepted (queue full or shutting down)."""


class JobManager:
    """Run mutation jobs on a bounded thread pool with an optional durable journal.

    When ``store`` is supplied every status transition is persisted to the
    ``jobs`` table, so job status survives process restarts and remains
    queryable by clients. Jobs left ``queued``/``running`` by a previous process
    are marked failed by :meth:`recover_interrupted` at startup. Cancellation is
    cooperative: queued jobs are cancelled immediately, running jobs stop at
    the next mutation-case boundary.
    """

    def __init__(
        self,
        max_workers: int = 4,
        max_retained: int = 200,
        max_pending: int = 64,
        store: Store | None = None,
    ) -> None:
        self._pool = ThreadPoolExecutor(
            max_workers=max(1, int(max_workers)), thread_name_prefix="amte-job"
        )
        self._lock = threading.Lock()
        self._jobs: OrderedDict[str, JobInfo] = OrderedDict()
        self._events: dict[str, threading.Event] = {}
        self._futures: dict[str, Future[None]] = {}
        self._store = store
        self._max_retained = max(1, int(max_retained))
        self._max_pending = max(1, int(max_pending))
        self._closed = False

    # ------------------------------------------------------------ journal I/O
    def _persist(self, info: JobInfo) -> None:
        if self._store is None:
            return
        try:
            self._store.save_job(info)
        except Exception:  # noqa: BLE001 - the journal must never break job execution
            logger.exception("could not persist job %s", info.job_id)

    def recover_interrupted(self) -> int:
        """Mark jobs left active by a previous process as failed. Returns the count."""
        if self._store is None:
            return 0
        try:
            count = self._store.fail_stale_jobs()
        except Exception:  # noqa: BLE001 - startup must not fail on journal issues
            logger.exception("could not recover interrupted jobs")
            return 0
        if count:
            logger.warning("marked %d interrupted background job(s) as failed", count)
        return count

    # --------------------------------------------------------------- lifecycle
    def submit(
        self,
        item_id: str,
        config: RunConfig,
        work: Callable[[], RunReport],
        *,
        tenant_id: str = "default",
    ) -> JobInfo:
        job_id = "job_" + uuid.uuid4().hex[:12]
        info = JobInfo(
            job_id=job_id,
            status="queued",
            tenant_id=tenant_id,
            item_id=item_id,
            grader_profile=config.grader_profile,
            created_at=utc_now(),
        )
        event = threading.Event()
        with self._lock:
            if self._closed:
                raise JobQueueFullError("job manager is shut down")
            pending = sum(1 for job in self._jobs.values() if job.status in ACTIVE_STATUSES)
            if pending >= self._max_pending:
                raise JobQueueFullError("background job queue is full")
            self._jobs[job_id] = info
            self._events[job_id] = event
            self._persist(info)
            while len(self._jobs) > self._max_retained:
                oldest = next(iter(self._jobs))
                if self._jobs[oldest].status in ACTIVE_STATUSES:
                    break
                self._jobs.pop(oldest, None)
                self._events.pop(oldest, None)
                self._futures.pop(oldest, None)
            try:
                self._futures[job_id] = self._pool.submit(self._run, job_id, item_id, work, event)
            except RuntimeError as exc:
                self._jobs.pop(job_id, None)
                self._events.pop(job_id, None)
                raise JobQueueFullError("job manager is shut down") from exc
        return info

    def _update(self, job_id: str, **fields) -> JobInfo | None:
        with self._lock:
            current = self._jobs.get(job_id)
            if current is None:
                return None
            updated = current.model_copy(update=fields)
            self._jobs[job_id] = updated
            self._persist(updated)
            if updated.status not in ACTIVE_STATUSES:
                self._events.pop(job_id, None)
                self._futures.pop(job_id, None)
            return updated

    def _run(
        self, job_id: str, item_id: str, work: Callable[[], RunReport], event: threading.Event
    ) -> None:
        with self._lock:
            current = self._jobs.get(job_id)
            if current is None or current.status != "queued" or event.is_set():
                return  # cancelled before it ever started
            if self._store is not None and not self._store.start_job(job_id):
                # Another worker/process cancelled the job before it was claimed.
                stored = self._store.get_job(job_id)
                if stored is not None:
                    self._jobs[job_id] = stored
                self._events.pop(job_id, None)
                self._futures.pop(job_id, None)
                return
            started = utc_now()
            self._jobs[job_id] = current.model_copy(
                update={"status": "running", "started_at": started}
            )
        flag = _DbCancelFlag(event, self._store, job_id)
        token = _cancel_event.set(flag)
        try:
            report = work()
            if flag.is_set():
                raise RunCancelled()
        except RunCancelled:
            self._update(
                job_id,
                status="cancelled",
                error="cancelled by request",
                finished_at=utc_now(),
                cancel_requested=True,
            )
        except GraderError as exc:
            self._update(job_id, status="failed", error=str(exc), finished_at=utc_now())
        except KeyError:
            self._update(job_id, status="failed", error="assessment not found", finished_at=utc_now())
        except Exception:  # noqa: BLE001 - background job must record failure, not crash
            logger.exception("background mutation run failed for item %s", item_id)
            self._update(
                job_id,
                status="failed",
                error="internal error while running mutations",
                finished_at=utc_now(),
            )
        else:
            self._update(
                job_id,
                status="succeeded",
                run_id=report.run_id,
                finished_at=utc_now(),
            )
        finally:
            _cancel_event.reset(token)

    def cancel(self, job_id: str, *, tenant_id: str | None = None) -> JobInfo | None:
        """Request cancellation. Returns the latest known job state, or None if unknown.

        Queued jobs become ``cancelled`` immediately; running jobs are flagged in
        the database and signalled locally, then transition to ``cancelled`` at
        the next case boundary. With a durable journal any worker/process can
        request cancellation of another worker's job.
        """
        with self._lock:
            info = self._jobs.get(job_id)
            if info is not None:
                if tenant_id is not None and info.tenant_id != tenant_id:
                    return None
                if info.status not in ACTIVE_STATUSES:
                    return info.model_copy()
                event = self._events.get(job_id)
                if event is not None:
                    event.set()
                if self._store is None:
                    if info.status == "queued":
                        updated = info.model_copy(
                            update={
                                "status": "cancelled",
                                "error": "cancelled by request",
                                "finished_at": utc_now(),
                                "cancel_requested": True,
                            }
                        )
                        self._jobs[job_id] = updated
                        self._events.pop(job_id, None)
                        return updated.model_copy()
                    return info.model_copy()
                stored = self._store.request_job_cancel(job_id, tenant_id=tenant_id)
                if stored is None:
                    return None
                self._jobs[job_id] = stored
                if stored.status not in ACTIVE_STATUSES:
                    self._events.pop(job_id, None)
                    self._futures.pop(job_id, None)
                return stored.model_copy()
        if self._store is None:
            return None
        return self._store.request_job_cancel(job_id, tenant_id=tenant_id)

    def get(self, job_id: str, *, tenant_id: str | None = None) -> JobInfo | None:
        with self._lock:
            info = self._jobs.get(job_id)
            if info is not None:
                if tenant_id is not None and info.tenant_id != tenant_id:
                    return None
                return info.model_copy()
        if self._store is not None:
            try:
                return self._store.get_job(job_id, tenant_id=tenant_id)
            except Exception:  # noqa: BLE001 - degrade to unknown on journal errors
                logger.exception("could not read job %s from the journal", job_id)
        return None

    def list_jobs(self, *, tenant_id: str | None = None) -> list[JobInfo]:
        with self._lock:
            memory = [
                info.model_copy()
                for info in self._jobs.values()
                if tenant_id is None or info.tenant_id == tenant_id
            ]
        if self._store is None:
            return memory
        try:
            stored = self._store.list_jobs(tenant_id=tenant_id, limit=self._max_retained)
        except Exception:  # noqa: BLE001 - memory view still answers
            logger.exception("could not list jobs from the journal")
            return memory
        merged = {job.job_id: job for job in stored}
        for job in memory:
            merged[job.job_id] = job
        return sorted(merged.values(), key=lambda j: (j.created_at, j.job_id))

    def shutdown(self, timeout: float = 5.0) -> None:
        """Stop accepting work, cancel queued jobs and briefly drain running ones."""
        if self._closed:
            return
        self._closed = True
        with self._lock:
            futures = list(self._futures.values())
            for job_id, info in list(self._jobs.items()):
                if info.status == "queued":
                    event = self._events.get(job_id)
                    if event is not None:
                        event.set()
                    updated = info.model_copy(
                        update={
                            "status": "cancelled",
                            "error": "cancelled by server shutdown",
                            "finished_at": utc_now(),
                        }
                    )
                    self._jobs[job_id] = updated
                    self._persist(updated)
        self._pool.shutdown(wait=False, cancel_futures=True)
        if timeout and timeout > 0 and futures:
            futures_wait(futures, timeout=timeout)
        with self._lock:
            for job_id, info in list(self._jobs.items()):
                if info.status == "running":
                    updated = info.model_copy(
                        update={
                            "status": "failed",
                            "error": "interrupted by server shutdown",
                            "finished_at": utc_now(),
                        }
                    )
                    self._jobs[job_id] = updated
                    self._persist(updated)
