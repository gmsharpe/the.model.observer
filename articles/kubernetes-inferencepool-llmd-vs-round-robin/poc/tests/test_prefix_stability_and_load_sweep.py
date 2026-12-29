#!/usr/bin/env python3
"""Verification tests for Track 2A (`prompt_cache_key` prefix stability & CI SHA-256 gate)
and Track 2B ($0.00 seeded GuideLLM-style multi-turn SSE TTFT/ITL load-sweep harness).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys

import pytest

POC_DIR = Path(__file__).resolve().parents[1]
APP_DIR = POC_DIR / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from prefix_stability_and_sse_load_sweep import (  # noqa: E402
    canonicalize_mcp_tools,
    derive_prompt_cache_key,
    run_all_extensions,
    run_track2b_guidellm_sse_load_sweep,
    verify_prefix_stability_ci_gate,
)


@pytest.fixture(scope="module")
def extension_bundle() -> dict:
    """Execute Track 2A + Track 2B once per module."""
    return asyncio.run(run_all_extensions(write_outputs=False))


def test_ci_sha256_prefix_gate_catches_all_silent_cache_busters() -> None:
    """Confirm deterministic CI gate passes clean prefixes and blocks all 3 mutations."""
    clean = verify_prefix_stability_ci_gate("clean_canonical_prefix_key", turns=8)
    assert clean.passed is True
    assert clean.first_failing_turn is None
    assert clean.prompt_cache_key_turn1 == clean.prompt_cache_key_final
    assert clean.stable_prefix_sha256_matches == 7

    for broken_posture in (
        "volatile_timestamp_system_prompt",
        "unsorted_mcp_tool_dict",
        "per_turn_hint_prefix_injection",
    ):
        res = verify_prefix_stability_ci_gate(broken_posture, turns=8)
        assert res.passed is False, f"Expected CI gate failure for {broken_posture}"
        assert res.first_failing_turn == 2
        assert res.stable_prefix_sha256_matches == 0

    # Canonical JSON sorting fixes the unsorted MCP tool dictionary immediately
    repaired = verify_prefix_stability_ci_gate(
        "unsorted_mcp_tool_dict", turns=8, enforce_canonical_tools=True
    )
    assert repaired.passed is True
    assert repaired.prompt_cache_key_turn1 == clean.prompt_cache_key_turn1

    # Verify canonicalize_mcp_tools is order-invariant
    t_a = [{"name": "b", "x": 1, "a": 2}, {"name": "a", "z": 9, "m": 3}]
    t_b = [{"m": 3, "name": "a", "z": 9}, {"a": 2, "x": 1, "name": "b"}]
    assert canonicalize_mcp_tools(t_a) == canonicalize_mcp_tools(t_b)
    assert derive_prompt_cache_key("sys", t_a, session_scope="s1") == derive_prompt_cache_key(
        "sys", t_b, session_scope="s1"
    )


def test_live_llmd_epp_prefix_stability_audit_collapse_and_spend(extension_bundle: dict) -> None:
    """Verify application-level prefix drift collapses llm-d EPP hit rate to 0.0%."""
    t2a = extension_bundle["track2a_prefix_stability_audit"]
    postures = t2a["postures"]
    clean = postures["clean_canonical_prefix_key"]

    assert clean["http_200_rate"] == 1.0
    assert clean["prefix_cache_hit_pct"] > 85.0
    assert clean["ci_prefix_gate"]["passed"] is True

    for busted_key in (
        "volatile_timestamp_system_prompt",
        "unsorted_mcp_tool_dict",
        "per_turn_hint_prefix_injection",
    ):
        b = postures[busted_key]
        assert b["http_200_rate"] == 1.0
        assert b["prefix_cache_hit_pct"] == 0.0, f"Expected 0.0% hits for {busted_key}"
        assert b["ttft_ms"]["p95"] > clean["ttft_ms"]["p95"] * 8.0
        assert b["frontier_api_cost_multiplier"] >= 3.0
        assert b["spot_l4_cost_multiplier"] >= 2.0
        assert b["ci_prefix_gate"]["passed"] is False


def test_guidellm_sse_load_sweep_determinism_and_slo_divergence(extension_bundle: dict) -> None:
    """Confirm seeded 50/150/250-VU SSE sweep is reproducible and exposes stuck-stream cliff."""
    t2b = extension_bundle["track2b_guidellm_sse_load_sweep"]
    replay = run_track2b_guidellm_sse_load_sweep()

    # Exact bit-for-bit determinism across runs (ignoring wall_clock_exec_sec)
    assert t2b["tiers"] == replay["tiers"]
    assert t2b["sweep_cost_comparison_usd"]["deterministic_sse_stub_usd"] == 0.0
    assert t2b["sweep_cost_comparison_usd"]["live_frontier_claude_both_variants_usd"] > 50.0

    for tier_key in ("50_vu", "150_vu", "250_vu"):
        c = t2b["tiers"][tier_key]["clean_canonical_prefix_key"]
        b = t2b["tiers"][tier_key]["cache_busted_prefix_drift"]
        assert c["prefix_hit_ratio_pct"] > 75.0
        assert b["prefix_hit_ratio_pct"] == 0.0
        assert b["ttft_ms"]["p95"] > c["ttft_ms"]["p95"] * 3.0
        assert b["itl_ms"]["p95"] > c["itl_ms"]["p95"] * 1.5

    # At 250 VUs, cache-busted prefix drift triggers severe stuck-stream SLO collapse
    c250 = t2b["tiers"]["250_vu"]["clean_canonical_prefix_key"]
    b250 = t2b["tiers"]["250_vu"]["cache_busted_prefix_drift"]
    assert c250["stuck_stream_rate_pct"] < 5.0
    assert b250["stuck_stream_rate_pct"] > 30.0
