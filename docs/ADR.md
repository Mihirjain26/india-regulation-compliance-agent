# Architecture Decision Records (ADRs)

> Architecture Decision Records for `regagent` covering all implemented subsystems across **Phases 1–4** (`2026-12-14`: Corpus Forensics, Ingestion & Chunking, Qdrant Store & Embeddings, Pre-Filtering & Hybrid Retrieval, Deterministic Temporal & Commencement Engine, Presidio India PII Guard, Evaluation Harness, and Evidence Reporting). Each record documents **what was chosen**, **why**, **which alternatives were considered**, and **why those alternatives were rejected** — grounded in current source code, `240` passing offline `pytest` unit tests (with `tests/integration/test_tmp04_qdrant.py` gated on running Docker Qdrant), and measured benchmarks (`eval/results/ablation_dev.md`, `eval/results/ablation_dev_temporal.md`, `docs/pii_guard_eval.md`).
>
> *(Remaining targets — FastMCP RBAC Server, LangGraph Multi-Hop Router, Citation Gate, and Cross-Provider E2E Judge — are listed in §7 as architectural targets not yet implemented in code.)*

---

## Decision Index

| ID | Area | Chosen Design | Primary Alternative(s) Rejected | Core Reason |
|---|---|---|---|---|
| **ADR-01** | Corpus Scope | Canonical `51` RBI KYC instruments + `2` DPDP statutes (`3,574` chunks) | Full `2,640`-instrument RBI corpus (`100,878` chunks); long-context prompting | Isolate KYC/privacy provenance; enable exact citations, RBAC & entity filtering |
| **ADR-02** | Temporal Truth | Hand-audited `knowledge/series.yaml` (`48` edges) + `withdrawn_evidence.md` | Trusting upstream `act_status`; regex annex parsing; Neo4j | `100%` of `2,640` RBI instruments say `in_force` incl. all `21` withdrawn MCs (`FM-01`) |
| **ADR-03** | DPDP Rules & Schedule | Direct MeitY PDF parser (`dpdp_rules.py`, `pypdf`) + `commencement.yaml` | Omitting Rules (`absent` in snapshot); OCR/VLM PDF parsers | Snapshot lacks Rules; Gazette regex yields `39` exact chunks & flags `~2027-05-13` gate |
| **ADR-04** | Date Provenance | `resolve_edition_date()` (`page_date -> id_date -> bounded year`) | Sorting by upstream `year` or `chapter` | Corrupt values (`1912`, `1947`, `267` NaNs, statute bleed, `~1,735` blank chapters) |
| **ADR-05** | Deduplication | Dedupe URL twins (`clean.py`) & intra-instrument clones (`-405`), keep cross-entity | Global cross-corpus exact/norm hash dedupe | Global dedupe erases valid NBFC/UCB/ARC rules needed under entity pre-filtering |
| **ADR-06** | Chunking | Paragraph-preserving split (`max_chars=3000`, `split_body()`) + raw `text` kept | Fixed token windows; semantic clustering; merging sections | Preserves verbatim legal wording & avoids `>2,048`-token Gemini API errors (`523` >3,500 chars) |
| **ADR-07** | Chunk Identity | Deterministic UUIDv5 (`make_chunk_id` over identity SHA-256) | Random UUID4; row index; mutable `source_chunk_id` | Repeatable idempotent Qdrant upserts + split part uniqueness without drift |
| **ADR-08** | Text Representation | `regagent_kyc_v1_ctx_body` primary (`ctx_line + body`) + `_body` baseline; Variant E deferred | Plain `body` only; LLM contextual prefixes (Variant E) | `ctx_line[:300]` adds section context at zero API cost (`96.7%` R@10 already reached) |
| **ADR-09** | Vector Store | Self-hosted Docker `Qdrant v1.17.1` with named dense + IDF sparse slots | ChromaDB; FAISS; `pgvector`; external managed vector SaaS | Single-collection dense (`Gemini`/`Qwen3`) + `Qdrant/bm25` RRF + `7` indexed payload fields |
| **ADR-10** | Embedding Model | Primary `gemini-embedding-001` (`3072d`); Colab-cached `Qwen3-0.6B` (`1024d`) benchmarked | Open-weights Qwen3-0.6B in live app; `768d` only; OpenAI embeddings | Qwen3 exceeds `1` GB host RAM ceiling at query time and trailed Gemini (`86.7%` vs `92.2%` R@5) |
| **ADR-11** | API Resilience | Content-hash Parquet caches + `1800` token guard + `tenacity` + BM25 fallback | Uncached live embedding; raw sleep loops; dropping Gemini | Daily free-tier quota capped at `2,880/3,979` (`FM-07`); SHA-256 cache gave zero re-cost on `-405` dedupe |
| **ADR-12** | Payload Filtering | `7` Qdrant indexes + `[entity, "all_regulated_entities"]` filter list | Strict `entity == q.entity`; separate per-entity collections | Naive equality drops DPDP statutes (`["all_regulated_entities"]`) on multi-hop (`FM-18`) |
| **ADR-13** | Retrieval Mode Lock | `D_hybrid_gemini_filtered` primary + `B_bm25_ctx_filtered` fallback | Dense-only (`A_dense_gemini_filtered`); BM25-only | Ties Dense at `92.2%` R@5; locked operationally for exact-code robustness & BM25 fallback |
| **ADR-14** | Filter Extraction | Deterministic regex + alias `extract.py` (`87.8%` R@5, `8.6%` leak) built in Phase 3 | Reporting only `0%` oracle filter numbers; premature LLM router | Measures realistic non-oracle retrieval today (`4.4` pp below oracle ceiling) |
| **ADR-15** | Reranking | Built & benchmarked FlashRank `ms-marco-MiniLM-L-12-v2`, then **disabled** | Shipping reranker unmeasured; heavy PyTorch BGE/Cohere rerankers | Degraded all `4` retrievers (`-11.1` pp R@5 Hybrid; `0` wins vs `6` R@5 + `1` R@10 loss) (`FM-20`) |
| **ADR-16** | Golden Benchmark | Locked `76`-query (`54 dev / 22 heldout`), orthogonal `Verdict` + `FlagType`, zero target overlap | Unaudited `32`/`64`-query drafts; synthetic LLM Q&A; chunk-ID scoring | Exposed applicability chunk-ID traps, `5` split leaks, `9` pre-commencement DPDP traps (`FM-10`..`FM-17`) |
| **ADR-17** | Eval & CI Hygiene | Paired bootstrap (`2,000`), leakage metric (`n=35`), CI-safe `golden_refs.json` (`114` refs) | Unpaired point estimates; skipping tests in CI; committing gated data | Small `n=45` needs paired CIs; SHA-1 ref file verifies facts without redistributing gated corpus |
| **ADR-18** | Toolchain & Hygiene | `Python 3.12`, `uv`, `Pydantic v2`, `ruff`, `240` unit tests, `integration` marker | `pip`/`requirements.txt`, LangChain wrapper bloat, cloud DB upfront | Deterministic builds, strict config validation, clean CI unit/live separation |
| **ADR-19** | Evidence Reporting | Audit-synced repo docs (`README.md`, `NOTES.md`, `failure_modes.md`) & benchmark graphics | Hand-drawn unverified claims; stale pre-dedupe figures | Enforces strict JSON/token parity, built-vs-planned clarity & zero broken links |
| **ADR-20** | Temporal Engine | `TemporalGraph` (`eligible_act_ids`, `expired`, `status_verified` vs `successor_verified`), clock-injected `check_temporal()`, wired into `hybrid.search()` | Frozen snapshot `as_of`; unanchored prefix match; conflating `verified`; post-filter-only `tmp_04` | Separates `beyond_snapshot` vs `future_as_of`, fixes `2016-02-25` & `2022-03-31` boundaries, pre-filters `tmp_04` in Qdrant |
| **ADR-21** | Presidio PII Guard | Offline `presidio==2.2.366` guard strictly on user/memory/output inputs, recall-biased `4/4/4` slashes & typos, rolling buffer w/o year-skip, Stock Presidio baseline table | Single policy over corpus+chat; `en_core_web_lg` (`>500` MB); chasing `4+`-turn evasion | Stops accidental disclosure cleanly (`95.5%` R vs Stock Presidio `34.2%` R across `150` cases; `0` FPs on `25` circular traps) |

---

## 1. Corpus Scope, Temporal Provenance & Domain Modeling

### ADR-01: Scoped KYC/AML + DPDP Slice (`3,574` Chunks) vs. Full `2,640`-Instrument Corpus or Long-Context Prompting
- **Choice:** Restrict the canonical slice (`configs/slice.yaml`) to **51 RBI KYC/AML instruments** (`21` pre-2016 Master Circulars, `18` interim circulars, `10` base 2025 Directions, `2` Amendment Directions) plus **2 data-privacy statutes** (`IND_central_22037` DPDP Act 2023 + `IN_MEITY_DPDP_RULES_2025` DPDP Rules 2025), totaling **`3,574` deduplicated chunks** (`3.50M` body chars / `3.97M` with `ctx_line`, roughly `0.7M–1.0M` tokens). Dropped Digital Lending and IT Outsourcing.
- **Why:**
  1. **Verifiable ground truth:** Auditing and page-verifying withdrawal status and supersession edges across all `2,579` deduplicated RBI instruments is unfeasible for a solo portfolio project; scoping to `51` KYC instruments enabled checking all `21` Master Circular entries against RBI's official Withdrawn page ([knowledge/withdrawn_evidence.md](../knowledge/withdrawn_evidence.md)).
  2. **Cross-domain realism:** KYC recordkeeping, V-CIP storage in India, and breach/consent duties intersect directly with the DPDP Act/Rules, creating genuine multi-hop regulatory queries.
- **Alternatives & Why Not:**
  - *Alternative A — Indexing all `100,878` deduplicated RBI chunks:* Multiplies Gemini free-tier embedding quota wait time (`~25x`), prevents manual provenance verification, and injects unrelated noise (e.g., Sovereign Gold Bonds / government securities auctions) that obscures evaluation signals.
  - *Alternative B — Stuffing all `~0.7M–1.0M` tokens into a 1M–2M context LLM prompt (no RAG):* Fits in frontier context windows, **rejected for 4 engineering reasons**: (i) `26.42%` exact (`34.79%` normalized) identical clauses across the `10` base Directions still collide without `entity_type` isolation; (ii) long-context attention does not fix upstream `act_status: in_force` labels (`FM-01`); (iii) chunk retrieval supports deterministic `(act_id, section_path)` substring quote checks and explicit `corpus_gap` refusal; and (iv) payload indexes support `min_role` access control and incremental circular updates.

### ADR-02: Explicit Curated Graph (`knowledge/series.yaml`, `48` Edges) vs. Trusting Upstream `act_status` or Auto-Parsing Annexes
- **Choice:** Ignore upstream `act_status` completely; maintain a curated `knowledge/series.yaml` covering all `51` RBI KYC instruments and `48` directed edges (`superseded_by`, `consolidated_into`, `succeeded_by_consolidation`, `amended_by`, `aligned_with_dbr`), backed by [knowledge/withdrawn_evidence.md](../knowledge/withdrawn_evidence.md) and [knowledge/evidence/9848.md](../knowledge/evidence/9848.md). Every edge records `basis` (`cover_letter`, `annex_named`, `repeal_clause`, `applicability_scope`, or `series_convention`), `verified: true/false` (`22` `true` / `26` `false`; strictly `true` only on explicit `cover_letter`/`annex_named`), and `status_source`, while `TemporalGraph` separates `status_verified` from `successor_verified`.
- **Why:** In `in_rbi_regulations.parquet`, **100% of `2,640` instruments** carry `act_status: in_force` — including `21/21` pre-2016 KYC Master Circulars listed on RBI's Withdrawn portal (`NotificationUserWithdrawnCircular.aspx`) and even a remittances circular whose text states it stands withdrawn on July 1, 2013 (`FM-01`). Upstream parser scraping also omitted Paragraph 1 of cover letters across all `21` Master Circulars (`FM-03`).
- **Alternatives & Why Not:**
  - *Alternative A — Using upstream `act_status`:* Serves repealed 2008–2015 Master Circulars as current 2026 law (`FM-01`).
  - *Alternative B — Automated regex extraction of supersession edges from annex tables or 2025 repeal clauses:* Empirical checks (`NOTES.md` §4 & §6) proved `banks_dbod` annexes repeat only two 2008/2009 circulars without naming immediate predecessors, NBFC/UBD/RPCD annexes yield zero MC links, and 2025 repeal clauses match topics generically (`84.79%` topic+entity parse rate, `77.35%` circular ref parse rate) rather than listing superseded act IDs. The `6/17` consecutive `nbfc_dnbs` Master Circular edges with generic cover letters remain explicitly flagged `verified: false` (`series_convention`) rather than overclaiming verification.
  - *Alternative C — Pulling Neo4j / NetworkX heavyweight graph infrastructure:* Overkill for `51` nodes and `48` edges; pure Python dataclasses over YAML give sub-millisecond in-memory lookup and clean Git diffs.

### ADR-03: Custom MeitY Gazette PDF Parser (`dpdp_rules.py`) & Staggered Commencement Schedule vs. Omitting Rules or Heavyweight PDF Loaders
- **Choice:** Ingested the official MeitY Gazette PDF (`data/raw/dpdp_rules_2025.pdf`, `G.S.R. 846(E)`, published `2025-11-13`) via `src/regagent/ingest/dpdp_rules.py` using `pypdf` (`>=7.3.1`), `strip_gazette_chrome()` (removing bilingual Hindi/English headers and Directorate of Printing footers), and structural `_PARA_START` / `_split_rules_block()` parsers covering `Rules 1..23`, `Schedules 1..7`, and `Preamble` (`31` logical sections → `39` chunks). Added `knowledge/commencement.yaml` capturing exact tranches (`2025-11-13`, `2026-11-13`, and the 18-month tranche **on or about `2027-05-13`** — May 13 or 14, 2027 depending on statutory day-counting under `G.S.R. 846(E)` Rule 1(4) and Act notification `G.S.R. 843(E)`).
- **Why:** `vaquill/open-india-law` (`in_central_legislation.parquet`) includes Acts only (`DPDP Act 2023`, `74` chunks) and omits DPDP Rules 2025 (`FM-05`), where breach notification (`Rule 7`) and security safeguard (`Rule 6`) rules live. Without `commencement.yaml`, queries on snapshot cutoff `2026-08-26` would state May 2027 obligations as currently enforceable (`FM-15`).
- **Alternatives & Why Not:**
  - *Alternative A — Dropping DPDP Rules 2025 and indexing DPDP Act only:* Leaves multi-hop KYC×DPDP queries unable to verify `Rule 6` / `Rule 7` requirements.
  - *Alternative B — Using `Unstructured`, `Docling`, `LlamaParse`, or VLM OCR:* Heavyweight dependencies (`PyTorch`/Tesseract) or paid APIs to parse a crisp digital-text `30`-page Gazette PDF; deterministic `pypdf` + targeted regex runs in `<0.5s` and asserts exact sequential `Rules 1..23` completeness in `tests/unit/test_dpdp_rules.py`.

### ADR-04: Explicit Date Trust Hierarchy (`resolve_edition_date()`) vs. Upstream `year` / `chapter` Fields
- **Choice:** Implement `resolve_edition_date(page_date, id_date, year_field)` in `src/regagent/ingest/slice.py` using strict precedence `page_date -> id_date -> bounded year`, and forbid upstream `year` and `chapter` fields from ordering or retrieval filtering (`FM-03`).
- **Why:** Upstream inspection (`NOTES.md` §3) found corrupt `year` values (`1912`, `1947`, `267` `NaN` instruments = `4.7%` after bounds `[1935, 2026]`, plus statute-title bleed like `2002` on `6184`), Roman-numeral-only `chapter` strings blank on `~1,735` chunks, and 1-day drift between embedded `act_id` dates and RBI cover letters (`010712` vs `2012-07-02`).
- **Alternatives & Why Not:** Sorting editions by `(year, act_id)` or parsing issue dates from body text — fails because Paragraph 1 cover letters were omitted and `year` reverses chronology.

---

## 2. Cleaning, Deduplication & Chunking

### ADR-05: Two-Stage Deduplication (`URL Twins` + `Intra-Instrument Clones`), Explicitly Preserving Cross-Entity Duplicates
- **Choice:**
  1. `drop_duplicate_instruments()` (`src/regagent/ingest/clean.py`): drops same `(source_url, title)` instrument twins across raw RBI instruments (`2,640 -> 2,579`), keeping the copy with more chunks (`1` KYC twin `8127` removed).
  2. `dedupe_within_instrument()` (`src/regagent/ingest/chunk.py`): drops normalized-body clones *within the same `act_id`*, preferring non-`_dN` source IDs and higher canonical section numbers (`3,979 -> 3,574`, removing **`405` intra-instrument parser clones** across `29` instruments, `FM-14`).
  3. **Explicit invariant (`configs/slice.yaml: dedupe_across_entities: false`):** Cross-entity duplicates across distinct `act_id`s / entity Directions are **kept**.
- **Why:** On the final `3,574`-chunk table, `26.42%` (`521/1,972`) exact and `34.79%` (`686/1,972`) whitespace-normalized chunks repeat across the `10` base 2025 Directions (`Commercial Banks`, `NBFCs`, `UCBs`, `SFBs`, etc.). Global deduplication would silently erase NBFC, UCB, and ARC chunks and cause 100% misses under entity pre-filters. Conversely, keeping the `405` intra-instrument duplicates (`Section 1`/`5`/`6`/`8`/`9` duplicating canonical sections `71`/`25`/`26`/`48`/`49`/`37`) polluted equivalence sets and crowded top-$k$ candidate lists.
- **Alternatives & Why Not:**
  - *Alternative A — Global MinHash/SHA-1 deduplication across the whole corpus:* Breaks per-entity retrieval once entity metadata filters are applied (`FM-04`).
  - *Alternative B — Merging identical clauses into multi-entity canonical chunks at ingestion:* Collapses distinct `section_path` numbers across Directions (e.g., V-CIP Storage is `Section 27` in `169md`, `Section 28` in `200md`, `Section 25` in `243md`, `Section 26` in `361md`), breaking source-accurate citations.

### ADR-06: Paragraph-Boundary Splitting (`max_chars=3000`) Preserving Legal Wording vs. Fixed Token Windows or Merging Sections
- **Choice:** Clean parser artifacts (`==> picture ... omitted <==`, markdown heading marks, `**`, whitespace) in `clean_body()`, cap `ctx_line` at `300` chars (`clean_ctx_line()` stripping `[103]` footnotes), retain original `text` upstream for rebuilds, and split only oversized chunks via `split_body(max_chars=3000)` hierarchy `(\n\n, \n, <br>, space)` without merging across `section_path` boundaries.
- **Why:** `523` raw RBI chunks exceeded `3,500` chars (up to `28,896` chars), exceeding `gemini-embedding-001`'s `2,048`-token cap (`FM-06`). Splitting strictly on paragraph breaks capped chunks at `2,995` chars (`<= 1,800` conservative tokens) with lossless text coverage (`tests/unit/test_chunk.py`) and 1:1 `section_path` fidelity.
- **Alternatives & Why Not:**
  - *Alternative A — Fixed-size `512`-token sliding windows with overlap:* Cuts across statutory provisos (`"(a)... provided that..."`), inflates total embeddings under free-tier quota, and splits verbatim quote targets.
  - *Alternative B — Merging short consecutive subsections:* Blurs `section_path` citations between adjacent sections.

### ADR-07: Deterministic UUIDv5 Identifiers (`make_chunk_id`) vs. Random UUID4 or Mutable `source_chunk_id`
- **Choice:** Compute `chunk_id` via `uuid.uuid5(uuid.NAMESPACE_URL, sha256(f"{act_id}\x1f{section_path}\x1f{source_chunk_id}\x1f{part_index}\x1f{body}"))` (`src/regagent/schemas.py`).
- **Why:** Guarantees idempotent Qdrant re-upserts in `index.py` without duplicate points, distinguishes split sub-chunks via `part_index`, and surfaces any subtle text/boundary drift immediately. *(Golden scoring itself runs at `(act_id, section_path)` level per `ADR-16` so re-chunking never breaks evaluation targets.)*
- **Alternatives & Why Not:**
  - *Alternative A — Random `uuid4()`:* Creates duplicate points on re-index unless collections are dropped first.
  - *Alternative B — Upstream `source_chunk_id`:* Collides whenever `split_body()` splits one row into `2–10` parts (`part_index > 0`).

### ADR-08: `ctx_body` Primary Variant (`ctx_line + body`) & Deferring LLM Contextual Prefixes (Variant E)
- **Choice:** Index `regagent_kyc_v1_ctx_body` (`clean_ctx_line[:300] + "\n\n" + body`) as the primary Qdrant collection alongside `regagent_kyc_v1_body` (`body` only) for baseline comparison; keep `ctx_prefix_body` (Variant E, LLM prefixes) implemented in `format_chunk_text()` and `store.py` (`VALID_TEXT_VARIANTS`) but **not executed / untested**.
- **Why:** Prepending `ctx_line` (`95.4%` coverage, capped at `300` chars) added `+2.2` percentage points to BM25 Recall@5 (`58.9% -> 61.1%` unfiltered; `83.3% -> 85.6%` filtered) at zero API cost. Once oracle-filtered Gemini Dense and Hybrid already hit `92.2%` Recall@5 / **`96.7%` Recall@10**, spending Batch API quota on `3,574` contextual prefixes carried tiny expected headroom relative to API cost, and the remaining misses (`tmp_04` tie, `stl_02`/`03` repeal rank, `kd_06` crowding) are temporal/routing problems rather than missing summaries.
- **Alternatives & Why Not:** Pre-generating LLM context prefixes before running baselines — wastes free-tier quota and obscures structural retrieval defects (`FM-18`, `FM-19`).

---

## 3. Embeddings, Vector Store & Indexing

### ADR-09: Self-Hosted Docker `Qdrant v1.17.1` with Named Multi-Vectors vs. ChromaDB, FAISS, or `pgvector`
- **Choice:** Containerized **Qdrant `v1.17.1`** (`docker-compose.yml`, HTTP `:6333` / gRPC `:6334`, persistent volume) created via `ensure_collection()` (`src/regagent/retrieval/store.py`). `regagent_kyc_v1_ctx_body` stores **3 named vector spaces per point** (`dense` `3072d` Cosine, `dense_qwen3` `1024d` Cosine, server-side sparse `bm25` with `models.Modifier.IDF`) plus **7 payload indexes** (`status`, `entity_type`, `family`, `series`, `min_role`, `act_id` as `KEYWORD`; `edition_date` as `DATETIME`), while `regagent_kyc_v1_body` holds the body-only baseline.
- **Why:** Supports single-call server-side hybrid RRF (`models.Prefetch(limit=50)` + `models.FusionQuery(fusion=models.Fusion.RRF)`) under strict entity, date, and role pre-filters without client-side BM25 synchronization drift.
- **Alternatives & Why Not:**
  - *Alternative A — `ChromaDB`:* No native server-side IDF `bm25` + multi-vector `RRF` fusion in one filtered query.
  - *Alternative B — `FAISS`:* Pure dense index; post-filtering dense top-$k$ starves filtered sets when `26%–35%` of chunks are cross-entity clones.
  - *Alternative C — `pgvector` + Postgres FTS:* Viable later alongside stateful app Postgres, but Qdrant gave cleaner built-in `Qdrant/bm25`, `RRF`, and `DatetimeRange` filtering for Phases 2–3 ablations.

### ADR-10: Primary `gemini-embedding-001` (`3072d`) vs. Open-Weights `Qwen3-Embedding-0.6B` (`1024d`) Bake-Off
- **Choice:** Lock `gemini-embedding-001` (`3072d`, `RETRIEVAL_DOCUMENT` / `RETRIEVAL_QUERY`) as the live dense provider while benchmarking `Qwen/Qwen3-Embedding-0.6B` (`1024d`) offline via Colab T4 (`notebooks/03_qwen3_embeddings_colab.ipynb`) + local Parquet caches (`emb_qwen3-embedding-0.6b_1024.parquet`, `query_emb_qwen3-embedding-0.6b_1024.parquet`).
- **Why:**
  1. **Empirical bake-off (`ablation_dev.md`):** Under oracle filters (`dev`, `n = 45`), `D_hybrid_gemini_filtered` reached **92.2% R@5 / 96.7% R@10 (`0.845` nDCG@10)** vs `D_hybrid_qwen3_filtered` at **86.7% R@5 / 94.4% R@10 (`0.807` nDCG@10)** (`5.5` percentage points higher rounded R@5 / `5.6` unrounded, `95% CI: -0.0 to +13.3`; `+0.038` `ΔnDCG@10`, `95% CI: +0.005 to +0.076`, uncorrected across 16 comparisons; held-out set to confirm).
  2. **1 GB free-host RAM budget:** Serving `Qwen3-Embedding-0.6B` (~1.2 GB FP16 / ~2.4 GB FP32 weights + PyTorch runtime) live in-process would OOM free-tier CPU hosts (`512` MB–`1` GB) and bloat Docker builds, whereas Gemini embedding adds zero local RAM overhead.
- **Alternatives & Why Not:**
  - *Alternative A — Hosting `Qwen3-Embedding-0.6B` locally at query time:* Exceeds free-tier RAM limits and drags Colab dependency friction (`FM-08`) into runtime containers.
  - *Alternative B — Down-projecting Gemini to `768d` (`Matryoshka`):* Negligible storage benefit at `3,574` chunks (~44 MB raw float32 at `3072d`); full `3072d` preserved maximum legal semantic capacity.
  - *Alternative C — OpenAI `text-embedding-3-large`:* Paid API only; project targets zero-spend free-tier + open-source tooling.

### ADR-11: Content-Hash Parquet Caches + Token-Cap Guard + `tenacity` Backoff + BM25 Quota Fallback
- **Choice:** In `src/regagent/ingest/embed.py`, checkpoint embeddings every 5 batches atomically (`tmp_path.replace`) keyed by `(chunk_id, sha256(embedded_text))` in gitignored Parquet caches; enforce `estimate_tokens() <= 1800` pre-flight (`max_embed_tokens` headroom below Gemini's `2,048` limit); batch via `_token_batches(max_batch_items=32, max_batch_tokens=12000)` with `25s` throttle + `tenacity` jitter backoff (`6` attempts); and keep `B_bm25_ctx_filtered` (`85.6%` oracle / `83.3%` extracted R@5) ready as a zero-API fallback.
- **Why:** Free-tier daily quota capped Phase 2 embedding at **`2,880 / 3,979` chunks** (`FM-07`). When `FM-14` later removed `405` intra-instrument duplicates (`3,979 -> 3,574`), SHA-256 content-hash caching required **zero additional API calls** (`100%` cache hits).
- **Alternatives & Why Not:**
  - *Alternative A — Uncached async embedding loops:* Discards prior progress on the first `429 ResourceExhausted` error.
  - *Alternative B — Dense-only retrieval without sparse fallback:* Leaves search unavailable when Gemini free-tier quota throttles.

### ADR-12: Multi-Value `entity_type` Field Including `"all_regulated_entities"` + 7 Qdrant Payload Indexes
- **Choice:** Store `entity_type` as `list[str]` (allowing multi-entity pre-2015 editions such as `2015` circular `9848` spanning `7` entities, and `["all_regulated_entities"]` for DPDP Act/Rules), indexed in Qdrant (`PAYLOAD_INDEXES`). Filter builder `build_filter()` (`src/regagent/retrieval/hybrid.py`) queries `entity_type = [target_entity, "all_regulated_entities"]`, `DatetimeRange(lte=as_of)` on `edition_date`, and `must_not` on `exclude_statuses`.
- **Why:** Discovered in `FM-18`: filtering solely on `entity_type = q.entity` drops DPDP Act/Rules chunks on `kyc_dpdp_multihop` (`kd_01`–`kd_06`) queries. Including `"all_regulated_entities"` preserves cross-cutting privacy statutes while isolating all `10` banking/NBFC/UCB KYC silos.
- **Alternatives & Why Not:** `10` separate per-entity Qdrant collections duplicating shared rules & DPDP statutes — multiplies maintenance `10x` and complicates entity-agnostic / `clarify` lookups.

---

## 4. Retrieval Strategy, Filter Extraction & Reranking

### ADR-13: Locking `D_hybrid_gemini_filtered` Primary + `B_bm25_ctx_filtered` Fallback (Honest Tie Decision)
- **Choice:** Lock `D_hybrid_gemini_filtered` (`Gemini 3072d` + `Qdrant/bm25` via `RRF`, `prefetch=50`) as primary retriever and `B_bm25_ctx_filtered` as quota fallback (`configs/retrieval.yaml`, `README.md`).
- **Why (Operational Selection, Not Statistical Separation Over Dense):** On `dev` (`n = 45`), `A_dense_gemini_filtered` and `D_hybrid_gemini_filtered` **tie** at `92.2%` Recall@5 / `96.7%` Recall@10 (`ΔnDCG@10 [Dense − Hybrid] = +0.017`, `95% CI: -0.023 to +0.058`, uncorrected; Hybrid leads directional `kyc_dpdp_multihop` `87.5%` vs `62.5%` via 2 gold chunks while Dense leads `stale_status` `75.0%` vs `50.0%` via 1 query). Hybrid is locked over Dense-only for (1) exact circular/section code lexical matching (`UBD.BPD (PCB) Cir. No.15`, `S.O. 3183(E)`, `Rule 114B`), and (2) both outperform `B_bm25_ctx_filtered` on `ΔnDCG@10` (`+0.122` / `+0.105`) while sharing the BM25 branch used for quota fallback.
- **Alternatives & Why Not:**
  - *Alternative A — Locking Dense-only:* Ties Recall@5 (`92.2%`) with slightly higher MRR (`0.845` vs `0.813`) but loses direct sparse lexical matching and exact shareability with the BM25 fallback branch.
  - *Alternative B — Learned weighted score fusion vs. `RRF`:* Raw Gemini cosines (`~0.55–0.85`) and unnormalized BM25 IDF sums live on incompatible scales requiring per-corpus tuning on small `n = 45` dev data; rank-based **RRF** is scale-invariant and hyperparameter-free.

### ADR-14: Deterministic Rule-Based Filter Extractor (`extract.py`) Alongside Oracle Upper Bound
- **Choice:** Implement `src/regagent/retrieval/extract.py` (`extract_entities`, `extract_as_of`, `extract_query_filters`) using longest-first alias regexes tied to `configs/slice.yaml` + temporal qualifier patterns (guarding against statute-title years like `Rules, 2025` and inception clauses like `since September 15, 2018`) while keeping generic `"bank"` / `"retail bank"` unmapped, and evaluate `B_bm25_ctx_extracted` (`83.3%` R@5, `3/35 = 8.6%` leak) and `D_hybrid_gemini_extracted` (**`87.8%` R@5 / `94.4%` R@10 / `0.818` nDCG@10 / `3/35 = 8.6%` leak**) alongside oracle upper bounds.
- **Why:** Reporting only oracle-filtered `92.2%` R@5 / `0.0%` leak hides extraction error (`FM-18` review insight). Deterministic parsing recovers **`+14.4` percentage points** Recall@5 over unfiltered Hybrid (`73.3% -> 87.8%`) and cuts rank-1 leakage from `40.0%` (Dense) / `28.6%` (Hybrid) to **`8.6%` (`3/35`)** at zero API latency or quota cost—leaving just `3` bare `"bank"` / `"retail bank"` queries (`tmp_04`, `tmp_05`, `kd_06`) for the planned Phase 5 router.
- **Alternatives & Why Not:**
  - *Alternative A — Blindly defaulting generic `"bank"` -> `commercial_banks`:* Causes false-positive filtering on `"payments bank"`, `"co-op bank"`, or `"customer's bank"`. Leaving bare `"bank"` ambiguous surfaces the real `8.6%` extraction gap cleanly.
  - *Alternative B — Calling `gemini-2.5-flash` on every query solely to extract entity/date filters:* Adds `~500–1500ms` latency and consumes free-tier RPM on every baseline call; reserved for genuine ambiguity/multi-hop routing in Phase 5.

### ADR-15: Benchmarked & Disabled FlashRank `ms-marco-MiniLM-L-12-v2` Cross-Encoder (`rerank.py`, `FM-20`)
- **Choice:** Added `flashrank>=0.2.10` (ONNX Runtime CPU inference, zero PyTorch footprint), built `src/regagent/retrieval/rerank.py` (`format_rerank_text()`, `rerank_hits()` over top-20 oracle-filtered Qdrant hits), benchmarked it across all `4` retrievers (`BM25`, `Gemini Dense`, `Gemini Hybrid`, `Qwen3 Hybrid`), observed universal Recall@5 drops, and **kept it disabled (`rerank_top_k` omitted on locked variants)**.
- **Why (Measured Evidence & Likely Causes):** Reranking degraded all four retrievers under oracle gold-label filters (`Gemini Hybrid`: `92.2% -> 81.1%` R@5, `−11.1` percentage points, `95% CI: -20.0 to -3.3`, R@10 `96.7% -> 88.9%`; `Dense`: `−12.2` pp to `80.0%`; `Qwen3 Hybrid`: `−6.7` pp to `80.0%` R@5 / `-10.0` pp to `84.4%` R@10; `BM25`: `−6.7` pp to `78.9%` though MRR rose `0.704 -> 0.751`). Per-query top-20 inspection showed **0 wins**, **6 R@5 regressions** (`dl_09`, `kd_01`, `kd_02`, `kd_04`, `stl_01`, `tmp_10`), and **1 additional R@10 loss** (`stl_02`), with three likely explanatory patterns:
  1. On `kyc_dpdp_multihop` (`87.5% -> 37.5%`, `n = 4`), MiniLM put five sub-chunks of `REG_RBI_169md Section 27` in the top 5 on `kd_02`, likely displacing secondary DPDP clauses out of the top 10 (`kd_01`/`kd_02`/`kd_04` R@10 fell `1.0 -> 0.5`);
  2. On `stale_status` (`50.0% -> 25.0%`, `n = 4`), short `"stand repealed"` notices (`Sec 80` on `stl_01`, `Sec 73` on `stl_02`) fell out of top-10 (`R@10 1.0 -> 0.0`), likely outscored by longer topical KYC passages sharing product wording;
  3. MS MARCO web-QA training appeared to favor neighboring KYC clauses over exact targets (`dl_09 Sec 4`, `tmp_10 nt157 Preamble`).
  - Measuring exact FlashRank WordPiece lengths (`tokenizer.json`) across `3,574` chunks confirmed `5.2%` (`185/3,574`, `median = 285`, `p95 = 526`, `max = 1,271`) exceed `512` tokens, **while all `7` regressed gold chunks were `105–395` tokens (`0/7` clipped)**—ruling out truncation as the primary driver.
  - *Honest scope:* Only one small English MS MARCO cross-encoder was tested; larger or legal-tuned rerankers could behave differently.
- **Alternatives & Why Not:**
  - *Alternative A — Leaving MiniLM enabled without per-variant evaluation:* Costs `-11.1` pp Recall@5 and adds CPU latency.
  - *Alternative B — Hosting `BAAI/bge-reranker-v2-m3` locally:* Requires PyTorch + ~1.5–2.2 GB RAM (violates `1` GB host ceiling). Revisit only if a hosted API reranker or GPU runtime is added later.

---

## 5. Golden Benchmark, Metrics & CI Architecture

### ADR-16: Audited `76`-Query Benchmark (`54 dev / 22 heldout`), Orthogonal `Verdict` + `FlagType`, and `(act_id, section_path)` Scoring
- **Choice:** Upgraded from an initial `32`-query draft (`64`-query middle revision) to an audited, Pydantic-validated **`76`-query** `golden_v1.jsonl` (`src/regagent/schemas.py`):
  - Separated `Verdict` (`answer | clarify | refuse`) from orthogonal `FlagType` (`stale_source | superseded | not_yet_effective | corpus_gap | future_as_of | entity_scoped`).
  - Added `ScoreLevel` (`"act"` only for `entity_applicability` where Chapter I is absent; `"section"` elsewhere) and `GoldMode` (`"any_of"` vs `"all_required"`).
  - Enforced zero shared `(act_id, section_path)` gold targets between `dev` (`54`: `45` retrieval-eligible, `8` refusal/injection, `1` `clarify`) and `heldout` (`22`, covering all `10` query types, locked in `heldout_ids.txt` untouched until release).
  - Verified `answer_facts` presence in gold text, `must_contain` on identifier queries `id_01`–`id_08`, `edition_date <= as_of`, automated `equivalents` completeness (`SHA-1` + `rapidfuzz >= 95.0`), and DPDP pre/post-commencement flags (`not_yet_effective` vs `future_as_of`).
- **Why:** Resolved real evaluation flaws pre-ablation: `"Repeal and saving"` false-negative applicability targets (`FM-10`), missing hand-curated equivalents (`FM-11`), `all_required` single-section collapses (`FM-17`), `5` `(dev, heldout)` target overlaps, an inaccurate `2019` V-CIP premise (`FM-16`), and stale `as_of` dates on `id_04`–`id_06` returning `0` Qdrant hits.
- **Alternatives & Why Not:**
  - *Alternative A — Scoring by raw `chunk_id` only:* Breaks on re-splitting; `(act_id, section_path)` survives chunking tweaks while `chunk_id` stays available for debugging.
  - *Alternative B — Synthetic LLM-generated Q&A over chunks:* Leaks exact legal phrasing (`BM25` > `80%` Rank-1 trap) and misses regulatory traps (`clarify_scope` numeric divergence `clr_05`/`clr_06`, `2016–2025` temporal gap, `2027-05-13` staggered commencement).

### ADR-17: Paired Bootstrap CIs (`seed=42`, `2,000`), Leakage Rate (`n=35`), and CI-Safe `golden_refs.json`
- **Choice:** Compute `Recall@5`, `Recall@10`, `MRR`, `nDCG@10`, and `Entity Leak (top-1)` with **paired percentile bootstrap 95% CIs (`n_boot=2000`, `seed=42`)** in `eval/retrieval/metrics.py`, backed by committed `eval/golden/golden_refs.json` (`114` chunk hashes, metadata, and entity tags built via `scripts/build_golden_refs.py`). Keep `data/` gitignored and omit corpus text from `eval/results/*.json`.
- **Why:** At `n = 45` retrieval-eligible dev queries (`1` query ≈ `2.2` percentage points), independent CIs lack power; paired bootstrap over `candidate[i] - baseline[i]` tightens within-query comparisons while transparently showing non-significant differences (Dense vs. Hybrid tie; Qwen3 R@5 overlap). Meanwhile, `golden_refs.json` keeps `tests/unit/test_golden.py` runnable in CI (`9` golden validator tests; `50` passing tests total at Phase 3 lock, now `240` offline unit tests) without silent skips (`FM-12`) or redistributing gated CC BY 4.0 source text.
- **Alternatives & Why Not:** Committing `chunks.parquet` / raw Gazette text to Git — violates source non-redistribution terms and bloats Git history.

---

## 6. Dependencies, Tooling & Evidence Reporting

### ADR-18: Toolchain (`Python 3.12`, `uv`, `Pydantic v2`, `ruff`, `50` `pytest` Tests) & Gitignored Personal Docs
- **Choice:**
  - **Runtime & dependency management (`pyproject.toml`):** Python `>=3.12`, `uv` + `uv_build` lockfile (`uv.lock`), `pydantic>=2.14.4` + `pydantic-settings>=2.16.4` (`Settings` loading `.env` via `REGAGENT_` prefix + `AliasChoices` for `GEMINI_API_KEY`, zero hardcoded paths/models), `ruff` formatting/linting (`0` issues), and `pytest` (`pythonpath = ["."]`, **`240` offline unit tests** across `test_chunk.py`, `test_clean.py`, `test_dpdp_rules.py`, `test_extract.py`, `test_golden.py`, `test_metrics.py`, `test_pii.py` [`85`], `test_rerank.py`, `test_retrieval.py`, `test_series.py`, `test_series_data.py`, and `test_temporal.py` [`95`], plus `1` live Qdrant integration test in `tests/integration/test_tmp04_qdrant.py`).
  - **Thin direct SDKs over framework wrappers in Phases 1–4:** Direct `google-genai>=3.9.0` + `qdrant-client>=1.17.0,<1.18.0` instead of `LangChain` vectorstore wrappers.
  - **Tracked vs. gitignored docs (`.gitignore`):** `.env`, `.venv`, `data/`, `.vscode/`, and `INTERVIEW_NOTES.md` remain gitignored locally, while `docs/ADR.md`, `docs/failure_modes.md`, and `docs/pii_guard_eval.md` are tracked in Git.
- **Why:** Direct `qdrant-client` exposes named vector slots (`dense`, `dense_qwen3`, `bm25`), `Prefetch` + `Fusion.RRF`, `DatetimeRange`, `MatchAny`, and deterministic UUID upserts directly — avoiding wrapper lag and subtle multi-value filter bugs (`FM-18`). LangGraph remains scoped exclusively to Phase 5 stateful multi-hop orchestration.
- **Alternatives & Why Not:**
  - *Alternative A — `pip` + `requirements.txt` / `Poetry`:* Slower lock resolution and lacks `uv`'s single-binary workflow.
  - *Alternative B — Wrapping ingestion/Qdrant in `LangChain` abstractions:* Adds indirection without simplifying checkpointed SHA-256 embedding batches or custom payload schema indexing.

### ADR-19: Audit-Synced Reporting & Reproducible Benchmark Graphics
- **Choice:** Cross-audit every claim across [README.md](../README.md), [NOTES.md](../NOTES.md), [docs/failure_modes.md](failure_modes.md), and external showcase graphics directly against `eval/results/ablation_dev.json`, Qdrant per-query logs, and WordPiece token measurements, keeping media binaries outside Git while verifying repo Markdown links/anchors with zero broken references.
- **Why:** Pre-publication audits caught four subtle discrepancies across earlier drafts: (i) an unverified `"truncated longer legal passages"` MiniLM explanation (`0/7` regressed gold chunks exceeded `512` tokens, only `5.2%` of corpus chunks exceed `512`); (ii) `kd_01` R@10 `1.0 -> 0.5` misstated as `0.0` (`stl_01`/`stl_02` actually dropped `1.0 -> 0.0`); (iii) stale `−5.6` / `85.6%` copy-paste typos vs `ablation_dev.json` (`−6.7` pp R@5 / `84.4%` R@10 for Qwen3 rerank); and (iv) unhedged causal wording where `"likely"` framing and oracle gold-label filter disclosure were warranted. Clearly separating **Built (`Phases 1–3`) vs Planned (`Phases 4–6`)**, **Oracle vs Rule-Extracted (`8.6%` leak)**, and **upstream `"in force"` false metadata** keeps every portfolio artifact accurate.
- **Alternatives & Why Not:** Committing static presentation PDFs/PNGs into Git or summarizing metrics from memory — bloats repo history and causes numbers/causes to drift from JSON eval artifacts.

### ADR-20: Deterministic Temporal Graph, Clock Injection, Provenance Split & Qdrant `act_id` Pre-Filtering (`src/regagent/temporal/`, `hybrid.py`)
- **Choice:** Built `TemporalGraph` (`graph.py`), `check_temporal()` (`check.py`), and evidence note `knowledge/evidence/9848.md`, then wired `eligible_act_ids()` + `exclude_superseded_chunks()` into `retrieval/hybrid.py` (`114` offline unit tests across `test_temporal.py` [`95`], `test_series_data.py` [`8`], and `test_retrieval.py` [`11`] — `155` across all `11` non-PII unit modules, `240` unit tests total — plus live `tests/integration/test_tmp04_qdrant.py` and `eval/results/ablation_dev_temporal.md`):
  - **Live clock injection (`today=`):** Default undated `as_of` to `today` (`flags == ()`) instead of frozen `snapshot_date = 2026-08-26`; non-overlapping explicit-date flags `beyond_snapshot` (`(snapshot, today]`) vs. `future_as_of` (`> today`); `snapshot_date` returned always + `>180`-day `staleness_note` warning without flag noise.
  - **Strict `verified` & provenance split:** `verified: true` reserved for `cover_letter` and `annex_named`; `8982/9074 -> 9848` moved to `verified: false, basis: applicability_scope`; 2025 consolidation edges moved to `basis: repeal_clause`; separated `status_verified` from `successor_verified`.
  - **Exact boundary fixes:** Unified `[2016-02-25, 2025-11-27]` gap across `slice.yaml`, docs, and `gap_02` notes; added `valid_until: 2022-03-31` -> `expired` status on Covid circular `12213`; fixed token-bounded `resolve_act_by_ref()` so `RBI/2025-26/16` returns `[]`; added `approximate: true` to 18-month DPDP tranches (`2027-05-13`).
  - **Pre-retrieval `act_id` filter (`include_consolidated=True` in `hybrid.py`):** Wired `eligible_act_ids(entity, as_of, include_consolidated=True)` into `hybrid.search()` via existing Qdrant `MatchAny` index (`tmp_04` narrows to `9848`: `114` RBI chunks vs. `686`). Live Qdrant ablation (`eval/results/ablation_dev_temporal.md`, oracle entity/date) lifted `D_hybrid_gemini_filtered` from `92.2%` to **`96.7%` Recall@5 / `98.9%` Recall@10** (`0.891` nDCG@10, fixing `tmp_04` and `stl_03`), whereas omitting consolidated interims (`include_consolidated=False`) regressed `id_03` (`1.0 -> 0.0`, `94.4%` R@5) and disagreed with `exclude_superseded_chunks()`.
- **Why:** Freezing undated queries at snapshot fails post-May-2027 DPDP lookups; post-filtering top-$k$ cannot recover a 2015 edition crowded out of Qdrant top-$k$; keeping `include_consolidated=True` in search agrees with `exclude_superseded_chunks()` on pre-2016 consolidated circulars while post-2016 rules remain excluded (`withdrawn`/`superseded`); and separating `status_verified` vs `successor_verified` avoids falsely calling well-evidenced 2025 repeals unverified while keeping lineage assertions honest.
- **Alternatives & Why Not:** Mutating locked `golden_v1.jsonl` `expected_flags` (`tmp_12` held-out), using substring reference matching (`RBI/2025-26/16` false hit), or leaving retrieval unfiltered across `2008–2015` MCs.

### ADR-21: Domain-Split Presidio (`2.2.366`) India PII Guard, Recall-Biased User Policy & Baseline Comparison (`src/regagent/guardrails/`)
- **Choice:** Build an offline `Presidio` (`presidio-analyzer==2.2.366`, `presidio-anonymizer==2.2.366`, verified latest on PyPI and pinned in `pyproject.toml`/`uv.lock`) **structured-identifier** guardrail (`normalize.py`, `recognizers.py`, `pii.py`) strictly for **user inputs, conversation memory/logs, and LLM outputs** — never run on `ingest/` or `retrieval/` corpus chunks (`test_corpus_modules_never_import_guardrails`). On user chat, flip the cost asymmetry toward recall (`4/4/4` slash Aadhaar `3675/9834/6016`, `4-4-4` typo shapes without keywords, unlabelled Verhoeff spaced digits, rolling `window=8` user-turn buffer with `_YEAR_4D_RE` removed so `1987`/`2015` splits stitch), while preserving RBI circular citations (`test_rbi_circular_citations_preserved_under_user_input`), `IN_BANK_ACCOUNT` priority under `Account` context (still redacting digits), counts/types-only audit logs with opt-in `REGAGENT_PII_AUDIT_HMAC_KEY`, and explicit accidental-disclosure threat modeling (`4+`-turn deliberate evasion left out of scope).
- **Why (Measured Delta vs. Stock Presidio):** Confirmed `presidio-analyzer==2.2.366` ships `InAadhaarRecognizer` with UIDAI Verhoeff validation (`_is_verhoeff_number`), though `load_predefined_recognizers()` omits India recognizers by default. On our pre-specified `150`-case benchmark (`eval/guardrails/pii_eval_150.jsonl`), Stock Presidio (`IN` predefined + offline Email, entity-mapped) reached `82.6% P / 34.2% R / 48.4% F1` (`IN_AADHAAR` `18.2%` R); Pre-Fix `PiiGuard` hit `94.1% P / 85.6% R / 89.6% F1`; and Option A Post-Fix `PiiGuard` achieved **`94.6% P / 95.5% R / 95.1% F1`** (`IN_AADHAAR` **`95.6% P / 97.7% R`**, `30/30` Aadhaar formats, `0/25` circular FPs), alongside `85` unit tests (`240` unit total), `95.0% P / 82.6% R` on `heldout_pii_v2.jsonl`, and `0` non-phone hits across `3,574` chunks (`docs/pii_guard_eval.md`).
- **Alternatives & Why Not:**
  - *Alternative A — Applying one strict policy to both legal corpus and user input:* Forced blocking slash separators (`v2_04` miss), required `"Aadhaar"` keywords around `4-4-4` typos, and motivated the fragile `_YEAR_4D_RE` year-skip filter across turns.
  - *Alternative B — Loading `en_core_web_lg` (`>500` MB) or chasing `4+`-turn regex evasion:* Breaks the `1` GB host RAM limit (`ADR-10`) or invites brittle false positives on normal multi-turn legal Q&A. Both `PERSON`/address NER and adversarial chunking remain explicitly documented as out-of-scope (`docs/pii_guard_eval.md`), while Phase 5 sink tests catch misses across LLM/DB/log boundaries.

---

## 7. Remaining Planned Milestones (Not Yet Implemented)

> Documented in `README.md` as **upcoming milestones**, not wired into an agent runtime yet:
- **FastMCP Server-Side RBAC & Sink Guarantees (`Phase 5`):** Derive `min_role` (`analyst` vs `compliance_officer`, validated against the `10` synthetic memos configured in `configs/slice.yaml`) server-side from verified auth context rather than trusting LLM tool arguments, wire `guard_prompt()` / `redact_conversation()` at ingress, and add a test-double **sink suite** confirming zero raw PII reaches LLM prompts, tracers, ledgers, or exception tracebacks.
- **Wiring Temporal Check + Multi-Hop & Bare-`"Bank"` Disambiguation (`Phase 5`):** Wire `temporal/check.py` into FastMCP & LangGraph alongside sub-query splitting (preventing single-topic RBI flooding from burying DPDP hops on `kd_06`), `stl_02` repeal boosting, and `clarify` / entity disambiguation for bare `"bank"` / `"retail bank"` queries responsible for the remaining `8.6%` (`3/35`) extracted-filter leak (`tmp_04`, `tmp_05`, `kd_06`).
- **Cross-Provider LLM Judge (`Phase 6`, `config.py: judge_provider = "groq"`):** Pair a distinct E2E DeepEval judge provider (`groq`) against generator (`gemini-2.5-flash`) alongside deterministic `answer_facts` / exact-quote substring verification, culminating in the single untouched evaluation pass over the locked `22`-query `heldout` split.
