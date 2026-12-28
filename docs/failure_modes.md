# Failure Modes Log (Corpus, Ingestion & Retrieval)

Engineering log of data, ingestion, infrastructure, retrieval/evaluation, temporal, guardrail, and Phase 5b/6/v1 agent, persistence, and deployment failures discovered across Phases 1–6 and v1 pre-deployment hardening (`2026-12-21`), along with measured evidence and implemented or planned mitigations.

> **Scope note:** Corpus facts come from `vaquill/open-india-law` snapshot `v2026.08` (frozen `2026-08-26T19:17:34Z`), the extracted Gazette PDF for DPDP Rules 2025 (`G.S.R. 846(E)`), and live Qdrant (`regagent_kyc_v1_ctx_body` / `regagent_kyc_v1_body`) ablations on the locked `76`-query golden benchmark (`54 dev`, `22 heldout`).

---

## Summary Index

| ID | Phase | Failure Mode | Severity | Status |
|---|---|---|---|---|
| [FM-01](#fm-01-stale-act_status--in_force-across-all-rbi-instruments) | Corpus | Upstream `act_status` is `in_force` for withdrawn circulars | Critical | Mitigated (`series.yaml`, `temporal/check.py`, wired in `agent/`) |
| [FM-02](#fm-02-missing-20162025-kyc-master-direction-chain) | Corpus | 2016 KYC Master Direction & 2016–2025 amendments missing from snapshot | Critical | Mitigated (`corpus_gap` refusal/partial check in `temporal/check.py`) |
| [FM-03](#fm-03-missing-cover-letters-omitted-chapter-i-and-corrupted-metadata) | Corpus | Omitted RBI cover letters, missing Chapter I applicability, noisy `year`/`chapter` | High | Mitigated (`slice.py`, `gold_acts`) |
| [FM-04](#fm-04-duplicate-twins-and-cross-entity-duplicate-directions-264-exact--348-norm) | Corpus | Duplicate URL twins & 26.4% exact / 34.8% normalized clones across 10 entity Directions | High | Mitigated (`clean.py`, `equivalents`, `ctx_line`) |
| [FM-05](#fm-05-missing-dpdp-rules-2025-and-bilingual-gazette-chrome) | Ingestion | DPDP Rules 2025 absent from snapshot; PDF has Hindi/English Gazette chrome | Medium | Fixed (`dpdp_rules.py`) |
| [FM-06](#fm-06-parser-noise-runaway-ctx_line-and-oversized-chunks) | Ingestion | `==> picture omitted <==` noise, noisy `ctx_line`, 523 chunks >3,500 chars | Medium | Fixed (`clean.py`, `chunk.py`) |
| [FM-07](#fm-07-free-tier-gemini-embedding-quota-exhaustion) | Infra | Gemini free-tier daily cap paused live embedding at 2,880 / 3,979 chunks | Medium | **Resolved** (3,979/3,979 cached; 3,574 deduped indexed) |
| [FM-08](#fm-08-colab-package-resolver-conflicts-during-qwen3-embedding) | Infra | Colab pip resolver conflicts across `pandas`/`pyarrow`/`huggingface-hub` | Low | Isolated to offline notebook |
| [FM-09](#fm-09-windows-sandbox-timeouts-against-docker-qdrant-and-git-locks) | Infra | Restricted sandbox blocks `localhost:6333` Qdrant TCP and `.git/index.lock` | Low | Operational workaround documented |
| [FM-10](#fm-10-wrong-gold-target-granularity-on-entity_applicability-queries) | Eval | Chunk-level scoring against Repeal clauses fails when Chapter I is absent | High | Fixed (`gold_acts`, `score_level="act"`) |
| [FM-11](#fm-11-incomplete-equivalents-and-split-v-cip-clause-false-negatives) | Eval | Hand-curated `equivalents` missed cross-entity clones & split V-CIP chunks | High | Fixed (SHA-1 + `rapidfuzz >= 95` test) |
| [FM-12](#fm-12-circular-local-tests-and-ci-silent-skip-on-gitignored-data) | Eval | Local `chunks.parquet` checks skipped in CI; no factual text verification | Medium | Fixed (`golden_refs.json`, `answer_facts`) |
| [FM-13](#fm-13-unfiltered-bm25-cross-entity-leakage-292-vs-filtered-ceiling-839) | Retrieval | Unfiltered BM25 leaked 29.2% across entities on initial 31 queries | High | Superseded by full dev ablation (`FM-18`) |
| [FM-14](#fm-14-405-intra-instrument-duplicate-parser-clones) | Ingestion | Vaquill emitted 405 duplicate clauses inside the same `act_id` under bogus sections | High | Fixed (`dedupe_within_instrument`, 3,574 chunks) |
| [FM-15](#fm-15-dpdp-staggered-commencement-on-or-about-2027-05-13) | Temporal | Substantive DPDP Act/Rules obligations are not in force on `2026-08-26` | Critical | Mitigated (`commencement.yaml`, `not_yet_effective`) |
| [FM-16](#fm-16-missing-in-text-circular-ids-and-false-2019-v-cip-premise) | Eval | Stripped cover-letter IDs gave 0% recall; V-CIP started Jan 2020 not 2019 | High | Fixed (`id_03`–`id_06`, `gap_01`, ID check) |
| [FM-17](#fm-17-split-leakage-ambiguous-score_level-and-stale-as_of-dates) | Eval | Dev/heldout shared targets, `all_required` collapse, stale `id_04`–`id_06` `as_of` | High | Fixed (3 verdicts + flags, 54/22 leak-free splits) |
| [FM-18](#fm-18-unfiltered-dense-cross-entity-leakage-400-and-multi-hop-filter-trap) | Retrieval | Unfiltered Dense leaked 40.0%; naive `entity_type` filter drops DPDP statutes | High | Fixed (`[entity, all_regulated_entities]`, 0% oracle leak) |
| [FM-19](#fm-19-historical-edition-ties-repeal-crowding-and-multi-hop-section-crowding) | Retrieval | `tmp_04` = 0%, `stl_02`/`03` ranked behind topic rules, `kd_06` crowded DPDP out | Medium | **Resolved** (`tmp_04`/`stl_03` fixed live; `kd_06`/`stl_02` fixed in `agent/tools.py`) |
| [FM-20](#fm-20-off-the-shelf-ms-marco-minilm-reranker-regression-111-point-r5-drop) | Reranking | `ms-marco-MiniLM-L-12-v2` top-20 rerank dropped Hybrid R@5 by 11.1 percentage points | High | **Resolved** — rejected reranker via `ablation_dev.md` |
| [FM-21](#fm-21-stock-presidio-india-behaviors-adapted-on-22366-blank-spacy-context-and-circular-fps) | Guardrails | Stock `2.2.366` `blank` spaCy lemmas, `PAN (Low)` digit hits, `tldextract` DNS, `163/03.10.042` FPs, single-policy Aadhaar traps | High | **Fixed** (`guardrails/`, `95.5%` R vs Presidio `34.2%` R across `150` cases, `85` PII tests) |
| [FM-22](#fm-22-phase-5b-live-integration-findings-psycopg-ddl-pre-checkpoint-pii-leak-stringified-closure-depends-and-gemini-25-flash-404) | Agent / SQL | Pre-checkpoint `raw_query` PII leak, `psycopg` multi-DDL error, closure `Depends` `422`, `gemini-2.5-flash` `404` | High | **Fixed** (`agent/`, `persistence/`, `api/`, `config.py`; verified live against Docker Postgres & Gemini) |
| [FM-23](#fm-23-frozen-heldout-e2e-findings-pre-heldout--f3e4762-n--22-zero-post-run-tuning) | Eval / Agent | `temp=0` verdict flips (`4`), paraphrased quote rejections (`3`), `not_yet_effective` FPs (`2`), bare-`"bank"` interrupts (`2/20`) | Medium | Logged honestly (frozen `pre-heldout`; fixes deferred to `v1.1`) |

---

## 1. Upstream Corpus & Temporal Metadata Failures

### FM-01: Stale `act_status = "in_force"` across all RBI instruments
- **Observed:** Every one of the 2,640 raw RBI instruments (104,122 chunks) in `in_rbi_regulations.parquet` carries `act_status: in_force`. Checking RBI's official "Circulars Withdrawn" list (`NotificationUserWithdrawnCircular.aspx`) confirmed that **all 21** pre-2016 KYC Master Circulars (2008–2015) are officially withdrawn. Individual chunks even contradict the dataset label inline (e.g., a remittances Master Circular chunk states it stands withdrawn on July 1, 2013 while still tagged `in_force`).
- **Impact:** Trusting `act_status` causes RAG retrieval to present repealed 2008–2015 rules as current law.
- **Mitigation:**
  - Ignored upstream `act_status` in all applicability logic.
  - Built an explicit supersession and withdrawal graph in `knowledge/series.yaml` covering all **51 KYC instruments** and **48 edges** (`cover_letter`, `annex_named`, `repeal_clause`, `applicability_scope`, `series_convention`, strictly `verified: true` only when `cover_letter`/`annex_named` names the predecessor; `knowledge/evidence/9848.md` archives RBI page evidence for `9848`), separating `status_verified` (`withdrawn_list` + `repeal_clause`) from inferred `successor_verified`.
  - Built `src/regagent/temporal/graph.py` & `check.py`, wired `eligible_act_ids()` into `hybrid.search()` (`act_id` Qdrant `MatchAny` pre-filter + `exclude_superseded_chunks` safety net), and verified across `test_temporal.py`, `test_series_data.py`, FastMCP (`src/regagent/mcp/server.py`), and Phase 5b LangGraph routing (`src/regagent/agent/`).

### FM-02: Missing 2016–2025 KYC Master Direction chain
- **Observed:** RBI's 2016 KYC Master Direction (`DBR.AML.BC.No.81/14.01.001/2015-16`, updated through November 6, 2024) and its 2016–2025 amendments are listed on RBI's withdrawn page but are **missing from `vaquill/open-india-law`**. Only two small interim circulars appear between 2015 and the 2025 base Directions.
- **Impact:** Any query asking what KYC rule applied between `2016-02-25` and `2025-11-27` cannot be answered reliably from the 2015 Master Circulars; silent fallback produces temporally wrong compliance advice.
- **Mitigation:**
  - Explicitly unified the `[2016-02-25, 2025-11-27]` gap across `configs/slice.yaml`, `knowledge/series.yaml`, and `gap_02` notes, and implemented deterministic `corpus_gap` refusal (`gap_01`–`gap_03`) vs. partial-interim caveat (`gap_04` + `2022-03-31` expiry -> `expired` on `2022-04-01`) in `src/regagent/temporal/check.py` (`test_temporal.py` + `test_series_data.py`).

### FM-03: Missing cover letters, omitted Chapter I, and corrupted metadata
- **Observed:**
  - Paragraph 1 of RBI cover letters (which holds the circular number, exact issue date, and immediate predecessor citation) is omitted across all 21 KYC Master Circulars (`data/interim/cover_letters.csv`); only 5 of 21 retain the closing tail (`_s002_p0`).
  - Chapter I ("Short Title and Commencement" / Applicability) is omitted across all **10 base 2025 KYC Directions** (`app_hits = 0`).
  - `chapter` holds Roman numerals only and is blank for `78,018 / 104,122` raw chunks (`74,774 / 100,878` deduped; `1,692 / 3,865` inside the RBI KYC slice).
  - `year` contains invalid values (`1912`, `1947`), `NaN` for 267 instruments, and likely statute-title bleed (`2002` on `6184`).
  - Embedded `act_id` dates can drift by ~1 day (`010712` vs `2012-07-02` in cover letters), and source text contains unedited placeholders (e.g., `"notification dated XX, 2025"` in Local Area Banks Credit Facilities).
- **Impact:** Sorting editions by `year` or filtering on `chapter` breaks chronological ordering; retrieval queries asking *"Which Direction applies to entity X?"* cannot match an explicit Chapter I applicability paragraph.
- **Mitigation:**
  - Prohibited `year` and `chapter` from ordering or retrieval logic.
  - Implemented `resolve_edition_date()` in `src/regagent/ingest/slice.py` using trust priority `page_date -> act_id date hint -> bounded year fallback`.
  - Handled omitted Chapter I applicability in golden evaluation via document-level `gold_acts` (see [FM-10](#fm-10-wrong-gold-target-granularity-on-entity_applicability-queries)).

### FM-04: Duplicate twins and cross-entity duplicate Directions (26.4% exact / 34.8% norm)
- **Observed:**
  - Raw `in_rbi_regulations.parquet` contains **61 duplicate `(source_url, title)` instrument pairs** (51 identical twins; 10 diverging in 1%–15% of chunks; 1 identical KYC twin `8127`).
  - On the **final deduplicated canonical table (`3,574` chunks, post-`FM-14`)**, across the **10 base 2025 KYC Directions (`1,972` chunks)**, **26.42%** (`521/1,972`) share an exact `body` across entity types and **34.79%** (`686/1,972`) share a whitespace-normalized `body` (**16.84%** exact / **22.97%** normalized extra redundant copies, `keep="first"`). Across all **12 Directions + Amendments (`1,980` chunks)** the rates are **26.31%** exact / **34.65%** normalized. *(Historical note: an earlier pre-`FM-14` count on `2,192` un-deduplicated chunks reported `39.23%` / `45.67%` because it included `405` intra-instrument parser clones.)* In addition, Vaquill split identical V-CIP clauses differently across instruments (e.g., `REG_RBI_200md` and `REG_RBI_218md` split V-CIP Records & Data Management mid-sentence).
- **Impact:**
  - Deduplicating across entity types would silently erase valid rules for NBFCs, UCBs, ARCs, etc., causing false misses once `entity_type` filters are active.
  - Conversely, embedding raw `body` without `ctx_line` leaves nearly 40% of chunks indistinguishable to a dense retriever when unfiltered.
- **Mitigation:**
  - Deduplicated only same-URL twins in `drop_duplicate_instruments()` (`clean.py`), keeping all per-entity 2025 Directions separate.
  - Embedded `ctx_line + body` as the primary Qdrant collection variant (`regagent_kyc_v1_ctx_body`) and indexed `entity_type` as a keyword payload filter.

---

## 2. Ingestion & PDF Extraction Failures

### FM-05: Missing DPDP Rules 2025 and bilingual Gazette chrome
- **Observed:** `in_central_legislation.parquet` contains central Acts only (yielding `IND_central_22037`, DPDP Act 2023, 74 chunks). **DPDP Rules 2025** were absent from the snapshot. Extracting the official MeitY PDF (`data/raw/dpdp_rules_2025.pdf`, `G.S.R. 846(E)`, dated `2025-11-13`) exposed interleaved Hindi/English Gazette headers and Directorate of Printing footers on every page.
- **Impact:** Leaving raw Gazette headers in rule text pollutes BM25 and dense vectors, while breaking multi-hop KYC × DPDP queries.
- **Mitigation:** Created `src/regagent/ingest/dpdp_rules.py` (`strip_gazette_chrome()` + rule/schedule parser), producing **39 clean statute chunks** (`31` pre-split rule/schedule sections) verified by `tests/unit/test_dpdp_rules.py`. From `3,970` pre-split rows (`3,865` RBI KYC + `74` DPDP Act + `31` DPDP Rules sections, `-3` empty bodies, `+12` `split_body()` parts), pre-dedupe post-split `chunk_slice()` held **3,979 chunks** (`direction_2025`: 2,182, `edition`: 1,604, `statute`: 113 [74 Act + 39 Rules], `interim_circular`: 70, `amendment`: 10) prior to `-405` intra-act deduplication ([FM-14](#fm-14-405-intra-instrument-duplicate-parser-clones)) yielding the **`3,574`-chunk** final parquet.

### FM-06: Parser noise, runaway `ctx_line`, and oversized chunks
- **Observed:** ~4% of raw RBI chunks contain `==> picture ... omitted <==` markers; `ctx_line` reaches up to **3,658 chars** with `[103]` footnote markers and markdown syntax; **523 chunks exceed 3,500 chars** (max **28,896 chars**), risking silent truncation or rejection against Gemini's 2,048-token input cap.
- **Impact:** Unbounded chunks fail embedding calls or drop tail clauses containing key thresholds/exceptions.
- **Mitigation:**
  - `clean_body()` and `clean_ctx_line()` in `src/regagent/ingest/clean.py` strip parser noise, markdown heading/bold tokens, and footnote markers without changing legal wording, capping `ctx_line` at `300` chars.
  - `split_body(max_chars=3000)` in `src/regagent/ingest/chunk.py` splits oversized chunks at paragraph boundaries (`\n\n`) down to `max_len = 2,995` chars while guaranteeing exact text preservation (`tests/unit/test_chunk.py`).
  - `estimate_tokens()` in `src/regagent/ingest/embed.py` enforces an offline token-cap guard prior to API calls.

---

## 3. Embeddings, Tooling & Environment Failures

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

## 4. Initial Golden Audit & Baseline Retrieval Failure Modes

### FM-10: Wrong gold target granularity on `entity_applicability` queries
- **Observed:** Initial golden labels for `ent_01`–`ent_09` pointed to `"Repeal and saving"` chunks because Chapter I Applicability was missing from all 10 base 2025 Directions ([FM-03](#fm-03-missing-cover-letters-omitted-chapter-i-and-corrupted-metadata)). Scoring chunk-level equality meant any retriever returning another valid section of the target Direction scored a false miss.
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
  - Added `scripts/build_golden_refs.py` to generate lightweight committed metadata (`eval/golden/golden_refs.json`, initially 71 chunks on the 64-query draft; `114` refs for the locked 76-query suite: `act_id`, `section_path`, `entity_type`, `body_sha1`, `tokens`) without committing corpus text, plus lexical overlap checks (`<= 0.75`) and taxonomy validation against `configs/slice.yaml`.

### FM-13: Unfiltered BM25 cross-entity leakage (29.2%) vs filtered ceiling (83.9%)
- **Observed:** Running a BM25-only baseline (`mode="bm25"`, `k=10`) on the 31 `expected="answer"` queries in `eval/golden/golden_v1.jsonl` against live `regagent_kyc_v1_ctx_body` revealed two distinct failure modes:

| BM25 Mode | Rank-1 Hit | Recall@5 | Recall@10 | Cross-Entity Leakage (Top-1, n=24) | Per-Type Rank-1 |
|---|---:|---:|---:|---:|---|
| **Unfiltered** (`filters=None`) | 18/31 (**58.1%**) | 67.7% | 71.0% | **7/24 (29.2%)** | `direct_lookup`: 28.6%, `exact_identifier`: 62.5%, `entity_applicability`: 100.0% |
| **Entity + Non-Withdrawn Filtered** | 26/31 (**83.9%**) | 90.3% | 90.3% | 0/24 (0.0%) | `direct_lookup`: 78.6% (11/14), `exact_identifier`: 75.0% (6/8), `entity_applicability`: 100.0% (9/9) |

- **Concrete failure behavior observed:**
  1. **Unfiltered cross-entity & stale leakage:** On 7 of 24 entity-specific queries, top-1 BM25 returned the wrong entity's regulation — e.g., `dl_01` (`commercial_banks`) matched a withdrawn 2014 RRB Master Circular (`REG_RBI_92my30062014fs`), `dl_09` (`urban_cooperative_banks`) matched an NBFC circular (`REG_RBI_108ky...`), and `dl_08`, `dl_11`, `id_03` leaked across entity lines. Two additional queries (`dl_02`, `dl_14`) and two identifier queries (`id_05`, `id_06`) were pulled into stale 2010–2013 circulars.
  2. **Filtered BM25 ceiling & remaining lexical misses:** Applying `entity_type` + `exclude_statuses=["withdrawn"]` eliminates top-1 entity leakage (`0/24`) and pushes Rank-1 to **83.9%** (above the ~80% diagnostic threshold where BM25 alone can mask dense/hybrid gains, driven heavily by `entity_applicability` scoring `9/9 = 100%` at `act_id` level once each entity filter narrows Qdrant to a single current Direction). Even with filters, lexical search still missed **5/31 at Rank-1** (`dl_06`, `dl_07`, `dl_10`, `id_05`, `id_06`), with `dl_07`, `id_05`, and `id_06` failing to appear anywhere in top-10.
- **Next:** Keep unfiltered vs filtered metrics + cross-entity leakage rate in full ablation reports (`eval/retrieval/metrics.py`), verify harder lay paraphrases before locking `golden_v1.jsonl`, and cover temporal, stale/in-force, 2016–2025 gap, KYC×DPDP multi-hop, unanswerable, and injection failure cases.

## 5. Golden Audit & Hybrid Retrieval Ablation Failure Modes

### FM-14: 405 intra-instrument duplicate parser clones
- **Observed:** Vaquill's upstream parser emitted **405** duplicate chunks inside the *same* `act_id` across 29 instruments (either `_d1`/`_d2` copies or mis-parsed low section numbers such as `Section 1`/`5`/`6`/`8`/`9` duplicating canonical text under `Section 71`/`25`/`26`/`48`/`49`/`37`).
- **Impact:** Polluted equivalence lists with bogus sections (`Section 6` vs `Section 26`, etc.) and inflated top-$k$ candidate lists with intra-document clones.
- **Mitigation:** Implemented `dedupe_within_instrument()` in `src/regagent/ingest/chunk.py` (preferring non-`_dN` suffixes and higher canonical section numbers while preserving cross-entity duplicates across the 10 Directions). Canonical slice reduced from `3,979` to **`3,574` chunks** (`0` embedding cache misses), verified by `tests/unit/test_chunk.py`.

### FM-15: DPDP staggered commencement (on or about `2027-05-13`)
- **Observed:** Verified verbatim against `data/raw/dpdp_rules_2025.pdf` Page 1 (`G.S.R. 846(E)`, published `13th November, 2025`, Rule 1(2)–(4)) alongside MeitY Act commencement notification `G.S.R. 843(E)` (`2025-11-13`): while Board/definition provisions (`Rules 1, 2, 17–21`) came into force on `2025-11-13` and `Rule 4` `"one year after the date of publication of this Gazette"` (`2026-11-13`), substantive obligations (`Rule 1(4): "Rules 3, 5 to 16, 22 and 23 shall come into force eighteen months after the date of publication of this Gazette"`, together with `DPDP Act Sections 3–17, 28–34`) commence **on or about `2027-05-13`** (May 13 or 14, 2027 depending on statutory day-counting; we use `2027-05-13` as our operational guard).
- **Impact:** Answering DPDP Rule 6/7 or Section 11/12/33 queries as active law on `as_of: 2026-08-26` is legally false.
- **Mitigation:** Created `knowledge/commencement.yaml`, added `expected_flags: ["not_yet_effective"]` across all 9 pre-commencement DPDP queries (`dl_14`, `id_07`, `id_08`, `kd_01`–`kd_06`), and added 2 post-commencement controls (`tmp_11`, `tmp_12` at `2027-06-01`, `expected_flags: ["future_as_of"]`), enforced in `tests/unit/test_golden.py`.

### FM-16: Missing in-text circular IDs and false `2019` V-CIP premise
- **Observed:** Cover-letter circular numbers (`DBOD.AML.BC.No.12`, `UBD.CO.BPD.(PCB).No.34`, `DOR.AML.REC.74`, `A.P. (DIR Series) No. 87`) do not appear anywhere in `chunks.parquet`, causing `id_05`/`id_06` to get 0% BM25 recall. Separately, RBI did not introduce V-CIP into the 2016 Master Direction until **January 9, 2020** (`DOR.AML.BC.No.27/14.01.001/2019-20`), invalidating `gap_01`'s initial `2019-06-15` V-CIP premise.
- **Impact:** Identifier queries tested unretrievable cover-letter IDs, and `gap_01` tested a non-existent 2019 rule.
- **Mitigation:** Switched `id_03`–`id_06` to verified in-text identifiers (`UBD.BPD (PCB) Cir. No.15 /14.01.062/2013-14`, `Rule 114B`, `Section 11A` of PML Act, `S.O. 3183(E)`), added an automated identifier-in-gold regex check to `tests/unit/test_golden.py`, and rewrote `gap_01` (`2019-06-15`) around the **May 29, 2019 Aadhaar OVD amendment** (`RBI/2018-19/190`).

### FM-17: Split leakage, ambiguous `score_level`, and stale `as_of` dates
- **Observed:** Auditing the initial 64-query draft surfaced four issues: (a) 5 `(dev, heldout)` pairs shared `(act_id, section_path)` gold targets; (b) 4 `all_required` queries (`dl_08`, `dl_12`, `id_01`, `id_02`) collapsed to a single `(act_id, section_path)`; (c) `flag_conflict` mixed verdict semantics with flags; and (d) updating `id_04`–`id_06` to 2025 Directions initially left pre-2025 `as_of` dates (`2022`/`2008`/`2012`), causing Qdrant temporal filters to return `0` hits on `id_06` (`eval/results/ablation_bm25_offline.json`).
- **Impact:** Would corrupt held-out independence, double-count section hits, and falsely penalize filtered retrieval.
- **Mitigation:** Split `Verdict` (`answer | clarify | refuse`) from orthogonal `FlagType` (`stale_source | superseded | not_yet_effective | corpus_gap | future_as_of | entity_scoped`), added explicit `score_level` (`act` vs `section`), expanded the suite from 73 to **76 queries** (`54 dev` / `22 heldout`, adding `clr_06` numeric-divergence held-out clarify, `inj_03` dev indirect injection, and `inj_04` held-out temporal-suppression injection; all 10 types represented in `heldout`), moved `id_02` to `dev` alongside `ent_06` (`all_required` on `nt163`), relabeled `clr_01`–`clr_04` as `entity_scoped` answers with numeric-divergence `clarify` cases (`clr_05`, `clr_06`), added `must_contain` checks (`id_01`–`id_08`) and 4 injection queries, and enforced zero `(dev, heldout)` target leaks in `tests/unit/test_golden.py`.

### FM-18: Unfiltered Dense cross-entity leakage (40.0%) and multi-hop filter trap
- **Observed:** During the dev ablation (`eval/results/ablation_dev.md`, `dev` `n = 45` retrieval-eligible out of 54 dev queries; `n = 35` entity-specified queries), **unfiltered Gemini Dense (`A_dense_gemini`) leaked 14/35 (40.0%)** across entity types at rank 1 — higher than unfiltered Hybrid RRF (10/35 = 28.6%) and unfiltered BM25 (9/35 = 25.7%, identical for `body`-only and `ctx_body`). Inspecting those 14 rank-1 dense leaks against final `chunks.parquet` showed: 0/14 leaked rank-1 Directions held an exact/normalized verbatim twin of the gold chunk, 3/14 gold chunks (`dl_09`, `dl_11`, `id_06`) had a normalized twin in another 2025 Direction, and 4/14 (`dl_11`, `tmp_05`, `kd_02`, `kd_06`) hit a 93.0%–99.7% near-identical entity-substituted parallel section (other leaks matched parallel policy clauses such as Small Accounts or amendment Preambles). Alongside 26.42% exact (34.79% normalized) clones across the 10 deduplicated base Directions, this shared and parallel cross-entity wording likely explains why unfiltered semantic retrieval fails to isolate entities. Conversely, a naive `entity_type = q.entity` filter would exclude DPDP Act/Rules (`["all_regulated_entities"]`) on `kyc_dpdp_multihop` (`kd_01`–`kd_06`) queries.
- **Mitigation:** Filtered retrieval with `entity_type = [q.entity, "all_regulated_entities"]` plus `edition_date_lte` / `exclude_statuses=["withdrawn"]`, eliminating cross-entity leakage under oracle filters (0/35 by construction) and lifting Gemini Dense and Hybrid RRF to 92.2% Recall@5 / 96.7% Recall@10 (oracle upper bound). A deterministic rule-based extractor (`src/regagent/retrieval/extract.py`) closes most of the gap without golden labels—cutting cross-entity leakage from `14/35` (`40.0%` Dense) and `10/35` (`28.6%` Hybrid) down to `3/35` (`8.6%`), reaching `87.8%` Recall@5 / `94.4%` Recall@10 / `0.818` nDCG@10 (`D_hybrid_gemini_extracted`) and beating oracle-filtered BM25 on nDCG@10 (`+0.078`, 95% CI `[+0.003, +0.158]`), while trailing the `92.2%` oracle upper bound by 4.4 percentage points due to three bare `"bank"`/`"retail bank"` queries (`tmp_04`, `tmp_05`, `kd_06`).

### FM-19: Historical edition ties, Repeal crowding, and multi-hop section crowding
- **Observed:** Inside `eval/results/ablation_dev.json`, even filtered Gemini Dense (`92.2%` Recall@5) and Hybrid RRF (`92.2%` Recall@5) fail on three systematic patterns:
  1. **Historical edition tie (`tmp_04` = 0.0 across all 8 non-reranked variants):** `edition_date <= 2015-08-01` leaves all 8 DBOD editions (`2008`–`2015`) eligible; because cover letters were stripped, `2013` (`REG_RBI_94cf...`) outranked `2015` (`REG_RBI_42am...`).
  2. **Topic clauses crowding out `Repeal and saving` (`stl_02`/`stl_03`):** Queries mentioning a repealed topic rank the substantive 2025 topic rule (`Section 40`/`42`) above the generic `Repeal` clause (`Section 73`/`79`).
  3. **Single-hop section crowding (`kd_06` = 0.5 Recall@10):** Five sub-chunks of `REG_RBI_169md Section 41` flooded the top-10 list, pushing DPDP `Section 12` out of top-10.
- **Mitigation:** Implemented deterministic resolution in `src/regagent/temporal/graph.py` (`current_edition`, `eligible_act_ids`, `exclude_superseded_chunks`) and wired `eligible_act_ids` into `src/regagent/retrieval/hybrid.py` (`MatchAny` `act_id` Qdrant pre-filter + safety-net post-filter), restricting `tmp_04` (`commercial_banks`, `as_of=2015-08-01`) from `686` historical RBI candidates (`11` acts) to **`127` eligible RBI chunks (`4` acts**: `114` in `9848` + `13` across `3` consolidated interims under `include_consolidated=True`; `114` strictly under `include_consolidated=False`). Live Qdrant verification passed (`tests/integration/test_tmp04_qdrant.py`, and separate run `eval/results/ablation_dev_temporal.md`): `D_hybrid_gemini_filtered` improved from `92.2%` to **`96.7%` Recall@5** (`98.9%` R@10, `0.867` MRR, `0.891` nDCG@10), fixing both `tmp_04` (`0.0 -> 1.0`) and `stl_03` (`0.0 -> 1.0`), while `A_dense_gemini_filtered` reached `97.8%` R@5 (`100.0%` on both `as_of_temporal` and `stale_status`). Notably, an intermediate strict run (`include_consolidated=False`) dropped `id_03` (`1.0 -> 0.0`, lowering `D_hybrid_gemini_filtered` to `94.4%` R@5) because pre-2016 consolidated interim circulars were excluded; `hybrid.search()` now defaults to `include_consolidated=True` so pre-filtering agrees with `exclude_superseded_chunks()`. Phase 5b LangGraph routing (`src/regagent/agent/tools.py`, `graph.py`) subsequently closed `stl_02` (repeal-clause boost into top-5) and `kd_06` (clause-split RBI×DPDP interleaving into `k=5`) live in Qdrant (`tests/integration/test_phase5b_live.py`).

### FM-20: Off-the-shelf MS-MARCO MiniLM reranker regression (11.1-point R@5 drop)
- **Observed:** Evaluating FlashRank's quantized `ms-marco-MiniLM-L-12-v2` cross-encoder over top-20 Qdrant candidates (`eval/results/ablation_dev.md`, `dev` `n = 45`) lowered Recall@5 across all four tested retrievers:
  - `G_hybrid_gemini_rerank` fell from 92.2% to 81.1% R@5 (−11.1 percentage points, paired 95% CI `[-20.0, -3.3]` percentage points), 96.7% to 88.9% R@10, and `0.845` to `0.793` nDCG@10.
  - Same drop hit Dense (`G_dense_gemini_rerank`: −12.2 percentage points to 80.0% R@5), Qwen3 Hybrid (`G_hybrid_qwen3_rerank`: −6.7 percentage points to 80.0% R@5), and BM25 (`G_bm25_ctx_rerank`: −6.7 percentage points to 78.9% R@5, though BM25 MRR rose `0.704` to `0.751` with `exact_identifier` 83.3% to 100.0% via `id_03`).
  - Per-query inspection (`eval/results/ablation_dev.json` + live Qdrant top-20 inspection) showed **0 query wins**, **6 R@5 regressions** (`dl_09`, `kd_01`, `kd_02`, `kd_04`, `stl_01`, `tmp_10`), and **1 additional R@10 loss** (`stl_02`) alongside three likely explanatory patterns: (a) on `kyc_dpdp_multihop` (`87.5% -> 37.5%` Gemini; `75.0% -> 25.0%` Qwen3; `n = 4` queries), MiniLM put five sub-chunks of one topical RBI section in the top 5 (all 5 top hits on `kd_02` were `REG_RBI_169md Section 27`), likely crowding secondary DPDP hops out of the top 10 (`kd_01`/`kd_02`/`kd_04` R@10 `1.0 -> 0.5`); (b) on `stale_status` (`50.0% -> 25.0%`; `n = 4`), terse `"stand repealed"` notices (`Section 80` on `stl_01`, `Section 73` on `stl_02`) fell completely out of top-10 (`R@10 1.0 -> 0.0`), likely outscored by topical KYC clauses sharing product words; and (c) MS MARCO web-QA domain mismatch appeared to favor neighbor KYC clauses over exact targets (`dl_09 Section 4`, `tmp_10 nt157 Preamble`). Notably, measuring actual FlashRank WordPiece lengths across all `3,574` chunks showed only `5.2%` (`185/3,574`, `median = 285`, `max = 1,271`) exceed the `512`-token cap, and **all 7 regressed gold chunks were `105–395` tokens** (`0/7` truncated). **Scope note:** only one small English MS MARCO cross-encoder (`ms-marco-MiniLM-L-12-v2`) was tested; larger or domain-tuned rerankers may behave differently.
  - Meanwhile, in the `Qwen3-Embedding-0.6B` (`1024d`) vs. `gemini-embedding-001` (`3072d`) bake-off, `D_hybrid_qwen3_filtered` (86.7% R@5 / 94.4% R@10 / `0.807` nDCG@10) gained `+0.067` `ΔnDCG@10` (`cand - base`) over `B_bm25_ctx_filtered` (95% CI `[+0.021, +0.122]`), while `D_hybrid_gemini_filtered` led Qwen3 Hybrid by `+5.6` percentage points R@5 (95% CI `[-0.0, +13.3]` pp; multiple comparisons across 16 variants not corrected) and `+0.038` `ΔnDCG@10` (`95%` CI `[+0.005, +0.076]`). Selection used the same dev split, so the locked 22-query held-out split will decide generalization.
- **Mitigation:** Kept `src/regagent/retrieval/rerank.py` disabled in the default retrieval path; Variant E (LLM contextual prefixes) was not evaluated because expected headroom above 96.7% Recall@10 appeared small relative to Batch API cost and remains untested. Locked `D_hybrid_gemini_filtered` + `B_bm25_ctx_filtered` quota fallback (92.2% R@5 / 96.7% R@10 tie with Dense; Hybrid chosen operationally for exact-match robustness and seamless BM25 fallback, not statistical superiority over Dense alone). Remaining multi-hop/repeal/tie gaps move to Phase 4–5 temporal resolution and sub-query routing.

### FM-21: Stock Presidio India behaviors adapted on 2.2.366, blank-spaCy context, and circular FPs
- **Observed:** Testing stock `presidio-analyzer==2.2.366` with `spacy.blank("en")` against Indian KYC probes and the 3,574-chunk regulatory corpus uncovered five practical mismatches requiring adaptation (alongside two review catches on audit hashing and multi-turn splits):
  1. `spacy.blank("en")` emits empty lemmas `['', ...]`, silently disabling Presidio's `LemmaContextAwareEnhancer`.
  2. Stock `InPanRecognizer` matched pure digits `'9876543210'` and Voter ID `'ABC1234567'` when letters existed later in the text; stock `InGstinRecognizer` checked state codes `01–37` (excluding `38` Ladakh); and stock `InAadhaarRecognizer` bypassed synthetic or 1-digit-mistyped Aadhaar strings (`My Aadhaar is 2345 6789 0123`) when Verhoeff failed.
  3. `PhoneRecognizer(supported_regions=['IN'])` parsed RBI circular strings containing slashes and dots (`163/03.10.042`, `6/21.01.001/94`), while naive `(?![0-9A-Za-z/.-])` lookaheads dropped numbers ending with a sentence period (`.`)—fixing the boundary plus parenthesized/space-hyphen STD formats lifted genuine RBI/MHA helpline matches across `3,574` chunks from `72` to `233` (`28` unique helpline/fax numbers) with `0` circular false positives.
  4. `EmailRecognizer` triggered offline DNS fetches (`publicsuffix.org`) via default `tldextract` configuration.
  5. Direct single-turn regexes were bypassed by zero-width characters (`\u200b`, `\u00ad`), fullwidth ASCII, Devanagari digits, Cyrillic/Greek homoglyphs, Hinglish/Hindi labels, newline Aadhaar wraps, lowercase passports, and Aadhaar splits across consecutive chat turns (`redact_conversation` 2- and 3-turn windows), while unsalted SHA-256 PII digests remain brute-forceable on small Indian phone (`~4B`) and Aadhaar (`~8B`) spaces.
- **Mitigation:** Implemented `src/regagent/guardrails/` (`normalize.py`, `recognizers.py`, `pii.py`) as a structured-identifier guard (`spacy.blank("en")`, pinned `presidio-analyzer==2.2.366` with Verhoeff validated on `InAadhaarRecognizer`; see [docs/pii_guard_eval.md](pii_guard_eval.md)) explicitly separated by domain: **never run on `ingest/` or `retrieval/` corpus pipelines** (`test_corpus_modules_never_import_guardrails`), while using recall-biased detection on user chat, rolling `window=8` user-turn stitching (`_YEAR_4D_RE` deleted so `1987`/`2015` fragments stitch cleanly), `4/4/4` slash Aadhaar, unlabelled `4-4-4` typo shapes, spaced Verhoeff digits, RBI circular preservation, and counts/types-only audits (`REGAGENT_PII_AUDIT_HMAC_KEY` opt-in). On the pre-specified `150`-case benchmark (`eval/guardrails/pii_eval_150.jsonl`), Stock Presidio `2.2.366` scored `82.6% P / 34.2% R / 48.4% F1` (`IN_AADHAAR` `18.2%` R), Pre-Fix `PiiGuard` scored `94.1% P / 85.6% R / 89.6% F1`, and Post-Fix `PiiGuard` scored **`94.6% P / 95.5% R / 95.1% F1`** (`IN_AADHAAR` **`95.6% P / 97.7% R`**, `30/30` Aadhaar formats, `0/25` circular FPs). Verified across `85` unit tests (`test_pii.py`), `24/24` on `v1`, `95.0% P / 82.6% R` on `v2` (`94.7% P / 78.3% R` pre-Option A), and `0` non-phone hits across `3,574` chunks (`233` real helpline hits).

### FM-22: Phase 5b live integration findings (`psycopg` DDL, pre-checkpoint PII leak, stringified closure `Depends`, and `gemini-2.5-flash` `404`)
- **Observed:** End-to-end offline tests and live Docker Qdrant / PostgreSQL 17 / Gemini API verification surfaced four concrete implementation bugs that isolated unit tests alone missed:
  1. **Pre-checkpoint `raw_query` SQL leak (`test_rbac_memo_isolation_zero_leak_sinks_and_fail_closed_guard`):** Passing unredacted `raw_query` into `compiled_graph.invoke()` left raw Aadhaar/PAN substrings in the returned state dictionary and would snapshot plaintext PII into LangGraph step-0 `PostgresSaver` checkpoints before `ingress_guard` ran; similarly, `_resolve_clarification_input()` initially rejected snake-case selections (`commercial_banks`) embedded inside text after PII redaction (`commercial_banks (PAN [IN_PAN_1])`).
  2. **`psycopg` v3 multi-statement DDL error (`PostgresLedgerSink.setup()`):** Running `CREATE TABLE ...; CREATE INDEX ...;` in a single `conn.execute()` raised `psycopg.errors.SyntaxError: cannot insert multiple commands into a prepared statement` against PostgreSQL 17.
  3. **FastAPI stringified nested `Depends` (`from __future__ import annotations`):** Placing `require_caller` as a nested closure inside `create_api_app()` caused `Annotated[CallerRbacContext, Depends(require_caller)]` to fail resolution in FastAPI and return HTTP `422` (`missing query.caller_ctx`) even on valid bearer requests.
  4. **Live Gemini model `404` & DPDP multi-hop keyword stuffing:** Probing `GeminiLlmClient` against the active Gemini API key returned `404 NOT_FOUND` on `gemini-2.5-flash` with an explicit migration error recommending `gemini-3.5-flash-lite`; meanwhile, prefixing synthetic `"rights obligations"` keywords onto the DPDP leg in `tools.py` elevated `Rule 14`/`Section 15` above `IND_central_22037 Section 12` at `k=5`.
- **Mitigation:** Pre-scrub inputs in both `run_agent_query()` and `resume_agent_query()` before `compiled_graph.invoke()` (plus raw-SQL byte inspection assertions across `regagent_audit_ledger`, `checkpoints`, `checkpoint_blobs`, and `checkpoint_writes` in `tests/integration/test_phase5b_live.py`), split `_CREATE_LEDGER_STMTS` into per-statement execution (`postgres.py`), hoisted `require_caller`/`CallerDep` to module level without stringified annotations (`api/app.py`), replaced keyword stuffing with `_extract_dpdp_subquery()` (fixing `kd_06` inside `k=5`), and switched default `llm_model` to `gemini-3.5-flash-lite` (verified live on `kd_06`: `2` verbatim quotes verified, `0` rejected).

### FM-23: Frozen `heldout` E2E findings (`pre-heldout` / `f3e4762`, `n = 22`, zero post-run tuning)
- **Observed:** Single-shot evaluation over the locked `22`-query `heldout` split (`golden_sha256: 46850d428fab268193bbda47fd9aeb99beeb0c0f54a0ff0a50e9ad0bfd31bbc3`, `extracted` no-label metadata, `hybrid`, `k=5`) surfaced four real behaviors compared to tuned `dev` (`dev_det_v3`):
  1. **Live `gemini-3.5-flash-lite` variance at `temperature=0.0` (3 runs):** Verdict accuracy averaged **18/22 (81.8%, 95% Wilson CI 61.5%–92.7%; range 17–19/22, std 0.0455)** with **4 verdicts flipping** across runs (`ent_03`, `ent_07`, `id_08`, `tmp_12`), whereas deterministic temporal flags never flipped (**20/22 = 90.9%, std 0.0, 0 flipped**).
  2. **Deterministic quote gate rejected 3 live Gemini quotes (`ent_07`, `tmp_12` → `refuse`):** When Gemini paraphrased rather than copying exact substrings, `verify_quotes_against_hits()` failed closed (`quote_verification_failed`) rather than emitting ungrounded citations (`12/12 = 100%` of emitted answers remained substring-verified; `14` verified / `3` rejected).
  3. **`not_yet_effective` false positives (`FP=2` on both `dev` and `heldout`):** Because `eligible_act_ids()` always includes DPDP statutes, stray DPDP chunks entering `kept_hits` fired `not_yet_effective` on non-DPDP queries (`tmp_06`, `stl_04` on `heldout`: P=66.7%, R=100.0%, F1=80.0%; `id_06`, `gap_03` on `dev`: P=71.4%, R=100.0%, F1=83.3%).
  4. **False-interrupt rate & missed `clarify`:** Bare-`"bank"` HITL pauses hit **2/20 (10.0%)** on `heldout` (`kyc_dpdp_multihop`), matching `dev` (**5/53 = 9.4%**), and `ent_10` missed the `clarify_scope` regex (`clarify` → `answer` det / `refuse` Gemini).
- **Status:** Recorded honestly without tuning on `heldout` (full JSON/Markdown reports in `eval/results/agent_eval_heldout_*_frozen.{json,md}`). Earlier `dev` root-cause fix (`check.py` stopping `superseded` false positives on in-force 2025 `Repeal and Saving` sections) resolved **11 of 22** `dev` mismatches prior to the `pre-heldout` freeze.

---

## Open Failure-Mitigation Backlog

- **Resolved during v1 live Docker launch (`2026-12-20`):**
  - `uv_build` failed inside `Dockerfile` because `.dockerignore` omitted `README.md` (`pyproject.toml` declares `readme = "README.md"`); fixed via `!README.md` and `COPY README.md ./`.
  - Docker `--env-file .env` passed literal quotes around `GEMINI_API_KEY` (`API_KEY_INVALID`); unquoted `.env` cleanly and passed `REGAGENT_ALLOWED_ORIGINS` for `REGAGENT_API_HOST=0.0.0.0`.
- **Deferred (`v1.1` remaining gates — do not tune on `heldout`):**
  - Calibrate the cross-provider Groq judge against 30–50 hand-labeled `dev` outputs (Cohen's kappa) before enabling `--judge groq` (`0/39` rows labeled in `eval/results/judge_calibration_dev.csv`).
  - Replace static out-of-scope regulator regexes (`_OUT_OF_SCOPE_DOMAIN_PAT`) in `verify.py` with a retrieval-score threshold or small classifier.
  - Distinguish mid-synthesis failure checkpoints (`503` leaving `existing.next` non-empty) from HITL interrupts on `409` responses, and back `demo_daily_limiter` with Postgres rather than in-memory state.
  - *(Addressed in V1.1 Wave 1–2 / full-audit local patches: `not_yet_effective` & `mentions_dpdp_only` scoping in `check.py`, shared pool + LLM circuit breaker + per-`thread_id` locks, pure ASGI 64 KB body limit, post-auth rate limiting, and `missing_authorised_persons_2025` corpus-gap warning. Live Neon `--migrate-tsv` DDL and Render promotion await approval.)*
- **V1.1 Production Audit (`2026-12-28`, `AUD-01`..`AUD-34`):** Full audit findings, severity register, implementation roadmap, and release gates live in [docs/v1.1/FAILURE_REGISTER.md](v1.1/FAILURE_REGISTER.md) and [docs/v1.1/V1.1_ROADMAP.md](v1.1/V1.1_ROADMAP.md).
