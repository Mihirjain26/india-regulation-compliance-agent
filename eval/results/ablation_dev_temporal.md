# Retrieval Ablation Results (dev split, n=45)

- **Timestamp (UTC):** `2026-12-13T11:42:54.414925+00:00`
- **Git SHA:** `44eb6162fde384a4d4f37b9f7b42c16d427a34bd`
- **Snapshot:** `v2026.08`
- **Seed / Bootstrap:** `42` / `2000`

## Overall Metrics (with 95% Bootstrap CIs)

| Variant | Recall@5 (95% CI) | Recall@10 | MRR | nDCG@10 (95% CI) | Entity Leak |
|---|---:|---:|---:|---:|---:|
| `B_bm25_ctx_filtered` (BM25 (ctx_body, entity+date filtered)) | 90.0% (81.1%–96.7%) | 93.3% | 0.770 | 0.795 (0.706–0.875) | 0/35 (0.0%) |
| `A_dense_gemini_filtered` (Dense Gemini 3072d (ctx_body, entity+date filtered)) | 97.8% (94.4%–100.0%) | 98.9% | 0.893 | 0.904 (0.847–0.954) | 0/35 (0.0%) |
| `D_hybrid_gemini_filtered` (Hybrid RRF Gemini+BM25 (ctx_body, entity+date filtered)) | 96.7% (91.1%–100.0%) | 98.9% | 0.867 | 0.891 (0.834–0.943) | 0/35 (0.0%) |
| `A_dense_qwen3_filtered` (Dense Qwen3 1024d (ctx_body, entity+date filtered)) | 88.9% (80.0%–96.7%) | 91.1% | 0.844 | 0.845 (0.761–0.923) | 0/35 (0.0%) |
| `D_hybrid_qwen3_filtered` (Hybrid RRF Qwen3+BM25 (ctx_body, entity+date filtered)) | 90.0% (81.1%–96.7%) | 96.7% | 0.846 | 0.866 (0.790–0.931) | 0/35 (0.0%) |

## Paired Bootstrap vs `B_bm25_ctx_filtered`

| Variant | ΔRecall@5 (`cand − base`, 95% CI) | Sig? | ΔnDCG@10 (`cand − base`, 95% CI) | Sig? |
|---|---:|:---:|---:|:---:|
| `A_dense_gemini_filtered` | +7.8% (+1.1% to +16.7%) | yes | +0.109 (+0.035 to +0.192) | yes |
| `D_hybrid_gemini_filtered` | +6.7% (+1.1% to +14.4%) | yes | +0.096 (+0.037 to +0.167) | yes |
| `A_dense_qwen3_filtered` | -1.1% (-10.0% to +8.9%) | no | +0.049 (-0.026 to +0.134) | no |
| `D_hybrid_qwen3_filtered` | +0.0% (-6.7% to +6.7%) | no | +0.071 (+0.017 to +0.138) | yes |

## Paired Bootstrap vs `D_hybrid_gemini_filtered`

| Variant | ΔRecall@5 (`cand − base`, 95% CI) | Sig? | ΔnDCG@10 (`cand − base`, 95% CI) | Sig? |
|---|---:|:---:|---:|:---:|
| `B_bm25_ctx_filtered` | -6.7% (-14.4% to -1.1%) | yes | -0.096 (-0.166 to -0.037) | yes |
| `A_dense_gemini_filtered` | +1.1% (-3.3% to +6.7%) | no | +0.013 (-0.018 to +0.049) | no |
| `A_dense_qwen3_filtered` | -7.8% (-15.6% to -1.1%) | yes | -0.046 (-0.116 to +0.018) | no |
| `D_hybrid_qwen3_filtered` | -6.7% (-14.4% to -1.1%) | yes | -0.025 (-0.077 to +0.024) | no |

## Per-Type Recall@5 Breakdown

| Query Type | n | `B_bm25_ctx_filtered` | `A_dense_gemini_filtered` | `D_hybrid_gemini_filtered` | `A_dense_qwen3_filtered` | `D_hybrid_qwen3_filtered` |
|---|---:|---:|---:|---:|---:|---:|
| `as_of_temporal` | 9 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| `direct_lookup` | 14 | 85.7% | 100.0% | 100.0% | 100.0% | 92.9% |
| `entity_applicability` | 7 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| `exact_identifier` | 6 | 100.0% | 100.0% | 100.0% | 83.3% | 100.0% |
| `gap_2016_2025` | 1 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| `kyc_dpdp_multihop` | 4 | 62.5% | 75.0% | 87.5% | 50.0% | 62.5% |
| `stale_status` | 4 | 75.0% | 100.0% | 75.0% | 50.0% | 50.0% |
