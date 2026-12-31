"""Request correlation, structured access logging and Prometheus metrics."""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from collections import defaultdict
from typing import Any

REQUEST_ID_HEADER = "X-Request-ID"
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,64}$")

_access_logger = logging.getLogger("amte.access")

# Upper bounds (seconds) for the Prometheus request-duration histogram.
_DURATION_BUCKETS: tuple[float, ...] = (
    0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0,
)


def clean_request_id(candidate: str | None) -> str:
    """Accept a well-formed inbound correlation id, otherwise generate a fresh one."""
    if candidate and _REQUEST_ID_RE.match(candidate):
        return candidate
    return uuid.uuid4().hex


def _label(value: str) -> str:
    """Escape a Prometheus label value."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class Metrics:
    """Thread-safe in-process request counters rendered in Prometheus text format."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: dict[tuple[str, str], int] = defaultdict(int)
        self._duration_sum = 0.0
        self._duration_count = 0
        self._buckets: list[int] = [0] * len(_DURATION_BUCKETS)
        self._started = time.time()

    def observe(self, method: str, status: int, duration_seconds: float) -> None:
        duration = max(0.0, float(duration_seconds))
        with self._lock:
            self._requests[(str(method).upper()[:8], str(int(status)))] += 1
            self._duration_sum += duration
            self._duration_count += 1
            for index, bound in enumerate(_DURATION_BUCKETS):
                if duration <= bound:
                    self._buckets[index] += 1
                    break

    def render(
        self,
        *,
        version: str,
        counts: dict[str, int] | None = None,
        job_statuses: dict[str, int] | None = None,
    ) -> str:
        """Prometheus text exposition 0.0.4. Aggregate-only: no tenant identifiers."""
        with self._lock:
            requests = sorted(self._requests.items())
            duration_sum = self._duration_sum
            duration_count = self._duration_count
            buckets = list(self._buckets)
        lines = [
            "# HELP amte_info Build information.",
            "# TYPE amte_info gauge",
            f'amte_info{{version="{_label(version)}"}} 1',
            "# HELP amte_uptime_seconds Seconds since this process started.",
            "# TYPE amte_uptime_seconds gauge",
            f"amte_uptime_seconds {time.time() - self._started:.3f}",
            "# HELP amte_http_requests_total HTTP requests handled.",
            "# TYPE amte_http_requests_total counter",
        ]
        for (method, status), count in requests:
            lines.append(
                f'amte_http_requests_total{{method="{_label(method)}",status="{_label(status)}"}} {count}'
            )
        lines += [
            "# HELP amte_http_request_duration_seconds HTTP request handling time.",
            "# TYPE amte_http_request_duration_seconds histogram",
        ]
        cumulative = 0
        for bound, count in zip(_DURATION_BUCKETS, buckets, strict=True):
            cumulative += count
            lines.append(
                f'amte_http_request_duration_seconds_bucket{{le="{bound:g}"}} {cumulative}'
            )
        lines += [
            f'amte_http_request_duration_seconds_bucket{{le="+Inf"}} {duration_count}',
            f"amte_http_request_duration_seconds_sum {duration_sum:.6f}",
            f"amte_http_request_duration_seconds_count {duration_count}",
        ]
        if counts:
            lines += [
                "# HELP amte_db_rows Row count per table across all tenants.",
                "# TYPE amte_db_rows gauge",
            ]
            for table in sorted(counts):
                lines.append(f'amte_db_rows{{table="{_label(table)}"}} {int(counts[table])}')
        if job_statuses is not None:
            lines += [
                "# HELP amte_jobs Journaled background jobs by terminal/active status.",
                "# TYPE amte_jobs gauge",
            ]
            for status in sorted(job_statuses):
                lines.append(f'amte_jobs{{status="{_label(status)}"}} {int(job_statuses[status])}')
        return "\n".join(lines) + "\n"


def _clean_log_text(value: str, limit: int = 512) -> str:
    """Replace control characters so a crafted path cannot forge access-log lines."""
    cleaned = "".join(ch if ch >= " " and ch != "\x7f" else "?" for ch in str(value))
    return cleaned[:limit]


def log_access(
    *,
    request_id: str,
    method: str,
    path: str,
    status: int,
    duration_ms: float,
    tenant_id: str | None = None,
    role: str | None = None,
    auth_method: str | None = None,
    client: str | None = None,
    json_logs: bool = False,
) -> None:
    """Emit one access-log line per request. Never logs query strings or headers."""
    path = _clean_log_text(path)
    if json_logs:
        record: dict[str, Any] = {
            "event": "http_request",
            "request_id": request_id,
            "method": method,
            "path": path,
            "status": status,
            "duration_ms": round(duration_ms, 2),
            "tenant_id": tenant_id,
            "role": role,
            "auth_method": auth_method,
            "client": client,
        }
        _access_logger.info(json.dumps(record, separators=(",", ":"), ensure_ascii=True))
        return
    _access_logger.info(
        "request_id=%s method=%s path=%s status=%d duration_ms=%.1f tenant=%s role=%s auth=%s client=%s",
        request_id,
        method,
        path,
        status,
        duration_ms,
        tenant_id or "-",
        role or "-",
        auth_method or "-",
        client or "-",
    )
