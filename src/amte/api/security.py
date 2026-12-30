"""HTTP hardening helpers: auth, rate limiting, origin checks, body cap, CSV safety."""
from __future__ import annotations

import hmac
import threading
import time
from collections import deque
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse

MAX_BODY_BYTES = 2_000_000
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'self'; object-src 'none'; style-src 'self'; img-src 'self' data:; "
        "script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; "
        "frame-ancestors 'none'"
    ),
}


def csv_safe(value: object) -> str:
    """Neutralise spreadsheet formula injection in exported CSV cells."""
    text = "" if value is None else str(value)
    # Spreadsheet formula neutralisation: leading control characters or a formula
    # sign after optional whitespace would still be evaluated by Excel.
    stripped = text.lstrip(" \t\r\n")
    if text[:1] in {"\t", "\r", "\n"} or stripped[:1] in {"=", "+", "-", "@", "\t", "\r", "\n"}:
        return "'" + text
    return text


# Backwards-compatible private alias used by older imports/tests.
_csv_safe = csv_safe


def presented_api_key(request: Request) -> str | None:
    """Read the API key from X-API-Key or an Authorization: Bearer header."""
    header_key = request.headers.get("x-api-key")
    if header_key and header_key.strip():
        return header_key.strip()
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        return token or None
    return None


class AuthPolicy:
    """Optional API-key authentication with separate read-only and write keys.

    * ``api_key``      - grants read and write access.
    * ``read_api_key`` - grants read (safe method) access only.
    * When neither is configured the API is open (local single-user default).
    * ``/api/health`` stays public so liveness probes keep working.
    """

    def __init__(self, write_key: str | None, read_key: str | None) -> None:
        self.write_key = (write_key or "").strip() or None
        self.read_key = (read_key or "").strip() or None

    @property
    def enabled(self) -> bool:
        return bool(self.write_key or self.read_key)

    def _allowed_keys(self, method: str) -> list[str]:
        if method.upper() in SAFE_METHODS:
            return [key for key in (self.write_key, self.read_key) if key]
        return [self.write_key] if self.write_key else []

    def check(self, request: Request) -> JSONResponse | None:
        path = request.url.path
        if path == "/api/health" or not (path == "/api" or path.startswith("/api/")):
            return None
        if not self.enabled:
            return None
        presented = presented_api_key(request)
        allowed = self._allowed_keys(request.method)
        if presented:
            # compare_digest rejects non-ASCII str values with TypeError, and HTTP
            # headers may carry arbitrary bytes; compare UTF-8 bytes instead.
            candidate = presented.encode("utf-8", "replace")
            if any(hmac.compare_digest(candidate, key.encode("utf-8", "replace")) for key in allowed):
                return None
        detail = "authentication required" if not presented else "invalid API key or insufficient scope"
        return JSONResponse(
            status_code=401,
            content={"detail": detail},
            headers={"WWW-Authenticate": "Bearer"},
        )


class RateLimiter:
    """Thread-safe fixed-window sliding limiter keyed by client identity."""

    def __init__(self, limit_per_minute: int, window_seconds: float = 60.0, max_clients: int = 10_000) -> None:
        self.limit = max(0, int(limit_per_minute))
        self.window = window_seconds
        self.max_clients = max_clients
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def check(self, client_key: str) -> float | None:
        """Record a request. Returns retry-after seconds when the client is limited."""
        if self.limit <= 0:
            return None
        now = time.monotonic()
        cutoff = now - self.window
        with self._lock:
            hits = self._hits.get(client_key)
            if hits is None:
                if len(self._hits) >= self.max_clients:
                    self._make_room(cutoff)
                hits = deque()
                self._hits[client_key] = hits
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= self.limit:
                return max(0.0, self.window - (now - hits[0]))
            hits.append(now)
        return None

    def _make_room(self, cutoff: float) -> None:
        """Drop expired buckets, then one oldest bucket.

        Clearing every bucket when the table is full would reset the limits of
        all active clients whenever a new identity appears.
        """
        stale = [key for key, bucket in self._hits.items() if not bucket or bucket[-1] <= cutoff]
        for key in stale:
            del self._hits[key]
        if len(self._hits) >= self.max_clients:
            self._hits.pop(next(iter(self._hits)), None)


def client_key(request: Request) -> str:
    """Client identity for rate limiting. Uses the socket peer, never spoofable headers."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def origin_allowed(request: Request) -> bool:
    """Reject cross-site browser writes (CSRF defence) based on Origin/Sec-Fetch-Site.

    Non-browser clients (no Origin header) are unaffected; API-key auth is the
    primary control and this is defence in depth for cookie/browser contexts.
    """
    if request.method.upper() in SAFE_METHODS:
        return True
    if request.headers.get("sec-fetch-site", "").strip().lower() == "cross-site":
        return False
    origin = request.headers.get("origin")
    if origin is None:
        return True
    if origin.strip().lower() == "null":
        return False
    host = request.headers.get("host", "").strip().lower()
    parsed = urlsplit(origin.strip())
    if parsed.scheme not in {"http", "https"} or not host:
        return False
    return parsed.netloc.lower() == host


def _is_private_path(path: str) -> bool:
    return (
        path == "/api"
        or path.startswith("/api/")
        or path == "/auth"
        or path.startswith("/auth/")
        or path == "/metrics"
    )


def apply_security_headers(response, path: str, https: bool = False) -> None:
    for key, value in SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)
    if https:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if _is_private_path(path):
        response.headers.setdefault("Cache-Control", "no-store")
