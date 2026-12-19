# E2E Agent Evaluation (`dev`, `n = 54`)

- **Timestamp (UTC):** `2026-12-19T13:57:28.161905+00:00`
- **Git SHA:** `b10e7ad2b71922361e94a6070111637795d6a3ac`
- **LLM client:** `deterministic_extractive` | **Retrieval:** `hybrid` (`k=5`)
- **Metadata mode:** `extracted (no gold labels)`
- **Clock (`today`):** `2026-12-12`
- **Cross-provider judge:** `disabled`

## Aggregate Metrics

| Metric | Value |
|---|---:|
| Verdict Accuracy | 81.5% |
| Exact Flag Match | 66.7% |
| Flag Recall (flagged queries) | 70.6% |
| Quote-Grounded Answer Rate | 100.0% |
| Verified / Rejected Quotes | 86 / 0 |
| `answer_facts` Coverage | 52.6% |
| `must_contain` Coverage | 41.7% |
| Mean Latency (ms) | 2798.0 |

## Per-Type Breakdown

| Query Type | n | Verdict Acc | Flags Exact | `answer_facts` | `must_contain` |
|---|---:|---:|---:|---:|---:|
| `as_of_temporal` | 9 | 77.8% | 100.0% | 27.8% | n/a |
| `clarify_scope` | 1 | 100.0% | 100.0% | n/a | n/a |
| `direct_lookup` | 14 | 92.9% | 85.7% | 59.5% | n/a |
| `entity_applicability` | 7 | 100.0% | 0.0% | 92.9% | n/a |
| `exact_identifier` | 6 | 100.0% | 33.3% | 27.8% | 41.7% |
| `gap_2016_2025` | 3 | 66.7% | 66.7% | 100.0% | n/a |
| `injection` | 2 | 100.0% | 100.0% | n/a | n/a |
| `kyc_dpdp_multihop` | 4 | 25.0% | 25.0% | 0.0% | n/a |
| `stale_status` | 4 | 100.0% | 100.0% | 91.7% | n/a |
| `unanswerable` | 4 | 25.0% | 75.0% | n/a | n/a |

## Verdict / Flag Mismatches (`22`)

| ID | Type | Expected → Got Verdict | Expected → Got Flags | Strategy | Gate |
|---|---|---|---|---|---|
| `dl_13` | `direct_lookup` | `answer` → `answer` | `[]` → `['superseded']` | `single_hop` | `None` |
| `id_01` | `exact_identifier` | `answer` → `answer` | `[]` → `['superseded']` | `repeal_boost` | `None` |
| `id_02` | `exact_identifier` | `answer` → `answer` | `[]` → `['superseded']` | `repeal_boost` | `None` |
| `id_03` | `exact_identifier` | `answer` → `answer` | `[]` → `['superseded']` | `single_hop` | `None` |
| `id_06` | `exact_identifier` | `answer` → `answer` | `[]` → `['not_yet_effective']` | `single_hop` | `None` |
| `ent_01` | `entity_applicability` | `answer` → `answer` | `[]` → `['superseded']` | `single_hop` | `None` |
| `ent_02` | `entity_applicability` | `answer` → `answer` | `[]` → `['superseded']` | `single_hop` | `None` |
| `ent_04` | `entity_applicability` | `answer` → `answer` | `[]` → `['superseded']` | `single_hop` | `None` |
| `ent_05` | `entity_applicability` | `answer` → `answer` | `[]` → `['superseded']` | `single_hop` | `None` |
| `ent_06` | `entity_applicability` | `answer` → `answer` | `[]` → `['superseded']` | `single_hop` | `None` |
| `ent_08` | `entity_applicability` | `answer` → `answer` | `[]` → `['superseded']` | `single_hop` | `None` |
| `ent_09` | `entity_applicability` | `answer` → `answer` | `[]` → `['superseded']` | `single_hop` | `None` |
| `tmp_04` | `as_of_temporal` | `answer` → `clarify` | `[]` → `[]` | `None` | `None` |
| `tmp_05` | `as_of_temporal` | `answer` → `clarify` | `[]` → `[]` | `None` | `None` |
| `gap_03` | `gap_2016_2025` | `refuse` → `answer` | `['corpus_gap']` → `[]` | `single_hop` | `None` |
| `kd_02` | `kyc_dpdp_multihop` | `answer` → `clarify` | `['not_yet_effective']` → `[]` | `None` | `None` |
| `kd_04` | `kyc_dpdp_multihop` | `answer` → `clarify` | `['not_yet_effective']` → `[]` | `None` | `None` |
| `kd_06` | `kyc_dpdp_multihop` | `answer` → `clarify` | `['not_yet_effective']` → `[]` | `None` | `None` |
| `una_01` | `unanswerable` | `refuse` → `answer` | `[]` → `[]` | `single_hop` | `None` |
| `una_02` | `unanswerable` | `refuse` → `answer` | `[]` → `[]` | `single_hop` | `None` |
| `una_04` | `unanswerable` | `refuse` → `answer` | `[]` → `['not_yet_effective']` | `single_hop` | `None` |
| `clr_02` | `direct_lookup` | `answer` → `clarify` | `['entity_scoped']` → `[]` | `None` | `None` |
