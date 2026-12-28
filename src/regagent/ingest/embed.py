"""Gemini embedding client with token-cap checks, tenacity backoff, and parquet vector caching."""
from __future__ import annotations

import hashlib
import logging
import re
import time
from pathlib import Path
from typing import Any, Protocol

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from tenacity import (
    Retrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

from regagent.config import Settings

logger = logging.getLogger(__name__)

_TOKEN_PATTERN = re.compile(r"[A-Za-z]+|\d|[^\w\s]")


def _collect_http_network_errors() -> tuple[type[BaseException], ...]:
    errs: list[type[BaseException]] = [TimeoutError, ConnectionError]
    for mod_name in ("httpx", "httpx2"):
        try:
            mod = __import__(mod_name)
        except ImportError:
            continue
        for attr in ("TimeoutException", "TransportError"):
            cls = getattr(mod, attr, None)
            if isinstance(cls, type) and issubclass(cls, BaseException):
                errs.append(cls)
    return tuple(errs)


NETWORK_ERRORS: tuple[type[BaseException], ...] = _collect_http_network_errors()


def _is_retryable_gemini_error(exc: BaseException) -> bool:
    """Retry transient Gemini 408/429/5xx and network errors; fail fast on 400/401/403/FS errors."""
    if isinstance(exc, genai_errors.APIError):
        return int(getattr(exc, "code", 0) or 0) in (408, 429, 500, 502, 503, 504)
    return isinstance(exc, NETWORK_ERRORS)


class EmbedClient(Protocol):
    """Minimal protocol for dense embedding calls (real Gemini client or test double)."""

    def embed_batch(
        self,
        texts: list[str],
        *,
        model: str,
        task_type: str,
        dimensions: int | None = None,
    ) -> list[list[float]]: ...


class GeminiEmbedClient:
    """Thin `google-genai` wrapper with `tenacity` exponential backoff for rate limits."""

    def __init__(
        self,
        api_key: str,
        *,
        timeout_seconds: float = 6.0,
        max_retries: int = 2,
    ) -> None:
        if not api_key:
            raise ValueError(
                "Gemini API key is required for live embedding. "
                "Set GEMINI_API_KEY or REGAGENT_GEMINI_API_KEY in .env."
            )
        timeout_ms = max(1000, int(float(timeout_seconds) * 1000))
        self._max_retries = max(1, int(max_retries))
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=timeout_ms,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    def embed_batch(
        self,
        texts: list[str],
        *,
        model: str,
        task_type: str,
        dimensions: int | None = None,
    ) -> list[list[float]]:
        cfg_kwargs: dict[str, Any] = {"task_type": task_type}
        if dimensions is not None and dimensions != 3072:
            cfg_kwargs["output_dimensionality"] = dimensions
        config = types.EmbedContentConfig(**cfg_kwargs)
        for attempt in Retrying(
            retry=retry_if_exception(_is_retryable_gemini_error),
            wait=wait_exponential_jitter(initial=0.5, max=4.0),
            stop=stop_after_attempt(self._max_retries),
            reraise=True,
        ):
            with attempt:
                resp = self._client.models.embed_content(
                    model=model,
                    contents=texts,
                    config=config,
                )
                return [list(emb.values) for emb in resp.embeddings]
        raise RuntimeError("embed_batch exhausted retries unexpectedly.")


def estimate_tokens(text: str) -> int:
    """Offline conservative token estimator (counts words, single digits, and punctuation)."""
    return len(_TOKEN_PATTERN.findall(text))


def text_sha256(text: str) -> str:
    """Return SHA-256 hex digest of the exact embedded string."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def format_chunk_text(
    ctx_line: str | None,
    body: str,
    variant: str = "ctx_body",
    prefix: str | None = None,
) -> str:
    """Format chunk text according to the chosen ablation variant."""
    clean_body = (body or "").strip()
    clean_ctx = (ctx_line or "").strip()
    clean_prefix = (prefix or "").strip()

    if variant == "body":
        return clean_body
    if variant == "ctx_body":
        return f"{clean_ctx}\n\n{clean_body}".strip() if clean_ctx else clean_body
    if variant == "ctx_prefix_body":
        parts = [p for p in (clean_prefix, clean_ctx, clean_body) if p]
        return "\n\n".join(parts)
    raise ValueError(f"Unknown text variant: {variant!r}")


def assert_within_token_cap(texts: list[str], max_tokens: int = 1800) -> int:
    """Fail fast if any text exceeds `max_tokens` (leaving headroom below Gemini's 2,048 cap)."""
    counts = [estimate_tokens(t) for t in texts]
    peak = max(counts, default=0)
    over = [(i, c) for i, c in enumerate(counts) if c > max_tokens]
    if over:
        raise ValueError(
            f"{len(over)} text(s) exceed max_tokens={max_tokens} (max observed={peak}): {over[:5]}"
        )
    return peak


def load_vector_cache(cache_path: Path) -> dict[tuple[str, str], list[float]]:
    """Load cached embeddings keyed by `(chunk_id, text_hash)`."""
    if not cache_path.exists():
        return {}
    import pandas as pd

    df = pd.read_parquet(cache_path)
    return {
        (str(row.chunk_id), str(row.text_hash)): list(row.embedding)
        for row in df.itertuples(index=False)
    }


def save_vector_cache(
    cache: dict[tuple[str, str], list[float]],
    cache_path: Path,
    model: str,
    dimensions: int,
    variant: str,
) -> None:
    """Persist cached vectors to parquet atomically."""
    import pandas as pd

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {
            "chunk_id": cid,
            "text_hash": thash,
            "model": model,
            "dimensions": dimensions,
            "variant": variant,
            "embedding": vec,
        }
        for (cid, thash), vec in cache.items()
    ]
    df = pd.DataFrame(rows)
    tmp_path = cache_path.with_suffix(".tmp.parquet")
    df.to_parquet(tmp_path, index=False)
    tmp_path.replace(cache_path)


def _token_batches(
    items: list[tuple[str, str, str]],
    max_batch_items: int = 32,
    max_batch_tokens: int = 12000,
) -> list[list[tuple[str, str, str]]]:
    """Group `(chunk_id, text_hash, text)` items into TPM-safe batches."""
    batches: list[list[tuple[str, str, str]]] = []
    cur: list[tuple[str, str, str]] = []
    cur_tokens = 0
    for item in items:
        toks = estimate_tokens(item[2])
        if cur and (len(cur) >= max_batch_items or cur_tokens + toks > max_batch_tokens):
            batches.append(cur)
            cur = []
            cur_tokens = 0
        cur.append(item)
        cur_tokens += toks
    if cur:
        batches.append(cur)
    return batches


def embed_documents_cached(
    records: list[dict[str, str]],
    *,
    client: EmbedClient | None = None,
    settings: Settings | None = None,
    variant: str | None = None,
    cache_path: Path | None = None,
    batch_size: int = 32,
    max_batch_tokens: int = 12000,
    checkpoint_every: int = 5,
    rpm_sleep_seconds: float = 25.0,
) -> dict[str, list[float]]:
    """Embed `(chunk_id, text)` records with caching, token-cap check, and TPM pacing."""
    cfg = settings or Settings()
    active_variant = variant or cfg.embedding_text_variant
    active_cache_path = cache_path or cfg.embedding_cache_path
    cache = load_vector_cache(active_cache_path)

    texts = [r["text"] for r in records]
    assert_within_token_cap(texts, max_tokens=cfg.max_embed_tokens)

    pending: list[tuple[str, str, str]] = []
    result: dict[str, list[float]] = {}
    for rec in records:
        cid = rec["chunk_id"]
        text = rec["text"]
        thash = text_sha256(text)
        cached = cache.get((cid, thash))
        if cached is not None:
            result[cid] = cached
        else:
            pending.append((cid, thash, text))

    if not pending:
        return result

    embed_client = client or GeminiEmbedClient(
        cfg.gemini_api_key,
        timeout_seconds=30.0,
        max_retries=6,
    )
    batches = _token_batches(
        pending,
        max_batch_items=batch_size,
        max_batch_tokens=max_batch_tokens,
    )
    logger.info(
        "Embedding %d uncached chunks in %d batches (cached=%d)",
        len(pending),
        len(batches),
        len(result),
    )

    for idx, batch in enumerate(batches, start=1):
        logger.info("Embedding batch %d/%d (%d items)", idx, len(batches), len(batch))
        vecs = embed_client.embed_batch(
            [item[2] for item in batch],
            model=cfg.embedding_model,
            task_type=cfg.embedding_task_document,
            dimensions=cfg.embedding_dimensions,
        )
        for (cid, thash, _), vec in zip(batch, vecs, strict=True):
            cache[(cid, thash)] = vec
            result[cid] = vec

        if idx % checkpoint_every == 0 or idx == len(batches):
            save_vector_cache(
                cache,
                active_cache_path,
                model=cfg.embedding_model,
                dimensions=cfg.embedding_dimensions,
                variant=active_variant,
            )

        if idx < len(batches) and rpm_sleep_seconds > 0:
            time.sleep(rpm_sleep_seconds)

    return result


def embed_query(
    query: str,
    *,
    client: EmbedClient | None = None,
    settings: Settings | None = None,
    precomputed: dict[str, list[float]] | None = None,
) -> list[float]:
    """Embed a single query using `RETRIEVAL_QUERY`, or return a precomputed CI vector."""
    if precomputed is not None and query in precomputed:
        return precomputed[query]
    cfg = settings or Settings()
    embed_client = client or GeminiEmbedClient(
        cfg.gemini_api_key,
        timeout_seconds=cfg.embed_timeout_seconds,
        max_retries=cfg.embed_max_retries,
    )
    return embed_client.embed_batch(
        [query],
        model=cfg.embedding_model,
        task_type=cfg.embedding_task_query,
        dimensions=cfg.embedding_dimensions,
    )[0]
