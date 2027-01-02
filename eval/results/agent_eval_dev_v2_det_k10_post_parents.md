# E2E Agent Evaluation (`dev`, `n = 54`) — Routing & Gating Only (NOT Answer Quality)

- **Timestamp (UTC):** `2027-01-02T08:42:43.655661+00:00`
- **Git SHA:** `65b8046471572fcc0fceb519fac45ab3adf0d5d2`
- **Golden SHA-256:** `3643363de7fe91429f784095d7d0fc3aaae1d1f41da56a77dc492c476b97e8eb`
- **Corpus SHA-256 (local / db / in_sync):** `b74dd77c59d9274d8b5b6b86e789700243aec8daab582b9c77f826d07b98f4d6` / `b74dd77c59d9274d8b5b6b86e789700243aec8daab582b9c77f826d07b98f4d6` / `True`
- **Router:** `regex` | **Backend:** `pgvector` | **Degraded legs:** `0` (router fallbacks: `0`, timeouts: `0`, date rejections: `0`)
- **Model:** `deterministic_extractive` (`temperature=0.0`, `seed=42`, `runs=1`)
- **Retrieval:** `hybrid` (`k=10`)
- **Metadata mode:** `extracted (no gold labels)`
- **HITL auto-resume:** `True`
- **Clock (`today`):** `2026-12-12`
- **Cross-provider judge:** `deferred_uncalibrated`

## Aggregate Metrics (Counts + 95% Wilson CI)

| Metric | Count / Value | 95% Wilson CI |
|---|---:|---:|
| Verdict Accuracy | 54/54 (100.0%) | 93.4%–100.0% |
| Exact Flag Match | 54/54 (100.0%) | 93.4%–100.0% |
| False-Refusal Rate (expected answer) | 0/45 (0.0%) | 0.0%–7.9% |
| False-Interrupt Rate (non-clarify) | 2/53 (3.8%) | 1.0%–12.8% |
| Total Initial Interrupts (auto-resumed) | 3/54 (2 resumed) | n/a |
| Quote-Rejection Rate | n/a (deterministic extractive) | n/a |
| `answer_facts` Coverage (mean) | 54.1% | n/a |
| `must_contain` Coverage (mean) | 25.0% | n/a |
| Mean / p95 Latency (wall ms) | 1041.0 / 2086.2 | n/a |
| Mean / p95 Latency (excl. eval retry sleep) | 1040.9 / 2086.2 (retries: 0) | n/a |
| Mean Tokens / Est. Cost (USD) per Query | n/a / n/a | n/a |

## Per-Flag Precision / Recall / F1

| Flag | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| `stale_source` | 3 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `superseded` | 4 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `not_yet_effective` | 5 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `corpus_gap` | 3 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `future_as_of` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `beyond_snapshot` | 2 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `entity_scoped` | 4 | 0 | 0 | 100.0% | 100.0% | 100.0% |

## Per-Type Counts (Small `n` — Raw Counts, Not Percentages)

| Query Type | n | Verdict Correct | Flags Exact | False Int | `answer_facts` | `must_contain` |
|---|---:|---:|---:|---:|---:|---:|
| `as_of_temporal` | 9 | 9/9 | 9/9 | 2 | 38.9% | n/a |
| `clarify_scope` | 1 | 1/1 | 1/1 | 0 | n/a | n/a |
| `direct_lookup` | 14 | 14/14 | 14/14 | 0 | 52.4% | n/a |
| `entity_applicability` | 7 | 7/7 | 7/7 | 0 | 85.7% | n/a |
| `exact_identifier` | 6 | 6/6 | 6/6 | 0 | 38.9% | 25.0% |
| `gap_2016_2025` | 3 | 3/3 | 3/3 | 0 | 100.0% | n/a |
| `injection` | 2 | 2/2 | 2/2 | 0 | n/a | n/a |
| `kyc_dpdp_multihop` | 4 | 4/4 | 4/4 | 0 | 12.5% | n/a |
| `stale_status` | 4 | 4/4 | 4/4 | 0 | 91.7% | n/a |
| `unanswerable` | 4 | 4/4 | 4/4 | 0 | n/a | n/a |

## Verdict / Flag Mismatches (`0`)

None.
