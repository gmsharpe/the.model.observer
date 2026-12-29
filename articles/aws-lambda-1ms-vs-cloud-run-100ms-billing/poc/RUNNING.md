# Running the PoC: AWS Lambda ARM64 (1 ms) vs. Azure Functions Flex (1 ms) vs. Google Cloud Run (100 ms) vs. Azure Container Apps (1 s)

Every calculation, 4-runtime cost matrix, `pytest` assertion, and offline Terraform schema validation replays locally for **`$0.00`** with zero cloud credentials required.

## Prerequisites
- Python `3.11+` (verified `3.12.6`)
- `pytest` (verified `8.3.3`) and `matplotlib` (for regenerating visual PNGs)
- Optional: `terraform >= 1.6.0` (verified `1.9.3`) for offline IaC schema validation (`CHECKPOINT_DISABLE=1`, `TF_IN_AUTOMATION=1`)

## Quickstart (`$0.00` Offline Replay)

1. **Generate the 4-Runtime Serverless Granularity Receipt (`poc/outputs/four_runtime_granularity_receipt.json`)**:
   ```powershell
   python articles/aws-lambda-1ms-vs-cloud-run-100ms-billing/poc/app/azure_serverless_granularity_bench.py
   ```
   Computes exact gross and free-grant-adjusted monthly costs across `100K / 1M / 10M / 100M` calls/mo and `5 ms / 15 ms / 50 ms / 120 ms` execution latencies for:
   - AWS Lambda ARM64 (`1 GB`, `1 ms` step)
   - Azure Functions Flex Consumption `FC1` (`512 MB` lean & `2048 MB` default, `1 ms` step, `100K GB-s` + `250K req` free grant)
   - Google Cloud Run Request-Based (`1 vCPU / 1 GiB`, `100 ms` floor, `c=1` and `c=10`)
   - Azure Container Apps Consumption (`0.5 vCPU / 1 GiB`, `1 s` floor, `minReplicas=1` with non-discounted `$0.000003/GiB-s` idle RAM vs. `minReplicas=0`)
   - Always-on Azure App Service `B1` baseline (`$13.14/mo` Linux – `$54.75/mo` Windows)

2. **Run the Deterministic `pytest` Verification Suite**:
   ```powershell
   $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
   python -m pytest articles/aws-lambda-1ms-vs-cloud-run-100ms-billing/poc/app/test_azure_serverless_granularity.py -v
   ```
   Verifies `6/6` tests covering `50 ms -> 5 ms` (`90.0%` vs `0.0%`), `120 ms -> 5 ms` (`95.8%` vs `50.0%` vs `0.0%`), ACA `minReplicas=1` `$11.83/mo` idle floor (`66.7%` non-discounted RAM), and FC1 free-grant vs. App Service B1 economics.

3. **Offline Terraform Validation (`poc/infra/azure/`)**:
   ```powershell
   $env:CHECKPOINT_DISABLE="1"
   $env:TF_IN_AUTOMATION="1"
   terraform -chdir=articles/aws-lambda-1ms-vs-cloud-run-100ms-billing/poc/infra/azure fmt -check -diff
   terraform -chdir=articles/aws-lambda-1ms-vs-cloud-run-100ms-billing/poc/infra/azure init -backend=false -input=false
   terraform -chdir=articles/aws-lambda-1ms-vs-cloud-run-100ms-billing/poc/infra/azure validate -no-color
   ```

4. **Regenerate Medium Visuals From Receipts**:
   ```powershell
   python articles/aws-lambda-1ms-vs-cloud-run-100ms-billing/tools/generate_assets.py
   ```

## Teardown (Cloud Resources -> $0)
- This PoC runs `100%` offline at `$0.00` without provisioning live cloud infrastructure.
- If you optionally deploy `poc/infra/azure/` (tagged `project = "medium-poc"`, `article = "aws-lambda-1ms-vs-cloud-run-100ms-billing"`, `ephemeral = "true"`), immediately tear down with `terraform -chdir=poc/infra/azure destroy -auto-approve` and verify zero orphaned resource groups in Azure Portal / `az group list --tag ephemeral=true`.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/azure/main.tf`](./infra/azure/main.tf) · [`infra/gcp/main.tf`](./infra/gcp/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.25` (hard `--budget-cap-usd 0.75`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug aws-lambda-1ms-vs-cloud-run-100ms-billing
python articles/aws-lambda-1ms-vs-cloud-run-100ms-billing/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "azure", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article aws-lambda-1ms-vs-cloud-run-100ms-billing -Provider $p -Action up
}
python articles/aws-lambda-1ms-vs-cloud-run-100ms-billing/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.75

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "azure", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article aws-lambda-1ms-vs-cloud-run-100ms-billing -Provider $p -Action destroy -AutoApprove
}
```
