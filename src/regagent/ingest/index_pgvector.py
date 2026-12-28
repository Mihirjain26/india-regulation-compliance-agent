"""Idempotent offline seeder loading cached chunks, Gemini 3072d vectors, and memos into pgvector."""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
from typing import Any

import psycopg
from dotenv import load_dotenv

from regagent.config import Settings
from regagent.ingest.embed import format_chunk_text, load_vector_cache, text_sha256
from regagent.ingest.memos import load_synthetic_memos
from regagent.retrieval.pgvector_store import (
    format_halfvec,
    migrate_pgvector_tsv,
    refresh_bm25_stats,
    setup_pgvector_schema,
)
from regagent.retrieval.store import derive_chunk_status

_logger = logging.getLogger(__name__)


def _opt_str(val: object) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    return None if s.lower() in ("", "none", "nan", "<na>", "nat") else s


def seed_pgvector(
    *,
    dsn: str | None = None,
    chunks_path: Path | None = None,
    embed_cache_path: Path | None = None,
    memos_dir: Path | None = None,
    batch_size: int = 128,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Load `chunks.parquet` + cached Gemini `3072d` vectors + RBAC memos into Postgres `pgvector`.

    Strictly offline: raises `RuntimeError` if any chunk lacks a cached embedding.
    """
    import pandas as pd

    load_dotenv()
    cfg = settings or Settings()
    active_dsn = (dsn or os.environ.get("NEON_DIRECT_DSN") or cfg.postgres_dsn or "").strip()
    if not active_dsn:
        raise ValueError("Provide NEON_DIRECT_DSN or REGAGENT_POSTGRES_DSN before seeding pgvector.")

    src_chunks = chunks_path or (cfg.interim_dir / "chunks.parquet")
    src_cache = embed_cache_path or cfg.embedding_cache_path
    df = pd.read_parquet(src_chunks)
    rows = df.to_dict(orient="records")
    cache = load_vector_cache(src_cache)

    missing = 0
    chunk_params: list[tuple[Any, ...]] = []
    for r in rows:
        cid = str(r["chunk_id"])
        txt = format_chunk_text(r.get("ctx_line"), r["body"], variant=cfg.embedding_text_variant)
        vec = cache.get((cid, text_sha256(txt)))
        if vec is None:
            missing += 1
            continue
        chunk_params.append(
            (
                cid,
                str(r["source_chunk_id"]),
                str(r["act_id"]),
                derive_chunk_status(str(r["family"])),
                str(r["family"]),
                str(r["series"]),
                [str(x) for x in r["entity_type"]],
                str(r["title"]),
                str(r["section_path"]),
                str(r.get("ctx_line") or ""),
                str(r["body"]),
                _opt_str(r.get("edition_date")),
                _opt_str(r.get("updated_as_on")),
                _opt_str(r.get("coverage_cutoff")),
                str(r["status_source"]),
                str(r["source_url"]),
                str(r.get("min_role") or "analyst"),
                format_halfvec(vec),
            )
        )

    if missing:
        raise RuntimeError(
            f"Refusing to call embedding API: {missing} chunk(s) missing from cache {src_cache}."
        )

    memos = load_synthetic_memos(memos_dir or cfg.synthetic_memos_dir)
    memo_params = [
        (
            m.chunk_id,
            m.source_chunk_id,
            m.act_id,
            "current",
            m.family,
            m.series,
            list(m.entity_type),
            m.title,
            m.section_path,
            m.ctx_line,
            m.body,
            m.edition_date,
            m.updated_as_on,
            m.coverage_cutoff,
            m.status_source,
            m.source_url,
            m.min_role,
        )
        for m in memos
    ]

    upsert_chunk_sql = """
        INSERT INTO regagent_chunks (
            chunk_id, source_chunk_id, act_id, status, family, series, entity_type,
            title, section_path, ctx_line, body, edition_date, updated_as_on,
            coverage_cutoff, status_source, source_url, min_role, embedding
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s::date, %s::date,
            %s::date, %s, %s, %s, %s::halfvec(3072)
        )
        ON CONFLICT (chunk_id) DO UPDATE SET
            source_chunk_id = EXCLUDED.source_chunk_id,
            act_id = EXCLUDED.act_id,
            status = EXCLUDED.status,
            family = EXCLUDED.family,
            series = EXCLUDED.series,
            entity_type = EXCLUDED.entity_type,
            title = EXCLUDED.title,
            section_path = EXCLUDED.section_path,
            ctx_line = EXCLUDED.ctx_line,
            body = EXCLUDED.body,
            edition_date = EXCLUDED.edition_date,
            updated_as_on = EXCLUDED.updated_as_on,
            coverage_cutoff = EXCLUDED.coverage_cutoff,
            status_source = EXCLUDED.status_source,
            source_url = EXCLUDED.source_url,
            min_role = EXCLUDED.min_role,
            embedding = EXCLUDED.embedding
    """
    upsert_memo_sql = """
        INSERT INTO regagent_rbac_memos (
            chunk_id, source_chunk_id, act_id, status, family, series, entity_type,
            title, section_path, ctx_line, body, edition_date, updated_as_on,
            coverage_cutoff, status_source, source_url, min_role
        ) VALUES (
            %s, %s, %s, %s, %s, %s, %s,
            %s, %s, %s, %s, %s::date, %s::date,
            %s::date, %s, %s, %s
        )
        ON CONFLICT (chunk_id) DO UPDATE SET
            source_chunk_id = EXCLUDED.source_chunk_id,
            act_id = EXCLUDED.act_id,
            status = EXCLUDED.status,
            family = EXCLUDED.family,
            series = EXCLUDED.series,
            entity_type = EXCLUDED.entity_type,
            title = EXCLUDED.title,
            section_path = EXCLUDED.section_path,
            ctx_line = EXCLUDED.ctx_line,
            body = EXCLUDED.body,
            edition_date = EXCLUDED.edition_date,
            updated_as_on = EXCLUDED.updated_as_on,
            coverage_cutoff = EXCLUDED.coverage_cutoff,
            status_source = EXCLUDED.status_source,
            source_url = EXCLUDED.source_url,
            min_role = EXCLUDED.min_role
    """

    with psycopg.connect(active_dsn, autocommit=True) as conn:
        _logger.info("Setting up pgvector extension, tables, and indexes...")
        setup_pgvector_schema(conn)
        with conn.cursor() as cur:
            for start in range(0, len(chunk_params), batch_size):
                cur.executemany(upsert_chunk_sql, chunk_params[start : start + batch_size])
                _logger.info("Upserted chunks %d/%d", min(start + batch_size, len(chunk_params)), len(chunk_params))
            cur.executemany(upsert_memo_sql, memo_params)
        bm25_stats = refresh_bm25_stats(conn)
        chunk_count = conn.execute("SELECT COUNT(*) FROM regagent_chunks").fetchone()[0]
        memo_count = conn.execute("SELECT COUNT(*) FROM regagent_rbac_memos").fetchone()[0]

    return {
        "chunks_upserted": len(chunk_params),
        "memos_upserted": len(memo_params),
        "db_chunks_count": int(chunk_count),
        "db_memos_count": int(memo_count),
        "bm25_stats": bm25_stats,
    }


def refresh_bm25_only(*, dsn: str | None = None, settings: Settings | None = None) -> dict[str, Any]:
    """Upgrade schema and refresh BM25 stats from existing Postgres `tsv` without re-uploading vectors."""
    load_dotenv()
    cfg = settings or Settings()
    active_dsn = (dsn or os.environ.get("NEON_DIRECT_DSN") or cfg.postgres_dsn or "").strip()
    if not active_dsn:
        raise ValueError("Provide NEON_DIRECT_DSN or REGAGENT_POSTGRES_DSN before refreshing BM25 stats.")
    with psycopg.connect(active_dsn, autocommit=True) as conn:
        setup_pgvector_schema(conn)
        return refresh_bm25_stats(conn)


def migrate_tsv_only(*, dsn: str | None = None, settings: Settings | None = None) -> dict[str, Any]:
    """Upgrade legacy `tsv` generated columns to include `title` and `section_path` without re-uploading vectors."""
    load_dotenv()
    cfg = settings or Settings()
    active_dsn = (dsn or os.environ.get("NEON_DIRECT_DSN") or cfg.postgres_dsn or "").strip()
    if not active_dsn:
        raise ValueError("Provide NEON_DIRECT_DSN or REGAGENT_POSTGRES_DSN before migrating TSV.")
    with psycopg.connect(active_dsn, autocommit=True) as conn:
        setup_pgvector_schema(conn)
        return migrate_pgvector_tsv(conn)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description="Seed Neon Postgres pgvector from cached parquet files.")
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument(
        "--refresh-bm25-only",
        action="store_true",
        help="Apply schema DDL and rebuild BM25 stats without re-uploading embeddings.",
    )
    parser.add_argument(
        "--migrate-tsv",
        action="store_true",
        help="Upgrade legacy tsv columns to include title/section_path and rebuild BM25 stats (zero embeddings touched).",
    )
    args = parser.parse_args()
    if args.migrate_tsv:
        out = migrate_tsv_only()
    elif args.refresh_bm25_only:
        out = refresh_bm25_only()
    else:
        out = seed_pgvector(batch_size=args.batch_size)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
