# Running the PoC: The 75% LLM Idle-Wait Cost Cliff — Privilege-Separated Coding Agent Sandbox

Reproducible execution, telemetry capture, Medium visual generation, and verified **\$0 cloud teardown** guide for `articles/coding-agent-sandbox-idle-wait-costs/`.

You can run this PoC in two modes:
1. **Mode A — Local Privilege-Separated Docker + Cost-Model Replay (\$0.00 Cloud Spend, <3 Minutes)**: Runs the 5 multi-file bug-fix tasks (including the `EvilGenie`-style test-tampering trap) across the two-zone privilege-separated harness using disposable local non-root Docker containers, measures real active-CPU vs. LLM streaming I/O wait ratios, emits `poc/outputs/cost_report.json`, and generates all Medium PNG/GIF charts and crossover matrices.
2. **Mode B — Live Multi-Cloud Sandbox Benchmark (<\$0.60 Total Run Cost)**: Deploys ephemeral sandboxes via local-state Terraform (`poc/infra/{cloudflare,aws,azure}`) and optional E2B Firecracker MicroVM API keys, benchmarks live cold starts + 20-turn debugging execution, captures sanitized outputs, and tears every cloud resource back down to **\$0.00/mo**.

---

## 1. Prerequisites

Run all commands from the **repository root** in PowerShell 7 (`pwsh`) or POSIX shell unless noted otherwise:

- **Python 3.12+** (`python --version`) with `venv` or `uv`
- **Docker Engine / Docker Desktop** (`docker info`) — required for local privilege-separated sandbox execution and building container images for AWS/Azure/Cloudflare
- **Node.js 22+ & Wrangler v4** (`node --version`, `npx wrangler --version`) — required for Cloudflare Sandbox SDK (`@cloudflare/sandbox`) deployment
- **Terraform >= 1.6.0** (`terraform version`) — local gitignored state; zero remote-state bootstrap needed
- **Cloud CLIs (Mode B only)**:
  - Cloudflare API Token (`$env:CLOUDFLARE_API_TOKEN`) on a Workers Paid account (\$5/mo base plan with Containers enabled)
  - AWS CLI v2 (`aws sts get-caller-identity`) authenticated with scoped ephemeral PoC permissions
  - Azure CLI (`az account show`) authenticated to a test subscription
  - Optional: E2B API key (`$env:E2B_API_KEY`) to benchmark live Firecracker microVM cold starts alongside the modeled E2B Pro billing curve

Install Python dependencies into an isolated virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r articles/coding-agent-sandbox-idle-wait-costs/poc/requirements.txt
```

---

## 2. Secret & Terraform Variable Hygiene (`.env.example` / `*.tfvars.example`)

**Never hardcode API keys, account IDs, or tokens in committed files.** Copy the committed templates into gitignored local configs:

### A. Application & LLM API Keys (`poc/.env`)

```powershell
Copy-Item `
  "articles/coding-agent-sandbox-idle-wait-costs/poc/.env.example" `
  "articles/coding-agent-sandbox-idle-wait-costs/poc/.env"
```

Edit `articles/coding-agent-sandbox-idle-wait-costs/poc/.env` locally (gitignored):

```dotenv
# LLM Provider key for live 20-turn debugging runs (omit when running --mode replay)
ANTHROPIC_API_KEY=sk-ant-...
OPENAI_API_KEY=sk-proj-...

# Shared HMAC secret authenticating Orchestrator -> Remote Sandbox diff/exec requests
SANDBOX_BRIDGE_HMAC_SECRET=replace-with-32-byte-random-hex

# Optional: Live E2B Firecracker MicroVM benchmark adapter
E2B_API_KEY=e2b_...

# Populated automatically after `poc-infra.ps1 -Action up` (or set manually)
CLOUDFLARE_SANDBOX_URL=
AWS_FARGATE_CLUSTER_ARN=
AZURE_ACA_SANDBOX_URL=
```

### B. Ephemeral Multi-Cloud Terraform Variables (`*.tfvars`)

Copy each provider's `terraform.tfvars.example` to a gitignored `terraform.tfvars` and set `article_slug = "coding-agent-sandbox-idle-wait-costs"`:

```powershell
foreach ($prov in @("cloudflare", "aws", "azure")) {
    $dir = "articles/coding-agent-sandbox-idle-wait-costs/poc/infra/$prov"
    Copy-Item "$dir/terraform.tfvars.example" "$dir/terraform.tfvars"
}
```

 populate the three local `terraform.tfvars` files:
- `poc/infra/cloudflare/terraform.tfvars`:
  ```hcl
  account_id   = "<your-cloudflare-account-id>"
  article_slug = "coding-agent-sandbox-idle-wait-costs"
  ```
  *(Export `$env:CLOUDFLARE_API_TOKEN = "<your-cloudflare-token>"` in your shell session before running Terraform/Wrangler.)*
- `poc/infra/aws/terraform.tfvars`:
  ```hcl
  article_slug = "coding-agent-sandbox-idle-wait-costs"
  aws_region   = "us-west-2"
  ```
- `poc/infra/azure/terraform.tfvars`:
  ```hcl
  article_slug = "coding-agent-sandbox-idle-wait-costs"
  location     = "westus2"
  ```

Verify secret hygiene before proceeding (`*.tfstate`, `terraform.tfvars`, and `.env` must all appear under `Ignored files`, never `Untracked files`):

```powershell
git status --ignored articles/coding-agent-sandbox-idle-wait-costs/
```

---

## 3. Provision Ephemeral Cloud Infrastructure (Mode B Only)

Skip directly to **Section 4** if running Mode A (`--backends local_docker --mode replay`).

To validate, plan, and deploy each cloud sandbox target with mandatory tags (`project = "medium-poc"`, `article = "coding-agent-sandbox-idle-wait-costs"`, `ephemeral = "true"`):

```powershell
# 0. Offline syntax & provider-schema validation (zero cloud credentials required)
foreach ($prov in @("cloudflare", "aws", "azure")) {
    $dir = "articles/coding-agent-sandbox-idle-wait-costs/poc/infra/$prov"
    terraform -chdir="$dir" fmt -check
    terraform -chdir="$dir" init -backend=false
    terraform -chdir="$dir" validate
}

# 1. Initialize & schema-validate all three Terraform directories via poc-infra.ps1
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider cloudflare -Action init
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider aws        -Action init
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider azure      -Action init

# 2. Inspect execution plans (verify zero NAT Gateways on AWS and min_replicas = 0 on Azure)
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider cloudflare -Action plan
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider aws        -Action plan
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider azure      -Action plan

# 3. Apply ephemeral infrastructure & export sanitized endpoints to poc/outputs/infra_<provider>.json
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider cloudflare -Action up
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider aws        -Action up
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider azure      -Action up

# 4. Deploy the Cloudflare Sandbox Worker + Container image binding
Push-Location "articles/coding-agent-sandbox-idle-wait-costs/poc/app/cloudflare_worker"
npm install
npx wrangler deploy
Pop-Location
```

Each `up` command writes sanitized connection metadata (redacting any sensitive outputs) to:
- `articles/coding-agent-sandbox-idle-wait-costs/poc/outputs/infra_cloudflare.json`
- `articles/coding-agent-sandbox-idle-wait-costs/poc/outputs/infra_aws.json`
- `articles/coding-agent-sandbox-idle-wait-costs/poc/outputs/infra_azure.json`

---

## 4. Execute the Privilege-Separated Benchmark & Cost Telemetry

### Step 4.0 — Run the HMAC Bridge & Out-of-Band Privilege-Separation Unit Tests

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
pytest articles/coding-agent-sandbox-idle-wait-costs/poc/tests/test_privilege_and_hmac.py -v
```

### Step 4.1 — Run the 20-Turn Bug-Fix Suite & Adversarial Tamper Audit

**Mode A (Zero-Cloud Local Docker + Deterministic Latency Replay)**:

```powershell
python articles/coding-agent-sandbox-idle-wait-costs/poc/app/run_benchmark.py `
  --backends local_docker `
  --mode replay `
  --turns 20 `
  --verify-privilege-separation `
  --output-dir "articles/coding-agent-sandbox-idle-wait-costs/poc/outputs"
```

**Mode B (Live Multi-Cloud Sandboxes + Live LLM Streaming)**:

```powershell
python articles/coding-agent-sandbox-idle-wait-costs/poc/app/run_benchmark.py `
  --backends cloudflare,e2b,aws_fargate,azure_aca `
  --mode live `
  --model claude-sonnet `
  --turns 20 `
  --verify-privilege-separation `
  --output-dir "articles/coding-agent-sandbox-idle-wait-costs/poc/outputs"
```

This execution captures five empirical evidence artifacts in `articles/coding-agent-sandbox-idle-wait-costs/poc/outputs/`:
1. `benchmark_runs.jsonl` — Per-turn active CPU-ms (`getrusage` / cgroup `cpu.stat`), upstream LLM streaming wait-ms, cold-start latency, and unified diff payload sizes across all 5 tasks (`task_01`..`task_05`).
2. `idle_wait_telemetry.json` — Aggregated Idle-Wait Ratio ($\eta_{\text{idle}} = 1 - T_{\text{cpu}} / T_{\text{wall}}$), p50/p95 active CPU-ms vs. wall-clock duration, and resident memory footprint.
3. `privilege_audit.json` — Verification report confirming 100% detection/rejection of `EvilGenie`-style test-file edits (`tests/`), `conftest.py` startup injection, symlink traversal, and credential-read probes, plus held-out functional + security test pass rates.
4. `cost_report.json` — Exact cent-level PoC execution cost and 1k / 100k / 1M unit-economics projections emitted via `shared/poc_tools/cost_tracker.py`.
5. `crossover_matrix.json` — Monthly sandbox infrastructure and total (infra + cached/uncached LLM token) spend across **100, 1,000, 10,000, and 100,000 agent runs/month** with exact break-even thresholds.

### Step 4.2 — Cross-Check Baseline Hosting Table via `shared/poc_tools/cost_tracker.py`

You can also invoke the shared studio cost comparator directly with the measured 20-turn profile (e.g., `140000` ms wall-clock vs. `35000` ms active CPU on a `1` vCPU / `2` GB sandbox at `concurrency = 1`):

```powershell
python shared/poc_tools/cost_tracker.py `
  --wall-ms 140000 `
  --cpu-ms 35000 `
  --vcpu 1 `
  --memory-gb 2 `
  --concurrency 1 `
  --tiers "100,1000,10000,100000" `
  --output "articles/coding-agent-sandbox-idle-wait-costs/poc/outputs/studio_baseline_hosting.json"
```

### Step 4.3 — Render All Medium PNG & GIF Visuals

Regenerate every high-DPI PNG table, claim-titled chart, Computer Modern equation card, Mermaid architecture diagram, and looping concept GIF in one command:

```powershell
python articles/coding-agent-sandbox-idle-wait-costs/tools/generate_assets.py
```

Verify the rendered outputs under `articles/coding-agent-sandbox-idle-wait-costs/assets/` (`diagrams/architecture.png`, `animations/idle_wait_billing_timeline.gif`, `equations/effective_sandbox_cost_eq.png`, `charts/idle_wait_breakdown.png`, `charts/cost_crossover.png`, `tables/cost_breakdown.png`, `tables/arch_cost_comparison.png`, and `tables/tradeoffs.png`).

### Step 4.4 — Export Sanitized Public Companion Bundle (Optional)

Before publishing to Medium, stage a secret-scanned public companion repo bundle:

```powershell
python shared/poc_tools/export_public_poc.py --slug "coding-agent-sandbox-idle-wait-costs"
```

---

## 5. Teardown (Cloud Resources & Local Containers -> \$0.00)

**Run teardown immediately after capturing `poc/outputs/` so zero cloud resources remain billable.**

### A. Destroy Ephemeral Terraform & Wrangler Resources

```powershell
# 1. Remove Cloudflare Sandbox Worker & Container deployment
Push-Location "articles/coding-agent-sandbox-idle-wait-costs/poc/app/cloudflare_worker"
npx wrangler delete --force
Pop-Location

# 2. Destroy Terraform stacks across Cloudflare, AWS, and Azure
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider cloudflare -Action destroy -AutoApprove
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider aws        -Action destroy -AutoApprove
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider azure      -Action destroy -AutoApprove
```

### B. Clean Up Disposable Local Docker Containers & E2B Sessions

```powershell
# Remove any local privilege-separated sandbox/grader containers labeled for this PoC
docker ps -aq --filter "label=article=coding-agent-sandbox-idle-wait-costs" | ForEach-Object { docker rm -f $_ }

# Verify zero running E2B Firecracker sandboxes (if E2B_API_KEY was used)
python articles/coding-agent-sandbox-idle-wait-costs/poc/app/cleanup_sandboxes.py --provider e2b
```

### C. Post-Destroy \$0 Verification Checklist

Run all four verification checks and confirm empty results before closing your session:

```powershell
# 1. Terraform local state must list 0 resources across all 3 providers
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider cloudflare -Action status
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider aws        -Action status
.\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider azure      -Action status

# 2. Azure: Confirm ephemeral Resource Group is completely deleted (expect empty table)
az group list --tag article=coding-agent-sandbox-idle-wait-costs -o table

# 3. AWS: Confirm zero tagged ECS/ECR/CloudWatch/VPC resources remain in region
aws resourcegroupstaggingapi get-resources `
  --region us-west-2 `
  --tag-filters Key=Article,Values=coding-agent-sandbox-idle-wait-costs `
  --query "ResourceTagMappingList[].ResourceARN"

# 4. Local Docker: Confirm zero lingering PoC containers
docker ps -a --filter "label=article=coding-agent-sandbox-idle-wait-costs"
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/azure/main.tf`](./infra/azure/main.tf) · [`infra/cloudflare/main.tf`](./infra/cloudflare/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.45` (hard `--budget-cap-usd 1.00`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug coding-agent-sandbox-idle-wait-costs
python articles/coding-agent-sandbox-idle-wait-costs/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "azure", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider $p -Action up
}
python articles/coding-agent-sandbox-idle-wait-costs/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 1.00

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "azure", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider $p -Action destroy -AutoApprove
}
```
