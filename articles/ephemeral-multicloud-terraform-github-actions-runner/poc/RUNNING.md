# Running the PoC: Local to GitHub Actions: Zero-Secret 4-Cloud Terraform PoC Runner

## Prerequisites & Compatible Environments

- **IDEs / Environments**: Any terminal or editor (VS Code, Cursor, Antigravity, JetBrains, Neovim, GitHub Codespaces) on Windows, macOS, or Linux — zero IDE lock-in.
- **Required for `$0.00` Local Verification**:
  - **Python `3.11+`** (pure standard library for `offline_infra_gate.py`, `run_cloud_poc.py`, and `run_demo_simulation.py`; `pytest >= 8.0` for unit/integration tests).
  - **Terraform CLI `>= 1.6.0`** locally (`>= 1.11.0` in GitHub Actions for GA S3 native state locking `use_lockfile = true`).
- **Optional (Only If You Opt Into Live Cloud Smoke Runs)**:
  - Cloud CLIs: `aws`, `az`, `gcloud`, `gh` (zero static AWS/Azure/GCP keys required when using GitHub Actions OIDC; scoped `CLOUDFLARE_API_TOKEN` for Cloudflare).

## Core Modules & What Each Does

| File | Responsibility |
| :--- | :--- |
| `poc/app/offline_infra_gate.py` | Parallel `$0.00` offline validator across AWS, Azure, GCP, and Cloudflare (`terraform fmt -check`, `init -backend=false`, `validate -json`, 6-key lowercase FinOps tags, ECR `force_delete`, S3 public-access block, IMDSv2, NAT Gateway ban), GitHub workflow security auditor, July 2026 immutable OIDC subject claim verifier, and pre-upload secret scanner. |
| `poc/app/run_cloud_poc.py` | Standalone CI lifecycle orchestrator handling dynamic `override.tf` injection (`use_lockfile = true`, `$0` DynamoDB), pre-apply `APPLY` + `TF_STATE_BUCKET` fail-closed guards, `DENIED_EXTRA_TF_VARS` blocking, `<REDACTED_SENSITIVE>` output redaction, `finally:` destroy with retry, 3-cloud zero-orphan audits, and Azure runner vantage disclosure. |
| `poc/app/run_demo_simulation.py` | End-to-end `$0.00` verification harness executing all 4 stacks, 7 deterministic lifecycle/crash-recovery/negative-control scenarios, and unit-economics projections (`poc/outputs/*.json`). |
| `poc/workflows/cloud-poc-runner.yml` | Reference SHA-pinned GitHub Actions workflow with pre-OIDC `discover` gate, `terraform_wrapper: false`, `cancel-in-progress: false`, and 3-lane credential isolation (OIDC clouds vs. Cloudflare token vs. zero-IAM LLM matrix). |
| `poc/infra/{aws,azure,gcp,cloudflare}/main.tf` | Four scale-to-zero ephemeral smoke stacks using local gitignored `.tfstate` and uniform 6-key lowercase FinOps attribution tags. |

## Duplication Cost Breakdown

- **Local Replay, Offline 4-Cloud Validation, OIDC Audit & Pytest Suite**: **`$0.00`** (zero cloud accounts, zero API keys, zero standing infrastructure).
- **Optional Live 4-Cloud Ephemeral Smoke Run (GitHub Actions)**: **`~$0.15`–`$0.50` total** (covered under GitHub Actions' `2,000` free Linux minutes/month; AWS S3 native `.tflock` storage `~$0.0003/run`, `$0.00` DynamoDB; all smoke resources destroyed automatically in `finally:`).

## Quickstart (`$0.00`, Under 60 Seconds)

Run from the `poc/` directory (set Windows/CI speed flags so Terraform skips outbound checkpoint pings and `pytest` skips global plugin autoload):

```bash
export CHECKPOINT_DISABLE=1
export TF_IN_AUTOMATION=1
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1

# 1. Run full $0.00 deterministic verification & emit poc/outputs/*.json receipts
python app/run_demo_simulation.py

# 2. Run the 4-cloud offline gate + negative-control NAT Gateway trap perturbation (exits 2)
python app/offline_infra_gate.py --inject-nat-trap

# 3. Run the full 13-test Heilmeier pytest suite
pytest -v tests/test_runner_and_gates.py
```

On Windows PowerShell:

```powershell
$env:CHECKPOINT_DISABLE='1'; $env:TF_IN_AUTOMATION='1'; $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
python app/run_demo_simulation.py
python app/offline_infra_gate.py --inject-nat-trap
pytest -v tests/test_runner_and_gates.py
```

## Optional Live Cloud Run & Guaranteed `$0.00` Teardown

Never commit `terraform.tfvars`, `*.tfstate`, or `override.tf`. If you deploy any of the 4 starter stacks live:

```powershell
# Local teardown (example for AWS; repeat for azure, gcp, cloudflare)
terraform -chdir="infra/aws" destroy -input=false

# GitHub Actions emergency teardown sweep (re-attaches remote S3 state & verifies 0 orphans)
gh workflow run cloud-poc-runner.yml `
  -f slug=ephemeral-multicloud-terraform-github-actions-runner `
  -f provider=all `
  -f action=destroy-only
```

Verify zero lingering resources across all 3 tag/inventory-capable clouds:
- **AWS**: `aws resourcegroupstaggingapi get-resources --tag-filters Key=article,Values=ephemeral-multicloud-terraform-github-actions-runner`
- **Azure**: `az group list --tag article=ephemeral-multicloud-terraform-github-actions-runner -o table`
- **GCP**: `gcloud asset search-all-resources --query='labels.article:ephemeral-multicloud-terraform-github-actions-runner'`
