# NOTES: dataset findings and decisions

Last updated: 2026-12-08

## 1. Source
- Dataset: `vaquill/open-india-law` (Hugging Face, CC BY 4.0, gated)
- File used: `in_rbi_regulations.parquet` (RBI only)
- Snapshot version: TODO (record the exact version from the dataset card)
- The data is a point-in-time snapshot, not live law. "In force" in this project means "as of the snapshot".

## 2. Verified facts
| Item | Value |
|---|---|
| Raw instruments / chunks | 2,640 / 104,122 |
| After dedupe | 2,579 / 100,878 |
| `act_status` values | `in_force` only (all 2,640 instruments) |
| Header parsed | 100% of chunks |
| `ctx_line` present | 95.4% of chunks |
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
  - Line 2 (`ctx_line`): chapter and section lead-in, roughly 150 chars (median 111, p75 155) but max 3,658. Often cut mid-word, sometimes a clean heading, and contains markup noise.
- There is no effective date, issue date or supersession field.
- `chapter` holds only Roman numerals and is blank for ~1,735 chunks. **Do not use it for logic.** Chapter names appear only in the text.
- `year` is unreliable: out-of-range values (e.g. 1912, 1947) and NaN for 267 instruments. Do not use it to order editions.
- `acts_referenced` is non-empty for ~36% of chunks (possible cheap cross-reference source, untested).
- `mirror_url` points to a per-instrument PDF.

## 4. Findings
1. **Every instrument is flagged `in_force`, including legacy Master Circulars.** Status cannot be taken from the dataset.
2. **The corpus holds multiple editions of the same Master Circular**, all flagged `in_force`. Example: "Master Circular - Guarantees and Co-acceptances" has 16 editions. At most one can be current.
3. **Title grouping alone over-counts.** The largest "multi-edition" title ("Auction of Government of India dated securities", 24 entries) is separate notices, not editions. Restrict edition logic to titles starting with "master circular".
4. **Repeal clauses in the 2025 Directions are generic.** They repeal "existing Directions, instructions, and guidelines relating to <topic> as applicable to <entity>" and cite the consolidation circular, not the replaced documents. Staged repeal exists (e.g. the RRB AIF annex: old circulars continue until an effective date).
5. **The data contains its own errors**, e.g. a clause saying "notification dated XX, 2025" (Local Area Banks, Credit Facilities).
6. **Regex hits for "repeal/supersession" are mostly noise** (annexes, tables of contents). Counts from loose regex must not be quoted.
7. **Dedupe:** 61 instruments dropped as same `source_url` + `title` twins. All 61 have a kept twin with the same chunk count. 10 of 61 pairs differ in text. See section 6, Cell C.
8. **KYC family structure:** several parallel Master Circular series for 2008-2015 (banks; NBFCs; an RRB/StCB/CCB edition; variant titles), plus one 2025 Direction per entity type (commercial banks, payments banks, SFBs, LABs, RRBs, UCBs, rural co-ops, AIFIs, NBFCs, ARCs) and small Amendment Directions. No 2016 KYC Master Direction appeared in the title table (pending the check in Cell D).

## 5. Hypotheses (NOT verified, do not state as fact)
- RBI ID in `source_url` rises with publication date, so it can order editions. Confirm against dates in the text.
- Each pre-2016 KYC series maps to the 2025 Direction for the same entity type.
- The 2015-to-2025 gap means the corpus lacks the 2016 KYC Master Direction, so the final link is "superseded via consolidation" rather than a direct edge.
- 2025 per-entity KYC Directions contain near-duplicate text (affects top-k crowding and gold labels).

## 6. Pending checks
- [ ] Cell C: what differs in the 10 twin pairs (keep rule is arbitrary until known). Result: TODO
- [ ] Cell D: dated KYC edition table; does any 2016 Master Direction exist? Result: TODO
- [ ] Cell E: Master Circular titles with >1 edition, instrument count, max editions. Result: TODO
- [ ] Strict repeal clause count and parse rate. Result: TODO
- [ ] What RBI's own page says about the oldest KYC edition (open its `source_url`). Result: TODO
- [ ] Duplicate-text share inside the 2025 KYC Directions. Result: TODO

## 7. Decisions
- Slice: KYC/AML family (pre-2016 Master Circular series + 2025 Directions). Satellite: DPDP Act 2023 from the legislation file. Outsourcing and digital lending dropped (digital lending is one instrument).
- Cleaning lives in `src/regagent/ingest/clean.py`, tested in `tests/unit/test_clean.py`. The original `text` column is kept for rebuilding ablation variants.
- Supersession graph: hand-built at series level in `knowledge/series.yaml`, about 30 consecutive-edition edges, each with an evidence note. At least one third verified against the RBI `source_url` page.
- `year` and `chapter` are not used in retrieval logic.
- Do not claim "compliant". Use "DPDP-aware".

## 8. Known failure modes to document in `docs/failure_modes.md`
- Dataset status flag is stale (all `in_force`).
- Placeholder text in source ("XX, 2025").
- Parser noise and truncated `ctx_line`.
- Duplicate instruments and near-duplicate per-entity Directions.
