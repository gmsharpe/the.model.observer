"""Unit tests verifying deterministic invariants for Audit 2 (Pinterest/Microsoft/Walmart FinOps)."""

from __future__ import annotations

from finops_triad_audit import (
    audit_walmart_bigquery_sql_in_sqlite,
    simulate_microsoft_portfolio_cache_counterfactual,
    simulate_pinterest_shared_pools,
)


def test_pinterest_v2_cuts_escalations_and_exposes_burst_overrun() -> None:
    res = simulate_pinterest_shared_pools()
    assert res["v2_shared_pool_rolling_28d"]["escalation_reduction_pct"] > 70.0
    b20 = next(x for x in res["inflight_concurrency_overrun"] if x["parallel_inflight_calls"] == 20)
    assert b20["post_response_overrun_pct"] > 500.0
    assert b20["preflight_overrun_usd"] == 0.0


def test_microsoft_prompt_cache_erodes_routing_discount() -> None:
    res = simulate_microsoft_portfolio_cache_counterfactual()
    c0 = next(x for x in res["prefix_cache_sweep"] if x["shared_prefix_cache_pct"] == 0)
    c85 = next(x for x in res["prefix_cache_sweep"] if x["shared_prefix_cache_pct"] == 85)
    assert c0["portfolio_savings_vs_uncached_pct"] > 40.0
    assert c85["portfolio_savings_vs_cached_pct"] < c0["portfolio_savings_vs_uncached_pct"]


def test_walmart_cleanup_bug_and_physical_billing_misclassification() -> None:
    res = audit_walmart_bigquery_sql_in_sqlite()
    assert res["walmart_cleanup_script_false_positive_drops"] == 28
    assert res["patched_cleanup_false_positive_drops"] == 0
    assert res["physical_formula_misclassified_scenarios"] >= 5
