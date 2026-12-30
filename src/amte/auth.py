"""Identity model, RBAC role mapping and OIDC/JWT verification for the API."""
from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

import httpx
import jwt

LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
ALLOWED_JWT_ALGORITHMS = frozenset({"RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256", "PS384", "PS512", "EdDSA"})
_MAX_JWKS_BYTES = 1_000_000


class Role(StrEnum):
    viewer = "viewer"
    author = "author"
    admin = "admin"
    platform_admin = "platform_admin"


ROLE_RANK: dict[str, int] = {"viewer": 1, "author": 2, "admin": 3, "platform_admin": 4}


def has_role(role: str | Role, required: str | Role) -> bool:
    required_name = str(required)
    if required_name not in ROLE_RANK:
        return False
    return ROLE_RANK.get(str(role), 0) >= ROLE_RANK[required_name]


@dataclass(frozen=True)
class Principal:
    """The authenticated caller for one request."""

    tenant_id: str
    subject: str
    role: Role
    method: str  # "open" | "legacy" | "api_key" | "jwt"
    email: str | None = None


@dataclass(frozen=True)
class Denial:
    status: int
    detail: str
    headers: dict[str, str] = field(default_factory=dict)


class AuthError(Exception):
    """Raised by credential verification; carries a safe detail and HTTP status."""

    def __init__(self, detail: str, *, status: int = 401, headers: dict[str, str] | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status = status
        self.headers = headers or {"WWW-Authenticate": 'Bearer error="invalid_token"'}


_ROLE_ALIASES: dict[str, Role] = {
    "platform_admin": Role.platform_admin,
    "amte_platform_admin": Role.platform_admin,
    "admin": Role.admin,
    "amte_admin": Role.admin,
    "tenant_admin": Role.admin,
    "author": Role.author,
    "amte_author": Role.author,
    "viewer": Role.viewer,
    "amte_viewer": Role.viewer,
}


def role_from_claims(claims: dict[str, Any], claim_name: str) -> Role | None:
    """Map IdP role/group claim values to the highest AMTE role they grant."""
    raw = claims.get(claim_name)
    if isinstance(raw, str):
        values = raw.replace(",", " ").split()
    elif isinstance(raw, (list, tuple)):
        values = [value for value in raw if isinstance(value, str)]
    else:
        values = []
    best: Role | None = None
    for value in values:
        role = _ROLE_ALIASES.get(value.strip().lower())
        if role is not None and (best is None or ROLE_RANK[role.value] > ROLE_RANK[best.value]):
            best = role
    return best


def _require_secure_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme == "https" and parsed.netloc:
        return
    if parsed.scheme == "http" and (parsed.hostname or "").lower() in LOOPBACK_HOSTS:
        return
    raise ValueError("OIDC JWKS URL must use HTTPS (http is allowed only for loopback hosts)")


JwksFetcher = Callable[[str], dict[str, Any]]


class JwtVerifier:
    """Verify OIDC ID/access tokens against a cached JWKS key set.

    Only asymmetric algorithms are accepted (no HS* or "none"); the JWKS URL
    must be HTTPS unless it targets a loopback host or ``allow_insecure`` is
    explicitly set. Signing keys are cached for ``cache_seconds`` and refreshed
    once on an unknown ``kid``.
    """

    def __init__(
        self,
        *,
        issuer: str,
        audience: str | None = None,
        jwks_url: str | None = None,
        jwks_json: str | None = None,
        algorithms: tuple[str, ...] = ("RS256", "ES256"),
        role_claim: str = "roles",
        tenant_claim: str = "tenant",
        leeway: float = 30.0,
        allow_insecure: bool = False,
        fetcher: JwksFetcher | None = None,
        cache_seconds: float = 300.0,
    ) -> None:
        if not issuer or not issuer.strip():
            raise ValueError("OIDC issuer is required")
        if not jwks_url and not jwks_json:
            raise ValueError("OIDC requires AMTE_OIDC_JWKS_URL or AMTE_OIDC_JWKS_JSON")
        cleaned_algorithms = tuple(alg.strip() for alg in algorithms if alg.strip())
        if not cleaned_algorithms or any(alg not in ALLOWED_JWT_ALGORITHMS for alg in cleaned_algorithms):
            raise ValueError("OIDC algorithms must be asymmetric (RS*/ES*/PS*/EdDSA)")
        self.issuer = issuer.strip()
        self.audience = audience.strip() if audience and audience.strip() else None
        self.jwks_url = jwks_url.strip() if jwks_url else None
        if self.jwks_url and not allow_insecure:
            _require_secure_url(self.jwks_url)
        self.algorithms = cleaned_algorithms
        self.role_claim = role_claim.strip() or "roles"
        self.tenant_claim = tenant_claim.strip() or "tenant"
        self.leeway = float(leeway)
        self._static: dict[str, Any] | None = None
        if jwks_json:
            try:
                parsed = json.loads(jwks_json)
            except ValueError as exc:
                raise ValueError("OIDC JWKS JSON is not valid JSON") from exc
            if not isinstance(parsed, dict):
                raise ValueError("OIDC JWKS JSON must be an object")
            self._static = parsed
        self._fetcher: JwksFetcher = fetcher or self._http_fetch
        self._cache_seconds = cache_seconds
        self._lock = threading.Lock()
        self._keys: list[Any] = []
        self._loaded = False
        self._loaded_at = 0.0

    @staticmethod
    def _http_fetch(url: str) -> dict[str, Any]:
        try:
            # Stream with a hard byte cap: reading the full body first would let
            # an oversized key set exhaust memory before the size check runs.
            with httpx.stream("GET", url, timeout=5.0, follow_redirects=False) as response:
                if response.status_code != 200:
                    raise AuthError("unable to fetch signing keys")
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > _MAX_JWKS_BYTES:
                        raise AuthError("signing key set is too large")
                    chunks.append(chunk)
        except httpx.HTTPError as exc:
            raise AuthError("unable to fetch signing keys") from exc
        try:
            data = json.loads(b"".join(chunks))
        except ValueError as exc:
            raise AuthError("signing key set is not valid JSON") from exc
        if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
            raise AuthError("signing key set is malformed")
        return data

    def _load_keys(self, *, force: bool = False) -> None:
        with self._lock:
            now = time.monotonic()
            if self._loaded and not force and (now - self._loaded_at) < self._cache_seconds:
                return
            data = self._static
            if data is None:
                if not self.jwks_url:
                    raise AuthError("OIDC signing keys are not configured")
                try:
                    data = self._fetcher(self.jwks_url)
                except AuthError:
                    raise
                except Exception as exc:  # noqa: BLE001 - fetch/parse failures are auth failures
                    raise AuthError("unable to fetch signing keys") from exc
            try:
                key_set = jwt.PyJWKSet.from_dict(data)
            except Exception as exc:  # noqa: BLE001 - malformed key sets must not crash the request
                raise AuthError("signing key set is malformed") from exc
            self._keys = list(key_set.keys)
            self._loaded = True
            self._loaded_at = now

    def _select_key(self, kid: str | None) -> Any:
        if kid is not None:
            for jwk in self._keys:
                if jwk.key_id == kid:
                    return jwk.key
            return None
        if len(self._keys) == 1:
            return self._keys[0].key
        return None

    def verify(self, token: str) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.InvalidTokenError as exc:
            raise AuthError("invalid token") from exc
        alg = header.get("alg")
        if not isinstance(alg, str) or alg not in self.algorithms:
            raise AuthError("token algorithm is not allowed")
        raw_kid = header.get("kid")
        kid = raw_kid if isinstance(raw_kid, str) else None
        self._load_keys()
        key = self._select_key(kid)
        if key is None:
            self._load_keys(force=True)
            key = self._select_key(kid)
        if key is None:
            raise AuthError("unknown signing key")
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=[alg],
                issuer=self.issuer,
                audience=self.audience,
                leeway=self.leeway,
                options={"require": ["exp", "sub"], "verify_aud": self.audience is not None},
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthError("token has expired") from exc
        except jwt.InvalidTokenError as exc:
            raise AuthError("invalid token") from exc
        if not isinstance(claims, dict):
            raise AuthError("invalid token")
        return claims
