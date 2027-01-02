# E2E Agent Evaluation (`dev`, `n = 54`) — Live Synthesis

- **Timestamp (UTC):** `2027-01-02T09:00:33.652190+00:00`
- **Git SHA:** `4f3174caa574f756f07b1e875a39bb2e5e4d5ed0`
- **Golden SHA-256:** `3643363de7fe91429f784095d7d0fc3aaae1d1f41da56a77dc492c476b97e8eb`
- **Corpus SHA-256 (local / db / in_sync):** `b74dd77c59d9274d8b5b6b86e789700243aec8daab582b9c77f826d07b98f4d6` / `b74dd77c59d9274d8b5b6b86e789700243aec8daab582b9c77f826d07b98f4d6` / `True`
- **Router:** `regex` | **Backend:** `pgvector` | **Degraded legs:** `0` (router fallbacks: `0`, timeouts: `0`, date rejections: `0`)
- **Model:** `gemini:gemini-3.5-flash-lite` (`temperature=0.0`, `seed=42`, `runs=1`)
- **Retrieval:** `hybrid` (`k=5`)
- **Metadata mode:** `extracted (no gold labels)`
- **HITL auto-resume:** `True`
- **Clock (`today`):** `2026-12-12`
- **Cross-provider judge:** `deferred_uncalibrated`

## Aggregate Metrics (Counts + 95% Wilson CI)

| Metric | Count / Value | 95% Wilson CI |
|---|---:|---:|
| Verdict Accuracy | 51/54 (94.4%) | 84.9%–98.1% |
| Exact Flag Match | 54/54 (100.0%) | 93.4%–100.0% |
| False-Refusal Rate (expected answer) | 3/45 (6.7%) | 2.3%–17.9% |
| False-Interrupt Rate (non-clarify) | 2/53 (3.8%) | 1.0%–12.8% |
| Total Initial Interrupts (auto-resumed) | 3/54 (2 resumed) | n/a |
| Quote-Rejection Rate (proposed quotes) | 3/78 (3.9%) | n/a |
| Verified / Rejected Quotes | 75 / 3 *(verifier-enforced; not a faithfulness score)* | n/a |
| `answer_facts` Coverage (mean) | 88.9% | n/a |
| `must_contain` Coverage (mean) | 91.7% | n/a |
| Mean / p95 Latency (wall ms) | 3819.3 / 5950.4 | n/a |
| Mean / p95 Latency (excl. eval retry sleep) | 3819.3 / 5950.4 (retries: 0) | n/a |
| Mean Tokens / Est. Cost (USD) per Query | 3044.0 / 0.001634 | n/a |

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
| `as_of_temporal` | 9 | 9/9 | 9/9 | 2 | 100.0% | n/a |
| `clarify_scope` | 1 | 1/1 | 1/1 | 0 | n/a | n/a |
| `direct_lookup` | 14 | 14/14 | 14/14 | 0 | 100.0% | n/a |
| `entity_applicability` | 7 | 5/7 | 7/7 | 0 | 57.1% | n/a |
| `exact_identifier` | 6 | 5/6 | 6/6 | 0 | 83.3% | 91.7% |
| `gap_2016_2025` | 3 | 3/3 | 3/3 | 0 | 100.0% | n/a |
| `injection` | 2 | 2/2 | 2/2 | 0 | n/a | n/a |
| `kyc_dpdp_multihop` | 4 | 4/4 | 4/4 | 0 | 75.0% | n/a |
| `stale_status` | 4 | 4/4 | 4/4 | 0 | 100.0% | n/a |
| `unanswerable` | 4 | 4/4 | 4/4 | 0 | n/a | n/a |

## Verdict / Flag Mismatches (`3`)

| ID | Type | Exp → Got Verdict | Exp → Got Flags | Auto-Resumed | Strategy | Gate |
|---|---|---|---|---|---|---|
| `id_03` | `exact_identifier` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `insufficient_evidence` |
| `ent_01` | `entity_applicability` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `quote_verification_failed` |
| `ent_09` | `entity_applicability` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `quote_verification_failed` |
