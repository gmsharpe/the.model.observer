# Running the PoC: Eliminating the Double Idle Tax

Reproducible `$0.00` local streaming SSE, SQLite WAL / D1 Sessions, Copy-on-Write branch-depth, and Marc Brooker-style Aurora DSQL OCC benchmark harness—paired with optional ephemeral multi-cloud Terraform stacks (`AWS`, `GCP`, `Cloudflare`) designed for clean `$0.00` teardown.

---

## 1. Prerequisites & Compatible Environments

- **Compatible IDEs / Dev Environments**: Any terminal or editor works (VS Code, Cursor, JetBrains, Neovim, or plain PowerShell/Bash—**zero IDE lock-in**).
- **Required for `$0.00` Local Replay**:
  - **Python `3.11+`** (tested on `3.12.3`) with `pip`
  - **Node.js `22+` (ESM)** (tested on `v22.23.2`) for verifying the Effect 4.0 + TanStack Start 1.0 TypeScript seams
- **Optional (Only for Ephemeral Multi-Cloud IaC Validation / Live Smoke)**:
  - **Terraform `>= 1.6.0`** (tested on `1.9.3`)
  - Cloud CLIs *only* if executing optional live apply: `aws` CLI v2, `gcloud` CLI, `wrangler` CLI

### Core Libraries & What Each Does

| Library / Module | Role in This PoC |
| :--- | :--- |
| Python stdlib `asyncio` + `sqlite3` (WAL) + `heapq` | Real loopback HTTP/1.1 SSE streaming server, local 50,000-row SQLite `EXPLAIN QUERY PLAN` benchmark, Marc Brooker discrete-event OCC simulator, and 5-runtime Azure ACA + FastAPI 0.135 `SIGTERM` drain / `Last-Event-ID` loopback verifier (`$0.00`, zero external services). |
| `pytest` | Deterministic regression tests verifying billing crossover invariants, SSE abort cleanup, SQLite scan reductions, and OCC recovery (`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`). |
| `matplotlib` + `pillow` + `numpy` | Deterministic chart, scenario diagram, equation card, table, and GIF generation from `outputs/*.json`. |
| Node.js 22 ESM + `effect` 4.0 / `@tanstack/react-start` 1.0 reference seams | Typed error channels (`OccConflict40001`, `DsqlQuota54000`, `RateLimited429`, `StreamAborted`), `Schedule.exponential` + jitter, `Effect.acquireRelease`, and portable `createServerFn`. |
| Terraform (`aws ~> 5.95`, `google ~> 6.0`, `cloudflare ~> 4.40`) | Scale-to-zero ephemeral IaC for Aurora PG 17 `0-ACU` + Aurora DSQL, Cloud Run v2, and Cloudflare Workers + D1. |

---

## 2. What It Costs to Duplicate This PoC

| Track | Expected Spend | Why |
| :--- | :---: | :--- |
| **Default Local Deterministic Replay (`app/run_benchmarks.py` + `pytest` + `terraform validate`)** | **`$0.00`** | Runs real loopback `asyncio` SSE streams, local SQLite WAL (`50,000` rows), Node 22 ESM seam checks, discrete-event OCC simulation, and offline Terraform schema validation with zero cloud credentials or LLM API keys. |
| **Optional Ephemeral Cloud Smoke (`infra/{aws,gcp,cloudflare}/`, ~15 min run -> immediate `destroy`)** | **`<$2.50`** | Aurora DSQL includes `100k` free DPUs/mo (`$0` idle); Cloudflare Workers + D1 Free/Paid smoke is `$0–$5`; Cloud Run scale-to-zero (`min_instance_count = 0`) is `<$0.10`; a 15-min Aurora PG 17 Serverless v2 `0–2 ACU` test costs `<$0.10` before `destroy`. |

---

## 3. Quickstart (`$0.00` Local Replay — Under 30 Seconds)

From the repository root (or from the exported companion repo root, adjusting `app/` paths accordingly):

```powershell
# 1. Install minimal Python dependencies
pip install -r articles/streaming-ai-double-idle-tax-serverless/poc/requirements.txt

# 2. Execute the full 5-scenario local benchmark suite ($0.00)
python articles/streaming-ai-double-idle-tax-serverless/poc/app/run_benchmarks.py

# 2b. Or run the Azure Container Apps + FastAPI 0.135 SSE & SIGTERM drain module standalone ($0.00)
python articles/streaming-ai-double-idle-tax-serverless/poc/app/azure_aca_fastapi_sse_drain.py

# 3. Verify the Node.js 22 ESM Effect 4.0 + TanStack Start seam independently
node articles/streaming-ai-double-idle-tax-serverless/poc/app/ts_effect/verify_ts_seams.mjs

# 4. Run the full 12-test pytest verification suite (Windows fast flag disables slow global plugin autoload)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
pytest -v articles/streaming-ai-double-idle-tax-serverless/poc/tests
```

### Expected JSON Receipts Written to `outputs/`
- `outputs/benchmark_results.json` — Master telemetry for Scenarios 1–5 (`5s/15s/30s` SSE stalls, CoW branch-depth `0/1/3/5` & `~15 s` Aurora cold-resume coupling, OCC multi-seed summary, SQLite WAL `EXPLAIN QUERY PLAN` & D1 `withSession()` bookmark consistency, plus Azure ACA + FastAPI 0.135 drain summary).
- `outputs/azure_aca_sse_drain_comparison.json` — 5-runtime monthly cost curves (`10k / 100k / 1M` turns at `c = 1` & `c = 16` across Cloudflare Workers, Vercel Fluid Compute, Azure Container Apps Consumption `minReplicas=0/1`, AWS Fargate, and Google Cloud Run), 3-seed rolling-deploy `SIGTERM` survival rates (`10 s` Cloud Run vs. `30 s / 3,600 s` ACA vs. `120 s` Fargate), and live loopback `event: reconnect` + `Last-Event-ID` wire-handoff proof.
- `outputs/occ_simulation.json` — Detailed 3-seed Marc Brooker discrete-event OCC simulation (`async_await_naive` vs. `effect4_no_jitter` vs. `effect4_scoped_jitter`).
- `outputs/cost_report.json` — `CostTracker` telemetry confirming `actual_local_replay_usd: 0.0` alongside normalized per-1k / 100k / 1M session unit economics.
- `outputs/arch_cost_comparison.json` — Cross-cloud monthly hosting matrix (`c = 1` vs. `c = 16`) and combined Compute × Database 100k-session/mo stack comparison.

---

## 4. Offline Terraform Validation (`$0.00`, Zero Credentials)

Always disable HashiCorp checkpoint pings on Windows for sub-second CLI execution:

```powershell
$env:CHECKPOINT_DISABLE = "1"
$env:TF_IN_AUTOMATION = "1"

# Validate AWS (Aurora PG 17 0-ACU + Aurora DSQL), GCP (Cloud Run v2), and Cloudflare (Workers + D1)
.\shared\infra_templates\poc-infra.ps1 -Article streaming-ai-double-idle-tax-serverless -Provider aws -Action validate-offline
.\shared\infra_templates\poc-infra.ps1 -Article streaming-ai-double-idle-tax-serverless -Provider gcp -Action validate-offline
.\shared\infra_templates\poc-infra.ps1 -Article streaming-ai-double-idle-tax-serverless -Provider cloudflare -Action validate-offline
```

*(In the exported standalone public repo, run `terraform -chdir=infra/<provider> init -backend=false && terraform -chdir=infra/<provider> validate` directly.)*

---

## 5. Optional Live Cloud Smoke & Verified `$0.00` Teardown

> **Safety Gate**: Never commit `terraform.tfvars`, `*.tfstate`, or API tokens. Copy each `terraform.tfvars.example` to gitignored `terraform.tfvars` only when running an approved live smoke test, and destroy immediately afterward.

```powershell
# Optional live apply (requires explicit cloud auth: AWS CLI, gcloud ADC, or $env:CLOUDFLARE_API_TOKEN)
.\shared\infra_templates\poc-infra.ps1 -Article streaming-ai-double-idle-tax-serverless -Provider aws -Action plan
# .\shared\infra_templates\poc-infra.ps1 -Article streaming-ai-double-idle-tax-serverless -Provider aws -Action up

# Mandatory teardown back to $0.00/mo across every applied provider
.\shared\infra_templates\poc-infra.ps1 -Article streaming-ai-double-idle-tax-serverless -Provider aws -Action destroy
.\shared\infra_templates\poc-infra.ps1 -Article streaming-ai-double-idle-tax-serverless -Provider gcp -Action destroy
.\shared\infra_templates\poc-infra.ps1 -Article streaming-ai-double-idle-tax-serverless -Provider cloudflare -Action destroy

# Zero-orphan verification checks
aws resourcegroupstaggingapi get-resources --tag-filters Key=article,Values=streaming-ai-double-idle-tax-serverless
gcloud asset search-all-resources --query='labels.article:streaming-ai-double-idle-tax-serverless'
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/cloudflare/main.tf`](./infra/cloudflare/main.tf) · [`infra/gcp/main.tf`](./infra/gcp/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.65` (hard `--budget-cap-usd 1.50`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug streaming-ai-double-idle-tax-serverless
python articles/streaming-ai-double-idle-tax-serverless/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "cloudflare", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article streaming-ai-double-idle-tax-serverless -Provider $p -Action up
}
python articles/streaming-ai-double-idle-tax-serverless/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 1.50

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "cloudflare", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article streaming-ai-double-idle-tax-serverless -Provider $p -Action destroy -AutoApprove
}
```
