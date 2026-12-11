# DPDP-Aware RBI KYC & Data Privacy Regulatory Agent

> **Core question:** *"Which RBI KYC instruction applies to my entity type, and which edition was in force on date `D`?"*  
> Returns verified source citations, enforces entity-type and point-in-time boundaries, and explicitly flags or refuses when the corpus cannot answer.

[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](pyproject.toml)
[![Vector DB: Qdrant v1.17.1](https://img.shields.io/badge/Qdrant-v1.17.1-dc244c.svg)](docker-compose.yml)
[![Tests: 41 passing](https://img.shields.io/badge/pytest-41%20passed-brightgreen.svg)](tests/unit)
[![Lint: ruff](https://img.shields.io/badge/ruff-clean-46a2f1.svg)](pyproject.toml)

---

## Snapshot Status & Retrieval Benchmark (Day 6 Ablation)

**Days 1–6 are complete and verified**: corpus auditing, DPDP Rules 2025 PDF extraction, intra-instrument deduplication and deterministic chunking (`3,574` chunks), full Qdrant indexing (`dense` Gemini 3072d + `dense_qwen3` 1024d + `bm25`), `48`-edge KYC supersession graph, DPDP commencement graph (`knowledge/commencement.yaml`), locked `73`-query golden set (`52 dev`, `21 heldout`), and the first retrieval ablation on the `39` retrieval-eligible `dev` queries (`seed = 42`, `2,000` bootstrap samples; `21` held-out queries remain untouched until Day 18):

| Variant (`dev`, `n=39`) | Recall@5 (95% CI) | Recall@10 | MRR | nDCG@10 (95% CI) | Entity Leak (`n=34`) |
|---|---:|---:|---:|---:|---:|
| `B_bm25_body` *(body only, unfiltered)* | 52.6% (37.2%–66.7%) | 60.3% | 0.439 | 0.469 (0.331–0.596) | 9/34 (26.5%) |
| `B_bm25_ctx` *(ctx_body, unfiltered)* | 55.1% (39.7%–69.2%) | 60.3% | 0.451 | 0.472 (0.337–0.598) | 9/34 (26.5%) |
| `B_bm25_body_filtered` *(entity+date filtered)* | 83.3% (71.8%–93.6%) | 88.5% | 0.681 | 0.716 (0.605–0.821) | **0/34 (0.0%)** |
| `B_bm25_ctx_filtered` *(entity+date filtered)* | 80.8% (67.9%–91.0%) | 89.7% | 0.685 | 0.720 (0.606–0.824) | **0/34 (0.0%)** |
| `A_dense_gemini` *(3072d ctx_body, unfiltered)* | 62.8% (47.4%–75.6%) | 80.8% | 0.537 | 0.591 (0.476–0.701) | 14/34 (41.2%) |
| `A_dense_gemini_filtered` *(3072d + filters)* | **91.0% (82.1%–97.4%)** | **96.2%** | **0.834** | **0.850 (0.768–0.922)** | **0/34 (0.0%)** |
| `D_hybrid_gemini` *(RRF ctx_body, unfiltered)* | 69.2% (55.1%–82.1%) | 73.1% | 0.551 | 0.590 (0.460–0.708) | 11/34 (32.4%) |
| `D_hybrid_gemini_filtered` *(RRF + filters)* | **91.0% (82.1%–98.7%)** | **96.2%** | 0.810 | 0.840 (0.751–0.912) | **0/34 (0.0%)** |

**Key statistical takeaways (paired bootstrap vs. `B_bm25_ctx_filtered`):**
- **Entity + temporal filtering is essential:** Without filters, dense retrieval leaks across entities **41.2%** (`14/34`) of the time because 39.23% of 2025 clauses repeat across entity types; adding metadata filters eliminates leakage (`0/34`) and yields a statistically significant **+25.6%** Recall@5 gain (`95% CI: +12.8% to +39.7%`).
- **Gemini Dense & Hybrid RRF beat filtered BM25 on ranking:** Both `A_dense_gemini_filtered` (**+0.130** nDCG@10, `95% CI: +0.043 to +0.231`) and `D_hybrid_gemini_filtered` (**+0.121** nDCG@10, `95% CI: +0.057 to +0.196`) significantly outperform filtered BM25, hitting **100%** Recall@5 on `direct_lookup`, `exact_identifier`, and `entity_applicability`.
- **Where Hybrid shines vs. statistical noise:** Overall `91.0%` vs `91.0%` between `A_dense_gemini_filtered` and `D_hybrid_gemini_filtered` is statistical noise at `n=39`, though Hybrid RRF jumps from **62.5% -> 87.5%** Recall@5 on `kyc_dpdp_multihop` while Dense leads on `stale_status` (**75.0% -> 50.0%**).

- Full Day 6 report & per-type breakdown: **[eval/results/ablation_day6.md](eval/results/ablation_day6.md)**
- Incident & diagnostic log: **[docs/failure_modes.md](docs/failure_modes.md)** (`FM-01` through `FM-19`)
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
    GEN --> OUT["Verdict: answer | clarify | refuse + Flags"]
```

### Why Hybrid RAG + Supersession Graph Instead of Long-Context Prompting

1. **Multi-million-token noisy corpus:** Even after slicing to RBI KYC + DPDP (`3,574` deduplicated chunks from `100,878` deduplicated RBI chunks), **39.23%** of 2025 Direction chunks share identical clause text across distinct entity types (`45.67%` normalized), causing naive context stuffing to confuse NBFC, UCB, ARC, and Commercial Bank rules.
2. **Untrusted upstream status labels:** Every instrument in the source dataset (`vaquill/open-india-law` `v2026.08`) is labeled `in_force`, including all **21** pre-2016 KYC Master Circulars officially marked withdrawn on RBI's website. Correct point-in-time answers require an explicit supersession graph (`knowledge/series.yaml`) rather than raw text lookup.
3. **Verifiable quotes & corpus-gap refusal:** Regulatory Q&A requires deterministic substring verification against retrieved chunks and explicit refusal when the corpus lacks a period (such as the missing 2016–2025 KYC Master Direction chain).
4. **Access control & privacy boundaries:** Pre-retrieval Qdrant payload filters enforce entity isolation and planned role-based document boundaries (`analyst` vs `compliance_officer`), while DPDP-aware PII redaction sits ahead of any external embedding or LLM call.

---

## Corpus & Domain Assumptions

| Component | Source & Count | Notes |
|---|---|---|
| **RBI KYC Instruments** | `51` instruments (`3,461` deduped chunks) | `21` Master Circulars (`1,413`), `18` interim circulars (`68`), `10` base 2025 Directions (`1,972`), `2` Amendment Directions (`8`) |
| **DPDP Act, 2023** | `IND_central_22037` (`74` chunks) | Extracted from `in_central_legislation.parquet` |
| **DPDP Rules, 2025** | `IN_MEITY_DPDP_RULES_2025` (`39` chunks) | Extracted & cleaned from official MeitY Gazette PDF `G.S.R. 846(E)` (`2025-11-13`) via `pypdf` |
| **Total Canonical Slice** | **`3,574` chunks** (`max_len = 2,995` chars) | Paragraph-split (`max_chars=3000`), intra-act deduped (`-405` clones), deterministic UUID5 IDs |
| **Supersession & Commencement** | `series.yaml` (`48` edges) + `commencement.yaml` | `11/17` consecutive MC edges page-verified; DPDP 18-month tranche effective `2027-05-13` |

**Explicit assumptions (non-negotiable for faithful interpretation):**
- **Snapshot cutoff:** Answers reflect snapshot `v2026.08` (`2026-08-26T19:17:34Z`), which is also the default `as_of` date, not live law updates after that date.
- **DPDP staggered commencement:** Under `G.S.R. 843(E)` and `G.S.R. 846(E)` (`2025-11-13`), core DPDP obligations (notice, security safeguards, 72h breach reporting, Data Principal rights) take effect after 18 months (`2027-05-13`), so `2026-08-26` queries must flag `not_yet_effective`.
- **2016–2025 temporal blind spot:** The 2016 KYC Master Direction (`DBR.AML.BC.No.81/14.01.001/2015-16`) and its 2016–2025 amendments are absent from `vaquill/open-india-law`. Queries targeting `[2016-02-25, 2025-11-27]` must be flagged rather than answered from 2015 Master Circulars.
- **Omitted Chapter I applicability:** Upstream parsing omitted Chapter I Applicability across all 10 base 2025 Directions; `entity_applicability` golden queries therefore evaluate at the document (`act_id`) level via `gold_acts`.
- **DPDP-aware scope (non-advisory):** The system provides citation-grounded regulatory lookup and **DPDP-aware** PII redaction; it does not issue legal certification.

---

## Repository Layout

```text
configs/
  slice.yaml                  # Canonical entity taxonomy, 51 RBI acts, DPDP IDs, Qdrant & embedding settings
  retrieval.yaml              # Day 6-7 retrieval ablation matrix, seeds & cache paths
docs/
  failure_modes.md            # Dated engineering log of observed data, infra, and retrieval failures (FM-01..FM-19)
eval/
  golden/
    golden_v1.jsonl           # Locked 73-query golden benchmark (52 dev, 21 heldout)
    golden_refs.json          # Lightweight CI-safe metadata & hashes for 83 referenced golden chunks
    dev_ids.txt               # 52 dev query IDs
    heldout_ids.txt           # 21 stratified leak-free held-out IDs (untouched until Day 18)
  retrieval/
    metrics.py                # Recall@k, MRR, nDCG@10, entity leakage & paired bootstrap CIs
    ablation.py               # Reproducible dev-set ablation runner
  results/                    # Saved JSON & Markdown ablation outputs (git-SHA & seed stamped)
knowledge/
  series.yaml                 # 51-instrument, 48-edge KYC temporal & withdrawal graph
  commencement.yaml           # DPDP Act 2023 & Rules 2025 staggered commencement schedule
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
tests/unit/                   # 41 unit tests (cleaning, DPDP PDF, series graph, chunking, retrieval, metrics, golden)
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
ruff check src eval tests scripts/build_golden_refs.py
```

---

## Roadmap & Milestones

| Phase | Scope | Status |
|---|---|---|
| **Day 1** | Corpus forensics (`NOTES.md`), RBI withdrawn checks, `knowledge/series.yaml` (51 acts, 48 edges) | Done |
| **Day 2** | `configs/slice.yaml`, DPDP Rules 2025 PDF ingestion, paragraph-preserving chunking (`3,979` chunks) | Done |
| **Day 3** | Qdrant v1.17.1 collections (`bm25`, `dense_qwen3`, `dense_gemini`), hash-cached embedder, hybrid RRF search | Done |
| **Day 4** | Golden set Part 1 (`32` queries), `golden_refs.json`, `answer_facts` & `rapidfuzz` tests, BM25 baseline + `failure_modes.md` | Done |
| **Days 5–6** | Locked `73`-query golden benchmark (`52 dev`, `21 heldout`), `commencement.yaml`, `3,574` deduped chunks, `metrics.py` & first dev ablation | Done |
| **Day 7** | Contextual prefixes (Batch API) and cross-encoder reranker over top-20 | Next |
| **Days 8–12** | Deterministic temporal engine, Presidio India PII guard, FastMCP RBAC server, LangGraph agent + HITL + FastAPI/Neon | Planned |
| **Days 13–18** | Cross-provider DeepEval judge, failure calibration, GitHub Actions CI, Langfuse tracing, cloud deploy & `v1.0` freeze | Planned |
