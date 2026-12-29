# Running the PoC: Zero-ETL vs. SQL-Catalog Lakehouses

Reproducible `$0.00` local benchmark harness comparing **AWS Integrated Zero-ETL (Aurora PG 17 Branching + S3 Tables + Athena-on-DuckDB)** against **Open SQL-Catalog Lakehouses (Neon + DuckLake 1.0 + DuckDB 2.0 + Cloudflare R2)** using real **DuckDB `2.0.1`**, **DuckLake `1.0`**, and **PyIceberg `0.12.0`**, plus offline-validated ephemeral AWS & Cloudflare Terraform blueprints.

---

## Basic Setup, Core Libraries & What It Costs to Duplicate

| Track | Required Tools & Credentials | Duplication Cost | What Runs |
| :--- | :--- | :--- | :--- |
| **Mode A — `$0.00` Local Replay (Default)** | Python `3.11+` (tested on `3.12`), zero API keys, zero cloud accounts, any IDE (VS Code, Cursor, PyCharm, Neovim, or plain terminal) | **`$0.00`** | Real `500`-commit DuckLake 1.0 vs. PyIceberg 0.12 amplification, `10/64/320`-col wide-table catalog bloat, `1 -> 16`-thread contention + Raven DES model, **AI agent OpenTelemetry (`gen_ai.*`) `10/50/250`-span trace & cached-token audit benchmark**, real DuckDB 2.0.1 Trino `%M`/`%i`/`%c` trap tests, 200×3 micro-query sweep, and full 2026 SKU FinOps engine |
| **Mode B — Offline Terraform Validation** | `terraform >= 1.6` (tested on `1.9.3`), zero cloud credentials | **`$0.00`** | `terraform fmt -check`, `terraform init -backend=false`, and `terraform validate` across `infra/aws/` and `infra/cloudflare/` |
| **Mode C — Optional Ephemeral Cloud Smoke** | AWS CLI profile + Cloudflare API token (`$env:CLOUDFLARE_API_TOKEN`) + `terraform` | **`<$5.00`** (capped via `0-ACU` auto-pause, `2 ACU` max, CloudWatch alarm, and immediate `destroy`) | Live Aurora PG 17 Serverless v2 + S3 Tables bucket + Athena workgroup + Cloudflare R2 smoke check |

### Core Libraries & What Each Does
- **`duckdb>=2.0.0`** (tested `2.0.1`): Executes real in-process OLAP SQL, loads the official `ducklake` and `sqlite` core extensions, runs micro-query sweeps, and reproduces exact `strftime` Trino-vs-DuckDB date divergence.
- **`pyiceberg[sql-sqlite]>=0.12.0`** (tested `0.12.0`): Commits real Apache Iceberg v2 snapshots (`Parquet` + manifest `.avro` + manifest-list `.avro` + `metadata.json`) against a local SQLite catalog to measure exact small-commit file and byte amplification.
- **`pyarrow>=20.0.0`** (tested `22.0.0`): Builds identical strongly typed narrow (`10`-column) and wide Arrow tables across engines and writes baseline raw Parquet files.
- **`pytest>=8.0.0`**: Verifies all five experimental hypotheses (`H1`, `H2`, `H4`, `H5`) and JSON receipt integrity in `<5 s`.

---

## Quickstart (`$0.00` Local Replay)

```powershell
# 1. Install pinned dependencies (works in any shell/IDE; zero cloud keys required)
python -m pip install -r poc/requirements.txt

# 2. Run the full 500-commit benchmark, AI agent OTel trace suite, dialect trap verifier & FinOps model (~3.5 min)
python poc/app/run_all.py --commits 500 --rows-per-commit 10

# Optional: Run ONLY the standalone AI Agent OpenTelemetry (gen_ai.*) trace & eval-trajectory slice (~40 s)
python poc/app/bench_agent_otel_traces.py --spans 1000 --query-iters 25

# 3. Verify all hypotheses + OTel workload parity with pytest (disable global pytest plugins on Windows for instant startup)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
pytest -v poc/tests
```

### Emitted JSON Receipts (`poc/outputs/`)
- `poc/outputs/benchmark_results.json` — Exact 500-commit file counts (`2,001` PyIceberg vs. `0 -> 1` DuckLake 1.0 inlined), `47.17x` metadata-to-data byte ratio, `10/64/320`-col `ducklake_file_column_stats` growth, `1 -> 16`-thread contention + `80.21%` no-retry aborts, and Raven-calibrated Postgres DES curve (`25.4 txn/s` @ 40 threads, `41.6%` aborts @ 90 threads).
- `poc/outputs/agent_otel_lakehouse_results.json` — AI agent OpenTelemetry (`gen_ai.*`) trace & CI eval-trajectory sweep across `10 / 50 / 250` spans/commit (`401` PyIceberg files vs. `0 -> 1` DuckLake inlined at 10-span batches; `55.8 ms` uncompacted vs. `19.8 ms` flushed multi-turn cost-rollup p50), cached-token double-counting SQL audit (`+147.7%` OpenAI overbill, `72.67% -> 42.09%` apparent hit-rate collapse), and `1M`-span/month storage + S3/R2 PUT API + compaction FinOps (`$0.29/mo` DuckLake R2 vs. `$3.10 -> $0.42/mo` S3 Tables vs. `$14.46/mo` Postgres OLTP vs. `$18.03/mo` uncompacted R2).
- `poc/outputs/dialect_traps.json` — Real DuckDB 2.0.1 execution receipts proving `3` silent corruptions (`%Y-%M-%d -> '2026-35-16'`, `%M %d, %Y -> '35 16, 2026'`, `%Y-%c-%d -> '2026-2026-12-16 14:35:09-16'`), `2` loud errors (`%i`, `%s`), `100%` linter catch rate, and `19.5x` compacted vs. uncompacted micro-query speedup.
- `poc/outputs/cost_report.json` — `$0.00` local spend receipt + 5 TB small-file R2/S3 trap math + 10,000-commit / 10,000-query TCO breakdown + Ravi Dubey `15.11x` Glue Optimizer maintenance audit.
- `poc/outputs/arch_cost_comparison.json` — Cross-architecture lakehouse (`1k -> 1M` queries/mo) + serverless query-endpoint hosting comparison.

---

## Offline Terraform Validation (`$0.00`, Zero Credentials)

```powershell
$env:CHECKPOINT_DISABLE = "1"
$env:TF_IN_AUTOMATION = "1"

# Validate AWS stack (Aurora PG 17 0-ACU + S3 Tables + Athena Workgroup + CloudWatch Alarm)
terraform -chdir=poc/infra/aws fmt -check -recursive
terraform -chdir=poc/infra/aws init -backend=false -input=false
terraform -chdir=poc/infra/aws validate

# Validate Cloudflare stack (R2 bucket omitting unsupported force_destroy)
terraform -chdir=poc/infra/cloudflare fmt -check -recursive
terraform -chdir=poc/infra/cloudflare init -backend=false -input=false
terraform -chdir=poc/infra/cloudflare validate
```

---

## Optional Live Cloud Smoke & Verified `$0.00` Teardown

1. Copy `terraform.tfvars.example` to `terraform.tfvars` (gitignored) inside `poc/infra/aws/` and/or `poc/infra/cloudflare/`, and supply ephemeral credentials via environment variables (`AWS_PROFILE`, `TF_VAR_aurora_master_password`, `CLOUDFLARE_API_TOKEN`). Never commit real `.tfvars` or `.tfstate` files.
2. **Teardown back to `$0.00` immediately after smoke testing**:
   ```powershell
   # Cloudflare R2 omits force_destroy — empty bucket objects first, then destroy
   # npx wrangler r2 object delete <r2_bucket_name>/<key>
   terraform -chdir=poc/infra/cloudflare destroy -auto-approve

   # AWS S3 warehouse uses force_destroy = true; Aurora uses skip_final_snapshot = true
   terraform -chdir=poc/infra/aws destroy -auto-approve

   # Zero-orphan verification check (must return empty ResourceTagMappingList)
   aws resourcegroupstaggingapi get-resources --tag-filters Key=article,Values=ducklake-vs-s3-tables-iceberg-benchmark
   ```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/cloudflare/main.tf`](./infra/cloudflare/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.90` (hard `--budget-cap-usd 2.00`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug ducklake-vs-s3-tables-iceberg-benchmark
python articles/ducklake-vs-s3-tables-iceberg-benchmark/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article ducklake-vs-s3-tables-iceberg-benchmark -Provider $p -Action up
}
python articles/ducklake-vs-s3-tables-iceberg-benchmark/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 2.00

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article ducklake-vs-s3-tables-iceberg-benchmark -Provider $p -Action destroy -AutoApprove
}
```
