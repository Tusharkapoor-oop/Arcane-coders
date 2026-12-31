"""Shared SQLite-backed sliding-window rate limiter for multi-worker deployments.

The in-memory :class:`amte.api.security.RateLimiter` is per process, so N uvicorn
workers multiply the configured allowance by N. Setting ``AMTE_RATE_LIMIT_BACKEND=db``
moves the window into the shared database (``rate_limits`` table, schema v5).
"""
from __future__ import annotations

import contextlib
import logging
import sqlite3
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)


class SqliteRateLimiter:
    """Thread-safe sliding-window limiter storing hit timestamps in SQLite."""

    def __init__(
        self,
        db_path: Path | str,
        limit_per_minute: int,
        window_seconds: float = 60.0,
        *,
        fail_open: bool = True,
    ) -> None:
        self._db_path = str(db_path)
        self.limit = max(0, int(limit_per_minute))
        self.window = float(window_seconds)
        self.fail_open = bool(fail_open)
        self._lock = threading.Lock()
        self._last_cleanup = 0.0

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 10000")
        return conn

    def check(self, client_key: str) -> float | None:
        """Record a request. Returns retry-after seconds when the client is limited."""
        if self.limit <= 0:
            return None
        now = time.time()
        cutoff = now - self.window
        with self._lock:
            try:
                conn = self._connect()
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    if now - self._last_cleanup >= self.window:
                        conn.execute("DELETE FROM rate_limits WHERE at <= ?", (cutoff,))
                        self._last_cleanup = now
                    row = conn.execute(
                        "SELECT COUNT(*) AS n, MIN(at) AS oldest FROM rate_limits "
                        "WHERE bucket = ? AND at > ?",
                        (client_key, cutoff),
                    ).fetchone()
                    count = int(row["n"]) if row is not None else 0
                    if count >= self.limit:
                        oldest = float(row["oldest"]) if row is not None and row["oldest"] else now
                        conn.execute("COMMIT")
                        return max(0.0, self.window - (now - oldest))
                    conn.execute(
                        "INSERT INTO rate_limits (bucket, at) VALUES (?, ?)", (client_key, now)
                    )
                    conn.execute("COMMIT")
                    return None
                except sqlite3.Error:
                    with contextlib.suppress(sqlite3.Error):
                        conn.execute("ROLLBACK")
                    raise
                finally:
                    conn.close()
            except sqlite3.Error:
                # Default is availability over strictness (auth and quotas still apply).
                # With fail_open=False a broken limiter denies traffic instead, returning
                # a retry-after so the middleware answers 429 rather than unlimited access.
                if self.fail_open:
                    logger.exception("shared rate limiter failed; allowing the request")
                    return None
                logger.exception("shared rate limiter failed; denying the request (fail closed)")
                return 1.0
