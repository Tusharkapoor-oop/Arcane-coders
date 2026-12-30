"""Suite-level audit: run mutation tests across assessments and rank the weakest."""
from __future__ import annotations

from amte.config import Settings
from amte.engine.runner import MutationRunner
from amte.schemas import (
    SEVERITY_ORDER,
    AuditItemResult,
    AuditReport,
    RunConfig,
)
from amte.store import Store, utc_now


def run_audit(
    store: Store,
    settings: Settings,
    config: RunConfig,
    item_ids: list[str] | None = None,
) -> AuditReport:
    """Run ``config`` against every assessment (or ``item_ids``) and rank them.

    Each assessment run is persisted normally so it appears in history and can
    be labelled/compared later. Covered results are sorted worst-first: lowest
    robustness score, then highest worst severity, then item id. Assessments
    that produced zero applicable cases for this configuration (e.g. edge-case
    probes on a short-answer item) are listed last and excluded from the mean
    robustness score.
    """
    summaries = store.list_items()
    if item_ids is not None:
        known = {s.id for s in summaries}
        for item_id in item_ids:
            if item_id not in known:
                raise KeyError(item_id)
        wanted = set(item_ids)
        targets = [s for s in summaries if s.id in wanted]
    else:
        targets = summaries

    runner = MutationRunner(store, settings)
    items: list[AuditItemResult] = []
    totals_by_severity = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    for summary in targets:
        report = runner.run(summary.id, config)
        s = report.summary
        for key in totals_by_severity:
            totals_by_severity[key] += int(s.get("by_severity", {}).get(key, 0))
        severities: list[str] = [
            str(f.severity.value) for f in report.findings if f.severity.value in SEVERITY_ORDER
        ]
        worst: str | None = (
            max(severities, key=lambda value: SEVERITY_ORDER.get(value, 0)) if severities else None
        )
        items.append(
            AuditItemResult(
                item_id=summary.id,
                title=summary.title,
                question_type=summary.question_type,
                version=report.item_version,
                run_id=report.run_id,
                robustness_score=float(s.get("robustness_score", 0.0)),
                total=int(s.get("total", 0)),
                passed=int(s.get("passed", 0)),
                defects=int(s.get("defects", 0)),
                inconclusive=int(s.get("inconclusive", 0)),
                worst_severity=worst,
            )
        )

    items.sort(
        key=lambda row: (
            row.total == 0,
            row.robustness_score,
            -SEVERITY_ORDER.get(row.worst_severity or "none", 0),
            row.item_id,
        )
    )
    covered = [row for row in items if row.total > 0]
    totals = {
        "items": len(items),
        "covered_items": len(covered),
        "uncovered_items": len(items) - len(covered),
        "cases": sum(row.total for row in items),
        "passed": sum(row.passed for row in items),
        "defects": sum(row.defects for row in items),
        "inconclusive": sum(row.inconclusive for row in items),
        "robustness_score": round(sum(row.robustness_score for row in covered) / len(covered), 1)
        if covered
        else None,
        "by_severity": totals_by_severity,
        "items_with_defects": sum(1 for row in items if row.defects > 0),
    }
    return AuditReport(created_at=utc_now(), config=config, totals=totals, items=items)
