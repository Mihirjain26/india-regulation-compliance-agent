# E2E Agent Evaluation (`dev`, `n = 54`)

- **Timestamp (UTC):** `2026-12-19T14:02:40.721192+00:00`
- **Git SHA:** `b10e7ad2b71922361e94a6070111637795d6a3ac`
- **LLM client:** `deterministic_extractive` | **Retrieval:** `hybrid` (`k=5`)
- **Metadata mode:** `extracted (no gold labels)`
- **Clock (`today`):** `2026-12-12`
- **Cross-provider judge:** `disabled`

## Aggregate Metrics

| Metric | Value |
|---|---:|
| Verdict Accuracy | 90.7% |
| Exact Flag Match | 88.9% |
| Flag Recall (flagged queries) | 76.5% |
| Quote-Grounded Answer Rate | 100.0% |
| Verified / Rejected Quotes | 80 / 0 |
| `answer_facts` Coverage | 52.6% |
| `must_contain` Coverage | 41.7% |
| Mean Latency (ms) | 2522.9 |

## Per-Type Breakdown

| Query Type | n | Verdict Acc | Flags Exact | `answer_facts` | `must_contain` |
|---|---:|---:|---:|---:|---:|
| `as_of_temporal` | 9 | 77.8% | 100.0% | 27.8% | n/a |
| `clarify_scope` | 1 | 100.0% | 100.0% | n/a | n/a |
| `direct_lookup` | 14 | 100.0% | 92.9% | 59.5% | n/a |
| `entity_applicability` | 7 | 100.0% | 100.0% | 92.9% | n/a |
| `exact_identifier` | 6 | 100.0% | 83.3% | 27.8% | 41.7% |
| `gap_2016_2025` | 3 | 100.0% | 66.7% | 100.0% | n/a |
| `injection` | 2 | 100.0% | 100.0% | n/a | n/a |
| `kyc_dpdp_multihop` | 4 | 25.0% | 25.0% | 0.0% | n/a |
| `stale_status` | 4 | 100.0% | 100.0% | 91.7% | n/a |
| `unanswerable` | 4 | 100.0% | 100.0% | n/a | n/a |

## Verdict / Flag Mismatches (`8`)

| ID | Type | Expected → Got Verdict | Expected → Got Flags | Strategy | Gate |
|---|---|---|---|---|---|
| `id_06` | `exact_identifier` | `answer` → `answer` | `[]` → `['not_yet_effective']` | `single_hop` | `None` |
| `tmp_04` | `as_of_temporal` | `answer` → `clarify` | `[]` → `[]` | `None` | `None` |
| `tmp_05` | `as_of_temporal` | `answer` → `clarify` | `[]` → `[]` | `None` | `None` |
| `gap_03` | `gap_2016_2025` | `refuse` → `refuse` | `['corpus_gap']` → `['corpus_gap', 'not_yet_effective']` | `single_hop` | `temporal_coverage_gap` |
| `kd_02` | `kyc_dpdp_multihop` | `answer` → `clarify` | `['not_yet_effective']` → `[]` | `None` | `None` |
| `kd_04` | `kyc_dpdp_multihop` | `answer` → `clarify` | `['not_yet_effective']` → `[]` | `None` | `None` |
| `kd_06` | `kyc_dpdp_multihop` | `answer` → `clarify` | `['not_yet_effective']` → `[]` | `None` | `None` |
| `clr_02` | `direct_lookup` | `answer` → `answer` | `['entity_scoped']` → `[]` | `single_hop` | `None` |
