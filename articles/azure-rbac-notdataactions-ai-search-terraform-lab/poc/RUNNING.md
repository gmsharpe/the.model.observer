# Running the Lab: Why Read-Only Azure RBAC Fails on AI Search—and the 15-Line Fix

This companion Break-and-Fix Lab executes the exact Entra RS256 JWT (`401`) and Azure Resource Manager (ARM) RBAC `DataActions - NotDataActions` (`403`) evaluator, `pytest` invariants, and Terraform custom role definition from the shared companion repository (`app/governance_shootout.py`, `app/test_governance_shootout.py`, and `infra/azure/rbac_custom_role.tf`).

## Compatible Environments & Prerequisites
- **IDEs / Shells**: Works in VS Code, Cursor, Antigravity, PyCharm, GitHub Codespaces, or plain `pwsh`/`bash`/`zsh` (zero IDE lock-in).
- **Required CLI**: Python `3.12+` (pure Python standard library: `dataclasses`, `json`, `pathlib`, `time`).
- **Optional CLIs**: `pytest` (`>= 8.0`) for automated `200`/`401`/`403` security-invariant assertions and break-and-fix verification, plus Terraform (`>= 1.6`) for offline schema validation of `infra/azure/rbac_custom_role.tf`.

## Cost to Duplicate
- **Local Deterministic Replay**: **`$0.00`** — zero Azure subscription, Entra tenant, or API keys required.
- **Optional Live Azure Apply & `$0.00` Teardown**: Offline `terraform validate` costs **`$0.00`**, and applying `azurerm_role_definition` alone carries **`$0.00`** Azure resource charges. Only if you separately provision a live Basic-tier Azure AI Search service to test Managed Identity vectorizers does Azure bill **`~$75/mo` (`~$0.10/hr`)** until torn back down to **`$0.00`** via `terraform destroy`.

## Quickstart (From Companion PoC Root)
```bash
# 1. Inspect the wire-level Entra JWT (401) vs ARM RBAC (403) vs default over-grant (200 OK) trace
python app/governance_shootout.py --trace-rbac

# 2. Run the full 6-scenario threat suite ($0.00, writes outputs/audit_results.json)
python app/governance_shootout.py

# 3. Verify all 200 / 401 / 403 security invariants via pytest
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest app/test_governance_shootout.py -v

# 4. Validate the 15-line custom NotDataActions Azure RBAC role offline ($0.00)
CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 terraform -chdir=infra/azure init -backend=false
CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 terraform -chdir=infra/azure validate
```

## Step 3b: Break It On Purpose (`403 Forbidden -> 200 OK`) & Restore
1. Open `app/governance_shootout.py` and temporarily comment out the `not_data_actions` block inside `hybrid_custom_rbac`.
2. Re-run `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest app/test_governance_shootout.py -v`.
3. Observe `test_threat_suite_exposes_foundry_overgrant_and_hybrid_full_catch` immediately **FAIL** because `S2` (prompt-injected `documents/delete`) flips from `HTTP 403 Forbidden` to `HTTP 200 OK`.
4. Uncomment `not_data_actions` and re-run `pytest` to confirm `2 passed`.

## Optional Live Cloud Teardown (`$0.00`)
If you apply `infra/azure/rbac_custom_role.tf` in a live Azure subscription, destroy every tagged resource cleanly back to `$0.00`:
```bash
CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 terraform -chdir=infra/azure destroy
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/azure/main.tf`](./infra/azure/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.05` (hard `--budget-cap-usd 0.25`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug azure-rbac-notdataactions-ai-search-terraform-lab
python articles/azure-rbac-notdataactions-ai-search-terraform-lab/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("azure")) {
    .\shared\infra_templates\poc-infra.ps1 -Article azure-rbac-notdataactions-ai-search-terraform-lab -Provider $p -Action up
}
python articles/azure-rbac-notdataactions-ai-search-terraform-lab/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.25

# 3. Mandatory $0.00 teardown
foreach ($p in @("azure")) {
    .\shared\infra_templates\poc-infra.ps1 -Article azure-rbac-notdataactions-ai-search-terraform-lab -Provider $p -Action destroy -AutoApprove
}
```
