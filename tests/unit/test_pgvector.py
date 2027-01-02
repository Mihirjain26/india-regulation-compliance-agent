"""Unit tests for pgvector SQL filtering, RBAC isolation, Neon pool settings, /ready, and /v1/demo-token."""
from __future__ import annotations

from datetime import date
from typing import Any, Self

import pytest
from fastapi.testclient import TestClient

from regagent.agent import DeterministicExtractiveLlmClient
from regagent.api import create_api_app
from regagent.config import Settings
from regagent.mcp.auth import BearerRbacTokenVerifier
from regagent.mcp.server import InMemoryRegulationBackend
from regagent.persistence import postgres as pg_mod
from regagent.retrieval.pgvector_store import (
    PgVectorRegulationBackend,
    build_or_tsquery,
    build_sql_where,
    format_halfvec,
)

TEST_JWT_SECRET = "pgvector-unit-test-secret-at-least-32-bytes-long!"
TEST_HMAC_KEY = "pgvector-hmac-test-secret-at-least-32-bytes-min!"
TEST_TODAY = date(2026, 12, 28)


class _FakeCursor:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[dict[str, Any]]:
        return self._rows

    def fetchone(self) -> tuple[int]:
        return (1,)


class _RecordingPool:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows = rows or []
        self.calls: list[tuple[str, tuple[Any, ...] | None]] = []

    def connection(self) -> Self:
        return self

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, sql: str, params: tuple[Any, ...] | None = None) -> _FakeCursor:
        self.calls.append((sql, params))
        return _FakeCursor(self.rows)

    def close(self) -> None:
        return None


def test_build_or_tsquery_and_format_halfvec() -> None:
    tsq = build_or_tsquery("Under RBI Commercial Banks KYC Directions, within 30 days?")
    assert " | " in tsq
    assert "under" not in tsq.split(" | ")
    assert "rbi" in tsq.split(" | ")
    assert "30" in tsq.split(" | ")
    assert build_or_tsquery("???") == ""
    assert format_halfvec([0.5, -1.25, 0.0]) == "[0.5,-1.25,0]"


def test_build_sql_where_parameterizes_entity_temporal_and_rbac() -> None:
    where_sql, params = build_sql_where(
        {
            "entity_type": ["commercial_banks", "all_regulated_entities"],
            "act_id": ["REG_RBI_169md"],
            "min_role": ["analyst"],
            "edition_date_lte": "2025-11-28T23:59:59Z",
            "exclude_statuses": ["withdrawn"],
        }
    )
    assert "entity_type && %s::text[]" in where_sql
    assert "act_id = ANY(%s::text[])" in where_sql
    assert "min_role = ANY(%s::text[])" in where_sql
    assert "edition_date <= %s::date" in where_sql
    assert "NOT (status = ANY(%s::text[]))" in where_sql
    assert params == [
        ["commercial_banks", "all_regulated_entities"],
        ["REG_RBI_169md"],
        ["analyst"],
        "2025-11-28",
        ["withdrawn"],
    ]


def test_pgvector_backend_filters_both_hybrid_cte_branches_and_post_filters_rbac() -> None:
    pool = _RecordingPool(
        rows=[
            {
                "chunk_id": "pub_1",
                "act_id": "REG_RBI_169md",
                "title": "KYC Directions",
                "section_path": "Section 41",
                "edition_date": date(2025, 11, 28),
                "status": "in_force",
                "entity_type": ["commercial_banks"],
                "family": "direction_2025",
                "series": "directions_2025",
                "ctx_line": "KYC",
                "body": "Submit update within 30 days.",
                "source_url": "https://rbi.org.in",
                "min_role": "analyst",
                "score": 0.032,
            },
            {
                # Simulated rogue row bypassing SQL filter: Layer-2 must still drop it for analyst!
                "chunk_id": "memo_1",
                "act_id": "MEMO_SYNTH_01",
                "title": "Restricted",
                "section_path": "Sec 1",
                "edition_date": date(2026, 6, 1),
                "status": "current",
                "entity_type": ["commercial_banks"],
                "family": "internal_memo",
                "series": "synthetic_rbac_memos",
                "ctx_line": "Memo",
                "body": "SYNTHETIC_OFFICER_CANARY",
                "source_url": "synthetic://memo",
                "min_role": "compliance_officer",
                "score": 0.031,
            },
        ]
    )
    backend = PgVectorRegulationBackend(
        pool=pool,
        precomputed_query_vectors={"updated KYC 30 days": [0.1] * 3072},
    )
    hits = backend.search_public(
        "updated KYC 30 days",
        filters={"entity_type": ["commercial_banks"], "min_role": ["analyst"]},
        k=5,
        mode="hybrid",
        temporal_graph=None,
        entity="commercial_banks",
        as_of=None,
    )
    assert [h["chunk_id"] for h in hits] == ["pub_1"]
    sql = pool.calls[0][0]
    assert sql.count("min_role = ANY(%s::text[])") == 2

    assert backend.ping() is True
    assert pool.calls[-1][0] == "SELECT 1"

    memo_pool = _RecordingPool(rows=[pool.rows[1]])
    memo_backend = PgVectorRegulationBackend(pool=memo_pool)
    memos = memo_backend.search_memos("escalation", filters={"min_role": ["analyst"]}, k=5)
    assert memos == []
    assert "regagent_rbac_memos" in memo_pool.calls[0][0]
    assert "min_role = ANY(%s::text[])" in memo_pool.calls[0][0]


def test_pgvector_backend_falls_back_to_fts_when_embedding_fails() -> None:
    pool = _RecordingPool(rows=[])
    backend = PgVectorRegulationBackend(
        pool=pool,
        settings=Settings(gemini_api_key="", postgres_dsn=""),
    )
    hits = backend.search_public(
        "updated KYC 30 days",
        filters={"min_role": ["analyst"]},
        k=5,
        mode="hybrid",
        temporal_graph=None,
        entity=None,
        as_of=None,
    )
    assert hits == []
    assert "regagent_lexeme_df" in pool.calls[0][0]
    assert "regagent_bm25_meta" in pool.calls[0][0]


def test_postgres_pools_use_prepare_threshold_none_and_ping_select_1(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_kwargs: list[dict[str, Any]] = []
    executed_sql: list[str] = []

    class _FakeConn:
        def execute(self, sql: str) -> _FakeCursor:
            executed_sql.append(sql)
            return _FakeCursor([])

    class _FakePool:
        check_connection = object()

        def __init__(self, **kwargs: Any) -> None:
            captured_kwargs.append(kwargs)

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def connection(self) -> Self:
            return self

        def __getattr__(self, _name: str) -> Any:
            raise AttributeError

        def execute(self, sql: str) -> _FakeCursor:
            executed_sql.append(sql)
            return _FakeCursor([])

        def close(self) -> None:
            return None

    class _FakeSaver:
        def __init__(self, _pool: Any) -> None:
            pass

        def setup(self) -> None:
            return None

    monkeypatch.setattr(pg_mod, "ConnectionPool", _FakePool)
    monkeypatch.setattr(pg_mod, "PostgresSaver", _FakeSaver)

    sink = pg_mod.PostgresLedgerSink("postgresql://u:p@ep-pooler.neon.tech/db", setup_schema=False)
    assert sink.ping() is True
    assert executed_sql == ["SELECT 1"]
    sink.close()

    with pg_mod.open_checkpointer("postgresql://u:p@ep-pooler.neon.tech/db"):
        pass

    assert len(captured_kwargs) == 2
    for kw in captured_kwargs:
        assert kw["check"] is _FakePool.check_connection
        assert kw["kwargs"]["prepare_threshold"] is None
        assert kw["kwargs"]["autocommit"] is True


def test_demo_token_disabled_by_default_and_analyst_only_when_enabled() -> None:
    verifier = BearerRbacTokenVerifier(jwt_secret=TEST_JWT_SECRET, require_configured=True)
    off_app = create_api_app(
        backend=InMemoryRegulationBackend(public_hits=[], memo_hits=[]),
        verifier=verifier,
        llm_client=DeterministicExtractiveLlmClient(),
        settings=Settings(
            postgres_dsn="",
            mcp_jwt_secret=TEST_JWT_SECRET,
            pii_audit_hmac_key=TEST_HMAC_KEY,
            enable_demo_token=False,
        ),
        today=TEST_TODAY,
    )
    with TestClient(off_app, base_url="http://127.0.0.1") as client:
        assert client.get("/health").json()["demo_token_enabled"] is False
        assert client.post("/v1/demo-token").status_code == 404
        assert client.get("/ready").status_code == 200
        assert client.get("/readyz").status_code == 200

    on_app = create_api_app(
        backend=InMemoryRegulationBackend(public_hits=[], memo_hits=[]),
        verifier=verifier,
        llm_client=DeterministicExtractiveLlmClient(),
        settings=Settings(
            postgres_dsn="",
            mcp_jwt_secret=TEST_JWT_SECRET,
            pii_audit_hmac_key=TEST_HMAC_KEY,
            enable_demo_token=True,
            demo_token_ttl_seconds=300,
        ),
        today=TEST_TODAY,
    )
    with TestClient(on_app, base_url="http://127.0.0.1") as client:
        assert client.get("/health").json()["demo_token_enabled"] is True
        tok_r = client.post("/v1/demo-token")
        assert tok_r.status_code == 200
        data = tok_r.json()
        assert data["role"] == "analyst"
        assert data["expires_in_seconds"] == 300
        # Demo token must NEVER access /v1/audit.
        assert (
            client.get("/v1/audit", headers={"Authorization": f"Bearer {data['token']}"}).status_code
            == 403
        )


def test_fetch_section_siblings_selects_source_chunk_id_for_natural_order() -> None:
    pool = _RecordingPool(
        rows=[
            {
                "chunk_id": "c2",
                "source_chunk_id": "REG_RBI_169md_s028_2",
                "act_id": "REG_RBI_169md",
                "title": "KYC Directions",
                "section_path": "Section 28",
                "edition_date": date(2025, 11, 28),
                "status": "in_force",
                "entity_type": ["commercial_banks"],
                "family": "direction_2025",
                "series": "directions_2025",
                "ctx_line": "KYC",
                "body": "(2) Withdrawals capped.",
                "source_url": "https://rbi.org.in",
                "min_role": "analyst",
                "score": 0.0,
            },
            {
                "chunk_id": "c1",
                "source_chunk_id": "REG_RBI_169md_s028_1",
                "act_id": "REG_RBI_169md",
                "title": "KYC Directions",
                "section_path": "Section 28",
                "edition_date": date(2025, 11, 28),
                "status": "in_force",
                "entity_type": ["commercial_banks"],
                "family": "direction_2025",
                "series": "directions_2025",
                "ctx_line": "KYC",
                "body": "(1) Credits capped.",
                "source_url": "https://rbi.org.in",
                "min_role": "analyst",
                "score": 0.0,
            },
        ]
    )
    backend = PgVectorRegulationBackend(pool=pool)
    sibs = backend.fetch_section_siblings("REG_RBI_169md", "Section 28", ("analyst",))
    assert "source_chunk_id" in pool.calls[0][0]
    assert [s["source_chunk_id"] for s in sibs] == ["REG_RBI_169md_s028_2", "REG_RBI_169md_s028_1"]

    from regagent.retrieval.parent_expand import expand_short_section_chunks

    expanded = expand_short_section_chunks(
        [sibs[0]],
        allowed_roles=("analyst",),
        fetch_siblings=backend.fetch_section_siblings,
    )
    assert expanded[0]["body"].index("(1) Credits") < expanded[0]["body"].index("(2) Withdrawals")
