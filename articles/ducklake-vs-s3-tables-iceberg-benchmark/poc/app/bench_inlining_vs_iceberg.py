#!/usr/bin/env python3
"""Small-commit metadata amplification benchmark: DuckLake 1.0 vs. PyIceberg 0.12 vs. Raw Parquet.

Executes real micro-commits (`500` default, `10` rows/commit = `5,000` agent-trace rows)
on DuckDB 2.0.1 (`ducklake` extension over SQLite catalog, inlining ON vs. OFF),
PyIceberg 0.12.0 (`SqlCatalog` + local filesystem warehouse), and raw DuckDB Parquet.
Records exact object-store file counts, metadata-vs-data byte amplification, p50/p95/p99
commit latency, and pre- vs. post-compaction analytical query latency.
"""

from __future__ import annotations

import math
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
from typing import Any

import duckdb
import pyarrow.parquet as pq
from pyiceberg.catalog.sql import SqlCatalog

from workloads import batch_to_arrow, batch_to_sql_values, generate_narrow_batch, narrow_arrow_schema, narrow_sql_ddl


def _percentile(sorted_vals: list[float], pct: float) -> float:
    """Return linear-interpolated percentile from a pre-sorted list of floats.

    Args:
        sorted_vals: Non-empty ascending list of latency values (ms).
        pct: Percentile in [0.0, 100.0].

    Returns:
        Percentile value rounded to 3 decimal places.
    """
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return round(sorted_vals[int(k)], 3)
    val = sorted_vals[lo] + (k - lo) * (sorted_vals[hi] - sorted_vals[lo])
    return round(val, 3)


def _summarize_latencies(latencies_ms: list[float]) -> dict[str, float]:
    """Summarize commit latency samples into p50, p95, p99, mean, and max (ms)."""
    s = sorted(latencies_ms)
    return {
        "mean_ms": round(sum(s) / max(1, len(s)), 3),
        "p50_ms": _percentile(s, 50.0),
        "p95_ms": _percentile(s, 95.0),
        "p99_ms": _percentile(s, 99.0),
        "max_ms": round(s[-1], 3) if s else 0.0,
    }


def _inventory_files(root: Path) -> dict[str, Any]:
    """Walk an object-store directory and partition file counts & bytes by extension.

    Why:
        Iceberg commits emit 4 distinct object types (`.parquet`, manifest `.avro`,
        manifest-list `.avro`, and `.metadata.json`). Separating data vs. metadata bytes
        exposes the exact metadata amplification multiplier per commit.

    Args:
        root: Local warehouse or data directory representing an S3/R2 bucket prefix.

    Returns:
        Dictionary of file counts and byte totals broken down by object type.
    """
    if not root.exists():
        return {
            "total_files": 0,
            "parquet_files": 0,
            "manifest_avro_files": 0,
            "metadata_json_files": 0,
            "total_bytes": 0,
            "parquet_bytes": 0,
            "metadata_bytes": 0,
            "largest_metadata_json_bytes": 0,
        }
    parquet_n = avro_n = meta_json_n = 0
    parquet_b = meta_b = max_meta_json_b = 0
    for fpath in root.rglob("*"):
        if not fpath.is_file():
            continue
        sz = fpath.stat().st_size
        name = fpath.name.lower()
        if name.endswith(".parquet"):
            parquet_n += 1
            parquet_b += sz
        elif name.endswith(".avro"):
            avro_n += 1
            meta_b += sz
        elif name.endswith(".metadata.json") or name.endswith(".json"):
            meta_json_n += 1
            meta_b += sz
            if sz > max_meta_json_b:
                max_meta_json_b = sz
    return {
        "total_files": parquet_n + avro_n + meta_json_n,
        "parquet_files": parquet_n,
        "manifest_avro_files": avro_n,
        "metadata_json_files": meta_json_n,
        "total_bytes": parquet_b + meta_b,
        "parquet_bytes": parquet_b,
        "metadata_bytes": meta_b,
        "largest_metadata_json_bytes": max_meta_json_b,
    }


def _inspect_ducklake_sqlite(sqlite_path: Path) -> dict[str, int]:
    """Read DuckLake catalog table counts directly from its SQLite metadata file."""
    scon = sqlite3.connect(str(sqlite_path))
    try:
        tables = {r[0] for r in scon.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        snapshots = scon.execute("SELECT count(*) FROM ducklake_snapshot").fetchone()[0] if "ducklake_snapshot" in tables else 0
        data_files = scon.execute("SELECT count(*) FROM ducklake_data_file").fetchone()[0] if "ducklake_data_file" in tables else 0
        col_stats = (
            scon.execute("SELECT count(*) FROM ducklake_file_column_stats").fetchone()[0]
            if "ducklake_file_column_stats" in tables
            else 0
        )
        inlined_rows = 0
        for tbl in tables:
            if tbl.startswith("ducklake_inlined_data_") and tbl != "ducklake_inlined_data_tables":
                inlined_rows += scon.execute(f'SELECT count(*) FROM "{tbl}"').fetchone()[0]
    finally:
        scon.close()
    return {
        "catalog_bytes": sqlite_path.stat().st_size,
        "snapshots": int(snapshots),
        "catalog_data_file_rows": int(data_files),
        "catalog_column_stat_rows": int(col_stats),
        "inlined_rows_remaining": int(inlined_rows),
    }


def _run_ducklake_variant(
    work_dir: Path,
    batches_sql: list[str],
    inlining_row_limit: int,
) -> dict[str, Any]:
    """Execute micro-commits on real DuckDB 2.0.1 + DuckLake 1.0 with SQLite catalog.

    Args:
        work_dir: Isolated temporary directory for this engine run.
        batches_sql: Pre-formatted SQL `VALUES` strings (1 per commit).
        inlining_row_limit: `DATA_INLINING_ROW_LIMIT` (`10` = inlining ON, `0` = OFF).

    Returns:
        Structured benchmark receipt covering pre-flush and post-flush storage & latency.
    """
    sq_path = work_dir / f"ducklake_limit_{inlining_row_limit}.sqlite"
    data_dir = work_dir / f"ducklake_limit_{inlining_row_limit}_data"
    data_dir.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(":memory:")
    con.execute("LOAD ducklake; LOAD sqlite;")
    con.execute(
        f"ATTACH 'ducklake:sqlite:{sq_path.as_posix()}' AS dl "
        f"(DATA_PATH '{data_dir.as_posix()}', DATA_INLINING_ROW_LIMIT {inlining_row_limit});"
    )
    con.execute(f"CREATE TABLE dl.traces ({narrow_sql_ddl()});")

    commit_lats_ms: list[float] = []
    t_wall0 = time.perf_counter()
    for vals in batches_sql:
        t0 = time.perf_counter()
        con.execute(f"INSERT INTO dl.traces VALUES {vals};")
        commit_lats_ms.append((time.perf_counter() - t0) * 1000.0)
    total_write_s = time.perf_counter() - t_wall0

    # Measure analytical aggregation BEFORE flushing inlined rows
    t_q0 = time.perf_counter()
    agg_pre = con.execute(
        "SELECT tool_name, count(*), avg(latency_ms) FROM dl.traces GROUP BY tool_name ORDER BY tool_name"
    ).fetchall()
    query_pre_ms = (time.perf_counter() - t_q0) * 1000.0
    total_rows = sum(r[1] for r in agg_pre)

    pre_inv = _inventory_files(data_dir)
    con.close()
    pre_meta = _inspect_ducklake_sqlite(sq_path)

    # Flush inlined data into compacted Parquet when inlining was enabled
    flush_ms = 0.0
    post_inv = pre_inv
    post_meta = pre_meta
    query_post_ms = query_pre_ms
    if inlining_row_limit > 0:
        con2 = duckdb.connect(":memory:")
        con2.execute("LOAD ducklake; LOAD sqlite;")
        con2.execute(
            f"ATTACH 'ducklake:sqlite:{sq_path.as_posix()}' AS dl "
            f"(DATA_PATH '{data_dir.as_posix()}', DATA_INLINING_ROW_LIMIT {inlining_row_limit});"
        )
        tf0 = time.perf_counter()
        con2.execute("CALL ducklake_flush_inlined_data('dl');")
        flush_ms = (time.perf_counter() - tf0) * 1000.0
        tq1 = time.perf_counter()
        agg_post = con2.execute(
            "SELECT tool_name, count(*), avg(latency_ms) FROM dl.traces GROUP BY tool_name ORDER BY tool_name"
        ).fetchall()
        query_post_ms = (time.perf_counter() - tq1) * 1000.0
        assert sum(r[1] for r in agg_post) == total_rows
        con2.close()
        post_inv = _inventory_files(data_dir)
        post_meta = _inspect_ducklake_sqlite(sq_path)

    n_commits = len(batches_sql)
    return {
        "engine": f"ducklake_1_0_inlining_{'on' if inlining_row_limit > 0 else 'off'}",
        "inlining_row_limit": inlining_row_limit,
        "commits": n_commits,
        "rows_written": total_rows,
        "total_write_s": round(total_write_s, 3),
        "commits_per_sec": round(n_commits / max(1e-6, total_write_s), 2),
        "commit_latency": _summarize_latencies(commit_lats_ms),
        "query_agg_pre_flush_ms": round(query_pre_ms, 3),
        "flush_inlined_ms": round(flush_ms, 3),
        "query_agg_post_flush_ms": round(query_post_ms, 3),
        "pre_flush_object_store": pre_inv,
        "post_flush_object_store": post_inv,
        "pre_flush_catalog": pre_meta,
        "post_flush_catalog": post_meta,
        "object_puts_per_commit_pre_flush": round(pre_inv["total_files"] / max(1, n_commits), 3),
    }


def _run_pyiceberg_variant(work_dir: Path, batches_arrow: list[Any]) -> dict[str, Any]:
    """Execute micro-commits on real PyIceberg 0.12.0 (`SqlCatalog` + local warehouse).

    Why:
        On Windows, PyIceberg's `PyArrowFileIO` rejects `file:///C:/...` with `WinError 123`
        because PyArrow receives a leading slash `'/C:/...'`. Passing the POSIX path directly
        (`warehouse = wh_dir.as_posix()`) works cleanly across Windows and Linux.

    Args:
        work_dir: Isolated temporary directory.
        batches_arrow: Pre-built PyArrow tables (1 per commit).

    Returns:
        Structured receipt with exact Parquet + Avro + metadata.json amplification and
        pre-compaction vs. simulated post-compaction query latency.
    """
    db_path = work_dir / "pyiceberg_catalog.db"
    wh_dir = work_dir / "iceberg_warehouse"
    wh_dir.mkdir(parents=True, exist_ok=True)

    cat = SqlCatalog(
        "local_iceberg",
        **{
            "uri": f"sqlite:///{db_path.as_posix()}",
            "warehouse": wh_dir.as_posix(),
        },
    )
    cat.create_namespace("agent_lake")
    tbl = cat.create_table("agent_lake.traces", schema=narrow_arrow_schema())

    commit_lats_ms: list[float] = []
    t_wall0 = time.perf_counter()
    for batch in batches_arrow:
        t0 = time.perf_counter()
        tbl.append(batch)
        commit_lats_ms.append((time.perf_counter() - t0) * 1000.0)
    total_write_s = time.perf_counter() - t_wall0

    inv = _inventory_files(wh_dir)
    # Query uncompacted Iceberg data files via DuckDB 2.0.1 (models pre-compaction ~2.9h S3 Tables window)
    data_glob = (wh_dir / "agent_lake" / "traces" / "data" / "*.parquet").as_posix()
    con = duckdb.connect(":memory:")
    t_q0 = time.perf_counter()
    agg_pre = con.execute(
        f"SELECT tool_name, count(*), avg(latency_ms) FROM read_parquet('{data_glob}') GROUP BY tool_name ORDER BY tool_name"
    ).fetchall()
    query_pre_ms = (time.perf_counter() - t_q0) * 1000.0
    total_rows = sum(r[1] for r in agg_pre)

    # Simulate post-compaction S3 Tables bin-pack (1 compacted Parquet file)
    compacted_path = work_dir / "iceberg_compacted.parquet"
    t_cmp0 = time.perf_counter()
    con.execute(f"COPY (SELECT * FROM read_parquet('{data_glob}')) TO '{compacted_path.as_posix()}' (FORMAT PARQUET);")
    compaction_ms = (time.perf_counter() - t_cmp0) * 1000.0
    t_q1 = time.perf_counter()
    agg_post = con.execute(
        f"SELECT tool_name, count(*), avg(latency_ms) FROM read_parquet('{compacted_path.as_posix()}') GROUP BY tool_name ORDER BY tool_name"
    ).fetchall()
    query_post_ms = (time.perf_counter() - t_q1) * 1000.0
    assert sum(r[1] for r in agg_post) == total_rows
    con.close()

    n_commits = len(batches_arrow)
    return {
        "engine": "pyiceberg_0_12_sql_catalog",
        "commits": n_commits,
        "rows_written": total_rows,
        "total_write_s": round(total_write_s, 3),
        "commits_per_sec": round(n_commits / max(1e-6, total_write_s), 2),
        "commit_latency": _summarize_latencies(commit_lats_ms),
        "query_agg_uncompacted_ms": round(query_pre_ms, 3),
        "compaction_rewrite_ms": round(compaction_ms, 3),
        "query_agg_compacted_ms": round(query_post_ms, 3),
        "compacted_parquet_bytes": compacted_path.stat().st_size,
        "object_store": inv,
        "catalog_sqlite_bytes": db_path.stat().st_size,
        "object_puts_per_commit": round(inv["total_files"] / max(1, n_commits), 3),
        "metadata_to_data_byte_ratio": round(inv["metadata_bytes"] / max(1, inv["parquet_bytes"]), 2),
    }


def _run_raw_parquet_variant(work_dir: Path, batches_arrow: list[Any]) -> dict[str, Any]:
    """Write one uncompacted Parquet file per commit with zero ACID catalog (baseline)."""
    raw_dir = work_dir / "raw_parquet"
    raw_dir.mkdir(parents=True, exist_ok=True)

    commit_lats_ms: list[float] = []
    t_wall0 = time.perf_counter()
    for idx, batch in enumerate(batches_arrow):
        t0 = time.perf_counter()
        pq.write_table(batch, raw_dir / f"batch_{idx:05d}.parquet")
        commit_lats_ms.append((time.perf_counter() - t0) * 1000.0)
    total_write_s = time.perf_counter() - t_wall0

    inv = _inventory_files(raw_dir)
    con = duckdb.connect(":memory:")
    t_q0 = time.perf_counter()
    agg = con.execute(
        f"SELECT tool_name, count(*), avg(latency_ms) FROM read_parquet('{(raw_dir / '*.parquet').as_posix()}') GROUP BY tool_name"
    ).fetchall()
    query_ms = (time.perf_counter() - t_q0) * 1000.0
    total_rows = sum(r[1] for r in agg)
    con.close()

    n_commits = len(batches_arrow)
    return {
        "engine": "raw_parquet_no_catalog",
        "commits": n_commits,
        "rows_written": total_rows,
        "total_write_s": round(total_write_s, 3),
        "commits_per_sec": round(n_commits / max(1e-6, total_write_s), 2),
        "commit_latency": _summarize_latencies(commit_lats_ms),
        "query_agg_uncompacted_ms": round(query_ms, 3),
        "object_store": inv,
        "object_puts_per_commit": round(inv["total_files"] / max(1, n_commits), 3),
    }


def run_small_commit_benchmark(n_commits: int = 500, rows_per_commit: int = 10) -> dict[str, Any]:
    """Run the full 4-engine small-commit amplification benchmark and clean up temp files.

    Args:
        n_commits: Number of sequential micro-commits (default `500` -> `5,000` rows).
        rows_per_commit: Rows inserted per commit (default `10`, matching DuckLake's default inlining cap).

    Returns:
        JSON-serializable benchmark report with exact ratios and measured receipts.
    """
    batches_raw = [generate_narrow_batch(i, rows_per_commit=rows_per_commit) for i in range(n_commits)]
    batches_sql = [batch_to_sql_values(b) for b in batches_raw]
    batches_arrow = [batch_to_arrow(b) for b in batches_raw]

    tmp_dir = Path(tempfile.mkdtemp(prefix="lakehouse_small_commit_"))
    try:
        dl_on = _run_ducklake_variant(tmp_dir, batches_sql, inlining_row_limit=rows_per_commit)
        dl_off = _run_ducklake_variant(tmp_dir, batches_sql, inlining_row_limit=0)
        iceberg = _run_pyiceberg_variant(tmp_dir, batches_arrow)
        raw_pq = _run_raw_parquet_variant(tmp_dir, batches_arrow)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    ice_files = iceberg["object_store"]["total_files"]
    dl_on_pre_files = dl_on["pre_flush_object_store"]["total_files"]
    dl_on_post_files = dl_on["post_flush_object_store"]["total_files"]
    dl_off_files = dl_off["pre_flush_object_store"]["total_files"]

    return {
        "benchmark": "small_commit_metadata_amplification",
        "commits": n_commits,
        "rows_per_commit": rows_per_commit,
        "total_rows": n_commits * rows_per_commit,
        "engines": {
            "ducklake_inlined": dl_on,
            "ducklake_no_inlining": dl_off,
            "pyiceberg_sqlite": iceberg,
            "raw_parquet": raw_pq,
        },
        "headline_ratios": {
            "pyiceberg_total_files": ice_files,
            "ducklake_inlined_pre_flush_files": dl_on_pre_files,
            "ducklake_inlined_post_flush_files": dl_on_post_files,
            "ducklake_no_inlining_files": dl_off_files,
            "iceberg_vs_ducklake_post_flush_file_reduction_x": round(ice_files / max(1, dl_on_post_files), 1),
            "iceberg_vs_ducklake_no_inlining_file_ratio_x": round(ice_files / max(1, dl_off_files), 2),
            "iceberg_metadata_to_data_byte_ratio_x": iceberg["metadata_to_data_byte_ratio"],
            "iceberg_largest_metadata_json_kb": round(iceberg["object_store"]["largest_metadata_json_bytes"] / 1024.0, 1),
            "ducklake_vs_iceberg_p95_commit_speedup_x": round(
                iceberg["commit_latency"]["p95_ms"] / max(0.01, dl_on["commit_latency"]["p95_ms"]), 2
            ),
            "compaction_query_speedup_x": round(
                iceberg["query_agg_uncompacted_ms"] / max(0.01, iceberg["query_agg_compacted_ms"]), 2
            ),
        },
    }


if __name__ == "__main__":
    import json

    report = run_small_commit_benchmark(n_commits=500, rows_per_commit=10)
    print(json.dumps(report["headline_ratios"], indent=2))
