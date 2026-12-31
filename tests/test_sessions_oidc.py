"""Browser OIDC login (authorization code + PKCE), signed sessions and production gates."""
from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from jwt.algorithms import RSAAlgorithm

from amte.api.app import create_app
from amte.api.security import apply_security_headers
from amte.auth import AuthError, Role
from amte.config import Settings
from amte.session import (
    SESSION_COOKIE,
    STATE_COOKIE,
    SessionManager,
    safe_next_path,
    sign_value,
    unsign_value,
)

SECRET = "s" * 40


def _settings(tmp_path: Path, **overrides) -> Settings:
    base = {
        "db_path": tmp_path / "sessions.db",
        "frontend_dir": tmp_path / "no-frontend",
        "code_timeout_seconds": 3.0,
        "rate_limit_per_minute": 0,
    }
    base.update(overrides)
    return Settings(**base)


def _rsa_keypair():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk.update({"kid": "kid-1", "use": "sig", "alg": "RS256"})
    return private_key, {"keys": [jwk]}


def _token(private_key, claims: dict) -> str:
    defaults = {
        "iss": "https://idp.example",
        "aud": "amte-api",
        "sub": "user-1",
        "exp": int(time.time()) + 600,
        "roles": ["viewer"],
        "tenant": "default",
    }
    defaults.update(claims)
    return jwt.encode(defaults, private_key, algorithm="RS256", headers={"kid": "kid-1"})


def _login_settings(tmp_path: Path, **overrides) -> Settings:
    base = {
        "oidc_issuer": "https://idp.example",
        "oidc_audience": "amte-api",
        "oidc_client_id": "amte-web",
        "oidc_client_secret": "client-secret",
        "oidc_redirect_uri": "https://amte.example/auth/callback",
        "oidc_authorization_endpoint": "https://idp.example/authorize",
        "oidc_token_endpoint": "https://idp.example/token",
        "session_secret": SECRET,
    }
    base.update(overrides)
    return _settings(tmp_path, **base)


# ------------------------------------------------------------ SessionManager
def test_signed_session_roundtrip_tamper_and_expiry():
    manager = SessionManager(SECRET, ttl_seconds=600)
    now = 1_700_000_000.0
    token = manager.create_session(
        subject="ada", tenant_id="default", role=Role.author, email="ada@example.com", now=now
    )
    data = manager.read_session(token, now=now + 10)
    assert data is not None
    assert (data.subject, data.tenant_id, data.role, data.email) == (
        "ada",
        "default",
        Role.author,
        "ada@example.com",
    )
    assert data.expires_at == int(now) + 600

    body, _, mac = token.partition(".")
    tampered = body[:-2] + ("AA" if body[-2:] != "AA" else "BB") + "." + mac
    assert manager.read_session(tampered, now=now + 10) is None
    assert manager.read_session(token, now=now + 600) is None  # expired
    assert manager.read_session(token, now=now - 1000) is None  # issued in the future
    assert manager.read_session("", now=now) is None
    assert manager.read_session("a.b.c", now=now) is None
    # A token signed for another purpose is rejected.
    assert manager.read_session(sign_value(SECRET, "other", {"exp": int(now) + 999}), now=now) is None
    # A different secret cannot validate the token.
    assert SessionManager("x" * 40, ttl_seconds=600).read_session(token, now=now + 10) is None

    with pytest.raises(ValueError, match="at least 32"):
        SessionManager("too-short")


def test_signed_state_pkce_and_safe_next_path():
    manager = SessionManager(SECRET)
    state = manager.issue_state(state="st", nonce="no", verifier="ver", next_path="/items", now=1000.0)
    saved = manager.read_state(state, now=1001.0)
    assert saved is not None and saved["state"] == "st" and saved["next"] == "/items"
    assert manager.read_state(state, now=1000.0 + 601) is None
    assert unsign_value(SECRET, "wrong-purpose", state) is None

    # RFC 7636 appendix B test vector.
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert SessionManager.pkce_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"

    assert safe_next_path("/items?id=1") == "/items?id=1"
    for hostile in ("https://evil.example", "//evil.example", "/\\evil", "/x\ny", "", None, "items"):
        assert safe_next_path(hostile) == "/"


# ---------------------------------------------------------- login flow (PKCE)
def test_pkce_login_issues_session_cookie_and_authenticates_api(tmp_path, monkeypatch):
    key, jwks = _rsa_keypair()
    settings = _login_settings(tmp_path, oidc_jwks_json=json.dumps(jwks))
    app = create_app(settings)
    seen: dict[str, str] = {}

    def fake_exchange(settings_arg, code, verifier):
        seen["code"] = code
        seen["verifier"] = verifier
        nonce = app.state.sessions.read_state(state_cookie)["nonce"]
        return {
            "id_token": _token(
                key,
                {
                    "sub": "user-ada",
                    "roles": ["author"],
                    "tenant": "default",
                    "email": "ada@example.com",
                    "nonce": nonce,
                },
            )
        }

    monkeypatch.setattr("amte.api.auth_routes._exchange_code", fake_exchange)
    with TestClient(app) as client:
        login = client.get("/auth/login", params={"next": "/items"}, follow_redirects=False)
        assert login.status_code == 302
        location = urlsplit(login.headers["location"])
        assert f"{location.scheme}://{location.netloc}{location.path}" == "https://idp.example/authorize"
        query = parse_qs(location.query)
        assert query["response_type"] == ["code"]
        assert query["client_id"] == ["amte-web"]
        assert query["redirect_uri"] == ["https://amte.example/auth/callback"]
        assert query["code_challenge_method"] == ["S256"]
        assert "code_challenge" in query and len(query["state"][0]) >= 16
        state_cookie = login.cookies.get(STATE_COOKIE)
        assert state_cookie and "httponly" in login.headers["set-cookie"].lower()
        saved = app.state.sessions.read_state(state_cookie)
        assert saved is not None
        assert SessionManager.pkce_challenge(saved["verifier"]) == query["code_challenge"][0]

        callback = client.get(
            "/auth/callback",
            params={"state": saved["state"], "code": "code-1"},
            follow_redirects=False,
        )
        assert callback.status_code == 303
        assert callback.headers["location"] == "/items"
        assert seen == {"code": "code-1", "verifier": saved["verifier"]}
        session_cookie = callback.cookies.get(SESSION_COOKIE)
        assert session_cookie

        me = client.get("/api/me")
        assert me.status_code == 200
        body = me.json()
        assert body["method"] == "session"
        assert body["subject"] == "user-ada"
        assert body["role"] == "author"
        assert body["tenant_id"] == "default"
        # Session authors can write items but cannot administer the platform.
        created = client.post("/api/items", json={"id": "session-item", "spec": _spec()})
        assert created.status_code == 201
        assert client.get("/api/admin/tenants").status_code == 403

        # Audit records the login event.
        audit = app.state.store.list_audit(action="auth.login")
        assert len(audit) == 1 and audit[0].actor == "user-ada"

        # Tampering with the cookie invalidates the session. Change a character in
        # the middle: the final base64url character carries padding bits, so
        # swapping it for "A"/"B" can decode to the identical signature bytes.
        good = client.cookies.get(SESSION_COOKIE)
        middle = len(good) // 2
        tampered = good[:middle] + ("A" if good[middle] != "A" else "B") + good[middle + 1:]
        client.cookies.clear()
        client.cookies.set(SESSION_COOKIE, tampered)
        assert client.get("/api/me").status_code == 401
        client.cookies.clear()
        client.cookies.set(SESSION_COOKIE, good)
        assert client.get("/api/me").status_code == 200

        # Logout clears the cookie; cross-site logout requests are refused.
        blocked = client.post("/auth/logout", headers={"Origin": "https://evil.example"})
        assert blocked.status_code == 403
        logout = client.post("/auth/logout")
        assert logout.status_code == 200 and logout.json()["logged_out"] is True
        cleared = logout.headers["set-cookie"].lower()
        assert SESSION_COOKIE in cleared and "max-age=0" in cleared
        client.cookies.clear()
        assert client.get("/api/me").status_code == 401
        # Logout revoked the session server-side: the old cookie stays dead.
        client.cookies.set(SESSION_COOKIE, good)
        assert client.get("/api/me").status_code == 401

        # Replaying the consumed login state cannot mint another session.
        client.cookies.clear()
        client.cookies.set(STATE_COOKIE, state_cookie)
        replay = client.get(
            "/auth/callback",
            params={"state": saved["state"], "code": "code-1"},
            follow_redirects=False,
        )
        assert replay.status_code == 400


def test_login_callback_rejects_bad_state_nonce_and_provider_errors(tmp_path, monkeypatch):
    key, jwks = _rsa_keypair()
    app = create_app(_login_settings(tmp_path, oidc_jwks_json=json.dumps(jwks)))
    with TestClient(app) as client:
        # No state cookie at all.
        assert client.get("/auth/callback?state=x&code=y", follow_redirects=False).status_code == 400

        login = client.get("/auth/login", follow_redirects=False)
        state_cookie = login.cookies.get(STATE_COOKIE)
        saved = app.state.sessions.read_state(state_cookie)
        assert saved is not None

        # Provider-reported error.
        denied = client.get("/auth/callback?error=access_denied", follow_redirects=False)
        assert denied.status_code == 400
        # State mismatch.
        mismatch = client.get(
            "/auth/callback", params={"state": "forged", "code": "c"}, follow_redirects=False
        )
        assert mismatch.status_code == 400
        # Non-ASCII state must be rejected cleanly, not crash compare_digest.
        non_ascii = client.get(
            "/auth/callback", params={"state": "st\u00e4te", "code": "c"}, follow_redirects=False
        )
        assert non_ascii.status_code == 400

        # Wrong nonce in the ID token.
        monkeypatch.setattr(
            "amte.api.auth_routes._exchange_code",
            lambda _s, _c, _v: {"id_token": _token(key, {"nonce": "not-the-nonce"})},
        )
        bad_nonce = client.get(
            "/auth/callback",
            params={"state": saved["state"], "code": "c"},
            follow_redirects=False,
        )
        assert bad_nonce.status_code == 400

        # Token with no AMTE role is denied.
        monkeypatch.setattr(
            "amte.api.auth_routes._exchange_code",
            lambda _s, _c, _v: {"id_token": _token(key, {"nonce": saved["nonce"], "roles": []})},
        )
        no_role = client.get(
            "/auth/callback",
            params={"state": saved["state"], "code": "c"},
            follow_redirects=False,
        )
        assert no_role.status_code == 403

        # Token exchange failure maps to a server error without leaking details.
        def failing_exchange(_s, _c, _v):
            raise AuthError("token exchange failed", status=502)

        monkeypatch.setattr("amte.api.auth_routes._exchange_code", failing_exchange)
        failed = client.get(
            "/auth/callback",
            params={"state": saved["state"], "code": "c"},
            follow_redirects=False,
        )
        assert failed.status_code == 502
        assert "traceback" not in failed.text.lower()


def test_oidc_endpoints_must_stay_on_issuer_host(tmp_path):
    from amte.api.auth_routes import _exchange_code

    settings = _login_settings(
        tmp_path,
        oidc_jwks_json="{}",
        oidc_authorization_endpoint="https://login.other.example/authorize",
        oidc_token_endpoint="https://login.other.example/token",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        login = client.get("/auth/login", follow_redirects=False)
        assert login.status_code == 503
    with pytest.raises(AuthError) as caught:
        _exchange_code(settings, "code-1", "verifier")
    assert caught.value.status == 503

    # A loopback token endpoint is also rejected when the issuer is remote.
    loopback = _login_settings(
        tmp_path,
        oidc_jwks_json="{}",
        oidc_token_endpoint="http://127.0.0.1:9999/token",
    )
    with pytest.raises(AuthError) as caught_loopback:
        _exchange_code(loopback, "code-1", "verifier")
    assert caught_loopback.value.status == 503


def test_auth_routes_are_absent_when_browser_login_is_not_configured(tmp_path):
    with TestClient(create_app(_settings(tmp_path))) as client:
        assert client.get("/auth/login", follow_redirects=False).status_code == 404
        assert client.get("/auth/callback?state=x&code=y", follow_redirects=False).status_code == 404


def test_stale_session_for_deleted_tenant_is_rejected(tmp_path):
    app = create_app(_settings(tmp_path, api_key="k" * 16))
    with TestClient(app) as client:
        manager = SessionManager(SECRET)
        app.state.identity.sessions = manager
        app.state.store.create_tenant("acme", "Acme")
        token = manager.create_session(subject="bob", tenant_id="acme", role=Role.author)
        client.cookies.set(SESSION_COOKIE, token)
        assert client.get("/api/me").status_code == 200
        with app.state.store._conn() as conn:
            conn.execute("DELETE FROM tenants WHERE id = 'acme'")
        gone = client.get("/api/me")
        assert gone.status_code == 401 and gone.headers["www-authenticate"] == "Bearer"


# ----------------------------------------------------------- production gates
def test_production_rejects_insecure_flags_and_missing_session_secret(tmp_path):
    with pytest.raises(RuntimeError, match="AMTE_OIDC_ALLOW_INSECURE"):
        create_app(
            _settings(
                tmp_path,
                environment="production",
                api_key="k" * 16,
                oidc_allow_insecure=True,
            )
        )
    with pytest.raises(RuntimeError, match="AMTE_LLM_ALLOW_INSECURE"):
        create_app(
            _settings(
                tmp_path,
                environment="production",
                api_key="k" * 16,
                llm_allow_insecure=True,
            )
        )
    with pytest.raises(RuntimeError, match="AMTE_SESSION_SECRET"):
        create_app(
            _settings(
                tmp_path,
                environment="production",
                oidc_issuer="https://idp.example",
                oidc_client_id="amte-web",
                oidc_redirect_uri="https://amte.example/auth/callback",
            )
        )
    with pytest.raises(RuntimeError, match="AMTE_SESSION_SECRET"):
        create_app(
            _settings(
                tmp_path,
                environment="production",
                oidc_issuer="https://idp.example",
                oidc_client_id="amte-web",
                oidc_redirect_uri="https://amte.example/auth/callback",
                session_secret="too-short",
            )
        )
    with pytest.raises(RuntimeError, match="requires authentication"):
        create_app(_settings(tmp_path, environment="production"))


def test_production_with_auth_serves_and_marks_hsts_when_https():
    from fastapi.responses import JSONResponse

    response = JSONResponse(content={})
    apply_security_headers(response, "/api/items", https=True)
    assert "max-age=31536000" in response.headers["strict-transport-security"]
    assert response.headers["cache-control"] == "no-store"

    plain = JSONResponse(content={})
    apply_security_headers(plain, "/index.html")
    assert "strict-transport-security" not in plain.headers
    assert "cache-control" not in plain.headers


def _spec() -> dict:
    return {
        "title": "Explain caching",
        "question_type": "short_answer",
        "question_text": "Explain caching. You must mention latency.",
        "reference_answer": "Caching stores frequently used data to reduce latency.",
        "intended_competency": "Explain caching",
        "rubric": [
            {
                "id": "c1",
                "name": "Core idea",
                "max_marks": 4,
                "evaluation": "concepts",
                "concept_groups": [["latency"]],
                "question_signals": ["latency"],
            }
        ],
    }
