# Retrieval Ablation Results (dev split, n=45)

- **Timestamp (UTC):** `2026-12-12T07:05:54.097827+00:00`
- **Git SHA:** `dc20179eb093e989d11501f69f841465b5be07bf`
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
| `D_hybrid_gemini` (Hybrid RRF Gemini+BM25 (ctx_body, unfiltered)) | 73.3% (60.0%–85.6%) | 76.7% | 0.598 | 0.635 (0.519–0.745) | 10/35 (28.6%) |
| `D_hybrid_gemini_filtered` (Hybrid RRF Gemini+BM25 (ctx_body, entity+date filtered)) | 92.2% (84.4%–98.9%) | 96.7% | 0.824 | 0.853 (0.781–0.918) | 0/35 (0.0%) |
| `G_bm25_ctx_rerank` (BM25 + MiniLM Rerank Top-20 (ctx_body, entity+date filtered)) | 78.9% (67.8%–88.9%) | 83.3% | 0.751 | 0.761 (0.648–0.860) | 0/35 (0.0%) |
| `G_dense_gemini_rerank` (Dense Gemini + MiniLM Rerank Top-20 (ctx_body, entity+date filtered)) | 80.0% (68.9%–91.1%) | 86.7% | 0.766 | 0.781 (0.674–0.876) | 0/35 (0.0%) |
| `G_hybrid_gemini_rerank` (Hybrid RRF Gemini+BM25 + MiniLM Rerank Top-20 (ctx_body, entity+date filtered)) | 81.1% (70.0%–91.1%) | 88.9% | 0.776 | 0.793 (0.693–0.882) | 0/35 (0.0%) |
| `A_dense_qwen3_filtered` (Dense Qwen3 1024d (ctx_body, entity+date filtered)) | 86.7% (76.7%–94.4%) | 88.9% | 0.783 | 0.793 (0.698–0.880) | 0/35 (0.0%) |
| `D_hybrid_qwen3_filtered` (Hybrid RRF Qwen3+BM25 (ctx_body, entity+date filtered)) | 85.6% (75.6%–94.4%) | 94.4% | 0.779 | 0.810 (0.724–0.888) | 0/35 (0.0%) |
| `G_hybrid_qwen3_rerank` (Hybrid RRF Qwen3+BM25 + MiniLM Rerank Top-20 (ctx_body, entity+date filtered)) | 80.0% (68.9%–91.1%) | 84.4% | 0.757 | 0.770 (0.659–0.867) | 0/35 (0.0%) |

## Paired Bootstrap vs `B_bm25_ctx_filtered`

| Variant | dRecall@5 (95% CI) | Sig? | dnDCG@10 (95% CI) | Sig? |
|---|---:|:---:|---:|:---:|
| `B_bm25_body` | -26.7% (-40.0% to -14.4%) | yes | -0.223 (-0.320 to -0.136) | yes |
| `B_bm25_ctx` | -24.4% (-37.8% to -13.3%) | yes | -0.225 (-0.319 to -0.139) | yes |
| `B_bm25_body_filtered` | -2.2% (-6.7% to +0.0%) | no | -0.007 (-0.030 to +0.018) | no |
| `A_dense_gemini` | -17.8% (-33.3% to -3.3%) | yes | -0.109 (-0.215 to +0.008) | no |
| `A_dense_gemini_filtered` | +6.7% (-2.2% to +16.7%) | no | +0.122 (+0.047 to +0.207) | yes |
| `D_hybrid_gemini` | -12.2% (-26.7% to +2.2%) | no | -0.104 (-0.209 to +0.002) | no |
| `D_hybrid_gemini_filtered` | +6.7% (-2.2% to +15.6%) | no | +0.114 (+0.056 to +0.185) | yes |
| `G_bm25_ctx_rerank` | -6.7% (-15.6% to +2.2%) | no | +0.021 (-0.060 to +0.099) | no |
| `G_dense_gemini_rerank` | -5.6% (-15.6% to +4.4%) | no | +0.041 (-0.044 to +0.131) | no |
| `G_hybrid_gemini_rerank` | -4.4% (-14.4% to +5.6%) | no | +0.053 (-0.027 to +0.141) | no |
| `A_dense_qwen3_filtered` | +1.1% (-8.9% to +11.1%) | no | +0.054 (-0.027 to +0.143) | no |
| `D_hybrid_qwen3_filtered` | +0.0% (-8.9% to +8.9%) | no | +0.070 (+0.019 to +0.137) | yes |
| `G_hybrid_qwen3_rerank` | -5.6% (-15.6% to +4.4%) | no | +0.030 (-0.061 to +0.121) | no |

## Paired Bootstrap vs `D_hybrid_gemini_filtered`

| Variant | dRecall@5 (95% CI) | Sig? | dnDCG@10 (95% CI) | Sig? |
|---|---:|:---:|---:|:---:|
| `B_bm25_body` | -33.3% (-46.7% to -21.1%) | yes | -0.337 (-0.440 to -0.240) | yes |
| `B_bm25_ctx` | -31.1% (-44.4% to -18.9%) | yes | -0.338 (-0.439 to -0.246) | yes |
| `B_bm25_body_filtered` | -8.9% (-18.9% to +0.0%) | no | -0.120 (-0.201 to -0.052) | yes |
| `B_bm25_ctx_filtered` | -6.7% (-15.6% to +2.2%) | no | -0.114 (-0.185 to -0.056) | yes |
| `A_dense_gemini` | -24.4% (-36.7% to -13.3%) | yes | -0.222 (-0.300 to -0.145) | yes |
| `A_dense_gemini_filtered` | +0.0% (-4.4% to +6.7%) | no | +0.008 (-0.029 to +0.049) | no |
| `D_hybrid_gemini` | -18.9% (-31.1% to -8.9%) | yes | -0.218 (-0.302 to -0.139) | yes |
| `G_bm25_ctx_rerank` | -13.3% (-23.3% to -4.4%) | yes | -0.092 (-0.185 to -0.013) | yes |
| `G_dense_gemini_rerank` | -12.2% (-22.2% to -4.4%) | yes | -0.072 (-0.158 to +0.000) | no |
| `G_hybrid_gemini_rerank` | -11.1% (-20.0% to -3.3%) | yes | -0.061 (-0.139 to +0.009) | no |
| `A_dense_qwen3_filtered` | -5.6% (-14.4% to +2.2%) | no | -0.060 (-0.133 to +0.010) | no |
| `D_hybrid_qwen3_filtered` | -6.7% (-14.4% to -1.1%) | yes | -0.043 (-0.085 to -0.007) | yes |
| `G_hybrid_qwen3_rerank` | -12.2% (-22.2% to -4.4%) | yes | -0.083 (-0.171 to -0.010) | yes |

## Per-Type Recall@5 Breakdown

| Query Type | n | `B_bm25_body` | `B_bm25_ctx` | `B_bm25_body_filtered` | `B_bm25_ctx_filtered` | `A_dense_gemini` | `A_dense_gemini_filtered` | `D_hybrid_gemini` | `D_hybrid_gemini_filtered` | `G_bm25_ctx_rerank` | `G_dense_gemini_rerank` | `G_hybrid_gemini_rerank` | `A_dense_qwen3_filtered` | `D_hybrid_qwen3_filtered` | `G_hybrid_qwen3_rerank` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `as_of_temporal` | 9 | 22.2% | 22.2% | 88.9% | 88.9% | 44.4% | 88.9% | 44.4% | 88.9% | 77.8% | 77.8% | 77.8% | 88.9% | 88.9% | 77.8% |
| `direct_lookup` | 14 | 64.3% | 71.4% | 85.7% | 85.7% | 85.7% | 100.0% | 85.7% | 100.0% | 85.7% | 92.9% | 92.9% | 100.0% | 92.9% | 92.9% |
| `entity_applicability` | 7 | 100.0% | 100.0% | 100.0% | 100.0% | 71.4% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| `exact_identifier` | 6 | 83.3% | 83.3% | 83.3% | 83.3% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 83.3% | 100.0% | 100.0% |
| `gap_2016_2025` | 1 | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% |
| `kyc_dpdp_multihop` | 4 | 37.5% | 37.5% | 62.5% | 62.5% | 37.5% | 62.5% | 50.0% | 87.5% | 37.5% | 25.0% | 37.5% | 50.0% | 62.5% | 25.0% |
| `stale_status` | 4 | 25.0% | 25.0% | 50.0% | 75.0% | 25.0% | 75.0% | 25.0% | 50.0% | 25.0% | 25.0% | 25.0% | 50.0% | 25.0% | 25.0% |
