"""PostgreSQL `pgvector` (`halfvec(3072)`) + `tsvector` RRF retrieval backend for Neon/Render."""
from __future__ import annotations

import logging
import math
import re
import threading
from collections.abc import Sequence
from datetime import date
from typing import Any

from google.genai import errors as genai_errors

from regagent.config import Settings
from regagent.ingest.embed import (
    NETWORK_ERRORS,
    EmbedClient,
    GeminiEmbedClient,
    embed_query,
)
from regagent.mcp.auth import filter_hits_by_role
from regagent.persistence.postgres import open_shared_pool
from regagent.retrieval.hybrid import SearchMode, apply_temporal_pre_filter
from regagent.temporal.check import exclude_superseded_chunks
from regagent.temporal.graph import TemporalGraph

_logger = logging.getLogger("regagent.pgvector")

_RRF_K = 60
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "been", "by", "can", "could",
        "did", "do", "does", "for", "from", "has", "have", "how", "if", "in",
        "into", "is", "it", "its", "may", "must", "of", "on", "or", "shall",
        "should", "that", "the", "their", "then", "there", "these", "this",
        "those", "to", "under", "was", "were", "what", "when", "where", "which",
        "while", "who", "will", "with", "within", "would",
    }
)

_SCHEMA_STMTS: tuple[str, ...] = (
    "CREATE EXTENSION IF NOT EXISTS vector",
    """
    CREATE TABLE IF NOT EXISTS regagent_chunks (
        chunk_id TEXT PRIMARY KEY,
        source_chunk_id TEXT NOT NULL,
        act_id TEXT NOT NULL,
        status TEXT NOT NULL,
        family TEXT NOT NULL,
        series TEXT NOT NULL,
        entity_type TEXT[] NOT NULL,
        title TEXT NOT NULL,
        section_path TEXT NOT NULL,
        ctx_line TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL,
        edition_date DATE,
        updated_as_on DATE,
        coverage_cutoff DATE,
        status_source TEXT NOT NULL,
        source_url TEXT NOT NULL,
        min_role TEXT NOT NULL DEFAULT 'analyst',
        embedding halfvec(3072),
        tsv TSVECTOR GENERATED ALWAYS AS (
            to_tsvector(
                'english',
                coalesce(title, '') || ' ' || coalesce(section_path, '') || ' ' ||
                coalesce(ctx_line, '') || ' ' || coalesce(body, '')
            )
        ) STORED
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_regagent_chunks_tsv ON regagent_chunks USING GIN (tsv)",
    "CREATE INDEX IF NOT EXISTS idx_regagent_chunks_entity ON regagent_chunks USING GIN (entity_type)",
    "CREATE INDEX IF NOT EXISTS idx_regagent_chunks_act_id ON regagent_chunks (act_id)",
    "CREATE INDEX IF NOT EXISTS idx_regagent_chunks_status ON regagent_chunks (status)",
    "CREATE INDEX IF NOT EXISTS idx_regagent_chunks_role ON regagent_chunks (min_role)",
    "CREATE INDEX IF NOT EXISTS idx_regagent_chunks_edition_date ON regagent_chunks (edition_date)",
    """
    CREATE INDEX IF NOT EXISTS idx_regagent_chunks_hnsw
    ON regagent_chunks USING hnsw (embedding halfvec_cosine_ops)
    WITH (m = 16, ef_construction = 64)
    """,
    """
    CREATE TABLE IF NOT EXISTS regagent_rbac_memos (
        chunk_id TEXT PRIMARY KEY,
        source_chunk_id TEXT NOT NULL,
        act_id TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'current',
        family TEXT NOT NULL,
        series TEXT NOT NULL,
        entity_type TEXT[] NOT NULL,
        title TEXT NOT NULL,
        section_path TEXT NOT NULL,
        ctx_line TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL,
        edition_date DATE,
        updated_as_on DATE,
        coverage_cutoff DATE,
        status_source TEXT NOT NULL,
        source_url TEXT NOT NULL,
        min_role TEXT NOT NULL DEFAULT 'compliance_officer',
        tsv TSVECTOR GENERATED ALWAYS AS (
            to_tsvector(
                'english',
                coalesce(title, '') || ' ' || coalesce(section_path, '') || ' ' ||
                coalesce(ctx_line, '') || ' ' || coalesce(body, '')
            )
        ) STORED
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_regagent_memos_tsv ON regagent_rbac_memos USING GIN (tsv)",
    "CREATE INDEX IF NOT EXISTS idx_regagent_memos_entity ON regagent_rbac_memos USING GIN (entity_type)",
    "CREATE INDEX IF NOT EXISTS idx_regagent_memos_role ON regagent_rbac_memos (min_role)",
    "ALTER TABLE regagent_chunks ADD COLUMN IF NOT EXISTS dl INTEGER NOT NULL DEFAULT 0",
    """
    CREATE TABLE IF NOT EXISTS regagent_lexeme_df (
        lexeme TEXT PRIMARY KEY,
        df INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS regagent_bm25_meta (
        id SMALLINT PRIMARY KEY CHECK (id = 1),
        n_docs INTEGER NOT NULL,
        avg_dl DOUBLE PRECISION NOT NULL
    )
    """,
)

# Okapi BM25 parameters (standard defaults matching Lucene/Qdrant BM25 saturation shape).
_BM25_K1 = 1.2
_BM25_B = 0.75

_MEMO_SELECT_COLS = (
    "chunk_id, source_chunk_id, act_id, title, section_path, edition_date, status, "
    "entity_type, family, series, ctx_line, body, source_url, min_role"
)
_SELECT_COLS = (
    f"{_MEMO_SELECT_COLS}, "
    "parent_chunk_id, node_type, chunk_order, effective_from, effective_to, legal_status, is_repeal_or_saving"
)


def format_halfvec(vector: Sequence[float]) -> str:
    """Format a finite float embedding into pgvector `halfvec` text literal syntax."""
    vals: list[float] = []
    for x in vector:
        fx = float(x)
        if not math.isfinite(fx):
            raise ValueError(f"Embedding contains non-finite value {fx!r}; refusing to format halfvec.")
        vals.append(fx)
    return "[" + ",".join(f"{fx:.6g}" for fx in vals) + "]"


_UNSUPPORTED_PGVECTOR_MODES = frozenset({"dense_qwen3", "hybrid_qwen3"})


def _query_tokens(query: str) -> list[str]:
    """Tokenize query into indexable Snowball/Postgres terms matching `regagent_chunks.tsv` (BUG-14)."""
    raw_tokens = _TOKEN_RE.findall((query or "").lower())
    filtered: list[str] = []
    seen: set[str] = set()
    for tok in raw_tokens:
        if len(tok) < 2 and not tok.isdigit():
            continue
        if tok in _STOPWORDS:
            continue
        if tok not in seen:
            seen.add(tok)
            filtered.append(tok)
    if not filtered:
        for tok in raw_tokens:
            if tok and tok not in seen:
                seen.add(tok)
                filtered.append(tok)
    return filtered[:32]


def build_or_tsquery(query: str) -> str:
    """Build a safe OR-joined Postgres `to_tsquery` string from natural-language queries.

    Uses OR semantics rather than `plainto_tsquery`'s AND so regulatory questions containing
    extra conversational words still match relevant provisions for BM25/FTS ranking.
    """
    return " | ".join(_query_tokens(query))


def build_sql_where(filters: dict[str, Any] | None) -> tuple[str, list[Any]]:
    """Build parameterized SQL WHERE clause enforcing entity, temporal, and RBAC filters."""
    if not filters:
        return "TRUE", []

    clauses: list[str] = []
    params: list[Any] = []

    ent = filters.get("entity_type")
    if ent:
        values = [str(ent)] if isinstance(ent, str) else [str(v) for v in ent if str(v).strip()]
        if values:
            clauses.append("entity_type && %s::text[]")
            params.append(values)

    for col in ("family", "series", "act_id", "status", "min_role"):
        val = filters.get(col)
        if val is not None and val != []:
            values = [str(val)] if isinstance(val, str) else [str(v) for v in val if str(v).strip()]
            if values:
                clauses.append(f"{col} = ANY(%s::text[])")
                params.append(values)

    lte_raw = filters.get("edition_date_lte")
    if lte_raw:
        clauses.append("edition_date <= %s::date")
        params.append(str(lte_raw)[:10])

    gte_raw = filters.get("edition_date_gte")
    if gte_raw:
        clauses.append("edition_date >= %s::date")
        params.append(str(gte_raw)[:10])

    excl = filters.get("exclude_statuses")
    if excl:
        values = [str(v) for v in excl if str(v).strip()]
        if values:
            clauses.append("NOT (status = ANY(%s::text[]))")
            params.append(values)

    if not clauses:
        return "TRUE", []
    return " AND ".join(clauses), params


def _opt_iso(val: Any) -> str | None:
    if val is None:
        return None
    return val.isoformat() if hasattr(val, "isoformat") else str(val)


def _row_to_hit(row: dict[str, Any]) -> dict[str, Any]:
    ed_str = _opt_iso(row.get("edition_date"))
    return {
        "chunk_id": str(row.get("chunk_id") or ""),
        "source_chunk_id": str(row.get("source_chunk_id") or ""),
        "score": float(row.get("score") or 0.0),
        "act_id": str(row.get("act_id") or ""),
        "title": str(row.get("title") or ""),
        "section_path": str(row.get("section_path") or ""),
        "edition_date": ed_str,
        "status": str(row.get("status") or ""),
        "entity_type": list(row.get("entity_type") or []),
        "family": str(row.get("family") or ""),
        "series": str(row.get("series") or ""),
        "ctx_line": str(row.get("ctx_line") or ""),
        "body": str(row.get("body") or ""),
        "source_url": str(row.get("source_url") or ""),
        "min_role": str(row.get("min_role") or "analyst"),
        "parent_chunk_id": row.get("parent_chunk_id"),
        "node_type": str(row.get("node_type") or "child"),
        "chunk_order": int(row.get("chunk_order") or 0),
        "effective_from": _opt_iso(row.get("effective_from")),
        "effective_to": _opt_iso(row.get("effective_to")),
        "legal_status": str(row.get("legal_status") or row.get("status") or ""),
        "is_repeal_or_saving": bool(row.get("is_repeal_or_saving", False)),
    }


def setup_pgvector_schema(conn: Any) -> None:
    """Create `vector` extension, chunk/memo/BM25-stats tables, and FTS/RBAC/HNSW indexes."""
    for stmt in _SCHEMA_STMTS:
        conn.execute(stmt)


_TSV_EXPRESSION = (
    "to_tsvector('english', coalesce(title, '') || ' ' || coalesce(section_path, '') || ' ' || "
    "coalesce(ctx_line, '') || ' ' || coalesce(body, ''))"
)


def migrate_pgvector_tsv(conn: Any) -> dict[str, Any]:
    """Idempotently upgrade legacy `tsv` columns to index `title` and `section_path` (BUG-13).

    Does NOT alter embeddings or invoke any external API. Rebuilds GIN indexes and BM25 stats.
    """
    migrated: list[str] = []
    specs = (
        ("regagent_chunks", "idx_regagent_chunks_tsv"),
        ("regagent_rbac_memos", "idx_regagent_memos_tsv"),
    )
    for table, index_name in specs:
        row = conn.execute(
            "SELECT generation_expression FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = %s AND column_name = 'tsv'",
            (table,),
        ).fetchone()
        expr = str(row[0] if row and not isinstance(row, dict) else (row.get("generation_expression") if row else "") or "").lower()
        if "title" in expr and "section_path" in expr:
            continue
        conn.execute(f"DROP INDEX IF EXISTS {index_name}")
        conn.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS tsv")
        conn.execute(
            f"ALTER TABLE {table} ADD COLUMN tsv TSVECTOR GENERATED ALWAYS AS ({_TSV_EXPRESSION}) STORED"
        )
        conn.execute(f"CREATE INDEX IF NOT EXISTS {index_name} ON {table} USING GIN (tsv)")
        migrated.append(table)
    stats = refresh_bm25_stats(conn)
    return {"migrated_tables": migrated, "bm25_stats": stats}


def refresh_bm25_stats(conn: Any) -> dict[str, Any]:
    """Recompute exact document lengths (`dl`), `regagent_lexeme_df`, and `regagent_bm25_meta`.

    Computed directly from Postgres's stored Snowball `tsvector` column with zero extensions.
    """
    conn.execute(
        """
        UPDATE regagent_chunks
        SET dl = COALESCE(
            (SELECT SUM(cardinality(u.positions))::integer FROM unnest(tsv) AS u),
            0
        )
        """
    )
    conn.execute("TRUNCATE regagent_lexeme_df")
    conn.execute(
        """
        INSERT INTO regagent_lexeme_df (lexeme, df)
        SELECT u.lexeme, COUNT(*)::integer
        FROM regagent_chunks c
        CROSS JOIN LATERAL unnest(c.tsv) AS u
        GROUP BY u.lexeme
        """
    )
    row = conn.execute(
        """
        INSERT INTO regagent_bm25_meta (id, n_docs, avg_dl)
        SELECT 1,
               COUNT(*)::integer,
               GREATEST(COALESCE(AVG(dl), 1.0), 1.0)::double precision
        FROM regagent_chunks
        ON CONFLICT (id) DO UPDATE SET
            n_docs = EXCLUDED.n_docs,
            avg_dl = EXCLUDED.avg_dl
        RETURNING n_docs, avg_dl
        """
    ).fetchone()
    lex_cnt = conn.execute("SELECT COUNT(*) FROM regagent_lexeme_df").fetchone()[0]
    n_docs = int(row[0]) if row else 0
    avg_dl = float(row[1]) if row else 1.0
    return {"n_docs": n_docs, "avg_dl": round(avg_dl, 2), "unique_lexemes": int(lex_cnt)}


class PgVectorRegulationBackend:
    """PostgreSQL `pgvector` + `tsvector` RRF backend conforming to `RegulationBackend`."""

    def __init__(
        self,
        dsn: str | None = None,
        *,
        pool: Any | None = None,
        embed_client: EmbedClient | None = None,
        settings: Settings | None = None,
        precomputed_query_vectors: dict[str, list[float]] | None = None,
        min_size: int | None = None,
        max_size: int | None = None,
        timeout: float = 10.0,
        prefetch_limit: int = 50,
    ) -> None:
        self._settings = settings or Settings()
        self._embed_client = embed_client
        self._embed_lock = threading.Lock()
        self._precomputed = precomputed_query_vectors
        self._prefetch_limit = max(10, int(prefetch_limit))
        self._owns_pool = pool is None

        if pool is not None:
            self._pool = pool
        else:
            active_dsn = (dsn or self._settings.postgres_dsn or "").strip()
            if not active_dsn:
                raise ValueError("PgVectorRegulationBackend requires REGAGENT_POSTGRES_DSN.")
            self._pool = open_shared_pool(
                active_dsn,
                min_size=min_size if min_size is not None else self._settings.postgres_pool_min,
                max_size=max_size if max_size is not None else max(2, self._settings.postgres_pool_max // 2),
                timeout=timeout,
            )

    def _get_embed_client(self) -> EmbedClient | None:
        if self._embed_client is not None:
            return self._embed_client
        if not self._settings.gemini_api_key:
            return None
        with self._embed_lock:
            if self._embed_client is None:
                self._embed_client = GeminiEmbedClient(
                    self._settings.gemini_api_key,
                    timeout_seconds=self._settings.embed_timeout_seconds,
                    max_retries=self._settings.embed_max_retries,
                )
        return self._embed_client

    def close(self) -> None:
        if self._owns_pool:
            self._pool.close()

    def ping(self) -> bool:
        with self._pool.connection() as conn:
            conn.execute("SELECT 1").fetchone()
        return True

    def _run_bm25(self, query: str, filters: dict[str, Any] | None, k: int) -> list[dict[str, Any]]:
        """Run portable pure-SQL Okapi BM25 over `regagent_chunks.tsv` Snowball lexemes."""
        tokens = _query_tokens(query)
        if not tokens:
            return []
        tsq = " | ".join(tokens)
        q_text = " ".join(tokens)
        where_sql, where_params = build_sql_where(filters)
        k1_plus_1 = _BM25_K1 + 1.0
        one_minus_b = 1.0 - _BM25_B
        sql = (
            "WITH qterms AS ("
            "  SELECT DISTINCT u.lexeme FROM unnest(to_tsvector('english', %s)) AS u"
            "), term_df AS ("
            "  SELECT l.lexeme, l.df FROM regagent_lexeme_df l JOIN qterms qt ON qt.lexeme = l.lexeme"
            "), meta AS ("
            "  SELECT GREATEST(n_docs, 1)::double precision AS n_docs, "
            "         GREATEST(avg_dl, 1.0)::double precision AS avg_dl "
            "  FROM regagent_bm25_meta WHERE id = 1"
            "), cand AS ("
            "  SELECT chunk_id, tsv, dl "
            "  FROM regagent_chunks "
            f"  WHERE ({where_sql}) AND COALESCE(node_type, 'child') <> 'parent' AND tsv @@ to_tsquery('english', %s)"
            "), scored AS ("
            "  SELECT c.chunk_id, "
            "    SUM("
            "      LN(((m.n_docs - td.df + 0.5) / (td.df + 0.5)) + 1.0) * "
            f"      ((cardinality(u.positions) * {k1_plus_1}) / "
            f"       (cardinality(u.positions) + {_BM25_K1} * ({one_minus_b} + {_BM25_B} * (c.dl / m.avg_dl))))"
            "    ) AS score "
            "  FROM cand c "
            "  CROSS JOIN meta m "
            "  JOIN LATERAL unnest(c.tsv) AS u ON TRUE "
            "  JOIN term_df td ON td.lexeme = u.lexeme "
            "  GROUP BY c.chunk_id"
            ") "
            f"SELECT rc.{_SELECT_COLS.replace(', ', ', rc.')}, s.score "
            "FROM scored s JOIN regagent_chunks rc ON rc.chunk_id = s.chunk_id "
            "ORDER BY s.score DESC, s.chunk_id ASC LIMIT %s"
        )
        params: list[Any] = [q_text, *where_params, tsq, max(1, int(k))]
        with self._pool.connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
            if not rows:
                meta_row = conn.execute("SELECT n_docs FROM regagent_bm25_meta WHERE id = 1").fetchone()
                if meta_row is None:
                    raise RuntimeError(
                        "BM25 metadata table regagent_bm25_meta is empty; run index_pgvector --refresh-bm25-only."
                    )
        return [_row_to_hit(dict(r)) for r in rows]

    def _run_fts(self, table: str, query: str, filters: dict[str, Any] | None, k: int) -> list[dict[str, Any]]:
        tsq = build_or_tsquery(query)
        if not tsq:
            return []
        where_sql, where_params = build_sql_where(filters)
        cols = _MEMO_SELECT_COLS if table == "regagent_rbac_memos" else _SELECT_COLS
        sql = (
            f"SELECT {cols}, "
            "ts_rank_cd(tsv, to_tsquery('english', %s), 32) AS score "
            f"FROM {table} "
            f"WHERE ({where_sql}) AND tsv @@ to_tsquery('english', %s) "
            "ORDER BY score DESC, chunk_id ASC "
            "LIMIT %s"
        )
        params: list[Any] = [tsq, *where_params, tsq, max(1, int(k))]
        with self._pool.connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [_row_to_hit(dict(r)) for r in rows]

    def _run_dense(
        self,
        query_vec: list[float],
        filters: dict[str, Any] | None,
        k: int,
    ) -> list[dict[str, Any]]:
        where_sql, where_params = build_sql_where(filters)
        vec_lit = format_halfvec(query_vec)
        sql = (
            f"SELECT {_SELECT_COLS}, "
            "(1.0 - (embedding <=> %s::halfvec(3072))) AS score "
            "FROM regagent_chunks "
            f"WHERE ({where_sql}) AND COALESCE(node_type, 'child') <> 'parent' AND embedding IS NOT NULL "
            "ORDER BY embedding <=> %s::halfvec(3072) ASC, chunk_id ASC "
            "LIMIT %s"
        )
        params: list[Any] = [vec_lit, *where_params, vec_lit, max(1, int(k))]
        with self._pool.connection() as conn:
            tx_cm = conn.transaction() if hasattr(conn, "transaction") else None
            if tx_cm is not None:
                with tx_cm:
                    conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
                    rows = conn.execute(sql, tuple(params)).fetchall()
            else:
                rows = conn.execute(sql, tuple(params)).fetchall()
        return [_row_to_hit(dict(r)) for r in rows]

    def _run_hybrid_rrf(
        self,
        query: str,
        query_vec: list[float],
        filters: dict[str, Any] | None,
        k: int,
        prefetch_limit: int | None = None,
    ) -> list[dict[str, Any]]:
        eff_prefetch = max(int(k), int(prefetch_limit if prefetch_limit is not None else self._prefetch_limit))
        tokens = _query_tokens(query)
        if not tokens:
            return self._run_dense(query_vec, filters, k)
        tsq = " | ".join(tokens)
        q_text = " ".join(tokens)
        where_sql, where_params = build_sql_where(filters)
        vec_lit = format_halfvec(query_vec)
        k1_plus_1 = _BM25_K1 + 1.0
        one_minus_b = 1.0 - _BM25_B
        # Apply identical WHERE filters (incl. min_role & act_id) INSIDE both CTE branches.
        sql = (
            "WITH qterms AS ("
            "  SELECT DISTINCT u.lexeme FROM unnest(to_tsvector('english', %s)) AS u"
            "), term_df AS ("
            "  SELECT l.lexeme, l.df FROM regagent_lexeme_df l JOIN qterms qt ON qt.lexeme = l.lexeme"
            "), meta AS ("
            "  SELECT GREATEST(n_docs, 1)::double precision AS n_docs, "
            "         GREATEST(avg_dl, 1.0)::double precision AS avg_dl "
            "  FROM regagent_bm25_meta WHERE id = 1"
            "), dense AS ("
            "  SELECT chunk_id, ROW_NUMBER() OVER (ORDER BY embedding <=> %s::halfvec(3072) ASC, chunk_id ASC) AS rn "
            "  FROM regagent_chunks "
            f"  WHERE ({where_sql}) AND COALESCE(node_type, 'child') <> 'parent' AND embedding IS NOT NULL "
            "  ORDER BY embedding <=> %s::halfvec(3072) ASC, chunk_id ASC "
            "  LIMIT %s"
            "), bm25_cand AS ("
            "  SELECT chunk_id, tsv, dl FROM regagent_chunks "
            f"  WHERE ({where_sql}) AND COALESCE(node_type, 'child') <> 'parent' AND tsv @@ to_tsquery('english', %s)"
            "), bm25_scored AS ("
            "  SELECT c.chunk_id, "
            "    SUM("
            "      LN(((m.n_docs - td.df + 0.5) / (td.df + 0.5)) + 1.0) * "
            f"      ((cardinality(u.positions) * {k1_plus_1}) / "
            f"       (cardinality(u.positions) + {_BM25_K1} * ({one_minus_b} + {_BM25_B} * (c.dl / m.avg_dl))))"
            "    ) AS score "
            "  FROM bm25_cand c "
            "  CROSS JOIN meta m "
            "  JOIN LATERAL unnest(c.tsv) AS u ON TRUE "
            "  JOIN term_df td ON td.lexeme = u.lexeme "
            "  GROUP BY c.chunk_id"
            "), bm25 AS ("
            "  SELECT chunk_id, ROW_NUMBER() OVER (ORDER BY score DESC, chunk_id ASC) AS rn "
            "  FROM bm25_scored ORDER BY score DESC, chunk_id ASC "
            "  LIMIT %s"
            "), fused AS ("
            "  SELECT COALESCE(d.chunk_id, b.chunk_id) AS chunk_id, "
            f"    COALESCE(1.0 / ({_RRF_K} + d.rn), 0.0) + COALESCE(1.0 / ({_RRF_K} + b.rn), 0.0) AS score "
            "  FROM dense d FULL OUTER JOIN bm25 b ON d.chunk_id = b.chunk_id "
            ") "
            f"SELECT c.{_SELECT_COLS.replace(', ', ', c.')}, fused.score "
            "FROM fused JOIN regagent_chunks c ON c.chunk_id = fused.chunk_id "
            "ORDER BY fused.score DESC, fused.chunk_id ASC "
            "LIMIT %s"
        )
        params: list[Any] = [
            q_text,
            vec_lit,
            *where_params,
            vec_lit,
            eff_prefetch,
            *where_params,
            tsq,
            eff_prefetch,
            max(1, int(k)),
        ]
        with self._pool.connection() as conn:
            tx_cm = conn.transaction() if hasattr(conn, "transaction") else None
            if tx_cm is not None:
                with tx_cm:
                    conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
                    rows = conn.execute(sql, tuple(params)).fetchall()
            else:
                rows = conn.execute(sql, tuple(params)).fetchall()
            if not rows:
                meta_row = conn.execute("SELECT n_docs FROM regagent_bm25_meta WHERE id = 1").fetchone()
                if meta_row is None:
                    raise RuntimeError(
                        "BM25 metadata table regagent_bm25_meta is empty; run index_pgvector --refresh-bm25-only."
                    )
        return [_row_to_hit(dict(r)) for r in rows]

    def search_public(
        self,
        query: str,
        *,
        filters: dict[str, Any],
        k: int,
        mode: SearchMode,
        temporal_graph: TemporalGraph | None,
        entity: str | None,
        as_of: str | date | None,
    ) -> list[dict[str, Any]]:
        if mode in _UNSUPPORTED_PGVECTOR_MODES:
            raise ValueError(
                f"Mode {mode!r} (Qwen3 1024d) is not supported on the pgvector backend; use 'hybrid', 'dense', or 'bm25'."
            )
        effective_filters = (
            apply_temporal_pre_filter(
                filters,
                entity=entity,
                as_of=as_of,
                graph=temporal_graph,
                include_consolidated=True,
            )
            if temporal_graph is not None
            else filters
        )
        if effective_filters is not None and effective_filters.get("act_id") == []:
            return []

        fallback_used = False
        if mode == "bm25":
            hits = self._run_bm25(query, effective_filters, k)
        else:
            try:
                qvec = embed_query(
                    query,
                    client=self._get_embed_client(),
                    settings=self._settings,
                    precomputed=self._precomputed,
                )
                if mode == "dense":
                    hits = self._run_dense(qvec, effective_filters, k)
                else:
                    hits = self._run_hybrid_rrf(query, qvec, effective_filters, k)
            except (ValueError, genai_errors.APIError, *NETWORK_ERRORS) as exc:
                _logger.warning(
                    "pgvector dense/hybrid mode=%s unavailable (%s); falling back to SQL BM25.",
                    mode,
                    type(exc).__name__,
                )
                hits = self._run_bm25(query, effective_filters, k)
                fallback_used = True

        if temporal_graph is not None:
            hits, _, _ = exclude_superseded_chunks(hits, as_of=as_of, graph=temporal_graph)
        # Defense-in-depth Layer-2 RBAC post-filter.
        allowed = filters.get("min_role") if filters else None
        if allowed is not None:
            allowed_tuple = (allowed,) if isinstance(allowed, str) else tuple(allowed)
            hits = filter_hits_by_role(hits, allowed_tuple)
        if fallback_used:
            for item in hits:
                item["retrieval_fallback"] = "bm25"
        return hits[:k]

    def search_memos(
        self,
        query: str,
        *,
        filters: dict[str, Any],
        k: int,
    ) -> list[dict[str, Any]]:
        hits = self._run_fts("regagent_rbac_memos", query, filters, k)
        allowed = filters.get("min_role") if filters else None
        if allowed is not None:
            allowed_tuple = (allowed,) if isinstance(allowed, str) else tuple(allowed)
            hits = filter_hits_by_role(hits, allowed_tuple)
        return hits[:k]

    def fetch_section_siblings(
        self,
        act_id: str,
        section_path: str,
        allowed_roles: Sequence[str],
    ) -> list[dict[str, Any]]:
        """Return RBAC-filtered public chunks sharing `(act_id, section_path)` for parent expansion."""
        if not act_id or not section_path or not allowed_roles:
            return []
        sql = (
            f"SELECT {_SELECT_COLS}, 0.0 AS score "
            "FROM regagent_chunks "
            "WHERE act_id = %s AND section_path = %s AND min_role = ANY(%s::text[]) "
            "AND COALESCE(node_type, 'child') <> 'parent'"
        )
        with self._pool.connection() as conn:
            rows = conn.execute(sql, (act_id, section_path, list(allowed_roles))).fetchall()
        return filter_hits_by_role([_row_to_hit(dict(r)) for r in rows], tuple(allowed_roles))

    def fetch_parent_chunks(
        self,
        parent_ids: Sequence[str],
        allowed_roles: Sequence[str],
    ) -> dict[str, dict[str, Any]]:
        """Fetch explicit parent section nodes by ID with strict server-side RBAC enforcement."""
        clean_ids = [str(pid) for pid in parent_ids if pid]
        if not clean_ids or not allowed_roles:
            return {}
        sql = (
            f"SELECT {_SELECT_COLS}, 0.0 AS score "
            "FROM regagent_chunks "
            "WHERE chunk_id = ANY(%s::text[]) AND min_role = ANY(%s::text[])"
        )
        with self._pool.connection() as conn:
            rows = conn.execute(sql, (clean_ids, list(allowed_roles))).fetchall()
        safe = filter_hits_by_role([_row_to_hit(dict(r)) for r in rows], tuple(allowed_roles))
        return {h["chunk_id"]: h for h in safe}

    def eligible_act_ids_sql(
        self,
        *,
        entity: str | None = None,
        as_of: str | date,
        include_dpdp: bool = True,
    ) -> list[str]:
        """Resolve point-in-time eligible `act_id`s directly from SQL `regagent_applicability`."""
        eff_date = as_of.isoformat() if isinstance(as_of, date) else str(as_of)[:10]
        clauses = [
            "section_scope = '*'",
            "effective_from <= %s::date",
            "(effective_to IS NULL OR effective_to >= %s::date)",
        ]
        params: list[Any] = [eff_date, eff_date]
        if entity and entity != "all_regulated_entities":
            clauses.append("entity_types && %s::text[]")
            params.append([entity, "all_regulated_entities"])
        if not include_dpdp:
            clauses.append("NOT (act_id = ANY(%s::text[]))")
            params.append(["IND_central_22037", "IN_MEITY_DPDP_RULES_2025"])
        sql = (
            "SELECT DISTINCT act_id FROM regagent_applicability "
            f"WHERE {' AND '.join(clauses)} ORDER BY act_id ASC"
        )
        with self._pool.connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [str(r["act_id"] if isinstance(r, dict) else r[0]) for r in rows]

    def list_memo_chunks(self, *, allowed_roles: Sequence[str]) -> list[dict[str, Any]]:
        if not allowed_roles:
            return []
        sql = (
            f"SELECT {_MEMO_SELECT_COLS}, 0.0 AS score "
            "FROM regagent_rbac_memos "
            "WHERE min_role = ANY(%s::text[]) "
            "ORDER BY act_id ASC, chunk_id ASC"
        )
        with self._pool.connection() as conn:
            rows = conn.execute(sql, (list(allowed_roles),)).fetchall()
        return filter_hits_by_role([_row_to_hit(dict(r)) for r in rows], tuple(allowed_roles))
