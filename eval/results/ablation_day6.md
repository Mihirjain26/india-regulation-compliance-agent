# Retrieval Ablation Results (dev split, n=45)

- **Timestamp (UTC):** `2026-12-12T06:18:54.309950+00:00`
- **Git SHA:** `37b23247ee2f3222814f07fdcd1efe2082a0f396`
- **Snapshot:** `v2026.08`
- **Seed / Bootstrap:** `42` / `2000`

## Overall Metrics (with 95% Bootstrap CIs)

| Variant | Recall@5 (95% CI) | Recall@10 | MRR | nDCG@10 (95% CI) | Entity Leak |
|---|---:|---:|---:|---:|---:|
| `B_bm25_body` (BM25 (body only, unfiltered)) | 58.9% (44.4%–72.2%) | 65.6% | 0.483 | 0.517 (0.395–0.639) | 9/35 (25.7%) |
| `B_bm25_ctx` (BM25 (ctx_body, unfiltered)) | 61.1% (46.7%–74.4%) | 65.6% | 0.488 | 0.515 (0.397–0.630) | 9/35 (25.7%) |
| `B_bm25_body_filtered` (BM25 (body only, entity+date filtered)) | 83.3% (72.2%–93.3%) | 90.0% | 0.696 | 0.733 (0.640–0.820) | 0/35 (0.0%) |
| `B_bm25_ctx_filtered` (BM25 (ctx_body, entity+date filtered)) | 85.6% (75.6%–94.4%) | 91.1% | 0.704 | 0.740 (0.643–0.823) | 0/35 (0.0%) |
| `A_dense_gemini` (Dense Gemini 3072d (ctx_body, unfiltered)) | 67.8% (54.4%–81.1%) | 81.1% | 0.585 | 0.631 (0.523–0.741) | 14/35 (40.0%) |
| `A_dense_gemini_filtered` (Dense Gemini 3072d (ctx_body, entity+date filtered)) | 92.2% (84.4%–97.8%) | 96.7% | 0.845 | 0.862 (0.788–0.926) | 0/35 (0.0%) |
| `D_hybrid_gemini` (Hybrid RRF Gemini+BM25 (ctx_body, unfiltered)) | 73.3% (60.0%–85.6%) | 76.7% | 0.611 | 0.645 (0.526–0.754) | 10/35 (28.6%) |
| `D_hybrid_gemini_filtered` (Hybrid RRF Gemini+BM25 (ctx_body, entity+date filtered)) | 92.2% (84.4%–98.9%) | 96.7% | 0.824 | 0.853 (0.781–0.918) | 0/35 (0.0%) |

## Paired Bootstrap vs `B_bm25_ctx_filtered`

| Variant | dRecall@5 (95% CI) | Sig? | dnDCG@10 (95% CI) | Sig? |
|---|---:|:---:|---:|:---:|
| `B_bm25_body` | -26.7% (-40.0% to -14.4%) | yes | -0.223 (-0.320 to -0.136) | yes |
| `B_bm25_ctx` | -24.4% (-37.8% to -13.3%) | yes | -0.225 (-0.319 to -0.139) | yes |
| `B_bm25_body_filtered` | -2.2% (-6.7% to +0.0%) | no | -0.007 (-0.030 to +0.018) | no |
| `A_dense_gemini` | -17.8% (-33.3% to -3.3%) | yes | -0.109 (-0.215 to +0.008) | no |
| `A_dense_gemini_filtered` | +6.7% (-2.2% to +16.7%) | no | +0.122 (+0.047 to +0.207) | yes |
| `D_hybrid_gemini` | -12.2% (-26.7% to +2.2%) | no | -0.095 (-0.205 to +0.018) | no |
| `D_hybrid_gemini_filtered` | +6.7% (-2.2% to +15.6%) | no | +0.114 (+0.056 to +0.185) | yes |

## Per-Type Recall@5 Breakdown

| Query Type | n | `B_bm25_body` | `B_bm25_ctx` | `B_bm25_body_filtered` | `B_bm25_ctx_filtered` | `A_dense_gemini` | `A_dense_gemini_filtered` | `D_hybrid_gemini` | `D_hybrid_gemini_filtered` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `as_of_temporal` | 9 | 22.2% | 22.2% | 88.9% | 88.9% | 44.4% | 88.9% | 44.4% | 88.9% |
| `direct_lookup` | 14 | 64.3% | 71.4% | 85.7% | 85.7% | 85.7% | 100.0% | 85.7% | 100.0% |
| `entity_applicability` | 7 | 100.0% | 100.0% | 100.0% | 100.0% | 71.4% | 100.0% | 100.0% | 100.0% |
| `exact_identifier` | 6 | 83.3% | 83.3% | 83.3% | 83.3% | 100.0% | 100.0% | 100.0% | 100.0% |
| `gap_2016_2025` | 1 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| `kyc_dpdp_multihop` | 4 | 37.5% | 37.5% | 62.5% | 62.5% | 37.5% | 62.5% | 50.0% | 87.5% |
| `stale_status` | 4 | 25.0% | 25.0% | 50.0% | 75.0% | 25.0% | 75.0% | 25.0% | 50.0% |
