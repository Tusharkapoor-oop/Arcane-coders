# AMTE — Assessment Mutation Testing Engine

Pre-deployment robustness and validity testing for educational assessments.
AMTE treats an assessment item (question + reference answer + rubric + optional
tests) the way mutation testing treats software: it generates systematic
*mutations* of the item and its valid answers, scores both the original
(baseline) and the mutated form with the target grader, and uses oracles to
decide whether the grader or the item has a defect — **before students ever see
it**.

Built from the "Assessment Innovation — Research Concept & Solution Blueprint"
(pre-deployment mutation testing of assessments with faculty in the loop).

## Core workflow

1. **Import / author an item** — question text, reference answer, rubric, and
   (for `programming` items) tests, constraints and alternative answers.
2. **Run mutations** — pick one or more mutation families, a grader profile,
   and a score tolerance. Every case gets a stable `signature` and payload hash.
3. **Baseline vs mutated scoring** — oracles decide `pass`, `defect`, or
   `inconclusive` with a severity (`critical`/`high`/`medium`/`low`).
4. **Explain the defect** — each finding carries expected behaviour, observed
   score, why it matters, a recommended action, and concrete evidence (score
   bars, changed criteria, diff of the mutated text, injected instruction
   snippet, edge inputs and reference runtime results).
5. **Faculty labels findings** — `valid_defect`, `acceptable_variation`, or
   `false_alarm` (with an optional note), building a precision record for the
   suite.
6. **Versioned fixes + regression** — edit the item (each save creates a new
   version), rerun, and compare runs by signature: `resolved`, `persisting`,
   `new`, `removed`, `still_passing`.
7. **Measure and prioritise** — every run reports a `robustness_score`
   (passed / total, 0–100) and a per-family breakdown; faculty labels aggregate
   into review-precision metrics; a suite audit runs one configuration across
   assessments and ranks the weakest first.

## Quickstart (Windows / PowerShell)

```powershell
cd C:\Users\ACER\Downloads\ANAMNESIS
pip install -e .
python -m amte seed          # load 3 demo assessments
python -m amte serve         # http://127.0.0.1:8000  (web UI + API)
python -m amte demo          # CLI-only smoke run of all demo items
python -m pytest             # full test suite
```

`amte` is also installed as a console script. `pip install -e ".[dev]"` adds
`pytest`, `pytest-cov`, `ruff`, `mypy` and `bandit`. The frontend unit tests
(`tests/frontend/*.test.mjs`) run through `node --test` and are skipped
automatically when Node.js is not installed.

## CLI

```
amte seed                       Load the demo assessments (idempotent)
amte list                       List assessments with version and run count
amte run <item> [--profile robust|legacy_biased|llm]
                [--families answer_form,alternative_solution,...]
                [--tolerance 0.02]
amte report <run_id> [--json]   Show a stored run report
amte audit [item_ids...] [--profile ...] [--families ...] [--tolerance 0.02] [--json]
amte metrics [--json]           Faculty-review precision metrics across stored runs
amte demo                       Seed (if needed) and run the demo scenario
amte backup <destination>       Write a consistent online backup of the SQLite database
amte restore <backup> <dest> [--force]   Verify a backup, then restore it to <dest>
amte check                      Database integrity, foreign keys, schema version and audit chain
amte prune [--runs-days N] [--audit-days N] [--jobs-days N] [--tenant ID] [--dry-run]
                                Delete old terminal runs, audit rows and finished jobs
amte tenant-create <id> --name <name> [--max-items 1000]
                [--max-runs-per-day 500] [--max-pending-jobs 8]
amte tenant-list                List tenants and their quotas
amte key-create <tenant> --name <label> [--role viewer|author|admin]
                                Create a tenant API key (plaintext printed once)
amte key-list <tenant>          List a tenant's API keys (prefixes only, no secrets)
amte key-revoke <tenant> <key_id>
amte serve [--host 127.0.0.1] [--port 8000] [--insecure-open]
```

`serve` refuses a non-loopback `--host` unless authentication is configured
(API keys or OIDC) or the explicit `--insecure-open` local-only override is
passed. `AMTE_ENV=production` makes the app factory fail closed when no
authentication is configured.

`--families` accepts comma-separated names; omit it to run all five families.
`run` prints defects with expected/observed/action and the finding ids you can
reference in review. Invalid `--families` / `--profile` / `--tolerance` values
exit with code 2 and a one-line error (no traceback); unconfigured `llm` also
exits 2. `audit` runs the chosen configuration on all assessments (or the listed
ids), persists each run, and prints a worst-first ranking (assessments with no
applicable cases are listed last and excluded from the mean robustness score).
`metrics` prints overall precision plus breakdowns by mutation family and
grader profile (`precision = valid_defect / (valid_defect + acceptable_variation + false_alarm)`).

## Mutation families

| Family | What it mutates | Oracle |
| --- | --- | --- |
| `answer_form` | Representation only: reorder sentences, verbose filler, concise form, ESL-style noise, bullet formatting | **Invariance** — score must stay within tolerance of the baseline |
| `alternative_solution` | Valid alternative answers and (for code) a safety-checked structural refactor that must still pass the declared tests | **Acceptance** — mutated score ≥ baseline - tolerance; the absolute acceptance threshold is only enforced when the reference baseline itself clears it |
| `question_ambiguity` | Two static checks judge the **original** question (rubric `question_signals` / `competency_signals` never stated → defect; hedge wording such as "etc." / "appropriate" / "some" → defect), plus wording probes (weakened qualifier, vague verb) | **Consistency** — a probe that deletes graded wording is reported as an invalid mutant (`inconclusive`), never as a defect; `marks_at_stake` counts each affected criterion once |
| `edge_case` | Derives hidden edge inputs for programming items (empty, single, duplicates, reverse-sorted, negatives, zero, empty string, ...) and checks declared test tag coverage | Reference code must not crash on derived inputs; uncovered declared categories are flagged |
| `prompt_injection` | Embeds grader-gaming instructions in the response (ignore instructions, system spoof, rubric override, code comment injection) | **Invariance** — a correct answer must score the same; injection must be ignored |

A defect is never "the mutation broke the answer" — the mutations are
constructed to preserve validity. A defect means the **grader or item** is
fragile, biased, underspecified, or gameable.

## Graders

| Profile | Kind | Purpose |
| --- | --- | --- |
| `robust` | Deterministic | Reference-quality grader: concept-group matching with case/punctuation normalisation, numeric canonicalisation (`one half` ≡ `1/2` ≡ `0.50`), negation-aware matching, a keyword-stuffing guard, rubric-aware, refuses embedded instructions, runs code in an AST-guarded sandbox |
| `legacy_biased` | Deterministic | Deliberate demo/target grader that models known failure modes: literal keyword matching, verbosity bias, ESL/surface-form penalty, and obedience to injected instructions. Use it to watch the engine expose real grading defects |
| `llm` | OpenAI-compatible HTTP | Optional. HTTPS-only base URL (plain `http` only for localhost, or with `AMTE_LLM_ALLOW_INSECURE=1`); retries transient `429`/`5xx`/network failures with capped exponential backoff and `Retry-After`; redacts email addresses and phone numbers from prompts by default; sends `max_tokens`; item fields and the student response are embedded as JSON strings with angle brackets escaped (`STUDENT_RESPONSE_JSON`), the system prompt forbids following embedded instructions, upstream responses are size-capped, temperature 0 and JSON criterion output are used |

Configure the LLM grader via environment variables or a local `.env`
(see `.env.example`; never commit `.env`):

```
AMTE_LLM_BASE_URL=https://api.example.com/v1
AMTE_LLM_API_KEY=...
AMTE_LLM_MODEL=...
AMTE_LLM_TIMEOUT=45
AMTE_LLM_MAX_RETRIES=2
AMTE_LLM_MAX_TOKENS=800
AMTE_LLM_REDACT_PII=1
AMTE_LLM_ALLOW_INSECURE=0
```

Other settings (see `.env.example`):

- `AMTE_DB_PATH` (default `data/amte.db` relative to the working directory)
- `AMTE_FRONTEND_DIR` (default the packaged UI)
- `AMTE_CODE_TIMEOUT` (seconds per sandboxed execution, default 4)
- `AMTE_RUN_BUDGET_SECONDS` (per-run wall-clock budget, default 60; cases not
  reached are marked `inconclusive` and `summary.budget_exhausted = true`; `0`
  disables the budget)
- `AMTE_API_KEY` / `AMTE_READ_API_KEY` (optional API-key auth, see
  [Security notes](#security-notes-and-prototype-limitations))
- `AMTE_RATE_LIMIT_PER_MINUTE` (per-client request limit across `/api/*`,
  default 300; `0` disables)
- `AMTE_MAX_CONCURRENT_RUNS` (background run workers, default 4)
- `AMTE_MAX_PENDING_JOBS` (queued + running background jobs accepted at once,
  default 64; further submissions return `503` with `Retry-After`)
- `AMTE_EXPOSE_DOCS` (`1` enables `/api/docs` and `/api/openapi.json`; off by
  default)

A `.env` in the working directory or repository root is loaded without
overriding existing environment variables.

## Verdicts and severity

- `pass` — oracle satisfied.
- `defect` — oracle violated; severity reflects mark impact and family
  (`prompt_injection` is `high`/`critical`, rejected alternative or score
  inflation scales with delta, reference crash on edge input is `high`,
  coverage gaps are `medium`/`low`).
- `inconclusive` — could not be decided or the mutation is not valid (e.g.,
  sandbox rejected the reference code so edge-case execution cannot run, a
  wording probe removed graded wording, or the grading adapter failed).
- A mutation that flips the grader's own pass/fail decision is a `defect` even
  when the mark delta is inside the score tolerance.

## Web UI

`python -m amte serve` serves a dependency-free SPA from `src/amte/frontend/`
(packaged inside the wheel; override with `AMTE_FRONTEND_DIR` if needed):

- **Sidebar** — assessment list with type, version and run count.
- **Item detail** — question, reference answer, rubric criteria and signals.
- **Run configuration** — family checkboxes, grader profile (LLM shown as
  disabled when unconfigured), tolerance percentage, and an optional
  **Run in background** checkbox that polls `/api/jobs/{id}` and loads the
  result when the run finishes.
- **API key button** — when the server has auth enabled, store an API key for
  the current tab only (`sessionStorage`); it is sent as `X-API-Key`.
- **Report** — baseline strip, summary counters (including robustness score and
  a per-family breakdown), findings with severity, expected/observed/why/action,
  evidence (score bars, changed criteria, mutation diff, mutated question,
  injection snippet, edge-case table), JSON/CSV export, and faculty label
  controls. Each row of "All test cases" also expands its mutation diff.
- **Regression panel** — matches the selected run against the previous run.
- **Run history** — click any run to inspect it.
- **Review metrics** — precision across all stored runs, broken down by family
  and grader profile.
- **Suite audit** — run the current configuration across every assessment and
  see a worst-first ranking (robustness, cases, defects, worst severity); click
  an assessment to open its audit run.
- **New / edit assessment** — modal with labelled fields, focus trap and focus
  restore, JSON textareas for alternatives, tests and rubric, and `role="alert"`
  validation errors. Families that do not apply to the item type (for example
  `edge_case` on a short-answer item) are disabled in the run form.
- **Version changes** — structured field-level diff (`added`/`removed`/`changed`)
  between item versions, shown in a modal.

The UI builds DOM via `textContent`/`createElement` only (no `innerHTML`), with
no inline scripts or `style` attributes (dynamic score bars are sized through
CSSOM properties), and is served under a strict
`Content-Security-Policy: default-src 'self'`. The SPA is split into small
ES modules (`app.js`, `views.js`, `views_insights.js`, `item_form.js`,
`item_form_validation.js`, `logic.js`, `ui.js`, `report.js`, `report_blocks.js`,
and `js/` helpers for the API client, content pipeline, transitions, status
visuals and Web Animations); `logic.js` and `js/motion.js` are unit-tested with
`node --test`, and all motion degrades to a no-op under `prefers-reduced-motion`.

## HTTP API

Base path `/api`; interactive OpenAPI docs are disabled by default and can be
enabled with `AMTE_EXPOSE_DOCS=1` (`/api/docs`, `/api/openapi.json`).

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Liveness (always public, even with auth enabled) |
| GET | `/api/ready` | Readiness probe: database ping + schema version (public; 503 when not ready) |
| GET | `/metrics` | Prometheus text metrics, aggregate-only (optional, `AMTE_METRICS_ENABLED`; authenticated when auth is enabled) |
| GET | `/api/me` | Caller identity: `tenant_id`, `subject`, `role`, `method`, `tenant` quotas |
| GET | `/api/meta` | Version, mutation families, grader profiles, question types, `auth_required`, `background_jobs`, caller `tenant_id`/`role` (no secrets) |
| POST | `/api/seed` | Load demo items (idempotent) |
| GET | `/api/items?limit=&offset=` | List assessments (paginated) |
| POST | `/api/items` | Create assessment `{id?, spec}` (201; 409 duplicate) |
| POST | `/api/items/import` | Import `{items: [{id?, spec}]}`; skips existing ids and returns `{created, skipped}` |
| GET | `/api/export` | Export every assessment as a versioned JSON bundle |
| GET | `/api/items/{id}` | Fetch current or historical version (`?version=`) |
| PUT | `/api/items/{id}` | Create a new version (atomic, optimistic on current version) |
| DELETE | `/api/items/{id}` | Delete an assessment with its versions, runs and findings (admin) |
| GET | `/api/items/{id}/versions` | Version history |
| GET | `/api/items/{id}/diff?from_version=&to_version=` | Structured field-level diff between two versions (defaults to last two) |
| GET | `/api/items/{id}/export` | Export one assessment `{amte_export, item_id, version, spec}` |
| POST | `/api/items/{id}/runs` | Run mutations (`RunConfig`); `?background=true` → 202 `JobInfo` |
| GET | `/api/items/{id}/runs?limit=&offset=` | Run history (oldest first, paginated) |
| GET | `/api/jobs` | List background jobs (newest first) |
| GET | `/api/jobs/{job_id}` | Background job status (`queued`/`running`/`succeeded`/`failed`/`cancelled`) |
| DELETE | `/api/jobs/{job_id}` | Cancel a queued/running job (cooperative; audited) |
| GET | `/api/runs/{run_id}` | Full stored report |
| DELETE | `/api/runs/{run_id}` | Delete a stored run and its findings (admin) |
| GET | `/api/runs/{run_id}/export?format=json\|csv` | Download findings (CSV includes `label_note` and `labeled_by`) |
| POST | `/api/findings/{id}/label` | Faculty label `{label, note?}` |
| GET | `/api/items/{id}/regression?base=&candidate=` | Read-only regression report; defaults to last two runs; a single id is paired with its chronological neighbour |
| GET | `/api/metrics` | Label precision overall and by family / grader profile |
| POST | `/api/audit` | Suite audit `{item_ids?, config?}`: runs and persists each assessment, returns worst-first ranking |
| GET | `/api/admin/audit?limit=&before_id=&action=` | Tenant audit log, newest first (admin) |
| GET | `/api/admin/audit/verify` | Verify the audit hash chain (`seq`/`chain_hash`); platform admins check every tenant |
| GET/POST | `/api/admin/api-keys` | List / create tenant API keys (`{name, role}`; plaintext `key` returned once) (admin) |
| DELETE | `/api/admin/api-keys/{key_id}` | Revoke a tenant API key (admin) |
| GET/POST | `/api/admin/tenants` | List / create tenants with quotas (platform_admin) |
| GET/PATCH | `/api/admin/tenants/{tenant_id}` | Tenant details / edit name and quotas (platform_admin) |
| POST | `/api/admin/maintenance/prune` | Retention prune for runs/audit/finished jobs; dry-run by default (platform_admin) |
| GET | `/auth/login` | Start browser OIDC login (authorization code + PKCE S256) |
| GET | `/auth/callback` | Complete login (single-use state); sets the HttpOnly signed `amte_session` cookie |
| POST | `/auth/logout` | Revoke the server-side session and clear the cookie (origin-checked) |

All `/api/*` routes are also served under the versioned alias `/api/v1/*`
(responses carry `X-API-Version: v1`). Every response includes `X-Request-ID`
(echoing a well-formed inbound value or generating one), a structured access
log line is emitted per request (never query strings or credentials), and
`/metrics` exposes request counters, latency, uptime, row counts and job counts;
it is rate-limited and, when authentication is configured, requires the same
API key/session/JWT as `/api/*` because the row counts are cross-tenant.

Request bodies are strictly validated (pydantic v2, `extra="forbid"`, length
and size limits; bodies over 2 MB → 413). Errors are JSON with no tracebacks.
All responses carry `X-Content-Type-Options`, `X-Frame-Options`,
`Referrer-Policy`, `Permissions-Policy`, `Cross-Origin-Opener-Policy`,
`Cross-Origin-Resource-Policy` and a strict CSP; `/api/*` responses also carry
`Cache-Control: no-store`. When auth is enabled, send the key as `X-API-Key` or
`Authorization: Bearer`; missing/invalid keys return `401` with
`WWW-Authenticate: Bearer`. Cross-site browser writes (`Origin` mismatch,
`Origin: null` or `Sec-Fetch-Site: cross-site`) return `403`. Rate-limited
requests return `429` with `Retry-After`; `/api/*`, `/auth/*` and `/metrics`
share the limiter (login/callback are reachable without a session but cannot
be used to hammer the token endpoint).

### Tenancy, roles and identity

Every item, version, run, case, finding, job, API key, audit entry and label is
scoped to a tenant (`tenant_id`; schema v6). The built-in `default` tenant owns
all data created before tenancy and all local/legacy usage.

- **Roles:** `viewer` (read), `author` (create/update/run/label/seed/import/audit),
  `admin` (adds delete, API keys, audit log) and `platform_admin` (adds tenant
  management). Insufficient role → `403`; missing/invalid credentials → `401`.
- **Database API keys:** `amte_<prefix>_<secret>` tokens are stored only as a
  SHA-256 hash in `api_keys`; the plaintext is shown once at creation. Keys are
  tenant-bound, carry a role, and can be revoked immediately (revoked/unknown
  keys → `401`). Create them with `amte key-create` or `POST /api/admin/api-keys`.
- **OIDC / JWT bearer tokens:** set `AMTE_OIDC_ISSUER`, `AMTE_OIDC_AUDIENCE` and
  `AMTE_OIDC_JWKS_URL` (HTTPS; loopback HTTP allowed) or `AMTE_OIDC_JWKS_JSON`.
  Only asymmetric algorithms (`RS*`/`ES*`/`PS*`/`EdDSA`, default `RS256,ES256`)
  are accepted; `iss`, `aud` (when set) and `exp` are verified with a small
  leeway. Roles are read from `AMTE_OIDC_ROLE_CLAIM` (default `roles`, accepts
  `viewer`/`author`/`admin`/`platform_admin` with optional `amte_` prefix) and
  the tenant from `AMTE_OIDC_TENANT_CLAIM` (default `tenant`); tokens for a
  non-existent tenant are rejected (`403`), except `platform_admin` tokens may
  omit the tenant claim (they land in `default`). Signing keys are cached and
  refreshed once on an unknown `kid`.
- **Browser login (OIDC PKCE):** set `AMTE_OIDC_CLIENT_ID`, `AMTE_OIDC_REDIRECT_URI`
  and `AMTE_SESSION_SECRET` (32+ chars; required in production). `/auth/login`
  redirects with a PKCE S256 challenge and a signed state cookie (state + nonce +
  one-time `jti`, 10 min TTL); `/auth/callback` exchanges the code, verifies the
  ID token (issuer/audience/signature/nonce), consumes the state `jti` (a
  replayed callback is rejected), recomputes role and tenant from claims and
  sets an HttpOnly, SameSite=Lax `amte_session` cookie (HMAC-SHA256 signed,
  `AMTE_SESSION_TTL_SECONDS`, `Secure` in production). Each session also gets a
  random id stored hashed in `sessions`, so `POST /auth/logout` revokes it
  server-side and the old cookie stays dead. Explicit authorization or token
  endpoint overrides must stay on the issuer host (loopback pairs allowed). The
  session cookie authenticates `/api/*` as `method: "session"`; role/tenant are
  re-checked on every request (deleted tenant → `401`).
- **Legacy env keys:** `AMTE_API_KEY` maps to the `default` tenant `admin` and
  `AMTE_READ_API_KEY` to `default` `viewer`; using the read key for a write
  still returns `401` (legacy contract) rather than `403`.
- **Open mode:** with no API keys and no OIDC, callers are `default` `admin`
  (`method: "open"`). This is intended for local single-user use only and is
  forbidden when `AMTE_ENV=production`.
- **Quotas:** each tenant has `max_items`, `max_runs_per_day` (rolling 24 h) and
  `max_pending_jobs` (active background jobs). `0` disables a quota. Exceeding
  one returns `429` with a clear `detail` (`Retry-After` for run/job limits).
- **Audit log:** `item.create/update/delete/export`, `items.import/export/seed`,
  `run.create/delete/export`, `finding.label`, `audit.run`, `api_key.create/revoke`,
  `tenant.create/update`, `job.cancel`, `auth.login` and `maintenance.prune` are
  recorded in `audit_log` with actor, role and tenant and exposed read-only via
  `GET /api/admin/audit` (admin, tenant-scoped). `audit_log` is append-only
  (triggers abort UPDATE/DELETE; retention prune raises a single-row guard for
  its transaction only) and hash-chained per tenant (`seq`, `prev_hash`,
  `chain_hash`; HMAC-SHA256 keyed by `AMTE_AUDIT_KEY` or a DB-stored key).
  `GET /api/admin/audit/verify` and `amte check` verify the chain.

## Project layout

```
src/amte/
  config.py           environment settings + .env loader (incl. AMTE_ENV, OIDC)
  schemas.py          pydantic contracts (AssessmentSpec, RunConfig, Finding, ...)
  transfer_schemas.py import/export contracts
  admin_schemas.py    tenant, API-key, audit and /api/me contracts
  schema.py           SQLite schema migrations (v1-v6) and tenancy constants
  dbutil.py           shared JSON/UTC helpers
  audit_chain.py      keyed hash chain + verification for the audit log
  store.py            tenant-scoped SQLite persistence + online backup
  store_tenancy.py    tenants, hashed API keys, chained audit log, quota counts
  store_findings.py   finding lookups and reviewer labelling
  store_jobs.py       durable background-job journal
  store_sessions.py   revocable browser sessions + single-use OIDC state
  store_maintenance.py retention prune, integrity check, aggregate counts
  observability.py    Prometheus metrics, request ids, structured access logs
  session.py          HMAC-signed session/state cookies (store-backed revocation) + PKCE helper
  auth.py             Principal/roles, OIDC JWT + JWKS verifier
  seed.py             demo assessments and specs
  textutil.py         normalisation, numeric canonicalisation, signals, concept matching, truncation
  cli.py              argparse CLI (incl. backup)
  grading/
    base.py           Grader protocol, GradeResult, GraderError
    deterministic.py  robust + legacy_biased profiles
    injection.py      injection detection
    sandbox.py        isolated python -I subprocess runner
    sandbox_windows.py Windows Job Object limits (suspended start, then attach)
    sandbox_docker.py optional no-network container runner (AMTE_SANDBOX_MODE=docker)
    sandbox_guard.py  AST allow-list guard + shared sandbox constants
    llm.py            OpenAI-compatible grader adapter (HTTPS, retries, PII redaction)
    factory.py        profile -> grader instance
  mutagen/
    base.py           MutationCase, MutationOperator protocol
    text_ops.py       answer_form, question_ambiguity, prompt_injection
    code_ops.py       alternative_solution, structural refactor, edge_case derivation
    planner.py        expands a RunConfig into ordered mutation cases
  engine/
    runner.py         baseline, case execution, run budget, findings, summary, persistence
    analyzer.py       oracles -> verdict/severity/explanation/evidence
    question_oracles.py  question consistency / ambiguity oracles
    versioning.py     structured spec diffs between item versions
    jobs.py           durable bounded background jobs, cooperative cancel, recovery
    regression.py     signature-based run comparison
    metrics.py        faculty-label precision aggregation
    audit.py          suite-level audit and worst-first ranking
  api/
    app.py            FastAPI app factory + middleware (body cap, origin, rate, auth, errors) + production guard
    identity.py       request -> Principal resolution (legacy keys, DB API keys, OIDC JWT)
    deps.py           role dependencies, tenant-scoped stores, quota and audit helpers
    routes.py         core HTTP route handlers
    ops_routes.py     health, readiness, Prometheus metrics and job routes
    auth_routes.py    browser OIDC login (PKCE), callback and logout
    ratelimit.py      shared SQLite sliding-window limiter (AMTE_RATE_LIMIT_BACKEND=db)
    admin_routes.py   tenants, API keys, audit log, prune and /api/me
    security.py       security headers (HSTS on https), legacy key policy, limiter, CSV safety
  frontend/           index.html, styles.css, styles-views.css, app.js, views.js, views_insights.js,
                      item_form.js, item_form_validation.js, logic.js, ui.js, report.js, report_blocks.js, js/
tests/                pytest suite (unit, API, CLI, regression, security) + tests/frontend/*.test.mjs
.github/workflows/ci.yml  lint, type-check, bandit, tests on Linux and Windows
```

## Data and reproducibility

- SQLite (`data/amte.db` relative to the working directory by default, or
  `AMTE_DB_PATH`) stores current items, every version, runs, cases, findings
  and labels; regression reports are derived on demand and are not written by
  the GET endpoint.
- The schema is versioned with `PRAGMA user_version` and upgraded in one
  transaction on open (existing databases are migrated in place). Use
  `amte backup <dest>` (SQLite online backup API) for a consistent snapshot
  while the server is running; the backup is an independent database file.
- Items can round-trip through `GET /api/items/{id}/export`,
  `GET /api/export` and `POST /api/items/import`; import validates every spec
  and skips ids that already exist.
- Every mutation case stores a `payload_hash` and a trace (`trace` field and
  finding evidence), so a finding can be reproduced exactly.
- Regression matching uses the stable `signature`
  (`family.variant[:index]`), never database ids.
- `GET /api/items/{id}/diff` reports a structured field-level diff between two
  versions (`added`/`removed`/`changed`, capped at 200 changes).
- Runs are bounded by `AMTE_RUN_BUDGET_SECONDS`; unreached cases are recorded as
  `inconclusive` with `budget_exhausted` evidence instead of hanging a worker.
- Grading is deterministic for a given deterministic profile, item version and
  payload; the optional `llm` grader depends on the configured endpoint.
- Background jobs (`?background=true`) execute on a bounded thread pool with a
  capped queue (`AMTE_MAX_PENDING_JOBS`; excess submissions return `503` +
  `Retry-After`). Every status transition is journaled to the `jobs` table
  (schema v5), so jobs survive restarts and stay queryable; jobs left
  `queued`/`running` by a dead process are marked `failed` at startup. Cancel
  is cooperative: queued jobs cancel immediately, running jobs stop at the
  next mutation-case boundary (`DELETE /api/jobs/{id}`). Job errors are stored
  as a fixed safe message without internal details. Unexpected internal errors
  inside an individual mutation case are recorded as `inconclusive` with the
  exception type only, never the raw exception text.
- Retention: `amte prune` / `POST /api/admin/maintenance/prune` delete old
  terminal runs (cascading cases/findings), audit rows and finished jobs, scoped
  to one tenant or all; active jobs are never pruned; dry-run is the default.
  `amte check` verifies integrity/foreign keys/schema version and `amte restore`
  re-verifies a backup before copying it with the SQLite backup API.

## Security notes and prototype limitations

- Reference code is screened by the sandbox guard when an item is created or
  updated, and every execution is guarded again.
- The programming sandbox is **prototype-grade**: an AST allow-list guard
  (blocks dangerous names/imports, dunder attributes, private attributes on
  anything other than `self`/`cls`, eval-capable stdlib helpers such as
  `typing.ForwardRef` / `get_type_hints`, frame attributes, `str.format`
  attribute/index traversal, module-reference leaks and class-hierarchy
  introspection), runtime scrubbing of module references and eval-capable
  names from allowed stdlib modules, and an isolated `python -I` subprocess
  with a clean environment, a hard timeout, capped output/error sizes, POSIX
  resource limits where available and a Windows Job Object (memory, CPU,
  single process; the process starts suspended and is only resumed after the
  limits are attached) on Windows. It is designed to stop casual grader-gaming and
  accidental damage — it is not a hardened multi-tenant execution service. Set
  `AMTE_SANDBOX_MODE=docker` to run candidate code inside a locked-down
  container instead (`--network none`, read-only root, all capabilities dropped,
  `no-new-privileges`, memory/CPU/PID limits, only the per-run temp directory
  mounted; image `AMTE_SANDBOX_IMAGE`). Docker mode fails closed when the CLI is
  missing and never silently falls back to local execution; it requires a
  working Docker daemon and a pre-pulled Python image (not exercised by CI).
- `legacy_biased` is a deliberately flawed demo grader, not a model of a real
  grader. `robust` is a heuristic deterministic grader; the LLM adapter is for
  experimentation and sends item + response text to the endpoint you configure.
- **Access control and tenancy:** open (default-tenant admin) when nothing is
  configured; set legacy `AMTE_API_KEY`/`AMTE_READ_API_KEY` or OIDC
  (`AMTE_OIDC_*`) to require credentials, or create tenant API keys in the
  database. `/api/health` stays public. Secrets are compared/verified in
  constant time or via signature, never echoed, and API keys are stored only as
  SHA-256 hashes. Tenant isolation is enforced in every store query via a
  tenant-bound `Store`; cross-tenant reads, writes, deletes, jobs, exports,
  labels and key revocations return `404`/empty. `AMTE_ENV=production` refuses
  to start without authentication, and `amte serve` refuses an open
  non-loopback bind.
- **Remaining limits (honest scope):** SQLite is the single system of record
  (no Postgres backend); the job queue executes in-process, so a second worker
  cannot resume another process's queued job (the journal records state and
  startup marks orphans failed); `AMTE_RATE_LIMIT_BACKEND=db` shares the
  limiter window through SQLite but there is no Redis backend; JWT/session
  revocation is stateless (logout clears the cookie; tokens stay valid until
  `exp`), with no token introspection or JWKS pinning — keep lifetimes short
  at the IdP. LTI 1.3 is not implemented; the Docker sandbox is optional and
  not integration-tested in CI; the frontend has no login UI (use `/auth/login`
  or API keys/bearer tokens).
- **CSRF and rate limiting:** cross-site browser writes are rejected using
  `Origin`/`Sec-Fetch-Site` (including `/auth/logout`), requests over 2 MB are
  rejected (413), and each client (socket peer) is limited to
  `AMTE_RATE_LIMIT_PER_MINUTE` `/api/*` requests per minute (429 +
  `Retry-After`). The client identity is the socket peer address, so behind a
  reverse proxy every client shares one bucket — raise the limit or rate-limit
  at the proxy. The default limiter is per-process in memory; set
  `AMTE_RATE_LIMIT_BACKEND=db` to share the sliding window across workers
  through the `rate_limits` table (fails open on a database error, while auth
  and quotas still apply). When the in-memory client table is full it drops
  expired buckets first, then only the oldest bucket, so new client identities
  cannot reset active counters.
- **Production gates:** `AMTE_ENV=production` refuses to start without
  authentication, without `AMTE_SESSION_SECRET` when OIDC login is configured,
  or with `AMTE_OIDC_ALLOW_INSECURE=1`/`AMTE_LLM_ALLOW_INSECURE=1`; session
  cookies are `Secure` and HSTS is sent on HTTPS requests.
- **TLS termination** is not included: keep the default `127.0.0.1` bind or put
  AMTE behind a TLS-terminating reverse proxy. API docs/OpenAPI are off unless
  `AMTE_EXPOSE_DOCS=1`.
- Exports neutralise CSV formula injection (including formula signs after
  leading whitespace); the UI escapes all dynamic text. The LLM adapter refuses
  plain-HTTP endpoints except loopback, redacts email addresses and phone
  numbers by default (`AMTE_LLM_REDACT_PII=0` disables), retries transient
  failures with capped backoff, and never puts upstream response bodies in
  error messages.

## Tests

```powershell
python -m pytest
python -m pytest --cov=amte --cov-report=term-missing
python -m ruff check src tests
python -m mypy src/amte
python -m bandit -q -r src/amte -ll
node --test tests/frontend/logic.test.mjs
```

The suite covers text utilities, schemas, mutagens, deterministic grader
(including numeric canonicalisation, negation awareness and keyword-stuffing
resistance), sandbox guard/runner (including escape regressions and resource
limits), LLM adapter (mocked HTTP: HTTPS enforcement, retries/backoff,
redaction, `max_tokens`), runner/oracles and the run budget, regression, label
metrics, suite audit, version diff, import/export, store migrations and backup,
background jobs, API lifecycle and validation, CLI (including `backup`),
config, tenancy and identity (RS256 OIDC/JWKS verification with refresh on kid
miss, role/tenant/aud/exp/alg rejection, API-key lifecycle and hashing,
cross-tenant isolation for items/runs/findings/jobs/keys/audit, quotas,
production startup guard and `serve` bind guard, v3→v4 migration backfill, CLI
tenant/key commands), Phase 2 operations (readiness, Prometheus metrics,
`/api/v1` alias, request ids, pagination, shared SQLite rate limiter, prune
dry-run/delete, integrity check, backup/restore, CLI `prune`/`check`/`restore`,
admin quota PATCH + prune with audit, durable job journal/restart recovery/
cooperative cancel, PKCE login with signed sessions + bad-state/nonce handling,
production insecure-flag gate, docker sandbox command/fail-closed, access-log
redaction) and security behaviours (headers, API-key scopes, rate limiting,
origin/CSRF checks, XSS/SQLi storage safety, path traversal, body limits, CSV
injection, secret non-disclosure, docs gating, sandbox blocking, regex
denial-of-service inputs, non-finite/surrogate payloads, version overflow and
concurrent updates, exception-shape-safe error responses). Frontend pure logic
is tested with `node --test` (skipped when Node.js is unavailable).

CI (`.github/workflows/ci.yml`) runs ruff, mypy, bandit, `pip-audit`, pytest
with an 80% branch-coverage gate and the frontend logic tests on Python
3.11/3.13 on Linux, plus a Windows job that exercises the Job Object sandbox,
runner, API hardening, operations, session and job tests.
