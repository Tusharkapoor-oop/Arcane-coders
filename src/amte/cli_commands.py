"""CLI command handlers and serve safety guard for AMTE."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from amte.config import Settings
from amte.engine.audit import run_audit
from amte.engine.metrics import compute_label_metrics
from amte.engine.runner import MutationRunner
from amte.grading.base import GraderError
from amte.schemas import Family, RunConfig
from amte.seed import seed_demo_items
from amte.store import Store


def _build_config(args: argparse.Namespace) -> RunConfig:
    """Translate CLI options into a validated RunConfig (raises ValueError on bad input)."""
    raw = getattr(args, "families", "") or ""
    families = [Family(f.strip()) for f in raw.split(",") if f.strip()] if raw else list(Family)
    return RunConfig(
        families=families,
        grader_profile=args.profile,
        score_tolerance=args.tolerance,
    )


def _config_error_message(exc: ValueError) -> str:
    errors = getattr(exc, "errors", None)
    if callable(errors):
        try:
            parts = []
            for err in errors():
                loc = ".".join(str(x) for x in err.get("loc", ()))
                parts.append(f"{loc}: {err.get('msg', 'invalid value')}" if loc else str(err.get("msg", exc)))
            if parts:
                return "; ".join(parts)
        except Exception:  # noqa: BLE001 - fall back to plain str()
            pass
    return str(exc)


def _store() -> tuple[Store, Settings]:
    settings = Settings.from_env()
    return Store(settings.db_path, audit_key=settings.audit_key), settings


def cmd_seed(args: argparse.Namespace) -> int:
    store, _ = _store()
    result = seed_demo_items(store)
    print(f"created: {', '.join(result.created) or '(none)'}")
    print(f"skipped: {', '.join(result.skipped) or '(none)'}")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    store, _ = _store()
    items = store.list_items()
    if not items:
        print("no assessments yet - run 'amte seed' to load the demo assessments")
        return 0
    for item in items:
        print(f"{item.id}  v{item.version}  [{item.question_type.value}]  runs={item.run_count}  {item.title}")
    return 0


def _print_report(report, verbose: bool = False) -> None:
    s = report.summary
    sev = s.get("by_severity", {})
    print(f"run {report.run_id}  item={report.item_id} v{report.item_version}  grader={report.config.grader_profile}")
    print(
        f"  baseline: {report.baseline.total}/{report.baseline.max_total} ({report.baseline.normalized:.0%})"
        f"  | cases={s['total']} passed={s['passed']} defects={s['defects']} inconclusive={s['inconclusive']}"
        f"  | critical={sev.get('critical', 0)} high={sev.get('high', 0)} medium={sev.get('medium', 0)} low={sev.get('low', 0)}"
        f"  | robustness={s.get('robustness_score', 0)}%"
    )
    if report.baseline_warning:
        print(f"  warning: {report.baseline_warning}")
    for f in report.findings:
        print(f"  [{f.severity.value.upper()}] {f.signature} - {f.title}")
        if verbose:
            print(f"      expected:    {f.expected}")
            print(f"      observed:    {f.observed}")
            print(f"      explanation: {f.explanation}")
            print(f"      action:      {f.recommended_action}")
            print(f"      finding id:  {f.id}")
    if verbose:
        for case in report.cases:
            if case.outcome.verdict == "pass":
                print(f"  [pass] {case.signature}")
            elif case.outcome.verdict == "inconclusive":
                print(f"  [inconclusive] {case.signature}: {case.outcome.observed}")


def cmd_run(args: argparse.Namespace) -> int:
    store, settings = _store()
    if store.get_item(args.item_id) is None:
        print(f"assessment '{args.item_id}' not found", file=sys.stderr)
        return 1
    try:
        config = _build_config(args)
    except ValueError as exc:
        print(f"invalid run options: {_config_error_message(exc)}", file=sys.stderr)
        return 2
    try:
        report = MutationRunner(store, settings).run(args.item_id, config)
    except GraderError as exc:
        print(f"grader error: {exc}", file=sys.stderr)
        return 2
    _print_report(report, verbose=True)
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    store, settings = _store()
    try:
        config = _build_config(args)
    except ValueError as exc:
        print(f"invalid run options: {_config_error_message(exc)}", file=sys.stderr)
        return 2
    try:
        report = run_audit(store, settings, config, args.item_ids or None)
    except KeyError as exc:
        print(f"assessment '{exc.args[0]}' not found", file=sys.stderr)
        return 1
    except GraderError as exc:
        print(f"grader error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False))
        return 0
    t = report.totals
    robustness = "n/a" if t.get("robustness_score") is None else f"{t['robustness_score']}%"
    print(
        f"suite audit  items={t['items']}  cases={t['cases']}  passed={t['passed']}  defects={t['defects']}"
        f"  inconclusive={t['inconclusive']}  mean robustness={robustness}  items with defects={t['items_with_defects']}"
    )
    if not report.items:
        print("  no assessments to audit - run 'amte seed' first")
        return 0
    for row in report.items:
        score = f"{row.robustness_score:5.1f}%" if row.total else "  n/a "
        note = "" if row.total else "  (no cases apply to this configuration)"
        print(
            f"  {score}  {row.item_id:<26} v{row.version}  run={row.run_id}"
            f"  cases={row.total}  defects={row.defects}  worst={row.worst_severity or '-'}{note}  {row.title}"
        )
    return 0


def cmd_metrics(args: argparse.Namespace) -> int:
    store, _ = _store()
    metrics = compute_label_metrics(store)
    if args.json:
        print(json.dumps(metrics.model_dump(mode="json"), indent=2, ensure_ascii=False))
        return 0
    precision = "n/a" if metrics.precision is None else f"{metrics.precision:.0%}"
    print(
        f"review metrics  findings={metrics.findings}  labelled={metrics.labelled}  unlabelled={metrics.unlabelled}"
        f"  valid={metrics.valid_defect}  acceptable={metrics.acceptable_variation}"
        f"  false_alarm={metrics.false_alarm}  precision={precision}"
    )
    for kind, buckets in (("family", metrics.by_family), ("grader", metrics.by_grader)):
        for name, bucket in buckets.items():
            p = "n/a" if bucket.precision is None else f"{bucket.precision:.0%}"
            print(
                f"  {kind}={name:<20} findings={bucket.findings}  labelled={bucket.labelled}"
                f"  valid={bucket.valid_defect}  false_alarm={bucket.false_alarm}  precision={p}"
            )
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    store, _ = _store()
    report = store.get_run(args.run_id)
    if report is None:
        print(f"run '{args.run_id}' not found", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False))
    else:
        _print_report(report, verbose=True)
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    store, settings = _store()
    seed = seed_demo_items(store)
    print(f"seed: created={seed.created} skipped={seed.skipped}")
    runner = MutationRunner(store, settings)
    for item_id in [i.id for i in store.list_items() if i.id.startswith("demo-")]:
        for profile in ("robust", "legacy_biased"):
            report = runner.run(item_id, RunConfig(grader_profile=profile))
            _print_report(report)
            print()
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    store, _ = _store()
    try:
        dest = store.backup(args.destination)
    except ValueError as exc:
        print(f"backup error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"backup error: {exc}", file=sys.stderr)
        return 1
    print(f"backup written to {dest} (schema v{store.schema_version()})")
    return 0


def _days_cutoff(days: int | None) -> str | None:
    if days is None:
        return None
    moment = datetime.now(UTC) - timedelta(days=days)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def cmd_prune(args: argparse.Namespace) -> int:
    store, _ = _store()
    cutoffs = {
        "runs_before": _days_cutoff(args.runs_days),
        "audit_before": _days_cutoff(args.audit_days),
        "jobs_before": _days_cutoff(args.jobs_days),
    }
    if not any(cutoffs.values()):
        print("nothing to prune: pass at least one of --runs-days/--audit-days/--jobs-days", file=sys.stderr)
        return 2
    if args.tenant:
        if store.get_tenant(args.tenant) is None:
            print(f"tenant '{args.tenant}' not found", file=sys.stderr)
            return 1
        targets = [args.tenant]
    else:
        targets = [tenant.id for tenant in store.list_tenants()]
    total = {"runs": 0, "audit": 0, "jobs": 0}
    for target in targets:
        counts = store.with_tenant(target).prune(
            runs_before=cutoffs["runs_before"],
            audit_before=cutoffs["audit_before"],
            jobs_before=cutoffs["jobs_before"],
            tenant_id=target,
            dry_run=args.dry_run,
        )
        for key, value in counts.items():
            total[key] += value
        verb = "would delete" if args.dry_run else "deleted"
        print(
            f"{target}: {verb} runs={counts['runs']} audit={counts['audit']} jobs={counts['jobs']}"
        )
    print(
        f"total: {'would delete' if args.dry_run else 'deleted'} "
        f"runs={total['runs']} audit={total['audit']} jobs={total['jobs']}"
    )
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    store, _ = _store()
    result = store.integrity_check()
    chain = store.verify_audit_chain()
    result["audit_chain"] = chain["ok"]
    print(json.dumps(result, indent=2, sort_keys=True))
    if not result["ok"] or not chain["ok"]:
        print("database check failed", file=sys.stderr)
        return 1
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    source_path = Path(args.backup)
    dest_path = Path(args.destination)
    if not source_path.is_file():
        print(f"backup file not found: {source_path}", file=sys.stderr)
        return 1
    if dest_path.exists() and not args.force:
        print(f"destination exists: {dest_path} (pass --force to overwrite)", file=sys.stderr)
        return 2
    source_store = Store(source_path)
    check = source_store.integrity_check()
    if not check["ok"]:
        print(f"backup failed integrity check: {check['integrity']}", file=sys.stderr)
        return 1
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(source_path))
    try:
        dst = sqlite3.connect(str(dest_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    restored = Store(dest_path).integrity_check()
    if not restored["ok"]:
        print("restored database failed integrity check", file=sys.stderr)
        return 1
    print(
        f"restored {dest_path} from {source_path} "
        f"(schema v{restored['schema_version']}, integrity={restored['integrity']})"
    )
    return 0


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", ""}


def serve_guard(host: str, settings: Settings, *, allow_open: bool = False) -> str | None:
    """Refuse to expose an unauthenticated API on a non-loopback interface."""
    if (host or "").strip().lower() in _LOOPBACK_HOSTS:
        return None
    if settings.auth_configured or allow_open:
        return None
    return (
        f"refusing to serve on non-loopback host '{host}' without authentication; "
        "set AMTE_API_KEY or OIDC settings, or pass --insecure-open for a local-only override"
    )


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from amte.api.app import create_app

    settings = Settings.from_env()
    problem = serve_guard(args.host, settings, allow_open=args.insecure_open)
    if problem:
        print(problem, file=sys.stderr)
        return 2
    try:
        app = create_app(settings)
    except (RuntimeError, ValueError) as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


def cmd_tenant_create(args: argparse.Namespace) -> int:
    store, _ = _store()
    try:
        tenant = store.create_tenant(
            args.tenant_id,
            args.name,
            max_items=args.max_items,
            max_runs_per_day=args.max_runs_per_day,
            max_pending_jobs=args.max_pending_jobs,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(
        f"created tenant {tenant.id} ({tenant.name}) quotas: items={tenant.max_items} "
        f"runs/day={tenant.max_runs_per_day} pending_jobs={tenant.max_pending_jobs}"
    )
    return 0


def cmd_tenant_list(args: argparse.Namespace) -> int:
    store, _ = _store()
    for tenant in store.list_tenants():
        print(
            f"{tenant.id}  items={tenant.max_items}  runs/day={tenant.max_runs_per_day}  "
            f"pending_jobs={tenant.max_pending_jobs}  {tenant.name}"
        )
    return 0


def cmd_tenant_delete(args: argparse.Namespace) -> int:
    store, _ = _store()
    if not getattr(args, "yes", False):
        print(
            "refusing to delete a tenant (and all of its data) without --yes",
            file=sys.stderr,
        )
        return 2
    try:
        counts = store.delete_tenant(args.tenant_id)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if counts is None:
        print("tenant not found", file=sys.stderr)
        return 1
    store.record_audit(
        tenant_id="default",
        actor="cli",
        actor_role="platform_admin",
        action="tenant.delete",
        resource_type="tenant",
        resource_id=args.tenant_id,
        detail={"counts": counts},
    )
    summary = " ".join(f"{name}={count}" for name, count in counts.items())
    print(f"deleted tenant {args.tenant_id}: {summary}")
    return 0


def cmd_key_create(args: argparse.Namespace) -> int:
    store, _ = _store()
    try:
        info, key = store.create_api_key(
            args.tenant_id,
            args.name,
            args.role,
            created_by="cli",
            expires_in_days=args.expires_in_days,
        )
    except (KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"created API key {info.id} for tenant {info.tenant_id} role={info.role}")
    print(f"key: {key}")
    if info.expires_at:
        print(f"expires: {info.expires_at}")
    print("store this key now; it is not shown again")
    return 0


def cmd_key_list(args: argparse.Namespace) -> int:
    store, _ = _store()
    for info in store.list_api_keys(args.tenant_id):
        state = "revoked" if info.revoked_at else "active"
        print(
            f"{info.id}  {info.prefix}  {info.role}  {state}  last_used={info.last_used_at or '-'}  "
            f"expires={info.expires_at or '-'}  {info.name}"
        )
    return 0


def cmd_key_revoke(args: argparse.Namespace) -> int:
    store, _ = _store()
    if not store.revoke_api_key(args.key_id, tenant_id=args.tenant_id):
        print("API key not found or already revoked", file=sys.stderr)
        return 1
    print(f"revoked {args.key_id}")
    return 0


def cmd_key_rotate(args: argparse.Namespace) -> int:
    store, _ = _store()
    try:
        rotated = store.rotate_api_key(
            args.key_id,
            tenant_id=args.tenant_id,
            created_by="cli",
            expires_in_days=args.expires_in_days,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if rotated is None:
        print("API key not found", file=sys.stderr)
        return 1
    info, key = rotated
    print(f"rotated {args.key_id} -> {info.id} for tenant {info.tenant_id} role={info.role}")
    print(f"key: {key}")
    if info.expires_at:
        print(f"expires: {info.expires_at}")
    print("store this key now; it is not shown again")
    return 0
