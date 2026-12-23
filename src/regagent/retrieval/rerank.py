"""Lightweight ONNX cross-encoder reranking over top-k Qdrant retrieval candidates."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

DEFAULT_RERANK_MODEL = "ms-marco-MiniLM-L-12-v2"


class RerankBackend(Protocol):
    """Minimal cross-encoder interface for real FlashRank or test doubles."""

    def score_passages(self, query: str, passages: list[dict[str, Any]]) -> list[dict[str, Any]]: ...


class FlashRankBackend:
    """Wrapper around `flashrank.Ranker` using ONNX MiniLM cross-encoders."""

    def __init__(
        self,
        model_name: str = DEFAULT_RERANK_MODEL,
        *,
        cache_dir: str | Path | None = None,
        max_length: int = 512,
    ) -> None:
        try:
            from flashrank import Ranker
        except ImportError as exc:
            raise ImportError(
                "Optional dependency 'flashrank' is not installed (MiniLM reranker is disabled per FM-20)."
            ) from exc

        resolved_cache = Path(cache_dir) if cache_dir is not None else Path.home() / ".cache" / "flashrank"
        resolved_cache.mkdir(parents=True, exist_ok=True)
        self.model_name = model_name
        self._ranker = Ranker(
            model_name=model_name,
            cache_dir=str(resolved_cache),
            max_length=max_length,
            log_level="WARNING",
        )

    def score_passages(self, query: str, passages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from flashrank import RerankRequest

        req = RerankRequest(query=query, passages=passages)
        return self._ranker.rerank(req)


@lru_cache(maxsize=4)
def get_reranker(
    model_name: str = DEFAULT_RERANK_MODEL,
    cache_dir: str | None = None,
) -> FlashRankBackend:
    """Return a cached FlashRank ONNX backend instance."""
    return FlashRankBackend(model_name=model_name, cache_dir=cache_dir)


def format_rerank_text(hit: dict[str, Any]) -> str:
    """Build passage text with title + ctx_line first so 512-token truncation keeps identity."""
    title = str(hit.get("title") or "").strip()
    ctx_line = str(hit.get("ctx_line") or "").strip()
    body = str(hit.get("body") or "").strip()
    header_parts = [p for p in (title, ctx_line) if p]
    if header_parts and body:
        return f"{' — '.join(header_parts)}\n\n{body}"
    return body or " — ".join(header_parts)


def rerank_hits(
    query: str,
    hits: list[dict[str, Any]],
    *,
    top_k: int = 10,
    backend: RerankBackend | None = None,
    model_name: str = DEFAULT_RERANK_MODEL,
) -> list[dict[str, Any]]:
    """Rerank retrieved Qdrant hits with a cross-encoder and return top `top_k` copies."""
    if not hits or top_k <= 0:
        return []
    if len(hits) == 1:
        item = dict(hits[0])
        item.setdefault("retrieval_score", float(item.get("score", 0.0)))
        return [item]

    engine = backend or get_reranker(model_name=model_name)
    passages = [
        {"id": idx, "text": format_rerank_text(hit)}
        for idx, hit in enumerate(hits)
    ]
    ranked = engine.score_passages(query, passages)

    out: list[dict[str, Any]] = []
    for entry in ranked[:top_k]:
        orig = dict(hits[int(entry["id"])])
        orig["retrieval_score"] = float(orig.get("score", 0.0))
        ce_score = float(entry["score"])
        orig["rerank_score"] = ce_score
        orig["score"] = ce_score
        out.append(orig)
    return out
