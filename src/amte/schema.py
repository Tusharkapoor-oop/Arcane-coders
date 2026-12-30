"""SQLite schema migrations (keyed by ``PRAGMA user_version``) and shared constants."""
from __future__ import annotations

import re

DEFAULT_TENANT = "default"
TENANT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,63}$")

DEFAULT_MAX_ITEMS = 1000
DEFAULT_MAX_RUNS_PER_DAY = 500
DEFAULT_MAX_PENDING_JOBS = 8

# Ordered migrations. Each entry is a list of individual statements so the whole
# migration runs in one transaction (executescript would implicitly commit).
# v4 rebuilds the item tables with composite (tenant_id, id) keys and adds
# tenant_id to runs/cases/findings; it runs with foreign_keys OFF and the store
# verifies ``PRAGMA foreign_key_check`` before committing.
_MIGRATIONS: list[tuple[int, list[str]]] = [
    (
        1,
        [
            """
            CREATE TABLE IF NOT EXISTS items (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS item_versions (
                item_id TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
                version INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                spec_json TEXT NOT NULL,
                PRIMARY KEY (item_id, version)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY,
                item_id TEXT NOT NULL,
                item_version INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                config_json TEXT NOT NULL,
                grader_json TEXT NOT NULL,
                baseline_json TEXT NOT NULL,
                baseline_warning TEXT,
                summary_json TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS cases (
                id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                ord INTEGER NOT NULL,
                signature TEXT NOT NULL,
                family TEXT NOT NULL,
                data_json TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS findings (
                id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                case_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                signature TEXT NOT NULL,
                family TEXT NOT NULL,
                severity TEXT NOT NULL,
                title TEXT NOT NULL,
                data_json TEXT NOT NULL,
                label TEXT,
                label_note TEXT,
                labeled_at TEXT
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_versions_item ON item_versions(item_id)",
            "CREATE INDEX IF NOT EXISTS idx_runs_item ON runs(item_id)",
            "CREATE INDEX IF NOT EXISTS idx_cases_run ON cases(run_id)",
            "CREATE INDEX IF NOT EXISTS idx_findings_run ON findings(run_id)",
        ],
    ),
    (
        2,
        [
            "CREATE INDEX IF NOT EXISTS idx_findings_item_sig ON findings(item_id, signature)",
        ],
    ),
    (
        3,
        [
            # Regression reports are derived on demand; the legacy cache table is dead.
            "DROP TABLE IF EXISTS regressions",
        ],
    ),
    (
        4,
        [
            "CREATE TABLE IF NOT EXISTS tenants ("
            " id TEXT PRIMARY KEY,"
            " name TEXT NOT NULL,"
            " created_at TEXT NOT NULL,"
            " max_items INTEGER NOT NULL DEFAULT 1000,"
            " max_runs_per_day INTEGER NOT NULL DEFAULT 500,"
            " max_pending_jobs INTEGER NOT NULL DEFAULT 8"
            ")",
            "INSERT OR IGNORE INTO tenants (id, name, created_at, max_items, max_runs_per_day, max_pending_jobs)"
            " VALUES ('default', 'Default', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), 1000, 500, 8)",
            "CREATE TABLE IF NOT EXISTS api_keys ("
            " id TEXT PRIMARY KEY,"
            " tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,"
            " name TEXT NOT NULL,"
            " prefix TEXT NOT NULL,"
            " key_hash TEXT NOT NULL UNIQUE,"
            " role TEXT NOT NULL,"
            " created_at TEXT NOT NULL,"
            " created_by TEXT,"
            " last_used_at TEXT,"
            " revoked_at TEXT"
            ")",
            "CREATE INDEX IF NOT EXISTS idx_api_keys_tenant ON api_keys(tenant_id)",
            "CREATE TABLE IF NOT EXISTS audit_log ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " tenant_id TEXT NOT NULL,"
            " at TEXT NOT NULL,"
            " actor TEXT NOT NULL,"
            " actor_role TEXT NOT NULL,"
            " action TEXT NOT NULL,"
            " resource_type TEXT,"
            " resource_id TEXT,"
            " detail_json TEXT NOT NULL"
            ")",
            "CREATE INDEX IF NOT EXISTS idx_audit_tenant_at ON audit_log(tenant_id, id)",
            # Items: composite primary key (tenant_id, id) so tenants may reuse ids.
            "CREATE TABLE items_v4 ("
            " tenant_id TEXT NOT NULL,"
            " id TEXT NOT NULL,"
            " created_at TEXT NOT NULL,"
            " updated_at TEXT NOT NULL,"
            " PRIMARY KEY (tenant_id, id)"
            ")",
            "INSERT INTO items_v4 (tenant_id, id, created_at, updated_at)"
            " SELECT 'default', id, created_at, updated_at FROM items",
            "DROP TABLE items",
            "ALTER TABLE items_v4 RENAME TO items",
            "CREATE INDEX IF NOT EXISTS idx_items_tenant ON items(tenant_id, updated_at)",
            # Item versions reference the composite key.
            "CREATE TABLE item_versions_v4 ("
            " tenant_id TEXT NOT NULL,"
            " item_id TEXT NOT NULL,"
            " version INTEGER NOT NULL,"
            " created_at TEXT NOT NULL,"
            " spec_json TEXT NOT NULL,"
            " PRIMARY KEY (tenant_id, item_id, version),"
            " FOREIGN KEY (tenant_id, item_id) REFERENCES items(tenant_id, id) ON DELETE CASCADE"
            ")",
            "INSERT INTO item_versions_v4 (tenant_id, item_id, version, created_at, spec_json)"
            " SELECT 'default', item_id, version, created_at, spec_json FROM item_versions",
            "DROP TABLE item_versions",
            "ALTER TABLE item_versions_v4 RENAME TO item_versions",
            "CREATE INDEX IF NOT EXISTS idx_versions_item ON item_versions(tenant_id, item_id)",
            # Runs, cases and findings keep their globally unique ids; tenancy is
            # enforced with an indexed tenant_id column on every query.
            "ALTER TABLE runs ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default'",
            "ALTER TABLE cases ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default'",
            "ALTER TABLE findings ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default'",
            "ALTER TABLE findings ADD COLUMN labeled_by TEXT",
            "CREATE INDEX IF NOT EXISTS idx_runs_tenant_item ON runs(tenant_id, item_id)",
            "CREATE INDEX IF NOT EXISTS idx_cases_tenant_run ON cases(tenant_id, run_id)",
            "CREATE INDEX IF NOT EXISTS idx_findings_tenant_item_sig ON findings(tenant_id, item_id, signature)",
        ],
    ),
    (
        5,
        [
            # Durable background-job journal (survives restarts, supports cancel).
            "CREATE TABLE IF NOT EXISTS jobs ("
            " job_id TEXT PRIMARY KEY,"
            " tenant_id TEXT NOT NULL,"
            " item_id TEXT NOT NULL,"
            " status TEXT NOT NULL,"
            " grader_profile TEXT NOT NULL,"
            " run_id TEXT,"
            " error TEXT,"
            " created_at TEXT NOT NULL,"
            " started_at TEXT,"
            " finished_at TEXT"
            ")",
            "CREATE INDEX IF NOT EXISTS idx_jobs_tenant_created ON jobs(tenant_id, created_at)",
            "CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)",
            # Shared rate-limit buckets for multi-worker deployments (optional backend).
            "CREATE TABLE IF NOT EXISTS rate_limits (bucket TEXT NOT NULL, at REAL NOT NULL)",
            "CREATE INDEX IF NOT EXISTS idx_rate_limits_bucket_at ON rate_limits(bucket, at)",
        ],
    ),
]

LATEST_SCHEMA_VERSION = _MIGRATIONS[-1][0]
