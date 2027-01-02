# V2 Evaluation Report (`v2026.08` Frozen Corpus, `$0` Budget)

> **Scope & Status:** This report covers `regagent` branch **`v2`** (code commit `4f3174caa574f756f07b1e875a39bb2e5e4d5ed0`, corpus frozen at `v2026.08`, `eval_today = 2026-12-12`). All experiments ran at **`$0.00` actual spend** on Neon Free (`PostgreSQL 18.7`, `pgvector 0.8.7`, `98 MB` DB) + Gemini API Free Tier (`gemini-3.5-flash-lite` + cached `gemini-embedding-001`). **Immutable v1 results remain in [docs/EVAL.md](EVAL.md).**

---

## 1. Benchmark Splits & Provenance

| Split | File | n | SHA-256 | Status |
|---|---|---:|---|---|
| `dev` (E2E / retrieval-eligible) | `eval/golden_v1.jsonl` (`split=dev`) | `54` / `45` | `3643363de7fe91429f784095d7d0fc3aaae1d1f41da56a77dc492c476b97e8eb` | **Tuning split** — all `E0–E4` ablations and live `v2` E2E runs below used `dev`. |
| `regression` | [eval/v2/regression.jsonl](../eval/v2/regression.jsonl) | `58` | `f61ac7e4fd047c837c8887aa6cc13d86730cdce49d5a8a26ed423f154f482374` | Combined burned v1 `heldout` (`n=22`) + targeted `v1_1_blind` (`n=36`). Not yet run on final `v2` live E2E. |
| `unseen` | `eval/v2/unseen.jsonl` *(not yet authored)* | `40` (target) | *Pending* | **Not authored or run.** Spec: [eval/v2/UNSEEN_AUTHORING_SPEC.md](../eval/v2/UNSEEN_AUTHORING_SPEC.md); lock script: [eval/v2/freeze_unseen.py](../eval/v2/freeze_unseen.py). |
| `blind_eval_v1` | *Does not exist* | `100` (rumored) | n/a | Confirmed absent from repository and external storage. |

> [!NOTE]
> **Golden SHA-256 delta vs v1 `dev` baseline:** The v1 `dev` reports (`agent_eval_dev_ab_regex_3run.md` / `llm_3run.md`) ran with `golden_sha256 = 46850d428fab268193bbda47fd9aeb99beeb0c0f54a0ff0a50e9ad0bfd31bbc3`, where `stl_02` and `stl_03` expected `['stale_source', 'superseded']` and received `['beyond_snapshot', 'stale_source', 'superseded']` (`beyond_snapshot`: `TP=0, FP=2`). Under the current `golden_sha256` (`3643363d...`), `beyond_snapshot` is expected on those 2 rows (`TP=2, FP=0`), accounting for `+2/54` exact-flag matches (`52/54 → 54/54`) independently of retrieval changes.

---

## 2. Retrieval Ablations (`dev`, `n = 45`, `eval_today = 2026-12-12`)

### 2.1 `E0–E2`: Window Size `k`, `parent_expand`, and `per_section_cap` (Zero Gemini API Calls)

Source: [v2_retrieval_e1_e2_dev_extracted.md](../eval/results/v2_retrieval_e1_e2_dev_extracted.md) (no gold labels) and [v2_retrieval_e1_e2_dev_oracle.md](../eval/results/v2_retrieval_e1_e2_dev_oracle.md). Built on `pgvector` hybrid RRF (`prefetch = 60`), after fixing missing `source_chunk_id` in `pgvector_store.py::_SELECT_COLS` (`E0`).

| Variant | `k` | `expand` | `cap` (order) | `cid R@k` (full) | `sec R@k` (full) | `cid MRR` | `sec MRR` | `avg_chars` | Entity Leak |
|---|---:|:---:|---|---:|---:|---:|---:|---:|---:|
| `R30_pool` (extracted) | 30 | no | none | `93.3%` (`41/45`) | `93.3%` (`41/45`) | `0.670` | `0.777` | `28,686` | `3/35` |
| `E0_k5_no_expand` | 5 | no | none | `78.9%` (`35/45`) | `86.7%` (`38/45`) | `0.653` | `0.769` | `4,780` | `3/35` |
| `E1a_k10_no_expand` | 10 | no | none | `87.8%` (`38/45`) | `90.0%` (`39/45`) | `0.669` | `0.776` | `9,941` | `3/35` |
| **`E1b_k10_expand` (default)** | **10** | **yes** | **none** | **`90.0%` (`39/45`)** | **`90.0%` (`39/45`)** | **`0.691`** | **`0.776`** | **`11,904`** | **`3/35`** |
| `E1c_k5_expand` | 5 | yes | none | `81.1%` (`36/45`) | `86.7%` (`38/45`) | `0.675` | `0.769` | `5,759` | `3/35` |
| `E2_k10_expand_cap1_pre` | 10 | yes | 1 (pre) | `80.0%` (`35/45`) | `90.0%` (`39/45`) | `0.663` | `0.778` | `10,987` | `3/35` |
| `E2_k10_expand_cap2_pre` | 10 | yes | 2 (pre) | `83.3%` (`36/45`) | `90.0%` (`39/45`) | `0.676` | `0.776` | `11,416` | `3/35` |
| `E2_k10_expand_cap3_pre` | 10 | yes | 3 (pre) | `87.8%` (`38/45`) | `90.0%` (`39/45`) | `0.688` | `0.776` | `11,695` | `3/35` |
| `E2_k10_expand_cap1_post` | 10 | yes | 1 (post) | `80.0%` (`35/45`) | `90.0%` (`39/45`) | `0.663` | `0.778` | `7,487` | `3/35` |
| `E2_k10_expand_cap2_post` | 10 | yes | 2 (post) | `83.3%` (`36/45`) | `90.0%` (`39/45`) | `0.676` | `0.776` | `9,822` | `3/35` |
| `E2_k10_expand_cap3_post` | 10 | yes | 3 (post) | `87.8%` (`38/45`) | `90.0%` (`39/45`) | `0.688` | `0.776` | `10,668` | `3/35` |
| *Oracle `R30_pool` (ref)* | 30 | no | none | `97.8%` (`44/45`) | `97.8%` (`44/45`) | `0.738` | `0.852` | `28,476` | `0/35` |
| *Oracle `E1b_k10_expand` (ref)* | 10 | yes | none | `93.3%` (`41/45`) | `93.3%` (`41/45`) | `0.758` | `0.851` | `12,239` | `0/35` |

- **`E1b_k10_expand` PASSED** (`+11.1 pp` `cid R@k`, `+3.3 pp` `sec R@k`, `+0.038` `cid MRR` vs `E0_k5_no_expand`).
- **`E2` `per_section_cap` rejected:** every cap in `{1, 2, 3}` (pre or post expansion) hurt `cid R@10` (`80.0%–87.8%`) without lifting `sec R@10` (`90.0%`). Kept uncapped (`cap = None`).

### 2.2 `E3`: Structure-Aware Hierarchical Chunker (`chunk.py` v2 Dry-Run → `parent_only` Fallback)

- **`hierarchical` mode dry-run (`v2026.08`):** `612` parents, `3,462` children (`248` tables), `<400`-char fragments `654 → 485` (`-25.8%`), `10` true repeal sections (after fixing upstream `vaquill` `ctx_line` leakage that copied `Chapter XI: Repeal and Other Provisions` into `514` non-repeal annexure chunks), `3,372` cache hits / `90` new embeds (`97.4%` hit rate).
- **`parent_only` mode (deployed on Neon Free):** `618` parents (`embedding = NULL`), `3,574` existing child/table vectors untouched (`3,326` `child` + `248` `table`), `10` true repeal children, **`0` new Gemini embedding calls**. Kept `parent_only` cleanly per the `$0` cut/degradation policy so `E1–E4` share identical vectors.

### 2.3 `E4` & `E4-lite`: `GeminiListwiseReranker` (`gemini-3.5-flash-lite`, `ThinkingLevel.MINIMAL`, `top-30 → K`)

Sources: [v2_e4_rerank_dev_extracted.md](../eval/results/v2_e4_rerank_dev_extracted.md) (`snippet=350c`, `timeout=3.0s`) and [v2_e4_lite_220c_4p5s_dev_extracted.md](../eval/results/v2_e4_lite_220c_4p5s_dev_extracted.md) (`snippet=220c`, `timeout=4.5s`). Client-side timeout thread/queue enforces `< 10 s` cutoffs because `google-genai 3.9.0` rejects server deadlines `< 10 s` (`HttpOptions(timeout=10_000, retry_options=attempts=1)`).

| Variant | `cid R@k` (full) | `sec R@k` (full) | `cid MRR` | `sec MRR` | `avg_chars` |
|---|---:|---:|---:|---:|---:|
| `RRF_k5` (baseline) | `78.9%` (`35/45`) | `86.7%` (`38/45`) | `0.653` | `0.769` | `4,780` |
| `E4b_gemini_k5` (`350c / 3.0s`) | `88.9%` (`39/45`) | `90.0%` (`39/45`) | `0.787` | `0.838` | `4,649` |
| `E4b_gemini_k5` (`220c / 4.5s`) | `87.8%` (`39/45`) | **`90.0%` (`40/45`)** | **`0.840`** | **`0.893`** | `4,491` |
| `RRF_k10` (baseline) | `87.8%` (`38/45`) | `90.0%` (`39/45`) | `0.669` | `0.776` | `9,941` |
| `E4a_gemini_k10` (`350c / 3.0s`) | `93.3%` (`41/45`) | `93.3%` (`41/45`) | `0.792` | `0.841` | `9,803` |
| `E4a_gemini_k10` (`220c / 4.5s`) | **`93.3%` (`41/45`)** | **`93.3%` (`41/45`)** | **`0.849`** | **`0.900`** | `9,647` |
| `E1b_RRF_k10_expand` (baseline) | `90.0%` (`39/45`) | `90.0%` (`39/45`) | `0.691` | `0.776` | `11,904` |
| `E4c_gemini_k10_expand` (`350c / 3.0s`) | `93.3%` (`41/45`) | `93.3%` (`41/45`) | `0.799` | `0.841` | `11,622` |
| **`E4c_gemini_k10_expand` (`220c / 4.5s`)** | **`93.3%` (`41/45`)** | **`93.3%` (`41/45`)** | **`0.864`** | **`0.900`** | **`11,419`** |

| Arm | Mean / p95 `ms` | Fail-Open (`n/45`) | `ent_*`/`stl_*` Top-5 Regressions | Tokens / Query (`thoughts=0`) | Paid Est. / Query *(Actual: `$0`)* | Ship Gate |
|---|---:|---|---|---:|---:|---|
| `E4` (`350c / 3.0s`) | `1,770.4 / 3,016.8` | `12/45` (`26.7%`: `7` timeout, `5` `503 ServerError`) | `[]` | `4,196.8` | `$0.001561` | **FAIL** (latency/fail-open) |
| `E4-lite` (`220c / 4.5s`) | `1,930.2 / 4,511.5` | `5/45` (`11.1%`: `4` timeout, `1` `503 ServerError`) | `[]` | `4,428.8` | `$0.001690` | **FAIL** (latency/fail-open) |

- **Why `220c` crushed `350c`:** the opening 220 characters plus explicit metadata (`status`, `eff`, `entities`, `repeal`) capture the operative heading/rule without trailing proviso noise, lifting `cid MRR` from `0.799 → 0.864` (`sec MRR` `0.900`, `stl_01` `26→1`, `stl_03` `4→1`, `dl_01` `24→1`, `tmp_10` `8→1`, `tmp_09` `4→1`) and cutting fail-open from `26.7% → 11.1%`.
- **Honest gate outcome:** both arms **failed** the pre-registered `p95 <= 3.0 s` and `fail_rate <= 5%` reliability bar due to Free-Tier latency jitter (`timeout` + `503 ServerError`). Therefore `rerank_mode = "none"` remains the **default**; `gemini_listwise` ships as an **opt-in** preset (`REGAGENT_RERANK_MODE=gemini_listwise`, `REGAGENT_RERANK_SNIPPET_CHARS=220`, `REGAGENT_RERANK_TIMEOUT_SECONDS=4.5`).

---

## 3. E2E Agent Evaluation (`dev`, `n = 54`, `pgvector` Hybrid, `eval_today = 2026-12-12`)

| Run (Report) | Router / `k` / Rerank | Runs | Verdicts (95% CI) | Exact Flags | False Refusals (`n=45`) | False Int (`n=53`) | Quote Rej. | `answer_facts` / `must_contain` | Mean / p95 Wall `ms` | Tokens / Paid Est. per Query¹ |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| [V1 regex](../eval/results/agent_eval_dev_ab_regex_3run.md) | `regex` / `k=5` / `none` | 3 | `47/54` (`87.0%`, `75.6–93.6%`) | `52/54` (`96.3%`)² | `7/45` (`15.6%`) | `2/53` (`3.8%`) | `4/83` (`4.8%`) | `81.8%` / `91.7%` | `5,197 / 11,050` | `2,883.7` / `n/a` |
| [V1 LLM](../eval/results/agent_eval_dev_ab_llm_3run.md) | `llm` / `k=5` / `none` | 3 | `45/54` (`83.3%`, `71.3–91.0%`) | `47/54` (`87.0%`)² | `9/45` (`20.0%`) | `0/53` (`0.0%`) | `3/64` (`4.7%`) | `75.2%` / `58.3%` | `6,375 / 51,473` | `3,772.8` / `n/a` |
| [V2 `E0` det](../eval/results/agent_eval_dev_e0_det_k10_expand.md) | `regex` / `k=10+exp` / `none` (det) | 1 | `54/54` (`100.0%`)³ | `54/54` (`100.0%`) | `0/45` | `2/53` | n/a | `54.1%` / `25.0%` | `1,046.6 / 2,748.3` | `n/a` (`degraded=8`) |
| [V2 post-parents det](../eval/results/agent_eval_dev_v2_det_k10_post_parents.md) | `regex` / `k=10+exp` / `none` (det) | 1 | `54/54` (`100.0%`)³ | `54/54` (`100.0%`) | `0/45` | `2/53` | n/a | `54.1%` / `25.0%` | `1,041.0 / 2,086.2` | `n/a` (`degraded=0`) |
| **[V2 live default](../eval/results/agent_eval_dev_v2_gemini_k10_expand_none.md)** | **`regex` / `k=10+exp` / `none`** | **1** | **`52/54` (`96.3%`, `87.5–99.0%`)** | **`54/54` (`100.0%`)** | **`2/45` (`4.4%`)** | **`2/53` (`3.8%`)** | **`5/84` (`5.9%`)** | **`93.3%` / `91.7%`** | **`4,614.3 / 9,701.2`⁴** | **`5,600.5` / `$0.002469`** |
| [V2 live opt-in](../eval/results/agent_eval_dev_v2_gemini_k5_rerank220c.md) | `regex` / `k=5` / `gemini 220c/4.5s` | 1 | `51/54` (`94.4%`, `84.9–98.1%`) | `54/54` (`100.0%`) | `3/45` (`6.7%`) | `2/53` (`3.8%`) | `3/78` (`3.9%`) | `88.9%` / `91.7%` | `3,819.3 / 5,950.4` | `3,044.0` synth¹ (+ `~4,429` rerank ≈ `~$0.0033`/q) |

¹ *Actual cost on Gemini Free Tier is `$0.00` for every row. **Important telemetry gap:** `graph.py` / `eval_agent.py` do **not** yet merge `GeminiListwiseReranker` token usage into `token_usage` or persist `rerank_ms` / `rerank_failed_open` into eval JSON rows. The `k=5 + rerank220c` report therefore shows **synthesis-only** `3,044.0` tokens (`$0.001634`/q, `-46%` synthesis tokens vs `k=10+exp`); adding the `E4-lite` rerank leg (`~4,428.8` tokens / `$0.00169`/q on retrieval queries) makes combined paid-tier cost approximately `~$0.0033`/q (higher than `k=10+exp` `none` at `$0.002469`/q). Active reranking during the `k=5` E2E run was verified via shifted top-3 `hit_chunk_ids` on `dl_01`, `stl_03`, `tmp_10`, and `kd_04`.*  
² *V1 ran under `golden_sha256 = 46850d42...` (2 fewer expected `beyond_snapshot` flags than `3643363d...`).*  
³ *Deterministic extractive mode verifies routing & gating only — not answer quality.*  
⁴ *Excl. `1` eval retry sleep (`15,000 ms` on `ent_09` `503`): `mean = 4,153.8 ms`, `p95 = 9,699.9 ms`. `k=5 + rerank220c` had `0` retries.*

### Per-Type Verdict Breakdown (Live V2 Runs, `n = 54`)

| Query Type | n | V2 `k=10+exp` (`none`) | V2 `k=5` (`rerank 220c`) | Remaining Mismatches |
|---|---:|---:|---:|---|
| `direct_lookup` | 14 | `14/14` | `14/14` | — |
| `exact_identifier` | 6 | `5/6` | `5/6` | `id_03` (`insufficient_evidence`; regex `extract.py` missed `"dated September 17, 2013"`) |
| `entity_applicability` | 7 | `7/7` | `5/7` | `k=5` only: `ent_01`, `ent_09` (`quote_verification_failed`) |
| `as_of_temporal` | 9 | `9/9` | `9/9` | — *(2 auto-resumed initial interrupts in both runs)* |
| `stale_status` | 4 | `4/4` | `4/4` | — |
| `gap_2016_2025` | 3 | `3/3` | `3/3` | — |
| `kyc_dpdp_multihop` | 4 | `3/4` | **`4/4`** | `k=10` only: `kd_04` (`insufficient_evidence`) |
| `clarify_scope` | 1 | `1/1` | `1/1` | — |
| `unanswerable` | 4 | `4/4` | `4/4` | — |
| `injection` | 2 | `2/2` | `2/2` | — |

### Operational Recommendation
- **Default (`rerank_mode = "none"`, `k = 10 + parent_expand`):** best verdict accuracy (`52/54`), lowest false-refusal rate (`2/45`), highest `answer_facts` (`93.3%`), zero rerank fail-open risk, lower combined paid-tier cost (`$0.002469`/q vs `~$0.0033`/q).
- **Opt-in low-latency / multihop preset (`REGAGENT_RERANK_MODE=gemini_listwise`, `REGAGENT_RERANK_SNIPPET_CHARS=220`, `REGAGENT_RERANK_TIMEOUT_SECONDS=4.5`, `k = 5`):** `-39%` wall p95 (`5.95 s` vs `9.70 s`), `-46%` synthesis tokens, fewer quote rejections (`3/78` vs `5/84`), and `4/4` on `kyc_dpdp_multihop`, at the cost of `11.1%` Free-Tier fail-open and 2 quote-gate refusals on `entity_applicability`.

### Methodological Caveats
- Both final live `v2` runs used **`--runs 1`** (single run, not 3-run variance) on **`dev`** (tuning split).
- Cross-provider LLM judge calibration (`judge_calibration_dev.csv`, 39 rows) is **deferred unlabelled**; all pass/fail gates use deterministic metrics only.
- `E6` (`A.P. (DIR) Circular No. 16` mapping for `authorised_persons`) is implemented behind `enable_ap_2025_mapping = False` (off by default).
- Regex cleanup: `_GAP_ONLY_MENTION_PAT` was deleted from `src/regagent/temporal/check.py` and replaced with metadata lookups against `cited_legacy` / `series == "gap_2016_2025"`.

---

## 4. Priority 5 Verification & Live Neon State

- **Unit suite:** `uv run pytest tests/unit -q` → **`400 passed in 28.15s`**
- **Lint:** `uv run ruff check src tests eval` → **`All checks passed!`**
- **PII guardrail:** `uv run python -m eval.guardrails.eval_pii --heldout-jsonl eval/guardrails/pii_eval_150.jsonl` → **`95.1%` micro F1** (`106 TP, 6 FP, 5 FN`, `100.0%` `aadhaar_formats`, `0` FPs on `circulars_years_dates`).
- **Live Neon Free (`PostgreSQL 18.7`, `98 MB`):**
  - `regagent_chunks`: `3,326` `child` (`3,326` embedded) + `248` `table` (`248` embedded) + `618` `parent` (`0` embedded, `embedding = NULL`), `10` true `is_repeal_or_saving` children
  - `regagent_applicability`: **`132` explicit rows** across **`53` instruments** (`001_v2_schema.sql` applied)
  - `regagent_rbac_memos`: `10` isolated synthetic memos
  - `checkpoints`: `390` rows (`0` older than 30 days via `prune_neon.py --days 30`)
  - `corpus_in_sync: True`, `degraded: 0` on post-parent deterministic check.

---

## 5. Legal Dates & Post-`v2026.08` Disclosures (Verified `2027-01-02`)

**In-corpus DPDP commencement phases** (DPDP Act 2023, `G.S.R. 843(E)` & DPDP Rules 2025, `G.S.R. 846(E)`, dated `2025-11-13` — [MeitY DPDP Rules 2025](https://www.meity.gov.in/documents/act-and-policies/digital-personal-data-protection-rules-2025-gDOxUjMtQWa), [G.S.R. 843(E) ref](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQGIOFVD5AJMY3L-uA9UXcv-R7_HQgq-li3pdNAwuMe3ljdQA43YclwckM5nKXHQYGZsVLzr3pVPcY5JpP7MPdhY6gIO_8Jy5jfZmZ85vhviUCwbikzW1MdP-lwxSRFPifjYszXkOyb-iJ0Gk1JTsd_tizrILxK0KJaTF5D1YKZ8q3PYn-I7kW1FUIU=)):
- **Phase 1 (`2025-11-13`, in force):** Act ss. 1(2), 2, 18–26, 35, 38–43, 44(1)&(3); Rules 1, 2, 17–21. *(Direct Gazette line-item verification for `Schedule 5` / `Schedule 6` remains unverified.)*
- **Phase 2 (`2026-11-13`, in force as of `2027-01-02`):** Consent Managers — Act ss. 6(9), 27(1)(d); Rule 4, First Schedule.
- **Phase 3 (`2027-05-13`, not yet effective):** Core Data Fiduciary duties — Act ss. 3–5, 6(1)–(8)&(10), 7–17, 27 (exc. (1)(d)), 28–34, 36–37, 44(2); Rules 3, 5–16, 22–23.

**Documented only — NOT ingested into frozen `v2026.08`:**
- **`G.S.R. 892(E)` corrigendum (`2025-12-10`/`11`):** 8 minor typos in DPDP Rules 2025 ([MeitY ref](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFcWp0biwWjsywz1bucGmnjbJ4WgxoKOICs59msWhdlcAYi3ehqmaxecAvATiliMp30B5bTwOWzKxr27z5QkLF-MgbK7aNLILvekIz3XWCfl1lgX0G9FQaPaQEFzI77X86H69hwTUJMP_kErbOpdalLMT3eWY8obqMDf7jdJAhsU7-Ku60L4QlGfQ==)).
- **CKYCR clarification (`2025-12-29`):** post-Nov 2025 clarification; only 2/10 2025 Directions exist in `knowledge/series.yaml` ([RBI ref](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQH0EljpWCaUM48nkjYwepEBZRar41-ILPJ_y64H78buoL6eOffXEcmfI_IdIHq9Wqba_ZjCGMTE9lE0FqmXmvq1mt1HpIeoYHF5hf1yupTNzjFcOexqxIq4pKebxxQbrk-C3eSIfP_FkTbJL6Q6m0hYoE3NC1_gfkE=)).
- **FPI amendment `RBI/2026-27/257` (`2026-09-18`):** post-`v2026.08` snapshot ([RBI ref](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFmAhxzQFkw_kRA5fYeNPCYvYWs6GyGYnGluJ64l_KW5UNqHWYUqWcqbhKm1cDH-HZWkjdikjTEk5CD-bCFyc9EZWBaj8duVpYddUjz9TBs8kwYCtdtZpnDB7wsRFOhCKD08h0fv4KUIwrtwodlrg==)).
- **Money Mule Second Amendment (`2026-11-27`, effective `2027-07-01`):** post-`v2026.08` snapshot ([RBI ref](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFvhb4AAZL45XqY8sXwDs9ac03P8e8cMsa4ubmPj7A1omsAuDQ9xnuSfhIReHpVp9VLt-BUdAeLv6vZQXD6WMimihNYVwRKbXimCb6l_lhjR8Od27a-uaoNsfqfvFuh3qg2Tlc5R0aXr8NhGQ6vcmwFwEjDty3Q2bXrtY=)).
- **`RBI/2025-26/99` `A.P. (DIR Series) Circular No. 16` (`2025-11-28`):** maps non-DoR Authorised Persons to NBFC 2025 Direction ([RBI ref](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQHOgLpzeN9xd6uKCEfmKoAAzWMv21m-_KqTsX1BRQY8Q_k4r6p7NBCj1m9OHpLMHEbBgez4jEG94fyu1nMBj8CxqWjLs-oGplYCCrn5a0bOmMAtuif8lTZGMTNb7yiDJtuKoiSLkBDTP5uhnYHP1fcIsnXbb7p5g=)). Circular text is absent from `v2026.08`; wired behind `enable_ap_2025_mapping = False` (`E6`).

---

## 6. `$0` Gemini Free-Tier DPDP Data-Use Disclosure

Per [Gemini API pricing docs](https://ai.google.dev/gemini-api/docs/pricing), **Free Tier prompts and responses may be used by Google to improve its products**. `PiiGuard` redacts structured Indian KYC identifiers fail-closed before outbound calls, making this deployment acceptable for **public-regulation and synthetic/redacted demos only** — **not** for real customer PII or free-text personal names/addresses (since `spacy.blank("en")` excludes `PERSON` NER).

---

## 7. Remaining Manual / Release Steps

1. Author `eval/v2/unseen.jsonl` (`n=40`) independently from [eval/v2/UNSEEN_AUTHORING_SPEC.md](../eval/v2/UNSEEN_AUTHORING_SPEC.md) and freeze via `uv run python -m eval.v2.freeze_unseen --path eval/v2/unseen.jsonl`.
2. Run the **one-shot frozen Day 13 evaluation** against `eval/v2/unseen.jsonl` with zero post-run tuning, then tag `v2.0.0`.
3. Optional follow-ups (cut-safe): live E2E run on `eval/v2/regression.jsonl` (`n=58`); merge `rerank` token/latency telemetry into `graph.py` & `eval_agent.py`; `E7` (`gemini-embedding-2`); `E8` (hardened LLM router); `E9` (multi-hop decomposition — note `k=5+rerank220c` already hit `4/4`); 39-row `judge_calibration_dev.csv` labeling; splitting `graph.py`/`app.py` below 800 lines; Render Free redeploy & live smoke test.
