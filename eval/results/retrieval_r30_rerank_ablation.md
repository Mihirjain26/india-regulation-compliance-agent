# Retrieval Recall@30 & Cross-Encoder Reranker Ablation (`dev`, `n = 45`)

- **Branch:** `feat/retrieval-r30-rerank` (off `feat/llm-router-rework` `f40d3a8`)
- **Backend:** Neon `pgvector` hybrid RRF (`prefetch_limit=60`), cached live `gemini-embedding-001` 3072d vectors (`45/45`), `eval_today=2026-12-12`
- **Note:** Single-hop retrieval diagnostics (excludes `repeal_boost` and `multihop_kyc_dpdp` runtime strategies, so `stl_01`/`stl_02`/`kd_04` measure raw single-hop ranking).

## 1. Is Gold in Top 30?

| Filter Mode | `R@5` (cid / sec) | `R@10` (cid / sec) | `R@20` (cid / sec) | **`R@30` (cid / sec)** | `MRR` (cid / sec) |
|---|---:|---:|---:|---:|---:|
| Extracted (regex) | `73.3%` / `84.4%` (`33/45`) | `86.7%` / `91.1%` (`39/45`) | `88.9%` / `91.1%` (`40/45`) | **`93.3%` / `93.3%` (`42/45`)** | `0.544` / `0.660` |
| Oracle (`entity + as_of`) | `82.2%` / `91.1%` (`37/45`) | `88.9%` / `93.3%` (`40/45`) | `91.1%` / `93.3%` (`41/45`) | **`95.6%` / `95.6%` (`43/45`)** | `0.612` / `0.735` |

**Yes** — gold sits in Top 30 for **42/45** extracted (`43/45` oracle) queries (`dl_01` @24, `id_01` @6, `tmp_03` @7, `kd_04` @8, `kd_01` @28, `stl_01` @26, `clr_02` @17, `clr_03` @6, `clr_04` @6). Only `ent_09` and `stl_02` miss Top 30 under oracle filters (`id_03` misses under extracted because regex dropped `"dated September 17, 2013"`).

## 2. Extracted-Filter Ablation (`30 → K`)

| Variant | `cid R@K` | `sec R@K` | `MRR` | `avg_chars` | Latency / RAM |
|---|---:|---:|---:|---:|---|
| Hybrid `k=5` (baseline) | `73.3%` (`33/45`) | `84.4%` (`38/45`) | `0.522` | `4,780` | `0 ms` / `0 MB` |
| Hybrid `k=5` + `sec_cap=1` (no expand) | `68.9%` (`31/45`) | `84.4%` (`38/45`) | `0.504` | — | `0 ms` / `0 MB` *(worse: drops sibling gold)* |
| Hybrid `k=5` + `ordered exp<=3200` | `77.8%` (`35/45`) | `84.4%` (`38/45`) | `0.522` | `10,821` | `<5 ms` / `0 MB` |
| Hybrid `k=5` + `short<400 exp<=3200` | `75.6%` (`34/45`) | `84.4%` (`38/45`) | `0.522` | `5,977` | `<5 ms` / `0 MB` *(fixes `dl_01` + `dl_02`)* |
| `bge-reranker-v2-m3-int8` `30→5` | `66.7%` (`30/45`) | `71.1%` (`32/45`) | **`0.615`** | `5,079` | **`+16,270 ms` mean / `+25,363 ms` p95**, `0.57 GB` disk |
| `RRF(hybrid, bge w=0.3)` `30→5` | `73.3%` (`33/45`) | `80.0%` (`36/45`) | `0.524` | `5,000` | `+16.3 s` / `>1 GB` RAM |
| `hybrid k=8` | **`86.7%` (`39/45`)** | **`91.1%` (`41/45`)** | `0.541` | `7,969` | `~0 ms` / `0 MB` |
| `hybrid k=10` | **`86.7%` (`39/45`)** | **`91.1%` (`41/45`)** | `0.541` | `9,941` | `~0 ms` / `0 MB` |
| **`hybrid k=10` + `short<400 exp<=3200`** | **`88.9%` (`40/45`)** | **`91.1%` (`41/45`)** | `0.541` | `12,669` | `<5 ms` / `0 MB` (**ORA: `91.1%` `41/45`**) |

## 3. Why `BAAI/bge-reranker-v2-m3-int8` Is Rejected (Negative Result #2, After `FM-20` MiniLM)
- **Where it shines:** `dl_01` jumped rank **`24 → 1`**, `tmp_03` jumped rank **`7 → 1`**, `MRR@5` jumped **`+0.093`** (`0.522 → 0.615` EXT; `0.600 → 0.678` ORA), and `nDCG@5` jumped **`+0.054`**.
- **Where it breaks (same failure mode as MiniLM `FM-20`):** 5 repeal/applicability boilerplate queries dropped out of Top 5 (`ent_02`: `4→24`, `ent_04`: `5→18`, `ent_05`: `3→12`, `ent_06`: `3,5→7,11`, `stl_03`: `4→17`), plus `kd_01`. Generic cross-encoders penalize `"stand repealed..."` text for `"Which 2025 Direction applies to X?"` questions.
- **Systems cost:** `16.3s` mean / `25.4s` p95 on 8-thread CPU (`fastembed 0.10.1`, `onnxruntime 1.32.0`, `batch_size=8`, `max_chars=1800`) and `0.57 GB` on disk (`>1 GB` RAM loaded — exceeds Render Free `512 MiB`).
- **Selected shipping design:** Use **`k=10`** (already the API/graph default; `eval_agent.py` used `-k 5`!) plus **RBAC-checked, deduplicated, `source_chunk_id`-ordered short-clause parent expansion** (`len(body) < 400`, capped at `3,200` chars). Note: `ent_09` (`ARC Sec 65`) stays outside Top 30 without `repeal_boost` / title-aware applicability scoring.
