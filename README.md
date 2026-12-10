# DPDP-Aware RBI KYC & Data Privacy Regulatory Agent

> **Core question:** *"Which RBI KYC instruction applies to my entity type, and which edition was in force on date `D`?"*  
> Returns verified source citations, enforces entity-type and point-in-time boundaries, and explicitly flags or refuses when the corpus cannot answer.

[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](pyproject.toml)
[![Vector DB: Qdrant v1.17.1](https://img.shields.io/badge/Qdrant-v1.17.1-dc244c.svg)](docker-compose.yml)
[![Tests: 32 passing](https://img.shields.io/badge/pytest-32%20passed-brightgreen.svg)](tests/unit)
[![Lint: ruff](https://img.shields.io/badge/ruff-clean-46a2f1.svg)](pyproject.toml)

---

## Snapshot Status & Current Benchmark (Day 4 Baseline)

This repository is being built incrementally over an 18-day engineering schedule. **Days 1–4 are complete and verified**: corpus auditing, DPDP Rules 2025 PDF extraction, deterministic chunking (`3,979` chunks), hybrid Qdrant indexing (`bm25` + `dense_qwen3` 1024d + cached `gemini-embedding-001` 3072d), `48`-edge KYC supersession graph, failure log, and the initial `32`-query golden validation suite.

Measured on live Qdrant (`regagent_kyc_v1_ctx_body`, `mode="bm25"`, `k=10`) across the `31` answerable queries in the Day 4 golden set (`1` additional query expects `clarify`):

| Retrieval Baseline (Day 4, BM25-only) | Rank-1 Hit | Recall@5 | Recall@10 | Cross-Entity Leakage (Top-1, `n=24`) |
|---|---:|---:|---:|---:|
| **Unfiltered BM25** (`filters=None`) | 58.1% (`18/31`) | 67.7% | 71.0% | **29.2% (`7/24`)** |
| **Entity + Non-Withdrawn Filtered BM25** | **83.9% (`26/31`)** | **90.3%** | **90.3%** | **0.0% (`0/24`)** |

**Key diagnostic takeaway:** Unfiltered lexical search leaks across entity lines **29.2%** of the time (for example, returning withdrawn 2010–2014 Rural/NBFC circulars for Scheduled Commercial Bank or UCB queries). Payload filtering eliminates top-1 entity leakage (`0/24`) while surfacing 5 lexical misses (`dl_06`, `dl_07`, `dl_10`, `id_05`, `id_06`) that dense + hybrid RRF ablations will target in Days 6–7.

- Full incident & diagnostic log: **[docs/failure_modes.md](docs/failure_modes.md)** (`FM-01` through `FM-13`)
- Raw dataset forensics & RBI cover-letter audit: **[NOTES.md](NOTES.md)**

---

## System Architecture

```mermaid
flowchart TD
    Q["User Query + Entity + As-Of Date"] --> PII["PII Guard - Presidio India (Planned Wk2)"]
    PII --> RT["Router & Entity Extractor (Planned Wk2)"]
    RT --> MCP["MCP Tool Server + Role Filter (Planned Wk2)"]
    MCP --> QD["Qdrant v1.17.1 Hybrid Store (Built)"]
    QD -->|"Dense + BM25 RRF Prefetch"| TC["Temporal Graph Check: series.yaml (Graph Built / Engine Wk2)"]
    TC -->|"In-Force / Superseded / 2016-2025 Gap"| GEN["Structured Generator + Quote Verifier (Planned Wk2)"]
    GEN --> OUT["Verdict: answer | clarify | flag_conflict | refuse"]
```

### Why Hybrid RAG + Supersession Graph Instead of Long-Context Prompting

1. **Multi-million-token noisy corpus:** Even after slicing to RBI KYC + DPDP (`3,979` chunks from `100,878` deduplicated RBI chunks), **39.23%** of 2025 Direction chunks share identical clause text across distinct entity types (`45.67%` normalized), causing naive context stuffing to confuse NBFC, UCB, ARC, and Commercial Bank rules.
2. **Untrusted upstream status labels:** Every instrument in the source dataset (`vaquill/open-india-law` `v2026.08`) is labeled `in_force`, including all **21** pre-2016 KYC Master Circulars officially marked withdrawn on RBI's website. Correct point-in-time answers require an explicit supersession graph (`knowledge/series.yaml`) rather than raw text lookup.
3. **Verifiable quotes & corpus-gap refusal:** Regulatory Q&A requires deterministic substring verification against retrieved chunks and explicit refusal when the corpus lacks a period (such as the missing 2016–2025 KYC Master Direction chain).
4. **Access control & privacy boundaries:** Pre-retrieval Qdrant payload filters enforce entity isolation and planned role-based document boundaries (`analyst` vs `compliance_officer`), while DPDP-aware PII redaction sits ahead of any external embedding or LLM call.

---

## Corpus & Domain Assumptions

| Component | Source & Count | Notes |
|---|---|---|
| **RBI KYC Instruments** | `51` instruments (`3,866` chunks) | `21` Master Circulars (`1,604`), `18` interim circulars (`70`), `10` base 2025 Directions (`2,182`), `2` Amendment Directions (`10`) |
| **DPDP Act, 2023** | `IND_central_22037` (`74` chunks) | Extracted from `in_central_legislation.parquet` |
| **DPDP Rules, 2025** | `IN_MEITY_DPDP_RULES_2025` (`39` chunks) | Extracted & cleaned from official MeitY Gazette PDF `G.S.R. 846(E)` (`2025-11-13`) via `pypdf` |
| **Total Canonical Slice** | **`3,979` chunks** (`max_len = 2,995` chars) | Paragraph-split (`max_chars=3000`), deterministic UUID5 chunk IDs |
| **Supersession Graph** | `knowledge/series.yaml` (`48` edges) | `11/17` consecutive MC edges page-verified on RBI URLs; `6/17` NBFC edges tagged `series_convention` |

**Explicit assumptions (non-negotiable for faithful interpretation):**
- **Snapshot cutoff:** Answers reflect snapshot `v2026.08` (`2026-08-26T19:17:34Z`), which is also the default `as_of` date, not live law updates after that date.
- **2016–2025 temporal blind spot:** The 2016 KYC Master Direction (`DBR.AML.BC.No.81/14.01.001/2015-16`) and its 2016–2025 amendments are absent from `vaquill/open-india-law`. Queries targeting `[2016-02-25, 2025-11-27]` must be flagged rather than answered from 2015 Master Circulars.
- **Omitted Chapter I applicability:** Upstream parsing omitted Chapter I Applicability across all 10 base 2025 Directions; `entity_applicability` golden queries therefore evaluate at the document (`act_id`) level via `gold_acts`.
- **DPDP-aware scope (non-advisory):** The system provides citation-grounded regulatory lookup and **DPDP-aware** PII redaction; it does not issue legal certification.

---

## Repository Layout

```text
configs/
  slice.yaml                  # Canonical entity taxonomy, 51 RBI acts, DPDP IDs, Qdrant & embedding settings
docs/
  failure_modes.md            # Dated engineering log of observed data, infra, and retrieval failures (FM-01..FM-13)
eval/
  golden/
    golden_v1.jsonl           # Day 4 golden queries (32 labeled; scaling to 64 on Day 5)
    golden_refs.json          # Lightweight CI-safe metadata & hashes for referenced golden chunks
knowledge/
  series.yaml                 # 51-instrument, 48-edge KYC temporal & withdrawal graph
notebooks/
  01_inspect_rbi.ipynb        # Corpus forensics (dataset health, dedupe, cover letters)
  02_editions_and_series.ipynb# Master Circular series & RBI page verification
  03_qwen3_embeddings_colab.ipynb # Colab T4 generation of 1024d Qwen3-Embedding-0.6B vectors
scripts/
  build_golden_refs.py        # Builds CI-safe eval/golden/golden_refs.json from chunks.parquet
src/regagent/
  config.py                   # Pydantic Settings + slice.yaml loader
  schemas.py                  # Chunk, GoldenQuery, Verdict, Role models + deterministic UUID5 IDs
  ingest/
    load_vaquill.py           # Hugging Face snapshot loader (data/ stays gitignored)
    clean.py                  # Header/ctx_line splitting, parser-noise cleanup, URL-twin dedupe
    dpdp_rules.py             # Gazette PDF chrome stripping & DPDP Rules 2025 parser
    slice.py                  # Canonical KYC + DPDP slicer & edition-date resolver
    chunk.py                  # Paragraph-boundary splitter + parquet builder
    embed.py                  # Hash-cached Gemini embedder + token-cap guard + tenacity backoff
    index.py                  # Idempotent Qdrant batch upserter (dense_gemini, dense_qwen3, bm25)
  retrieval/
    store.py                  # Qdrant collection & payload index setup
    hybrid.py                 # Dense, BM25, and RRF hybrid search + entity/temporal/RBAC filter builder
tests/unit/                   # 32 unit tests (cleaning, DPDP PDF, series graph, chunking, retrieval, golden)
```

---

## Local Setup & Commands

### 1. Environment & Vector Store

```bash
# Install pinned Python 3.12 dependencies
uv sync

# Start local Qdrant v1.17.1
docker compose up -d
```

Configure `.env` (never committed) if running live Gemini embeddings (`GOOGLE_API_KEY` or `REGAGENT_GEMINI_API_KEY`).

### 2. Ingest & Index

```bash
# Build canonical chunks (data/interim/chunks.parquet)
python -m regagent.ingest.chunk

# Index with BM25 + precomputed Qwen3 1024d cache (no Gemini API quota needed)
python -m regagent.ingest.index --bm25-only --qwen3-cache data/interim/emb_qwen3-embedding-0.6b_1024.parquet
```

### 3. Verify Tests & Lint

```bash
pytest
ruff check src tests scripts/build_golden_refs.py
```

---

## Roadmap & Milestones

| Phase | Scope | Status |
|---|---|---|
| **Day 1** | Corpus forensics (`NOTES.md`), RBI withdrawn checks, `knowledge/series.yaml` (51 acts, 48 edges) | Done |
| **Day 2** | `configs/slice.yaml`, DPDP Rules 2025 PDF ingestion, paragraph-preserving chunking (`3,979` chunks) | Done |
| **Day 3** | Qdrant v1.17.1 collections (`bm25`, `dense_qwen3`, `dense_gemini`), hash-cached embedder, hybrid RRF search | Done |
| **Day 4** | Golden set Part 1 (`32` queries), `golden_refs.json`, `answer_facts` & `rapidfuzz` tests, BM25 baseline + `failure_modes.md` | Done |
| **Days 5–7** | Golden set Part 2 (`64` queries + `heldout_ids.txt`), finish Gemini embeddings, full retrieval ablation with bootstrap CIs | Next |
| **Days 8–12** | Deterministic temporal engine, Presidio India PII guard, FastMCP RBAC server, LangGraph agent + HITL + FastAPI/Neon | Planned |
| **Days 13–18** | Cross-provider DeepEval judge, failure calibration, GitHub Actions CI, Langfuse tracing, cloud deploy & `v1.0` freeze | Planned |
