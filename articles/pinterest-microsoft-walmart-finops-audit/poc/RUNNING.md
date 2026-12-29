# Running the PoC: Cross-Company AI & Cloud FinOps Audit (Pinterest vs. Microsoft vs. Walmart)

## Compatible Environments & Prerequisites
- **IDEs / Shells**: Works in VS Code, Cursor, Antigravity, PyCharm, GitHub Codespaces, or plain `pwsh`/`bash`/`zsh` (zero IDE lock-in).
- **Required**: Python `3.12+` standard library (`sqlite3`, `random`, `json`, `math`, `statistics`) — zero `pip` installs, zero cloud accounts, and zero paid API keys required.
- **Optional**: `pytest` (to run all 5 invariant tests), plus `matplotlib` and `numpy` (to regenerate charts from `outputs/audit_results.json` and `outputs/calibrated_routing_scram_receipt.json`).

## Cost to Duplicate
- **Local Deterministic Replay**: **`$0.00`** — executes all three FinOps simulations, the 200-table SQLite BigQuery schema mirror, the Platt/isotonic FastEmbed + `gpt-4.1-nano` 1M-request routing benchmark, and the 500-VU Redis Lua + AIMD/SCRAM fan-out stress test locally, writing `outputs/audit_results.json`, `outputs/calibrated_routing_scram_receipt.json`, and `outputs/cost_report.json`.
- **Optional Live Cloud / API Spend**: **`$0.00` required**. Readers only incur cloud spend if they choose to adapt the patched BigQuery SQL against their own GCP project or replay the routing/coding trajectories against live LLM APIs.

## Quickstart (From PoC Root)
```powershell
# 1. Run the $0.00 three-company audit (writes outputs/audit_results.json & outputs/cost_report.json)
python app/finops_triad_audit.py

# 2. Run the $0.00 calibrated semantic routing + 500-VU AIMD/SCRAM admission audit
python app/calibrated_routing_and_scram_audit.py

# 3. Verify all five deterministic invariants with pytest
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"; pytest app/ -v
```

## Teardown (Cloud Resources -> $0)
No cloud resources are provisioned (`cloud_providers: []`), so teardown cost is `$0.00`.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/azure/main.tf`](./infra/azure/main.tf) · [`infra/gcp/main.tf`](./infra/gcp/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.50` (hard `--budget-cap-usd 1.25`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug pinterest-microsoft-walmart-finops-audit
python articles/pinterest-microsoft-walmart-finops-audit/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "azure", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article pinterest-microsoft-walmart-finops-audit -Provider $p -Action up
}
python articles/pinterest-microsoft-walmart-finops-audit/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 1.25

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "azure", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article pinterest-microsoft-walmart-finops-audit -Provider $p -Action destroy -AutoApprove
}
```
