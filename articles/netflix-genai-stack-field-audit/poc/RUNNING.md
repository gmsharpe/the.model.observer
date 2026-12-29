# Running the PoC: We Audited Netflix's 3-Layer GenAI Stack

## Compatible Environments & Prerequisites
- **IDEs / Shells**: Works identically in VS Code, Cursor, Antigravity, PyCharm, GitHub Codespaces, or plain `pwsh`/`bash`/`zsh` (zero IDE lock-in).
- **Required**: Python 3.12+ (core PoC uses Python standard library only; `pytest` + `matplotlib` optional for tests and regenerating PNGs).
- **Optional**: Terraform `>= 1.6` if you want to validate the ephemeral AWS comparison HCL in `poc/infra/aws/` offline.

## Core Libraries & Roles
- `asyncio`, `random`, `json`, `statistics` (Python stdlib): Runs the deterministic 3-layer Netflix stack replay (sandbox friction, concurrent SSE capture byte-budget stress test, and Triton/co-located queueing crossover).
- `shared/poc_tools/cost_tracker.py`: Instruments PoC run telemetry and emits `poc/outputs/cost_report.json`.
- `pytest`: Verifies all empirical invariants in `poc/app/test_netflix_stack_audit.py`.

## Cost to Duplicate
- **Local Deterministic Replay**: **`$0.00`** — executes all 3 simulation layers locally with fixed seeds and emits `poc/outputs/audit_results.json`, `poc/outputs/cost_report.json`, and `assets/tables/*.json`.
- **Optional AWS Terraform**: **`$0.00`** offline validation (`poc-infra.ps1 -Action validate-offline`); do not run `-Action apply` unless you intend to provision billable AWS resources.

## Quickstart (From Workspace Root)
```powershell
python articles/netflix-genai-stack-field-audit/poc/app/netflix_stack_audit.py
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"; pytest articles/netflix-genai-stack-field-audit/poc/app/test_netflix_stack_audit.py -q
python articles/netflix-genai-stack-field-audit/tools/generate_assets.py
```

## Teardown (Cloud Resources -> $0)
```powershell
.\shared\infra_templates\poc-infra.ps1 -Article netflix-genai-stack-field-audit -Provider aws -Action destroy
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.60` (hard `--budget-cap-usd 2.00`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug netflix-genai-stack-field-audit
python articles/netflix-genai-stack-field-audit/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article netflix-genai-stack-field-audit -Provider $p -Action up
}
python articles/netflix-genai-stack-field-audit/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 2.00

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article netflix-genai-stack-field-audit -Provider $p -Action destroy -AutoApprove
}
```
