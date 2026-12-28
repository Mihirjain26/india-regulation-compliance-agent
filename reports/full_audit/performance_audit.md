# Phase 11 — Performance & Stress Audit

**Methodology:** Respecting free-tier limits, **live Render** received only gentle sequential probes (zero load blasts). Controlled concurrency tests (`c1`, `c5`, `c10`, `c25`) ran **locally** against `InMemoryRegulationBackend` + `DeterministicExtractiveLlmClient` (Python 3.12, single process) to isolate API/Presidio/LangGraph overhead.

---

## 1. Live Render Sequential Latency (`v1.0.0-live`, `09462e5`, from India)

| Endpoint | Calls | Latency (ms) | Notes |
|---|---:|---:|---|
| `GET /docs` | 1 | `431.3` | Static Swagger HTML (baseline cross-region RTT floor). |
| `HEAD /` | 1 | `425.7` | Static UI HEAD. |
| `GET /v1/query` (`405`) / `404` | 1 each | `414.8–428.0` | Fast ASGI error path. |
| `POST /v1/demo-token` | 1 | `467.5` | HS256 JWT mint (no DB call). |
| `GET /` | 1 | `780.8` | `60,761` B HTML download. |
| `GET /healthz` | 1 | `1,276.8` | First probe after idle/TLS setup (or jitter). |
| `GET /health` | 1 | `1,236.1` | No DB call; TLS/network variance on Render Free. |
| `GET /ready` | 1 + 3 repeats | **`1,171.9` / `1,150.2`, `1,147.3`, `1,157.5`** | **Uncached DB + Neon cross-region RTT (`~725 ms` over `~425 ms` base RTT)!** |

*Historical live Render query latency from earlier `phase2` audit (`09462e5`, not re-run to avoid burning Gemini quota):* `bm25 p50 = 6.5 s`, `hybrid p50 = 8.4 s`, `max = 19.1 s`, `3 concurrent bm25 = 16.8–17.7 s` each; earlier `v1.1` `e2e_compare.py` showed fast pre-LLM refusals dropped `2,384 ms → 24.1 ms` (`A04`), `7,061 ms → 37.8 ms` (`O01`), `2,378 ms → 20.9 ms` (`2019 gap`), and cached `/ready` dropped `185.1 ms → 10.4 ms` locally!

---

## 2. Controlled Local Concurrency Probe (`v1.1` `751fce4`, `InMemoryRegulationBackend`, Zero Network/LLM)

| Concurrency | Statuses | `p50` (ms) | `p95` (ms) | `max` (ms) | Throughput (req/s) |
|---:|---|---:|---:|---:|---:|
| `1` | `{200: 1}` | **`27.52`** | `27.52` | `27.52` | `35.96` |
| `5` | `{200: 5}` | **`159.63`** | `162.56` | `162.56` | `30.26` |
| `10` | `{200: 10}` | **`324.06`** | `331.66` | `331.66` | `29.70` |
| `25` | `{200: 25}` | **`849.73`** | `870.57` | `872.63` | `28.53` |

### Key Bottleneck Diagnosis
- **Exact linear latency scaling (`27.5 ms` → `159.6 ms` → `324.1 ms` → `849.7 ms`) with flat throughput (`28.5–36.0 req/s`)!** Even *with zero database, zero embeddings, and zero LLM*, synchronous Presidio regex scanning (`PiiGuard`) + `TestClient` single-process serialization caps CPU throughput around **`~30 req/s` per worker** (`~28–34 ms`/request pure Python CPU). On Render Free (`0.1 vCPU`), CPU contention is **10× worse**.
- **Double Retry Latency Explosion (Confirmed Risk):** `google-genai` internal tenacity retries × app `max_retries=2` can turn a transient `503` into multi-attempt stalls exceeding the `25 s` total budget.
- **Unbound Cross-Region DB RTT (Live `09462e5`):** Missing `region: singapore` adds **`~700 ms` per DB round-trip** across Neon `ap-southeast-1` (multiple sequential trips per query!).
- **Memory Headroom:** Local `regagent:pgvector` (`512m` limit) ran at `195.7 MiB` idle / `205.1 MiB` peak (`306.9 MiB` headroom) under 8 concurrent `bm25` queries. Local `regagent-api` (`v1`, running 12 h idle) sat at **`98.15 MiB`**.
- **Cold Start:** Render Free sleeps after 15 min idle (`~60–90 s` wake-up); Neon Free auto-suspends (~`1–3 s` wake-up).
- **Blocked / Deferred Load Tests:** Live `c5`/`c10`/`c25` stress tests against Render, sustained soak testing (memory leak verification for `_buckets` & `InMemoryLedgerSink`), and live Docker `v1.1` `pgvector` + `gemini` p99 (`n>=100`) were NOT executed during this read-only audit to protect free-tier quotas.
