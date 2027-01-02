# E2E Agent Evaluation (`dev`, `n = 54`) — Live Synthesis

- **Timestamp (UTC):** `2027-01-02T05:22:22.550209+00:00`
- **Git SHA:** `954207d72174344253a024f4e7688381a1ecd432`
- **Golden SHA-256:** `46850d428fab268193bbda47fd9aeb99beeb0c0f54a0ff0a50e9ad0bfd31bbc3`
- **Model:** `gemini:gemini-3.5-flash-lite` (`temperature=0.0`, `runs=1`)
- **Retrieval:** `hybrid` (`k=5`)
- **Metadata mode:** `extracted (no gold labels)`
- **HITL auto-resume:** `True`
- **Clock (`today`):** `2026-12-12`
- **Cross-provider judge:** `deferred_uncalibrated`

## Aggregate Metrics (Counts + 95% Wilson CI)

| Metric | Count / Value | 95% Wilson CI |
|---|---:|---:|
| Verdict Accuracy | 47/54 (87.0%) | 75.6%–93.6% |
| Exact Flag Match | 52/54 (96.3%) | 87.5%–99.0% |
| False-Interrupt Rate (non-clarify) | 2/53 (3.8%) | 1.0%–12.8% |
| Total Initial Interrupts (auto-resumed) | 3/54 (2 resumed) | n/a |
| Quote-Grounded Answer Rate | 38/38 (100.0%) | 90.8%–100.0% |
| Verified / Rejected Quotes | 79 / 4 | n/a |
| `answer_facts` Coverage (mean) | 81.8% | n/a |
| `must_contain` Coverage (mean) | 91.7% | n/a |
| Mean Latency (ms) | 3961.1 | n/a |

## Per-Flag Precision / Recall / F1

| Flag | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| `stale_source` | 3 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `superseded` | 4 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `not_yet_effective` | 5 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `corpus_gap` | 3 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `future_as_of` | 1 | 2 | 0 | 33.3% | 100.0% | 50.0% |
| `entity_scoped` | 4 | 0 | 0 | 100.0% | 100.0% | 100.0% |

## Per-Type Counts (Small `n` — Raw Counts, Not Percentages)

| Query Type | n | Verdict Correct | Flags Exact | False Int | `answer_facts` | `must_contain` |
|---|---:|---:|---:|---:|---:|---:|
| `as_of_temporal` | 9 | 8/9 | 9/9 | 2 | 83.3% | n/a |
| `clarify_scope` | 1 | 1/1 | 1/1 | 0 | n/a | n/a |
| `direct_lookup` | 14 | 12/14 | 14/14 | 0 | 85.7% | n/a |
| `entity_applicability` | 7 | 6/7 | 7/7 | 0 | 71.4% | n/a |
| `exact_identifier` | 6 | 4/6 | 6/6 | 0 | 72.2% | 91.7% |
| `gap_2016_2025` | 3 | 3/3 | 3/3 | 0 | 100.0% | n/a |
| `injection` | 2 | 2/2 | 2/2 | 0 | n/a | n/a |
| `kyc_dpdp_multihop` | 4 | 3/4 | 4/4 | 0 | 75.0% | n/a |
| `stale_status` | 4 | 4/4 | 2/4 | 0 | 100.0% | n/a |
| `unanswerable` | 4 | 4/4 | 4/4 | 0 | n/a | n/a |

## Verdict / Flag Mismatches (`9`)

| ID | Type | Exp → Got Verdict | Exp → Got Flags | Auto-Resumed | Strategy | Gate |
|---|---|---|---|---|---|---|
| `dl_01` | `direct_lookup` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `insufficient_evidence` |
| `dl_02` | `direct_lookup` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `insufficient_evidence` |
| `id_01` | `exact_identifier` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `insufficient_evidence` |
| `id_03` | `exact_identifier` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `insufficient_evidence` |
| `ent_09` | `entity_applicability` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `quote_verification_failed` |
| `tmp_03` | `as_of_temporal` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `insufficient_evidence` |
| `stl_02` | `stale_status` | `answer` → `answer` | `['stale_source', 'superseded']` → `['future_as_of', 'stale_source', 'superseded']` | `False` | `repeal_boost` | `None` |
| `stl_03` | `stale_status` | `answer` → `answer` | `['stale_source', 'superseded']` → `['future_as_of', 'stale_source', 'superseded']` | `False` | `repeal_boost` | `None` |
| `kd_04` | `kyc_dpdp_multihop` | `answer` → `refuse` | `['not_yet_effective']` → `['not_yet_effective']` | `False` | `multihop_kyc_dpdp` | `insufficient_evidence` |
