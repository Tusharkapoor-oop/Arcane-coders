"""Signed, stateless browser sessions for the OIDC authorization-code flow."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any

from amte.auth import Role
from amte.config import Settings

SESSION_COOKIE = "amte_session"
STATE_COOKIE = "amte_oidc_state"
STATE_TTL_SECONDS = 600
_MAX_COOKIE_CHARS = 4096


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def sign_value(secret: str, purpose: str, payload: dict[str, Any]) -> str:
    """Sign a compact JSON payload with HMAC-SHA256 (``<body>.<mac>``)."""
    body = _b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    message = f"{purpose}.{body}".encode()
    mac = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()
    return f"{body}.{_b64encode(mac)}"


def unsign_value(secret: str, purpose: str, token: str) -> dict[str, Any] | None:
    """Verify an HMAC-signed payload in constant time. Returns None when invalid."""
    if not token or len(token) > _MAX_COOKIE_CHARS or token.count(".") != 1:
        return None
    body, _, mac_text = token.partition(".")
    message = f"{purpose}.{body}".encode()
    expected = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()
    try:
        presented = _b64decode(mac_text)
    except (ValueError, TypeError):
        return None
    if not hmac.compare_digest(expected, presented):
        return None
    try:
        payload = json.loads(_b64decode(body))
    except (ValueError, TypeError, UnicodeDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


@dataclass(frozen=True)
class SessionData:
    subject: str
    tenant_id: str
    role: Role
    email: str | None
    issued_at: int
    expires_at: int


class SessionManager:
    """Issue and verify session + OIDC state cookies (stateless, HMAC signed)."""

    def __init__(self, secret: str, ttl_seconds: int = 28800) -> None:
        if not secret or len(secret) < 32:
            raise ValueError("session secret must be at least 32 characters")
        self._secret = secret
        self.ttl = max(60, min(int(ttl_seconds), 7 * 24 * 3600))

    @classmethod
    def from_settings(cls, settings: Settings) -> SessionManager | None:
        """Return a manager when browser login is configured (ephemeral secret if unset)."""
        if not settings.oidc_login_configured:
            return None
        secret = settings.session_secret or secrets.token_urlsafe(48)
        return cls(secret, settings.session_ttl_seconds)

    # ------------------------------------------------------------- sessions
    def create_session(
        self,
        *,
        subject: str,
        tenant_id: str,
        role: Role,
        email: str | None = None,
        now: float | None = None,
    ) -> str:
        issued = int(now if now is not None else time.time())
        payload = {
            "sub": subject[:200],
            "tenant": tenant_id,
            "role": role.value,
            "email": email[:200] if email else None,
            "iat": issued,
            "exp": issued + self.ttl,
        }
        return sign_value(self._secret, "session", payload)

    def read_session(self, token: str, *, now: float | None = None) -> SessionData | None:
        payload = unsign_value(self._secret, "session", token or "")
        if payload is None:
            return None
        current = int(now if now is not None else time.time())
        exp = payload.get("exp")
        iat = payload.get("iat")
        sub = payload.get("sub")
        tenant = payload.get("tenant")
        role_raw = payload.get("role")
        if not isinstance(exp, int) or not isinstance(iat, int) or current >= exp or iat > current + 300:
            return None
        if not isinstance(sub, str) or not sub or not isinstance(tenant, str) or not tenant:
            return None
        try:
            role = Role(role_raw) if isinstance(role_raw, str) else Role.viewer
        except ValueError:
            return None
        email = payload.get("email")
        return SessionData(
            subject=sub,
            tenant_id=tenant,
            role=role,
            email=email if isinstance(email, str) else None,
            issued_at=iat,
            expires_at=exp,
        )

    # ---------------------------------------------------------- login state
    def issue_state(
        self,
        *,
        state: str,
        nonce: str,
        verifier: str,
        next_path: str = "/",
        now: float | None = None,
    ) -> str:
        issued = int(now if now is not None else time.time())
        payload = {
            "state": state,
            "nonce": nonce,
            "verifier": verifier,
            "next": next_path,
            "exp": issued + STATE_TTL_SECONDS,
        }
        return sign_value(self._secret, "oidc-state", payload)

    def read_state(self, token: str, *, now: float | None = None) -> dict[str, Any] | None:
        payload = unsign_value(self._secret, "oidc-state", token or "")
        if payload is None:
            return None
        current = int(now if now is not None else time.time())
        exp = payload.get("exp")
        if not isinstance(exp, int) or current >= exp:
            return None
        for field in ("state", "nonce", "verifier"):
            if not isinstance(payload.get(field), str) or not payload[field]:
                return None
        return payload

    @staticmethod
    def pkce_challenge(verifier: str) -> str:
        """S256 code challenge for a PKCE verifier."""
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        return _b64encode(digest)


def safe_next_path(value: str | None) -> str:
    """Only allow same-origin absolute paths as post-login redirect targets."""
    text = (value or "").strip()
    if not text.startswith("/") or text.startswith("//") or "\\" in text:
        return "/"
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text) or len(text) > 512:
        return "/"
    return text
