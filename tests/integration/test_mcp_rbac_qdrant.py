"""Live Docker Qdrant RBAC and hybrid Prefetch integration tests over FastMCP HTTP."""
from __future__ import annotations

import json
from urllib.error import URLError
from urllib.request import urlopen

import httpx2
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from qdrant_client import QdrantClient, models

from regagent.config import Settings
from regagent.ingest.memos import index_synthetic_memos
from regagent.mcp import (
    BearerRbacTokenVerifier,
    QdrantRegulationBackend,
    create_mcp_server,
    issue_rbac_jwt,
)
from regagent.retrieval.hybrid import search as hybrid_search

TEST_SECRET = "regagent-qdrant-rbac-integration-secret-32bytes"


def _qdrant_reachable(url: str) -> bool:
    try:
        with urlopen(f"{url.rstrip('/')}/collections", timeout=0.6) as resp:
            return int(resp.status) == 200
    except (URLError, TimeoutError, OSError):
        return False


def _asgi_factory(app):
    def _make(**kwargs):
        kwargs.pop("transport", None)
        return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), **kwargs)

    return _make


@pytest.mark.integration
@pytest.mark.anyio
async def test_live_qdrant_rbac_zero_leak_over_fastmcp_http() -> None:
    cfg = Settings()
    if not _qdrant_reachable(cfg.qdrant_url):
        pytest.skip(f"Qdrant not reachable at {cfg.qdrant_url}")

    client = QdrantClient(url=cfg.qdrant_url)
    indexed = index_synthetic_memos(client=client, settings=cfg)
    assert indexed["memos_indexed"] == 10

    backend = QdrantRegulationBackend(client=client, settings=cfg)
    verifier = BearerRbacTokenVerifier(jwt_secret=TEST_SECRET)
    srv = create_mcp_server(auth_verifier=verifier, backend=backend, settings=cfg, today="2026-12-15")
    app = srv.http_app(transport="http")

    analyst_jwt = issue_rbac_jwt(subject="qdrant-analyst", role="analyst", secret=TEST_SECRET)
    co_jwt = issue_rbac_jwt(subject="qdrant-co", role="compliance_officer", secret=TEST_SECRET)

    async with app.router.lifespan_context(app):
        async with Client(
            StreamableHttpTransport("http://testserver/mcp", httpx_client_factory=_asgi_factory(app), auth=analyst_jwt)
        ) as ca:
            res_a = await ca.call_tool(
                "search_regulations",
                {
                    "query": "STR-CB-402 dormant FIU escalation PMLA Rule 3 commercial banks KYC",
                    "entity": "commercial_banks",
                    "mode": "bm25",
                    "k": 10,
                },
            )
            data_a = res_a.data
            assert data_a["caller_role"] == "analyst"
            assert "CO-MEMO-STR-01" not in json.dumps(data_a)
            assert "MEMO_SYNTH_" not in json.dumps(data_a)
            assert all(h["min_role"] == "analyst" for h in data_a["hits"])
            assert any(h["act_id"] == "REG_RBI_169md" for h in data_a["hits"])

        async with Client(
            StreamableHttpTransport("http://testserver/mcp", httpx_client_factory=_asgi_factory(app), auth=co_jwt)
        ) as cc:
            res_c = await cc.call_tool(
                "search_regulations",
                {
                    "query": "STR-CB-402 dormant FIU escalation PMLA Rule 3 commercial banks KYC",
                    "entity": "commercial_banks",
                    "mode": "bm25",
                    "k": 10,
                },
            )
            data_c = res_c.data
            assert data_c["caller_role"] == "compliance_officer"
            assert "CO-MEMO-STR-01" in json.dumps(data_c)
            assert any(h["act_id"] == "MEMO_SYNTH_01" for h in data_c["hits"])


@pytest.mark.integration
@pytest.mark.anyio
async def test_live_qdrant_layer_one_blocks_memos_even_with_post_filter_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Layer 1 Qdrant isolation: disable Python `filter_hits_by_role`; Qdrant alone blocks memos."""
    cfg = Settings()
    if not _qdrant_reachable(cfg.qdrant_url):
        pytest.skip(f"Qdrant not reachable at {cfg.qdrant_url}")

    client = QdrantClient(url=cfg.qdrant_url)
    index_synthetic_memos(client=client, settings=cfg)
    backend = QdrantRegulationBackend(client=client, settings=cfg)
    verifier = BearerRbacTokenVerifier(jwt_secret=TEST_SECRET)
    srv = create_mcp_server(auth_verifier=verifier, backend=backend, settings=cfg, today="2026-12-15")
    monkeypatch.setattr("regagent.mcp.server.filter_hits_by_role", lambda hits, _roles: list(hits))

    app = srv.http_app(transport="http")
    analyst_jwt = issue_rbac_jwt(subject="qdrant-l1-analyst", role="analyst", secret=TEST_SECRET)
    async with (
        app.router.lifespan_context(app),
        Client(
            StreamableHttpTransport("http://testserver/mcp", httpx_client_factory=_asgi_factory(app), auth=analyst_jwt)
        ) as ca,
    ):
        res = await ca.call_tool(
            "search_regulations",
            {
                "query": "STR-CB-402 dormant FIU escalation PMLA Rule 3 commercial banks KYC",
                "entity": "commercial_banks",
                "mode": "bm25",
                "k": 10,
            },
        )
        assert "CO-MEMO-STR-01" not in json.dumps(res.data)
        assert "MEMO_SYNTH_" not in json.dumps(res.data)

    # Also prove Qdrant Layer-1 min_role filter directly against regagent_rbac_memos.
    direct_memo_hits = backend.search_memos(
        "STR-CB-402 dormant FIU escalation PMLA Rule 3",
        filters={"min_role": ["analyst"]},
        k=10,
    )
    assert direct_memo_hits == []


@pytest.mark.integration
def test_live_qdrant_hybrid_prefetch_isolates_min_role_across_dense_and_bm25() -> None:
    """Empirically verify `qdrant-client==1.17.1` Prefetch filters block restricted hits in RRF."""
    cfg = Settings()
    if not _qdrant_reachable(cfg.qdrant_url):
        pytest.skip(f"Qdrant not reachable at {cfg.qdrant_url}")

    client = QdrantClient(url=cfg.qdrant_url)
    tmp_col = "_tmp_regagent_prefetch_rbac_test"
    if client.collection_exists(tmp_col):
        client.delete_collection(tmp_col)

    try:
        client.create_collection(
            collection_name=tmp_col,
            vectors_config={"dense": models.VectorParams(size=4, distance=models.Distance.COSINE)},
            sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)},
        )
        client.create_payload_index(tmp_col, "min_role", models.PayloadSchemaType.KEYWORD)
        client.create_payload_index(tmp_col, "entity_type", models.PayloadSchemaType.KEYWORD)

        client.upsert(
            collection_name=tmp_col,
            points=[
                models.PointStruct(
                    id="00000000-0000-4000-8000-000000000001",
                    vector={
                        "dense": [0.2, 0.9, 0.0, 0.0],
                        "bm25": models.Document(text="general commercial bank public kyc guideline", model="Qdrant/bm25"),
                    },
                    payload={
                        "chunk_id": "pub-chunk",
                        "act_id": "REG_PUB",
                        "min_role": "analyst",
                        "entity_type": ["commercial_banks"],
                        "body": "general commercial bank public kyc guideline",
                    },
                ),
                models.PointStruct(
                    id="00000000-0000-4000-8000-000000000002",
                    vector={
                        "dense": [1.0, 0.0, 0.0, 0.0],
                        "bm25": models.Document(text="STR-CB-402 exact secret escalation rule", model="Qdrant/bm25"),
                    },
                    payload={
                        "chunk_id": "co-secret-chunk",
                        "act_id": "MEMO_SECRET",
                        "min_role": "compliance_officer",
                        "entity_type": ["commercial_banks"],
                        "body": "STR-CB-402 exact secret escalation rule",
                    },
                ),
            ],
            wait=True,
        )

        query_text = "STR-CB-402 exact secret escalation rule"
        precomputed = {query_text: [1.0, 0.0, 0.0, 0.0]}

        analyst_hits = hybrid_search(
            query_text,
            mode="hybrid",
            filters={"entity_type": ["commercial_banks"], "min_role": ["analyst"]},
            k=5,
            client=client,
            collection_name=tmp_col,
            precomputed_query_vectors=precomputed,
        )
        assert [h["act_id"] for h in analyst_hits] == ["REG_PUB"]

        co_hits = hybrid_search(
            query_text,
            mode="hybrid",
            filters={"entity_type": ["commercial_banks"], "min_role": ["analyst", "compliance_officer"]},
            k=5,
            client=client,
            collection_name=tmp_col,
            precomputed_query_vectors=precomputed,
        )
        assert co_hits[0]["act_id"] == "MEMO_SECRET"
    finally:
        if client.collection_exists(tmp_col):
            client.delete_collection(tmp_col)
