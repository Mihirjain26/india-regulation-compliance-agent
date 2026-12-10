# Failure Modes Log (Day 1 – Day 4)

Engineering log of data, ingestion, infrastructure, and retrieval/evaluation failures discovered from **Day 1** through **Day 4** (`2026-12-10`), along with measured evidence and implemented or planned mitigations.

> **Scope note:** Corpus facts come from `vaquill/open-india-law` snapshot `v2026.08` (frozen `2026-08-26T19:17:34Z`), the extracted Gazette PDF for DPDP Rules 2025 (`G.S.R. 846(E)`), and live Qdrant (`regagent_kyc_v1_ctx_body`) evaluations on the initial 32 golden queries.

---

## Summary Index

| ID | Phase | Failure Mode | Severity | Status |
|---|---|---|---|---|
| [FM-01](#fm-01-stale-act_status--in_force-across-all-rbi-instruments) | Day 1 · Corpus | Upstream `act_status` is `in_force` for withdrawn circulars | Critical | Partially mitigated (`series.yaml`); temporal check Day 8 |
| [FM-02](#fm-02-missing-20162025-kyc-master-direction-chain) | Day 1 · Corpus | 2016 KYC Master Direction & 2016–2025 amendments missing from snapshot | Critical | Documented gap (`slice.yaml`); refusal/flag Day 8 |
| [FM-03](#fm-03-missing-cover-letters-omitted-chapter-i-and-corrupted-metadata) | Day 1–4 · Corpus | Omitted RBI cover letters, missing Chapter I applicability, noisy `year`/`chapter` | High | Mitigated (`slice.py`, `gold_acts`) |
| [FM-04](#fm-04-duplicate-twins-and-3946-cross-entity-near-duplicate-directions) | Day 1–4 · Corpus | Duplicate URL twins & 39%–46% shared clause text across 10 entity Directions | High | Mitigated (`clean.py`, `equivalents`, `ctx_line`) |
| [FM-05](#fm-05-missing-dpdp-rules-2025-and-bilingual-gazette-chrome) | Day 2 · Ingestion | DPDP Rules 2025 absent from snapshot; PDF has Hindi/English Gazette chrome | Medium | Fixed (`dpdp_rules.py`) |
| [FM-06](#fm-06-parser-noise-runaway-ctx_line-and-oversized-chunks) | Day 2 · Ingestion | `==> picture omitted <==` noise, noisy `ctx_line`, 523 chunks >3,500 chars | Medium | Fixed (`clean.py`, `chunk.py`) |
| [FM-07](#fm-07-free-tier-gemini-embedding-quota-exhaustion) | Day 3 · Infra | Gemini free-tier daily cap paused live embedding at 2,880 / 3,979 chunks | Medium | Mitigated (parquet cache + Qwen3 1024d fallback) |
| [FM-08](#fm-08-colab-package-resolver-conflicts-during-qwen3-embedding) | Day 3 · Infra | Colab pip resolver conflicts across `pandas`/`pyarrow`/`huggingface-hub` | Low | Isolated to offline notebook |
| [FM-09](#fm-09-windows-sandbox-timeouts-against-docker-qdrant-and-git-locks) | Day 3–4 · Infra | Restricted sandbox blocks `localhost:6333` Qdrant TCP and `.git/index.lock` | Low | Operational workaround documented |
| [FM-10](#fm-10-wrong-gold-target-granularity-on-entity_applicability-queries) | Day 4 · Eval | Chunk-level scoring against Repeal clauses fails when Chapter I is absent | High | Fixed (`gold_acts` in `schemas.py`) |
| [FM-11](#fm-11-incomplete-equivalents-and-split-v-cip-clause-false-negatives) | Day 4 · Eval | Hand-curated `equivalents` missed cross-entity clones & split V-CIP chunks | High | Fixed (SHA-1 + `rapidfuzz >= 95` test) |
| [FM-12](#fm-12-circular-local-tests-and-ci-silent-skip-on-gitignored-data) | Day 4 · Eval | Local `chunks.parquet` checks skipped in CI; no factual text verification | Medium | Fixed (`golden_refs.json`, `answer_facts`) |
| [FM-13](#fm-13-unfiltered-bm25-cross-entity-leakage-292-vs-filtered-ceiling-839) | Day 4 · Retrieval | Unfiltered BM25 leaks 29.2% across entities; filtered BM25 hits 83.9% | High | Measured; drives Day 5–7 query/ablation design |

---

## 1. Upstream Corpus & Temporal Metadata Failures (Day 1)

### FM-01: Stale `act_status = "in_force"` across all RBI instruments
- **Observed:** Every one of the 2,640 raw RBI instruments (104,122 chunks) in `in_rbi_regulations.parquet` carries `act_status: in_force`. Checking RBI's official "Circulars Withdrawn" list (`NotificationUserWithdrawnCircular.aspx`) confirmed that **all 21** pre-2016 KYC Master Circulars (2008–2015) are officially withdrawn. Individual chunks even contradict the dataset label inline (e.g., a remittances Master Circular chunk states it stands withdrawn on July 1, 2013 while still tagged `in_force`).
- **Impact:** Trusting `act_status` causes RAG retrieval to present repealed 2008–2015 rules as current law.
- **Mitigation:**
  - Ignored upstream `act_status` in all applicability logic.
  - Built an explicit supersession and withdrawal graph in `knowledge/series.yaml` covering all **51 KYC instruments** and **48 edges** (`11/17` consecutive Master Circular edges page-verified from RBI URLs; `6/17` NBFC edges marked `series_convention` with `verified: false`).
  - **Next:** Enforce deterministic `as_of` status checks and conflict flagging in `temporal/graph.py` and `temporal/check.py` (Day 8).

### FM-02: Missing 2016–2025 KYC Master Direction chain
- **Observed:** RBI's 2016 KYC Master Direction (`DBR.AML.BC.No.81/14.01.001/2015-16`, updated through November 6, 2024) and its 2016–2025 amendments are listed on RBI's withdrawn page but are **missing from `vaquill/open-india-law`**. Only two small interim circulars appear between 2015 and the 2025 base Directions.
- **Impact:** Any query asking what KYC rule applied between `2016-02-25` and `2025-11-27` cannot be answered reliably from the 2015 Master Circulars; silent fallback produces temporally wrong compliance advice.
- **Mitigation:**
  - Explicitly recorded the `[2016-02-25, 2025-11-27]` gap in `configs/slice.yaml` and `knowledge/series.yaml`.
  - **Next:** Add deterministic gap flagging/refusal in Day 8 temporal logic and cover with 4 dedicated gap queries in Day 5.

### FM-03: Missing cover letters, omitted Chapter I, and corrupted metadata
- **Observed:**
  - Paragraph 1 of RBI cover letters (which holds the circular number, exact issue date, and immediate predecessor citation) is omitted across all 21 KYC Master Circulars (`data/interim/cover_letters.csv`); only 5 of 21 retain the closing tail (`_s002_p0`).
  - Chapter I ("Short Title and Commencement" / Applicability) is omitted across all **10 base 2025 KYC Directions** (`app_hits = 0`).
  - `chapter` holds Roman numerals only and is blank for ~1,735 raw chunks.
  - `year` contains invalid values (`1912`, `1947`), `NaN` for 267 instruments, and likely statute-title bleed (`2002` on `6184`).
  - Embedded `act_id` dates can drift by ~1 day (`010712` vs `2012-07-02` in cover letters), and source text contains unedited placeholders (e.g., `"notification dated XX, 2025"` in Local Area Banks Credit Facilities).
- **Impact:** Sorting editions by `year` or filtering on `chapter` breaks chronological ordering; retrieval queries asking *"Which Direction applies to entity X?"* cannot match an explicit Chapter I applicability paragraph.
- **Mitigation:**
  - Prohibited `year` and `chapter` from ordering or retrieval logic.
  - Implemented `resolve_edition_date()` in `src/regagent/ingest/slice.py` using trust priority `page_date -> act_id date hint -> bounded year fallback`.
  - Handled omitted Chapter I applicability in golden evaluation via document-level `gold_acts` (see [FM-10](#fm-10-wrong-gold-target-granularity-on-entity_applicability-queries)).

### FM-04: Duplicate twins and 39%–46% cross-entity near-duplicate Directions
- **Observed:**
  - Raw `in_rbi_regulations.parquet` contains **61 duplicate `(source_url, title)` instrument pairs** (51 identical twins; 10 diverging in 1%–15% of chunks; 1 identical KYC twin `8127`).
  - Across the 12 2025 KYC Directions & Amendments (2,192 chunks), **39.23%** share an exact `body` across entity types, **45.67%** share a whitespace-normalized `body`, and **24.82%** are redundant copies (`keep='first'`). In addition, Vaquill split identical V-CIP clauses differently across instruments (e.g., `REG_RBI_200md` and `REG_RBI_218md` split V-CIP Records & Data Management mid-sentence).
- **Impact:**
  - Deduplicating across entity types would silently erase valid rules for NBFCs, UCBs, ARCs, etc., causing false misses once `entity_type` filters are active.
  - Conversely, embedding raw `body` without `ctx_line` leaves nearly 40% of chunks indistinguishable to a dense retriever when unfiltered.
- **Mitigation:**
  - Deduplicated only same-URL twins in `drop_duplicate_instruments()` (`clean.py`), keeping all per-entity 2025 Directions separate.
  - Embedded `ctx_line + body` as the primary Qdrant collection variant (`regagent_kyc_v1_ctx_body`) and indexed `entity_type` as a keyword payload filter.

---

## 2. Ingestion & PDF Extraction Failures (Day 2)

### FM-05: Missing DPDP Rules 2025 and bilingual Gazette chrome
- **Observed:** `in_central_legislation.parquet` contains central Acts only (yielding `IND_central_22037`, DPDP Act 2023, 74 chunks). **DPDP Rules 2025** were absent from the snapshot. Extracting the official MeitY PDF (`data/raw/dpdp_rules_2025.pdf`, `G.S.R. 846(E)`, dated `2025-11-13`) exposed interleaved Hindi/English Gazette headers and Directorate of Printing footers on every page.
- **Impact:** Leaving raw Gazette headers in rule text pollutes BM25 and dense vectors, while breaking multi-hop KYC × DPDP queries.
- **Mitigation:** Created `src/regagent/ingest/dpdp_rules.py` (`strip_gazette_chrome()` + rule/schedule parser), producing **39 clean statute chunks** verified by `tests/unit/test_dpdp_rules.py`. Total canonical slice in `data/interim/chunks.parquet` is **3,979 chunks** (`direction_2025`: 2,182, `edition`: 1,604, `statute`: 113 [74 Act + 39 Rules], `interim_circular`: 70, `amendment`: 10).

### FM-06: Parser noise, runaway `ctx_line`, and oversized chunks
- **Observed:** ~4% of raw RBI chunks contain `==> picture ... omitted <==` markers; `ctx_line` reaches up to **3,658 chars** with `[103]` footnote markers and markdown syntax; **523 chunks exceed 3,500 chars** (max **28,896 chars**), risking silent truncation or rejection against Gemini's 2,048-token input cap.
- **Impact:** Unbounded chunks fail embedding calls or drop tail clauses containing key thresholds/exceptions.
- **Mitigation:**
  - `clean_body()` and `clean_ctx_line()` in `src/regagent/ingest/clean.py` strip parser noise, markdown heading/bold tokens, and footnote markers without changing legal wording, capping `ctx_line` at `300` chars.
  - `split_body(max_chars=3000)` in `src/regagent/ingest/chunk.py` splits oversized chunks at paragraph boundaries (`\n\n`) down to `max_len = 2,995` chars while guaranteeing exact text preservation (`tests/unit/test_chunk.py`).
  - `estimate_tokens()` in `src/regagent/ingest/embed.py` enforces an offline token-cap guard prior to API calls.

---

## 3. Embeddings, Tooling & Environment Failures (Days 3–4)

### FM-07: Free-tier Gemini embedding quota exhaustion
- **Observed:** Free-tier `gemini-embedding-001` daily request limits halted full-corpus embedding after **2,880 / 3,979** chunks were saved to `data/interim/emb_gemini-embedding-001_3072.parquet` (1,099 chunks remaining).
- **Impact:** Live retrieval and ablation work would stall waiting on quota resets, and CI would break if it called live embedding endpoints.
- **Mitigation:**
  - Built content-hash-keyed parquet caching (`chunk_id` + SHA-256 of embedded text) and `tenacity` exponential backoff in `src/regagent/ingest/embed.py`.
  - Added a second named dense vector slot (`dense_qwen3`, 1024d from `Qwen3-Embedding-0.6B`) generated on a Colab T4 GPU for all **3,979 / 3,979** chunks (`data/interim/emb_qwen3-embedding-0.6b_1024.parquet`), enabling immediate `hybrid_qwen3` search while Gemini caching finishes.
  - Planned precomputed smoke-eval query vectors so CI runs key-free.

### FM-08: Colab package resolver conflicts during Qwen3 embedding
- **Observed:** Installing/running `notebooks/03_qwen3_embeddings_colab.ipynb` on Colab T4 emitted `pip` dependency conflict warnings (`google-colab 1.0.0`, `cudf-cu13`, `dask-cudf-cu13`, `datasets 5.0.1` vs `pandas 3.1.2`, `pyarrow 26.0.1`, `huggingface-hub 2.6.0`).
- **Impact:** Low — GPU CUDA remained functional (`Tesla T4`) and wrote all 3,979 normalized 1024d vectors, though runtime images can drift across Colab sessions.
- **Mitigation:** Kept Colab strictly isolated to one-off parquet vector generation; core dependencies stay pinned in `uv.lock`.

### FM-09: Windows sandbox timeouts against Docker Qdrant and Git locks
- **Observed:** Running tests or scripts that connect to local Docker Qdrant (`http://localhost:6333`) inside the restricted Windows execution sandbox raises `httpx.ConnectTimeout`, and sandboxed `git add`/`git commit` hits permission errors on `.git/index.lock`.
- **Impact:** Automated runs appear broken if sandbox vs host execution boundaries are mixed.
- **Mitigation:** Run unit tests (`.\.venv\Scripts\pytest.exe`), linting (`.\.venv\Scripts\ruff.exe`), and pure local checks inside the sandbox first; run live Qdrant queries and Git commits outside the sandbox with explicit timeout bounds (`timeout=2.0`).

---

## 4. Evaluation & Retrieval Failure Modes (Day 4)

### FM-10: Wrong gold target granularity on `entity_applicability` queries
- **Observed:** Initial Day 4 golden labels for `ent_01`–`ent_09` pointed to `"Repeal and saving"` chunks because Chapter I Applicability was missing from all 10 base 2025 Directions ([FM-03](#fm-03-missing-cover-letters-omitted-chapter-i-and-corrupted-metadata)). Scoring chunk-level equality meant any retriever returning another valid section of the target Direction scored a false miss.
- **Impact:** Corrupted ~1/3 of the initial golden set before ablation even ran.
- **Mitigation:** Extended `GoldenQuery` in `src/regagent/schemas.py` with `gold_acts: list[str]` and `gold_mode: Literal["any_of", "all_required"]`, scoring `entity_applicability` at the `act_id` level.

### FM-11: Incomplete `equivalents` and split V-CIP clause false negatives
- **Observed:** Initial hand-curated `equivalents` omitted valid entity-agnostic clones (e.g., `dl_04` on V-CIP data storage missed `REG_RBI_200md` SFB and `REG_RBI_218md` Payments Banks). Because Vaquill split the V-CIP paragraph mid-sentence in those two Directions, exact body hashing missed them (`rapidfuzz.fuzz.ratio` was ~38 across unequal chunk spans, while `partial_ratio` was 98.9).
- **Impact:** Retrievers returning valid SFB or Payments Bank Directions for an entity-agnostic rule were scored as failures.
- **Mitigation:**
  - Verified and added `REG_RBI_200md`, `REG_RBI_218md`, and `REG_RBI_335md...` chunks to `dl_04.equivalents`.
  - Added automated normalized-body SHA-1 completeness and `rapidfuzz >= 95.0` near-duplicate assertions in `tests/unit/test_golden.py`.

### FM-12: Circular local tests and CI silent skip on gitignored data
- **Observed:** Initial golden validation only checked `chunk_id` / `act_id` existence against `data/interim/chunks.parquet` (which is gitignored) and used `skipif`, meaning CI would silently skip golden validation while local checks did not verify whether cited chunks actually contained the answer facts.
- **Impact:** Schema drift or re-chunking could silently break golden truth in CI without failing tests.
- **Mitigation:**
  - Added mandatory `answer_facts` to every answerable query in `eval/golden/golden_v1.jsonl` and asserted substring presence in chunk bodies.
  - Added `scripts/build_golden_refs.py` to generate lightweight committed metadata (`eval/golden/golden_refs.json`, 71 chunks: `act_id`, `section_path`, `entity_type`, `body_sha1`, `tokens`) without committing corpus text, plus lexical overlap checks (`<= 0.75`) and taxonomy validation against `configs/slice.yaml`.

### FM-13: Unfiltered BM25 cross-entity leakage (29.2%) vs filtered ceiling (83.9%)
- **Observed:** Running a BM25-only baseline (`mode="bm25"`, `k=10`) on the 31 `expected="answer"` queries in `eval/golden/golden_v1.jsonl` against live `regagent_kyc_v1_ctx_body` revealed two distinct failure modes:

| BM25 Mode | Rank-1 Hit | Recall@5 | Recall@10 | Cross-Entity Leakage (Top-1, n=24) | Per-Type Rank-1 |
|---|---:|---:|---:|---:|---|
| **Unfiltered** (`filters=None`) | 18/31 (**58.1%**) | 67.7% | 71.0% | **7/24 (29.2%)** | `direct_lookup`: 28.6%, `exact_identifier`: 62.5%, `entity_applicability`: 100.0% |
| **Entity + Non-Withdrawn Filtered** | 26/31 (**83.9%**) | 90.3% | 90.3% | 0/24 (0.0%) | `direct_lookup`: 78.6% (11/14), `exact_identifier`: 75.0% (6/8), `entity_applicability`: 100.0% (9/9) |

- **Concrete failure behavior observed:**
  1. **Unfiltered cross-entity & stale leakage:** On 7 of 24 entity-specific queries, top-1 BM25 returned the wrong entity's regulation — e.g., `dl_01` (`commercial_banks`) matched a withdrawn 2014 RRB Master Circular (`REG_RBI_92my30062014fs`), `dl_09` (`urban_cooperative_banks`) matched an NBFC circular (`REG_RBI_108ky...`), and `dl_08`, `dl_11`, `id_03` leaked across entity lines. Two additional queries (`dl_02`, `dl_14`) and two identifier queries (`id_05`, `id_06`) were pulled into stale 2010–2013 circulars.
  2. **Filtered BM25 ceiling & remaining lexical misses:** Applying `entity_type` + `exclude_statuses=["withdrawn"]` eliminates top-1 entity leakage (`0/24`) and pushes Rank-1 to **83.9%** (above the ~80% diagnostic threshold where BM25 alone can mask dense/hybrid gains, driven heavily by `entity_applicability` scoring `9/9 = 100%` at `act_id` level once each entity filter narrows Qdrant to a single current Direction). Even with filters, lexical search still missed **5/31 at Rank-1** (`dl_06`, `dl_07`, `dl_10`, `id_05`, `id_06`), with `dl_07`, `id_05`, and `id_06` failing to appear anywhere in top-10.
- **Next:** Keep unfiltered vs filtered metrics + cross-entity leakage rate in Day 6–7 ablation reports (`eval/retrieval/metrics.py`), verify whether remaining `direct_lookup` queries need harder lay paraphrases before locking `golden_v1.jsonl` on Day 5, and rely on Day 5's harder categories (`as_of_date`, `stale_in_force`, `2016_2025_gap`, `kyc_dpdp_multihop`, `unanswerable`, `injection`) to stress semantic + temporal retrieval.

---

## Open Failure-Mitigation Backlog (Days 5–18)

- Finish remaining 1,099 Gemini chunk embeddings + index `dense_gemini` alongside `dense_qwen3` and `bm25`.
- Add remaining 32 golden queries covering temporal/gap/DPDP/refusal/injection cases and freeze `heldout_ids.txt` (Day 5).
- Implement deterministic temporal checker & conflict/gap flags (Day 8) for [FM-01](#fm-01-stale-act_status--in_force-across-all-rbi-instruments) and [FM-02](#fm-02-missing-20162025-kyc-master-direction-chain).
- Implement Presidio India PII guard (Day 9), token-derived MCP RBAC filters (Day 10), and deterministic substring citation verification (Day 11).
