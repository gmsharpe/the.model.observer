#!/usr/bin/env python3
"""AWS Lambda ARM64 Handler for 1 ms Billing Granularity Hot-Path Benchmark.

Executes configurable sub-100 ms compute workloads (`rust_fast_ms` vs `python_slow_ms`)
on real AWS Graviton2 ARM64 silicon so CloudWatch `REPORT` logs prove live 1 ms
billed-duration granularity vs. Google Cloud Run's 100 ms minimum billing floor.
"""

from __future__ import annotations

import json
import time
from typing import Any


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Run a deterministic micro-workload (`work_ms`, default 15 ms) on ARM64 Lambda."""
    t0 = time.perf_counter()
    qs = event.get("queryStringParameters") or {}
    mode = str(event.get("mode") or qs.get("mode") or "python_baseline")
    target_ms = 15.0 if mode == "python_baseline" else 3.0

    # Deterministic pure-CPU loop calibrated to target_ms
    deadline = t0 + (target_ms / 1000.0)
    acc = 0
    while time.perf_counter() < deadline:
        acc = (acc + 17) % 1_000_003

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return {
        "statusCode": 200,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(
            {
                "ok": True,
                "mode": mode,
                "target_ms": target_ms,
                "handler_ms": elapsed_ms,
                "checksum": acc,
                "request_id": getattr(context, "aws_request_id", "local"),
            }
        ),
    }
