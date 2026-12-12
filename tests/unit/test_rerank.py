from __future__ import annotations

from typing import Any

from regagent.retrieval.rerank import format_rerank_text, rerank_hits


class _FakeBackend:
    """Deterministic fake cross-encoder that scores hits by keyword match."""

    def score_passages(self, query: str, passages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        q_words = set(query.lower().split())
        scored = []
        for p in passages:
            text_words = set(p["text"].lower().split())
            overlap = float(len(q_words & text_words))
            scored.append({"id": p["id"], "text": p["text"], "score": overlap})
        scored.sort(key=lambda item: item["score"], reverse=True)
        return scored


def test_format_rerank_text_puts_title_and_ctx_before_body():
    hit = {
        "title": "Master Circular 2015",
        "ctx_line": "Section 73 | Repeal and saving",
        "body": "Existing instructions stand repealed.",
    }
    formatted = format_rerank_text(hit)
    assert formatted.startswith("Master Circular 2015 — Section 73 | Repeal and saving")
    assert formatted.endswith("Existing instructions stand repealed.")


def test_rerank_hits_reorders_and_preserves_payload_fields():
    hits = [
        {
            "chunk_id": "c1",
            "act_id": "REG_A",
            "section_path": "Section 40",
            "title": "NBFC Directions 2025",
            "ctx_line": "Topic rule",
            "body": "General customer identification process.",
            "source_url": "https://rbi.org.in/a",
            "min_role": "analyst",
            "score": 0.91,
        },
        {
            "chunk_id": "c2",
            "act_id": "REG_B",
            "section_path": "Section 73",
            "title": "NBFC Directions 2025",
            "ctx_line": "Repeal and saving",
            "body": "Master Circular 2015 instructions stand repealed.",
            "source_url": "https://rbi.org.in/b",
            "min_role": "analyst",
            "score": 0.72,
        },
    ]

    reranked = rerank_hits(
        "Is Master Circular 2015 repealed",
        hits,
        top_k=1,
        backend=_FakeBackend(),
    )
    assert len(reranked) == 1
    top = reranked[0]
    assert top["chunk_id"] == "c2"
    assert top["source_url"] == "https://rbi.org.in/b"
    assert top["min_role"] == "analyst"
    assert top["retrieval_score"] == 0.72
    assert top["rerank_score"] == 3.0
    assert top["score"] == 3.0
    # Original list items must not be mutated in place.
    assert hits[1]["score"] == 0.72


def test_rerank_hits_handles_empty_and_single_hit():
    assert rerank_hits("any query", [], top_k=5, backend=_FakeBackend()) == []
    assert rerank_hits("any query", [{"chunk_id": "only", "score": 0.5}], top_k=0) == []

    single = rerank_hits(
        "any query",
        [{"chunk_id": "only", "body": "text", "score": 0.5}],
        top_k=5,
        backend=_FakeBackend(),
    )
    assert len(single) == 1
    assert single[0]["chunk_id"] == "only"
    assert single[0]["retrieval_score"] == 0.5
