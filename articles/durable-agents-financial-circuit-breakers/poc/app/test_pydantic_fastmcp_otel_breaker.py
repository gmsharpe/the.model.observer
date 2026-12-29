#!/usr/bin/env python3
"""Pytest verification suite for PydanticAI v2 Capability, FastMCP v4 Middleware & OTel Double-Counting Fix.

Run on Windows with:
  $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'; python -m pytest articles/durable-agents-financial-circuit-breakers/poc/app/test_pydantic_fastmcp_otel_breaker.py -q
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile

import pytest

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from pydantic_fastmcp_otel_breaker import (
    DurableBudgetCapability,
    normalize_otel_usage,
    run_all_extensions,
    run_legacy_vs_typed_benchmark,
    run_otel_double_counting_experiment,
    unmapped_openinference_cost_usd,
    unnormalized_double_count_cost_usd,
    validate_pydantic_ai_v2_model_route,
)
from run_breaker_bench import CoJournaledBreakerStore


def test_normalize_otel_usage_eliminates_double_counting_and_openinference_drops():
    # Turn 2 of healthy cached run: 4,800 uncached + 40,000 cache_read + 0 cache_write + 610 output
    # OTel semconv reports inclusive gen_ai.usage.input_tokens = 44,800
    otel_span = {
        "gen_ai.system": "anthropic",
        "gen_ai.usage.input_tokens": 44_800,
        "gen_ai.usage.cache_read.input_tokens": 40_000,
        "gen_ai.usage.cache_creation.input_tokens": 0,
        "gen_ai.usage.output_tokens": 610,
    }
    oi_span = {
        "llm.token_count.prompt": 44_800,
        "llm.token_count.prompt_details.cache_read": 40_000,
        "llm.token_count.prompt_details.cache_write": 0,
        "llm.token_count.completion": 610,
    }
    anthropic_span = {
        "input_tokens": 4_800,
        "cache_read_input_tokens": 40_000,
        "cache_creation_input_tokens": 0,
        "output_tokens": 610,
    }

    norm_otel = normalize_otel_usage(otel_span)
    norm_oi = normalize_otel_usage(oi_span)
    norm_anth = normalize_otel_usage(anthropic_span)

    assert norm_otel.uncached_input_tokens == 4_800
    assert norm_otel.cache_read_input_tokens == 40_000
    assert norm_otel.cost_usd() == pytest.approx(norm_oi.cost_usd(), rel=1e-9)
    assert norm_otel.cost_usd() == pytest.approx(norm_anth.cost_usd(), rel=1e-9)

    # Unnormalized pydantic-ai#4364 inflates the cached prefix by +$0.120 on this single turn!
    phantom_double = unnormalized_double_count_cost_usd(otel_span)
    assert phantom_double - norm_otel.cost_usd() == pytest.approx(0.12, abs=1e-6)

    # Unmapped langfuse#13571 inflates the cached prefix by +$0.108 on this single turn (1.0x vs 0.1x)
    phantom_oi = unmapped_openinference_cost_usd(oi_span)
    assert phantom_oi - norm_oi.cost_usd() == pytest.approx(0.108, abs=1e-6)


def test_otel_double_counting_false_trips_while_normalized_4way_completes():
    res = run_otel_double_counting_experiment(cap_usd=0.75)
    modes = res["modes"]

    # True 12-turn spend ($0.64462) is comfortably below the $0.75 cap
    assert res["healthy_12turn_true_usd"] < 0.75

    # Both buggy pipelines FALSE-TRIP prematurely on a healthy cached trajectory!
    assert modes["unnormalized_otel_double_count"]["false_trips"] == 1
    assert modes["unnormalized_otel_double_count"]["turns_completed"] < 12
    assert modes["unnormalized_otel_double_count"]["phantom_delta_12turn_usd"] > 1.40

    assert modes["unmapped_openinference_drop"]["false_trips"] == 1
    assert modes["unmapped_openinference_drop"]["turns_completed"] < 12
    assert modes["unmapped_openinference_drop"]["phantom_delta_12turn_usd"] > 1.00

    # Normalized 4-way accounting completes all 12 turns with 0 false trips & $0.000000 drift!
    for ok_key in ("normalized_4way_otel", "normalized_4way_openinference"):
        assert modes[ok_key]["false_trips"] == 0
        assert modes[ok_key]["turns_completed"] == 12
        assert modes[ok_key]["phantom_delta_12turn_usd"] == 0.0

    # CI prefix-hash drift gate catches both timestamp injection and tool-array mutation
    assert res["ci_prefix_drift_gate"]["all_drift_checks_passed"] is True


def test_pydantic_ai_v2_openai_responses_switch_guard():
    bare = validate_pydantic_ai_v2_model_route("openai:gpt-4.1-mini")
    assert bare.silent_v2_switch_detected is True
    assert bare.recommended_spec == "openai-chat:gpt-4.1-mini"

    pinned = validate_pydantic_ai_v2_model_route("openai-chat:gpt-4.1-mini")
    assert pinned.silent_v2_switch_detected is False

    with tempfile.TemporaryDirectory() as tmp:
        store = CoJournaledBreakerStore(Path(tmp) / "cap.db")
        with pytest.raises(ValueError, match="Responses API"):
            DurableBudgetCapability(store=store, cap_usd=0.50, model_spec="openai:gpt-4.1-mini")
        store.close()


def test_legacy_regex_urllib_vs_typed_fastmcp_middleware_and_httpx_pooling():
    fw = run_legacy_vs_typed_benchmark(n_calls=24)

    # Legacy regex silently truncates queries containing nested parentheses (4/24 failures -> 83.3% parity)
    assert fw["legacy_regex_urllib"]["regex_truncation_failures"] == 4
    assert fw["legacy_regex_urllib"]["exact_parity_pct"] < 90.0
    assert fw["legacy_regex_urllib"]["tcp_connections_opened"] == 24

    # Typed PydanticAI v2 Capability + FastMCP on_call_tool middleware + pooled httpx hits 100% parity & 1 socket
    typed = fw["typed_pydantic_fastmcp_httpx"]
    assert typed["exact_parity_pct"] == 100.0
    assert typed["tcp_connections_opened"] <= 2
    assert typed["middleware_short_circuit_blocked"] is True
    assert typed["middleware_tool_body_skipped_on_trip"] is True
    assert fw["comparison"]["tcp_connections_saved_pct"] >= 90.0


def test_end_to_end_extension_receipt_written():
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "pydantic_fastmcp_otel_receipt.json"
        rec = run_all_extensions(cap_usd=0.75, n_calls=12, output_path=out)
        assert out.exists()
        assert rec["api_cost_usd"] == 0.0
        assert rec["otel_cached_token_accounting"]["modes"]["normalized_4way_otel"]["false_trips"] == 0
        assert rec["middleware_and_pooling_benchmark"]["typed_pydantic_fastmcp_httpx"]["exact_parity_pct"] == 100.0
