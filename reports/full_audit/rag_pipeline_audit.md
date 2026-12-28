# Phase 5 — RAG Pipeline Audit

**Pipeline Audited:** `ingest/` → `retrieval/` (`Qdrant` & `Neon pgvector`) → `extract.py` → `agent/tools.py` → `agent/verify.py`.  
**Corpus Snapshot:** `vaquill/open-india-law` `v2026.08` (CC BY 4.0) + DPDP Rules 2025 Gazette PDF (`G.S.R. 846(E)`): `51` RBI KYC instruments + DPDP Act `2023` + DPDP Rules `2025` = **`3,574` chunks** (`-405` intra-act clones) + **`10` synthetic RBAC memos**.

---

## 1. Stage-by-Stage Findings

| Stage | File(s) | Strengths | Weaknesses / Confirmed Bugs |
|---|---|---|---|
| **1–2. Download & Parse** | `load_vaquill.py`, `clean.py`, `dpdp_rules.py` | Strips bilingual Gazette chrome & `==> picture omitted <==`; preserves wording. | `clean.py:6` hardcodes `YEAR_MAX = 2026` (drops years `>= 2027` on future snapshots). `dpdp_rules.py:201` relies on literal `cleaned_text.find("FIRST SCHEDULE")`; uses `pypdf` with no table-layout fallback. Upstream Vaquill omitted all 21 cover letters & Chapter I of all 10 2025 base Directions (`FM-03`). |
| **3–4. Metadata & Chunking** | `slice.py`, `chunk.py` | Paragraph-boundary splitting (`max_chars=3000`); deterministic UUID5 IDs; intra-act dedupe keeps cross-entity rules intact (`-405` clones). | `slice.py:228` hardcodes DPDP Act `edition_date="2023-08-11"`. `derive_chunk_status()` (`store.py:26-34`) stamps all `family="edition"` chunks `"withdrawn"` statically even though historical queries rely on temporal overrides. |
| **5. Embedding** | `ingest/embed.py` | SHA-256 content-hash parquet cache; offline token-cap check (`1800` < `2048`). | **Double retry loop** (`google-genai` internal tenacity + app `max_retries=2`); `embed_documents_cached` uses `timeout_seconds=30.0, max_retries=6` while `embed_query` uses `6.0s`. |
| **6–7. Vector & Sparse Index** | `store.py`, `index.py`, `index_pgvector.py`, `pgvector_store.py`, `memos.py` | Neon `halfvec(3072)` HNSW (`m=16, ef_construction=64`, `0` nulls, `3,574` rows); portable pure-SQL Okapi BM25 (`k1=1.2, b=0.75`, `avg_dl=106.16`). | **Confirmed LIVE on Neon:** `regagent_chunks.tsv` & `regagent_rbac_memos.tsv` **do NOT include `title` or `section_path`** (`CREATE TABLE IF NOT EXISTS` in Wave 3 never migrated existing tables!). **Confirmed LIVE:** `_extract_ref_tokens` emits `rbi20252616`/`section411a`, returning **`0` df rows** and **`false`** on `tsv @@ to_tsquery(...)`. `search_memos()` still uses `ts_rank_cd`. `format_halfvec()` accepts `NaN`/`Inf`. `memos.py` allocates an unused `3072d` dense vector index in Qdrant. `index.py`/`memos.py` omit closing `QdrantClient`. |
| **8–10. Query Extract & Routing** | `extract.py`, `agent/tools.py` | Wave 3 fixed lowercase `"arc"`/`"lab"`, title-date strip, `DD/MM/YYYY`, `FY`, Hindi terms. Cuts top-1 entity leak from `40.0%` → `8.6%` (`Qdrant`). | Bare `"bank"` still triggers `10%` false interrupts (`2/20` held-out). `InMemoryRegulationBackend.search_memos` drops all memos (`3 → 0`) when `len(target_entities) > 1` (`base_filters["act_id"]` lacks `MEMO_*`). `repeal_boost` does not tighten `act_id` on multi-entity queries. |
| **11–13. Hybrid Search & Fallback** | `hybrid.py`, `pgvector_store.py` | RRF fusion (`k=60`); `bm25` fallback on Gemini errors/timeouts; temporal `act_id` pre-filter (`eligible_act_ids`). | `hybrid.py:171` embeds with Gemini `3072d` even if `mode="dense_qwen3"` / `"hybrid_qwen3"` without precomputed vectors (dimension crash!). `pgvector_store.py:594` has a dead `dense_qwen3` branch. `prefetch_limit=50` hardcoded (not read from `configs/retrieval.yaml`). |
| **14. Reranking** | `retrieval/rerank.py` | Disabled cleanly after `FM-20` (`-11.1 pp` R@5). | Dormant dead module (`flashrank` removed); raises `ImportError` if called live. |
| **15–17. Quote Gate & Response** | `verify.py`, `graph.py` | Normalized exact-substring verification blocks fabricated quotes (`100%` of emitted answers grounded on held-out). | **`verify.py:127-128` empty `section_path: ""` wildcard CONFIRMED** (matches any section in `act_id`). Verbatim check ≠ legal entailment (`3/17` held-out paraphrased quotes rejected). `graph.py:539-548` maps `stripped_map` by match position rather than XML `idx` attribute. |

---

## 2. Verified Retrieval Metrics (`dev`, `n = 45` Retrieval-Eligible, `k = 10`)

*From locked `eval/results/ablation_dev*.json` & `DEPLOY.md` parity benchmarks (no new embedding API calls made during audit).*

| Variant | Backend | R@5 | R@10 | MRR | nDCG@10 | Entity Leak (`n=35`) |
|---|---|---:|---:|---:|---:|---:|
| `B_bm25_ctx` (unfiltered) | Qdrant | `61.1%` | `65.6%` | `0.488` | `0.515` | `9/35 (25.7%)` |
| `A_dense_gemini` (unfiltered) | Qdrant | `67.8%` | `81.1%` | `0.585` | `0.631` | `14/35 (40.0%)` |
| `D_hybrid_gemini` (unfiltered) | Qdrant | `73.3%` | `76.7%` | `0.611` | `0.645` | `10/35 (28.6%)` |
| `B_bm25_ctx_filtered` (oracle) | Qdrant / Neon SQL BM25 | `85.6%` / `83.3%` | `91.1%` / `84.4%` | `0.704` / `0.750` | `0.740` / `0.761` | `0/35` |
| `A_dense_gemini_filtered` (oracle) | Qdrant / Neon `halfvec` | `92.2%` / `92.2%` | `96.7%` / `96.7%` | `0.845` / `0.845` | `0.862` / `0.862` | `0/35` |
| `D_hybrid_gemini_filtered` (oracle) | Qdrant / Neon SQL BM25 | `92.2%` / `90.0%` | `96.7%` / `93.3%` | `0.813` / — | `0.845` / `0.815` | `0/35` |
| `D_hybrid_gemini_extracted` (realistic) | Qdrant / Neon SQL BM25 | **`87.8%`** / **`85.6%`** | **`94.4%`** / **`92.2%`** | `0.783` / — | `0.818` / `0.779` | **`3/35 (8.6%)`** / `5/35` |
| `D_hybrid_gemini_filtered_temporal` | Qdrant / Neon SQL BM25 | **`96.7%`** / **`94.4%`** | **`98.9%`** / **`95.6%`** | `0.867` / — | `0.891` / `0.863` | `0/35` |
| `A_dense_gemini_filtered_temporal` | Qdrant / Neon `halfvec` | **`97.8%`** / **`97.8%`** | **`98.9%`** / **`98.9%`** | `0.893` / `0.893` | `0.904` / `0.904` | `0/35` |
| `G_hybrid_gemini_rerank` (disabled) | Qdrant | `81.1%` (`-11.1 pp`) | `88.9%` | `0.776` | `0.793` | `0/35` |

### Key Analytical Notes
- **Hybrid vs Dense:** On `dev n=45`, `D_hybrid_gemini_filtered` ties `A_dense_gemini_filtered` (`92.2%`), and with temporal pre-filtering Dense leads slightly (`97.8%` vs `96.7%`, within CIs). Hybrid is chosen operationally for exact identifiers and resilient BM25 fallback.
- **Neon `-2.2 pp` gap:** Explained partly by SQL Snowball tokenizer differences and confirmed **unmigrated `tsv` expression** lacking `title`/`section_path` + broken `_extract_ref_tokens` compact tokens.
- **Note on `eval/v1_1/` & `eval/v1_1_blind/`:** Fresh 36-case comparison scored `v1.0.0-live 5/36 (13.9%)` vs `v1.1 35/36 (97.2%)`, though explicitly disclosed as targeted post-fix single-author phrasing — **not** a general retrieval Recall@5 benchmark.
- **No live plain-RAG E2E baseline executed yet:** `eval/agent/run_e2e_baseline.py` exists (`c7dc5d7`) but has not been run against live Gemini quota.
