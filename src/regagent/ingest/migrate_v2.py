"""Idempotent v2 schema migration and `regagent_applicability` seeder for Neon Postgres.

Strictly additive: never deletes chunks, embeddings, memos, checkpoints, or ledger rows.
Usage:
    uv run python -m regagent.ingest.migrate_v2
    uv run python -m regagent.ingest.migrate_v2 --enable-ap-2025
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

import psycopg
from dotenv import load_dotenv

from regagent.config import Settings
from regagent.temporal.applicability import compile_applicability_table
from regagent.temporal.graph import TemporalGraph

REPO_ROOT = Path(__file__).resolve().parents[3]
MIGRATION_001 = REPO_ROOT / "migrations" / "001_v2_schema.sql"

_UPSERT_APPLICABILITY_SQL = """
INSERT INTO regagent_applicability (
    act_id, section_scope, entity_types, effective_from, effective_to,
    legal_status, is_approximate, superseded_by, status_source, source_url
) VALUES (
    %s, %s, %s, %s::date, %s::date,
    %s, %s, %s, %s, %s
)
ON CONFLICT (act_id, section_scope) DO UPDATE SET
    entity_types = EXCLUDED.entity_types,
    effective_from = EXCLUDED.effective_from,
    effective_to = EXCLUDED.effective_to,
    legal_status = EXCLUDED.legal_status,
    is_approximate = EXCLUDED.is_approximate,
    superseded_by = EXCLUDED.superseded_by,
    status_source = EXCLUDED.status_source,
    source_url = EXCLUDED.source_url
"""


def apply_v2_migration_and_seed_applicability(
    *,
    dsn: str | None = None,
    enable_ap_2025_mapping: bool = False,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Run `migrations/001_v2_schema.sql` and upsert all `regagent_applicability` rows."""
    load_dotenv(REPO_ROOT / ".env")
    cfg = settings or Settings()
    active_dsn = (dsn or os.environ.get("NEON_DIRECT_DSN") or cfg.postgres_dsn or "").strip()
    if not active_dsn:
        raise ValueError("Provide NEON_DIRECT_DSN or REGAGENT_POSTGRES_DSN.")

    tg = TemporalGraph.from_yaml(
        series_path=cfg.series_graph_path,
        slice_path=cfg.slice_config_path,
    )
    app_rows = compile_applicability_table(tg, enable_ap_2025_mapping=enable_ap_2025_mapping)
    ddl = MIGRATION_001.read_text(encoding="utf-8")

    with psycopg.connect(active_dsn, autocommit=True, prepare_threshold=None) as conn:
        conn.execute(ddl)
        with conn.cursor() as cur:
            cur.executemany(_UPSERT_APPLICABILITY_SQL, [r.to_sql_tuple() for r in app_rows])
        total_rows = int(conn.execute("SELECT COUNT(*) FROM regagent_applicability").fetchone()[0])
        distinct_acts = int(conn.execute("SELECT COUNT(DISTINCT act_id) FROM regagent_applicability").fetchone()[0])
        db_size = conn.execute("SELECT pg_size_pretty(pg_database_size(current_database()))").fetchone()[0]
        chunks_count = int(conn.execute("SELECT COUNT(*) FROM regagent_chunks").fetchone()[0])

    return {
        "migration_applied": MIGRATION_001.name,
        "enable_ap_2025_mapping": enable_ap_2025_mapping,
        "rows_upserted": len(app_rows),
        "db_applicability_rows": total_rows,
        "db_distinct_instruments": distinct_acts,
        "db_chunks_untouched": chunks_count,
        "db_size": db_size,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply additive v2 SQL schema and seed regagent_applicability.")
    parser.add_argument("--enable-ap-2025", action="store_true", help="Enable E6 A.P. (DIR) Circular No. 16 mapping.")
    args = parser.parse_args()
    out = apply_v2_migration_and_seed_applicability(enable_ap_2025_mapping=args.enable_ap_2025)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
