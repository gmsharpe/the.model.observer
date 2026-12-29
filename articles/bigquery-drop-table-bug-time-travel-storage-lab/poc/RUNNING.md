# Running the BigQuery `DROP TABLE` & Time-Travel Storage Lab (`$0.00` Local / Colab Replay)

This companion Break-and-Fix lab imports its Single Source of Truth SQLite BigQuery schema mirror (`audit_walmart_bigquery_sql_in_sqlite`) directly from the parent flagship PoC (`app/finops_triad_audit.py`), requiring **zero cloud credentials, zero API keys, and zero third-party runtime installs**.

---

## 1. Prerequisites (`$0.00` — Zero IDE Lock-In)

- **Required**: **Python `3.11+`** (verified on `3.12.6`) standard library only (`sqlite3`, `random`, `json`, `argparse`). Works in VS Code, Cursor, Antigravity, PyCharm, GitHub Codespaces, Google Colab, or any terminal (`pwsh`, `bash`, `zsh`).
- **Optional**: **`pytest >= 8.3.0`** to run the invariant test suite (`app/test_finops_triad_audit.py`), and **`matplotlib`** if running the optional plot cell in `explore.ipynb`.

---

## 2. Run the Live SQLite BigQuery Audit (`~2` Seconds, `$0.00`)

From the parent PoC directory (`articles/pinterest-microsoft-walmart-finops-audit/poc` in the companion repository, or the exported PoC root):

```powershell
# 1. Print the live SQLite 200-table DROP-guard & 16-cell physical billing audit
python app/finops_triad_audit.py --walmart-sql

# 2. Run the full audit and refresh outputs/audit_results.json
python app/finops_triad_audit.py

# 3. Verify all deterministic invariants with pytest (fast start on Windows)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
pytest app/test_finops_triad_audit.py -v
```

*(On `bash`/`zsh`, replace Step 3 with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest app/test_finops_triad_audit.py -v`.)*

### Expected Receipts
- **Query A (Write-Only Cleanup SQL)**: Flags **`80/200`** tables for `DROP TABLE`—including **`28`** actively queried static reference tables (`tbl_120..tbl_147`, **`35.0%`** false-positive drop rate).
- **Query B (180-Day `LEFT JOIN last_queried` Guard)**: Flags **`52/200`** truly abandoned tables with **`0`** false drops (`28/28` static reference tables safe).
- **16-Cell Physical Storage Matrix (`100,000 GiB` logical)**: Omitting 7-day time-travel + 7-day fail-safe misclassifies **`8/16` (`50%`)** scenarios. At `4x` compression + `35%` daily DML churn, naive physical estimates **`$1,000/mo`** while true BigQuery physical billing hits **`$5,900/mo`** (vs. **`$2,000/mo`** logical; even shortening time-travel to `48h` leaves `9` days total retention = **`$4,150/mo`**).

---

## 3. Step 3: Break It On Purpose & Restore

Prove the read guard and `pytest` invariants are live sensors rather than static numbers:

1. Open `app/finops_triad_audit.py`.
2. In Query B (`audit_walmart_bigquery_sql_in_sqlite()`, line `406`), comment out `-- AND lq.table_id IS NULL` (simulating a refactor that drops the read-activity filter while leaving the `LEFT JOIN` intact).
3. Re-run `python app/finops_triad_audit.py --walmart-sql` and `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest app/test_finops_triad_audit.py -v`.
4. Confirm:
   - Query B's false-positive drops jump from **`0` to `28`** (`80/200` flagged, matching the buggy script).
   - `test_walmart_cleanup_bug_and_physical_billing_misclassification` fails immediately with `AssertionError: assert 28 == 0`.
5. Restore `AND lq.table_id IS NULL` and re-run `pytest` to confirm `3 passed` (`0` false drops).

---

## 4. 1-Click Interactive Replay (`explore.ipynb` — Local Jupyter or Google Colab)

Open `explore.ipynb` locally or in Google Colab to:
1. Replay `audit_walmart_bigquery_sql_in_sqlite(seed=20261215)` live against the 200-table in-memory SQLite mirror.
2. Sweep custom dataset sizes, compression ratios, daily DML churn percentages, and `48h` (`2d`) vs. `168h` (`7d`) time-travel windows—including the non-configurable 7-day fail-safe floor.
3. Run the Break-It-On-Purpose SQL `LEFT JOIN` toggle right inside the notebook without editing `app/finops_triad_audit.py`.

---

## 5. Teardown (`$0.00` Ongoing Spend)

Zero cloud resources or Terraform states are created by this lab (`cloud_providers: []`). Closing your terminal or Colab session leaves **`$0.00`** ongoing cloud spend.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/gcp/main.tf`](./infra/gcp/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.05` (hard `--budget-cap-usd 0.25`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug bigquery-drop-table-bug-time-travel-storage-lab
python articles/bigquery-drop-table-bug-time-travel-storage-lab/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article bigquery-drop-table-bug-time-travel-storage-lab -Provider $p -Action up
}
python articles/bigquery-drop-table-bug-time-travel-storage-lab/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.25

# 3. Mandatory $0.00 teardown
foreach ($p in @("gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article bigquery-drop-table-bug-time-travel-storage-lab -Provider $p -Action destroy -AutoApprove
}
```
