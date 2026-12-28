# Evaluation & Benchmarks (`docs/EVAL.md`)

Full experimental tables, confidence intervals, and honest failure analysis moved out of `README.md` so the main README stays scannable.

> **Provenance & honesty caveats:**
> - **`oracle` vs. `rule-extracted` retrieval:** `96.7%` Recall@5 uses golden `entity` and `as_of` filters (upper bound). The realistic no-label retrieval number is **`87.8%` Recall@5** (`8.6%` entity leak, 3/35).
> - **Small `heldout` smoke test (`n = 22`):** Wilson 95% CIs span roughly ±15–20 percentage points. Both splits have a single annotator.
> - **Frozen `heldout` is burned:** Never tune against it. Any `v1.1` iteration should label 30–40 fresh queries first.
> - **Deterministic mode ≠ answer quality:** `deterministic_extractive` measures routing & gating only; `quote_grounded` is suppressed because extractive substrings cannot fail.
> - **LLM judge not reported:** A Groq `openai/gpt-oss-120b` calibration script exists (`eval/agent/calibrate_judge.py`), but the 39-row blind `dev` CSV (`judge_calibration_dev.csv`, gitignored) has not been hand-labeled yet (Cohen's kappa pending).
> - **v1 hardening (`2026-12-21`):** Security, packaging, and UI hardening changes did not modify `eval/golden/`, `knowledge/commencement.yaml`, `eval/retrieval/`, or tag `pre-heldout` (`f3e4762`); all metrics below remain the frozen v1 baseline.

---

## 1. End-to-End Agent Evaluation (`pre-heldout` tag `f3e4762`)

- **Git SHA:** `f3e47629b44b3adb4d66f9ac52319cccb36e2b7d`
- **Golden SHA-256:** `46850d428fab268193bbda47fd9aeb99beeb0c0f54a0ff0a50e9ad0bfd31bbc3`
- **Config:** `extracted` no-label metadata, `hybrid`, `k = 5`, `temperature = 0.0`, `eval_today = 2026-12-12`

| Metric | `dev` Det (Tuned, `n=54`, Routing/Gating) | `heldout` Det (Blind, `n=22`, Routing/Gating) | **`heldout` Live `gemini-3.5-flash-lite` (Blind, `n=22`, 3 runs)** |
|---|---:|---:|---:|
| **Verdict Accuracy** | 54/54 (100.0%, CI 93.4–100.0%) | 21/22 (95.5%, CI 78.2–99.2%) | **18/22 (81.8%, CI 61.5–92.7%; range 17–19/22, std 0.0455)** |
| **Exact Flag Match** | 50/54 (92.6%, CI 82.5–97.1%) | 20/22 (90.9%, CI 72.2–97.5%) | **20/22 (90.9%, CI 72.2–97.5%; std 0.0)** |
| **False-Interrupt Rate (non-clarify)** | 5/53 (9.4%, CI 4.1–20.2%) | 2/20 (10.0%, CI 2.8–30.1%) | **2/20 (10.0%, CI 2.8–30.1%)** |
| **Quote-Rejection Rate (proposed quotes)** | n/a (extractive) | n/a (extractive) | **3/17 rejected (17.6%; 14 verified, 2 forced refusals; substring check ≠ entailment)** |
| **`answer_facts` Coverage (mean)** | 59.3% | 67.8% | **76.7%** |
| **`must_contain` Coverage (mean)** | 41.7% | 50.0% | **50.0%** |
| **Mean Latency (ms)** | 2,989 | 2,678 | **3,706** |

### Error-Analysis Story (`dev` → `heldout`, Zero Post-Run Tuning)
- **Root cause caught on `dev` (`11/22` mismatches):** `check_temporal()` scanned chunk bodies for `"stand repealed"`, stamping current in-force 2025 Directions (`Section 80`/`73`) as `superseded`. Removing that body scan jumped `dev` Exact Flag Match from **66.7% → 88.9%** (`dev_det` → `dev_det_v2`).
- **Quote verifier blocked 3 live Gemini quotes (`ent_07`, `tmp_12` → `refuse`):** When Gemini paraphrased rather than copying exact substrings, `verify_quotes_against_hits()` failed closed (`quote_verification_failed`).
- **`temperature=0.0` still flipped 4 verdicts across 3 runs (`ent_03`, `ent_07`, `id_08`, `tmp_12`):** Deterministic flags never flipped (`std = 0.0`, `0` flipped).
- **`not_yet_effective` false positives (`TP=4, FP=2, FN=0`, P=66.7%, R=100.0%, F1=80.0% on `heldout`; P=71.4% on `dev`):** Because `eligible_act_ids()` always includes DPDP statutes, stray DPDP chunks in `kept_hits` trigger `not_yet_effective` on non-DPDP queries (`tmp_06`, `stl_04`).
- **Other misses:** `ent_10` missed `clarify_scope` regex (`answer` det / `refuse` Gemini); `tmp_06` refused (`insufficient_evidence`) under live Gemini; `2/20` false interrupts occurred on bare-`"bank"` `kyc_dpdp_multihop` queries.
- **Full JSON/Markdown reports:** [agent_eval_dev_det_v3.md](../eval/results/agent_eval_dev_det_v3.md), [agent_eval_heldout_det_frozen.md](../eval/results/agent_eval_heldout_det_frozen.md), [agent_eval_heldout_gemini_frozen.md](../eval/results/agent_eval_heldout_gemini_frozen.md).

---

## 2. Retrieval Ablation (`dev`, `n = 45` retrieval-eligible of 54)

- **Retrieval-eligible (`n = 45`):** `dev` queries with `expected == "answer"` and non-empty gold targets (excluding 8 `refuse` and 1 `clarify` controls). Each query ≈ 2.2 pp.
- **Entity leak (`n = 35`):** Entity-specific retrieval-eligible queries whose rank-1 chunk lists neither `q.entity` nor `all_regulated_entities`.
- **Bootstrap:** `seed = 42`, `2,000` paired bootstrap iterations.

| Variant (`dev`, `n = 45`) | Recall@5 (95% CI) | Recall@10 | MRR | nDCG@10 (95% CI) | Entity Leak (`n = 35`) |
|---|---:|---:|---:|---:|---:|
| `B_bm25_body` *(body only, unfiltered)* | 58.9% (44.4%–72.2%) | 65.6% | 0.483 | 0.517 (0.395–0.639) | 9/35 (25.7%) |
| `B_bm25_ctx` *(ctx_body, unfiltered)* | 61.1% (46.7%–74.4%) | 65.6% | 0.488 | 0.515 (0.397–0.630) | 9/35 (25.7%) |
| `B_bm25_body_filtered` *(oracle filters)* | 83.3% (72.2%–93.3%) | 90.0% | 0.696 | 0.733 (0.640–0.820) | 0/35 *(oracle)* |
| `B_bm25_ctx_filtered` *(oracle / fallback)* | 85.6% (75.6%–94.4%) | 91.1% | 0.704 | 0.740 (0.643–0.823) | 0/35 *(oracle)* |
| `A_dense_gemini` *(3072d, unfiltered)* | 67.8% (54.4%–81.1%) | 81.1% | 0.585 | 0.631 (0.523–0.741) | 14/35 (40.0%) |
| `A_dense_gemini_filtered` *(3072d + oracle)* | **92.2%** (84.4%–97.8%) | **96.7%** | **0.845** | **0.862** (0.788–0.926) | 0/35 *(oracle)* |
| `D_hybrid_gemini` *(RRF, unfiltered)* | 73.3% (60.0%–85.6%) | 76.7% | 0.611 | 0.645 (0.526–0.754) | 10/35 (28.6%) |
| `D_hybrid_gemini_filtered` *(RRF + oracle, locked)* | **92.2%** (84.4%–98.9%) | **96.7%** | 0.813 | 0.845 (0.771–0.911) | 0/35 *(oracle)* |
| `A_dense_qwen3_filtered` *(1024d + oracle)* | 86.7% (76.7%–94.4%) | 88.9% | 0.783 | 0.793 (0.698–0.880) | 0/35 *(oracle)* |
| `D_hybrid_qwen3_filtered` *(1024d + oracle)* | 86.7% (76.7%–95.6%) | 94.4% | 0.779 | 0.807 (0.720–0.883) | 0/35 *(oracle)* |
| `G_bm25_ctx_rerank` *(MiniLM top-20, disabled)* | 78.9% (67.8%–88.9%) | 83.3% | 0.751 | 0.761 (0.648–0.860) | 0/35 *(oracle)* |
| `G_dense_gemini_rerank` *(MiniLM top-20, disabled)* | 80.0% (68.9%–91.1%) | 86.7% | 0.766 | 0.781 (0.674–0.876) | 0/35 *(oracle)* |
| `G_hybrid_gemini_rerank` *(MiniLM top-20, disabled)* | 81.1% (70.0%–91.1%) | 88.9% | 0.776 | 0.793 (0.693–0.882) | 0/35 *(oracle)* |
| `G_hybrid_qwen3_rerank` *(MiniLM top-20, disabled)* | 80.0% (68.9%–91.1%) | 84.4% | 0.757 | 0.770 (0.659–0.867) | 0/35 *(oracle)* |
| `B_bm25_ctx_extracted` *(rule-extracted)* | 83.3% (72.2%–93.3%) | 87.8% | 0.682 | 0.716 (0.618–0.810) | 3/35 (8.6%) |
| **`D_hybrid_gemini_extracted`** *(rule-extracted, realistic)* | **87.8%** (77.8%–95.6%) | **94.4%** | **0.783** | **0.818** (0.733–0.897) | **3/35 (8.6%)** |

### Per-Type Recall@5 (`dev`, `n = 45`)

| Query Type | n | `B_bm25_ctx_filtered` | `A_dense_gemini_filtered` | `D_hybrid_gemini_filtered` | `D_hybrid_gemini_extracted` | `D_hybrid_qwen3_filtered` | `G_hybrid_gemini_rerank` |
|---|---:|---:|---:|---:|---:|---:|---:|
| `direct_lookup` | 14 | 85.7% | **100.0%** | **100.0%** | **100.0%** | 92.9% | 92.9% |
| `exact_identifier` | 6 | 83.3% | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |
| `entity_applicability` | 7 | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |
| `as_of_temporal` | 9 | **88.9%** | **88.9%** | **88.9%** | 77.8% | **88.9%** | 77.8% |
| `kyc_dpdp_multihop` | 4 | 62.5% | 62.5% | **87.5%** | 62.5% | 75.0% | 37.5% |
| `stale_status` | 4 | **75.0%** | **75.0%** | 50.0% | 50.0% | 25.0% | 25.0% |
| `gap_2016_2025` *(partial)* | 1 | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** |

### Temporal-Graph Pre-Filter Ablation (Oracle Entity + Date, `dev`, `n = 45`)

| Variant (`--temporal-filter --include-consolidated`) | Baseline R@5 → Temporal R@5 (95% CI) | R@10 | MRR | nDCG@10 (95% CI) | `as_of_temporal` (n=9) | `stale_status` (n=4) |
|---|---|---:|---:|---:|---:|---:|
| `B_bm25_ctx_filtered` | 85.6% → **90.0%** (81.1%–96.7%) | 93.3% | 0.770 | 0.795 (0.706–0.875) | **100.0%** | 75.0% |
| `A_dense_gemini_filtered` | 92.2% → **97.8%** (94.4%–100.0%) | **98.9%** | **0.893** | **0.904** (0.847–0.954) | **100.0%** | **100.0%** |
| `D_hybrid_gemini_filtered` | 92.2% → **96.7%** (91.1%–100.0%) | **98.9%** | 0.867 | 0.891 (0.834–0.943) | **100.0%** | 75.0% |
| `A_dense_qwen3_filtered` | 86.7% → **88.9%** (80.0%–96.7%) | 91.1% | 0.844 | 0.845 (0.761–0.923) | **100.0%** | 50.0% |
| `D_hybrid_qwen3_filtered` | 86.7% → **90.0%** (81.1%–96.7%) | 96.7% | 0.846 | 0.866 (0.790–0.931) | **100.0%** | 50.0% |

Key takeaways:
- **Dense leaked more than BM25 unfiltered (40.0% vs. 25.7%):** 26.42% exact (34.79% normalized) of the 1,972 chunks across 10 base 2025 Directions repeat verbatim across entity types.
- **Dense vs. Hybrid tie (92.2%):** Not statistically separated (`ΔnDCG@10` [Dense − Hybrid] = `+0.017`, CI `−0.023` to `+0.058`). Hybrid is locked operationally for exact-identifier robustness and BM25 quota fallback.
- **MiniLM reranker disabled (`FM-20`):** `ms-marco-MiniLM-L-12-v2` hurt all 4 tested retrievers (Gemini Hybrid `−11.1 pp` R@5, CI `−20.0` to `−3.3 pp`; `0` wins vs `6` R@5 + `1` R@10 losses; `0/7` regressed gold chunks exceeded 512 tokens).
- Full reports: [ablation_dev.md](../eval/results/ablation_dev.md), [ablation_dev_temporal.md](../eval/results/ablation_dev_temporal.md).

---

## 3. Structured-Identifier PII Guard (`eval/guardrails/pii_eval_150.jsonl`, `n = 150`)

Runs **strictly on user inputs, memory/logs, and LLM outputs** (never corpus ingestion/retrieval). Built on pinned `presidio-analyzer==2.2.366` with `spacy.blank("en")` (`<1` GB host RAM).

| System (`threshold=0.35`, `150` cases) | `IN_AADHAAR` P / R / F1 | Overall Micro P / R / F1 | `aadhaar_formats` (`30`) | `split_sessions` (`15`) | `circulars_years_dates` (`25`) |
|---|---|---|---|---|---|
| **Stock Presidio `2.2.366`** | 72.7% / 18.2% / 29.1% | 82.6% / 34.2% / 48.4% | 5/30 TP | 0/13 TP | `4` `IN_PHONE` FPs |
| **Pre-Fix `regagent` `PiiGuard`** | 94.1% / 72.7% / 82.1% | 94.1% / 85.6% / 89.6% | 73.3% R (`22/30`) | 61.5% R (`8/13`) | `0` FPs (`100%`) |
| **Post-Fix `regagent` `PiiGuard`** | **95.6% / 97.7% / 96.6%** | **94.6% / 95.5% / 95.1%** | **100.0% R (`30/30`)** | **84.6% R (`11/13`)** | **`0` FPs (`100%`)** |

Details, threat model & missed cases: [docs/pii_guard_eval.md](pii_guard_eval.md).

---

## 4. Neon `pgvector` vs. Qdrant Parity (`dev`, `n = 45`, Zero Gemini Embedding Calls)

| Variant | Qdrant `v1.0` R@5 / R@10 / nDCG@10 | Neon `ts_rank_cd` R@5 / R@10 / nDCG@10 | Neon **SQL Okapi BM25** R@5 / R@10 / nDCG@10 | Leak (Qdrant / Neon) |
|---|---|---|---|---|
| `B_bm25_ctx` (unfiltered) | `61.1%` / `65.6%` / `0.515` | `35.56%` / `44.44%` / `0.2711` | **`64.44%` / `68.89%` / `0.5388`** | `9/35` / `14/35` |
| `B_bm25_ctx_filtered` (oracle) | `85.6%` / `91.1%` / `0.740` | `64.44%` / `73.33%` / `0.6081` | **`83.33%` / `84.44%` / `0.7614`** | `0/35` / `0/35` |
| `B_bm25_ctx_extracted` | `83.3%` / `87.8%` / `0.716` | `60.00%` / `68.89%` / `0.5582` | **`80.00%` / `84.44%` / `0.7327`** | `3/35` / `4/35` |
| `A_dense_gemini` (unfiltered) | `67.8%` / `81.1%` / `0.631` | **`67.78%` / `81.11%` / `0.6311`** | **`67.78%` / `81.11%` / `0.6311`** | `14/35` / `14/35` |
| `A_dense_gemini_filtered` (oracle) | `92.2%` / `96.7%` / `0.862` | **`92.22%` / `96.67%` / `0.8617`** | **`92.22%` / `96.67%` / `0.8617`** | `0/35` / `0/35` |
| `A_dense_gemini_filtered_temporal` | `97.8%` / `98.9%` / `0.904` | **`97.78%` / `98.89%` / `0.9044`** | **`97.78%` / `98.89%` / `0.9044`** | `0/35` / `0/35` |
| `D_hybrid_gemini` (unfiltered) | `73.3%` / `76.7%` / `0.645` | `56.67%` / `66.67%` / `0.4791` | **`70.00%` / `78.89%` / `0.6399`** | `10/35` / `9/35` |
| `D_hybrid_gemini_filtered` (oracle) | `92.2%` / `96.7%` / `0.845` | `81.11%` / `86.67%` / `0.7687` | **`90.00%` / `93.33%` / `0.8149`** | `0/35` / `0/35` |
| `D_hybrid_gemini_extracted` | `87.8%` / `94.4%` / `0.818` | `77.78%` / `82.22%` / `0.7227` | **`85.56%` / `92.22%` / `0.7791`** | `3/35` / `5/35` |
| `D_hybrid_gemini_filtered_temporal` | `96.7%` / `98.9%` / `0.891` | `85.56%` / `88.89%` / `0.8141` | **`94.44%` / `95.56%` / `0.8625`** | `0/35` / `0/35` |

*Source: Neon PostgreSQL 18.7 + `pgvector 0.8.7` (`halfvec(3072)` HNSW), `84 MB` DB, measured on `v1.0.0-live` prior to V1.1 Wave 3 `title`/`section_path` DDL & ref-token enhancements. See [DEPLOY.md](../DEPLOY.md) for deployment specs.*
