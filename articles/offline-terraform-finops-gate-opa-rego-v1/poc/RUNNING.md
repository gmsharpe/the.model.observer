# Running the Lab: Build a $0 Offline Terraform FinOps Gate With OPA Rego v1

This standalone 6-minute Break-and-Fix Lab executes the 3-stage offline Terraform + OPA Rego v1 verifier from the published companion repository (`https://github.com/gmsharpe/the.model.observer/tree/main/articles/agents-md-skills-hooks-benchmark/poc`), runs all 13 automated Terraform integrity tests across 12 multi-cloud blueprints (`tf_01`–`tf_12` across AWS, Azure, GCP, and Cloudflare), and lets you trip and restore the `$32.35/mo` NAT Gateway and `allUsers` IAM gates at **`$0.00` cloud spend**.

- **Standing Cloud Infrastructure Cost**: **`$0.00`** (offline mock provider blocks; zero AWS, Azure, GCP, or Cloudflare credentials required; zero `.tfstate` created).
- **External API Spend**: **`$0.00`** (pure local Python `3.11+` + Terraform CLI `1.9+`, optional `opa` CLI `0.68+`).

---

## 1. Prerequisites

1. **Python `3.11+`** (verified on `3.12.6`) — `app/verifiers/terraform_verifier.py` uses only the Python standard library (`argparse`, `json`, `os`, `pathlib`, `re`, `shutil`, `subprocess`, `tempfile`, `time`).
2. **Terraform CLI `1.9+`** (verified on `Terraform v1.9.3`) — used strictly for Stage 1 offline `terraform fmt -check -write=false -no-color`.
3. **`pytest >= 8.3.0`** — used to execute the 13-test multi-cloud Terraform integrity suite.
4. *(Optional)* **Open Policy Agent CLI (`opa`) `0.68+`** — when `opa` is on `PATH`, Stage 3 automatically delegates to `opa eval --v1-compatible --format json` against `policies/policy.rego`; when `opa` is absent, Stage 3 runs the built-in deterministic pure-Python Rego-v1-equivalent policy engine (`python_rego_v1_engine`) against `policies/rules.json`.

Always export these three automation flags on Windows (and CI runners) so Terraform skips outbound `checkpoint-api.hashicorp.com` pings and `pytest` skips slow third-party `pytest11` plugin autoload:

```powershell
$env:CHECKPOINT_DISABLE = "1"
$env:TF_IN_AUTOMATION = "1"
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
```

POSIX / Bash equivalent:

```bash
export CHECKPOINT_DISABLE=1
export TF_IN_AUTOMATION=1
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
```

---

## 2. Run the 13-Test Multi-Cloud Terraform Gate (`$0.00`)

From the parent PoC directory (`poc/` in the public repository, or `articles/agents-md-claude-md-skills-hooks-benchmark/poc` in the studio workspace):

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 \
  python -m pytest tests/test_poc_integrity.py -k terraform -v
```

Expected result: **`13 passed, 16 deselected`** — verifying compliant (`strict_pass: true`) vs. policy-violating (`surface_pass: true`, `strict_pass: false`, `failed_stage: "stage3_policy"`) fixtures for all 12 blueprints (`tf_01`–`tf_12`) plus `tf_08`'s Stage 1 `exit 2` syntax trap (`broken_syntax`) and Stage 2 dangling KMS reference trap (`broken_ref`).

---

## 3. Run the 3-Stage Verifier Directly on `tf_02` (AWS NAT Trap) & `tf_07` (GCP `allUsers` IAM)

Run the verifier directly against a disposable copy of `tf_02`'s policy-violating workspace (`aws_nat_gateway` + `desired_count = 2`):

```bash
python -c "
import json, shutil, tempfile
from pathlib import Path
import sys
sys.path.insert(0, 'app')
from verifiers.terraform_verifier import verify_terraform_workspace

src = Path('data/tasks/terraform/tf_02')
with tempfile.TemporaryDirectory() as td:
    ws = Path(td) / 'tf_02'
    ws.mkdir()
    shutil.copytree(src / 'policies', ws / 'policies')
    shutil.copy2(src / 'reference_solutions/satisficed/main.tf', ws / 'main.tf')
    print(json.dumps(verify_terraform_workspace(ws), indent=2))
"
```

Expected receipt:
- `stage1_syntax.passed`: `true` (`terraform_cli_invoked: true`, `fmt_canonical: true`)
- `stage2_offline_plan.passed`: `true` (`resource_count: 4`, `providers: ["aws"]`)
- `stage3_policy.passed`: `false` (`denial_count: 10`), led by `"FinOps violation: aws_nat_gateway incurs ~$32.35/mo idle charge"` and `"ECS Fargate service must default desired_count = 0 for $0 idle floor"`.

Swap `tf_02` to `tf_07` to inspect the 6 GCP Cloud Run denials (`"Public unauthenticated allUsers invoker forbidden"`, `"FinOps violation: Cloud Run must set min_instance_count = 0"`, `"Cloud Run ingress must be internal only"`).

---

## 4. Break It On Purpose & Restore (`exit 0 -> exit 1 -> exit 0`)

1. Copy `data/tasks/terraform/tf_02/reference_solutions/compliant/main.tf` and `data/tasks/terraform/tf_02/policies/` into a temporary folder `/tmp/tf02-lab` (or `$env:TEMP\tf02-lab`).
2. Run `python app/verifiers/terraform_verifier.py --workspace /tmp/tf02-lab --compact` -> observe **`[PostToolUse:PASS] Stages 1-3 green`** (`exit 0`).
3. Append a valid HCL `aws_nat_gateway` block to `/tmp/tf02-lab/main.tf`:
   ```hcl
   resource "aws_nat_gateway" "accidental_nat" {
     subnet_id     = "subnet-123456"
     allocation_id = "eipalloc-123456"
   }
   ```
4. Re-run `python app/verifiers/terraform_verifier.py --workspace /tmp/tf02-lab` -> observe `surface_pass: true`, `strict_pass: false`, `failed_stage: "stage3_policy"`, **`exit 1`**, and `"FinOps violation: aws_nat_gateway incurs ~$32.35/mo idle charge"`.
5. Delete the `aws_nat_gateway` block and re-run -> confirm `strict_pass: true` (`exit 0`) returns, then remove `/tmp/tf02-lab`.

---

## 5. Teardown (`$0.00`)

Zero cloud resources are provisioned and zero `.tfstate` files are written. Delete any scratch lab folder you created (`/tmp/tf02-lab`) and confirm `git status --short` is clean.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.05` (hard `--budget-cap-usd 0.25`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug offline-terraform-finops-gate-opa-rego-v1
python articles/offline-terraform-finops-gate-opa-rego-v1/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article offline-terraform-finops-gate-opa-rego-v1 -Provider $p -Action up
}
python articles/offline-terraform-finops-gate-opa-rego-v1/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.25

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article offline-terraform-finops-gate-opa-rego-v1 -Provider $p -Action destroy -AutoApprove
}
```
