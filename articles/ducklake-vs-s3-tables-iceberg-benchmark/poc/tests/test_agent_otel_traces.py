#!/usr/bin/env python3
"""Pytest verification suite for the AI Agent OpenTelemetry (`gen_ai.*`) Trace & Eval-Trajectory Lakehouse slice.

Run with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -v articles/ducklake-vs-s3-tables-iceberg-benchmark/poc/tests`.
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

from bench_agent_otel_traces import generate_otel_spans, run_agent_otel_benchmark


def test_otel_span_generator_provider_semantics() -> None:
    """Verify OpenAI/OTel subset semantics vs. Anthropic non-subset semantics on generated spans."""
    spans = generate_otel_spans(total_spans=100)
    assert len(spans) == 100
    openai_warm = [s for s in spans if s["gen_ai_system"] == "openai" and s["gen_ai_usage_cache_read_input_tokens"] > 0]
    anthropic_warm = [s for s in spans if s["gen_ai_system"] == "anthropic" and s["gen_ai_usage_cache_read_input_tokens"] > 0]
    assert len(openai_warm) > 0 and len(anthropic_warm) > 0
    # OpenAI OTel Semconv: cache_read is a strict subset of input_tokens
    assert all(s["gen_ai_usage_input_tokens"] >= s["gen_ai_usage_cache_read_input_tokens"] for s in openai_warm)
    # Anthropic native usage: cache_read is excluded from input_tokens, so input_tokens < cache_read on warm multi-turn spans
    assert any(s["gen_ai_usage_input_tokens"] < s["gen_ai_usage_cache_read_input_tokens"] for s in anthropic_warm)


def test_agent_otel_microbatch_amplification_and_audit_parity() -> None:
    """Verify DuckLake inlining vs. PyIceberg file counts, cached-token double-count bug, and 1M-span FinOps."""
    res = run_agent_otel_benchmark(total_spans=250, batch_sizes=(10, 50, 250), query_iters=5)
    b10 = res["batch_size_sweep"]["10"]
    b250 = res["batch_size_sweep"]["250"]

    # 250 spans @ 10 spans/commit = 25 commits -> 101 PyIceberg files vs 0 -> 1 DuckLake inlined
    assert b10["commits"] == 25
    assert b10["ducklake_inlined"]["pre_flush_files"]["total_files"] == 0
    assert b10["ducklake_inlined"]["post_flush_files"]["parquet_files"] == 1
    assert b10["ducklake_direct_parquet"]["pre_flush_files"]["parquet_files"] == 25
    assert b10["pyiceberg_s3tables"]["object_store"]["total_files"] == 101
    assert b10["oltp_relational_postgres_proxy"]["object_store_files"] == 0

    # Batching to 250 spans/commit collapses PyIceberg to 5 files (1 commit)
    assert b250["commits"] == 1
    assert b250["pyiceberg_s3tables"]["object_store"]["total_files"] == 5

    # Cached-token double-counting audit reproduces pydantic-ai#4364 & langfuse#13571 overbilling
    audit = res["cached_token_audit_receipt"]
    assert audit["openai_double_count_overbill_pct"] > 50.0
    assert audit["openai_true_cache_hit_pct"] > audit["openai_double_counted_apparent_hit_pct"] + 20.0
    assert audit["unmapped_cache_overbill_pct"] > 50.0

    # 1M-span/month FinOps math: DuckLake Inlined on R2 beats uncompacted R2 & Postgres OLTP at 10 spans/commit
    fin10 = res["finops_1m_spans_monthly"]["by_batch_size"]["10"]["stacks_monthly_usd"]
    assert fin10["ducklake_inlined_r2"]["total_usd"] < fin10["s3_tables_athena_duckdb"]["total_usd"]
    assert fin10["s3_tables_athena_duckdb"]["total_usd"] < fin10["s3_glue_15x_athena_v3"]["total_usd"]
    assert fin10["ducklake_inlined_r2"]["total_usd"] < fin10["postgres_oltp_neon"]["total_usd"]


def test_agent_otel_receipt_file_exists_and_valid() -> None:
    """Verify `poc/outputs/agent_otel_lakehouse_results.json` exists and has complete 1,000-span receipts."""
    receipt_path = OUTPUTS_DIR / "agent_otel_lakehouse_results.json"
    assert receipt_path.exists(), f"Missing receipt: {receipt_path}"
    data = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert data["batch_size_sweep"]["10"]["total_spans"] == 1_000
    assert data["batch_size_sweep"]["10"]["pyiceberg_s3tables"]["object_store"]["total_files"] == 401
    assert data["batch_size_sweep"]["10"]["ducklake_inlined"]["pre_flush_files"]["total_files"] == 0
    assert data["batch_size_sweep"]["10"]["ducklake_inlined"]["post_flush_files"]["parquet_files"] == 1
    assert data["finops_1m_spans_monthly"]["spans_per_month"] == 1_000_000
