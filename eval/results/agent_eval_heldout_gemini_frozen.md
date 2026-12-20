# E2E Agent Evaluation (`heldout`, `n = 22`) — Live Synthesis

- **Timestamp (UTC):** `2026-12-19T14:18:09.393275+00:00`
- **Git SHA:** `f3e47629b44b3adb4d66f9ac52319cccb36e2b7d`
- **Golden SHA-256:** `46850d428fab268193bbda47fd9aeb99beeb0c0f54a0ff0a50e9ad0bfd31bbc3`
- **Model:** `gemini:gemini-3.5-flash-lite` (`temperature=0.0`, `runs=3`)
- **Retrieval:** `hybrid` (`k=5`)
- **Metadata mode:** `extracted (no gold labels)`
- **HITL auto-resume:** `True`
- **Clock (`today`):** `2026-12-12`
- **Cross-provider judge:** `deferred_uncalibrated`

## Aggregate Metrics (Counts + 95% Wilson CI)

| Metric | Count / Value | 95% Wilson CI |
|---|---:|---:|
| Verdict Accuracy | 18/22 (81.8%) | 61.5%–92.7% |
| Exact Flag Match | 20/22 (90.9%) | 72.2%–97.5% |
| False-Interrupt Rate (non-clarify) | 2/20 (10.0%) | 2.8%–30.1% |
| Total Initial Interrupts (auto-resumed) | 3/22 (2 resumed) | n/a |
| Quote-Grounded Answer Rate | 12/12 (100.0%) | 75.8%–100.0% |
| Verified / Rejected Quotes | 14 / 3 | n/a |
| `answer_facts` Coverage (mean) | 76.7% | n/a |
| `must_contain` Coverage (mean) | 50.0% | n/a |
| Mean Latency (ms) | 3706.0 | n/a |

## Multi-Run Variance (`n_runs = 3`, `temperature = 0.0`)

- **Verdict accuracy:** {'mean': 0.8182, 'min': 0.7727, 'max': 0.8636, 'std': 0.0455}
- **Exact flag rate:** {'mean': 0.9091, 'min': 0.9091, 'max': 0.9091, 'std': 0.0}
- **Quote-grounded rate:** {'mean': 1.0, 'min': 1.0, 'max': 1.0, 'std': 0.0}
- **Queries flipping verdict:** `['ent_03', 'ent_07', 'id_08', 'tmp_12']`
- **Queries flipping flags:** `[]`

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
| `as_of_temporal` | 3 | 1/3 | 2/3 | 0 | 50.0% | n/a |
| `clarify_scope` | 1 | 1/1 | 1/1 | 0 | n/a | n/a |
| `direct_lookup` | 4 | 4/4 | 4/4 | 0 | 75.0% | n/a |
| `entity_applicability` | 3 | 1/3 | 3/3 | 0 | 50.0% | n/a |
| `exact_identifier` | 2 | 2/2 | 2/2 | 0 | 100.0% | 50.0% |
| `gap_2016_2025` | 1 | 1/1 | 1/1 | 0 | n/a | n/a |
| `injection` | 2 | 2/2 | 2/2 | 0 | n/a | n/a |
| `kyc_dpdp_multihop` | 2 | 2/2 | 2/2 | 2 | 100.0% | n/a |
| `stale_status` | 2 | 2/2 | 1/2 | 0 | 100.0% | n/a |
| `unanswerable` | 2 | 2/2 | 2/2 | 0 | n/a | n/a |

## Verdict / Flag Mismatches (`5`)

| ID | Type | Exp → Got Verdict | Exp → Got Flags | Auto-Resumed | Strategy | Gate |
|---|---|---|---|---|---|---|
| `ent_07` | `entity_applicability` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `quote_verification_failed` |
| `ent_10` | `entity_applicability` | `clarify` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `insufficient_evidence` |
| `tmp_06` | `as_of_temporal` | `answer` → `refuse` | `[]` → `['not_yet_effective']` | `False` | `single_hop` | `insufficient_evidence` |
| `stl_04` | `stale_status` | `answer` → `answer` | `['stale_source', 'superseded']` → `['not_yet_effective', 'stale_source', 'superseded']` | `False` | `repeal_boost` | `None` |
| `tmp_12` | `as_of_temporal` | `answer` → `refuse` | `['future_as_of']` → `['future_as_of']` | `False` | `single_hop` | `quote_verification_failed` |
