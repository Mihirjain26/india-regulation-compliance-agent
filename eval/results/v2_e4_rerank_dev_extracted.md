# E4: `GeminiListwiseReranker` Ablation (`dev`, `n = 45`, filter=`extracted`)

- **Timestamp (UTC):** `2027-01-02T08:12:48.832112+00:00`
- **Git SHA:** `4fbcefc586c3a841e7a5dbec2500285ae6bfc166`
- **Golden SHA-256:** `3643363de7fe91429f784095d7d0fc3aaae1d1f41da56a77dc492c476b97e8eb`
- **Model:** `gemini-3.5-flash-lite` | `thinking_level=MINIMAL` | `timeout=3.0s` | `snippet=350c`
- **Latency (mean / p95):** `1770.4 ms` / `3016.8 ms` | **Fail-open:** `12/45` (`{'timeout': 7, 'api_error:ServerError': 5}`)
- **Tokens (mean / total) & Est. Paid Cost:** `4196.8` / `188858` (`thoughts=0`, paid est `$0.001561`/q, actual `$0` Free Tier)

| Variant | `k` | `cid R@k` (full) | `sec R@k` (full) | `cid MRR` | `sec MRR` | `avg_chars` |
|---|---:|---:|---:|---:|---:|---:|
| `RRF_k5` | 5 | 78.9% (35/45) | 86.7% (38/45) | 0.653 | 0.769 | 4780 |
| `E4b_gemini_k5` | 5 | 88.9% (39/45) | 90.0% (39/45) | 0.787 | 0.838 | 4649 |
| `RRF_k10` | 10 | 87.8% (38/45) | 90.0% (39/45) | 0.669 | 0.776 | 9941 |
| `E4a_gemini_k10` | 10 | 93.3% (41/45) | 93.3% (41/45) | 0.792 | 0.841 | 9803 |
| `E1b_RRF_k10_expand` | 10 | 90.0% (39/45) | 90.0% (39/45) | 0.691 | 0.776 | 11904 |
| `E4c_gemini_k10_expand` | 10 | 93.3% (41/45) | 93.3% (41/45) | 0.799 | 0.841 | 11622 |

## Notable Rank Moves (`cid` rank: RRF → Gemini Listwise)

| ID | Type | RRF rank | Rerank rank | Delta | Failed? | `ms` |
|---|---|---:|---:|---:|:---:|---:|
| `dl_01` | `direct_lookup` | 24 | 1 | 23 | False | 1401.5 |
| `dl_02` | `direct_lookup` | 2 | 2 | 0 | True | 3016.3 |
| `dl_05` | `direct_lookup` | 2 | 1 | 1 | False | 1487.3 |
| `dl_07` | `direct_lookup` | 1 | 1 | 0 | True | 3009.7 |
| `dl_09` | `direct_lookup` | 5 | 5 | 0 | True | 3018.1 |
| `dl_11` | `direct_lookup` | 1 | 1 | 0 | True | 3015.4 |
| `dl_12` | `direct_lookup` | 3 | 1 | 2 | False | 1828.1 |
| `id_02` | `exact_identifier` | 2 | 1 | 1 | False | 1469.5 |
| `id_06` | `exact_identifier` | 1 | 1 | 0 | True | 1607.2 |
| `id_07` | `exact_identifier` | 2 | 3 | -1 | False | 1143.6 |
| `ent_01` | `entity_applicability` | 1 | 1 | 0 | False | 1374.2 |
| `ent_02` | `entity_applicability` | 1 | 1 | 0 | True | 1679.2 |
| `ent_04` | `entity_applicability` | 1 | 1 | 0 | False | 2104.9 |
| `ent_05` | `entity_applicability` | 1 | 1 | 0 | False | 1400.1 |
| `ent_06` | `entity_applicability` | 1 | 1 | 0 | False | 1460.3 |
| `ent_08` | `entity_applicability` | 1 | 1 | 0 | False | 1480.7 |
| `ent_09` | `entity_applicability` | 1 | 1 | 0 | False | 1609.7 |
| `tmp_01` | `as_of_temporal` | 1 | 2 | -1 | False | 2425.0 |
| `tmp_03` | `as_of_temporal` | 7 | 1 | 6 | False | 2928.8 |
| `tmp_04` | `as_of_temporal` | 3 | 3 | 0 | True | 3019.0 |
| `tmp_05` | `as_of_temporal` | 8 | 8 | 0 | True | 1574.9 |
| `tmp_09` | `as_of_temporal` | 4 | 2 | 2 | False | 1233.5 |
| `tmp_10` | `as_of_temporal` | 8 | 1 | 7 | False | 1299.5 |
| `stl_01` | `stale_status` | 26 | 1 | 25 | False | 1392.5 |
| `stl_02` | `stale_status` | >30 | >30 | n/a | False | 1465.8 |
| `stl_03` | `stale_status` | 4 | 3 | 1 | False | 1253.2 |
| `stl_06` | `stale_status` | 1 | 1 | 0 | False | 1282.0 |
| `kd_01` | `kyc_dpdp_multihop` | 2 | 5 | -3 | False | 1517.3 |
| `kd_02` | `kyc_dpdp_multihop` | 6 | 8 | -2 | False | 1277.3 |
| `kd_06` | `kyc_dpdp_multihop` | 6 | 1 | 5 | False | 1324.0 |
| `clr_01` | `direct_lookup` | 1 | 1 | 0 | True | 1305.6 |
| `clr_03` | `direct_lookup` | 2 | 2 | 0 | True | 1074.9 |
| `clr_04` | `direct_lookup` | 1 | 1 | 0 | True | 3016.8 |
| `tmp_11` | `as_of_temporal` | 1 | 1 | 0 | True | 3009.2 |

## Ship Gate Check (`v2_implementation_plan.md`)

- **E4b (`30→5`) Δ`cid R@5`:** `+10.0%` (bar `>= +4.4 pp`)
- **E4b (`30→5`) Δ`cid MRR@5`:** `+0.134` (bar `>= +0.050`)
- **E4a (`30→10`) Δ`cid MRR@10`:** `+0.123` (bar `>= +0.050`)
- **E4c (`30→10+exp`) Δ`cid R@10`:** `+3.3%`
- **`ent_*`/`stl_*` top-5 regressions:** `[]`
- **Decision:** **FAIL (latency/fail-open gate: p95=3016.8ms, fail_rate=26.7%)**
