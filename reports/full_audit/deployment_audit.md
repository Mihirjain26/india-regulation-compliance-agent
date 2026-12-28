# Phase 10 — Deployment & Infrastructure Audit

**Live Deployment:** `https://india-regulation-compliance-agent.onrender.com`  
**Render Service:** `srv-dcp1ebcipgvc7397a2sg` (`india-regulation-compliance-agent`, Free plan, `0.1 vCPU`, `512 MiB` RAM, `--workers 1`, watches `main`)

---

## 1. Critical Deployment Drift (`main` vs. `v1.1`)

> **CONFIRMED:** Production Render does **NOT** run `v1.1` (`751fce4`). It serves **`v1.0.0-live` (`09462e5`)**!

| Check | Live Render (`09462e5`) | Local `v1.1` (`751fce4`) | Impact |
|---|---|---|---|
| HTML `<title>` & Size | `"India Regulatory KYC & DPDP Compliance Agent"` (`60,761` B) | `"RegAgent — India Regulatory KYC & DPDP Intelligence"` (`111,130` B) | Old developer UI live to recruiters; no Evidence Inspector or Audit KPI page. |
| `openapi.json` `info.version` | `"1.0.0"` | `"1.0.0"` (also unbumped!) | Version header cannot distinguish deployments. |
| `422` PII Echo | **`YES` (leaks raw Aadhaar!)** | `NO` (scrubbed) | **Live `P1` privacy bug.** |
| `dense_qwen3` on `pgvector` | **`200 completed`** | `422` | Silent fallback/costly query on unsupported mode. |
| Security Headers | Missing `HSTS`, `Permissions-Policy`, `COOP`, `CORP` | Present (note HSTS unconditional on HTTP) | Missing hardening headers live. |
| `render.yaml` `region:` | **Omitted** (likely US-West/Oregon) | `region: singapore` | Causes **`~1.15 s` `/ready` RTT** (vs Neon `ap-southeast-1`). |
| `Dockerfile` digests & `/app` perms | Unpinned tags, `chown -R appuser:appuser /app` | SHA-256 pinned digests, read-only `/app` | Mutable base images & writable app tree live. |
| Shared Postgres pool & timeouts | **3 separate pools**, no timeouts | 1 shared pool (`5s`/`8s`) | Higher Neon connection pressure & hang risk. |
| `ci.yml` `pip-audit` job | Absent on `main` | Present in `v1.1` | Only runs on `main` pushes & PRs (`v1.1` pushes never trigger CI!). |

---

## 2. Container & Image Measurements (Local Docker)

| Image Tag | Size | Notes |
|---|---|---|
| `regagent:v1` *(currently running in `regagent-api`!)* | **`2.89 GB`** | Pre-`84ce431` image (`flashrank`/`pandas`/`pyarrow` era; `98.15 MiB` idle RAM). |
| `regagent:local-qdrant` | `2.53 GB` | Abandoned experiment (`893.8/903.0 MiB` RAM — exceeded Render `512 MiB`). |
| `regagent:pgvector` | **`1.65 GB`** | Current slim API image (`195.7 MiB` idle / `205.1 MiB` peak in earlier `--memory=512m` load test). |
| `regagent:qdrant-cloud` | `1.65 GB` | Same slim footprint without `fastembed`. |

*Note: `pypdf` and `huggingface-hub` remain inside runtime images (`pyproject.toml`) despite being ingest-only. Moving them to `ingest` extra would trim size and surface slightly further.*

---

## 3. Infrastructure & CI/CD Gaps
1. **CI Branch Trigger Gap (`.github/workflows/ci.yml:3-5`):** Only triggers on `push: branches: [main]` and `pull_request` — none of the 5 `v1.1` branch pushes triggered GitHub Actions automatically.
2. **Health Check Semantics:** Both `Dockerfile` `HEALTHCHECK` and `render.yaml` `healthCheckPath` hit `/healthz` (process-alive only). Good to prevent restart loops during brief Neon/Gemini blips, but Render will route traffic even when Neon is unreachable. Pair with external uptime monitoring hitting `/ready`.
3. **No Automated Rollback or Staging Service:** Only a single free Render service exists; promoting `v1.1` requires merging/pushing to `main` (triggering immediate prod rebuild) and rolling back manually via Render dashboard or `git revert` (note: Neon DB migration for `tsv` must be backward-compatible).
4. **In-Memory Rate-Limit / Demo Caps Reset on Sleep:** Render Free sleeps after 15 min idle (~`60–90 s` cold start), wiping `_buckets` and `demo_daily_token_limit=200`.
5. **Render Proxy IP Handling:** Live `render.yaml` sets `REGAGENT_RATE_LIMIT_RPM=20`, yet `request.client.host` without trusted proxy CIDR parsing broke per-IP throttling (`AUD-02`).
6. **Note on `data` License:** Copy of `vaquill/open-india-law` `v2026.08` carries CC BY 4.0 attribution; post-`2026-12-15` copies carry stricter terms (`DEPLOY.md`). Standalone FastMCP server stays correctly undeployed.
