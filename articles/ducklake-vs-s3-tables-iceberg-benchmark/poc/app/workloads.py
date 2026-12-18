#!/usr/bin/env python3
"""Deterministic synthetic agent-telemetry payload generators.

Generates repeatable narrow (10-column) and wide (64 / 320-column) agent-trace batches
so every lakehouse engine (DuckLake 1.0, PyIceberg 0.12, and raw Parquet) ingests
identical schemas, value distributions, and commit sizes during $0.00 local replay.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import random
from typing import Any

import pyarrow as pa

NARROW_COLUMNS: list[tuple[str, str, pa.DataType]] = [
    ("event_id", "BIGINT", pa.int64()),
    ("commit_seq", "BIGINT", pa.int64()),
    ("agent_id", "VARCHAR", pa.string()),
    ("branch_id", "VARCHAR", pa.string()),
    ("tool_name", "VARCHAR", pa.string()),
    ("status", "VARCHAR", pa.string()),
    ("tokens_in", "INTEGER", pa.int32()),
    ("tokens_out", "INTEGER", pa.int32()),
    ("latency_ms", "DOUBLE", pa.float64()),
    ("event_ts", "TIMESTAMP", pa.timestamp("us")),
]

TOOLS = ("sql_query", "branch_fork", "file_read", "pytest_run", "schema_diff", "s3_flush")
STATUSES = ("ok", "ok", "ok", "ok", "retry", "timeout")


def narrow_arrow_schema() -> pa.Schema:
    """Return the canonical 10-column PyArrow schema for agent-trace micro-batches.

    Returns:
        PyArrow Schema matching `NARROW_COLUMNS` for zero-drift Iceberg/Parquet writes.
    """
    return pa.schema([(name, pa_type) for name, _, pa_type in NARROW_COLUMNS])


def narrow_sql_ddl() -> str:
    """Return the SQL column definition list for DuckLake/DuckDB narrow trace tables.

    Returns:
        Comma-separated SQL `column TYPE` clause matching `NARROW_COLUMNS`.
    """
    return ", ".join(f"{name} {sql_type}" for name, sql_type, _ in NARROW_COLUMNS)


def generate_narrow_batch(commit_seq: int, rows_per_commit: int = 10, seed: int = 42) -> list[dict[str, Any]]:
    """Generate one deterministic micro-batch of 10-column agent telemetry rows.

    Why:
        AI agents emit spiky 5-to-20 row telemetry bursts after each tool call. Keeping
        batches deterministic lets us isolate storage/catalog amplification cleanly.

    Args:
        commit_seq: Zero-based commit sequence number.
        rows_per_commit: Number of rows appended in this single ACID commit.
        seed: Base PRNG seed combined with `commit_seq`.

    Returns:
        List of row dictionaries ready for DuckDB/DuckLake or PyArrow conversion.
    """
    rng = random.Random(seed * 100_003 + commit_seq)
    base_ts = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc).replace(tzinfo=None)
    rows: list[dict[str, Any]] = []
    for offset in range(rows_per_commit):
        eid = commit_seq * rows_per_commit + offset + 1
        rows.append(
            {
                "event_id": eid,
                "commit_seq": commit_seq,
                "agent_id": f"agent-{(eid % 16):02d}",
                "branch_id": f"pr-branch-{(eid % 50):03d}",
                "tool_name": TOOLS[rng.randrange(len(TOOLS))],
                "status": STATUSES[rng.randrange(len(STATUSES))],
                "tokens_in": rng.randint(180, 4200),
                "tokens_out": rng.randint(25, 950),
                "latency_ms": round(rng.uniform(8.5, 480.0), 2),
                "event_ts": base_ts + timedelta(seconds=eid),
            }
        )
    return rows


def batch_to_arrow(rows: list[dict[str, Any]]) -> pa.Table:
    """Convert a list of narrow telemetry row dicts into a typed PyArrow Table.

    Args:
        rows: Row dictionaries produced by `generate_narrow_batch`.

    Returns:
        Strongly typed `pyarrow.Table` conforming to `narrow_arrow_schema()`.
    """
    cols = {name: [r[name] for r in rows] for name, _, _ in NARROW_COLUMNS}
    return pa.table(cols, schema=narrow_arrow_schema())


def batch_to_sql_values(rows: list[dict[str, Any]]) -> str:
    """Format narrow telemetry rows as a SQL `VALUES (...)` tuple list for DuckLake.

    Args:
        rows: Row dictionaries produced by `generate_narrow_batch`.

    Returns:
        Multi-row SQL tuple literal suitable for `INSERT INTO tbl VALUES ...`.
    """
    tuples: list[str] = []
    for r in rows:
        ts_str = r["event_ts"].strftime("%Y-%m-%d %H:%M:%S")
        tuples.append(
            f"({r['event_id']}, {r['commit_seq']}, '{r['agent_id']}', '{r['branch_id']}', "
            f"'{r['tool_name']}', '{r['status']}', {r['tokens_in']}, {r['tokens_out']}, "
            f"{r['latency_ms']}, TIMESTAMP '{ts_str}')"
        )
    return ", ".join(tuples)
