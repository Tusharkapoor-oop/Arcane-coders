"""Regression comparison between two mutation runs of the same assessment."""
from __future__ import annotations

from amte.schemas import RegressionItem, RegressionReport
from amte.store import Store


def build_regression(store: Store, base_run_id: str, candidate_run_id: str) -> RegressionReport:
    base = store.get_run(base_run_id)
    candidate = store.get_run(candidate_run_id)
    if base is None:
        raise KeyError(base_run_id)
    if candidate is None:
        raise KeyError(candidate_run_id)
    if base.item_id != candidate.item_id:
        raise ValueError("runs belong to different assessments")

    base_map = store.run_verdicts(base_run_id)
    cand_map = store.run_verdicts(candidate_run_id)
    signatures = list(dict.fromkeys([*base_map.keys(), *cand_map.keys()]))

    items: list[RegressionItem] = []
    summary = {
        "resolved": 0,
        "persisting": 0,
        "new": 0,
        "added": 0,
        "removed": 0,
        "still_passing": 0,
        "inconclusive": 0,
    }
    for sig in signatures:
        b = base_map.get(sig)
        c = cand_map.get(sig)
        bv = b["verdict"] if b else None
        cv = c["verdict"] if c else None
        if b and not c:
            status = "removed"
        elif c and not b:
            status = "new" if cv == "defect" else "added"
        elif cv == "inconclusive":
            status = "inconclusive"
        elif bv == "defect" and cv == "pass":
            status = "resolved"
        elif bv == "defect" and cv == "defect":
            status = "persisting"
        elif bv != "defect" and cv == "defect":
            status = "new"
        else:
            status = "still_passing"
        summary[status] += 1
        chosen = c or b
        if chosen is None:
            continue
        items.append(
            RegressionItem(
                signature=sig,
                family=chosen["family"],
                title=chosen["title"],
                status=status,  # type: ignore[arg-type]
                base_verdict=bv,
                candidate_verdict=cv,
                base_severity=b["severity"] if b else None,
                candidate_severity=c["severity"] if c else None,
            )
        )
    return RegressionReport(
        item_id=base.item_id,
        base_run_id=base_run_id,
        candidate_run_id=candidate_run_id,
        base_created_at=base.created_at,
        candidate_created_at=candidate.created_at,
        item_version_changed=base.item_version != candidate.item_version,
        config_changed=base.config != candidate.config,
        summary=summary,
        items=items,
    )
