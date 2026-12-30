"""Finding queries and reviewer labelling (mixin for :class:`amte.store.Store`)."""
from __future__ import annotations

import json
import sqlite3
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any

from amte.dbutil import dumps as _dumps
from amte.dbutil import utc_now
from amte.schemas import Finding

_ALLOWED_LABELS = {"valid_defect", "acceptable_variation", "false_alarm"}


class FindingsMixin:
    """Tenant-scoped finding lookups and label writes with reviewer attribution."""

    tenant_id: str

    if TYPE_CHECKING:

        def _conn(self) -> AbstractContextManager[sqlite3.Connection]: ...

    @staticmethod
    def _finding_from_row(row: sqlite3.Row) -> Finding:
        data = json.loads(row["data_json"])
        data["label"] = row["label"]
        data["label_note"] = row["label_note"]
        data["labeled_at"] = row["labeled_at"]
        data["labeled_by"] = row["labeled_by"]
        return Finding.model_validate(data)

    def finding_label_rows(self) -> list[dict[str, Any]]:
        """Per-finding family/label plus the grader profile of its run (current tenant)."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT f.family, f.label, r.config_json FROM findings f "
                "JOIN runs r ON r.id = f.run_id AND r.tenant_id = f.tenant_id "
                "WHERE f.tenant_id = ?",
                (self.tenant_id,),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                profile = json.loads(row["config_json"]).get("grader_profile", "unknown")
            except (TypeError, ValueError):
                profile = "unknown"
            out.append({"family": row["family"], "label": row["label"], "grader_profile": profile})
        return out

    def get_finding(self, finding_id: str) -> Finding | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM findings WHERE tenant_id = ? AND id = ?", (self.tenant_id, finding_id)
            ).fetchone()
        return self._finding_from_row(row) if row else None

    def label_finding(
        self,
        finding_id: str,
        label: str,
        note: str = "",
        *,
        labeled_by: str | None = None,
    ) -> Finding | None:
        if label not in _ALLOWED_LABELS:
            raise ValueError(f"invalid finding label: {label!r}")
        try:
            note.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("finding note contains an unpaired surrogate") from exc
        reviewer = (labeled_by or "").strip()[:200] or None
        now = utc_now()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM findings WHERE tenant_id = ? AND id = ?", (self.tenant_id, finding_id)
            ).fetchone()
            if row is None:
                return None
            data = json.loads(row["data_json"])
            data["label"] = label
            data["label_note"] = note or None
            data["labeled_at"] = now
            data["labeled_by"] = reviewer
            conn.execute(
                "UPDATE findings SET label = ?, label_note = ?, labeled_at = ?, labeled_by = ?, data_json = ? "
                "WHERE tenant_id = ? AND id = ?",
                (label, note or None, now, reviewer, _dumps(data), self.tenant_id, finding_id),
            )
            updated = conn.execute(
                "SELECT * FROM findings WHERE tenant_id = ? AND id = ?", (self.tenant_id, finding_id)
            ).fetchone()
        return self._finding_from_row(updated)
