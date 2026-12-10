# NOTES: dataset findings and decisions

Last updated: 2026-12-10 (Day 4 complete)

## 1. Source
- Dataset: `vaquill/open-india-law` (Hugging Face, CC BY 4.0, gated)
- File used: `in_rbi_regulations.parquet` (RBI only)
- Snapshot version: `v2026.08` (per `totals.json`, HF commit SHA `58ea6d8b6859f8039ee68dff5af636f787b02463`, last modified `2026-08-26T19:17:34Z`)
- The data is a point-in-time snapshot, not live law. "In force" in this project means "as of the snapshot".
- RBI pages consulted: all 21 Master Circular `source_url` pages (`BS_ViewMasterCirculars.aspx` / `NotificationUser.aspx?Id=8127`) and the full "Circulars Withdrawn" page `https://rbi.org.in/scripts/NotificationUserWithdrawnCircular.aspx`.

## 2. Verified facts
| Item | Value |
|---|---|
| Raw instruments / chunks | 2,640 / 104,122 |
| After dedupe | 2,579 / 100,878 |
| `act_status` values | `in_force` only (all 2,640 instruments) |
| Header parsed | 100% of chunks |
| `ctx_line` present | 95.4% of chunks (cleaned and capped at 300 chars) |
| "Updated as on" date present | 6.9% of chunks (2025 Directions only) |
| Circular reference present | 32.2% of chunks |
| `year` missing after sanitising | 4.7% of chunks |
| Chunk text length | median ~1,364 chars, p95 ~1,951, max 28,896 |
| Chunks under 300 chars | ~2% |
| Chunks over 3,500 chars | 523 |
| Parser noise (`==> picture ... omitted <==`) | ~4% of chunks |
| Title buckets | master circular 1,296; other 1,033; Directions 2025+ 249; master direction 62 |

## 3. Schema notes
- Rows are chunks. `act_id` is the instrument key; `chunk_id` ends in `_s<section>_<n>`.
- `text` = 2-line header + blank line + body.
  - Line 1: `Act: <title> (<ref>) | India | Regulatory | In Force`
  - Line 2 (`ctx_line`): chapter and section lead-in, median 111 chars, p75 155, max 3,658 before cleaning. Often cut mid-word; contains markup and footnote noise.
- No effective date, issue date or supersession field.
- `chapter` holds only Roman numerals and is blank for ~1,735 chunks. **Do not use it for logic.**
- `year` is unreliable: out-of-range values (1912, 1947), NaN for 267 instruments, and at least one case (`6184`) where it seems to pick up the statute year from the title (2002) instead of the circular date (suspected, not confirmed). Do not use it to order editions.
- `acts_referenced` is non-empty for ~36% of chunks (untested as an edge source).
- `mirror_url` points to a per-instrument PDF.
- **`act_id` is the lowercase RBI PDF filename** (verified for `8127`: `31UBM010713F.PDF` becomes `REG_RBI_31ubm010713f`). It embeds `<circular no><dept letters><ddmmyy|ddmmyyyy><suffix>` where present. The date token can be off by about a day (`010712` for the UBD 2012 edition, which the 2013 cover letter dates July 2, 2012). Hash-style IDs carry no date.

## 4. Findings
1. **Every instrument is flagged `in_force`, including legacy Master Circulars.** Status cannot be taken from the dataset.
2. **The corpus holds multiple editions of the same Master Circular**, all flagged `in_force`. 200 Master Circular titles (normalised) have more than one edition, covering 1,007 instruments (~39% of 2,579), with a maximum of 16 editions. Grouping is by title and not individually verified.
3. **Title grouping alone over-counts.** "Auction of Government of India dated securities" (24 entries) is separate notices, not editions. Restrict edition logic to titles starting with "master circular".
4. **Stale status inside the text itself.** One chunk in the remittances Master Circular says it will stand withdrawn on July 1, 2013, yet the instrument is flagged `in_force`. (The chunk sits in the dropped copy of a twin pair, so it is also in the raw data.)
5. **Repeal clauses in the 2025 Directions are generic.** They repeal existing instructions on a topic for an entity type and cite the consolidation circular, not the replaced documents. Staged repeal exists (RRB AIF annex).
6. **The data contains its own errors**, e.g. "notification dated XX, 2025" (Local Area Banks, Credit Facilities).
7. **Loose regex hits for "repeal/supersession" are mostly noise** (annexes, tables of contents). Do not quote counts from them.
8. **Dedupe:** 61 instruments dropped as same `source_url` + `title` twins. All 61 have a kept twin with the same chunk count. 51 pairs have identical text; 10 differ in 1–15% of chunks (changed chunks equal in number on both sides). None of the 10 is KYC. The one KYC twin (`8127`, 43 chunks) is identical. The keep rule is unresolved for non-KYC pairs and out of scope.
9. **The KYC slice is 51 instruments and 3,865 chunks** (by title reading): 21 Master Circulars (1,603 chunks), 18 interim circulars (70), 10 base 2025 Directions (2,182), 2 Amendment Directions (10).
10. **Four department series of Master Circulars** (assigned by counting department codes across each instrument's chunks, a heuristic): `banks_dbod` 8 editions (2008-2015), `nbfc_dnbs` 7 (2009-2015), `ucb_ubd` 5 (2010-2014), `rrb_rpcd` 1 (2014). Mixed cases: `9848` (DBOD and RPCD) and `5083` (DNBS and DBOD).
11. **Annex evidence is weak.** DBOD editions 2010-2015 each list the same two earlier Master Circulars (July 2008 and July 2009) in an annex. None names its immediate predecessor. `5783` is the only edition whose annex names earlier editions. No Master Circular rows were found in NBFC, UBD or RPCD annexes (format unverified). The annex probes for `5134`, `7367` and `7400` were inconclusive.
12. **Cover letters & in-text coverage cutoffs:** Paragraph 1 of the RBI cover letters (circular ref, date, and predecessor citation) is omitted from the dataset text across all 21 Master Circulars; only 5 of 21 (`4354`, `5134`, `7361`, `9074`, `5835`) retain the cover-letter closing (`_s002_p0`, `"Yours faithfully..."`). In-text coverage cutoffs ("consolidates ... up to June 30, YYYY") exist for `4354` (2008), `5134` (2009), `5783` (2010), `7361` (2012), `9074` (2014).
13. **11 of 17 consecutive Master Circular edges are now page-verified** from RBI's own pages: all 7 `banks_dbod` edges (`4354 -> ... -> 9848`) and all 4 `ucb_ubd` edges (`5835 -> ... -> 8982`) explicitly cite their immediate predecessor in their RBI page cover letter. The 6 `nbfc_dnbs` cover letters use generic wording without citing the prior circular number and remain `series_convention` (`verified: false`). Note also `9848` (2015, DBR) is addressed to Scheduled Commercial Banks, RRBs, AIFIs, LABs, UCBs, and StCBs/CCBs—absorbing the DBOD, RPCD, and UBD lines.
14. **No 2016 KYC Master Direction in the corpus**, but RBI's "Circulars Withdrawn" page lists it (circular `DBR.AML.BC.No.81/14.01.001/2015-16`, updated through November 6, 2024) together with KYC amendments from 2024 and 2025, all as withdrawn. The dataset therefore lacks the 2016-2025 KYC chain. Only two small KYC circulars (late 2016 and what looks like 2022) fall between the 2015 editions and the 2025 Directions.
15. **All 21 KYC Master Circulars (2008–2015) appear on RBI's "Circulars Withdrawn" page**, alongside recent annual Master Circular editions (2024 and 2025). Its "Date" column is the circular's own date, not the withdrawal date.
16. **The 2025 Directions are near-duplicates across entity types** (matching paragraphs in the LAB/Rural Co-op and Commercial Banks/NBFC Directions). Their IDs look like RBI circular numbers (confirmed for `316` Rural Co-ops and `377` ARCs only). The AIFI and Rural Co-op KYC Directions appear both as updated base Directions and as separate Amendment Directions.
17. **16 of 18 interim circulars carry no department tag** and need manual assignment to an edition.

## 5. Hypotheses (NOT verified, do not state as fact)
- An annual Master Circular replaces the previous edition in the same department series. Supported for recent years by the RBI withdrawn list and by `8127`, but not confirmed for 2008-2015 KYC editions.
- `9848` (2015, mixed DBOD and RPCD) absorbed the 2014 DBOD edition and the RPCD edition.
- `5083` is the first NBFC edition.
- Each pre-2016 series maps to the 2025 Direction for the same entity type (n:m, low confidence).
- An interim circular issued between two editions is consolidated into the next edition of its series.
- RBI ID ordering is roughly chronological (4 of 33 steps go backwards against the act_id date).

## 6. Completed checks
- [x] Cell M: cover-letter extraction for all 21 Master Circulars ([data/interim/cover_letters.csv](data/interim/cover_letters.csv)). Result: cover-letter paragraph 1 (ref/date/predecessor citation) is missing from dataset text across all 21 MCs; only 5 (`4354`, `5134`, `7361`, `9074`, `5835`) retain the closing tail (`_s002_p0`).
- [x] Open RBI's "Circulars Withdrawn" page and search for "Know Your Customer" and "Master Circular". Result: **all 21** 2008–2015 KYC Master Circulars are listed as withdrawn on `NotificationUserWithdrawnCircular.aspx` (89 KYC matches, 791 Master Circular matches across the page). Recorded as `status_source` in `knowledge/series.yaml`.
- [x] Open `source_url` for all 21 editions (`9848`, `9081`, `9914`, `5083`, `4354`, etc.). Result: retrieved exact RBI circular refs and page dates for all 21 editions; page-verified all 7 `banks_dbod` edges and all 4 `ucb_ubd` edges (11/17 consecutive edges). NBFC cover letters (`nbfc_dnbs`) are generic and do not name the prior circular.
- [x] Strict repeal-clause count and parse rate for the 2025 Directions. Result: across 246 `Directions, 2025` instruments in cleaned `df`, 309 chunks across 224 instruments match the strict repeal clause; `topic` + `entity` parse rate is **84.79%** (262/309), circular `ref` parse rate is **77.35%** (239/309).
- [x] Share of duplicate chunk text inside the 2025 KYC Directions. Result: across 12 instruments (2,192 chunks), **39.23%** share an exact duplicate `body` (`keep=False`), **45.67%** share a whitespace-normalized `body`, and **24.82%** are extra redundant copies (`keep='first'`).
- [x] Snapshot version number (section 1). Result: `v2026.08` (`totals.json`, SHA `58ea6d8b6859f8039ee68dff5af636f787b02463`, last modified `2026-08-26T19:17:34Z`).
- [x] Which legislation file holds the DPDP Act 2023, and whether the DPDP Rules 2025 are in the snapshot. Result: DPDP Act 2023 is in `in_central_legislation.parquet` (`IND_central_22037`, `The Digital Personal Data Protection Act, 2023.`, `year: 2023.0`, `act_status: in_force`). **DPDP Rules 2025 are NOT in the snapshot** (`in_central_legislation.parquet` contains Acts only, and there is no MeitY regulations parquet in `vaquill/open-india-law`).

- [x] Day 2 ingestion & canonical chunking (`configs/slice.yaml`, `src/regagent/ingest/dpdp_rules.py`, `slice.py`, `chunk.py`). Result: `data/interim/chunks.parquet` holds **3,979 chunks** (`direction_2025`: 2,182, `edition`: 1,604, `statute`: 113 [74 DPDP Act + 39 DPDP Rules 2025 from `G.S.R. 846(E)`], `interim_circular`: 70, `amendment`: 10); max chunk length **2,995 chars** (`max_chars=3000`); deterministic UUID5 IDs verified in `tests/unit/test_chunk.py` and `test_dpdp_rules.py`.
- [x] Day 3 Qdrant setup & dual-vector indexing (`docker-compose.yml` Qdrant `v1.17.1`, `store.py`, `embed.py`, `index.py`, `hybrid.py`). Result: `regagent_kyc_v1_ctx_body` indexed with all **3,979** points (`bm25` via `Qdrant/bm25` + `dense_qwen3` 1024d via Colab T4 `03_qwen3_embeddings_colab.ipynb`); Gemini `gemini-embedding-001` (3072d) cached at **2,880 / 3,979** chunks (1,099 remaining after free-tier daily cap).
- [x] Day 4 golden set Part 1 & audit fixes (`eval/golden/golden_v1.jsonl`, `eval/golden/golden_refs.json`, `scripts/build_golden_refs.py`, `tests/unit/test_golden.py`). Result: **32 queries** (`14` `direct_lookup`, `8` `exact_identifier`, `10` `entity_applicability` including `ent_10` as `clarify`), `gold_acts` for omitted Chapter I applicability (`app_hits=0` across all 10 base 2025 Directions), `answer_facts` verified, split V-CIP chunks added for `REG_RBI_200md`/`218md`, CI-safe `golden_refs.json` (`71` chunks), and **32/32 unit tests + `ruff` passing**.
- [x] Day 4 BM25-only (`mode="bm25"`, `k=10`) baseline on `regagent_kyc_v1_ctx_body` (31 answerable queries). Result: **Unfiltered BM25** = `58.1%` Rank-1 (`18/31`), `67.7%` Recall@5, `71.0%` Recall@10, **`29.2%` (`7/24`) cross-entity leakage**; **Entity + Non-Withdrawn Filtered BM25** = **`83.9%` Rank-1** (`26/31`), **`90.3%` Recall@5**, **`90.3%` Recall@10**, **`0.0%` (`0/24`) cross-entity leakage** (`direct_lookup` 78.6%, `exact_identifier` 75.0%, `entity_applicability` 100.0%; misses at Rank-1: `dl_06`, `dl_07`, `dl_10`, `id_05`, `id_06`).
- [x] Failure log & repository documentation (`docs/failure_modes.md` covering `FM-01`–`FM-13`, `README.md`).

## 7. Decisions
- Slice: KYC/AML family (pre-2016 Master Circular series, interim circulars, 2025 Directions and Amendments). Satellite: DPDP Act 2023 (`IND_central_22037`) + DPDP Rules 2025 (`IN_MEITY_DPDP_RULES_2025`, `2025-11-13`, `pypdf` extraction). Outsourcing and digital lending dropped.
- Cleaning lives in `src/regagent/ingest/clean.py`, tested in `tests/unit/test_clean.py`. The original `text` column is kept for rebuilding ablation variants.
- Supersession graph lives in `knowledge/series.yaml` (frozen at 51 instruments, 48 edges): ordered editions per series plus edges carrying `basis` (`annex_named`, `series_convention` or `page_verified`), `verified`, `evidence`, and `status_source`. Unverified edges stay labelled as inferred. "In force as of D" uses the latest edition on or before D, under the stated convention.
- Links from old series to the 2025 Directions are `succeeded_by_consolidation`, low confidence, by entity type.
- Treat the act_id date as a hint (about a day); prefer the page date once verified (`resolve_edition_date` priority: `page_date -> id_date -> bounded year`).
- `year` and `chapter` are not used in retrieval logic.
- Dense embedding strategy (1 GB host RAM constraint + bake-off): store dual named dense vectors (`dense` / `gemini-embedding-001` 3072d cached to parquet with `tenacity` backoff & offline token-cap guard + `dense_qwen3` / `Qwen3-Embedding-0.6B` 1024d precomputed on Colab T4) alongside server-side `Qdrant/bm25` (RRF fusion) in `regagent_kyc_v1_ctx_body` (`ctx_line + body`).
- Golden eval scoring rules (`schemas.py`): score `entity_applicability` at `act_id` level via `gold_acts` (Chapter I omitted in source), encode `gold_mode` (`any_of` vs `all_required`), require `answer_facts` in gold text, validate entity names against `configs/slice.yaml`, and enforce completeness on entity-agnostic `equivalents` via normalized SHA-1 + `rapidfuzz >= 95.0`.
- Do not claim "compliant". Use "DPDP-aware".

## 8. Known failure modes documented in [`docs/failure_modes.md`](docs/failure_modes.md) (`FM-01`–`FM-13`)
- Dataset status flag is stale (all `in_force`), and RBI marks recent annual editions as withdrawn (`FM-01`).
- The corpus lacks the 2016-2025 KYC chain (2016 Master Direction and its amendments). Questions about that period must be flagged, not answered from the 2015 editions (`FM-02`).
- Cover letters and Chapter I Applicability (`app_hits=0` on all 10 base 2025 Directions) are omitted from the dataset text; `year`/`chapter` and `"XX, 2025"` typos make raw metadata unreliable (`FM-03`).
- Duplicate instruments (10 non-KYC twins differ in content), 39.23%–45.67% cross-entity duplicate Directions, and V-CIP mid-sentence splits in `REG_RBI_200md`/`218md` (`FM-04`, `FM-11`).
- DPDP Rules 2025 absent from snapshot and required bilingual Gazette PDF chrome removal (`FM-05`).
- Parser noise (`==> picture omitted <==`), noisy `ctx_line` (up to 3,658 chars), and 523 chunks >3,500 chars (`FM-06`).
- Infrastructure & retrieval diagnostics: Gemini free-tier daily cap (`2,880/3,979` cached), Colab `pip` resolver warnings, Windows sandbox Qdrant/git lock boundaries, circular local-only golden tests, and **29.2% unfiltered BM25 cross-entity leakage** vs **83.9% entity-filtered BM25 ceiling** (`FM-07`–`FM-13`).