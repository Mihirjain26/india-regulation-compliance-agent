"""Retention & append-only hardening helper for Neon PostgreSQL (BUG-33).

Defaults to READ-ONLY dry-run reporting. Never deletes data unless `--apply` is passed.
Usage:
    uv run python scripts/prune_neon.py --days 30
    uv run python scripts/prune_neon.py --days 30 --apply
"""
from __future__ import annotations

import argparse
import json
import os

import psycopg
from dotenv import load_dotenv

APPEND_ONLY_TRIGGER_STMTS: tuple[str, ...] = (
    """
    CREATE OR REPLACE FUNCTION regagent_deny_ledger_mutation()
    RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION 'regagent_audit_ledger is append-only (% blocked)', TG_OP;
    END;
    $$
    """,
    "DROP TRIGGER IF EXISTS trg_regagent_ledger_no_mutate ON regagent_audit_ledger",
    """
    CREATE TRIGGER trg_regagent_ledger_no_mutate
    BEFORE UPDATE OR DELETE ON regagent_audit_ledger
    FOR EACH ROW EXECUTE FUNCTION regagent_deny_ledger_mutation()
    """,
)


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Dry-run/prune old LangGraph checkpoints on Postgres.")
    parser.add_argument("--days", type=int, default=30, help="Retention age in days for checkpoints.")
    parser.add_argument("--apply", action="store_true", help="Actually delete old checkpoints (default dry-run).")
    parser.add_argument("--install-append-only-trigger", action="store_true", help="Install ledger append-only trigger.")
    args = parser.parse_args()

    dsn = (os.environ.get("NEON_DIRECT_DSN") or os.environ.get("REGAGENT_POSTGRES_DSN") or "").strip()
    if not dsn:
        raise SystemExit("Set NEON_DIRECT_DSN or REGAGENT_POSTGRES_DSN in .env.")

    with psycopg.connect(dsn, autocommit=True, prepare_threshold=None) as conn:
        db_size = conn.execute("SELECT pg_size_pretty(pg_database_size(current_database()))").fetchone()[0]
        total_cp = conn.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0]
        # checkpoints.checkpoint JSONB stores RFC3339 `ts` timestamp.
        old_row = conn.execute(
            "SELECT COUNT(*) FROM checkpoints WHERE (checkpoint->>'ts')::timestamptz < NOW() - make_interval(days => %s)",
            (max(1, int(args.days)),),
        ).fetchone()
        old_count = int(old_row[0]) if old_row else 0
        deleted = 0
        if args.apply and old_count > 0:
            old_tids = [
                r[0]
                for r in conn.execute(
                    "SELECT DISTINCT thread_id FROM checkpoints "
                    "WHERE (checkpoint->>'ts')::timestamptz < NOW() - make_interval(days => %s)",
                    (max(1, int(args.days)),),
                ).fetchall()
            ]
            if old_tids:
                conn.execute("DELETE FROM checkpoint_writes WHERE thread_id = ANY(%s)", (old_tids,))
                conn.execute("DELETE FROM checkpoint_blobs WHERE thread_id = ANY(%s)", (old_tids,))
                res = conn.execute("DELETE FROM checkpoints WHERE thread_id = ANY(%s)", (old_tids,))
                deleted = int(res.rowcount or 0)
        trigger_installed = False
        if args.install_append_only_trigger:
            for stmt in APPEND_ONLY_TRIGGER_STMTS:
                conn.execute(stmt)
            trigger_installed = True
        print(
            json.dumps(
                {
                    "db_size": db_size,
                    "total_checkpoints": int(total_cp),
                    "eligible_older_than_days": int(args.days),
                    "eligible_count": old_count,
                    "applied": bool(args.apply),
                    "deleted_checkpoints": deleted,
                    "append_only_trigger_installed": trigger_installed,
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
