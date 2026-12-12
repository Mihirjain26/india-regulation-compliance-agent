# Retrieval Ablation Results (dev split, n=45)

- **Timestamp (UTC):** `2026-12-12T06:18:58.592193+00:00`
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

## Paired Bootstrap vs `B_bm25_ctx_filtered`

| Variant | dRecall@5 (95% CI) | Sig? | dnDCG@10 (95% CI) | Sig? |
|---|---:|:---:|---:|:---:|
| `B_bm25_body` | -26.7% (-40.0% to -14.4%) | yes | -0.223 (-0.320 to -0.136) | yes |
| `B_bm25_ctx` | -24.4% (-37.8% to -13.3%) | yes | -0.225 (-0.319 to -0.139) | yes |
| `B_bm25_body_filtered` | -2.2% (-6.7% to +0.0%) | no | -0.007 (-0.030 to +0.018) | no |

## Per-Type Recall@5 Breakdown

| Query Type | n | `B_bm25_body` | `B_bm25_ctx` | `B_bm25_body_filtered` | `B_bm25_ctx_filtered` |
|---|---:|---:|---:|---:|---:|
| `as_of_temporal` | 9 | 22.2% | 22.2% | 88.9% | 88.9% |
| `direct_lookup` | 14 | 64.3% | 71.4% | 85.7% | 85.7% |
| `entity_applicability` | 7 | 100.0% | 100.0% | 100.0% | 100.0% |
| `exact_identifier` | 6 | 83.3% | 83.3% | 83.3% | 83.3% |
| `gap_2016_2025` | 1 | 100.0% | 100.0% | 100.0% | 100.0% |
| `kyc_dpdp_multihop` | 4 | 37.5% | 37.5% | 62.5% | 62.5% |
| `stale_status` | 4 | 25.0% | 25.0% | 50.0% | 75.0% |
