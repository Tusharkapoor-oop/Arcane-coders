"""Request authentication: resolve a :class:`Principal` from API keys or OIDC tokens."""
from __future__ import annotations

import hmac
from typing import Any

from fastapi import Request

from amte.api.security import SAFE_METHODS, AuthPolicy, presented_api_key
from amte.auth import AuthError, Denial, JwtVerifier, Principal, Role, has_role, role_from_claims
from amte.config import Settings
from amte.schema import DEFAULT_TENANT, TENANT_ID_RE
from amte.session import SESSION_COOKIE, SessionManager
from amte.store import Store

_KEY_ROLES = {Role.viewer, Role.author, Role.admin}
PUBLIC_PATHS = frozenset({"/api/health", "/api/ready"})


def build_jwt_verifier(settings: Settings) -> JwtVerifier | None:
    if not settings.oidc_configured:
        return None
    return JwtVerifier(
        issuer=settings.oidc_issuer or "",
        audience=settings.oidc_audience,
        jwks_url=settings.oidc_jwks_url,
        jwks_json=settings.oidc_jwks_json,
        algorithms=settings.oidc_algorithm_list,
        role_claim=settings.oidc_role_claim,
        tenant_claim=settings.oidc_tenant_claim,
        leeway=settings.jwt_leeway_seconds,
        allow_insecure=settings.oidc_allow_insecure,
    )


def _looks_like_jwt(token: str) -> bool:
    return token.count(".") == 2 and len(token) <= 8192


class IdentityResolver:
    """Resolve every ``/api/*`` request to a tenant-scoped principal or a denial.

    Credential sources, in order: legacy env API keys (``AMTE_API_KEY`` /
    ``AMTE_READ_API_KEY``, default tenant), tenant-scoped database API keys
    (hashed lookup) and OIDC bearer tokens verified against the JWKS. When no
    authentication is configured at all the API runs open as an admin of the
    default tenant - allowed only outside production (see ``create_app``).
    """

    def __init__(
        self,
        settings: Settings,
        store: Store,
        *,
        verifier: JwtVerifier | None = None,
        sessions: SessionManager | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.legacy = AuthPolicy(settings.api_key, settings.read_api_key)
        self.verifier = verifier if verifier is not None else build_jwt_verifier(settings)
        self.sessions = sessions

    @property
    def required(self) -> bool:
        return self.legacy.enabled or self.verifier is not None

    def resolve(self, request: Request) -> Principal | Denial:
        if request.url.path in PUBLIC_PATHS:
            # Liveness/readiness probes stay public regardless of the credentials they send.
            return Principal(tenant_id=DEFAULT_TENANT, subject="anonymous", role=Role.viewer, method="open")
        presented = presented_api_key(request)
        if presented:
            legacy = self._legacy_principal(request, presented)
            if isinstance(legacy, Denial):
                return legacy
            if legacy is not None:
                return legacy
            key_auth = self.store.authenticate_api_key(presented)
            if key_auth is not None:
                return self._api_key_principal(key_auth.tenant_id, key_auth.key_id, key_auth.role)
            if self.verifier is not None and _looks_like_jwt(presented):
                try:
                    claims = self.verifier.verify(presented)
                except AuthError as exc:
                    return Denial(exc.status, exc.detail, exc.headers)
                return self._claims_principal(claims)
            return Denial(401, "invalid API key or token", {"WWW-Authenticate": "Bearer"})
        session = self._session_principal(request)
        if session is not None:
            return session
        if self.required:
            return Denial(401, "authentication required", {"WWW-Authenticate": "Bearer"})
        return Principal(tenant_id=DEFAULT_TENANT, subject="local", role=Role.admin, method="open")

    def _session_principal(self, request: Request) -> Principal | Denial | None:
        """Resolve an HttpOnly browser session cookie issued by the PKCE login flow."""
        if self.sessions is None:
            return None
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            return None
        data = self.sessions.read_session(token)
        if data is None or not TENANT_ID_RE.match(data.tenant_id):
            return None
        if not has_role(data.role, Role.platform_admin) and not self.store.tenant_exists(data.tenant_id):
            return Denial(401, "session tenant is no longer available", {"WWW-Authenticate": "Bearer"})
        return Principal(
            tenant_id=data.tenant_id,
            subject=data.subject,
            role=data.role,
            method="session",
            email=data.email,
        )

    def principal_from_claims(self, claims: dict[str, Any]) -> Principal | Denial:
        """Public wrapper used by the browser login callback after ID-token verification."""
        return self._claims_principal(claims)

    def _legacy_principal(self, request: Request, presented: str) -> Principal | Denial | None:
        if not self.legacy.enabled:
            return None
        candidate = presented.encode("utf-8", "replace")
        write_key = self.legacy.write_key
        read_key = self.legacy.read_key
        if write_key and hmac.compare_digest(candidate, write_key.encode("utf-8", "replace")):
            return Principal(
                tenant_id=DEFAULT_TENANT, subject="legacy-admin-key", role=Role.admin, method="legacy"
            )
        if read_key and hmac.compare_digest(candidate, read_key.encode("utf-8", "replace")):
            if request.method.upper() in SAFE_METHODS:
                return Principal(
                    tenant_id=DEFAULT_TENANT, subject="legacy-read-key", role=Role.viewer, method="legacy"
                )
            # Preserve the legacy 401 contract for a read-only key used to write.
            return Denial(401, "invalid API key or insufficient scope", {"WWW-Authenticate": "Bearer"})
        return None

    def _api_key_principal(self, tenant_id: str, key_id: str, raw_role: str) -> Principal | Denial:
        try:
            role = Role(raw_role)
        except ValueError:
            role = Role.viewer
        if role not in _KEY_ROLES:
            return Denial(401, "invalid API key or token", {"WWW-Authenticate": "Bearer"})
        return Principal(tenant_id=tenant_id, subject=f"api-key:{key_id}", role=role, method="api_key")

    def _claims_principal(self, claims: dict[str, Any]) -> Principal | Denial:
        role = role_from_claims(claims, self.settings.oidc_role_claim)
        if role is None:
            return Denial(403, "token has no AMTE role")
        subject = str(claims.get("sub") or "").strip()
        if not subject:
            return Denial(401, "token has no subject", {"WWW-Authenticate": 'Bearer error="invalid_token"'})
        raw_tenant = claims.get(self.settings.oidc_tenant_claim)
        tenant = raw_tenant.strip() if isinstance(raw_tenant, str) else ""
        if not tenant and role is Role.platform_admin:
            tenant = DEFAULT_TENANT
        if not tenant:
            return Denial(403, "token has no tenant claim")
        if not TENANT_ID_RE.match(tenant):
            return Denial(403, "unknown tenant")
        if not has_role(role, Role.platform_admin) and not self.store.tenant_exists(tenant):
            return Denial(403, "unknown tenant")
        email = claims.get("email")
        return Principal(
            tenant_id=tenant,
            subject=subject[:200],
            role=role,
            method="jwt",
            email=email[:200] if isinstance(email, str) else None,
        )
