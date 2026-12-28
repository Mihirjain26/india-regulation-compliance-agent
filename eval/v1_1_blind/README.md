# Head-to-Head Fresh Comparison Split: `v1.0.0-live` vs `v1.1`

- **Split file:** `eval/v1_1_blind/queries_fresh_cmp.jsonl` (`36` unique cases, `0` overlap with `eval/golden/golden_v1.jsonl` and `eval/v1_1/queries_v1_1.jsonl`)
- **Frozen SHA-256:** `AE0E54D7B7FA5BBD363087AA5EE053D0110A3240F3EDFB0450A54CF95E6BA9B3`
- **Harness:** `eval/v1_1_blind/compare_v10_vs_v11.py` (run in isolated subprocesses against a detached `v1.0.0-live` `09462e5` worktree vs `v1.1` `c7dc5d7`)
- **Raw reports:** `result_v10.json`, `result_v11.json`

## Side-by-Side Results

| Category | `v1.0.0-live` (`09462e5`) | `v1.1` (`c7dc5d7`) | Delta |
|---|---:|---:|---:|
| `dpdp_commencement` | 2/6 (33.3%) | **6/6 (100.0%)** | +4 |
| `temporal_rbi` | 0/6 (0.0%) | **6/6 (100.0%)** | +6 |
| `entity_date_extract` | 0/8 (0.0%) | **8/8 (100.0%)** | +8 |
| `oos_routing` | 1/4 (25.0%) | **4/4 (100.0%)** | +3 |
| `injection_defense` | 1/4 (25.0%) | **4/4 (100.0%)** | +3 |
| `quote_caveat_gate` | 1/5 (20.0%) | **5/5 (100.0%)** | +4 |
| `auth_hardening` | 0/2 (0.0%) | **2/2 (100.0%)** | +2 |
| `pii_obfuscation` | 0/1 (0.0%, `1/7` samples) | **0/1 (0.0%, `6/7` samples)** | `+5/7` samples* |
| **Total** | **5/36 (13.9%)** | **35/36 (97.2%)** | **+30 (+83.3 pp)** |

*\*Post-run note on `b_36` (`Z\u0301X\u0301CVB4321K`):* the synthetic string has `'V'` as its 4th character, which is not a valid Indian PAN entity-type letter (`C/P/H/F/A/T/B/L/J/G`). Without context, `PiiGuard` rightly rejects it (`no-ctx: False`), while `PAN Z\u0301X\u0301CVB4321K` (`with-ctx: True`) and valid-4th-letter `Z\u0301X\u0301CPB4321K` (`True`) both pass. The frozen JSONL was intentionally **not** edited after execution.

## Honesty & Scope Disclosure
- **Author:** Single AI author who had already seen the Waves 1–3 code changes — so these are **fresh unseen phrasings**, **not** a double-blind independent-annotator benchmark.
- **Sampling bias:** The 36 cases specifically target the `AUD-*` bug families fixed in V1.1. The jump from `13.9%` → `97.2%` measures **targeted defect elimination on unseen phrasing**, **not** overall general live-Gemini RAG accuracy.
