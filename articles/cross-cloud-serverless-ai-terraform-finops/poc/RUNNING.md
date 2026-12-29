# Running the PoC: Your Serverless AI Terraform Stack Has 3 Silent FinOps Cliffs

> **Duplication Cost**: **`$0.00`** for the complete local FinOps simulation, OPA v1.0 Rego v1 policy audit, `pytest` verification suite, and offline four-cloud `terraform validate` (zero cloud credentials, zero live cloud spend, zero IDE lock-in).
> **Optional Live Ephemeral Cloud Track**: `<$5.00` total only if you choose to `terraform apply` and immediately run `-Action destroy` within the same hour (all stacks use scale-to-zero SKUs, local gitignored `.tfstate`, and mandatory `ephemeral = "true"` tags).

## Prerequisites & Compatible Environments

- **Any IDE or terminal**: VS Code, Cursor, PyCharm, Neovim, or plain PowerShell / bash (zero IDE lock-in).
- **Required for `$0.00` local replay**:
  - Python `3.11+` (`pip install -r poc/requirements.txt`)
  - Terraform CLI `>= 1.6` (for offline `terraform init -backend=false` & `terraform validate`)
- **Optional**:
  - `opa` v1.0+ / `conftest` (if installed on `PATH`, `opa_gate_runner.py` invokes native `opa eval --v1-compatible` automatically; otherwise its deterministic Python parity evaluator enforces the identical 10 Rego v1 controls at `$0.00`).

## Core Libraries & What Each Does

| File / Library | Role in the PoC |
| :--- | :--- |
| `poc/app/finops_cliff_simulator.py` | Deterministic 4-cloud FinOps simulator modeling Cliffs 1–3 (`Azure`, `AWS`, `Cloudflare`, `GCP Cloud Run`), instrumented with `shared/poc_tools/cost_tracker.py`. |
| `poc/app/opa_gate_runner.py` | Offline OPA v1.0 Rego v1 syntax verifier + Terraform plan JSON evaluator (`10` IAM/FinOps controls across `always_on_baseline` vs. `zero_secret_hardened`). |
| `poc/policies/finops_zero_secret.rego` | Production OPA v1.0 Rego v1 policy suite (`import rego.v1`, `deny contains msg if`). |
| `poc/infra/{azure,aws,cloudflare,gcp}/` | Four offline-validated, zero-secret Terraform stacks (`main.tf` + `terraform.tfvars.example`, plus `cloudflare/wrangler.jsonc`). |
| `pytest` | Verifies crossover math, R2 2027 / Containers `>1 TB` cliffs, Azure DCR `>50%` surcharge, OPA 10/10 gate parity, and offline `terraform validate`. |

## Quickstart (`$0.00` Local Replay — Under 2 Minutes)

Run from inside `poc/` (or adjust paths from repo root):

```powershell
# 1. Install minimal Python dependencies
python -m pip install -r requirements.txt

# 2. Run the 4-cloud FinOps Cliff Simulator (writes outputs/cliff1..3 + cost_report.json)
python app/finops_cliff_simulator.py

# 3. Run the 10-control OPA v1.0 Rego v1 Policy Audit (writes outputs/opa_policy_audit.json)
python app/opa_gate_runner.py

# 3b. Optional: trigger CI exit code 2 against the intentionally insecure baseline plan
python app/opa_gate_runner.py --plan data/plan_insecure_baseline.json --fail-on-deny

# 4. Run offline Terraform schema validation across all 4 clouds (no cloud login needed)
$env:CHECKPOINT_DISABLE = "1"
$env:TF_IN_AUTOMATION = "1"
foreach ($cloud in @("azure", "aws", "cloudflare", "gcp")) {
  terraform "-chdir=infra/$cloud" init -backend=false
  terraform "-chdir=infra/$cloud" fmt -check
  terraform "-chdir=infra/$cloud" validate
}

# 5. Execute the full deterministic test suite (Windows fast flag avoids slow global plugins)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
pytest -v tests/test_finops_and_policies.py
```

## Optional Live Cloud Apply & Guaranteed `$0.00` Teardown

Never commit real `terraform.tfvars` or `.env` files. Copy `terraform.tfvars.example` -> `terraform.tfvars`, authenticate via zero-secret CLI login (`az login`, `aws sso login`, `gcloud auth application-default login`, or `$env:CLOUDFLARE_API_TOKEN`), and destroy immediately after testing:

```powershell
# From studio/companion repo root using unified teardown script (requires Stage 0 -UseRunnerRole):
.\shared\infra_templates\poc-infra.ps1 -Article cross-cloud-serverless-ai-terraform-finops -Provider azure -Action destroy -UseRunnerRole
.\shared\infra_templates\poc-infra.ps1 -Article cross-cloud-serverless-ai-terraform-finops -Provider aws -Action destroy -UseRunnerRole
.\shared\infra_templates\poc-infra.ps1 -Article cross-cloud-serverless-ai-terraform-finops -Provider cloudflare -Action destroy -UseRunnerRole
.\shared\infra_templates\poc-infra.ps1 -Article cross-cloud-serverless-ai-terraform-finops -Provider gcp -Action destroy -UseRunnerRole
```

Verify zero lingering cloud resources by checking tags (`ephemeral = "true"`, `article = "cross-cloud-serverless-ai-terraform-finops"`).

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/azure/main.tf`](./infra/azure/main.tf) · [`infra/cloudflare/main.tf`](./infra/cloudflare/main.tf) · [`infra/gcp/main.tf`](./infra/gcp/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.85` (hard `--budget-cap-usd 2.00`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug cross-cloud-serverless-ai-terraform-finops
python articles/cross-cloud-serverless-ai-terraform-finops/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires Stage 0 runner role + explicit approval; destroy right after)
foreach ($p in @("aws", "azure", "cloudflare", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article cross-cloud-serverless-ai-terraform-finops -Provider $p -Action up -UseRunnerRole
}
python articles/cross-cloud-serverless-ai-terraform-finops/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 2.00

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "azure", "cloudflare", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article cross-cloud-serverless-ai-terraform-finops -Provider $p -Action destroy -UseRunnerRole -AutoApprove
}
```
