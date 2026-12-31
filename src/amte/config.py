"""Environment-driven settings for AMTE."""
from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path

_PACKAGE_ROOT = Path(__file__).resolve().parent
_PROJECT_ROOT = _PACKAGE_ROOT.parents[1]


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader. Existing environment variables always win."""
    if not path.is_file():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _float_env(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, "") or default)
    except ValueError:
        return default
    # ``nan``/``inf`` parse as floats but would poison timeouts and budgets.
    return value if math.isfinite(value) else default


def _int_env(name: str, default: int, *, minimum: int = 0) -> int:
    try:
        return max(minimum, int(float(os.environ.get(name, "") or default)))
    except (ValueError, OverflowError):
        return default


def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _default_frontend_dir() -> Path:
    """Prefer the copy packaged inside the wheel, fall back to the source tree."""
    packaged = _PACKAGE_ROOT / "frontend"
    if (packaged / "index.html").is_file():
        return packaged
    return _PROJECT_ROOT / "frontend"


@dataclass(frozen=True)
class Settings:
    db_path: Path
    frontend_dir: Path
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_timeout: float = 45.0
    code_timeout_seconds: float = 4.0
    # Interactive API docs are disabled by default (they reveal the full schema).
    expose_docs: bool = False
    # API authentication: a write key and an optional read-only key. When both
    # are unset the API is open, which is intended for local single-user use.
    api_key: str | None = None
    read_api_key: str | None = None
    # Requests per minute per client address for /api/* (0 disables the limit).
    rate_limit_per_minute: int = 300
    # Upper bound on mutation runs executing at the same time.
    max_concurrent_runs: int = 4
    # Upper bound on queued + running background jobs accepted by the API.
    max_pending_jobs: int = 64
    # Wall-clock budget for the sandbox work of one run (0 disables the budget).
    run_budget_seconds: float = 60.0
    # LLM grader hardening.
    llm_allow_insecure: bool = False
    llm_redact_pii: bool = True
    llm_max_retries: int = 2
    llm_max_tokens: int = 800
    # Deployment environment: "production" activates fail-closed startup checks.
    environment: str = "development"
    # OIDC/JWT bearer authentication (multi-tenant SaaS identity).
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    oidc_jwks_json: str | None = None
    oidc_algorithms: str = "RS256,ES256"
    oidc_role_claim: str = "roles"
    oidc_tenant_claim: str = "tenant"
    oidc_allow_insecure: bool = False
    jwt_leeway_seconds: float = 30.0
    # Browser OIDC login (authorization code + PKCE S256). API bearer verification
    # above is independent: login issues an HttpOnly signed session cookie.
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None
    oidc_authorization_endpoint: str | None = None
    oidc_token_endpoint: str | None = None
    oidc_redirect_uri: str | None = None
    session_secret: str | None = None
    session_ttl_seconds: int = 28800
    session_cookie_secure: bool = False
    # Optional external HMAC key for the tamper-evident audit chain; when unset
    # a random key is generated once and stored in the database (audit_key table).
    audit_key: str | None = None
    # Observability and operations.
    metrics_enabled: bool = True
    log_json: bool = False
    # "memory" (per process) or "db" (shared SQLite sliding window for multi-worker).
    rate_limit_backend: str = "memory"
    # When the shared DB limiter errors: True allows the request, False denies it (429).
    rate_limit_fail_open: bool = True
    shutdown_grace_seconds: float = 5.0
    # Candidate-code sandbox: "local" (isolated subprocess) or "docker" (container).
    sandbox_mode: str = "local"
    sandbox_image: str = "python:3.12-alpine"

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and self.llm_model)

    @property
    def auth_enabled(self) -> bool:
        return bool(self.api_key or self.read_api_key)

    @property
    def oidc_configured(self) -> bool:
        return bool(self.oidc_issuer)

    @property
    def auth_configured(self) -> bool:
        """True when requests must authenticate (legacy keys or OIDC)."""
        return self.auth_enabled or self.oidc_configured

    @property
    def oidc_login_configured(self) -> bool:
        """True when the browser PKCE login flow has its minimum configuration."""
        return bool(self.oidc_issuer and self.oidc_client_id and self.oidc_redirect_uri)

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() in {"production", "prod"}

    @property
    def oidc_algorithm_list(self) -> tuple[str, ...]:
        return tuple(part.strip() for part in self.oidc_algorithms.split(",") if part.strip())

    @classmethod
    def from_env(cls, *, load_dotenv: bool = True) -> Settings:
        if load_dotenv:
            # A .env in the working directory wins over the repository-root one;
            # existing environment variables always win over both.
            _load_dotenv(_PROJECT_ROOT / ".env")
            _load_dotenv(Path.cwd() / ".env")
        # Default to a working-directory-relative database so non-editable
        # installs never try to write inside site-packages.
        db = os.environ.get("AMTE_DB_PATH") or str(Path.cwd() / "data" / "amte.db")
        frontend = os.environ.get("AMTE_FRONTEND_DIR") or str(_default_frontend_dir())
        return cls(
            db_path=Path(db),
            frontend_dir=Path(frontend),
            llm_base_url=os.environ.get("AMTE_LLM_BASE_URL") or None,
            llm_api_key=os.environ.get("AMTE_LLM_API_KEY") or None,
            llm_model=os.environ.get("AMTE_LLM_MODEL") or None,
            llm_timeout=_float_env("AMTE_LLM_TIMEOUT", 45.0),
            code_timeout_seconds=_float_env("AMTE_CODE_TIMEOUT", 4.0),
            expose_docs=_bool_env("AMTE_EXPOSE_DOCS", False),
            api_key=(os.environ.get("AMTE_API_KEY") or "").strip() or None,
            read_api_key=(os.environ.get("AMTE_READ_API_KEY") or "").strip() or None,
            rate_limit_per_minute=_int_env("AMTE_RATE_LIMIT_PER_MINUTE", 300, minimum=0),
            max_concurrent_runs=_int_env("AMTE_MAX_CONCURRENT_RUNS", 4, minimum=1),
            max_pending_jobs=_int_env("AMTE_MAX_PENDING_JOBS", 64, minimum=1),
            run_budget_seconds=max(0.0, _float_env("AMTE_RUN_BUDGET_SECONDS", 60.0)),
            llm_allow_insecure=_bool_env("AMTE_LLM_ALLOW_INSECURE", False),
            llm_redact_pii=_bool_env("AMTE_LLM_REDACT_PII", True),
            llm_max_retries=_int_env("AMTE_LLM_MAX_RETRIES", 2, minimum=0),
            llm_max_tokens=_int_env("AMTE_LLM_MAX_TOKENS", 800, minimum=0),
            environment=(os.environ.get("AMTE_ENV") or "development").strip().lower() or "development",
            oidc_issuer=(os.environ.get("AMTE_OIDC_ISSUER") or "").strip() or None,
            oidc_audience=(os.environ.get("AMTE_OIDC_AUDIENCE") or "").strip() or None,
            oidc_jwks_url=(os.environ.get("AMTE_OIDC_JWKS_URL") or "").strip() or None,
            oidc_jwks_json=(os.environ.get("AMTE_OIDC_JWKS_JSON") or "").strip() or None,
            oidc_algorithms=(os.environ.get("AMTE_OIDC_ALGORITHMS") or "RS256,ES256").strip() or "RS256,ES256",
            oidc_role_claim=(os.environ.get("AMTE_OIDC_ROLE_CLAIM") or "roles").strip() or "roles",
            oidc_tenant_claim=(os.environ.get("AMTE_OIDC_TENANT_CLAIM") or "tenant").strip() or "tenant",
            oidc_allow_insecure=_bool_env("AMTE_OIDC_ALLOW_INSECURE", False),
            jwt_leeway_seconds=max(0.0, _float_env("AMTE_JWT_LEEWAY_SECONDS", 30.0)),
            oidc_client_id=(os.environ.get("AMTE_OIDC_CLIENT_ID") or "").strip() or None,
            oidc_client_secret=(os.environ.get("AMTE_OIDC_CLIENT_SECRET") or "").strip() or None,
            oidc_authorization_endpoint=(os.environ.get("AMTE_OIDC_AUTHORIZATION_ENDPOINT") or "").strip() or None,
            oidc_token_endpoint=(os.environ.get("AMTE_OIDC_TOKEN_ENDPOINT") or "").strip() or None,
            oidc_redirect_uri=(os.environ.get("AMTE_OIDC_REDIRECT_URI") or "").strip() or None,
            session_secret=(os.environ.get("AMTE_SESSION_SECRET") or "").strip() or None,
            session_ttl_seconds=_int_env("AMTE_SESSION_TTL_SECONDS", 28800, minimum=60),
            session_cookie_secure=_bool_env("AMTE_SESSION_COOKIE_SECURE", False),
            audit_key=(os.environ.get("AMTE_AUDIT_KEY") or "").strip() or None,
            metrics_enabled=_bool_env("AMTE_METRICS_ENABLED", True),
            log_json=_bool_env("AMTE_LOG_JSON", False),
            rate_limit_backend=(os.environ.get("AMTE_RATE_LIMIT_BACKEND") or "memory").strip().lower() or "memory",
            rate_limit_fail_open=_bool_env("AMTE_RATE_LIMIT_FAIL_OPEN", True),
            shutdown_grace_seconds=max(0.0, _float_env("AMTE_SHUTDOWN_GRACE_SECONDS", 5.0)),
            sandbox_mode=(os.environ.get("AMTE_SANDBOX_MODE") or "local").strip().lower() or "local",
            sandbox_image=(os.environ.get("AMTE_SANDBOX_IMAGE") or "python:3.12-alpine").strip()
            or "python:3.12-alpine",
        )
