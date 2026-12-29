# Running the PoC: 4-Cloud Ephemeral Container FinOps & Offline Terraform Trap Auditor

Zero cloud credentials or live cloud spend required (`$0.00` deterministic replay and offline IaC verification).

## Prerequisites
- **Python `>= 3.11`** (`pytest` and `matplotlib` for tests and chart rendering)
- **Terraform `>= 1.6.0`** (optional, for offline `terraform fmt -check && terraform validate` on the companion AWS/GCP/Cloudflare stacks)
- Works identically on Linux, macOS, and Windows (zero IDE lock-in).

## Quickstart (`$0.00` Local Replay & Offline CI Check)

1. **Generate the 4-cloud cost curves & offline Terraform FinOps audit receipt (`poc/outputs/cross_cloud_container_traps.json`)**:
   ```powershell
   python articles/aws-nat-cloudflare-sleepafter-container-traps/poc/app/cross_cloud_container_traps.py
   ```
   Verifies exact monthly compute spend at `100`, `1,000`, `10,000`, and `100,000` sessions/mo across:
   - **AWS ECS Fargate** (Always-Warm + Managed NAT `$65.65/mo` trap vs. Zero-NAT `RunTask` `$4.44/mo` at `10k`)
   - **Cloudflare Containers** (`300s` `sleepAfter` `$88.12/mo` trap vs. `15s` cap `$16.87/mo` vs. `destroy()` `$13.12/mo` at `100k`)
   - **Azure Container Apps Consumption** (`min_replicas = 1` undiscounted idle memory `$18.25/mo` trap vs. `min_replicas = 0` `$3.19/mo` at `10k`)
   - **Google Cloud Run v2** (`min_instance_count = 1` `$15.68/mo` trap / `$52.56/mo` `cpu_idle = false` trap & `100 ms` billing floor vs. `min_instance_count = 0` `$3.13/mo` at `10k`)

2. **Run the deterministic `pytest` suite (`$0.00`)**:
   ```powershell
   $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
   pytest articles/aws-nat-cloudflare-sleepafter-container-traps/poc/app/test_cross_cloud_traps.py -v
   ```
   Confirms `6/6` tests pass, including catching all `6` misconfigurations across `aws`, `azure`, `cloudflare`, and `gcp` in `poc/infra/fixtures/trapped/main.tf` and reporting `0` findings on `poc/infra/fixtures/hardened/main.tf`.

3. **Regenerate all Medium PNG/GIF visuals from JSON receipts**:
   ```powershell
   python articles/aws-nat-cloudflare-sleepafter-container-traps/tools/generate_assets.py
   ```

4. **Optional Offline Terraform Syntax Validation (`$0.00`, companion stacks)**:
   ```powershell
   $env:CHECKPOINT_DISABLE = "1"; $env:TF_IN_AUTOMATION = "1"
   foreach ($s in @("aws", "gcp", "cloudflare")) {
     terraform -chdir="articles/freehand-mcpfs-vs-batched-mcp/poc/infra/$s" fmt -check
     terraform -chdir="articles/freehand-mcpfs-vs-batched-mcp/poc/infra/$s" init -backend=false
     terraform -chdir="articles/freehand-mcpfs-vs-batched-mcp/poc/infra/$s" validate
   }
   ```

## Teardown (Cloud Resources -> `$0`)
- All checks above run **100% offline at `$0.00`** with zero cloud credentials or provisioned infrastructure.
- If you separately apply any companion Terraform stack to a live cloud account, tear it down immediately back to `$0` via `terraform destroy -auto-approve` (confirming `deletion_protection = false` on Cloud Run v2 and `force_delete = true` on AWS ECR) and verify zero orphaned NAT Gateways, pinned Container Apps replicas, or Cloud Run min-instances.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/cloudflare/main.tf`](./infra/cloudflare/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.15` (hard `--budget-cap-usd 0.50`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug aws-nat-cloudflare-sleepafter-container-traps
python articles/aws-nat-cloudflare-sleepafter-container-traps/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article aws-nat-cloudflare-sleepafter-container-traps -Provider $p -Action up
}
python articles/aws-nat-cloudflare-sleepafter-container-traps/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.50

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article aws-nat-cloudflare-sleepafter-container-traps -Provider $p -Action destroy -AutoApprove
}
```
