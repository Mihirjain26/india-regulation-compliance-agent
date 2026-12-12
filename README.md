# DPDP-Aware RBI KYC & Data Privacy Regulatory Retrieval Harness

> **Core question:** *"Which RBI KYC instruction applies to my entity type, and which edition was in force on date `D`?"*  
> **Current status (Phases 1–2 complete, retriever locked):** Corpus ingestion, Qdrant multi-vector indexing, supersession/commencement graphs, a locked `76`-query golden benchmark, and a `14`-variant dev retrieval ablation (`BM25`, `Gemini 3072d`, `Qwen3 1024d`, `FlashRank MiniLM`) are **built and verified**. The **deterministic temporal engine, Presidio PII guard, FastMCP RBAC server, and LangGraph agent** are **in progress (Phase 3)**.

*(Python 3.12 · Qdrant v1.17.1 · `uv` · Informational research system only — **not legal advice**)*

---

## Snapshot Status & Retrieval Ablation

What exists today on `main`:
- **Built & tested:** Raw corpus forensics (`NOTES.md`), DPDP Rules 2025 PDF ingestion, intra-instrument deduplication and deterministic chunking (`3,574` chunks), Qdrant collections (`dense` Gemini `3072d` + `dense_qwen3` `1024d` + `bm25`), `48`-edge KYC supersession graph (`knowledge/series.yaml`), DPDP commencement schedule (`knowledge/commencement.yaml`), locked `76`-query golden set (`54 dev`, `22 heldout`), FlashRank reranker ablation (`src/regagent/retrieval/rerank.py`), and retrieval metrics (`eval/retrieval/metrics.py`).
- **Next up (Phase 3):** Deterministic temporal/commencement engine, Presidio India PII guard, FastMCP RBAC server, and LangGraph agent.

### Overall Results (`dev` split, `n = 45` retrieval-eligible queries, `14` variants)

Each query equals `~2.2` percentage points at `n = 45`. Filtered runs below use **oracle `entity` and `as_of` filters** from the golden file; therefore **`0.0%` entity leakage on filtered runs holds by construction**, isolating retrieval ranking quality under clean metadata filters. Real-world **extracted-entity leakage** will be measured once the query router exists in Phase 3.

| Variant (`dev`, `n = 45`) | Recall@5 (95% CI) | Recall@10 | MRR | nDCG@10 (95% CI) | Entity Leak (`n = 35`) |
|---|---:|---:|---:|---:|---:|
| `B_bm25_body` *(body only, unfiltered)* | 58.9% (44.4%–72.2%) | 65.6% | 0.483 | 0.517 (0.395–0.639) | 9/35 (25.7%) |
| `B_bm25_ctx` *(ctx_body, unfiltered)* | 61.1% (46.7%–74.4%) | 65.6% | 0.488 | 0.515 (0.397–0.630) | 9/35 (25.7%) |
| `B_bm25_body_filtered` *(oracle filters)* | 83.3% (72.2%–93.3%) | 90.0% | 0.696 | 0.733 (0.640–0.820) | 0/35 *(oracle filter)* |
| `B_bm25_ctx_filtered` *(baseline / quota fallback)* | 85.6% (75.6%–94.4%) | 91.1% | 0.704 | 0.740 (0.643–0.823) | 0/35 *(oracle filter)* |
| `A_dense_gemini` *(3072d ctx_body, unfiltered)* | 67.8% (54.4%–81.1%) | 81.1% | 0.585 | 0.631 (0.523–0.741) | 14/35 (40.0%) |
| `A_dense_gemini_filtered` *(3072d + oracle filters)* | **92.2%** (84.4%–97.8%) | **96.7%** | **0.845** | **0.862** (0.788–0.926) | 0/35 *(oracle filter)* |
| `D_hybrid_gemini` *(RRF ctx_body, unfiltered)* | 73.3% (60.0%–85.6%) | 76.7% | 0.598 | 0.635 (0.519–0.745) | 10/35 (28.6%) |
| `D_hybrid_gemini_filtered` *(RRF + oracle filters, locked)* | **92.2%** (84.4%–98.9%) | **96.7%** | 0.824 | 0.853 (0.781–0.918) | 0/35 *(oracle filter)* |
| `A_dense_qwen3_filtered` *(1024d Qwen3 + oracle filters)* | 86.7% (76.7%–94.4%) | 88.9% | 0.783 | 0.793 (0.698–0.880) | 0/35 *(oracle filter)* |
| `D_hybrid_qwen3_filtered` *(1024d Qwen3+BM25 RRF)* | 85.6% (75.6%–94.4%) | 94.4% | 0.779 | 0.810 (0.724–0.888) | 0/35 *(oracle filter)* |
| `G_bm25_ctx_rerank` *(MiniLM top-20, rejected)* | 78.9% (67.8%–88.9%) | 83.3% | 0.751 | 0.761 (0.648–0.860) | 0/35 *(oracle filter)* |
| `G_dense_gemini_rerank` *(MiniLM top-20, rejected)* | 80.0% (68.9%–91.1%) | 86.7% | 0.766 | 0.781 (0.674–0.876) | 0/35 *(oracle filter)* |
| `G_hybrid_gemini_rerank` *(MiniLM top-20, rejected)* | 81.1% (70.0%–91.1%) | 88.9% | 0.776 | 0.793 (0.693–0.882) | 0/35 *(oracle filter)* |
| `G_hybrid_qwen3_rerank` *(MiniLM top-20, rejected)* | 80.0% (68.9%–91.1%) | 84.4% | 0.757 | 0.770 (0.659–0.867) | 0/35 *(oracle filter)* |

### Per-Type Recall@5 Breakdown (`dev`, `n = 45`)

*Caution: per-type counts are small (`n = 1` to `14`), so individual category gaps are directional rather than statistically decisive.*

| Query Type | `n` | `B_bm25_ctx_filtered` | `A_dense_gemini_filtered` | `D_hybrid_gemini_filtered` | `D_hybrid_qwen3_filtered` | `G_hybrid_gemini_rerank` |
|---|---:|---:|---:|---:|---:|---:|
| `direct_lookup` *(incl. 4 `entity_scoped`)* | 14 | 85.7% | **100.0%** | **100.0%** | 92.9% | 92.9% |
| `exact_identifier` | 6 | 83.3% | **100.0%** | **100.0%** | **100.0%** | **100.0%** |
| `entity_applicability` | 7 | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |
| `as_of_temporal` | 9 | **88.9%** | **88.9%** | **88.9%** | **88.9%** | 77.8% |
| `kyc_dpdp_multihop` | 4 | 62.5% | 62.5% | **87.5%** | 62.5% | 37.5% |
| `stale_status` | 4 | **75.0%** | **75.0%** | 50.0% | 25.0% | 25.0% |
| `gap_2016_2025` *(partial answer)* | 1 | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |

**Honest reading of retrieval benchmarks (`seed = 42`, `2,000` paired bootstrap iterations):**
1. **Unfiltered dense leaks worse than BM25 (`40.0%` vs. `25.7%`):** Because **39.23%** of 2025 Direction chunks are exact duplicates across 10 entity types (`45.67%` normalized), unfiltered `A_dense_gemini` returned the wrong entity at rank 1 for **14/35** entity queries vs. **9/35** for BM25. Adding oracle entity+date filters boosts BM25 Recall@5 by **+24.4%** (`95% CI: +13.3% to +37.8%`).
2. **Dense vs. Hybrid Gemini (`noise` overall):** `A_dense_gemini_filtered` and `D_hybrid_gemini_filtered` tie at **92.2%** Recall@5 and **96.7%** Recall@10 (`dnDCG@10 = +0.008`, `95% CI: [-0.029, +0.049]`, not significant). Hybrid RRF leads on `kyc_dpdp_multihop` (**87.5%** vs. **62.5%**), while Dense leads on `stale_status` (**75.0%** vs. **50.0%**). Both significantly beat `B_bm25_ctx_filtered` on nDCG@10 (`+0.122` / `+0.114`).
3. **Gemini (`3072d`) vs. open-weights Qwen3 (`1024d`) bake-off:** Filtered Qwen3 Dense scores **86.7% R@5 / 88.9% R@10** (`100.0%` on `direct_lookup`). Adding BM25 RRF (`D_hybrid_qwen3_filtered`) pushes Qwen3's `exact_identifier` (`83.3% → 100.0%`), `kyc_dpdp_multihop` (`50.0% → 62.5%`), and Recall@10 (`88.9% → 94.4%`, `0.810` nDCG@10)—statistically beating filtered BM25 (`+0.070` nDCG@10, `95% CI: [+0.019, +0.137]`). Still, `D_hybrid_gemini_filtered` beats Qwen3 Hybrid by a significant **+6.7% R@5** (CI `[+1.1%, +14.4%]`) and **+0.043 nDCG@10** (CI `[+0.007, +0.085]`).
4. **Why MiniLM reranking was rejected ([FM-20](docs/failure_modes.md#fm-20-off-the-shelf-ms-marco-minilm-reranker-regression--111-r5)):** FlashRank's `ms-marco-MiniLM-L-12-v2` over top-20 **degraded all four retrievers** (`Gemini Hybrid -11.1%` R@5, CI `[-20.0%, -3.3%]`; `Dense -12.2%`; `BM25 -6.7%`; `Qwen3 Hybrid -5.6%`). While it pushed BM25 single-fact matches (`id_03`) to rank #1 (`BM25 MRR 0.704 → 0.751`, `exact_identifier 83.3% → 100.0%`), it optimized single-passage surface similarity—demoting DPDP multi-hop chunks (`87.5% → 37.5%` Gemini; `62.5% → 25.0%` Qwen3) and short `"stand repealed"` clauses (`50.0% → 25.0%`), while clipping long paragraphs at 512 tokens. Kept disabled in production; LLM contextual prefixes (Variant E) were also skipped because filtered Gemini already puts **~43.5 / 45 queries (`96.7%`) in top 10**.
5. **What still fails (`~3–4` queries at top 5):** `tmp_04` remains at `0%` (historical edition tie), repeal clauses in `stl_02`/`stl_03` rank behind topic rules, and `kd_06` crowds out DPDP—structural gaps addressed in Phase 3 temporal logic and multi-hop routing rather than another embedding pass.

- Full 14-variant ablation report: **[eval/results/ablation_dev.md](eval/results/ablation_dev.md)** (`eval/results/*.json` store IDs, section paths, and scores only—never corpus text)
- Failure log: **[docs/failure_modes.md](docs/failure_modes.md)** (`FM-01` through `FM-20`)
- Withdrawn circular evidence table: **[knowledge/withdrawn_evidence.md](knowledge/withdrawn_evidence.md)** (`21` Master Circulars checked against RBI's Withdrawn page)
- Dataset audit notes: **[NOTES.md](NOTES.md)**

---

## System Architecture

```mermaid
flowchart TD
    Q["User Query + Entity + As-Of Date"] --> PII["PII Guard: Presidio India (Planned)"]
    PII --> RT["Router & Entity Extractor (Planned)"]
    RT --> MCP["FastMCP Server + Server-Side RBAC (Planned)"]
    MCP --> QD["Qdrant v1.17.1 Store: Gemini + Qwen3 + BM25 (Built)"]
    QD -->|"Locked: Filtered Hybrid RRF + BM25 Fallback"| TC["Temporal Engine: series.yaml + commencement.yaml (Graph Built / Engine Next)"]
    TC -->|"In-Force / Superseded / Gap / Not Yet Effective"| GEN["Structured Generator + Quote Verifier (Planned)"]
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
  retrieval.yaml              # Retrieval ablation matrix, seeds & cache paths
docs/
  failure_modes.md            # Dated engineering log of observed data, infra, and retrieval failures (FM-01..FM-20)
eval/
  golden/
    golden_v1.jsonl           # Locked 76-query golden benchmark (54 dev, 22 heldout)
    golden_refs.json          # Lightweight CI-safe metadata & SHA-1 hashes for 114 referenced golden chunks
    dev_ids.txt               # 54 dev query IDs
    heldout_ids.txt           # 22 stratified held-out IDs (locked for final release eval)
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
    rerank.py                 # FlashRank ONNX MiniLM cross-encoder (evaluated, disabled per FM-20)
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
| **1 · Corpus & Graph** | Raw RBI forensics (`NOTES.md`), RBI withdrawn audit (`knowledge/withdrawn_evidence.md`), `series.yaml` (`51` acts, `48` edges), `commencement.yaml` | Done |
| **2 · Ingestion & Vector Store** | `configs/slice.yaml`, DPDP Rules 2025 PDF extraction, intra-act dedupe & chunking (`3,574` chunks), Qdrant (`bm25`, `dense_qwen3`, `dense`) | Done |
| **3 · Benchmark & Ablation** | Locked `76`-query golden set (`54 dev`, `22 heldout`), `114` CI-safe refs, `14`-variant dev ablation (`BM25`, `Gemini`, `Qwen3`, `MiniLM`), retriever locked | Done |
| **4 · Temporal & Safety** | Deterministic temporal & commencement engine (`temporal/graph.py`, `temporal/check.py`), Presidio India PII guard (`60`-case suite) | Next |
| **5 · Agent, MCP & API** | FastMCP RBAC server (`0`-leak tests), LangGraph agent + extracted-entity leakage eval + quote verifier + HITL + FastAPI/Postgres | Planned |
| **6 · E2E Eval, CI & Release** | Cross-provider DeepEval judge, failure calibration, GitHub Actions CI, Langfuse masking traces, cloud deploy & `v1.0` held-out run | Planned |
