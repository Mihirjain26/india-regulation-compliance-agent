# E4: `GeminiListwiseReranker` Ablation (`dev`, `n = 45`, filter=`extracted`)

- **Timestamp (UTC):** `2027-01-02T08:20:15.893793+00:00`
- **Git SHA:** `19f27a1c7c956edd1b6f276c5aa64febee47096c`
- **Golden SHA-256:** `3643363de7fe91429f784095d7d0fc3aaae1d1f41da56a77dc492c476b97e8eb`
- **Model:** `gemini-3.5-flash-lite` | `thinking_level=MINIMAL` | `timeout=4.5s` | `snippet=220c`
- **Latency (mean / p95):** `1930.2 ms` / `4511.5 ms` | **Fail-open:** `5/45` (`{'timeout': 4, 'api_error:ServerError': 1}`)
- **Tokens (mean / total) & Est. Paid Cost:** `4428.8` / `199295` (`thoughts=0`, paid est `$0.00169`/q, actual `$0` Free Tier)

| Variant | `k` | `cid R@k` (full) | `sec R@k` (full) | `cid MRR` | `sec MRR` | `avg_chars` |
|---|---:|---:|---:|---:|---:|---:|
| `RRF_k5` | 5 | 78.9% (35/45) | 86.7% (38/45) | 0.653 | 0.769 | 4780 |
| `E4b_gemini_k5` | 5 | 87.8% (39/45) | 90.0% (40/45) | 0.840 | 0.893 | 4491 |
| `RRF_k10` | 10 | 87.8% (38/45) | 90.0% (39/45) | 0.669 | 0.776 | 9941 |
| `E4a_gemini_k10` | 10 | 93.3% (41/45) | 93.3% (41/45) | 0.849 | 0.900 | 9647 |
| `E1b_RRF_k10_expand` | 10 | 90.0% (39/45) | 90.0% (39/45) | 0.691 | 0.776 | 11904 |
| `E4c_gemini_k10_expand` | 10 | 93.3% (41/45) | 93.3% (41/45) | 0.864 | 0.900 | 11419 |

## Notable Rank Moves (`cid` rank: RRF → Gemini Listwise)

| ID | Type | RRF rank | Rerank rank | Delta | Failed? | `ms` |
|---|---|---:|---:|---:|:---:|---:|
| `dl_01` | `direct_lookup` | 24 | 1 | 23 | False | 1869.2 |
| `dl_02` | `direct_lookup` | 2 | 1 | 1 | False | 1268.9 |
| `dl_05` | `direct_lookup` | 2 | 1 | 1 | False | 1361.4 |
| `dl_09` | `direct_lookup` | 5 | 1 | 4 | False | 1611.4 |
| `dl_12` | `direct_lookup` | 3 | 1 | 2 | False | 1428.2 |
| `id_02` | `exact_identifier` | 2 | 1 | 1 | False | 1504.7 |
| `id_07` | `exact_identifier` | 2 | 5 | -3 | False | 1544.8 |
| `ent_01` | `entity_applicability` | 1 | 1 | 0 | False | 1156.3 |
| `ent_02` | `entity_applicability` | 1 | 1 | 0 | False | 1204.4 |
| `ent_04` | `entity_applicability` | 1 | 1 | 0 | False | 1469.0 |
| `ent_05` | `entity_applicability` | 1 | 1 | 0 | False | 1284.4 |
| `ent_06` | `entity_applicability` | 1 | 1 | 0 | False | 1317.3 |
| `ent_08` | `entity_applicability` | 1 | 1 | 0 | False | 2012.0 |
| `ent_09` | `entity_applicability` | 1 | 1 | 0 | False | 1590.1 |
| `tmp_03` | `as_of_temporal` | 7 | 7 | 0 | True | 4515.7 |
| `tmp_04` | `as_of_temporal` | 3 | 1 | 2 | False | 1484.4 |
| `tmp_05` | `as_of_temporal` | 8 | 8 | 0 | True | 4509.5 |
| `tmp_07` | `as_of_temporal` | 1 | 1 | 0 | True | 1096.9 |
| `tmp_08` | `as_of_temporal` | 1 | 1 | 0 | True | 4512.5 |
| `tmp_09` | `as_of_temporal` | 4 | 1 | 3 | False | 4182.1 |
| `tmp_10` | `as_of_temporal` | 8 | 1 | 7 | False | 3325.1 |
| `stl_01` | `stale_status` | 26 | 1 | 25 | False | 1025.7 |
| `stl_02` | `stale_status` | >30 | >30 | n/a | True | 4511.5 |
| `stl_03` | `stale_status` | 4 | 1 | 3 | False | 3189.1 |
| `stl_06` | `stale_status` | 1 | 1 | 0 | False | 4384.9 |
| `kd_01` | `kyc_dpdp_multihop` | 2 | 3 | -1 | False | 1474.6 |
| `kd_02` | `kyc_dpdp_multihop` | 6 | 4 | 2 | False | 1692.6 |
| `clr_03` | `direct_lookup` | 2 | 1 | 1 | False | 1773.0 |

## Ship Gate Check (`v2_implementation_plan.md`)

- **E4b (`30→5`) Δ`cid R@5`:** `+8.9%` (bar `>= +4.4 pp`)
- **E4b (`30→5`) Δ`cid MRR@5`:** `+0.187` (bar `>= +0.050`)
- **E4a (`30→10`) Δ`cid MRR@10`:** `+0.181` (bar `>= +0.050`)
- **E4c (`30→10+exp`) Δ`cid R@10`:** `+3.3%`
- **`ent_*`/`stl_*` top-5 regressions:** `[]`
- **Decision:** **FAIL (latency/fail-open gate: p95=4511.5ms, fail_rate=11.1%)**
