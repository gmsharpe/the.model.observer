"""Unit tests verifying deterministic invariants for calibrated semantic routing and AIMD/SCRAM shedding."""

from __future__ import annotations

from calibrated_routing_and_scram_audit import (
    simulate_aimd_scram_fanout,
    simulate_calibrated_semantic_routing,
)


def test_platt_and_isotonic_calibration_fix_cosine_misfire() -> None:
    res = simulate_calibrated_semantic_routing()
    ece = res["calibration_ece"]
    assert ece["raw_cosine_complex_ece"] > 0.30
    assert ece["platt_calibrated_complex_ece"] < 0.03
    assert ece["isotonic_pava_complex_ece"] < 0.03
    assert ece["platt_calibrated_safety_ece"] < 0.03
    assert ece["isotonic_pava_safety_ece"] < 0.03

    by_id = {s["strategy_id"]: s for s in res["strategies_1m_requests"]}
    raw = by_id["raw_cosine_080"]
    cal = by_id["calibrated_fastembed_nano"]
    nemo = by_id["nemo_guardrails_0250"]
    azure = by_id["azure_prompt_shields"]

    # Calibrated FastEmbed + nano beats raw 0.80 cosine on cost, OR-Bench false refusals, and accuracy
    assert cal["total_cost_1m_usd"] < raw["total_cost_1m_usd"] * 0.55
    assert cal["or_bench_false_refusal_pct"] < 5.0
    assert raw["or_bench_false_refusal_pct"] > 25.0
    assert cal["routing_accuracy_pct"] > raw["routing_accuracy_pct"] + 20.0
    assert cal["total_cost_1m_usd"] < nemo["total_cost_1m_usd"]
    assert cal["total_cost_1m_usd"] < azure["total_cost_1m_usd"]


def test_aimd_scram_prevents_db_starvation_and_budget_overrun_at_500_vus() -> None:
    res = simulate_aimd_scram_fanout()
    assert res["peak_virtual_users"] == 500
    st = res["static_post_response_limiter"]
    ad = res["redis_lua_aimd_scram"]

    # Static post-response limiter collapses TTFT, starves DB pool, and overshoots burst budget
    assert st["p95_ttft_ms"] > 2500.0
    assert st["db_pool_starvation_timeouts"] > 0
    assert st["budget_overrun_usd"] > 0.0

    # Atomic Redis Lua + AIMD/SCRAM holds 0 timeouts, 0 budget overrun, and crisp p95 TTFT
    assert ad["db_pool_starvation_timeouts"] == 0
    assert ad["budget_overrun_usd"] == 0.0
    assert ad["shed_503_retry_after_count"] > 0
    assert ad["p95_ttft_ms"] < 650.0
    assert ad["slo_compliance_pct"] > 95.0
    assert res["p95_ttft_reduction_pct"] > 80.0
