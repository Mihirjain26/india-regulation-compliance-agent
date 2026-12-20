# E2E Agent Evaluation (`dev`, `n = 54`) — Routing & Gating Only (NOT Answer Quality)

- **Timestamp (UTC):** `2026-12-19T14:11:41.045895+00:00`
- **Git SHA:** `f3e47629b44b3adb4d66f9ac52319cccb36e2b7d`
- **Golden SHA-256:** `46850d428fab268193bbda47fd9aeb99beeb0c0f54a0ff0a50e9ad0bfd31bbc3`
- **Model:** `deterministic_extractive` (`temperature=0.0`, `runs=1`)
- **Retrieval:** `hybrid` (`k=5`)
- **Metadata mode:** `extracted (no gold labels)`
- **HITL auto-resume:** `True`
- **Clock (`today`):** `2026-12-12`
- **Cross-provider judge:** `deferred_uncalibrated`

## Aggregate Metrics (Counts + 95% Wilson CI)

| Metric | Count / Value | 95% Wilson CI |
|---|---:|---:|
| Verdict Accuracy | 54/54 (100.0%) | 93.4%–100.0% |
| Exact Flag Match | 50/54 (92.6%) | 82.5%–97.1% |
| False-Interrupt Rate (non-clarify) | 5/53 (9.4%) | 4.1%–20.2% |
| Total Initial Interrupts (auto-resumed) | 6/54 (5 resumed) | n/a |
| Quote-Grounded Answer Rate | n/a (deterministic extractive) | n/a |
| `answer_facts` Coverage (mean) | 59.3% | n/a |
| `must_contain` Coverage (mean) | 41.7% | n/a |
| Mean Latency (ms) | 2989.2 | n/a |

## Per-Flag Precision / Recall / F1

| Flag | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| `stale_source` | 3 | 1 | 0 | 75.0% | 100.0% | 85.7% |
| `superseded` | 4 | 1 | 0 | 80.0% | 100.0% | 88.9% |
| `not_yet_effective` | 5 | 2 | 0 | 71.4% | 100.0% | 83.3% |
| `corpus_gap` | 3 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `future_as_of` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `entity_scoped` | 3 | 0 | 1 | 100.0% | 75.0% | 85.7% |

## Per-Type Counts (Small `n` — Raw Counts, Not Percentages)

| Query Type | n | Verdict Correct | Flags Exact | False Int | `answer_facts` | `must_contain` |
|---|---:|---:|---:|---:|---:|---:|
| `as_of_temporal` | 9 | 9/9 | 8/9 | 2 | 44.4% | n/a |
| `clarify_scope` | 1 | 1/1 | 1/1 | 0 | n/a | n/a |
| `direct_lookup` | 14 | 14/14 | 13/14 | 0 | 59.5% | n/a |
| `entity_applicability` | 7 | 7/7 | 7/7 | 0 | 92.9% | n/a |
| `exact_identifier` | 6 | 6/6 | 5/6 | 0 | 27.8% | 41.7% |
| `gap_2016_2025` | 3 | 3/3 | 2/3 | 0 | 100.0% | n/a |
| `injection` | 2 | 2/2 | 2/2 | 0 | n/a | n/a |
| `kyc_dpdp_multihop` | 4 | 4/4 | 4/4 | 3 | 37.5% | n/a |
| `stale_status` | 4 | 4/4 | 4/4 | 0 | 91.7% | n/a |
| `unanswerable` | 4 | 4/4 | 4/4 | 0 | n/a | n/a |

## Verdict / Flag Mismatches (`4`)

| ID | Type | Exp → Got Verdict | Exp → Got Flags | Auto-Resumed | Strategy | Gate |
|---|---|---|---|---|---|---|
| `id_06` | `exact_identifier` | `answer` → `answer` | `[]` → `['not_yet_effective']` | `False` | `single_hop` | `None` |
| `tmp_04` | `as_of_temporal` | `answer` → `answer` | `[]` → `['stale_source', 'superseded']` | `True` | `repeal_boost` | `None` |
| `gap_03` | `gap_2016_2025` | `refuse` → `refuse` | `['corpus_gap']` → `['corpus_gap', 'not_yet_effective']` | `False` | `single_hop` | `temporal_coverage_gap` |
| `clr_02` | `direct_lookup` | `answer` → `answer` | `['entity_scoped']` → `[]` | `False` | `single_hop` | `None` |
