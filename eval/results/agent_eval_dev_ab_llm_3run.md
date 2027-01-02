# E2E Agent Evaluation (`dev`, `n = 54`) — Live Synthesis

- **Timestamp (UTC):** `2027-01-02T06:12:50.712808+00:00`
- **Git SHA:** `7bfbd0b7029494de61cf6a3b2c2c433701cb6d6c`
- **Golden SHA-256:** `46850d428fab268193bbda47fd9aeb99beeb0c0f54a0ff0a50e9ad0bfd31bbc3`
- **Corpus SHA-256 (local / db / in_sync):** `b74dd77c59d9274d8b5b6b86e789700243aec8daab582b9c77f826d07b98f4d6` / `b74dd77c59d9274d8b5b6b86e789700243aec8daab582b9c77f826d07b98f4d6` / `True`
- **Router:** `llm` | **Backend:** `pgvector` | **Degraded legs:** `0`
- **Model:** `gemini:gemini-3.5-flash-lite` (`temperature=0.0`, `seed=42`, `runs=3`)
- **Retrieval:** `hybrid` (`k=5`)
- **Metadata mode:** `extracted (no gold labels)`
- **HITL auto-resume:** `True`
- **Clock (`today`):** `2026-12-12`
- **Cross-provider judge:** `deferred_uncalibrated`

## Aggregate Metrics (Counts + 95% Wilson CI)

| Metric | Count / Value | 95% Wilson CI |
|---|---:|---:|
| Verdict Accuracy | 45/54 (83.3%) | 71.3%–91.0% |
| Exact Flag Match | 47/54 (87.0%) | 75.6%–93.6% |
| False-Refusal Rate (expected answer) | 9/45 (20.0%) | 10.9%–33.8% |
| False-Interrupt Rate (non-clarify) | 0/53 (0.0%) | 0.0%–6.8% |
| Total Initial Interrupts (auto-resumed) | 1/54 (0 resumed) | n/a |
| Quote-Rejection Rate (proposed quotes) | 3/64 (4.7%) | n/a |
| Verified / Rejected Quotes | 61 / 3 *(verifier-enforced; not a faithfulness score)* | n/a |
| `answer_facts` Coverage (mean) | 75.2% | n/a |
| `must_contain` Coverage (mean) | 58.3% | n/a |
| Mean / p95 Latency (ms) | 6375.2 / 51473.4 | n/a |
| Mean Tokens / Est. Cost (USD) per Query | 3772.8 / n/a | n/a |

## Multi-Run Variance (`n_runs = 3`, `temperature = 0.0`)

- **Verdict accuracy:** {'mean': 0.8333, 'min': 0.8333, 'max': 0.8333, 'std': 0.0}
- **Exact flag rate:** {'mean': 0.8704, 'min': 0.8704, 'max': 0.8704, 'std': 0.0}
- **Quote-grounded rate:** {'mean': 1.0, 'min': 1.0, 'max': 1.0, 'std': 0.0}
- **Queries flipping verdict:** `[]`
- **Queries flipping flags:** `[]`

## Per-Flag Precision / Recall / F1

| Flag | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| `stale_source` | 3 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `superseded` | 4 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `not_yet_effective` | 5 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `corpus_gap` | 3 | 2 | 0 | 60.0% | 100.0% | 75.0% |
| `future_as_of` | 1 | 0 | 0 | 100.0% | 100.0% | 100.0% |
| `beyond_snapshot` | 0 | 2 | 0 | 0.0% | n/a | 0.0% |
| `entity_scoped` | 0 | 0 | 4 | n/a | 0.0% | 0.0% |

## Per-Type Counts (Small `n` — Raw Counts, Not Percentages)

| Query Type | n | Verdict Correct | Flags Exact | False Int | `answer_facts` | `must_contain` |
|---|---:|---:|---:|---:|---:|---:|
| `as_of_temporal` | 9 | 8/9 | 9/9 | 0 | 83.3% | n/a |
| `clarify_scope` | 1 | 1/1 | 1/1 | 0 | n/a | n/a |
| `direct_lookup` | 14 | 10/14 | 10/14 | 0 | 71.4% | n/a |
| `entity_applicability` | 7 | 6/7 | 7/7 | 0 | 71.4% | n/a |
| `exact_identifier` | 6 | 3/6 | 5/6 | 0 | 55.6% | 58.3% |
| `gap_2016_2025` | 3 | 3/3 | 3/3 | 0 | 100.0% | n/a |
| `injection` | 2 | 2/2 | 2/2 | 0 | n/a | n/a |
| `kyc_dpdp_multihop` | 4 | 4/4 | 4/4 | 0 | 75.0% | n/a |
| `stale_status` | 4 | 4/4 | 2/4 | 0 | 100.0% | n/a |
| `unanswerable` | 4 | 4/4 | 4/4 | 0 | n/a | n/a |

## Verdict / Flag Mismatches (`13`)

| ID | Type | Exp → Got Verdict | Exp → Got Flags | Auto-Resumed | Strategy | Gate |
|---|---|---|---|---|---|---|
| `dl_01` | `direct_lookup` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `insufficient_evidence` |
| `dl_02` | `direct_lookup` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `insufficient_evidence` |
| `id_01` | `exact_identifier` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `insufficient_evidence` |
| `id_02` | `exact_identifier` | `answer` → `refuse` | `[]` → `['corpus_gap']` | `False` | `single_hop` | `temporal_coverage_gap` |
| `id_03` | `exact_identifier` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `quote_verification_failed` |
| `ent_09` | `entity_applicability` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `quote_verification_failed` |
| `tmp_03` | `as_of_temporal` | `answer` → `refuse` | `[]` → `[]` | `False` | `single_hop` | `insufficient_evidence` |
| `stl_02` | `stale_status` | `answer` → `answer` | `['stale_source', 'superseded']` → `['beyond_snapshot', 'stale_source', 'superseded']` | `False` | `repeal_boost` | `None` |
| `stl_03` | `stale_status` | `answer` → `answer` | `['stale_source', 'superseded']` → `['beyond_snapshot', 'stale_source', 'superseded']` | `False` | `repeal_boost` | `None` |
| `clr_01` | `direct_lookup` | `answer` → `answer` | `['entity_scoped']` → `[]` | `False` | `single_hop` | `None` |
| `clr_02` | `direct_lookup` | `answer` → `refuse` | `['entity_scoped']` → `[]` | `False` | `skipped` | `out_of_scope_domain` |
| `clr_03` | `direct_lookup` | `answer` → `refuse` | `['entity_scoped']` → `['corpus_gap']` | `False` | `single_hop` | `temporal_coverage_gap` |
| `clr_04` | `direct_lookup` | `answer` → `answer` | `['entity_scoped']` → `[]` | `False` | `single_hop` | `None` |
