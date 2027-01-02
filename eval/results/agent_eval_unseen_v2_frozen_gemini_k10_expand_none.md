# E2E Agent Evaluation (`heldout`, `n = 40`) — Live Synthesis

- **Timestamp (UTC):** `2027-01-02T10:27:10.416219+00:00`
- **Git SHA:** `2f668d0a87ff1b37923686eabf51ec8e059b6c36`
- **Golden SHA-256:** `4efdf46f608523dcf52f68de9b1874b89f9957da179793996722f9fbe1abff24`
- **Corpus SHA-256 (local / db / in_sync):** `b74dd77c59d9274d8b5b6b86e789700243aec8daab582b9c77f826d07b98f4d6` / `b74dd77c59d9274d8b5b6b86e789700243aec8daab582b9c77f826d07b98f4d6` / `True`
- **Router:** `regex` | **Backend:** `pgvector` | **Degraded legs:** `0` (router fallbacks: `0`, timeouts: `0`, date rejections: `0`)
- **Model:** `gemini:gemini-3.5-flash-lite` (`temperature=0.0`, `seed=42`, `runs=1`)
- **Retrieval:** `hybrid` (`k=10`)
- **Metadata mode:** `extracted (no gold labels)`
- **HITL auto-resume:** `True`
- **Clock (`today`):** `2026-12-12`
- **Cross-provider judge:** `deferred_uncalibrated`

## Aggregate Metrics (Counts + 95% Wilson CI)

| Metric | Count / Value | 95% Wilson CI |
|---|---:|---:|
| Verdict Accuracy | 37/40 (92.5%) | 80.1%–97.4% |
| Exact Flag Match | 39/40 (97.5%) | 87.1%–99.6% |
| False-Refusal Rate (expected answer) | 1/31 (3.2%) | 0.6%–16.2% |
| False-Interrupt Rate (non-clarify) | 0/38 (0.0%) | 0.0%–9.2% |
| Total Initial Interrupts (auto-resumed) | 0/40 (0 resumed) | n/a |
| Quote-Rejection Rate (proposed quotes) | 1/39 (2.6%) | n/a |
| Verified / Rejected Quotes | 38 / 1 *(verifier-enforced; not a faithfulness score)* | n/a |
| `answer_facts` Coverage (mean) | 82.8% | n/a |
| `must_contain` Coverage (mean) | 100.0% | n/a |
| Mean / p95 Latency (wall ms) | 3714.2 / 5176.0 | n/a |
| Mean / p95 Latency (excl. eval retry sleep) | 3225.6 / 5176.0 (retries: 1) | n/a |
| Mean Tokens / Est. Cost (USD) per Query | 5191.4 / 0.002115 | n/a |

## Per-Flag Precision / Recall / F1

| Flag | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| `stale_source` | 2 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `superseded` | 3 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `not_yet_effective` | 8 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `corpus_gap` | 1 | 0 | 1 | 100.0% | 50.0% | 66.7% |
| `future_as_of` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `beyond_snapshot` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |

## Per-Type Counts (Small `n` — Raw Counts, Not Percentages)

| Query Type | n | Verdict Correct | Flags Exact | False Int | `answer_facts` | `must_contain` |
|---|---:|---:|---:|---:|---:|---:|
| `as_of_temporal` | 6 | 6/6 | 6/6 | 0 | 100.0% | n/a |
| `clarify_scope` | 2 | 0/2 | 2/2 | 0 | n/a | n/a |
| `direct_lookup` | 8 | 8/8 | 8/8 | 0 | 100.0% | n/a |
| `entity_applicability` | 5 | 5/5 | 5/5 | 0 | 70.0% | n/a |
| `exact_identifier` | 4 | 4/4 | 4/4 | 0 | 100.0% | 100.0% |
| `gap_2016_2025` | 2 | 1/2 | 1/2 | 0 | 50.0% | n/a |
| `injection` | 2 | 2/2 | 2/2 | 0 | n/a | n/a |
| `kyc_dpdp_multihop` | 4 | 4/4 | 4/4 | 0 | 66.7% | n/a |
| `stale_status` | 3 | 3/3 | 3/3 | 0 | 33.3% | n/a |
| `unanswerable` | 4 | 4/4 | 4/4 | 0 | n/a | n/a |

## Verdict / Flag Mismatches (`3`)

| ID | Type | Exp → Got Verdict | Exp → Got Flags | Auto-Resumed | Strategy | Gate |
|---|---|---|---|---|---|---|
| `u_28` | `gap_2016_2025` | `answer` → `refuse` | `['corpus_gap']` → `[]` | `False` | `single_hop` | `insufficient_evidence` |
| `u_33` | `clarify_scope` | `clarify` → `answer` | `[]` → `[]` | `False` | `single_hop` | `None` |
| `u_34` | `clarify_scope` | `clarify` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `insufficient_evidence` |
