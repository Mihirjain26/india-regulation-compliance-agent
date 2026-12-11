# Retrieval Ablation Results (dev split, n=39)

- **Timestamp (UTC):** `2026-12-11T06:56:42.783053+00:00`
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

## Paired Bootstrap vs `B_bm25_ctx_filtered`

| Variant | dRecall@5 (95% CI) | Sig? | dnDCG@10 (95% CI) | Sig? |
|---|---:|:---:|---:|:---:|
| `B_bm25_body` | -28.2% (-42.3% to -15.4%) | yes | -0.250 (-0.352 to -0.158) | yes |
| `B_bm25_ctx` | -25.6% (-39.7% to -12.8%) | yes | -0.248 (-0.348 to -0.154) | yes |
| `B_bm25_body_filtered` | +2.6% (+0.0% to +7.7%) | no | -0.003 (-0.032 to +0.026) | no |

## Per-Type Recall@5 Breakdown

| Query Type | n | `B_bm25_body` | `B_bm25_ctx` | `B_bm25_body_filtered` | `B_bm25_ctx_filtered` |
|---|---:|---:|---:|---:|---:|
| `as_of_temporal` | 9 | 22.2% | 22.2% | 88.9% | 88.9% |
| `direct_lookup` | 10 | 50.0% | 60.0% | 80.0% | 80.0% |
| `entity_applicability` | 7 | 100.0% | 100.0% | 100.0% | 100.0% |
| `exact_identifier` | 5 | 80.0% | 80.0% | 80.0% | 80.0% |
| `kyc_dpdp_multihop` | 4 | 37.5% | 37.5% | 62.5% | 62.5% |
| `stale_status` | 4 | 25.0% | 25.0% | 75.0% | 50.0% |
