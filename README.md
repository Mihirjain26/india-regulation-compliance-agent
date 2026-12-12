# DPDP-Aware RBI KYC & Data Privacy Regulatory Retrieval Harness

> **Core question:** *"Which RBI KYC instruction applies to my entity type, and which edition was in force on date `D`?"*  
> **Current status (Day 6 complete, golden set locked):** Corpus ingestion, Qdrant multi-vector indexing, supersession/commencement graphs, and a locked `76`-query retrieval eval harness are **built and verified**. The **LangGraph agent, deterministic temporal checker, Presidio PII guard, and FastMCP RBAC server** are **in progress (Week 2)**.

*(Python 3.12 · Qdrant v1.17.1 · `uv` · Informational research system only — **not legal advice**)*

---

## Snapshot Status & Day 6 Retrieval Ablation

What exists today on `main`:
- **Built & tested:** Raw corpus forensics (`NOTES.md`), DPDP Rules 2025 PDF ingestion, intra-instrument deduplication and deterministic chunking (`3,574` chunks), Qdrant collections (`dense` Gemini `3072d` + `dense_qwen3` `1024d` + `bm25`), `48`-edge KYC supersession graph (`knowledge/series.yaml`), DPDP commencement schedule (`knowledge/commencement.yaml`), locked `76`-query golden set (`54 dev`, `22 heldout`), and retrieval metrics (`eval/retrieval/metrics.py`).
- **Pending before agent build:** Day 7 `Qwen3`/cross-encoder reranker ablation, followed by Week 2 agent, PII, MCP/RBAC, and temporal engine modules.

### Overall Results (`dev` split, `n = 45` retrieval-eligible queries)

Each query equals `~2.2` percentage points at `n = 45`. Filtered runs below use **oracle `entity` and `as_of` filters** from the golden file; therefore **`0.0%` entity leakage on filtered runs holds by construction**, isolating retrieval ranking quality under clean metadata filters. Real-world **extracted-entity leakage** will be measured in Week 2 once the query router exists.

| Variant (`dev`, `n = 45`) | Recall@5 (95% CI) | Recall@10 | MRR | nDCG@10 (95% CI) | Entity Leak (`n = 35`) |
|---|---:|---:|---:|---:|---:|
| `B_bm25_body` *(body only, unfiltered)* | 58.9% (44.4%–72.2%) | 65.6% | 0.483 | 0.517 (0.395–0.639) | 9/35 (25.7%) |
| `B_bm25_ctx` *(ctx_body, unfiltered)* | 61.1% (46.7%–74.4%) | 65.6% | 0.488 | 0.515 (0.397–0.630) | 9/35 (25.7%) |
| `B_bm25_body_filtered` *(oracle entity+date filters)* | 83.3% (72.2%–93.3%) | 90.0% | 0.696 | 0.733 (0.640–0.820) | 0/35 *(oracle filter)* |
| `B_bm25_ctx_filtered` *(oracle entity+date filters)* | 85.6% (75.6%–94.4%) | 91.1% | 0.704 | 0.740 (0.643–0.823) | 0/35 *(oracle filter)* |
| `A_dense_gemini` *(3072d ctx_body, unfiltered)* | 67.8% (54.4%–81.1%) | 81.1% | 0.585 | 0.631 (0.523–0.741) | 14/35 (40.0%) |
| `A_dense_gemini_filtered` *(3072d + oracle filters)* | **92.2%** (84.4%–97.8%) | **96.7%** | **0.845** | **0.862** (0.788–0.926) | 0/35 *(oracle filter)* |
| `D_hybrid_gemini` *(RRF ctx_body, unfiltered)* | 73.3% (60.0%–85.6%) | 76.7% | 0.611 | 0.645 (0.526–0.754) | 10/35 (28.6%) |
| `D_hybrid_gemini_filtered` *(RRF + oracle filters)* | **92.2%** (84.4%–98.9%) | **96.7%** | 0.824 | 0.853 (0.781–0.918) | 0/35 *(oracle filter)* |

### Per-Type Recall@5 Breakdown (`dev`, `n = 45`)

*Caution: per-type counts are small (`n = 1` to `14`), so individual category gaps are directional rather than statistically decisive.*

| Query Type | `n` | `B_bm25_ctx` *(unfiltered)* | `B_bm25_ctx_filtered` | `A_dense_gemini` *(unfiltered)* | `A_dense_gemini_filtered` | `D_hybrid_gemini_filtered` |
|---|---:|---:|---:|---:|---:|---:|
| `direct_lookup` *(incl. 4 `entity_scoped`)* | 14 | 71.4% | 85.7% | 85.7% | **100.0%** | **100.0%** |
| `exact_identifier` | 6 | 83.3% | 83.3% | **100.0%** | **100.0%** | **100.0%** |
| `entity_applicability` | 7 | **100.0%** | **100.0%** | 71.4% | **100.0%** | **100.0%** |
| `as_of_temporal` | 9 | 22.2% | **88.9%** | 44.4% | **88.9%** | **88.9%** |
| `kyc_dpdp_multihop` | 4 | 37.5% | 62.5% | 37.5% | 62.5% | **87.5%** |
| `stale_status` | 4 | 25.0% | **75.0%** | 25.0% | **75.0%** | 50.0% |
| `gap_2016_2025` *(partial answer)* | 1 | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |

**Honest reading of Day 6 (`seed = 42`, `2,000` paired bootstrap iterations):**
1. **Unfiltered dense leaks worse than BM25 (`40.0%` vs. `25.7%`):** Because **39.23%** of 2025 Direction chunks are exact duplicates across 10 entity types (`45.67%` normalized), unfiltered `A_dense_gemini` returned the wrong entity at rank 1 for **14/35** entity queries vs. **9/35** for BM25. Adding oracle entity+date filters boosts BM25 Recall@5 by **+24.4%** (`95% CI: +13.3% to +37.8%`).
2. **Dense and Hybrid tie overall (Hybrid does not beat Dense):** Both `A_dense_gemini_filtered` and `D_hybrid_gemini_filtered` reach **92.2%** Recall@5 and **96.7%** Recall@10, with Dense slightly ahead on MRR (`0.845` vs. `0.824`) and nDCG@10 (`0.862` vs. `0.853`). Both significantly beat `B_bm25_ctx_filtered` on nDCG@10 (`+0.122` CI `[+0.047, +0.207]` and `+0.114` CI `[+0.056, +0.185]`).
3. **Per-type trade-offs:** Filtered Hybrid reaches **87.5%** on `kyc_dpdp_multihop` (`n = 4`) vs. **62.5%** for Dense/BM25 alone, while filtered Dense leads on `stale_status` (**75.0%** vs. **50.0%**, `n = 4`).
4. **What still fails:** `tmp_04` remains at `0%` across all variants, repeal clauses in `stl_02`/`stl_03` rank behind topic rules, and `kd_06` crowds out the DPDP half—direct targets for Day 7 reranking and Day 8 temporal logic.

- Full Day 6 report: **[eval/results/ablation_day6.md](eval/results/ablation_day6.md)** (`eval/results/*.json` store IDs, section paths, and scores only—never corpus text)
- Failure log: **[docs/failure_modes.md](docs/failure_modes.md)** (`FM-01` through `FM-19`)
- Withdrawn circular evidence table: **[knowledge/withdrawn_evidence.md](knowledge/withdrawn_evidence.md)** (`21` Master Circulars checked against RBI's Withdrawn page)
- Dataset audit notes: **[NOTES.md](NOTES.md)**

---

## System Architecture

```mermaid
flowchart TD
    Q["User Query + Entity + As-Of Date"] --> PII["PII Guard: Presidio India (Planned Day 9)"]
    PII --> RT["Router & Entity Extractor (Planned Day 11)"]
    RT --> MCP["FastMCP Server + Server-Side RBAC (Planned Day 10)"]
    MCP --> QD["Qdrant v1.17.1 Store: Gemini + Qwen3 + BM25 (Built Day 3)"]
    QD -->|"Dense + BM25 RRF / Filtered BM25 Fallback"| RR["Cross-Encoder Rerank Top-20 (Next Day 7)"]
    RR --> TC["Temporal Engine: series.yaml + commencement.yaml (Data Built / Engine Day 8)"]
    TC -->|"In-Force / Superseded / Gap / Not Yet Effective"| GEN["Structured Generator + Quote Verifier (Planned Day 11)"]
    GEN --> OUT["Verdict: answer | clarify | refuse + Flags"]
```

### Why Filtered Hybrid RAG + Explicit Graph Instead of Long-Context Prompting

The canonical slice is **`3,574` chunks (`3.50M` body chars / `3.97M` with `ctx_line` ≈ `0.7M–1.0M` tokens)**, sliced from **`100,878` deduplicated RBI chunks**. Technically the slice could fit in a 1M–2M token prompt—we use Qdrant + explicit graphs instead for four engineering reasons:
1. **Cross-entity collision resistance:** Nearly **39.23% (`45.67%` normalized)** of 2025 Direction chunks repeat verbatim across entity types; structured `entity_type` pre-filtering isolates Commercial Banks, NBFCs, UCBs, and ARCs cleanly.
2. **Untrusted upstream status labels:** Every instrument in `vaquill/open-india-law` (`v2026.08`) is tagged `act_status: in_force`, including all **21** pre-2016 KYC Master Circulars listed on RBI's Withdrawn page (documented in [knowledge/withdrawn_evidence.md](knowledge/withdrawn_evidence.md)). Point-in-time validity requires `knowledge/series.yaml` and `knowledge/commencement.yaml`, not raw prompt lookup.
3. **Verifiable citations & corpus-gap refusal:** Clause-level retrieval enables deterministic substring verification against retrieved chunks and explicit refusal over the missing `2016–2025` KYC Master Direction chain.
4. **Access control, updates & quota resilience:** Qdrant payload indexes support `min_role` filtering (`analyst` vs. `compliance_officer`), incremental circular updates without rewriting prompts, and a **filtered BM25 fallback** when Gemini free-tier embedding quotas (`FM-07`) saturate (while `Qwen3-0.6B` vectors stay Colab/cache-only and off the 1 GB host).

---

## Corpus, Licensing & Domain Assumptions

| Component | Source & Count | Notes |
|---|---|---|
| **RBI KYC Instruments** | `51` instruments (`3,461` deduped chunks) | `21` Master Circulars (`1,413`), `18` interim circulars (`68`), `10` base 2025 Directions (`1,972`), `2` Amendment Directions (`8`) |
| **DPDP Act, 2023** | `IND_central_22037` (`74` chunks) | Extracted from `in_central_legislation.parquet` |
| **DPDP Rules, 2025** | `IN_MEITY_DPDP_RULES_2025` (`39` chunks) | Extracted & cleaned from MeitY Gazette PDF `G.S.R. 846(E)` (`2025-11-13`) via `pypdf` |
| **Total Canonical Slice** | **`3,574` chunks** (`3.50M` body chars) | Paragraph-split (`max_chars=3000`), intra-act deduped (`-405` clones), deterministic UUID5 IDs |
| **Graphs & Schedule** | `series.yaml` (`48` edges) + `commencement.yaml` | `11/17` consecutive MC edges page-verified; DPDP 18-month tranche starts `2027-05-13` |

**Explicit assumptions & housekeeping:**
- **Dataset terms & non-redistribution:** Built from `vaquill/open-india-law` (`v2026.08`, **CC BY 4.0**, gated Hugging Face dataset). Raw dataset files, `chunks.parquet`, and cached embedding parquets stay gitignored and are **not redistributed** in this repository.
- **Snapshot cutoff:** Answers reflect snapshot `v2026.08` (`2026-08-26T19:17:34Z`), which is also the default `as_of` date, not live regulatory updates after that date.
- **DPDP staggered commencement:** Primary local source is **Rule 1(2)–(4) of `data/raw/dpdp_rules_2025.pdf` (`G.S.R. 846(E)`, Nov 13, 2025)** alongside MeitY commencement notification `G.S.R. 843(E)` (`2025-11-13`) for the Act. Substantive provisions (`Rules 3, 5–16, 22, 23` and `Act Sec 3–17, 28–34`) start after 18 months (`2027-05-13`), so `2026-08-26` queries must flag `not_yet_effective`.
- **2016–2025 temporal blind spot:** The 2016 KYC Master Direction (`DBR.AML.BC.No.81/14.01.001/2015-16`) and its 2016–2025 amendments are absent from `vaquill/open-india-law`. Queries in `[2016-02-25, 2025-11-27]` must trigger `corpus_gap` rather than falling back to 2015 editions.
- **Omitted Chapter I applicability:** Upstream parsing omitted Chapter I Applicability across all 10 base 2025 Directions; `entity_applicability` golden queries score at the document (`act_id`) level via `gold_acts`.
- **DPDP-aware scope (not legal advice):** This repository provides citation-grounded retrieval research and planned DPDP-aware PII redaction; it is **not legal advice** and makes no claim of legal certification.

---

## Repository Layout

```text
configs/
  slice.yaml                  # Canonical entity taxonomy, 51 RBI acts, DPDP IDs, known 2016-2025 gap
  retrieval.yaml              # Day 6-7 retrieval ablation matrix, seeds & cache paths
docs/
  failure_modes.md            # Dated engineering log of observed data, infra, and retrieval failures (FM-01..FM-19)
eval/
  golden/
    golden_v1.jsonl           # Locked 76-query golden benchmark (54 dev, 22 heldout)
    golden_refs.json          # Lightweight CI-safe metadata & SHA-1 hashes for 114 referenced golden chunks
    dev_ids.txt               # 54 dev query IDs
    heldout_ids.txt           # 22 stratified held-out IDs (untouched until Day 18)
  retrieval/
    metrics.py                # Recall@k, MRR, nDCG@10, entity leakage & paired bootstrap CIs
    ablation.py               # Reproducible dev-set ablation runner
  results/                    # Saved JSON & Markdown ablation outputs (IDs & metrics only, no corpus text)
knowledge/
  series.yaml                 # 51-instrument, 48-edge KYC temporal & withdrawal graph
  withdrawn_evidence.md       # Per-instrument table backing all 21 withdrawn Master Circulars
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
    chunk.py                  # Paragraph-boundary splitter, intra-act dedupe & parquet builder
    embed.py                  # Hash-cached Gemini embedder + token-cap guard + tenacity backoff
    index.py                  # Idempotent Qdrant batch upserter (dense, dense_qwen3, bm25)
  retrieval/
    store.py                  # Qdrant collection & payload index setup
    hybrid.py                 # Dense, BM25, and RRF hybrid search + entity/temporal/RBAC filter builder
tests/unit/                   # Unit tests (cleaning, DPDP PDF, series graph, chunking, retrieval, metrics, golden)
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

Configure `.env` (gitignored) when running live Gemini queries/embeddings (`GOOGLE_API_KEY` or `REGAGENT_GEMINI_API_KEY`).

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
| **Day 1** | Corpus forensics (`NOTES.md`), RBI withdrawn audit (`knowledge/withdrawn_evidence.md`), `series.yaml` (51 acts, 48 edges) | Done |
| **Day 2** | `configs/slice.yaml`, DPDP Rules 2025 PDF ingestion, paragraph-preserving chunking | Done |
| **Day 3** | Qdrant v1.17.1 collections (`bm25`, `dense_qwen3`, `dense`), hash-cached embedder, hybrid RRF search | Done |
| **Day 4** | Initial golden set (`32` queries), `golden_refs.json`, `answer_facts` & `rapidfuzz` tests, BM25 baseline + `failure_modes.md` | Done |
| **Days 5–6** | Locked `76`-query golden set (`54 dev`, `22 heldout`, all 10 types in heldout), `commencement.yaml`, `3,574` deduped chunks, `metrics.py` & Day 6 dev ablation | Done |
| **Day 7** | Qwen3 dev bake-off + lightweight cross-encoder reranker over top-20 (Variant E optional) | Next |
| **Days 8–12** | Deterministic temporal engine, Presidio India PII guard, FastMCP RBAC server, LangGraph agent + extracted-entity leakage eval + BM25 quota fallback | Planned |
| **Days 13–18** | Cross-provider DeepEval judge, calibration, GitHub Actions CI (real badge), Langfuse tracing, cloud deploy & `v1.0` freeze | Planned |
