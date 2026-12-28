"""Live PostgreSQL 17 + pgvector integration tests (skipped unless REGAGENT_POSTGRES_DSN is set)."""
from __future__ import annotations

import os

import pytest

from regagent.config import Settings
from regagent.persistence import open_shared_pool
from regagent.retrieval.pgvector_store import PgVectorRegulationBackend
from regagent.temporal import TemporalGraph

pytestmark = pytest.mark.integration


def _pg_dsn() -> str:
    return (os.environ.get("REGAGENT_POSTGRES_DSN") or Settings().postgres_dsn or "").strip()


def test_pgvector_live_shared_pool_bm25_timeouts_and_rbac_memos() -> None:
    dsn = _pg_dsn()
    if not dsn:
        pytest.skip("REGAGENT_POSTGRES_DSN not set")

    pool = open_shared_pool(dsn, min_size=1, max_size=2, connect_timeout=5, statement_timeout_ms=8000)
    try:
        with pool.connection() as conn:
            val = conn.execute("SHOW statement_timeout").fetchone()
            assert val is not None and val["statement_timeout"] == "8s"

        backend = PgVectorRegulationBackend(pool=pool, settings=Settings(postgres_dsn=dsn))
        assert backend.ping() is True

        tg = TemporalGraph.from_yaml()
        hits = backend.search_public(
            "periodic KYC updation high risk two years",
            filters={"entity_type": ["commercial_banks", "all_regulated_entities"], "min_role": ["analyst"]},
            k=5,
            mode="bm25",
            temporal_graph=tg,
            entity="commercial_banks",
            as_of="2026-12-28",
        )
        assert len(hits) >= 1
        assert all(h["min_role"] == "analyst" for h in hits)

        # Qwen3 1024d mode fails explicitly on pgvector
        with pytest.raises(ValueError, match="not supported on the pgvector backend"):
            backend.search_public(
                "KYC",
                filters={"min_role": ["analyst"]},
                k=3,
                mode="dense_qwen3",
                temporal_graph=tg,
                entity=None,
                as_of="2026-12-28",
            )

        # RBAC memo isolation
        assert backend.list_memo_chunks(allowed_roles=("analyst",)) == []
        officer_memos = backend.list_memo_chunks(allowed_roles=("analyst", "compliance_officer"))
        assert len(officer_memos) == 10
    finally:
        pool.close()
