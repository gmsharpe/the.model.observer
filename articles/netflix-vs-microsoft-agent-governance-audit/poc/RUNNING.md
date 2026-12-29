# Running the PoC: Netflix OS Sandboxes vs. Microsoft Foundry Agent Governance

## Compatible Environments & Prerequisites
- **IDEs / Shells**: Works in VS Code, Cursor, Antigravity, PyCharm, GitHub Codespaces, or plain `pwsh`/`bash`/`zsh` (zero IDE lock-in).
- **Required CLI**: Python `3.12+` (the Entra JWT / ARM RBAC evaluator, 6-scenario threat suite, and FinOps cliff model use Python standard library only).
- **Optional CLIs**: `pytest` (`>= 8.0`) for automated `200`/`401`/`403` security-invariant assertions, and Terraform (`>= 1.6`) for offline schema validation of `infra/azure/rbac_custom_role.tf`.

## Cost to Duplicate
- **Local Deterministic Replay**: **`$0.00`** — executes the Entra JWT (`401`) + ARM RBAC (`403`, `DataActions - NotDataActions`) policy evaluator, 6-scenario threat shootout, 1-to-50-project FinOps cliff model, and the 4-exploit **Federated Remote MCP Zero-Forward Auth & Gateway FinOps Probe** (`CVE-2025-69196`, `MCPTox`, mutating tool denial, `250 KB` flood, and Azure APIM Standard v2 vs. ACA Consumption vs. Cloudflare Workers FinOps) locally with no Azure subscription or Entra tenant required.
- **Optional Live Azure Spend & `$0` Teardown**: Offline `terraform validate` costs **`$0.00`**, and applying `azurerm_role_definition` alone in Azure carries **`$0.00`** resource charges. Only if you separately provision live Azure services do cloud charges apply (`~$75/mo` / `~$0.10/hr` for Basic-tier Azure AI Search, or `~$700/mo` fixed base if provisioning Azure APIM Standard v2 instead of `$0–$38/mo` Azure Container Apps Consumption) until torn back down to **`$0.00`** via `terraform destroy`.

## Quickstart (From Repository Root)
```bash
# 1. Run the $0.00 6-threat shootout and FinOps model (writes outputs/audit_results.json + outputs/cost_report.json)
python app/governance_shootout.py

# 2. Run the $0.00 Federated Remote MCP Zero-Forward Auth & Gateway FinOps probe
#    (writes outputs/federated_mcp_zero_forward_receipt.json)
python app/federated_mcp_zero_forward_probe.py

# 3. Verify all 200 / 401 / 403 / 413 / 422 security invariants and FinOps assertions (6/6 pytest)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest app/test_governance_shootout.py app/test_federated_mcp_probe.py -q

# 4. Validate the custom least-privilege Azure RBAC Terraform role offline ($0.00)
CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 terraform -chdir=infra/azure init -backend=false
CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 terraform -chdir=infra/azure validate
```

## Optional Teardown (Cloud Resources -> `$0.00`)
If you provisioned the optional Azure resource group / RBAC definition in a live subscription, destroy every tagged resource back to `$0.00`:
```bash
CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 terraform -chdir=infra/azure destroy
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/azure/main.tf`](./infra/azure/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.15` (hard `--budget-cap-usd 0.50`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug netflix-vs-microsoft-agent-governance-audit
python articles/netflix-vs-microsoft-agent-governance-audit/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "azure")) {
    .\shared\infra_templates\poc-infra.ps1 -Article netflix-vs-microsoft-agent-governance-audit -Provider $p -Action up
}
python articles/netflix-vs-microsoft-agent-governance-audit/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.50

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "azure")) {
    .\shared\infra_templates\poc-infra.ps1 -Article netflix-vs-microsoft-agent-governance-audit -Provider $p -Action destroy -AutoApprove
}
```
