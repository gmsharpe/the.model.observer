# Running the PoC: Prove in 4 Minutes Why Read-Only FUSE Won't Stop an AI Agent From Dropping Your Database

## Prerequisites
- 

## Quickstart

## Teardown (Cloud Resources -> $0)

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.35` (hard `--budget-cap-usd 0.75`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug readonly-fuse-vs-remote-mcp-sql-lab
python articles/readonly-fuse-vs-remote-mcp-sql-lab/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article readonly-fuse-vs-remote-mcp-sql-lab -Provider $p -Action up
}
python articles/readonly-fuse-vs-remote-mcp-sql-lab/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.75

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article readonly-fuse-vs-remote-mcp-sql-lab -Provider $p -Action destroy -AutoApprove
}
```
