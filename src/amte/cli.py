"""Command line interface for AMTE."""
from __future__ import annotations

import argparse

from amte import __version__
from amte.cli_commands import (
    cmd_audit,
    cmd_backup,
    cmd_check,
    cmd_demo,
    cmd_key_create,
    cmd_key_list,
    cmd_key_revoke,
    cmd_key_rotate,
    cmd_list,
    cmd_metrics,
    cmd_prune,
    cmd_report,
    cmd_restore,
    cmd_run,
    cmd_seed,
    cmd_serve,
    cmd_tenant_create,
    cmd_tenant_delete,
    cmd_tenant_list,
)
from amte.cli_commands import serve_guard as serve_guard


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="amte", description="Assessment Mutation Testing Engine")
    parser.add_argument("--version", action="version", version=f"amte {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_seed = sub.add_parser("seed", help="load the demo assessments")
    p_seed.set_defaults(func=cmd_seed)

    p_list = sub.add_parser("list", help="list assessments")
    p_list.set_defaults(func=cmd_list)

    p_run = sub.add_parser("run", help="run mutation tests on an assessment")
    p_run.add_argument("item_id")
    p_run.add_argument("--profile", default="robust", help="grader profile (robust, legacy_biased, llm)")
    p_run.add_argument("--families", default="", help="comma separated families (default: all)")
    p_run.add_argument("--tolerance", type=float, default=0.02, help="score tolerance as a fraction of max marks")
    p_run.set_defaults(func=cmd_run)

    p_report = sub.add_parser("report", help="show a stored run report")
    p_report.add_argument("run_id")
    p_report.add_argument("--json", action="store_true")
    p_report.set_defaults(func=cmd_report)

    p_demo = sub.add_parser("demo", help="seed demo items and run robust + legacy_biased suites")
    p_demo.set_defaults(func=cmd_demo)

    p_audit = sub.add_parser("audit", help="run a mutation suite across assessments and rank the weakest")
    p_audit.add_argument("item_ids", nargs="*", help="assessments to audit (default: all)")
    p_audit.add_argument("--profile", default="robust", help="grader profile (robust, legacy_biased, llm)")
    p_audit.add_argument("--families", default="", help="comma separated families (default: all)")
    p_audit.add_argument("--tolerance", type=float, default=0.02, help="score tolerance as a fraction of max marks")
    p_audit.add_argument("--json", action="store_true")
    p_audit.set_defaults(func=cmd_audit)

    p_metrics = sub.add_parser("metrics", help="show faculty-review precision metrics across stored runs")
    p_metrics.add_argument("--json", action="store_true")
    p_metrics.set_defaults(func=cmd_metrics)

    p_backup = sub.add_parser("backup", help="write a consistent online backup of the SQLite database")
    p_backup.add_argument("destination", help="path of the backup database file to write")
    p_backup.set_defaults(func=cmd_backup)

    p_restore = sub.add_parser("restore", help="verify and restore a backup database file")
    p_restore.add_argument("backup", help="path of the backup database file to read")
    p_restore.add_argument("destination", help="path of the database file to write")
    p_restore.add_argument("--force", action="store_true", help="overwrite an existing destination")
    p_restore.set_defaults(func=cmd_restore)

    p_prune = sub.add_parser("prune", help="delete old runs, audit rows and finished jobs")
    p_prune.add_argument("--runs-days", type=int, default=None, help="delete runs older than N days")
    p_prune.add_argument("--audit-days", type=int, default=None, help="delete audit rows older than N days")
    p_prune.add_argument("--jobs-days", type=int, default=None, help="delete finished jobs older than N days")
    p_prune.add_argument("--tenant", default=None, help="limit to one tenant (default: all tenants)")
    p_prune.add_argument("--dry-run", action="store_true", help="report counts without deleting")
    p_prune.set_defaults(func=cmd_prune)

    p_check = sub.add_parser("check", help="verify database integrity and schema version")
    p_check.set_defaults(func=cmd_check)

    p_tc = sub.add_parser("tenant-create", help="create a tenant with quotas")
    p_tc.add_argument("tenant_id")
    p_tc.add_argument("--name", required=True)
    p_tc.add_argument("--max-items", type=int, default=1000)
    p_tc.add_argument("--max-runs-per-day", type=int, default=500)
    p_tc.add_argument("--max-pending-jobs", type=int, default=8)
    p_tc.set_defaults(func=cmd_tenant_create)

    p_tl = sub.add_parser("tenant-list", help="list tenants")
    p_tl.set_defaults(func=cmd_tenant_list)

    p_td = sub.add_parser("tenant-delete", help="delete a tenant and all of its data")
    p_td.add_argument("tenant_id")
    p_td.add_argument("--yes", action="store_true", help="confirm irreversible deletion of all tenant data")
    p_td.set_defaults(func=cmd_tenant_delete)

    p_kc = sub.add_parser("key-create", help="create a tenant-scoped API key (printed once)")
    p_kc.add_argument("tenant_id")
    p_kc.add_argument("--name", required=True)
    p_kc.add_argument("--role", default="author", choices=["viewer", "author", "admin"])
    p_kc.add_argument("--expires-in-days", type=int, default=None, help="optional expiry (1-3650 days)")
    p_kc.set_defaults(func=cmd_key_create)

    p_kl = sub.add_parser("key-list", help="list a tenant's API keys (no secrets)")
    p_kl.add_argument("tenant_id")
    p_kl.set_defaults(func=cmd_key_list)

    p_kr = sub.add_parser("key-revoke", help="revoke a tenant API key")
    p_kr.add_argument("tenant_id")
    p_kr.add_argument("key_id")
    p_kr.set_defaults(func=cmd_key_revoke)

    p_krot = sub.add_parser("key-rotate", help="replace an API key with a new secret (old key revoked)")
    p_krot.add_argument("tenant_id")
    p_krot.add_argument("key_id")
    p_krot.add_argument("--expires-in-days", type=int, default=None, help="optional expiry (1-3650 days)")
    p_krot.set_defaults(func=cmd_key_rotate)

    p_serve = sub.add_parser("serve", help="start the API and web UI")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument(
        "--insecure-open",
        action="store_true",
        help="allow an unauthenticated non-loopback bind (never use in production)",
    )
    p_serve.set_defaults(func=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
