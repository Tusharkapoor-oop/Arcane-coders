"""AMTE HTTP API and static frontend host."""
from __future__ import annotations

import logging
import math
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from amte import __version__
from amte.api.admin_routes import register_admin_routes
from amte.api.auth_routes import register_auth_routes
from amte.api.idempotency import IdempotencyMiddleware
from amte.api.identity import IdentityResolver
from amte.api.ops_routes import register_ops_routes
from amte.api.ratelimit import SqliteRateLimiter
from amte.api.routes import register_routes
from amte.api.security import (
    MAX_BODY_BYTES,
    SECURITY_HEADERS,
    RateLimiter,
    _csv_safe,
    apply_security_headers,
    client_key,
    origin_allowed,
)
from amte.auth import Denial
from amte.config import Settings
from amte.engine.jobs import JobManager
from amte.observability import REQUEST_ID_HEADER, Metrics, clean_request_id, log_access
from amte.session import SessionManager
from amte.store import Store

__all__ = ["MAX_BODY_BYTES", "SECURITY_HEADERS", "_csv_safe", "create_app"]

logger = logging.getLogger(__name__)


def _safe_validation_value(value: Any) -> Any:
    """Make validation errors JSON-safe (NaN/Infinity and lone surrogates crash JSONResponse)."""
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {_safe_validation_value(k): _safe_validation_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_validation_value(v) for v in value]
    return value


class BodySizeLimitMiddleware:
    """ASGI middleware enforcing a hard request-body cap, including chunked uploads."""

    def __init__(self, app, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope.get("method") not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return
        for key, value in scope.get("headers", []):
            if key == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    await self._reject(send)
                    return
                if declared > self.max_bytes:
                    await self._reject(send)
                    return
        chunks: list[bytes] = []
        received = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            received += len(chunk)
            if received > self.max_bytes:
                await self._reject(send)
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        body = b"".join(chunks)
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        await self.app(scope, replay, send)

    @staticmethod
    async def _reject(send) -> None:
        payload = b'{"detail":"request body too large"}'
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(payload)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": payload})


def _error_response(status: int, detail: str, *, path: str, headers: dict[str, str] | None = None) -> JSONResponse:
    response = JSONResponse(status_code=status, content={"detail": detail}, headers=headers)
    apply_security_headers(response, path)
    return response


def _build_rate_limiter(settings: Settings) -> RateLimiter | SqliteRateLimiter:
    backend = (settings.rate_limit_backend or "memory").strip().lower()
    if backend == "db":
        return SqliteRateLimiter(
            settings.db_path,
            settings.rate_limit_per_minute,
            fail_open=settings.rate_limit_fail_open,
        )
    if backend != "memory":
        raise ValueError("AMTE_RATE_LIMIT_BACKEND must be 'memory' or 'db'")
    return RateLimiter(settings.rate_limit_per_minute)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    if settings.is_production and not settings.auth_configured:
        # Fail closed: a production deployment must authenticate every caller.
        raise RuntimeError(
            "AMTE_ENV=production requires authentication: set AMTE_API_KEY / AMTE_READ_API_KEY "
            "or configure OIDC (AMTE_OIDC_ISSUER + AMTE_OIDC_JWKS_URL/AMTE_OIDC_JWKS_JSON)"
        )
    if settings.is_production and settings.oidc_login_configured and (
        not settings.session_secret or len(settings.session_secret) < 32
    ):
        raise RuntimeError(
            "AMTE_ENV=production requires AMTE_SESSION_SECRET (32+ chars) for OIDC browser sessions"
        )
    if settings.is_production and (settings.oidc_allow_insecure or settings.llm_allow_insecure):
        raise RuntimeError(
            "AMTE_ENV=production forbids AMTE_OIDC_ALLOW_INSECURE and AMTE_LLM_ALLOW_INSECURE; "
            "serve OIDC and LLM endpoints over HTTPS"
        )
    if (settings.sandbox_mode or "local").strip().lower() not in {"local", "docker"}:
        raise ValueError("AMTE_SANDBOX_MODE must be 'local' or 'docker'")
    if (settings.rate_limit_backend or "memory").strip().lower() not in {"memory", "db"}:
        raise ValueError("AMTE_RATE_LIMIT_BACKEND must be 'memory' or 'db'")
    store = Store(settings.db_path, audit_key=settings.audit_key)
    jobs = JobManager(
        max_workers=settings.max_concurrent_runs,
        max_pending=settings.max_pending_jobs,
        store=store,
    )
    sessions = SessionManager.from_settings(settings, store=store)
    identity = IdentityResolver(settings, store, sessions=sessions)
    limiter = _build_rate_limiter(settings)
    metrics = Metrics()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        jobs.recover_interrupted()
        try:
            yield
        finally:
            jobs.shutdown(timeout=settings.shutdown_grace_seconds)

    app = FastAPI(
        title="AMTE API",
        version=__version__,
        description="Assessment Mutation Testing Engine - pre-deployment robustness testing for assessments.",
        # Schema/docs are exposed only when explicitly enabled (AMTE_EXPOSE_DOCS=1).
        docs_url="/api/docs" if settings.expose_docs else None,
        openapi_url="/api/openapi.json" if settings.expose_docs else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.store = store
    app.state.jobs = jobs
    app.state.identity = identity
    app.state.metrics = metrics
    app.state.sessions = sessions
    # Middleware is LIFO: the security middleware registered below is outermost,
    # then the body-size cap, then idempotency (which needs the principal and a
    # bounded body), then the routes.
    app.add_middleware(IdempotencyMiddleware, store=store)
    # Added before the HTTP security middleware so security headers also cover
    # bodies rejected by the limiter.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=MAX_BODY_BYTES)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default handler echoes the raw input. Raw JSON tokens such as
        # NaN or a lone surrogate then make JSONResponse.render crash with a 500.
        detail = _safe_validation_value(jsonable_encoder(exc.errors()))
        response = JSONResponse(status_code=422, content={"detail": detail})
        apply_security_headers(response, _request.url.path)
        return response

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        started = time.perf_counter()
        request_id = clean_request_id(request.headers.get("x-request-id"))
        request.state.request_id = request_id
        original_path = str(request.scope.get("path") or "")
        api_alias = original_path == "/api/v1" or original_path.startswith("/api/v1/")
        if api_alias:
            # Stable versioned alias: /api/v1/... is served by the /api/... routes.
            rewritten = "/api" + original_path[len("/api/v1") :]
            request.scope["path"] = rewritten
            request.scope["raw_path"] = rewritten.encode("ascii", "replace")
        path = str(request.scope.get("path") or "")
        try:
            # Security checks share the error boundary: a malformed header or
            # unexpected failure must yield a safe JSON error, not a raw 500.
            is_api = path == "/api" or path.startswith("/api/")
            is_auth = path == "/auth" or path.startswith("/auth/")
            is_metrics = path == "/metrics"
            if (is_api or is_auth or is_metrics) and not origin_allowed(request):
                response: Any = _error_response(403, "cross-site request blocked", path=path)
            elif is_api or is_auth or is_metrics:
                retry_after = limiter.check(client_key(request))
                if retry_after is not None:
                    response = _error_response(
                        429,
                        "rate limit exceeded; retry later",
                        path=path,
                        headers={"Retry-After": str(max(1, int(math.ceil(retry_after))))},
                    )
                elif is_api or is_metrics:
                    # /metrics exposes cross-tenant aggregate counts, so it follows
                    # the same authentication decision as the API when auth is on.
                    decision = identity.resolve(request)
                    if isinstance(decision, Denial):
                        response = JSONResponse(
                            status_code=decision.status,
                            content={"detail": decision.detail},
                            headers=decision.headers or None,
                        )
                        apply_security_headers(response, path)
                    else:
                        request.state.principal = decision
                        response = await call_next(request)
                else:
                    # Login endpoints stay reachable without a session; they are
                    # still rate-limited and origin-checked above.
                    response = await call_next(request)
            else:
                response = await call_next(request)
        except sqlite3.Error:
            logger.exception("database error while handling %s %s", request.method, path)
            response = _error_response(503, "database temporarily unavailable", path=path)
        except Exception:  # noqa: BLE001 - never leak a traceback or plain-text 500
            logger.exception("unhandled error while handling %s %s", request.method, path)
            response = _error_response(500, "internal server error", path=path)
        https = str(request.scope.get("scheme") or "").lower() == "https"
        apply_security_headers(response, path, https=https)
        response.headers.setdefault(REQUEST_ID_HEADER, request_id)
        if api_alias:
            response.headers.setdefault("X-API-Version", "v1")
        elapsed = time.perf_counter() - started
        principal = getattr(request.state, "principal", None)
        role = getattr(principal, "role", None)
        log_access(
            request_id=request_id,
            method=request.method,
            path=path,
            status=response.status_code,
            duration_ms=elapsed * 1000.0,
            tenant_id=getattr(principal, "tenant_id", None),
            role=getattr(role, "value", None) if role is not None else None,
            auth_method=getattr(principal, "method", None),
            client=client_key(request),
            json_logs=settings.log_json,
        )
        metrics.observe(request.method, response.status_code, elapsed)
        return response

    register_routes(app, store=store, settings=settings, jobs=jobs)
    register_admin_routes(app, store=store, settings=settings)
    register_ops_routes(app, store=store, settings=settings, jobs=jobs, metrics=metrics)
    register_auth_routes(app, store=store, settings=settings, identity=identity, sessions=sessions)

    # ------------------------------------------------------------------ static
    frontend_dir: Path = settings.frontend_dir
    if frontend_dir.is_dir() and (frontend_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")
    else:

        @app.get("/")
        def root() -> dict[str, str]:
            return {"service": "AMTE", "message": "Frontend build not found; API is under /api."}

    return app
