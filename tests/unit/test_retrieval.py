from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest
from qdrant_client import models

from regagent.config import Settings
from regagent.ingest.embed import (
    assert_within_token_cap,
    embed_documents_cached,
    embed_query,
    estimate_tokens,
    format_chunk_text,
)
from regagent.retrieval.hybrid import build_filter, search
from regagent.retrieval.store import collection_name_for

CHUNKS_PARQUET = Path(__file__).resolve().parents[2] / "data" / "interim" / "chunks.parquet"


def test_format_chunk_text_variants():
    assert format_chunk_text("Section 5", "Body text", variant="body") == "Body text"
    assert format_chunk_text("Section 5", "Body text", variant="ctx_body") == "Section 5\n\nBody text"
    assert (
        format_chunk_text("Section 5", "Body text", variant="ctx_prefix_body", prefix="RBI NBFC 2025.")
        == "RBI NBFC 2025.\n\nSection 5\n\nBody text"
    )
    with pytest.raises(ValueError, match="Unknown text variant"):
        format_chunk_text("Section 5", "Body text", variant="bad")


def test_token_cap_fails_over_limit():
    assert_within_token_cap(["short legal clause"], max_tokens=1800)
    too_long = "word " * 1900
    with pytest.raises(ValueError, match="exceed max_tokens=1800"):
        assert_within_token_cap([too_long], max_tokens=1800)


@pytest.mark.skipif(not CHUNKS_PARQUET.exists(), reason="chunks.parquet not generated locally")
def test_all_corpus_chunks_stay_below_1800_token_cap():
    df = pd.read_parquet(CHUNKS_PARQUET)
    texts = [
        format_chunk_text(c, b, variant="ctx_body")
        for c, b in zip(df["ctx_line"].fillna(""), df["body"], strict=True)
    ]
    # Include 150 tokens headroom for future Variant E contextual prefixes.
    peak = assert_within_token_cap(texts, max_tokens=1800)
    assert peak + 150 <= 1800, f"Peak chunk tokens ({peak}) leaves insufficient prefix headroom"
    assert estimate_tokens(texts[0]) > 0


def test_embed_documents_cached_checkpoints_and_skips_cached(tmp_path):
    calls: list[list[str]] = []

    class FakeEmbedClient:
        def embed_batch(self, texts, *, model, task_type, dimensions=None):
            calls.append(list(texts))
            assert task_type == "RETRIEVAL_DOCUMENT"
            return [[float(i + 1)] * 4 for i, _ in enumerate(texts)]

    cache_path = tmp_path / "emb.parquet"
    cfg = Settings(
        embedding_dimensions=4,
        embedding_cache_path=cache_path,
        max_embed_tokens=1800,
    )
    records = [
        {"chunk_id": "id-1", "text": "First KYC rule"},
        {"chunk_id": "id-2", "text": "Second KYC rule"},
    ]

    first = embed_documents_cached(
        records,
        client=FakeEmbedClient(),
        settings=cfg,
        cache_path=cache_path,
        batch_size=1,
        checkpoint_every=1,
        rpm_sleep_seconds=0.0,
    )
    assert len(calls) == 2
    assert cache_path.exists()
    assert first["id-1"] == [1.0, 1.0, 1.0, 1.0]

    # Second run with same text hits cache with zero API calls.
    calls.clear()
    second = embed_documents_cached(
        records,
        client=FakeEmbedClient(),
        settings=cfg,
        cache_path=cache_path,
        rpm_sleep_seconds=0.0,
    )
    assert calls == []
    assert second == first


def test_embed_query_uses_precomputed_or_retrieval_query():
    pre = {"what is kyc?": [0.1, 0.2, 0.3]}
    assert embed_query("what is kyc?", precomputed=pre) == [0.1, 0.2, 0.3]

    fake = MagicMock()
    fake.embed_batch.return_value = [[0.5, 0.6]]
    cfg = Settings(embedding_dimensions=3072)
    out = embed_query("new query", client=fake, settings=cfg, precomputed=pre)
    assert out == [0.5, 0.6]
    fake.embed_batch.assert_called_once_with(
        ["new query"],
        model=cfg.embedding_model,
        task_type="RETRIEVAL_QUERY",
        dimensions=3072,
    )


def test_build_filter_conditions():
    assert build_filter(None) is None
    assert build_filter({}) is None

    f = build_filter(
        {
            "entity_type": "nbfcs",
            "min_role": ["analyst", "compliance_officer"],
            "edition_date_lte": "2025-11-28",
            "exclude_statuses": ["withdrawn"],
        }
    )
    assert f is not None
    assert len(f.must) == 3
    assert len(f.must_not) == 1
    assert f.must[0].key == "entity_type"
    assert isinstance(f.must[0].match, models.MatchValue)
    assert f.must[1].key == "min_role"
    assert isinstance(f.must[1].match, models.MatchAny)
    assert f.must[2].key == "edition_date"
    assert isinstance(f.must[2].range, models.DatetimeRange)
    assert f.must_not[0].key == "status"


def test_hybrid_search_passes_filter_to_both_prefetches():
    mock_client = MagicMock()
    mock_client.query_points.return_value = SimpleNamespace(
        points=[
            models.ScoredPoint(
                id="00000000-0000-0000-0000-000000000001",
                version=1,
                score=0.95,
                payload={
                    "chunk_id": "c1",
                    "act_id": "REG_RBI_361md1e2f8ea063454ad5afa1d02a1ba5aca7",
                    "title": "NBFC KYC Directions, 2025",
                    "section_path": "Section 10",
                    "edition_date": "2025-11-28",
                    "status": "current",
                    "entity_type": ["nbfcs"],
                    "family": "direction_2025",
                    "series": "directions_2025",
                    "ctx_line": "Section 10",
                    "body": "NBFC CDD requirements",
                    "source_url": "https://rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12943",
                    "min_role": "analyst",
                },
            )
        ]
    )

    hits = search(
        "customer due diligence",
        mode="hybrid",
        filters={"entity_type": "nbfcs", "min_role": "analyst"},
        k=5,
        prefetch_limit=50,
        client=mock_client,
        precomputed_query_vectors={"customer due diligence": [0.1] * 3072},
    )
    assert len(hits) == 1
    assert hits[0]["source_url"] == "https://rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=12943"
    kwargs = mock_client.query_points.call_args.kwargs
    assert kwargs["collection_name"] == collection_name_for("regagent_kyc_v1", "ctx_body")
    assert len(kwargs["prefetch"]) == 2
    assert kwargs["prefetch"][0].using == "dense" and kwargs["prefetch"][0].limit == 50
    assert kwargs["prefetch"][1].using == "bm25" and kwargs["prefetch"][1].limit == 50
    assert kwargs["prefetch"][0].filter is not None and kwargs["prefetch"][1].filter is not None


def test_hybrid_qwen3_uses_dense_qwen3_slot():
    mock_client = MagicMock()
    mock_client.query_points.return_value = SimpleNamespace(points=[])

    search(
        "kyc rules",
        mode="hybrid_qwen3",
        filters={"entity_type": "nbfcs"},
        k=5,
        client=mock_client,
        precomputed_query_vectors={"kyc rules": [0.1] * 1024},
    )
    kwargs = mock_client.query_points.call_args.kwargs
    assert kwargs["prefetch"][0].using == "dense_qwen3"
    assert kwargs["prefetch"][1].using == "bm25"


def test_index_chunks_loads_hash_matched_qwen3_cache(tmp_path):
    from regagent.ingest.embed import text_sha256
    from regagent.ingest.index import index_chunks

    chunks_df = pd.DataFrame(
        [
            {
                "chunk_id": "00000000-0000-0000-0000-000000000001",
                "source_chunk_id": "s1",
                "act_id": "A1",
                "family": "direction_2025",
                "series": "directions_2025",
                "entity_type": ["nbfcs"],
                "title": "T1",
                "section_path": "Section 1",
                "ctx_line": "Header 1",
                "body": "Body 1",
                "edition_date": "2025-11-28",
                "updated_as_on": None,
                "coverage_cutoff": None,
                "status_source": "RBI",
                "source_url": "https://rbi.org.in/1",
                "min_role": "analyst",
            }
        ]
    )
    chunks_path = tmp_path / "chunks.parquet"
    chunks_df.to_parquet(chunks_path, index=False)

    qwen_path = tmp_path / "qwen3.parquet"
    pd.DataFrame(
        [
            {
                "chunk_id": "00000000-0000-0000-0000-000000000001",
                "text_hash": text_sha256("Header 1\n\nBody 1"),
                "embedding": [0.25] * 1024,
            }
        ]
    ).to_parquet(qwen_path, index=False)

    mock_qdrant = MagicMock()
    mock_qdrant.collection_exists.return_value = True
    rep = index_chunks(
        chunks_path,
        client=mock_qdrant,
        bm25_only=True,
        qwen3_cache_path=qwen_path,
    )
    assert rep["points_upserted"] == 1
    assert rep["qwen3_vectors"] == 1
    upserted_point = mock_qdrant.upsert.call_args.kwargs["points"][0]
    assert "dense_qwen3" in upserted_point.vector


def test_search_wires_temporal_act_id_filter_and_safety_net():
    from regagent.temporal import TemporalGraph

    tg = TemporalGraph.from_yaml()
    mock_client = MagicMock()
    mock_client.query_points.return_value = SimpleNamespace(
        points=[
            models.ScoredPoint(
                id="00000000-0000-0000-0000-000000000001",
                version=1,
                score=0.95,
                payload={
                    "chunk_id": "old-2013",
                    "act_id": "REG_RBI_94cf010713fl",
                    "section_path": "Section 2",
                    "body": "Old 2013 rule",
                },
            ),
            models.ScoredPoint(
                id="00000000-0000-0000-0000-000000000002",
                version=1,
                score=0.90,
                payload={
                    "chunk_id": "mc-2015",
                    "act_id": "REG_RBI_42am69d4f812cc124178937dfd5cfd37fe7e",
                    "section_path": "Section 2",
                    "body": "2015 5-year rule",
                },
            ),
        ]
    )

    hits = search(
        "Under July 2015 Master Circular retention",
        mode="hybrid",
        k=5,
        client=mock_client,
        precomputed_query_vectors={"Under July 2015 Master Circular retention": [0.1] * 3072},
        temporal_graph=tg,
        as_of="2015-08-01",
        entity="commercial_banks",
    )
    # Safety net drops superseded 2013 hit while pre-filter passed 9848 + DPDP to Qdrant.
    assert [h["chunk_id"] for h in hits] == ["mc-2015"]
    prefetch_filter = mock_client.query_points.call_args.kwargs["prefetch"][0].filter
    act_cond = next(c for c in prefetch_filter.must if c.key == "act_id")
    assert isinstance(act_cond.match, models.MatchAny)
    assert "REG_RBI_42am69d4f812cc124178937dfd5cfd37fe7e" in act_cond.match.any
    assert "REG_RBI_94cf010713fl" not in act_cond.match.any


def test_search_temporal_pre_filter_includes_consolidated_by_default():
    from regagent.temporal import TemporalGraph

    tg = TemporalGraph.from_yaml()
    mock_client = MagicMock()
    mock_client.query_points.return_value = SimpleNamespace(points=[])

    search(
        "UBD.BPD (PCB) Cir. No.15 Aadhaar e-KYC",
        mode="hybrid",
        k=5,
        client=mock_client,
        precomputed_query_vectors={"UBD.BPD (PCB) Cir. No.15 Aadhaar e-KYC": [0.1] * 3072},
        temporal_graph=tg,
        as_of="2015-04-01",
        entity="urban_cooperative_banks",
    )
    prefetch_filter = mock_client.query_points.call_args.kwargs["prefetch"][0].filter
    act_cond = next(c for c in prefetch_filter.must if c.key == "act_id")
    assert "REG_RBI_up50060314ra" in act_cond.match.any

    search(
        "UBD.BPD (PCB) Cir. No.15 Aadhaar e-KYC",
        mode="hybrid",
        k=5,
        client=mock_client,
        precomputed_query_vectors={"UBD.BPD (PCB) Cir. No.15 Aadhaar e-KYC": [0.1] * 3072},
        temporal_graph=tg,
        as_of="2015-04-01",
        entity="urban_cooperative_banks",
        include_consolidated=False,
    )
    strict_filter = mock_client.query_points.call_args.kwargs["prefetch"][0].filter
    strict_cond = next(c for c in strict_filter.must if c.key == "act_id")
    strict_ids = strict_cond.match.any if hasattr(strict_cond.match, "any") else [strict_cond.match.value]
    assert "REG_RBI_up50060314ra" not in strict_ids


def test_is_retryable_gemini_error_skips_client_4xx():
    from google.genai import errors as genai_errors

    from regagent.ingest.embed import _is_retryable_gemini_error

    assert _is_retryable_gemini_error(ValueError("bad key")) is False
    assert _is_retryable_gemini_error(genai_errors.ClientError(400, {"message": "bad"})) is False
    assert _is_retryable_gemini_error(genai_errors.ClientError(401, {"message": "unauth"})) is False
    assert _is_retryable_gemini_error(genai_errors.ClientError(429, {"message": "quota"})) is True
    assert _is_retryable_gemini_error(genai_errors.ServerError(503, {"message": "unavailable"})) is True
    assert _is_retryable_gemini_error(TimeoutError("timed out")) is True
