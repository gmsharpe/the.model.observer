"""Deterministic pytest invariants for 500-VU SSE AIMD/SCRAM admission & calibrated nano-tier reservation."""

from __future__ import annotations

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from sse_aimd_scram_admission import (  # noqa: E402
    AimdGradientController,
    AtomicDualGate,
    BURST_BUDGET_CAP_USD,
    POD_RSS_LIMIT_MB,
    SLO_P95_TTFT_MS,
    generate_calibrated_workload,
    run_sse_aimd_scram_benchmark,
)


def test_unbounded_post_response_breaks_pool_rss_ttft_and_budget_at_500vu() -> None:
    receipt = run_sse_aimd_scram_benchmark()
    vu500 = next(
        r
        for r in receipt["results"]
        if r["concurrent_vus"] == 500 and r["strategy"] == "unbounded_post_response"
    )
    assert vu500["db_pool_timeouts"] > 300
    assert vu500["peak_pod_rss_mb"] > POD_RSS_LIMIT_MB
    assert vu500["oom_cascade_risk"] is True
    assert vu500["p95_ttft_ms"] > SLO_P95_TTFT_MS
    assert vu500["slo_ttft_met"] is False
    assert vu500["budget_overrun_usd"] > 100.0
    assert vu500["budget_overrun_pct"] > 300.0


def test_static_and_adaptive_gates_hold_zero_db_timeouts_zero_overrun_and_slo_ttft() -> None:
    receipt = run_sse_aimd_scram_benchmark()
    for strategy in ("static_preflight_budget_and_slots", "adaptive_aimd_scram_nano_routing"):
        for vu in (50, 250, 500):
            row = next(
                r for r in receipt["results"] if r["concurrent_vus"] == vu and r["strategy"] == strategy
            )
            assert row["db_pool_timeouts"] == 0
            assert row["budget_overrun_usd"] == 0.0
            assert row["actual_spent_usd"] <= BURST_BUDGET_CAP_USD
            assert row["peak_pod_rss_mb"] < POD_RSS_LIMIT_MB
            assert row["oom_cascade_risk"] is False
            assert row["p95_ttft_ms"] <= SLO_P95_TTFT_MS
            assert row["slo_ttft_met"] is True
            if row["shed_requests"] > 0:
                assert row["fast_shed_p95_ms"] < 5.0


def test_calibrated_nano_routing_multiplies_admitted_throughput_per_dollar() -> None:
    receipt = run_sse_aimd_scram_benchmark()
    summary = receipt["summary_500vu"]
    vu500_adaptive = next(
        r
        for r in receipt["results"]
        if r["concurrent_vus"] == 500 and r["strategy"] == "adaptive_aimd_scram_nano_routing"
    )
    assert summary["static_admitted_streams"] == 19
    assert summary["adaptive_admitted_streams"] >= 45
    assert summary["admitted_streams_multiplier_vs_static"] >= 2.3
    assert summary["throughput_per_dollar_multiplier_vs_static"] >= 3.5
    assert vu500_adaptive["shed_breakdown"]["HTTP_503_SCRAM_SLOT_LIMIT"] > 400
    assert summary["adaptive_db_pool_timeouts"] == 0
    assert summary["adaptive_budget_overrun_usd"] == 0.0


def test_atomic_dual_gate_enforces_slots_budget_and_lease_ttl_sweep() -> None:
    gate = AtomicDualGate(cap_cents=450, initial_slot_limit=2)
    t0 = 1_700_000_000.0

    ok1, r1, _ = gate.try_admit("s1", est_cents=185, now_s=t0, ttl_s=60.0)
    ok2, r2, _ = gate.try_admit("s2", est_cents=185, now_s=t0, ttl_s=60.0)
    ok3, r3, _ = gate.try_admit("s3", est_cents=8, now_s=t0, ttl_s=60.0)

    assert (ok1, r1) == (True, "ADMITTED")
    assert (ok2, r2) == (True, "ADMITTED")
    assert (ok3, r3) == (False, "HTTP_503_SCRAM_SLOT_LIMIT")

    # Simulate crashed workers past lease TTL: expired holds sweep cleanly
    st_after_ttl = gate.state(now_s=t0 + 61.0)
    assert st_after_ttl["active_sse_slots"] == 0
    assert st_after_ttl["held_cents"] == 0
    assert st_after_ttl["available_cents"] == 450


def test_aimd_controller_backs_off_multiplicatively_and_recovers_additively() -> None:
    ctrl = AimdGradientController(initial_limit=52, min_limit=16, max_limit=72)
    # Latency spike near SLO forces multiplicative decrease
    reduced = ctrl.update(observed_p95_ttft_ms=1150.0, pod_rss_ratio=0.50)
    assert reduced == 39
    # High pod RSS forces further multiplicative decrease
    reduced_again = ctrl.update(observed_p95_ttft_ms=600.0, pod_rss_ratio=0.80)
    assert reduced_again == 29
    # Healthy latency + low RSS triggers additive +2 increase
    recovered = ctrl.update(observed_p95_ttft_ms=700.0, pod_rss_ratio=0.45)
    assert recovered == 31


def test_low_confidence_router_scores_escalate_fail_closed_to_frontier() -> None:
    workload = generate_calibrated_workload(vu_count=500, seed=20261223, confidence_threshold=0.85)
    uncertain = [r for r in workload if r.calibrated_confidence < 0.85]
    assert len(uncertain) > 0
    assert all(r.routed_tier == "frontier" for r in uncertain)
