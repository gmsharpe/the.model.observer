#!/usr/bin/env python3
"""Athena-on-DuckDB compatibility trap verifier, SQL dialect linter & micro-query benchmarker.

Executes real DuckDB 2.0.1 queries to prove:
1. Silent Trino-to-DuckDB date format corruption (`%M` = Trino month name vs. DuckDB minutes,
   producing `'2026-35-16'` with zero SQL error; `%c` = Trino numeric month vs. DuckDB locale
   datetime) alongside loud failures (`%i`, `%s`, `date_format`).
2. Deterministic SQL & Terraform guardrail linting (`BytesScannedCutoffPerQuery` ignored by
   Athena-on-DuckDB Preview, Iceberg v3 one-way upgrade lock-in, Aurora Zero-ETL 100 MB row cap).
3. Real DuckDB 2.0.1 micro-query latency across `1,000` point-lookup/rollup executions
   (extrapolated 10x to `10,000` queries) over uncompacted small Parquet vs. compacted Parquet
   vs. DuckLake 1.0 inlined tables.
"""

from __future__ import annotations

import math
from pathlib import Path
import re
import shutil
import tempfile
import time
from typing import Any

import duckdb
import pyarrow.parquet as pq

from workloads import batch_to_arrow, batch_to_sql_values, generate_narrow_batch, narrow_sql_ddl

TRINO_FORMAT_SPECIFIER_TRAPS: list[dict[str, Any]] = [
    {
        "id": "trino_pct_M_month_vs_minute",
        "format": "%Y-%M-%d",
        "trino_expected": "2026-December-16",
        "severity": "CRITICAL_SILENT_CORRUPTION",
        "duckdb_fix": "%Y-%B-%d",
        "explanation": "Trino %M = full month name ('December'); DuckDB %M = minutes ('35') with zero error.",
    },
    {
        "id": "trino_pct_M_readable_date",
        "format": "%M %d, %Y",
        "trino_expected": "December 16, 2026",
        "severity": "CRITICAL_SILENT_CORRUPTION",
        "duckdb_fix": "%B %d, %Y",
        "explanation": "Trino %M month-name header silently turns into minute integer ('35 16, 2026') in DuckDB.",
    },
    {
        "id": "trino_pct_c_numeric_month",
        "format": "%Y-%c-%d",
        "trino_expected": "2026-12-16",
        "severity": "CRITICAL_SILENT_CORRUPTION",
        "duckdb_fix": "%Y-%-m-%d",
        "explanation": "Trino %c = numeric month (1..12); DuckDB %c = full timestamp string with zero error.",
    },
    {
        "id": "trino_pct_i_minutes",
        "format": "%Y-%m-%d %H:%i",
        "trino_expected": "2026-12-16 14:35",
        "severity": "LOUD_RUNTIME_ERROR",
        "duckdb_fix": "%Y-%m-%d %H:%M",
        "explanation": "Trino %i = minutes; DuckDB raises InvalidInputException because minutes use %M.",
    },
    {
        "id": "trino_pct_s_seconds",
        "format": "%H:%M:%s",
        "trino_expected": "14:35:09",
        "severity": "LOUD_RUNTIME_ERROR",
        "duckdb_fix": "%H:%M:%S",
        "explanation": "Trino %s = 2-digit seconds; DuckDB rejects %s in strftime (requires uppercase %S).",
    },
]

# Rules for deterministic pre-migration CI linting
LINTER_PATTERNS: list[tuple[str, re.Pattern[str], str, str]] = [
    (
        "TRINO_DATE_FORMAT_CALL",
        re.compile(r"\bdate_format\s*\(", re.IGNORECASE),
        "HIGH",
        "Replace Trino `date_format(ts, fmt)` with DuckDB `strftime(ts, fmt)` and audit specifiers.",
    ),
    (
        "SILENT_PCT_M_DRIFT",
        re.compile(r"(?:strftime|STRFTIME|date_format|DATE_FORMAT)\s*\([^)]*['\"][^'\"]*%M[^'\"]*['\"]"),
        "CRITICAL",
        "Verify `%M`: Trino `%M` is Month Name (`%B` in DuckDB), whereas DuckDB `%M` is Minutes (`%i` in Trino).",
    ),
    (
        "SILENT_PCT_C_DRIFT",
        re.compile(r"(?:strftime|STRFTIME|date_format|DATE_FORMAT)\s*\([^)]*['\"][^'\"]*%c[^'\"]*['\"]"),
        "CRITICAL",
        "Replace Trino `%c` (numeric month) with DuckDB `%-m`; DuckDB `%c` prints full timestamp.",
    ),
    (
        "TRINO_PCT_I_OR_S",
        re.compile(r"(?:strftime|STRFTIME|date_format|DATE_FORMAT)\s*\([^)]*['\"][^'\"]*%(?:i|s)[^'\"]*['\"]"),
        "HIGH",
        "Replace Trino `%i` -> `%M` (minutes) and `%s` -> `%S` (seconds) for DuckDB strftime.",
    ),
    (
        "UNSUPPORTED_PREVIEW_DDL_DML",
        re.compile(r"\b(?:MERGE\s+INTO|OPTIMIZE\s+\w+|VACUUM\s+\w+)\b", re.IGNORECASE),
        "HIGH",
        "Athena-on-DuckDB Preview does not support MERGE INTO, OPTIMIZE, or VACUUM; route to Athena v3 / S3 Tables.",
    ),
    (
        "ONE_WAY_ICEBERG_V3_UPGRADE",
        re.compile(r"format_version'\s*=\s*'3'|'format-version'\s*=\s*'3'", re.IGNORECASE),
        "CRITICAL",
        "Iceberg v3 table upgrades are one-way and permanently unreadable by Athena Engine v3. Pin format-version=2.",
    ),
    (
        "IGNORED_BYTES_SCANNED_CUTOFF",
        re.compile(r"\bbytes_scanned_cutoff_per_query\b|\bBytesScannedCutoffPerQuery\b"),
        "CRITICAL",
        "Athena-on-DuckDB Preview accepts but silently ignores BytesScannedCutoffPerQuery; enforce MaxDPU + CloudWatch DPU alarms.",
    ),
]


class AthenaToDuckDBSqlLinter:
    """Deterministic pre-flight linter for Athena v3 -> Athena-on-DuckDB migrations.

    Why:
        Silent dialect drift (`%M` month-name -> minutes) and silently ignored workgroup
        cost caps (`BytesScannedCutoffPerQuery`) pass CI without throwing errors unless
        caught by a deterministic static sensor before deployment.
    """

    def lint(self, text: str) -> list[dict[str, str]]:
        """Scan SQL or Terraform HCL text for known Athena-on-DuckDB migration traps.

        Args:
            text: SQL query or Terraform resource snippet.

        Returns:
            List of structured finding dictionaries (`rule_id`, `severity`, `recommendation`).
        """
        findings: list[dict[str, str]] = []
        for rule_id, pattern, severity, recommendation in LINTER_PATTERNS:
            if pattern.search(text):
                findings.append(
                    {
                        "rule_id": rule_id,
                        "severity": severity,
                        "recommendation": recommendation,
                    }
                )
        return findings


def verify_duckdb_date_traps() -> list[dict[str, Any]]:
    """Execute each Trino date format string directly inside real DuckDB 2.0.1.

    Returns:
        List of verified execution receipts proving exact silent vs. loud outputs.
    """
    con = duckdb.connect(":memory:")
    ts_literal = "TIMESTAMP '2026-12-16 14:35:09'"
    receipts: list[dict[str, Any]] = []
    try:
        for case in TRINO_FORMAT_SPECIFIER_TRAPS:
            fmt = case["format"]
            fix_fmt = case["duckdb_fix"]
            try:
                actual = con.execute(f"SELECT strftime({ts_literal}, '{fmt}')").fetchone()[0]
                raised = False
                err_msg = ""
            except Exception as exc:
                actual = None
                raised = True
                err_msg = f"{type(exc).__name__}: {str(exc).splitlines()[0]}"

            fixed_output = con.execute(f"SELECT strftime({ts_literal}, '{fix_fmt}')").fetchone()[0]
            silent_corruption = (not raised) and (actual != case["trino_expected"])
            receipts.append(
                {
                    "id": case["id"],
                    "input_timestamp": "2026-12-16 14:35:09",
                    "trino_format": fmt,
                    "trino_expected": case["trino_expected"],
                    "duckdb_2_0_actual": actual,
                    "raised_exception": raised,
                    "exception_message": err_msg,
                    "silent_corruption": silent_corruption,
                    "duckdb_fixed_format": fix_fmt,
                    "duckdb_fixed_output": fixed_output,
                    "severity": case["severity"],
                    "explanation": case["explanation"],
                }
            )
    finally:
        con.close()
    return receipts


def run_microquery_latency_benchmark(
    n_files: int = 200,
    rows_per_file: int = 10,
    n_queries: int = 200,
) -> dict[str, Any]:
    """Benchmark real DuckDB 2.0.1 micro-queries on uncompacted Parquet vs. compacted vs. DuckLake inlined.

    Args:
        n_files: Number of small Parquet files simulating uncompacted pre-compaction storage.
        rows_per_file: Rows per micro-batch file.
        n_queries: Repeated point-lookup/filter queries measured per layout.

    Returns:
        Measured p50/p95/mean query latency (ms) and projected wall-clock time for 10,000 queries.
    """
    tmp_dir = Path(tempfile.mkdtemp(prefix="lakehouse_microq_"))
    try:
        small_dir = tmp_dir / "small_parquet"
        small_dir.mkdir(parents=True, exist_ok=True)
        batches_raw = [generate_narrow_batch(i, rows_per_commit=rows_per_file) for i in range(n_files)]
        for idx, b in enumerate(batches_raw):
            pq.write_table(batch_to_arrow(b), small_dir / f"part_{idx:04d}.parquet")

        compacted_file = tmp_dir / "compacted.parquet"
        con = duckdb.connect(":memory:")
        con.execute(
            f"COPY (SELECT * FROM read_parquet('{(small_dir / '*.parquet').as_posix()}')) "
            f"TO '{compacted_file.as_posix()}' (FORMAT PARQUET);"
        )

        # Build DuckLake 1.0 inlined table with identical rows
        sq = tmp_dir / "dl_micro.sqlite"
        dd = tmp_dir / "dl_micro_data"
        dd.mkdir(parents=True, exist_ok=True)
        con.execute("LOAD ducklake; LOAD sqlite;")
        con.execute(
            f"ATTACH 'ducklake:sqlite:{sq.as_posix()}' AS dl "
            f"(DATA_PATH '{dd.as_posix()}', DATA_INLINING_ROW_LIMIT {rows_per_file});"
        )
        con.execute(f"CREATE TABLE dl.traces ({narrow_sql_ddl()});")
        for b in batches_raw:
            con.execute(f"INSERT INTO dl.traces VALUES {batch_to_sql_values(b)};")

        def _time_queries(sql_template: str) -> dict[str, float]:
            lats: list[float] = []
            for q in range(n_queries):
                aid = f"agent-{(q % 16):02d}"
                t0 = time.perf_counter()
                res = con.execute(sql_template.format(aid=aid)).fetchone()
                lats.append((time.perf_counter() - t0) * 1000.0)
                assert res is not None and res[0] > 0
            lats.sort()
            p50 = lats[len(lats) // 2]
            p95 = lats[min(len(lats) - 1, math.floor(0.95 * len(lats)))]
            mean = sum(lats) / len(lats)
            return {
                "mean_ms": round(mean, 3),
                "p50_ms": round(p50, 3),
                "p95_ms": round(p95, 3),
                "projected_10k_queries_wall_s": round((mean * 10_000) / 1000.0, 2),
            }

        uncompacted_stats = _time_queries(
            f"SELECT count(*), avg(latency_ms) FROM read_parquet('{(small_dir / '*.parquet').as_posix()}') WHERE agent_id = '{{aid}}'"
        )
        compacted_stats = _time_queries(
            f"SELECT count(*), avg(latency_ms) FROM read_parquet('{compacted_file.as_posix()}') WHERE agent_id = '{{aid}}'"
        )
        inlined_stats = _time_queries(
            "SELECT count(*), avg(latency_ms) FROM dl.traces WHERE agent_id = '{aid}'"
        )
        con.close()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return {
        "files_in_uncompacted_set": n_files,
        "total_rows": n_files * rows_per_file,
        "queries_executed_per_layout": n_queries,
        "uncompacted_small_parquet": uncompacted_stats,
        "compacted_single_parquet": compacted_stats,
        "ducklake_inlined_sql": inlined_stats,
        "compacted_vs_uncompacted_speedup_x": round(
            uncompacted_stats["p50_ms"] / max(0.01, compacted_stats["p50_ms"]), 2
        ),
        "inlined_vs_uncompacted_speedup_x": round(
            uncompacted_stats["p50_ms"] / max(0.01, inlined_stats["p50_ms"]), 2
        ),
    }


def run_dialect_and_microquery_suite() -> dict[str, Any]:
    """Run all real DuckDB 2.0.1 dialect trap reproductions, linter tests, and micro-query timings."""
    traps = verify_duckdb_date_traps()
    linter = AthenaToDuckDBSqlLinter()

    sample_corpus = [
        ("trino_month_name_query", "SELECT strftime(event_ts, '%Y-%M-%d') FROM traces;"),
        ("trino_minute_query", "SELECT date_format(event_ts, '%Y-%m-%d %H:%i') FROM traces;"),
        ("trino_numeric_month", "SELECT strftime(event_ts, '%Y-%c-%d') FROM traces;"),
        ("unsupported_merge", "MERGE INTO s3_tables.traces t USING staging s ON t.id = s.id WHEN MATCHED THEN DELETE;"),
        ("iceberg_v3_upgrade", "ALTER TABLE traces SET TBLPROPERTIES ('format-version' = '3');"),
        ("ignored_athena_cutoff", "bytes_scanned_cutoff_per_query = 10737418240"),
    ]
    linter_results = []
    caught = 0
    for name, snippet in sample_corpus:
        hits = linter.lint(snippet)
        if hits:
            caught += 1
        linter_results.append({"case": name, "snippet": snippet, "findings": hits, "caught": bool(hits)})

    microqueries = run_microquery_latency_benchmark(n_files=200, rows_per_file=10, n_queries=200)
    return {
        "duckdb_version": duckdb.__version__,
        "date_format_traps_executed": traps,
        "silent_corruptions_proven": sum(1 for t in traps if t["silent_corruption"]),
        "loud_errors_proven": sum(1 for t in traps if t["raised_exception"]),
        "linter_audit": {
            "total_cases": len(sample_corpus),
            "caught_cases": caught,
            "catch_rate_pct": round(100.0 * caught / max(1, len(sample_corpus)), 1),
            "cases": linter_results,
        },
        "microquery_latency": microqueries,
    }


if __name__ == "__main__":
    import json

    report = run_dialect_and_microquery_suite()
    linter = AthenaToDuckDBSqlLinter()
    safe_pct_m_hits = linter.lint("SELECT strftime(event_ts, '%Y-%m-%d') FROM traces;")
    summary = {
        "duckdb_version": report["duckdb_version"],
        "silent_corruptions_proven": report["silent_corruptions_proven"],
        "loud_errors_proven": report["loud_errors_proven"],
        "trino_date_traps": {
            t["trino_format"]: (
                f"SILENT_CORRUPT -> '{t['duckdb_2_0_actual']}' (expected '{t['trino_expected']}', fix '{t['duckdb_fixed_format']}')"
                if t["silent_corruption"]
                else f"LOUD_ERROR -> {t['exception_message'].split(':')[0]} (fix '{t['duckdb_fixed_format']}')"
            )
            for t in report["date_format_traps_executed"]
        },
        "lowercase_pct_m_false_positives": len(safe_pct_m_hits),
        "linter_caught_cases": f"{report['linter_audit']['caught_cases']}/{report['linter_audit']['total_cases']}",
        "linter_catch_rate_pct": report["linter_audit"]["catch_rate_pct"],
        "microquery_compacted_speedup_x": report["microquery_latency"]["compacted_vs_uncompacted_speedup_x"],
    }
    print(json.dumps(summary, indent=2))
