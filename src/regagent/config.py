"""Runtime configuration for regagent. Model IDs and paths live here, never hardcoded."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_prefix="REGAGENT_",
        extra="ignore",
    )

    repo_root: Path = REPO_ROOT
    slice_config_path: Path = REPO_ROOT / "configs" / "slice.yaml"
    series_graph_path: Path = REPO_ROOT / "knowledge" / "series.yaml"
    synthetic_memos_dir: Path = REPO_ROOT / "knowledge" / "synthetic_memos"
    raw_dir: Path = REPO_ROOT / "data" / "raw"
    interim_dir: Path = REPO_ROOT / "data" / "interim"

    snapshot_version: str = "v2026.08"
    default_as_of_date: str = "2026-08-26"
    max_chunk_chars: int = 3000
    max_embed_tokens: int = 1800

    embedding_provider: str = "gemini"
    embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = 3072
    embedding_task_document: str = "RETRIEVAL_DOCUMENT"
    embedding_task_query: str = "RETRIEVAL_QUERY"
    embedding_text_variant: str = "ctx_body"
    embedding_cache_path: Path = (
        REPO_ROOT / "data" / "interim" / "emb_gemini-embedding-001_3072.parquet"
    )
    qwen3_embedding_dimensions: int = 1024

    llm_provider: str = "gemini"
    llm_model: str = "gemini-3.5-flash-lite"
    llm_seed: int | None = 42
    router_mode: Literal["auto", "regex", "llm"] = "regex"
    router_timeout_seconds: float = 3.5
    llm_timeout_seconds: float = 15.0
    llm_total_budget_seconds: float = 25.0
    rerank_mode: Literal["none", "gemini_listwise"] = "none"
    rerank_model: str = "gemini-3.5-flash-lite"
    rerank_timeout_seconds: float = 3.0
    rerank_snippet_chars: int = 350
    rerank_prefetch_k: int = 30
    enable_ap_2025_mapping: bool = False
    # Gemini 3.5 Flash-Lite paid standard tier (ai.google.dev/gemini-api/docs/pricing, verified 2027-01-02):
    # Input $0.30/1M, Output (incl. thinking tokens) $2.50/1M; context cache read $0.03/1M;
    # gemini-embedding-001 $0.15/1M (~$0.000002/query, negligible vs LLM synthesis).
    llm_input_usd_per_1m: float = 0.30
    llm_output_usd_per_1m: float = 2.50
    embed_timeout_seconds: float = 6.0
    embed_max_retries: int = 2
    judge_provider: str = "groq"
    judge_model: str = ""

    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("REGAGENT_QDRANT_API_KEY", "QDRANT_API_KEY"),
    )
    qdrant_timeout_seconds: float = 10.0
    qdrant_collection: str = "regagent_kyc_v1"
    rbac_memos_collection: str = "regagent_rbac_memos"
    retrieval_backend: Literal["qdrant", "pgvector"] = "qdrant"

    postgres_dsn: str = Field(
        default="",
        validation_alias=AliasChoices("REGAGENT_POSTGRES_DSN", "POSTGRES_DSN"),
    )
    postgres_pool_min: int = 1
    postgres_pool_max: int = 10
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    allowed_hosts: str = "127.0.0.1,localhost,::1"
    allowed_origins: str = ""
    trusted_proxy_cidrs: str = ""
    require_live_llm: bool = False
    expose_docs: bool = True
    rate_limit_rpm: int = 60
    enable_demo_token: bool = False
    demo_token_ttl_seconds: int = 900
    demo_daily_token_limit: int = 200

    gemini_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("REGAGENT_GEMINI_API_KEY", "GEMINI_API_KEY"),
    )
    groq_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("REGAGENT_GROQ_API_KEY", "GROQ_API_KEY"),
    )
    pii_audit_hmac_key: str = Field(
        default="",
        validation_alias=AliasChoices("REGAGENT_PII_AUDIT_HMAC_KEY", "PII_AUDIT_HMAC_KEY"),
    )
    mcp_jwt_secret: str = Field(
        default="",
        validation_alias=AliasChoices("REGAGENT_MCP_JWT_SECRET", "MCP_JWT_SECRET"),
    )
    mcp_jwt_issuer: str = "regagent-mcp"
    mcp_jwt_audience: str = "regagent-mcp"
    mcp_jwt_clock_skew_seconds: int = 0
    mcp_tokens_json: str = Field(
        default="",
        validation_alias=AliasChoices("REGAGENT_MCP_TOKENS", "MCP_TOKENS"),
    )


def load_slice_config(path: Path | None = None) -> dict[str, Any]:
    """Load the canonical corpus slice YAML configuration."""
    target = path or Settings().slice_config_path
    return yaml.safe_load(target.read_text(encoding="utf-8"))
