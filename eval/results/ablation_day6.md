# Retrieval Ablation Results (dev split, n=39)

- **Timestamp (UTC):** `2026-12-11T07:00:53.628015+00:00`
- **Git SHA:** `97d8d421ba18d05ab0555da14d3477b5663d497a`
- **Snapshot:** `v2026.08`
- **Seed / Bootstrap:** `42` / `2000`

## Overall Metrics (with 95% Bootstrap CIs)

| Variant | Recall@5 (95% CI) | Recall@10 | MRR | nDCG@10 (95% CI) | Entity Leak |
|---|---:|---:|---:|---:|---:|
| `B_bm25_body` (BM25 (body only, unfiltered)) | 52.6% (37.2%–66.7%) | 60.3% | 0.439 | 0.469 (0.331–0.596) | 9/34 (26.5%) |
| `B_bm25_ctx` (BM25 (ctx_body, unfiltered)) | 55.1% (39.7%–69.2%) | 60.3% | 0.451 | 0.472 (0.337–0.598) | 9/34 (26.5%) |
| `B_bm25_body_filtered` (BM25 (body only, entity+date filtered)) | 83.3% (71.8%–93.6%) | 88.5% | 0.681 | 0.716 (0.605–0.821) | 0/34 (0.0%) |
| `B_bm25_ctx_filtered` (BM25 (ctx_body, entity+date filtered)) | 80.8% (67.9%–91.0%) | 89.7% | 0.685 | 0.720 (0.606–0.824) | 0/34 (0.0%) |
| `A_dense_gemini` (Dense Gemini 3072d (ctx_body, unfiltered)) | 62.8% (47.4%–75.6%) | 80.8% | 0.537 | 0.591 (0.476–0.701) | 14/34 (41.2%) |
| `A_dense_gemini_filtered` (Dense Gemini 3072d (ctx_body, entity+date filtered)) | 91.0% (82.1%–97.4%) | 96.2% | 0.834 | 0.850 (0.768–0.922) | 0/34 (0.0%) |
| `D_hybrid_gemini` (Hybrid RRF Gemini+BM25 (ctx_body, unfiltered)) | 69.2% (55.1%–82.1%) | 73.1% | 0.551 | 0.590 (0.460–0.708) | 11/34 (32.4%) |
| `D_hybrid_gemini_filtered` (Hybrid RRF Gemini+BM25 (ctx_body, entity+date filtered)) | 91.0% (82.1%–98.7%) | 96.2% | 0.810 | 0.840 (0.751–0.912) | 0/34 (0.0%) |

## Paired Bootstrap vs `B_bm25_ctx_filtered`

| Variant | dRecall@5 (95% CI) | Sig? | dnDCG@10 (95% CI) | Sig? |
|---|---:|:---:|---:|:---:|
| `B_bm25_body` | -28.2% (-42.3% to -15.4%) | yes | -0.250 (-0.352 to -0.158) | yes |
| `B_bm25_ctx` | -25.6% (-39.7% to -12.8%) | yes | -0.248 (-0.348 to -0.154) | yes |
| `B_bm25_body_filtered` | +2.6% (+0.0% to +7.7%) | no | -0.003 (-0.032 to +0.026) | no |
| `A_dense_gemini` | -17.9% (-34.6% to -1.3%) | yes | -0.128 (-0.251 to +0.003) | no |
| `A_dense_gemini_filtered` | +10.3% (-1.3% to +23.1%) | no | +0.130 (+0.043 to +0.231) | yes |
| `D_hybrid_gemini` | -11.5% (-28.2% to +6.4%) | no | -0.130 (-0.247 to -0.010) | yes |
| `D_hybrid_gemini_filtered` | +10.3% (+0.0% to +23.1%) | no | +0.121 (+0.057 to +0.196) | yes |

## Per-Type Recall@5 Breakdown

| Query Type | n | `B_bm25_body` | `B_bm25_ctx` | `B_bm25_body_filtered` | `B_bm25_ctx_filtered` | `A_dense_gemini` | `A_dense_gemini_filtered` | `D_hybrid_gemini` | `D_hybrid_gemini_filtered` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `as_of_temporal` | 9 | 22.2% | 22.2% | 88.9% | 88.9% | 44.4% | 88.9% | 44.4% | 88.9% |
| `direct_lookup` | 10 | 50.0% | 60.0% | 80.0% | 80.0% | 80.0% | 100.0% | 80.0% | 100.0% |
| `entity_applicability` | 7 | 100.0% | 100.0% | 100.0% | 100.0% | 71.4% | 100.0% | 100.0% | 100.0% |
| `exact_identifier` | 5 | 80.0% | 80.0% | 80.0% | 80.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| `kyc_dpdp_multihop` | 4 | 37.5% | 37.5% | 62.5% | 62.5% | 37.5% | 62.5% | 50.0% | 87.5% |
| `stale_status` | 4 | 25.0% | 25.0% | 75.0% | 50.0% | 25.0% | 75.0% | 25.0% | 50.0% |
