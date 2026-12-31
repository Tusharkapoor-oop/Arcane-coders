"""SQLite persistence with tenant isolation, versioned items, runs, findings and labels."""
from __future__ import annotations

import copy
import json
import re
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from amte.audit_chain import audit_key_from_env
from amte.dbutil import dumps as _dumps
from amte.dbutil import utc_now
from amte.schema import (
    _MIGRATIONS,
    DEFAULT_TENANT,
    LATEST_SCHEMA_VERSION,
    TENANT_ID_RE,
)
from amte.schemas import (
    AssessmentSpec,
    CaseResult,
    Finding,
    GradeResult,
    GraderProfileInfo,
    ItemRecord,
    ItemSummary,
    ItemVersionInfo,
    RunConfig,
    RunReport,
    RunSummary,
)
from amte.store_apikeys import ApiKeysMixin
from amte.store_findings import FindingsMixin
from amte.store_idempotency import IdempotencyMixin
from amte.store_jobs import JobsMixin
from amte.store_maintenance import MaintenanceMixin
from amte.store_sessions import SessionsMixin
from amte.store_tenancy import TenancyMixin

__all__ = ["LATEST_SCHEMA_VERSION", "Store", "utc_now"]

_EXPLICIT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,63}$")
_SQLITE_MAX_INT = 2**63 - 1


class Store(
    TenancyMixin,
    ApiKeysMixin,
    FindingsMixin,
    JobsMixin,
    MaintenanceMixin,
    SessionsMixin,
    IdempotencyMixin,
):
    """Tenant-scoped data access.

    Each ``Store`` instance is bound to one ``tenant_id`` (the default is the
    built-in ``"default"`` tenant). ``with_tenant`` returns a lightweight copy
    bound to another tenant; every item/run/case/finding query filters on the
    bound tenant so a caller can never read or mutate another tenant's data.
    """

    def __init__(
        self, db_path: Path | str, tenant_id: str = DEFAULT_TENANT, *, audit_key: str | None = None
    ) -> None:
        if not isinstance(tenant_id, str) or not TENANT_ID_RE.match(tenant_id):
            raise ValueError("invalid tenant id")
        self.db_path = Path(db_path)
        self.tenant_id = tenant_id
        # External chain key (AMTE_AUDIT_KEY); when unset the key lives in the DB.
        self.audit_env_key = audit_key_from_env(audit_key)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def with_tenant(self, tenant_id: str) -> Store:
        """Return a copy bound to ``tenant_id`` (shares the database, keeps hooks)."""
        if not isinstance(tenant_id, str) or not TENANT_ID_RE.match(tenant_id):
            raise ValueError("invalid tenant id")
        clone = copy.copy(self)
        clone.tenant_id = tenant_id
        return clone

    @contextmanager
    def _conn(self, *, foreign_keys: bool = True) -> Iterator[sqlite3.Connection]:  # type: ignore[override]
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA foreign_keys = {'ON' if foreign_keys else 'OFF'}")
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("PRAGMA synchronous = NORMAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        # Table rebuilds must run with foreign_keys OFF (otherwise DROP TABLE
        # cascades into child rows); integrity is checked before committing.
        with self._conn(foreign_keys=False) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("BEGIN IMMEDIATE")
            current = int(conn.execute("PRAGMA user_version").fetchone()[0])
            applied = False
            for version, statements in _MIGRATIONS:
                if version <= current:
                    continue
                for statement in statements:
                    conn.execute(statement)
                # PRAGMA values cannot be bound; ``version`` is an internal int.
                conn.execute(f"PRAGMA user_version = {int(version)}")
                applied = True
            if applied:
                violations = conn.execute("PRAGMA foreign_key_check").fetchall()
                if violations:
                    raise RuntimeError("schema migration violated foreign key constraints")

    def schema_version(self) -> int:
        with self._conn() as conn:
            return int(conn.execute("PRAGMA user_version").fetchone()[0])

    def backup(self, destination: Path | str) -> Path:
        """Write a consistent online backup (safe while WAL-mode connections are open)."""
        dest = Path(destination)
        if dest.resolve() == self.db_path.resolve():
            raise ValueError("backup destination must differ from the database file")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as src:
            target = sqlite3.connect(dest)
            try:
                src.backup(target)
            finally:
                target.close()
        return dest

    # ------------------------------------------------------------------ items
    def create_item(self, spec: AssessmentSpec, item_id: str | None = None) -> ItemRecord:
        if item_id is None:
            item_id = "itm_" + uuid.uuid4().hex[:12]
        elif not _EXPLICIT_ID_RE.match(item_id):
            raise ValueError("item id must match ^[a-z0-9][a-z0-9_-]{1,63}$")
        now = utc_now()
        with self._conn() as conn:
            exists = conn.execute(
                "SELECT 1 FROM items WHERE tenant_id = ? AND id = ?", (self.tenant_id, item_id)
            ).fetchone()
            if exists:
                raise ValueError(f"item '{item_id}' already exists")
            conn.execute(
                "INSERT INTO items (tenant_id, id, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (self.tenant_id, item_id, now, now),
            )
            conn.execute(
                "INSERT INTO item_versions (tenant_id, item_id, version, created_at, spec_json) "
                "VALUES (?, ?, 1, ?, ?)",
                (self.tenant_id, item_id, now, _dumps(spec.model_dump(mode="json"))),
            )
        return ItemRecord(id=item_id, version=1, spec=spec, created_at=now, updated_at=now)

    def update_item(self, item_id: str, spec: AssessmentSpec) -> ItemRecord:
        spec_json = _dumps(spec.model_dump(mode="json"))
        last_error: sqlite3.OperationalError | None = None
        for attempt in range(8):
            now = utc_now()
            try:
                with self._conn() as conn:
                    # Allocate the next version while holding the write lock so two
                    # concurrent PUTs cannot read the same MAX(version).
                    conn.execute("BEGIN IMMEDIATE")
                    row = conn.execute(
                        "SELECT id, created_at FROM items WHERE tenant_id = ? AND id = ?",
                        (self.tenant_id, item_id),
                    ).fetchone()
                    if row is None:
                        raise KeyError(item_id)
                    newest = conn.execute(
                        "SELECT COALESCE(MAX(version), 0) AS v FROM item_versions "
                        "WHERE tenant_id = ? AND item_id = ?",
                        (self.tenant_id, item_id),
                    ).fetchone()["v"]
                    version = int(newest) + 1
                    conn.execute(
                        "INSERT INTO item_versions (tenant_id, item_id, version, created_at, spec_json) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (self.tenant_id, item_id, version, now, spec_json),
                    )
                    conn.execute(
                        "UPDATE items SET updated_at = ? WHERE tenant_id = ? AND id = ?",
                        (now, self.tenant_id, item_id),
                    )
                    created_at = row["created_at"]
                return ItemRecord(id=item_id, version=version, spec=spec, created_at=created_at, updated_at=now)
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or attempt == 7:
                    raise
                last_error = exc
                time.sleep(0.05 * (attempt + 1))
        raise last_error or sqlite3.OperationalError("database is locked")  # pragma: no cover

    def delete_item(self, item_id: str) -> bool:
        """Delete an item, its versions and every run/case/finding it produced."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM items WHERE tenant_id = ? AND id = ?", (self.tenant_id, item_id)
            ).fetchone()
            if row is None:
                return False
            conn.execute(
                "DELETE FROM runs WHERE tenant_id = ? AND item_id = ?", (self.tenant_id, item_id)
            )
            conn.execute(
                "DELETE FROM item_versions WHERE tenant_id = ? AND item_id = ?", (self.tenant_id, item_id)
            )
            conn.execute("DELETE FROM items WHERE tenant_id = ? AND id = ?", (self.tenant_id, item_id))
            return True

    def item_exists(self, item_id: str) -> bool:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM items WHERE tenant_id = ? AND id = ?", (self.tenant_id, item_id)
            ).fetchone()
            return row is not None

    def get_item(self, item_id: str, version: int | None = None) -> ItemRecord | None:
        if version is not None and (version < 1 or version > _SQLITE_MAX_INT):
            return None
        with self._conn() as conn:
            item = conn.execute(
                "SELECT id, created_at, updated_at FROM items WHERE tenant_id = ? AND id = ?",
                (self.tenant_id, item_id),
            ).fetchone()
            if item is None:
                return None
            if version is None:
                row = conn.execute(
                    "SELECT version, created_at, spec_json FROM item_versions "
                    "WHERE tenant_id = ? AND item_id = ? ORDER BY version DESC LIMIT 1",
                    (self.tenant_id, item_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT version, created_at, spec_json FROM item_versions "
                    "WHERE tenant_id = ? AND item_id = ? AND version = ?",
                    (self.tenant_id, item_id, version),
                ).fetchone()
            if row is None:
                return None
            spec = AssessmentSpec.model_validate(json.loads(row["spec_json"]))
            return ItemRecord(
                id=item["id"],
                version=int(row["version"]),
                spec=spec,
                created_at=item["created_at"],
                updated_at=item["updated_at"],
            )

    def list_items(self, *, limit: int | None = None, offset: int = 0) -> list[ItemSummary]:
        sql = """
                SELECT i.id, i.updated_at, v.version, v.spec_json,
                       (SELECT COUNT(*) FROM runs r
                         WHERE r.tenant_id = i.tenant_id AND r.item_id = i.id) AS run_count
                FROM items i
                JOIN item_versions v ON v.tenant_id = i.tenant_id AND v.item_id = i.id
                 AND v.version = (SELECT MAX(version) FROM item_versions
                                   WHERE tenant_id = i.tenant_id AND item_id = i.id)
                WHERE i.tenant_id = ?
                ORDER BY i.updated_at DESC, i.id ASC
                """
        params: list[Any] = [self.tenant_id]
        if limit is not None or offset:
            sql += " LIMIT ? OFFSET ?"
            # SQLite treats LIMIT -1 as "no limit" while still applying OFFSET.
            params.extend([-1 if limit is None else max(0, int(limit)), max(0, int(offset))])
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for row in rows:
            spec = json.loads(row["spec_json"])
            out.append(
                ItemSummary(
                    id=row["id"],
                    title=spec.get("title", ""),
                    question_type=spec.get("question_type", "short_answer"),
                    intended_competency=spec.get("intended_competency", ""),
                    version=int(row["version"]),
                    updated_at=row["updated_at"],
                    run_count=int(row["run_count"]),
                )
            )
        return out

    def list_versions(self, item_id: str) -> list[ItemVersionInfo]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT version, created_at FROM item_versions "
                "WHERE tenant_id = ? AND item_id = ? ORDER BY version ASC",
                (self.tenant_id, item_id),
            ).fetchall()
        return [ItemVersionInfo(version=int(r["version"]), created_at=r["created_at"]) for r in rows]

    # ------------------------------------------------------------------- runs
    def save_run(self, report: RunReport) -> None:
        summary = dict(report.summary)
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO runs (id, tenant_id, item_id, item_version, created_at, config_json, grader_json, "
                "baseline_json, baseline_warning, summary_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    report.run_id,
                    self.tenant_id,
                    report.item_id,
                    report.item_version,
                    report.created_at,
                    _dumps(report.config.model_dump(mode="json")),
                    _dumps(report.grader.model_dump(mode="json")),
                    _dumps(report.baseline.model_dump(mode="json")),
                    report.baseline_warning,
                    _dumps(summary),
                ),
            )
            for idx, case in enumerate(report.cases):
                conn.execute(
                    "INSERT INTO cases (id, tenant_id, run_id, ord, signature, family, data_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        case.id,
                        self.tenant_id,
                        report.run_id,
                        idx,
                        case.signature,
                        case.family.value,
                        _dumps(case.model_dump(mode="json")),
                    ),
                )
            for finding in report.findings:
                data = finding.model_dump(mode="json")
                conn.execute(
                    "INSERT INTO findings (id, tenant_id, run_id, case_id, item_id, signature, family, severity, "
                    "title, data_json, label, label_note, labeled_at, labeled_by) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        finding.id,
                        self.tenant_id,
                        finding.run_id,
                        finding.case_id,
                        finding.item_id,
                        finding.signature,
                        finding.family.value,
                        finding.severity.value,
                        finding.title,
                        _dumps(data),
                        finding.label,
                        finding.label_note,
                        finding.labeled_at,
                        finding.labeled_by,
                    ),
                )

    def delete_run(self, run_id: str) -> bool:
        with self._conn() as conn:
            cursor = conn.execute(
                "DELETE FROM runs WHERE tenant_id = ? AND id = ?", (self.tenant_id, run_id)
            )
            return cursor.rowcount > 0

    def get_run(self, run_id: str) -> RunReport | None:
        with self._conn() as conn:
            run = conn.execute(
                "SELECT * FROM runs WHERE tenant_id = ? AND id = ?", (self.tenant_id, run_id)
            ).fetchone()
            if run is None:
                return None
            case_rows = conn.execute(
                "SELECT data_json FROM cases WHERE tenant_id = ? AND run_id = ? ORDER BY ord ASC",
                (self.tenant_id, run_id),
            ).fetchall()
            finding_rows = conn.execute(
                "SELECT * FROM findings WHERE tenant_id = ? AND run_id = ? ORDER BY rowid ASC",
                (self.tenant_id, run_id),
            ).fetchall()
        cases = [CaseResult.model_validate(json.loads(r["data_json"])) for r in case_rows]
        findings = [self._finding_from_row(r) for r in finding_rows]
        summary = json.loads(run["summary_json"])
        summary["labels"] = self._label_counts(findings)
        return RunReport(
            run_id=run["id"],
            item_id=run["item_id"],
            item_version=int(run["item_version"]),
            created_at=run["created_at"],
            config=RunConfig.model_validate(json.loads(run["config_json"])),
            grader=GraderProfileInfo.model_validate(json.loads(run["grader_json"])),
            baseline=GradeResult.model_validate(json.loads(run["baseline_json"])),
            baseline_warning=run["baseline_warning"],
            summary=summary,
            cases=cases,
            findings=findings,
        )

    def list_runs(
        self, item_id: str, *, limit: int | None = None, offset: int = 0
    ) -> list[RunSummary]:
        sql = (
            "SELECT * FROM runs WHERE tenant_id = ? AND item_id = ? "
            "ORDER BY created_at ASC, rowid ASC"
        )
        params: list[Any] = [self.tenant_id, item_id]
        if limit is not None or offset:
            sql += " LIMIT ? OFFSET ?"
            params.extend([-1 if limit is None else max(0, int(limit)), max(0, int(offset))])
        with self._conn() as conn:
            rows = conn.execute(sql, params).fetchall()
            label_rows = conn.execute(
                "SELECT run_id, label, COUNT(*) AS n FROM findings WHERE tenant_id = ? AND item_id = ? "
                "AND label IS NOT NULL GROUP BY run_id, label",
                (self.tenant_id, item_id),
            ).fetchall()
        label_map: dict[str, dict[str, int]] = {}
        for lr in label_rows:
            label_map.setdefault(lr["run_id"], {})[lr["label"]] = int(lr["n"])
        out = []
        for row in rows:
            summary = json.loads(row["summary_json"])
            config = json.loads(row["config_json"])
            grader = json.loads(row["grader_json"])
            out.append(
                RunSummary(
                    run_id=row["id"],
                    item_id=row["item_id"],
                    item_version=int(row["item_version"]),
                    created_at=row["created_at"],
                    grader_name=grader.get("name", ""),
                    grader_profile=config.get("grader_profile", ""),
                    families=config.get("families", []),
                    total=int(summary.get("total", 0)),
                    passed=int(summary.get("passed", 0)),
                    defects=int(summary.get("defects", 0)),
                    inconclusive=int(summary.get("inconclusive", 0)),
                    by_severity=summary.get("by_severity", {}),
                    labels=self._label_counts_dict(label_map.get(row["id"], {})),
                )
            )
        return out

    @staticmethod
    def _label_counts(findings: list[Finding]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for f in findings:
            if f.label:
                counts[f.label] = counts.get(f.label, 0) + 1
        return counts

    @staticmethod
    def _label_counts_dict(raw: dict[str, int]) -> dict[str, int]:
        return {k: int(v) for k, v in raw.items()}

    def run_verdicts(self, run_id: str) -> dict[str, dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT signature, family, data_json FROM cases WHERE tenant_id = ? AND run_id = ? ORDER BY ord ASC",
                (self.tenant_id, run_id),
            ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            data = json.loads(row["data_json"])
            outcome = data.get("outcome", {})
            out[row["signature"]] = {
                "signature": row["signature"],
                "family": row["family"],
                "title": data.get("title", ""),
                "verdict": outcome.get("verdict"),
                "severity": outcome.get("severity"),
            }
        return out
