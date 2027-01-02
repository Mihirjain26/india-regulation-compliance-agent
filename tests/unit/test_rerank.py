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


def test_gemini_listwise_reranker_reorders_preserves_rbac_and_metadata():
    import json
    import time
    from types import SimpleNamespace

    from regagent.retrieval.rerank import (
        GeminiListwiseReranker,
        NoOpReranker,
        build_listwise_rerank_prompt,
        merge_ranked_indices,
    )

    hits = [
        {
            "chunk_id": "c0",
            "act_id": "ACT_OLD",
            "section_path": "Section 1",
            "title": "Old Circular",
            "entity_type": ["commercial_banks"],
            "legal_status": "superseded",
            "effective_from": "2015-07-01",
            "effective_to": "2025-11-27",
            "is_repeal_or_saving": False,
            "min_role": "analyst",
            "body": "Legacy text.",
            "score": 0.80,
        },
        {
            "chunk_id": "c1",
            "act_id": "REG_RBI_169md",
            "section_path": "Section 80",
            "title": "Commercial Banks KYC Directions, 2025",
            "entity_type": ["commercial_banks"],
            "legal_status": "in_force",
            "effective_from": "2025-11-28",
            "effective_to": None,
            "is_repeal_or_saving": True,
            "min_role": "analyst",
            "body": "Earlier KYC instructions stand repealed.",
            "score": 0.65,
        },
    ]

    # Prompt includes explicit applicability metadata & repeal instruction.
    prompt = build_listwise_rerank_prompt("Which 2025 Direction repeals legacy rules?", hits)
    assert "repeal=True" in prompt
    assert "status=in_force" in prompt
    assert "eff=2015-07-01..2025-11-27" in prompt

    # NoOp passthrough
    noop = NoOpReranker().rerank("q", hits, top_k=2)
    assert [h["chunk_id"] for h in noop.hits] == ["c0", "c1"]
    assert noop.failed_open is False

    # merge_ranked_indices ignores booleans, duplicates, out-of-range, and appends omitted tail.
    merged = merge_ranked_indices([True, 99, 1, 1, -2], hits, top_k=2)
    assert [h["chunk_id"] for h in merged] == ["c1", "c0"]
    assert merged[0]["retrieval_rank"] == 2
    assert merged[0]["rerank_rank"] == 1
    assert hits[1]["score"] == 0.65  # not mutated

    class _FakeGenClient:
        def __init__(self, reply: str | Exception, sleep_s: float = 0.0) -> None:
            self._reply = reply
            self._sleep_s = sleep_s
            self.models = self

        def generate_content(self, **_kwargs: Any) -> Any:
            if self._sleep_s:
                time.sleep(self._sleep_s)
            if isinstance(self._reply, Exception):
                raise self._reply
            return SimpleNamespace(
                text=self._reply,
                usage_metadata=SimpleNamespace(
                    prompt_token_count=400,
                    candidates_token_count=20,
                    thoughts_token_count=0,
                    total_token_count=420,
                ),
            )

    ok_reranker = GeminiListwiseReranker(
        api_key="",
        client=_FakeGenClient(json.dumps({"ranked_indices": [1, 0], "reason_short": "2025 repeal"})),
        timeout_seconds=1.5,
    )
    res_ok = ok_reranker.rerank("Which 2025 Direction applies?", hits, top_k=2)
    assert res_ok.failed_open is False
    assert [h["chunk_id"] for h in res_ok.hits] == ["c1", "c0"]
    assert res_ok.hits[0]["min_role"] == "analyst"
    assert res_ok.usage["total_tokens"] == 420

    # Timeout fails open fast without blocking for slow socket.
    t0 = time.perf_counter()
    slow_reranker = GeminiListwiseReranker(
        api_key="",
        client=_FakeGenClient(json.dumps({"ranked_indices": [1, 0]}), sleep_s=2.0),
        timeout_seconds=0.2,
    )
    res_to = slow_reranker.rerank("q", hits, top_k=2)
    assert res_to.failed_open is True
    assert res_to.fail_reason == "timeout"
    assert [h["chunk_id"] for h in res_to.hits] == ["c0", "c1"]
    assert (time.perf_counter() - t0) < 1.0

    # Malformed JSON & API error fail open cleanly.
    bad_json = GeminiListwiseReranker(api_key="", client=_FakeGenClient("not-json"))
    res_bad = bad_json.rerank("q", hits, top_k=2)
    assert res_bad.failed_open is True
    assert res_bad.fail_reason == "invalid_json"
    assert [h["chunk_id"] for h in res_bad.hits] == ["c0", "c1"]

    err_reranker = GeminiListwiseReranker(api_key="", client=_FakeGenClient(RuntimeError("429")))
    res_err = err_reranker.rerank("q", hits, top_k=2)
    assert res_err.failed_open is True
    assert res_err.fail_reason == "api_error:RuntimeError"
    assert [h["chunk_id"] for h in res_err.hits] == ["c0", "c1"]
