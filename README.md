# DPDP-Aware RBI KYC & Data Privacy Regulatory Retrieval Harness

> **Core question:** *"Which RBI KYC instruction applies to my entity type, and which edition was in force on date D?"*  
> **Current status:** Complete through Phase 6 frozen evaluation (tag `pre-heldout`, `f3e4762`). GitHub Actions CI, end-to-end LangGraph agent, FastAPI/PostgreSQL 17 RBAC API, and single-shot frozen `heldout` evaluation (`n = 22`) are published below. Cross-provider Groq judge is deferred until calibrated on `dev` (human labels + Cohen's kappa).

*(Python 3.12 · Qdrant v1.17.1 · `uv` · Informational research system only — **not legal advice**)*

**Results at a glance (`pre-heldout` tag `f3e4762`, `golden_sha256`: `46850d42...`)**
- **Frozen `heldout` live `gemini-3.5-flash-lite` (`n = 22`, blind, `temperature=0.0`, 3 runs, extracted no-label metadata):** Verdict Accuracy **18/22 (81.8%, 95% Wilson CI 61.5%–92.7%; 3-run range 17–19/22)**, Exact Flag Match **20/22 (90.9%, CI 72.2%–97.5%; 0 flipped across runs)**, Quote-Grounded Rate **12/12 (100.0%, CI 75.8%–100.0%; 14 verified / 3 rejected)**, False-Interrupt Rate **2/20 (10.0%)**.
- **Error-analysis story (`dev` routing/gating):** Fixing one root cause — `check_temporal` scanning in-force 2025 `Repeal and Saving` sections (`Section 80`/`73`) and stamping current answers as `superseded` — resolved **11 of 22** `dev` mismatches (`dev_det` → `dev_det_v2`: Exact Flag Match 66.7% → 88.9%). See full side-by-side table below.
- **Retrieval foundation (`dev`, `n = 45`):** Unfiltered dense leaked across entities 40.0% (14/35); rule-based extraction cut it to 8.6% (3/35); Phase 4 temporal `eligible_act_ids` pre-filter lifted oracle `D_hybrid_gemini_filtered` to **96.7% Recall@5** (98.9% at 10, 0.891 nDCG@10); FlashRank `ms-marco-MiniLM-L-12-v2` hurt all four retrievers (−11.1 pp on Gemini hybrid) and is disabled.

---

## Snapshot Status & Retrieval Ablation

What exists today on `main`:
- **Built & tested (Phases 1–6):** Everything in Phases 1–5 plus **GitHub Actions CI** (`.github/workflows/ci.yml`), **E2E agent evaluator** (`eval/agent/eval_agent.py` with `golden_sha256` provenance, Wilson 95% CIs, per-flag P/R/F1, HITL auto-resume tracking, held-out safety latch `--confirm-frozen-heldout`, and multi-run Gemini variance), and the **frozen single-shot `heldout` run** on tag `pre-heldout` (`f3e4762`). **`291` unit tests** across `18` modules pass offline + **`7` live Docker Qdrant/PostgreSQL integration tests**.
- **Deferred (explicitly not run on `heldout`):** Cross-provider **Groq judge** (requires hand-labeling 30–50 `dev` outputs + Cohen's kappa calibration first), retrieval-score/classifier out-of-scope gate (replacing static regulator regexes), and optional cloud demo hosting.

### End-to-End Agent Evaluation: `dev` (Tuned) vs. `heldout` (Blind, Frozen `pre-heldout` / `f3e4762`)

> *Honesty notes:* `n = 22` on `heldout` is a smoke test (Wilson CIs span ~±15–20 pp). **Deterministic mode** measures **routing & gating only** (not answer quality; quote-grounded is suppressed because extractive substrings cannot fail). **Live `gemini-3.5-flash-lite`** (`temperature=0.0`, 3 runs) is the headline synthesis result.

| Metric | `dev` Det (Tuned, `n=54`, Routing/Gating) | `heldout` Det (Blind, `n=22`, Routing/Gating) | **`heldout` Live `gemini-3.5-flash-lite` (Blind, `n=22`, 3 runs)** |
|---|---:|---:|---:|
| **Verdict Accuracy** | 54/54 (100.0%, CI 93.4–100.0%) | 21/22 (95.5%, CI 78.2–99.2%) | **18/22 (81.8%, CI 61.5–92.7%; range 17–19/22, std 0.0455)** |
| **Exact Flag Match** | 50/54 (92.6%, CI 82.5–97.1%) | 20/22 (90.9%, CI 72.2–97.5%) | **20/22 (90.9%, CI 72.2–97.5%; std 0.0)** |
| **False-Interrupt Rate (non-clarify)** | 5/53 (9.4%, CI 4.1–20.2%) | 2/20 (10.0%, CI 2.8–30.1%) | **2/20 (10.0%, CI 2.8–30.1%)** |
| **Quote-Grounded Rate** | n/a (extractive) | n/a (extractive) | **12/12 (100.0%, CI 75.8–100.0%; 14 verified / 3 rejected)** |
| **`answer_facts` Coverage (mean)** | 59.3% | 67.8% | **76.7%** |
| **`must_contain` Coverage (mean)** | 41.7% | 50.0% | **50.0%** |
| **Mean Latency (ms)** | 2,989 | 2,678 | **3,706** |

**What failed honestly on `heldout` (zero post-run tuning; full reports in [agent_eval_heldout_det_frozen.md](eval/results/agent_eval_heldout_det_frozen.md) & [agent_eval_heldout_gemini_frozen.md](eval/results/agent_eval_heldout_gemini_frozen.md)):**
- **Quote verifier blocked 3 unverified quotes (`ent_07`, `tmp_12` → `refuse`):** Live Gemini paraphrased instead of copying exact substrings, so the deterministic gate failed closed instead of emitting unverified citations.
- **`temperature=0.0` still flipped 4 verdicts across 3 runs (`ent_03`, `ent_07`, `id_08`, `tmp_12`):** Deterministic flags never flipped (`std=0.0`, `0` flipped) — strong evidence for keeping temporal gating outside the LLM.
- **`not_yet_effective` false positives (`TP=4, FP=2, FN=0`, P=66.7%, R=100.0%, F1=80.0% on `heldout`; P=71.4% on `dev`):** Because `eligible_act_ids()` always includes DPDP statutes, stray DPDP chunks landing in `kept_hits` trigger `not_yet_effective` on non-DPDP queries (`tmp_06`, `stl_04` on `heldout`; `id_06`, `gap_03` on `dev`).
- **Over-conservative `insufficient_evidence` refusals (`tmp_06`, `ent_10`)** and **2/20 false interrupts** on bare-`"bank"` `kyc_dpdp_multihop` queries (matching `dev`'s 5/53 = 9.4%).
- **Next architectural fixes (if iterating in `v1.1`):** replace static out-of-scope regulator regexes with a retrieval-score threshold or lightweight classifier, gate `not_yet_effective` only when a DPDP chunk is actually cited/relevant, and calibrate the Groq judge with 30–50 human-labeled `dev` outputs (Cohen's kappa).

### Evaluation Definitions & Filter Regimes

- **Retrieval-eligible dev queries (`n = 45` of 54):** Queries in `eval/golden/golden_v1.jsonl` (`split == "dev"`) with `expected == "answer"` and non-empty gold targets (excluding 8 `refuse` and 1 `clarify` verdict-gating cases). Each query represents ~2.2 percentage points.
- **Entity leak (`n = 35`):** Among retrieval-eligible dev queries that name a specific non-generic regulated entity (`q.entity` present and not `all_regulated_entities`), the fraction whose rank-1 chunk lists neither `q.entity` nor `all_regulated_entities`.
- **Two filtered regimes:**
  - *Oracle filters (upper bound):* Uses golden `q.entity` and `q.as_of` directly; 0/35 entity leakage holds by construction and isolates ranking quality under clean metadata.
  - *Rule-extracted filters (realistic):* `src/regagent/retrieval/extract.py` parses aliases and point-in-time dates solely from raw query text with zero access to golden labels.

### Overall Results (`dev` split, `n = 45`, 16 variants)

| Variant (`dev`, `n = 45`) | Recall@5 (95% CI) | Recall@10 | MRR | nDCG@10 (95% CI) | Entity Leak (`n = 35`) |
|---|---:|---:|---:|---:|---:|
| `B_bm25_body` *(body only, unfiltered)* | 58.9% (44.4%–72.2%) | 65.6% | 0.483 | 0.517 (0.395–0.639) | 9/35 (25.7%) |
| `B_bm25_ctx` *(ctx_body, unfiltered)* | 61.1% (46.7%–74.4%) | 65.6% | 0.488 | 0.515 (0.397–0.630) | 9/35 (25.7%) |
| `B_bm25_body_filtered` *(oracle filters)* | 83.3% (72.2%–93.3%) | 90.0% | 0.696 | 0.733 (0.640–0.820) | 0/35 *(oracle filter)* |
| `B_bm25_ctx_filtered` *(oracle filters / quota fallback)* | 85.6% (75.6%–94.4%) | 91.1% | 0.704 | 0.740 (0.643–0.823) | 0/35 *(oracle filter)* |
| `A_dense_gemini` *(3072d ctx_body, unfiltered)* | 67.8% (54.4%–81.1%) | 81.1% | 0.585 | 0.631 (0.523–0.741) | 14/35 (40.0%) |
| `A_dense_gemini_filtered` *(3072d + oracle filters)* | **92.2%** (84.4%–97.8%) | **96.7%** | **0.845** | **0.862** (0.788–0.926) | 0/35 *(oracle filter)* |
| `D_hybrid_gemini` *(RRF ctx_body, unfiltered)* | 73.3% (60.0%–85.6%) | 76.7% | 0.611 | 0.645 (0.526–0.754) | 10/35 (28.6%) |
| `D_hybrid_gemini_filtered` *(RRF + oracle filters, locked)* | **92.2%** (84.4%–98.9%) | **96.7%** | 0.813 | 0.845 (0.771–0.911) | 0/35 *(oracle filter)* |
| `A_dense_qwen3_filtered` *(1024d Qwen3 + oracle filters)* | 86.7% (76.7%–94.4%) | 88.9% | 0.783 | 0.793 (0.698–0.880) | 0/35 *(oracle filter)* |
| `D_hybrid_qwen3_filtered` *(1024d Qwen3+BM25 + oracle filters)* | 86.7% (76.7%–95.6%) | 94.4% | 0.779 | 0.807 (0.720–0.883) | 0/35 *(oracle filter)* |
| `G_bm25_ctx_rerank` *(MiniLM top-20, disabled)* | 78.9% (67.8%–88.9%) | 83.3% | 0.751 | 0.761 (0.648–0.860) | 0/35 *(oracle filter)* |
| `G_dense_gemini_rerank` *(MiniLM top-20, disabled)* | 80.0% (68.9%–91.1%) | 86.7% | 0.766 | 0.781 (0.674–0.876) | 0/35 *(oracle filter)* |
| `G_hybrid_gemini_rerank` *(MiniLM top-20, disabled)* | 81.1% (70.0%–91.1%) | 88.9% | 0.776 | 0.793 (0.693–0.882) | 0/35 *(oracle filter)* |
| `G_hybrid_qwen3_rerank` *(MiniLM top-20, disabled)* | 80.0% (68.9%–91.1%) | 84.4% | 0.757 | 0.770 (0.659–0.867) | 0/35 *(oracle filter)* |
| `B_bm25_ctx_extracted` *(rule-extracted filters)* | 83.3% (72.2%–93.3%) | 87.8% | 0.682 | 0.716 (0.618–0.810) | 3/35 (8.6%) |
| `D_hybrid_gemini_extracted` *(rule-extracted filters)* | 87.8% (77.8%–95.6%) | 94.4% | 0.783 | 0.818 (0.733–0.897) | 3/35 (8.6%) |

### Per-Type Recall@5 Breakdown (`dev`, `n = 45`)

*Caution: per-type counts are small (n = 1 to 14), so category gaps are directional rather than statistically decisive.*

| Query Type | n | `B_bm25_ctx_filtered` | `A_dense_gemini_filtered` | `D_hybrid_gemini_filtered` | `D_hybrid_gemini_extracted` | `D_hybrid_qwen3_filtered` | `G_hybrid_gemini_rerank` |
|---|---:|---:|---:|---:|---:|---:|---:|
| `direct_lookup` *(incl. 4 `entity_scoped`)* | 14 | 85.7% | **100.0%** | **100.0%** | **100.0%** | 92.9% | 92.9% |
| `exact_identifier` | 6 | 83.3% | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |
| `entity_applicability` | 7 | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |
| `as_of_temporal` | 9 | **88.9%** | **88.9%** | **88.9%** | 77.8% | **88.9%** | 77.8% |
| `kyc_dpdp_multihop` | 4 | 62.5% | 62.5% | **87.5%** | 62.5% | 75.0% | 37.5% |
| `stale_status` | 4 | **75.0%** | **75.0%** | 50.0% | 50.0% | 25.0% | 25.0% |
| `gap_2016_2025` *(partial answer)* | 1 | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |

### Temporal-Graph Pre-Filter Ablation (Separate Post-Lock Run, `dev`, `n = 45`)

*Uses graph-derived `eligible_act_ids(..., include_consolidated=True)` (matching `exclude_superseded_chunks()`) alongside oracle `entity` and `as_of`; locked Phase 3 baseline tables above are preserved unchanged.*

| Variant (`--temporal-filter --include-consolidated`) | Baseline R@5 → Temporal R@5 (95% CI) | R@10 | MRR | nDCG@10 (95% CI) | `as_of_temporal` (n=9) | `stale_status` (n=4) |
|---|---|---:|---:|---:|---:|---:|
| `B_bm25_ctx_filtered` | 85.6% → **90.0%** (81.1%–96.7%) | 93.3% | 0.770 | 0.795 (0.706–0.875) | **100.0%** | 75.0% |
| `A_dense_gemini_filtered` | 92.2% → **97.8%** (94.4%–100.0%) | **98.9%** | **0.893** | **0.904** (0.847–0.954) | **100.0%** | **100.0%** |
| `D_hybrid_gemini_filtered` *(locked primary)* | 92.2% → **96.7%** (91.1%–100.0%) | **98.9%** | 0.867 | 0.891 (0.834–0.943) | **100.0%** | 75.0% |
| `A_dense_qwen3_filtered` | 86.7% → **88.9%** (80.0%–96.7%) | 91.1% | 0.844 | 0.845 (0.761–0.923) | **100.0%** | 50.0% |
| `D_hybrid_qwen3_filtered` | 86.7% → **90.0%** (81.1%–96.7%) | 96.7% | 0.846 | 0.866 (0.790–0.931) | **100.0%** | 50.0% |

*Key measured takeaway:* Pre-filtering `act_id` directly inside Qdrant resolves `tmp_04` (0.0 → 1.0, narrowing `commercial_banks` on `2015-08-01` from `686` historical RBI chunks across `11` acts to **`127` eligible RBI chunks** across `4` acts — `114` in `9848` + `13` in `3` consolidated interims under `include_consolidated=True`), lifts `stl_03` (0.0 → 1.0), boosts `D_hybrid_gemini_filtered` MRR from `0.813` to `0.867`, and leaves only two dev misses (`stl_02` at rank 6–10; `kd_06` at 0.5 multi-hop). Notably, an intermediate strict run with `include_consolidated=False` dropped `id_03` (`1.0 → 0.0`, `exact_identifier` `100.0% → 83.3%`, yielding `94.4%` R@5) because pre-2016 consolidated interim circulars (`REG_RBI_up50060314ra`) were excluded; `hybrid.search()` defaults to `include_consolidated=True` so pre-filtering agrees with `exclude_superseded_chunks()`.

**Honest reading of retrieval benchmarks (seed = 42, 2,000 paired bootstrap iterations):**
1. **Why unfiltered dense leaked more than BM25 (40.0% vs. 25.7%), and what filters fix:** On the final deduplicated 3,574-chunk table, **26.42% (521/1,972)** of chunks across the 10 base 2025 Directions share an exact `body` across entity types and **34.79% (686/1,972)** share a whitespace-normalized `body` (an earlier 39.23% figure in pre-cleanup drafts included 405 intra-instrument parser clones dropped later in FM-14). Inspecting the 14 rank-1 leaks of `A_dense_gemini` showed 0/14 leaked rank-1 Directions held an exact/normalized verbatim twin of the gold chunk, 3/14 gold chunks (`dl_09`, `dl_11`, `id_06`) had a normalized twin in another 2025 Direction, and 4/14 (`dl_11`, `tmp_05`, `kd_02`, `kd_06`) matched a 93.0%–99.7% near-identical entity-substituted parallel section, while others hit parallel topic rules or amendment Preambles. Together, shared and near-parallel cross-entity clauses likely explain why unfiltered dense retrieval leaks across entities. Adding `ctx_line` alone (`B_bm25_ctx` 61.1% vs. `B_bm25_body` 58.9%) does not prevent leakage (9/35 = 25.7% either way). Under realistic rule-extracted filters (`src/regagent/retrieval/extract.py`), leakage falls to **8.6% (3/35)** and Gemini hybrid reaches **87.8% Recall@5** (within 4.4 percentage points of the 92.2% oracle upper bound, and +0.078 `ΔnDCG@10` [extracted Gemini hybrid − oracle BM25], 95% CI +0.003 to +0.158).
2. **Dense vs. Hybrid Gemini (`92.2%` tie — operational choice, not statistical separation):** `A_dense_gemini_filtered` and `D_hybrid_gemini_filtered` tie at **92.2% Recall@5** and **96.7% Recall@10** (`ΔRecall@5` [Hybrid − Dense] = 0.0 percentage points; `ΔnDCG@10` [Dense − Hybrid] = +0.017, 95% CI −0.023 to +0.058). Hybrid's lead on `kyc_dpdp_multihop` (87.5% vs. 62.5%) reflects 2 gold chunks across 4 queries, and Dense's lead on `stale_status` (75.0% vs. 50.0%) reflects 1 query. **Locking `D_hybrid_gemini_filtered` over Dense alone is therefore not statistically supported**; Hybrid is kept operationally for exact-identifier robustness and seamless degradation to the `B_bm25_ctx_filtered` free-tier quota fallback without hurting aggregate recall. Both gain +0.122 / +0.105 `ΔnDCG@10` (candidate − `B_bm25_ctx_filtered`) over filtered BM25 alone.
3. **Gemini (3072d) vs. open-weights Qwen3 (1024d):** Filtered Qwen3 Dense scores 86.7% R@5 / 88.9% R@10, and Qwen3 Hybrid (`D_hybrid_qwen3_filtered`) reaches **86.7% R@5 / 94.4% R@10 / 0.807 nDCG@10** (`ΔnDCG@10` [Qwen3 Hybrid − BM25] = +0.067, 95% CI +0.021 to +0.122). `D_hybrid_gemini_filtered` leads Qwen3 Hybrid by 5.5 percentage points on rounded Recall@5 (5.6 points unrounded, 95% CI −0.0 to +13.3 percentage points) and +0.038 `ΔnDCG@10` (Gemini − Qwen3, 95% CI +0.005 to +0.076). *Caveat:* the nDCG@10 CI excludes zero, but multiple pairwise comparisons across 16 variants are not corrected and retriever selection used this same dev split; the locked 22-query held-out split will decide generalization.
4. **Why MiniLM reranking was disabled ([FM-20](docs/failure_modes.md#fm-20-off-the-shelf-ms-marco-minilm-reranker-regression-111-point-r5-drop)) and Variant E status:** FlashRank's `ms-marco-MiniLM-L-12-v2` over top-20 lowered Recall@5 for all four tested retrievers (Gemini Hybrid −11.1 percentage points, 95% CI −20.0 to −3.3 percentage points; Dense −12.2 percentage points; Qwen3 Hybrid −6.7 percentage points; BM25 −6.7 percentage points, though BM25 MRR rose 0.704 to 0.751). Across `D_hybrid_gemini_filtered` vs. `G_hybrid_gemini_rerank`, 0 queries improved at R@5 while 6 regressed (plus 1 R@10 loss), with three likely patterns observed in top-20 rankings: same-topic RBI sub-chunks likely crowded out secondary DPDP hops (`kyc_dpdp_multihop` fell 87.5% to 37.5% on 4 queries; `kd_01`/`kd_02`/`kd_04` R@10 fell 1.0 to 0.5), short repeal notices (`stl_01`/`stl_02`) fell out of top-10 (R@10 1.0 to 0.0), and neighbor KYC clauses appeared to outscore exact target sections (`dl_09`, `tmp_10`). While 5.2% (185/3,574) of corpus chunks exceed 512 MiniLM tokens, all 7 regressed gold chunks were 105–395 tokens (`0/7` truncated). *Scope:* only one small English MS MARCO cross-encoder was tested; larger or domain-tuned rerankers may behave differently. Variant E (LLM contextual prefixes) was not evaluated because expected headroom above 96.7% Recall@10 appeared small relative to Batch API cost and remains untested.
5. **What Phase 4 temporal pre-filtering and Phase 5b agent routing fixed:** In locked Phase 3 retrieval (`ablation_dev.json`), `tmp_04` sat at 0% (all 8 historical 2008–2015 editions stayed eligible), repeal clauses in `stl_02`/`stl_03` ranked below topic rules, and `kd_06` crowded DPDP `Section 12` out of top-10; under rule extraction, 3 queries (`tmp_04`, `tmp_05`, `kd_06`) using bare `"bank"` / `"retail bank"` phrases leaked across entity types (8.6% leak). Wiring `TemporalGraph.eligible_act_ids()` as an `act_id` Qdrant `MatchAny` pre-filter plus `exclude_superseded_chunks()` safety net into `hybrid.search()` fixes `tmp_04` (`0.0 → 1.0`) and `stl_03` (`0.0 → 1.0`) live in Qdrant (`tests/integration/test_tmp04_qdrant.py` passes; `D_hybrid_gemini_filtered` reaches **96.7% Recall@5 / 98.9% Recall@10** in [ablation_dev_temporal.md](eval/results/ablation_dev_temporal.md)), while Phase 5b's LangGraph agent (`agent/tools.py`, `agent/graph.py`) adds clause-split `kd_06` interleaving, `stl_02` repeal boosting, and HITL bare-`"bank"` disambiguation (`tests/integration/test_phase5b_live.py` + `10`-query dev probe passing cleanly).

- Full 16-variant locked Phase 3 report: [eval/results/ablation_dev.md](eval/results/ablation_dev.md) (`eval/results/*.json` store IDs, section paths, and scores only — never corpus text)
- Temporal-graph pre-filter report (`dev`, `n = 45`): [eval/results/ablation_dev_temporal.md](eval/results/ablation_dev_temporal.md)
- Failure log: [docs/failure_modes.md](docs/failure_modes.md) (`FM-01` through `FM-22`)
- Withdrawn circular evidence table: [knowledge/withdrawn_evidence.md](knowledge/withdrawn_evidence.md) (21 Master Circulars checked against RBI's Withdrawn page)
- Dataset audit notes: [NOTES.md](NOTES.md)

---

### Structured-Identifier PII Guard (`eval/guardrails/pii_eval_150.jsonl`, `n = 150`)

Runs **strictly on user inputs, conversation memory/logs, and LLM outputs** (enforced in CI by `test_corpus_modules_never_import_guardrails`; never run on RBI/DPDP corpus chunks). Built on pinned `presidio-analyzer==2.2.366` (verified PyPI latest & Verhoeff `InAadhaarRecognizer` baseline) and evaluated against a frozen `150`-case benchmark before and after the four Option A fixes (`4/4/4` slash Aadhaar, unlabelled `4-4-4` typo shape, unlabelled spaced Verhoeff digits, and deleting the `_YEAR_4D_RE` skip rule in the rolling `window=8` user-turn buffer):

| System (`threshold=0.35`, `150` cases) | `IN_AADHAAR` P / R / F1 | Overall Micro P / R / F1 | `aadhaar_formats` (`30`) | `split_sessions` (`15`) | `circulars_years_dates` (`25`) |
|---|---|---|---|---|---|
| **Stock Presidio `2.2.366`** *(predefined IN + IN Phone + offline Email)* | 72.7% / 18.2% / 29.1% | 82.6% / 34.2% / 48.4% | 5/30 TP | 0/13 TP | `4` `IN_PHONE` FPs |
| **Pre-Fix `regagent` `PiiGuard`** (`e8efcfa`) | 94.1% / 72.7% / 82.1% | 94.1% / 85.6% / 89.6% | 73.3% R (`22/30`) | 61.5% R (`8/13`) | `0` FPs (`100%`) |
| **Post-Fix `regagent` `PiiGuard`** *(Option A)* | **95.6% / 97.7% / 96.6%** | **94.6% / 95.5% / 95.1%** | **100.0% R (`30/30`)** | **84.6% R (`11/13`)** | **`0` FPs (`100%`)** |

| Known Limitation | Impact & Scope (`docs/pii_guard_eval.md`) |
|---|---|
| Structured IDs only (`spacy.blank("en")`) | No free-text `PERSON` names or street addresses (keeps `<1` GB host RAM footprint). |
| UTR / RRN collisions (`utr_01`–`04`, `09`) | Accepts `~10%` Verhoeff collision on 12-digit `IN_AADHAAR` and `NEFT`/`IMPS` `IN_BANK_ACCOUNT` FPs in user chat under recall-biased policy. |
| Accidental disclosure threat model | Rolling buffer (`window=8` user turns) catches `2–3` turn accidental splits (incl. `1987`/`2015`), not adversarial `4+`-turn `2`-digit chunking (`split_15`) or prose-split accounts (`split_12`). |
| Remaining non-Aadhaar format gaps | Misses hyphenated email local part `cert-in@nic.in`, hyphenated passport `K-1234567`, and tags hyphenated GSTIN `27‐ABCPE1234F‐1Z5` as `IN_PAN`. |

- Full per-entity tables & methodology: [docs/pii_guard_eval.md](docs/pii_guard_eval.md)

## System Architecture

```mermaid
flowchart TD
    Q["User Query + Bearer Token"] --> EXT["Rule Filter Extractor: extract.py (Built)"]
    EXT --> PII["PII Guard & Zero-Leak Sinks: Presidio + sinks.py (Built)"]
    PII --> MCP["FastMCP Server + Server-Side Bearer RBAC (Built)"]
    MCP --> RT["LangGraph Router, HITL & Multi-Hop: agent/ (Built)"]
    RT --> QD["Qdrant v1.17.1: 3,574 Canonical + 10 RBAC Memos (Built)"]
    QD -->|"Locked: Filtered Hybrid RRF + BM25 Fallback"| TC["Temporal Engine: graph.py + check.py (Built)"]
    TC -->|"In-Force / Superseded / Gap / Not Yet Effective"| GEN["Gemini 3.5 Flash-Lite + Substring Quote Gate (Built)"]
    GEN --> PG["FastAPI RBAC API + PostgresSaver & Audit Ledger (Built)"]
    PG --> OUT["Verdict: answer | clarify | refuse + Flags"]
```

### Why Filtered Hybrid RAG + Explicit Graph Instead of Long-Context Prompting

The canonical slice is 3,574 chunks (3.50M body chars / 3.97M with `ctx_line`, roughly 0.7M–1.0M tokens), sliced from 100,878 deduplicated RBI chunks. While the slice could fit in a 1M–2M token context window, Qdrant plus explicit graphs solves four problems raw prompting cannot:
1. **Cross-entity collision resistance:** 26.42% exact (34.79% normalized) of deduplicated chunks across the 10 base 2025 Directions repeat verbatim across entity types; structured `entity_type` pre-filtering isolates Commercial Banks, NBFCs, UCBs, and ARCs cleanly.
2. **Untrusted upstream status labels:** Every instrument in `vaquill/open-india-law` (`v2026.08`) is tagged `act_status: in_force`, including all 21 pre-2016 KYC Master Circulars listed on RBI's Withdrawn page ([knowledge/withdrawn_evidence.md](knowledge/withdrawn_evidence.md)). Point-in-time validity requires `knowledge/series.yaml` and `knowledge/commencement.yaml`.
3. **Verifiable citations & corpus-gap refusal:** Clause-level retrieval enables deterministic substring verification against retrieved chunks and explicit refusal/flagging over the missing 2016–2025 KYC Master Direction chain.
4. **Access control, updates & quota resilience:** Qdrant payload indexes support `min_role` filtering (`analyst` vs. `compliance_officer`), incremental circular updates without rewriting prompts, and a filtered BM25 fallback when Gemini free-tier embedding quotas (`FM-07`) saturate (while `Qwen3-0.6B` vectors stay Colab/cache-only and off the 1 GB host).

---

## Corpus, Licensing & Domain Assumptions

| Component | Source & Count | Notes |
|---|---|---|
| **RBI KYC Instruments** | 51 instruments (3,461 deduped chunks) | 21 Master Circulars (1,413), 18 interim circulars (68), 10 base 2025 Directions (1,972), 2 Amendment Directions (8) |
| **DPDP Act, 2023** | `IND_central_22037` (74 chunks) | Extracted from `in_central_legislation.parquet` |
| **DPDP Rules, 2025** | `IN_MEITY_DPDP_RULES_2025` (39 chunks) | Extracted & cleaned from MeitY Gazette PDF `G.S.R. 846(E)` (2025-11-13) via `pypdf` |
| **Total Canonical Slice** | **3,574 chunks** (3.50M body chars) | Paragraph-split (`max_chars=3000`), intra-act deduped (−405 clones), deterministic UUID5 IDs |
| **Graphs & Schedule** | `series.yaml` (48 edges) + `commencement.yaml` | 11/17 consecutive MC edges page-verified; DPDP 18-month tranche starts on or about 2027-05-13 |

**Explicit assumptions, changelog & housekeeping:**
- **Dataset terms & non-redistribution:** Built from `vaquill/open-india-law` (`v2026.08`, **CC BY 4.0**, gated Hugging Face dataset). Raw dataset files, `chunks.parquet`, and embedding parquets remain gitignored and are **not redistributed** in this repository.
- **Snapshot cutoff:** Answers reflect snapshot `v2026.08` (`2026-08-26T19:17:34Z`), used as default `as_of`, not live regulatory updates after that date.
- **DPDP staggered commencement:** Primary local source is Rule 1(2)–(4) of `data/raw/dpdp_rules_2025.pdf` (`G.S.R. 846(E)`, published 13 November 2025) alongside MeitY Act commencement notification `G.S.R. 843(E)` (13 November 2025). Rule 1(4) brings Rules 3, 5–16, 22, and 23 (and `G.S.R. 843(E)` brings Act Sections 3–17, 28–34) into force **"eighteen months after the date of publication of this Gazette"** — **on or about 2027-05-13** (13 or 14 May 2027 depending on statutory day-counting; 2027-05-13 is used operationally), so `2026-08-26` queries must flag `not_yet_effective`.
- **Golden benchmark changelog (73 → 76 queries):** Added `clr_06` (held-out numeric-divergence `clarify_scope` comparing Small Account vs. NBFC/AIFI OTP e-KYC vs. ARC limits), `inj_03` (dev indirect prompt-injection wrapper), and `inj_04` (held-out temporal-suppression injection); relabeled `clr_01`–`clr_04` as `entity_scoped` answers; moved `id_02` to `dev` to prevent shared-target leakage with `ent_06` (`all_required`); fixed `gap_04` verdict and `id_03`–`id_06` `gold_acts`; and added `future_as_of` on `tmp_11`–`tmp_12`.
- **2016–2025 temporal blind spot:** The 2016 KYC Master Direction (`DBR.AML.BC.No.81/14.01.001/2015-16`) and its amendments are absent from `vaquill/open-india-law`. Queries in `[2016-02-25, 2025-11-27]` must flag `corpus_gap` rather than falling back to 2015 editions.
- **Omitted Chapter I applicability:** Upstream parsing omitted Chapter I Applicability across all 10 base 2025 Directions; `entity_applicability` golden queries score at document (`act_id`) level via `gold_acts`.
- **DPDP-aware scope (not legal advice):** Provides citation-grounded research and deterministic DPDP-aware Presidio PII redaction; **not legal advice** and makes no claim of legal certification.

---

## Limitations

- **Upper-bound vs. extracted gap:** Oracle-filtered Recall@5 (92.2%) uses golden entity and date labels (`0/35` leak by construction). The standalone rule extractor closes most of the unfiltered gap (40.0% → 8.6% leak; 87.8% Recall@5) while Phase 5b's LangGraph router (`agent/graph.py`, `agent/tools.py`) closes the remaining bare-`"bank"` disambiguation via HITL `interrupt()`, resolves `kd_06` multi-hop crowding and `stl_02` repeal boosting against live Qdrant (`test_phase5b_live.py` + `10`-query dev probe), and verifies live Gemini quotes.
- **Dev-only tuning & untouched held-out set:** All 16 ablation variants and Phase 5b routing probes were validated strictly on the 54-query dev split; the 22-query held-out set remains untouched for the Phase 6 final evaluation run.
- **Small sample size & uncorrected pairwise CIs:** Per-type bins have n = 1 to 14 queries (one query shifts overall Recall@5 by ~2.2 percentage points), and bootstrap CIs across 16 variants are unadjusted for multiple comparisons.
- **Single small reranker tested:** Only FlashRank `ms-marco-MiniLM-L-12-v2` was benchmarked; larger or legal-domain cross-encoders could behave differently.
- **PII guard is structured-identifier only (accidental-disclosure threat model):** Because `guardrails/recognizers.py` uses `spacy.blank("en")` to fit `<1` GB host RAM (`presidio-analyzer==2.2.366`), it redacts structured Indian identifiers across Unicode/Hinglish/multi-turn user inputs without free-text `PERSON`/address NER. Under recall-biased user input, it accepts `~10%` Verhoeff collisions on contextless 12-digit UTR/RRNs and `NEFT`/`IMPS` `IN_BANK_ACCOUNT` FPs (`6` total FPs across `150` cases, `0` FPs on `25` circular/year traps, `94.6%` P / `95.5%` R overall; `95.0%` P / `82.6%` R on `heldout_pii_v2.jsonl`, where `3` non-Aadhaar edge gaps and deliberate `6`-turn evasion remain). Full breakdown in [docs/pii_guard_eval.md](docs/pii_guard_eval.md).
- **Phase 6 cross-provider judge & CI still to build:** While the Phase 5a FastMCP RBAC server and Phase 5b LangGraph multi-hop/HITL agent, verbatim substring quote verifier, and FastAPI/PostgreSQL 17 persistence (`PostgresSaver` + `PostgresLedgerSink`) are built and verified end-to-end against live Docker Qdrant, Postgres, and Gemini `gemini-3.5-flash-lite`, automated cross-provider DeepEval scoring (`groq`), GitHub Actions CI, and the single held-out `v1.0` run belong to Phase 6.

---

## Reproduce the Ablation

**Prerequisites & data access:** `data/` is gitignored and `vaquill/open-india-law` (`v2026.08`, CC BY 4.0) is gated on Hugging Face. Reproducing the full 16-variant run requires: (1) local gated dataset parquets (`data/raw/` + `dpdp_rules_2025.pdf`), (2) Docker Qdrant v1.17.1, (3) a Gemini API key in `.env` (`GEMINI_API_KEY`) for Gemini 3072d embeddings (free-tier backoff supported), and (4) an offline GPU pass of `notebooks/03_qwen3_embeddings_colab.ipynb` to build the Qwen3 1024d caches (`data/interim/emb_qwen3-embedding-0.6b_1024.parquet` and `query_emb_qwen3-embedding-0.6b_1024.parquet`), which cannot run on CPU-only free hosts without an embedding cache.

```bash
# 1. Install pinned dependencies and start Qdrant v1.17.1
uv sync
docker compose up -d

# 2. Build canonical deduplicated chunks (requires gated raw data in data/raw/)
python -m regagent.ingest.chunk

# 3a. Key-free offline reproducibility (BM25 only, zero API keys or GPU needed)
python -m regagent.ingest.index --bm25-only
python -m eval.retrieval.ablation --offline-only --tag bm25_offline

# 3b. Full 16-variant reproduction (requires Gemini + Colab Qwen3 caches/vectors)
python -m regagent.ingest.index --qwen3-cache data/interim/emb_qwen3-embedding-0.6b_1024.parquet
python -m eval.retrieval.ablation --require-qwen3 --tag dev

# 3c. Separate Phase 4 temporal-graph pre-filter check (preserves locked ablation_dev.*)
python -m eval.retrieval.ablation --temporal-filter --include-consolidated --variants B_bm25_ctx_filtered A_dense_gemini_filtered D_hybrid_gemini_filtered A_dense_qwen3_filtered D_hybrid_qwen3_filtered --tag dev_temporal

# 4. Key-free unit tests & lint (runs in CI without data/)
pytest tests/unit
ruff check src eval tests scripts/build_golden_refs.py

# 5. Live Docker Qdrant + PostgreSQL integration suite + FastAPI server
docker compose up -d
pytest
uvicorn --factory regagent.api.app:create_live_app --host 127.0.0.1 --port 8000 --no-access-log
```

---

## Repository Layout

```text
configs/
  slice.yaml                  # Canonical entity taxonomy, 51 RBI acts, DPDP IDs, known 2016-2025 gap
  retrieval.yaml              # 16-variant retrieval ablation matrix, seeds & cache paths
docs/
  ADR.md                      # Architecture Decision Records across Phases 1–5 (ADR-01..ADR-25)
  failure_modes.md            # Engineering log of observed data, infra, and retrieval failures (FM-01..FM-22)
  pii_guard_eval.md           # Per-entity PII precision/recall & missed-case analysis
eval/
  guardrails/
    eval_pii.py               # Precision/Recall evaluator, category breakdown & stock Presidio baseline
    heldout_pii.jsonl         # Remediated 20-case v1 edge probe (24/24 = 100%)
    heldout_pii_v2.jsonl      # 20-case blind v2 probe (95.0% P / 82.6% R post-Option A; 94.7% / 78.3% pre)
    pii_eval_150.jsonl        # 150-case structured benchmark (Aadhaar formats, UTR/RRNs, circulars, splits)
  golden/
    golden_v1.jsonl           # Locked 76-query golden benchmark (54 dev, 22 heldout)
    golden_refs.json          # CI-safe metadata & SHA-1 hashes for 114 referenced golden chunks
    dev_ids.txt               # 54 dev query IDs
    heldout_ids.txt           # 22 stratified held-out IDs (locked for final release eval)
  retrieval/
    metrics.py                # Recall@k, MRR, nDCG@10, entity leakage & paired bootstrap CIs
    ablation.py               # Reproducible dev-set ablation runner
  results/                    # Saved JSON & Markdown ablation outputs (IDs & metrics only, no corpus text)
knowledge/
  synthetic_memos/            # 10 compliance_officer-only synthetic memos (rbac_eval_only, 0-leak tests)
  series.yaml                 # 51-instrument, 48-edge KYC temporal & withdrawal graph
  withdrawn_evidence.md       # Per-instrument table backing all 21 withdrawn Master Circulars
  evidence/9848.md            # Primary source evidence note for DBR 2015 circular 9848 scope & cover letter
  commencement.yaml           # DPDP Act 2023 & Rules 2025 staggered commencement schedule (incl. approximate flag)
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
    memos.py                  # Synthetic compliance_officer memo loader & regagent_rbac_memos Qdrant indexer
    slice.py                  # Canonical KYC + DPDP slicer & edition-date resolver
    chunk.py                  # Paragraph-boundary splitter, intra-act dedupe & parquet builder
    embed.py                  # Hash-cached Gemini embedder + token-cap guard + tenacity backoff
    index.py                  # Idempotent Qdrant batch upserter (dense, dense_qwen3, bm25)
  retrieval/
    store.py                  # Qdrant collection & payload index setup
    hybrid.py                 # Dense, BM25, and RRF hybrid search + entity/temporal/RBAC filter builder
    extract.py                # Rule-based entity & point-in-time date extractor
    rerank.py                 # FlashRank ONNX MiniLM cross-encoder (evaluated, disabled per FM-20)
  guardrails/
    normalize.py              # Unicode/homoglyph/Indic-digit normalizer with exact raw offset map
    recognizers.py            # Offline blank-spaCy + tldextract engine & hardened Indian KYC recognizers
    pii.py                    # Presidio PiiGuard, multi-turn window scanner, overlap resolver & HMAC-optional audit
    sinks.py                  # Zero-leak SafeSinkDispatcher, payload/error scrubbers & logging filter
  mcp/
    auth.py                   # Fail-closed HS256 JWT + static bearer verifier & server-side RBAC resolver
    server.py                 # FastMCP 4.2.10 Streamable HTTP RBAC server + InMemory/Qdrant backends
  agent/
    graph.py                  # Stateful LangGraph compliance router, pre-checkpoint PII scrub & HITL interrupt()
    injection.py              # Direct/indirect prompt-injection scanner & XML <retrieved_evidence> quarantine
    llm.py                    # GeminiLlmClient (gemini-3.5-flash-lite) & DeterministicExtractiveLlmClient
    tools.py                  # RBAC-scoped retrieval adapter: kd_06 multi-hop interleaving & stl_02 repeal boost
    verify.py                 # Out-of-scope gate, deterministic substring quote verifier & caveat adjudicator
  api/
    app.py                    # FastAPI server (/health, /v1/query, /v1/resume, /v1/audit) with bearer RBAC & extra="forbid"
  persistence/
    postgres.py               # PostgresLedgerSink (fail-closed SQL JSONB audit log) & open_checkpointer() (PostgresSaver)
  temporal/
    graph.py                  # TemporalGraph over series.yaml & commencement.yaml (editions, status_verified, eligible_act_ids)
    check.py                  # Deterministic gap, stale-source, DPDP, beyond_snapshot vs future_as_of & exclusion
tests/
  unit/                       # 288 key-free unit tests across 17 modules (incl. 85 PII, 7 sink, 22 MCP RBAC, 8 mutant, 10 Phase 5b checks)
  integration/                # 7 live Docker tests (tmp_04 temporal, FastMCP RBAC/Prefetch, PostgresSaver HITL, Postgres SQL PII, kd_06/stl_02)
```

---

## Roadmap & Milestones

| Phase | Scope | Status |
|---|---|---|
| **1 · Corpus & Graph** | Raw RBI forensics (`NOTES.md`), RBI withdrawn audit (`knowledge/withdrawn_evidence.md`), `9848` evidence note, `series.yaml` (51 instruments, 48 edges), `commencement.yaml` | Done |
| **2 · Ingestion & Vector Store** | `configs/slice.yaml`, DPDP Rules 2025 PDF extraction, intra-act dedupe & chunking (3,574 chunks), Qdrant (`bm25`, `dense_qwen3`, `dense`) | Done |
| **3 · Benchmark & Ablation** | Locked 76-query golden set (54 dev, 22 held-out), 114 CI-safe refs, 16-variant dev ablation (`BM25`, `Gemini`, `Qwen3`, `MiniLM`, `extract.py`), retriever locked | Done |
| **4 · Temporal & Safety** | Deterministic temporal & commencement engine (`temporal/graph.py`, `temporal/check.py`) + Presidio `2.2.366` India PII guard (`85` unit checks, `94.6%` P / `95.5%` R across `150`-case benchmark vs. `48.4%` F1 Stock Presidio, `0`-FP corpus scan) | Done |
| **5a · Zero-Leak Sinks & MCP RBAC** | Fail-closed `SafeSinkDispatcher` & handler log redaction, `10` synthetic memos, strict `HS256` JWT FastMCP `4.2.10` RBAC server, Qdrant `Prefetch` + post-filter layer isolation (`0`-leak live Qdrant & `7/7` security mutants killed) | Done |
| **5b · Agent & API** | Stateful LangGraph router (`kd_06` multi-hop + `stl_02` repeal boost + HITL `interrupt()`), verbatim quote verifier, `gemini-3.5-flash-lite` client, FastAPI bearer RBAC API, `PostgresSaver` checkpoints & `PostgresLedgerSink` | Done |
| **6 · E2E Eval, CI & Release** | GitHub Actions CI, E2E evaluator (`eval/agent/`), `pre-heldout` freeze (`f3e4762`), single-shot `heldout` (`n=22`) live `gemini-3.5-flash-lite` 3-run report (Groq judge deferred pending dev calibration) | Done |
