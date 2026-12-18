# Running the PoC: Netflix OS Sandboxes vs. Microsoft Foundry Agent Governance

## Compatible Environments & Prerequisites
- **IDEs / Shells**: Works in VS Code, Cursor, Antigravity, PyCharm, GitHub Codespaces, or plain `pwsh`/`bash`/`zsh` (zero IDE lock-in).
- **Required CLI**: Python `3.12+` (the Entra JWT / ARM RBAC evaluator, 6-scenario threat suite, and FinOps cliff model use Python standard library only).
- **Optional CLIs**: `pytest` (`>= 8.0`) for automated `200`/`401`/`403` security-invariant assertions, and Terraform (`>= 1.6`) for offline schema validation of `infra/azure/rbac_custom_role.tf`.

## Cost to Duplicate
- **Local Deterministic Replay**: **`$0.00`** — executes the Entra JWT (`401`) + ARM RBAC (`403`, `DataActions - NotDataActions`) policy evaluator, 6-scenario threat shootout, and 1-to-50-project FinOps cliff model locally with no Azure subscription or Entra tenant required.
- **Optional Live Azure Spend & `$0` Teardown**: Offline `terraform validate` costs **`$0.00`**, and applying `azurerm_role_definition` alone in Azure carries **`$0.00`** resource charges. Only if you separately provision a live Basic-tier Azure AI Search service to test Managed Identity vectorizers does Azure bill **`~$75/mo` (`~$0.10/hr`)** until torn back down to **`$0.00`** via `terraform destroy`.

## Quickstart (From Repository Root)
```bash
# 1. Run the $0.00 6-threat shootout and FinOps model (writes outputs/audit_results.json + outputs/cost_report.json)
python app/governance_shootout.py

# 2. Verify all 200 / 401 / 403 security invariants and FinOps assertions
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest app/test_governance_shootout.py -q

# 3. Validate the custom least-privilege Azure RBAC Terraform role offline ($0.00)
CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 terraform -chdir=infra/azure init -backend=false
CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 terraform -chdir=infra/azure validate
```

## Optional Teardown (Cloud Resources -> `$0.00`)
If you provisioned the optional Azure resource group / RBAC definition in a live subscription, destroy every tagged resource back to `$0.00`:
```bash
CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 terraform -chdir=infra/azure destroy
```
