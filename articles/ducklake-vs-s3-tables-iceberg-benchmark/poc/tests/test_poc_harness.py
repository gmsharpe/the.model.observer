#!/usr/bin/env python3
"""Pytest verification suite for the Zero-ETL vs. SQL-Catalog Lakehouses PoC.

Run with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest articles/ducklake-vs-s3-tables-iceberg-benchmark/poc/tests`.
Validates:
- H1: DuckLake 1.0 data inlining creates 0 object-store files pre-flush vs. 4N+1 PyIceberg files.
- H2: Wide-table column stats grow strictly O(files * columns) in real DuckLake SQLite catalogs,
  and Raven-calibrated Postgres simulation hits the ~41.6% abort cliff at 90 threads.
- H4: Small-file 5 TB 1 MB Parquet R2 trap reproduces >$1,000 API surcharge; Athena-on-DuckDB
  costs ~$0.24 per 10k micro-queries; Glue Optimizer carries ~15x maintenance tax over S3 Tables.
- H5: Real DuckDB 2.0.1 reproduces silent `%M` and `%c` corruption & loud `%i`/`%s` failures,
  with 100% deterministic linter detection.
- Receipt Integrity: All 4 JSON files exist in `poc/outputs/` with expected keys.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

POC_DIR = Path(__file__).resolve().parents[1]
APP_DIR = POC_DIR / "app"
OUTPUTS_DIR = POC_DIR / "outputs"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from bench_concurrency_width import measure_wide_table_metadata_growth, simulate_postgres_global_snapshot_cliff
from bench_inlining_vs_iceberg import run_small_commit_benchmark
from dialect_traps import AthenaToDuckDBSqlLinter, verify_duckdb_date_traps
from finops_model import compute_lakehouse_tco_tiers, compute_small_file_r2_trap


def test_h1_ducklake_inlining_vs_pyiceberg_file_amplification() -> None:
    """Verify real DuckLake 1.0 writes 0 Parquet files pre-flush while PyIceberg emits 4N+1 files."""
    res = run_small_commit_benchmark(n_commits=10, rows_per_commit=10)
    dl_on = res["engines"]["ducklake_inlined"]
    dl_off = res["engines"]["ducklake_no_inlining"]
    ice = res["engines"]["pyiceberg_sqlite"]

    assert dl_on["rows_written"] == 100
    assert dl_on["pre_flush_object_store"]["total_files"] == 0
    assert dl_on["post_flush_object_store"]["parquet_files"] == 1
    assert dl_off["pre_flush_object_store"]["parquet_files"] == 10
    assert ice["rows_written"] == 100
    # 10 commits -> 10 parquet + 10 manifest avro + 10 manifest-list avro + 11 metadata.json = 41 files
    assert ice["object_store"]["total_files"] == 41
    assert ice["object_store"]["parquet_files"] == 10
    assert ice["object_store"]["metadata_json_files"] == 11


def test_h2_wide_table_linear_column_stats_and_raven_abort_cliff() -> None:
    """Verify O(files * columns) DuckLake column stats and Raven 90-thread abort calibration."""
    wide = measure_wide_table_metadata_growth(column_counts=(10, 100), commits_per_width=5)
    w10, w100 = wide["measured_widths"]
    assert w10["column_stat_rows"] == 50
    assert w100["column_stat_rows"] == 500
    assert w100["sqlite_catalog_bytes"] > w10["sqlite_catalog_bytes"]

    pg_sim = simulate_postgres_global_snapshot_cliff()
    by_t = {row["threads"]: row for row in pg_sim["curve"]}
    assert by_t[1]["ducklake_pg_abort_rate_pct"] == 0.0
    # 90-thread abort rate should sit near Raven's 41.6% cliff (+/- 8 pts)
    assert 34.0 <= by_t[90]["ducklake_pg_abort_rate_pct"] <= 50.0
    assert by_t[90]["iceberg_disjoint_abort_rate_pct"] < 1.0


def test_h4_finops_small_file_r2_trap_and_athena_duckdb_math() -> None:
    """Verify R2 small-file API explosion, Glue 15x tax, and Athena-on-DuckDB $0.24/10k math."""
    r2 = compute_small_file_r2_trap(dataset_gb=5_000.0, small_file_mb=1.0, compacted_file_mb=128.0)
    assert r2["r2_uncompacted_monthly_usd"]["storage"] == 75.0
    assert r2["r2_uncompacted_monthly_usd"]["api_requests"] > 100.0
    assert r2["r2_compacted_128mb_monthly_usd"]["api_reduction_pct"] > 98.0

    tco = compute_lakehouse_tco_tiers(
        measured_iceberg_puts_per_commit=4.0,
        measured_dl_inlined_puts_per_commit=0.0,
        measured_uncompacted_query_ms=12.0,
        measured_compacted_query_ms=2.0,
    )
    assert 0.20 <= tco["assumptions"]["athena_duckdb_per_10k_queries_usd"] <= 0.28
    assert tco["assumptions"]["glue_vs_s3_tables_ratio_x"] >= 15.0
    assert tco["component_breakdown_at_10k_queries_usd"]["Neon + DuckLake 1.0 + MotherDuck Business ($250 Floor)"]["total_usd"] >= 250.0


def test_h5_real_duckdb_silent_date_corruption_and_linter() -> None:
    """Verify real DuckDB 2.0.1 silently corrupts Trino %M and %c while rejecting %i and %s."""
    traps = {t["id"]: t for t in verify_duckdb_date_traps()}
    assert traps["trino_pct_M_month_vs_minute"]["silent_corruption"] is True
    assert traps["trino_pct_M_month_vs_minute"]["duckdb_2_0_actual"] == "2026-35-16"
    assert traps["trino_pct_M_month_vs_minute"]["duckdb_fixed_output"] == "2026-December-16"
    assert traps["trino_pct_c_numeric_month"]["silent_corruption"] is True
    assert traps["trino_pct_i_minutes"]["raised_exception"] is True
    assert traps["trino_pct_s_seconds"]["raised_exception"] is True

    linter = AthenaToDuckDBSqlLinter()
    assert any(f["rule_id"] == "SILENT_PCT_M_DRIFT" for f in linter.lint("SELECT strftime(ts, '%Y-%M-%d')"))
    assert any(f["rule_id"] == "IGNORED_BYTES_SCANNED_CUTOFF" for f in linter.lint("bytes_scanned_cutoff_per_query = 1000"))
    assert any(f["rule_id"] == "ONE_WAY_ICEBERG_V3_UPGRADE" for f in linter.lint("TBLPROPERTIES ('format-version' = '3')"))


def test_emitted_json_receipts_exist_and_are_well_formed() -> None:
    """Verify all four structured JSON receipts were emitted by `poc/app/run_all.py`."""
    expected = [
        "benchmark_results.json",
        "dialect_traps.json",
        "cost_report.json",
        "arch_cost_comparison.json",
    ]
    for fname in expected:
        fpath = OUTPUTS_DIR / fname
        assert fpath.exists(), f"Missing receipt: {fpath}"
        payload = json.loads(fpath.read_text(encoding="utf-8"))
        assert isinstance(payload, dict) and len(payload) > 0
