# Running the PoC: Cross-Company AI & Cloud FinOps Audit (Pinterest vs. Microsoft vs. Walmart)

## Compatible Environments & Prerequisites
- **IDEs / Shells**: Works in VS Code, Cursor, Antigravity, PyCharm, GitHub Codespaces, or plain `pwsh`/`bash`/`zsh` (zero IDE lock-in).
- **Required**: Python `3.12+` standard library (`sqlite3`, `random`, `json`) — zero `pip` installs, zero cloud accounts, and zero paid API keys required.
- **Optional**: `pytest` (to run the invariant test suite), plus `matplotlib` and `numpy` (to regenerate charts from `outputs/audit_results.json`).

## Cost to Duplicate
- **Local Deterministic Replay**: **`$0.00`** — executes all three FinOps simulations and the 200-table SQLite BigQuery schema mirror locally, writing `outputs/audit_results.json` and `outputs/cost_report.json`.
- **Optional Live Cloud / API Spend**: **`$0.00` required**. Readers only incur cloud spend if they choose to adapt the patched BigQuery SQL against their own GCP project or replay the 24-turn coding trajectory against live LLM APIs.

## Quickstart (From PoC Root)
```powershell
# 1. Run the $0.00 three-company audit (writes outputs/audit_results.json & outputs/cost_report.json)
python app/finops_triad_audit.py

# 2. Verify all three deterministic invariants with pytest
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"; pytest app/test_finops_triad_audit.py -q
```

## Teardown (Cloud Resources -> $0)
No cloud resources are provisioned (`cloud_providers: []`), so teardown cost is `$0.00`.
