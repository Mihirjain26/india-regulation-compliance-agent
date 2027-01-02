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


def seed_v2_parents_and_chunk_metadata(
    *,
    dsn: str | None = None,
    chunks_path: Path | None = None,
    enable_ap_2025_mapping: bool = False,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Attach `parent` rows (`embedding=NULL`) and v2 metadata to all 3,574 v1 child rows.

    Strictly zero embedding API calls: preserves all existing v1 `chunk_id`s and vectors intact.
    """
    import pandas as pd

    from regagent.ingest.chunk import build_hierarchical_chunks_v2
    from regagent.schemas import Chunk

    load_dotenv(REPO_ROOT / ".env")
    cfg = settings or Settings()
    active_dsn = (dsn or os.environ.get("NEON_DIRECT_DSN") or cfg.postgres_dsn or "").strip()
    if not active_dsn:
        raise ValueError("Provide NEON_DIRECT_DSN or REGAGENT_POSTGRES_DSN.")

    src = chunks_path or (cfg.interim_dir / "chunks.parquet")
    df = pd.read_parquet(src)
    base_chunks = [Chunk.model_validate(r) for r in df.to_dict(orient="records")]
    v2_rows, rep = build_hierarchical_chunks_v2(base_chunks, mode="parent_only")

    tg = TemporalGraph.from_yaml(
        series_path=cfg.series_graph_path,
        slice_path=cfg.slice_config_path,
    )
    app_rows = compile_applicability_table(tg, enable_ap_2025_mapping=enable_ap_2025_mapping)
    app_by_act = {r.act_id: r for r in app_rows if r.section_scope == "*"}

    parents = [r for r in v2_rows if r.node_type == "parent"]
    children = [r for r in v2_rows if r.node_type != "parent"]

    upsert_parent_sql = """
        INSERT INTO regagent_chunks (
            chunk_id, source_chunk_id, act_id, status, family, series, entity_type,
            title, section_path, ctx_line, body, edition_date, updated_as_on,
            coverage_cutoff, status_source, source_url, min_role, embedding,
            parent_chunk_id, node_type, chunk_order, char_len, canonical_body_hash,
            effective_from, effective_to, legal_status, is_repeal_or_saving
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s::date, %s::date,
            %s::date, %s, %s, %s, NULL,
            NULL, 'parent', %s, %s, %s,
            %s::date, %s::date, %s, %s
        )
        ON CONFLICT (chunk_id) DO UPDATE SET
            body = EXCLUDED.body,
            node_type = 'parent',
            chunk_order = EXCLUDED.chunk_order,
            char_len = EXCLUDED.char_len,
            canonical_body_hash = EXCLUDED.canonical_body_hash,
            effective_from = EXCLUDED.effective_from,
            effective_to = EXCLUDED.effective_to,
            legal_status = EXCLUDED.legal_status,
            is_repeal_or_saving = EXCLUDED.is_repeal_or_saving
    """
    update_child_sql = """
        UPDATE regagent_chunks SET
            parent_chunk_id = %s,
            node_type = %s,
            chunk_order = %s,
            char_len = %s,
            canonical_body_hash = %s,
            effective_from = %s::date,
            effective_to = %s::date,
            legal_status = %s,
            is_repeal_or_saving = %s
        WHERE chunk_id = %s
    """

    def _app_vals(act_id: str) -> tuple[str | None, str | None, str]:
        a = app_by_act.get(act_id)
        if a is None:
            return None, None, "in_force"
        return (
            a.effective_from.isoformat(),
            a.effective_to.isoformat() if a.effective_to is not None else None,
            a.legal_status,
        )

    parent_params = [
        (
            p.chunk_id,
            p.source_chunk_id,
            p.act_id,
            _app_vals(p.act_id)[2],
            p.family,
            p.series,
            list(p.entity_type),
            p.title,
            p.section_path,
            p.ctx_line,
            p.body,
            p.edition_date,
            p.updated_as_on,
            p.coverage_cutoff,
            p.status_source,
            p.source_url,
            p.min_role,
            p.chunk_order,
            p.char_len,
            p.canonical_body_hash,
            *_app_vals(p.act_id),
            p.is_repeal_or_saving,
        )
        for p in parents
    ]
    child_params = [
        (
            c.parent_chunk_id,
            c.node_type,
            c.chunk_order,
            c.char_len,
            c.canonical_body_hash,
            *_app_vals(c.act_id),
            c.is_repeal_or_saving,
            c.chunk_id,
        )
        for c in children
    ]

    with psycopg.connect(active_dsn, autocommit=True, prepare_threshold=None) as conn:
        with conn.cursor() as cur:
            cur.executemany(upsert_parent_sql, parent_params)
            cur.executemany(update_child_sql, child_params)
        counts = conn.execute(
            "SELECT node_type, COUNT(*), COUNT(embedding) FROM regagent_chunks GROUP BY node_type ORDER BY node_type"
        ).fetchall()
        repeal_cnt = int(conn.execute("SELECT COUNT(*) FROM regagent_chunks WHERE is_repeal_or_saving AND node_type <> 'parent'").fetchone()[0])
        db_size = conn.execute("SELECT pg_size_pretty(pg_database_size(current_database()))").fetchone()[0]

    return {
        "chunker_report": rep,
        "node_type_counts": [{"node_type": r[0], "total": int(r[1]), "with_embedding": int(r[2])} for r in counts],
        "repeal_children_in_db": repeal_cnt,
        "db_size": db_size,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Apply additive v2 SQL schema and seed regagent_applicability.")
    parser.add_argument("--enable-ap-2025", action="store_true", help="Enable E6 A.P. (DIR) Circular No. 16 mapping.")
    parser.add_argument("--seed-parents-only", action="store_true", help="Upsert parent rows (embedding=NULL) and child metadata (0 embeds).")
    args = parser.parse_args()
    if args.seed_parents_only:
        out = seed_v2_parents_and_chunk_metadata(enable_ap_2025_mapping=args.enable_ap_2025)
    else:
        out = apply_v2_migration_and_seed_applicability(enable_ap_2025_mapping=args.enable_ap_2025)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
