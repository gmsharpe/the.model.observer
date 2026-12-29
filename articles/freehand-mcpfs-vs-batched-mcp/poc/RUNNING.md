# Running the PoC: Bash Is All You Need—Until You Need External Tools

Benchmarking **Hardened Sandboxed `FreeHand` + `openai/mcpfs` POSIX Tool Projection** against **Eager Serial MCP**, **Stateless MCP `2026-07-28` + Progressive Tool Search**, and **`INK-Q/agy-fast`-Style Batched MCP** across a 40-tool enterprise catalog, 12 multi-file/external-tool tasks, 6 local security probes, and 3 ephemeral cloud sandbox stacks (AWS ECS Fargate, GCP Cloud Run v2, Cloudflare Workers/Containers).

---

## 1. Prerequisites & Compatible Environments (Zero IDE Lock-In)

- **Compatible IDEs / Editors / Terminals**: Works identically in **VS Code**, **Cursor**, **Antigravity**, **PyCharm / JetBrains**, or any plain terminal (**PowerShell 7+**, **Windows Terminal**, **WSL2**, **macOS zsh**, or **Linux bash**). No proprietary IDE plugin is required.
- **Required CLIs for `$0.00` Local Replay & Unit Tests**:
  - `python` **3.11+** (verified on `Python 3.12.6`)
  - `pytest` **8.3+** (for the 6-test verification suite)
- **Optional CLIs (Only for Container Build, Offline IaC Validation, or Live Cloud Runs)**:
  - `terraform` **1.6+** (verified on `Terraform v1.9.3` via `validate-offline` at `$0.00` with zero cloud credentials)
  - `docker` (optional — to build and run the hardened non-root `poc/Dockerfile` locally)
  - `aws` / `gcloud` / `npx wrangler` (optional — only if you choose to deploy live ephemeral sandboxes)

### Core Libraries & What Each Does

| Library / Module | Required For | Role in This PoC |
| :--- | :--- | :--- |
| Python 3.11+ Standard Library (`json`, `subprocess`, `tempfile`, `tracemalloc`, `hashlib`, `site`, `stat`) | `$0.00` Replay & Security Audit | Serializes the 40-tool MCP catalog, projects read-only POSIX `mcpfs` wrappers on disk, scrubs subprocess credentials, enforces SHA-256 tamper tripwires, and runs dynamic memory-ceiling probes. |
| `pytest >= 8.3.0` | Unit & Integration Tests | Verifies catalog footprints, Stateless MCP `2026-07-28` envelopes, `agy-fast` coalescing & `8.8 KB` cap, real POSIX mount/invocation, all 6 security probes, and exact `CostTracker` reconciliation. |
| `httpx >= 0.27.0` | Optional `--mode live --smoke` | Runs free Anthropic `GET /v1/models` pre-flight check and optional `<$0.50` single-turn smoke verification. |
| `shared/poc_tools/cost_tracker.py` | Cost & Cloud Modeling | Meters per-arm token/cache-write spend (`cost_report.json`) and cross-cloud compute baselines (`arch_cost_comparison.json`). |

---

## 2. Basic Setup & What It Costs to Duplicate

| Track | Command / Scope | Exact Cost to Duplicate | Why |
| :--- | :--- | :--- | :--- |
| **Track 1 — Local Replay + Real POSIX & Security Probes (Default)** | `python poc/app/run_benchmark.py --mode replay` + `pytest` | **`$0.00`** | Executes the real 40-tool JSON catalog serializer, real local read-only POSIX `mcpfs` mount/invocation timings, all 6 security probes, and calibrated 4-arm × 12-task FinOps replay with zero API keys or cloud accounts. |
| **Track 2 — Offline Multi-Cloud Terraform Schema Check** | `poc-infra.ps1 -Action validate-offline` (`aws`, `gcp`, `cloudflare`) | **`$0.00`** | Runs `terraform fmt -check`, `terraform init -backend=false`, and `terraform validate` with zero cloud credentials. |
| **Track 3a — Optional Live Anthropic Smoke Receipt** | `python poc/app/run_benchmark.py --mode live --smoke --max-usd 0.50` | **`<$0.05` (hard-capped at `$0.50`)** | Runs a free `/v1/models` pre-flight check against `ANTHROPIC_FRONTIER_MODEL` (`claude-sonnet-4-6`) followed by one `max_tokens=64` live verification call saved to `poc/outputs/live_smoke_receipt.json`. |
| **Track 3b — Optional 4-Task Live Multi-Turn Mount Eval** | `python poc/app/run_benchmark.py --mode live --live-eval --max-usd 1.00` | **`~$0.78` (hard-capped at `$1.00`)** | Runs 16 live multi-turn Anthropic tool-use trajectories (`T05`, `T07`, `T08`, `T09`) comparing Batched MCP vs. a real mounted `/mcpfs` Bash tree across both `claude-haiku-4-5-20251001` and `claude-sonnet-4-6`, saved to `poc/outputs/live_multiturn_eval.json`. |
| **Track 4 — Optional Ephemeral Cloud Deploy & Immediate Destroy** | `poc-infra.ps1 -Provider <aws\|gcp\|cloudflare> -Action up` then `destroy` | **`<$0.25`** (AWS/GCP) or **`$5.00/mo`** (Cloudflare Workers Paid plan if enabling Containers) | Scale-to-zero SKUs (`min_instance_count = 0`, Zero-NAT Fargate, no 24/7 ECS Service) incur pennies during a 15-minute test and return to **`$0.00/mo`** after `destroy`. |

### Setup Commands (From Workspace Root)

```powershell
# 1. Create and activate virtual environment (optional if Python 3.12 + pytest already installed)
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r articles/freehand-mcpfs-vs-batched-mcp/poc/requirements.txt

# 2. (Optional, live smoke only) Copy env template and set ANTHROPIC_API_KEY
Copy-Item articles/freehand-mcpfs-vs-batched-mcp/poc/.env.example articles/freehand-mcpfs-vs-batched-mcp/poc/.env
```

---

## 3. Quickstart (`$0.00` Replay, Tests, Docker & Offline Terraform)

```powershell
# 1. Run full $0.00 benchmark (writes poc/outputs/*.json & assets/tables/arch_cost_comparison.json)
python articles/freehand-mcpfs-vs-batched-mcp/poc/app/run_benchmark.py --mode replay

# 2. Run unit & integration test suite (disable Windows pytest plugin autoload to avoid 14s-55s stall)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
python -m pytest -v articles/freehand-mcpfs-vs-batched-mcp/poc/app/tests/test_poc.py

# 3. Validate all 3 ephemeral cloud Terraform stacks offline ($0.00, zero credentials)
$env:CHECKPOINT_DISABLE = "1"
$env:TF_IN_AUTOMATION = "1"
foreach ($p in @("aws", "gcp", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article freehand-mcpfs-vs-batched-mcp -Provider $p -Action validate-offline
}

# 4. (Optional) Run hardened non-root Docker sandbox locally
docker build -t freehand-mcpfs-sandbox articles/freehand-mcpfs-vs-batched-mcp/poc
docker run --rm --read-only --tmpfs /tmp:rw,noexec,nosuid,size=128m `
  --cap-drop=ALL --security-opt=no-new-privileges:true --network=none `
  --memory=1g --cpus=1 freehand-mcpfs-sandbox --mode replay
```

### Optional Live API Runs (`<$0.50` Smoke / `<$1.00` 4-Task Multi-Turn Eval)

```powershell
$env:ANTHROPIC_API_KEY = "<your-key>"
# Override active model IDs if desired:
# $env:ANTHROPIC_FRONTIER_MODEL = "claude-sonnet-4-6"
# $env:ANTHROPIC_BUDGET_MODEL = "claude-haiku-4-5-20251001"
python articles/freehand-mcpfs-vs-batched-mcp/poc/app/run_benchmark.py --mode live --smoke --max-usd 0.50
python articles/freehand-mcpfs-vs-batched-mcp/poc/app/run_benchmark.py --mode live --live-eval --max-usd 1.00
```

---

## 4. Outputs Produced

- `poc/outputs/benchmark_results.json` — Full 4-arm × 12-task frontier & budget (`claude-haiku-4-5-20251001`) results, real 40-tool catalog footprint (`30,692` compact wire tokens), real local `posix_mcpfs_bridge` mount/crawl latency, and headline takeaways.
- `poc/outputs/security_audit.json` — Results of all 6 executable local security probes (`0/6` unsandboxed FreeHand, `1/6` read-only `mcpfs` alone, `6/6` hardened sandbox + out-of-band credential broker + policy gateway).
- `poc/outputs/cost_report.json` — `CostTracker` token/cost breakdown reconciled within `<$0.001` of `benchmark_results.json` (including explicit `1.25x` cache-write surcharge entries).
- `poc/outputs/live_multiturn_eval.json` — Verified 16-trajectory live multi-turn tool-use receipts (`T05`, `T07`, `T08`, `T09` × Haiku 4.5 & Sonnet 4.6 × Batched MCP vs. `/mcpfs` Bash) including real turns, `ls`/`--help` counts, cache read tokens, and actual API spend (`$0.779161`).
- `assets/tables/arch_cost_comparison.json` — Combined LLM + ephemeral sandbox monthly economics across `100`, `1,000`, `10,000`, and `100,000` runs/month for Local Docker/WSL2, GCP Cloud Run v2, Cloudflare Containers (`destroy()` vs. `300s sleepAfter` trap), and AWS ECS Fargate (Zero-NAT Ephemeral vs. Always-Warm + NAT Gateway trap).

---

## 5. Teardown (Cloud Resources -> `$0.00`)

All Terraform stacks use **local gitignored `.tfstate`** and mandatory ephemeral tags (`project = "medium-poc"`, `article = "freehand-mcpfs-vs-batched-mcp"`, `ephemeral = "true"`). If you ran any live `-Action up`, tear down immediately back to `$0.00`:

```powershell
$env:CHECKPOINT_DISABLE = "1"
$env:TF_IN_AUTOMATION = "1"

# AWS (ECR uses force_delete = true; zero NAT Gateways created)
.\shared\infra_templates\poc-infra.ps1 -Article freehand-mcpfs-vs-batched-mcp -Provider aws -Action destroy

# GCP (Cloud Run v2 sets deletion_protection = false for clean destroy)
.\shared\infra_templates\poc-infra.ps1 -Article freehand-mcpfs-vs-batched-mcp -Provider gcp -Action destroy

# Cloudflare (empty R2 bucket objects first since cloudflare_r2_bucket omits force_destroy)
.\shared\infra_templates\poc-infra.ps1 -Article freehand-mcpfs-vs-batched-mcp -Provider cloudflare -Action destroy
```

### Zero-Orphan Post-Destroy Verification

```powershell
# AWS: must return empty ResourceTagMappingList
aws resourcegroupstaggingapi get-resources --tag-filters Key=Article,Values=freehand-mcpfs-vs-batched-mcp

# GCP: must return zero resources
gcloud asset search-all-resources --query="labels.article:freehand-mcpfs-vs-batched-mcp"

# Cloudflare: confirm Worker script removed
npx wrangler deployments list
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/cloudflare/main.tf`](./infra/cloudflare/main.tf) · [`infra/gcp/main.tf`](./infra/gcp/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.40` (hard `--budget-cap-usd 1.00`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug freehand-mcpfs-vs-batched-mcp
python articles/freehand-mcpfs-vs-batched-mcp/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "cloudflare", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article freehand-mcpfs-vs-batched-mcp -Provider $p -Action up
}
python articles/freehand-mcpfs-vs-batched-mcp/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 1.00

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "cloudflare", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article freehand-mcpfs-vs-batched-mcp -Provider $p -Action destroy -AutoApprove
}
```
