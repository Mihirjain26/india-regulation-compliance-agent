# E2E Agent Evaluation (`heldout`, `n = 22`) — Routing & Gating Only (NOT Answer Quality)

- **Timestamp (UTC):** `2026-12-19T14:12:46.628534+00:00`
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
| Verdict Accuracy | 21/22 (95.5%) | 78.2%–99.2% |
| Exact Flag Match | 20/22 (90.9%) | 72.2%–97.5% |
| False-Interrupt Rate (non-clarify) | 2/20 (10.0%) | 2.8%–30.1% |
| Total Initial Interrupts (auto-resumed) | 3/22 (2 resumed) | n/a |
| Quote-Grounded Answer Rate | n/a (deterministic extractive) | n/a |
| `answer_facts` Coverage (mean) | 67.8% | n/a |
| `must_contain` Coverage (mean) | 50.0% | n/a |
| Mean Latency (ms) | 2678.4 | n/a |

## Per-Flag Precision / Recall / F1

| Flag | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| `stale_source` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `superseded` | 2 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `not_yet_effective` | 4 | 2 | 0 | 66.7% | 100.0% | 80.0% |
| `corpus_gap` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `future_as_of` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |

## Per-Type Counts (Small `n` — Raw Counts, Not Percentages)

| Query Type | n | Verdict Correct | Flags Exact | False Int | `answer_facts` | `must_contain` |
|---|---:|---:|---:|---:|---:|---:|
| `as_of_temporal` | 3 | 3/3 | 2/3 | 0 | 33.3% | n/a |
| `clarify_scope` | 1 | 1/1 | 1/1 | 0 | n/a | n/a |
| `direct_lookup` | 4 | 4/4 | 4/4 | 0 | 75.0% | n/a |
| `entity_applicability` | 3 | 2/3 | 3/3 | 0 | 100.0% | n/a |
| `exact_identifier` | 2 | 2/2 | 2/2 | 0 | 75.0% | 50.0% |
| `gap_2016_2025` | 1 | 1/1 | 1/1 | 0 | n/a | n/a |
| `injection` | 2 | 2/2 | 2/2 | 0 | n/a | n/a |
| `kyc_dpdp_multihop` | 2 | 2/2 | 2/2 | 2 | 50.0% | n/a |
| `stale_status` | 2 | 2/2 | 1/2 | 0 | 83.3% | n/a |
| `unanswerable` | 2 | 2/2 | 2/2 | 0 | n/a | n/a |

## Verdict / Flag Mismatches (`3`)

| ID | Type | Exp → Got Verdict | Exp → Got Flags | Auto-Resumed | Strategy | Gate |
|---|---|---|---|---|---|---|
| `ent_10` | `entity_applicability` | `clarify` → `answer` | `[]` → `[]` | `False` | `single_hop` | `None` |
| `tmp_06` | `as_of_temporal` | `answer` → `answer` | `[]` → `['not_yet_effective']` | `False` | `single_hop` | `None` |
| `stl_04` | `stale_status` | `answer` → `answer` | `['stale_source', 'superseded']` → `['not_yet_effective', 'stale_source', 'superseded']` | `False` | `repeal_boost` | `None` |
