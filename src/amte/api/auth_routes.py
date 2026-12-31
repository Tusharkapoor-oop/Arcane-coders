"""Browser OIDC login: authorization code flow with PKCE (S256) and signed sessions."""
from __future__ import annotations

import hmac
import json
import logging
import secrets
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse

from amte.api.identity import IdentityResolver
from amte.api.security import origin_allowed
from amte.auth import LOOPBACK_HOSTS, AuthError, Denial, Principal
from amte.config import Settings
from amte.session import (
    SESSION_COOKIE,
    STATE_COOKIE,
    STATE_TTL_SECONDS,
    SessionManager,
    safe_next_path,
)
from amte.store import Store

logger = logging.getLogger(__name__)

_MAX_TOKEN_RESPONSE_BYTES = 512 * 1024
_LOGIN_SCOPE = "openid email profile"
_AUTH_BASE = "/auth"


def _same_secret(left: str, right: str) -> bool:
    """Constant-time comparison over UTF-8 bytes.

    ``hmac.compare_digest`` rejects non-ASCII ``str`` values with ``TypeError``,
    and the callback receives attacker-controlled query text, so compare bytes.
    """
    return hmac.compare_digest(left.encode("utf-8", "replace"), right.encode("utf-8", "replace"))


def _endpoint_base(settings: Settings) -> str | None:
    return (settings.oidc_issuer or "").strip().rstrip("/") or None


def _authorization_endpoint(settings: Settings) -> str | None:
    if settings.oidc_authorization_endpoint:
        return settings.oidc_authorization_endpoint
    base = _endpoint_base(settings)
    return f"{base}/authorize" if base else None


def _token_endpoint(settings: Settings) -> str | None:
    if settings.oidc_token_endpoint:
        return settings.oidc_token_endpoint
    base = _endpoint_base(settings)
    return f"{base}/token" if base else None


def _endpoint_allowed(url: str, *, allow_insecure: bool) -> bool:
    """OIDC endpoints must use https unless they target loopback or explicitly opt out."""
    parsed = urlsplit(url)
    if parsed.scheme == "https" and parsed.netloc:
        return True
    if allow_insecure and parsed.scheme in {"http", "https"} and parsed.netloc:
        return True
    return parsed.scheme == "http" and (parsed.hostname or "").lower() in LOOPBACK_HOSTS


def _endpoint_matches_issuer(url: str, settings: Settings) -> bool:
    """Provider endpoints must stay on the configured issuer host.

    ``AMTE_OIDC_AUTHORIZATION_ENDPOINT`` and ``AMTE_OIDC_TOKEN_ENDPOINT`` may be
    set explicitly, but a mismatch against the issuer host would send the user's
    authorization code or tokens to another origin. Loopback endpoints remain
    valid when the issuer itself is loopback (local development IdP).
    """
    issuer = _endpoint_base(settings)
    if not issuer:
        return True
    issuer_host = (urlsplit(issuer).hostname or "").lower()
    endpoint_host = (urlsplit(url).hostname or "").lower()
    if not issuer_host or not endpoint_host:
        return False
    if endpoint_host == issuer_host:
        return True
    return endpoint_host in LOOPBACK_HOSTS and issuer_host in LOOPBACK_HOSTS


def _exchange_code(settings: Settings, code: str, verifier: str) -> dict[str, Any]:
    """Exchange an authorization code for tokens at the IdP token endpoint."""
    endpoint = _token_endpoint(settings)
    if (
        not endpoint
        or not _endpoint_allowed(endpoint, allow_insecure=settings.oidc_allow_insecure)
        or not _endpoint_matches_issuer(endpoint, settings)
    ):
        raise AuthError("OIDC token endpoint is not configured safely", status=503)
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": settings.oidc_redirect_uri or "",
        "client_id": settings.oidc_client_id or "",
        "code_verifier": verifier,
    }
    if settings.oidc_client_secret:
        data["client_secret"] = settings.oidc_client_secret
    try:
        # Stream the response so an oversized or malicious body is rejected
        # without first buffering it in memory.
        with httpx.stream(
            "POST",
            endpoint,
            data=data,
            timeout=10.0,
            follow_redirects=False,
            headers={"Accept": "application/json"},
        ) as response:
            if response.status_code != 200:
                raise AuthError("token exchange failed", status=502)
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > _MAX_TOKEN_RESPONSE_BYTES:
                    raise AuthError("token exchange failed", status=502)
                chunks.append(chunk)
    except httpx.HTTPError as exc:
        raise AuthError("token endpoint is unreachable", status=502) from exc
    try:
        payload = json.loads(b"".join(chunks))
    except ValueError as exc:
        raise AuthError("token endpoint returned invalid JSON", status=502) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("id_token"), str):
        raise AuthError("token endpoint returned no id_token", status=502)
    return payload


def _error(status: int, detail: str) -> JSONResponse:
    response = JSONResponse(status_code=status, content={"detail": detail})
    response.headers.setdefault("Cache-Control", "no-store")
    return response


def register_auth_routes(
    app: FastAPI,
    *,
    store: Store,
    settings: Settings,
    identity: IdentityResolver,
    sessions: SessionManager | None,
) -> None:
    """Register ``/auth/login``, ``/auth/callback`` and ``/auth/logout``.

    When browser login is not configured the routes return 404, so the API-key and
    bearer-token contracts are unchanged.
    """
    cookie_secure = settings.session_cookie_secure or settings.is_production

    @app.get("/auth/login", include_in_schema=False)
    def auth_login(request: Request) -> Any:
        if sessions is None:
            return _error(404, "browser login is not configured")
        authorize = _authorization_endpoint(settings)
        if (
            not authorize
            or not _endpoint_allowed(authorize, allow_insecure=settings.oidc_allow_insecure)
            or not _endpoint_matches_issuer(authorize, settings)
        ):
            return _error(503, "OIDC authorization endpoint is not configured safely")
        state = secrets.token_urlsafe(24)
        nonce = secrets.token_urlsafe(24)
        verifier = secrets.token_urlsafe(48)
        next_path = safe_next_path(request.query_params.get("next"))
        state_cookie = sessions.issue_state(
            state=state, nonce=nonce, verifier=verifier, next_path=next_path
        )
        query = urlencode(
            {
                "response_type": "code",
                "client_id": settings.oidc_client_id or "",
                "redirect_uri": settings.oidc_redirect_uri or "",
                "scope": _LOGIN_SCOPE,
                "state": state,
                "nonce": nonce,
                "code_challenge": SessionManager.pkce_challenge(verifier),
                "code_challenge_method": "S256",
            }
        )
        response = RedirectResponse(url=f"{authorize}?{query}", status_code=302)
        response.set_cookie(
            STATE_COOKIE,
            state_cookie,
            max_age=STATE_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=cookie_secure,
            path=_AUTH_BASE,
        )
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.get("/auth/callback", include_in_schema=False)
    def auth_callback(request: Request) -> Any:
        if sessions is None:
            return _error(404, "browser login is not configured")
        if request.query_params.get("error"):
            return _error(400, "identity provider rejected the login")
        state = request.query_params.get("state") or ""
        code = request.query_params.get("code") or ""
        saved = sessions.read_state(request.cookies.get(STATE_COOKIE) or "")
        if not saved or not state or not code:
            return _error(400, "invalid or expired login state")
        if not _same_secret(str(saved["state"]), state):
            return _error(400, "invalid or expired login state")
        if identity.verifier is None:
            return _error(503, "OIDC token verification is not configured")
        try:
            tokens = _exchange_code(settings, code, str(saved["verifier"]))
            claims = identity.verifier.verify(tokens["id_token"])
        except AuthError as exc:
            logger.warning("OIDC login failed: %s", exc.detail)
            status = exc.status if 400 <= exc.status < 500 else 502
            return _error(status, "login could not be verified")
        nonce = claims.get("nonce")
        if not isinstance(nonce, str) or not _same_secret(nonce, str(saved["nonce"])):
            return _error(400, "login response failed verification")
        decision = identity.principal_from_claims(claims)
        if isinstance(decision, Denial):
            return _error(decision.status, decision.detail)
        principal: Principal = decision
        # Single-use login state: a replayed callback cannot mint another session.
        if not sessions.consume_state(saved):
            return _error(400, "invalid or expired login state")
        session_token = sessions.create_session(
            subject=principal.subject,
            tenant_id=principal.tenant_id,
            role=principal.role,
            email=principal.email,
        )
        try:
            store.record_audit(
                tenant_id=principal.tenant_id,
                actor=principal.subject,
                actor_role=principal.role.value,
                action="auth.login",
                resource_type="session",
                detail={"method": "oidc_pkce"},
            )
        except Exception:  # noqa: BLE001 - audit must not block a valid login
            logger.exception("could not record login audit entry")
        target = safe_next_path(str(saved.get("next") or "/"))
        response = RedirectResponse(url=target, status_code=303)
        response.set_cookie(
            SESSION_COOKIE,
            session_token,
            max_age=sessions.ttl,
            httponly=True,
            samesite="lax",
            secure=cookie_secure,
            path="/",
        )
        response.delete_cookie(STATE_COOKIE, path=_AUTH_BASE)
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.post("/auth/logout", include_in_schema=False)
    def auth_logout(request: Request) -> Any:
        if not origin_allowed(request):
            return _error(403, "cross-site request blocked")
        if sessions is not None:
            token = request.cookies.get(SESSION_COOKIE) or ""
            if token:
                try:
                    sessions.revoke_session_token(token)
                except Exception:  # noqa: BLE001 - logout must still clear the cookie
                    logger.exception("could not revoke browser session")
        response = JSONResponse(content={"logged_out": True})
        response.delete_cookie(SESSION_COOKIE, path="/")
        response.delete_cookie(STATE_COOKIE, path=_AUTH_BASE)
        response.headers.setdefault("Cache-Control", "no-store")
        return response
