#!/usr/bin/env python3
"""Single-command $0.00 local replay runner for Zero-ETL vs. SQL-Catalog Lakehouses.

Orchestrates:
1. 500-commit small-commit metadata amplification (`DuckLake 1.0` ON/OFF vs. `PyIceberg 0.12` vs. raw Parquet).
2. Wide-table metadata bloat (`10` vs. `64` vs. `320` cols) + real multi-thread contention + Raven DES model.
3. Real DuckDB 2.0.1 Athena-on-DuckDB Trino `%M`/`%i`/`%c` trap reproduction + linter + micro-query latency.
4. 10,000-commit + 10,000-query FinOps TCO engine (`cost_tracker.py`).

Writes verified JSON receipts to `poc/outputs/`:
- `benchmark_results.json`
- `dialect_traps.json`
- `cost_report.json`
- `arch_cost_comparison.json`
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import sys

import duckdb
import pyarrow
import pyiceberg

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
OUTPUTS_DIR = POC_DIR / "outputs"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from bench_agent_otel_traces import run_agent_otel_benchmark
from bench_concurrency_width import run_concurrency_and_width_suite
from bench_inlining_vs_iceberg import run_small_commit_benchmark
from dialect_traps import run_dialect_and_microquery_suite
from finops_model import build_cost_reports


def main() -> int:
    parser = argparse.ArgumentParser(description="Run $0.00 Zero-ETL vs. DuckLake local benchmark suite.")
    parser.add_argument("--commits", type=int, default=500, help="Micro-commits for amplification benchmark (default: 500)")
    parser.add_argument("--rows-per-commit", type=int, default=10, help="Rows per micro-commit (default: 10)")
    args = parser.parse_args()

    print(f"[1/5] Running {args.commits}-commit small-file amplification benchmark (DuckDB {duckdb.__version__}, PyIceberg {pyiceberg.__version__})...")
    small_commit = run_small_commit_benchmark(n_commits=args.commits, rows_per_commit=args.rows_per_commit)

    print("[2/5] Running wide-table bloat (10/64/320 cols) & multi-thread contention suite...")
    conc_width = run_concurrency_and_width_suite()

    print("[3/5] Running Athena-on-DuckDB dialect traps, linter & micro-query latency suite...")
    dialect_res = run_dialect_and_microquery_suite()

    print("[4/5] Running AI Agent OpenTelemetry (gen_ai.*) trace & eval-trajectory lakehouse suite...")
    otel_res = run_agent_otel_benchmark(total_spans=1_000, batch_sizes=(10, 50, 250), query_iters=25)

    benchmark_results = {
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "duckdb": duckdb.__version__,
            "pyiceberg": pyiceberg.__version__,
            "pyarrow": pyarrow.__version__,
            "local_spend_usd": 0.0,
        },
        "small_commit_amplification": small_commit,
        "wide_table_and_concurrency": conc_width,
        "microquery_summary": dialect_res["microquery_latency"],
    }

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    (OUTPUTS_DIR / "benchmark_results.json").write_text(json.dumps(benchmark_results, indent=2) + "\n", encoding="utf-8")
    (OUTPUTS_DIR / "dialect_traps.json").write_text(json.dumps(dialect_res, indent=2) + "\n", encoding="utf-8")
    (OUTPUTS_DIR / "agent_otel_lakehouse_results.json").write_text(json.dumps(otel_res, indent=2) + "\n", encoding="utf-8")

    print("[5/5] Building FinOps TCO cost reports via cost_tracker.py...")
    cost_report, arch_comp = build_cost_reports(benchmark_results, dialect_res, OUTPUTS_DIR)

    ratios = small_commit["headline_ratios"]
    oh = otel_res["headline"]
    print("\n=== Verified $0.00 Local PoC Receipts ===")
    print(f"  PyIceberg ({args.commits} commits):      {ratios['pyiceberg_total_files']} files | largest metadata.json = {ratios['iceberg_largest_metadata_json_kb']} KB | meta/data = {ratios['iceberg_metadata_to_data_byte_ratio_x']}x")
    print(f"  DuckLake 1.0 (inlining ON): {ratios['ducklake_inlined_pre_flush_files']} files pre-flush -> {ratios['ducklake_inlined_post_flush_files']} file post-flush | p95 speedup = {ratios['ducklake_vs_iceberg_p95_commit_speedup_x']}x")
    print(f"  DuckLake wide-table (320 vs 10 cols): {conc_width['wide_table_metadata_growth']['width_320_vs_10_stat_row_multiplier_x']}x stat rows | {conc_width['wide_table_metadata_growth']['width_320_vs_10_commit_slowdown_x']}x slower commits")
    print(f"  DuckLake real MT (16 vs 1 thr):       p95 latency x{conc_width['real_ducklake_multithread']['p95_amplification_16_vs_1_x']} | no-retry 8-thr aborts = {conc_width['real_ducklake_multithread']['no_retry_perturbation_8_threads']['abort_rate_pct']}%")
    print(f"  Athena-on-DuckDB traps:               {dialect_res['silent_corruptions_proven']} silent corruptions proven | linter catch rate = {dialect_res['linter_audit']['catch_rate_pct']}%")
    print(f"  AI Agent OTel (10-span commits):      {oh['batch_10_pyiceberg_files']} Iceberg files vs 0->1 DuckLake | double-count overbill = +{oh['openai_double_count_overbill_pct']}% | 1M-span/mo: ${oh['finops_1m_spans_batch10_ducklake_r2_usd']:.2f} vs ${oh['finops_1m_spans_batch10_s3_tables_usd']:.2f} S3T vs ${oh['finops_1m_spans_batch10_postgres_oltp_usd']:.2f} PG")
    print(f"  5 TB 1 MB Parquet R2 trap:            ${cost_report['small_file_r2_5tb_trap']['r2_uncompacted_monthly_usd']['total']:,.2f}/mo -> ${cost_report['small_file_r2_5tb_trap']['r2_compacted_128mb_monthly_usd']['total']:,.2f}/mo compacted")
    print(f"  Receipts written to:                  {OUTPUTS_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
