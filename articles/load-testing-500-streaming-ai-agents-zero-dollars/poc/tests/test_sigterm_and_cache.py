#!/usr/bin/env python3
"""Pytest verification suite for Mashup M#4: SIGTERM SSE draining, ByteBudgetCache & 4-cloud economics.

Run on Windows with:
    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest tests/ -v
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys

POC_DIR = Path(__file__).resolve().parents[1]
if str(POC_DIR) not in sys.path:
    sys.path.insert(0, str(POC_DIR))

from app.sigterm_drain_and_cache_bench import (  # noqa: E402
    ByteBudgetCache,
    compute_four_cloud_drain_idle_economics,
    run_all_mashup_benchmarks,
    run_cache_memory_benchmark,
    run_rolling_sigterm_sweep,
    verify_asgi_sse_wire_contract,
)


def test_fastapi_15441_keepalive_caveat_and_sigterm_last_event_id_resume() -> None:
    """Verify decorator keepalive vs. manual-return caveat and zero-token-loss SIGTERM resume."""
    wire = asyncio.run(verify_asgi_sse_wire_contract())
    assert wire["decorator_keepalive_pings_emitted"] >= 1
    assert wire["manual_return_keepalive_pings_emitted"] == 0
    assert wire["fastapi_15441_caveat_reproduced"] is True
    assert wire["cache_control_no_cache"] is True
    assert wire["x_accel_buffering_no"] is True
    assert wire["readyz_status_during_sigterm"] == 503
    assert wire["reconnect_event_emitted"] is True
    assert wire["zero_token_loss_verified"] is True
    assert wire["total_tokens_delivered_without_loss"] == 4


def test_rolling_sigterm_sweep_exposes_cloud_run_cliff_and_coordinated_100pct_survival() -> None:
    """Naive Uvicorn drops >50% on Cloud Run 10 s cliff; coordinated reconnect survives 100%."""
    sweep = run_rolling_sigterm_sweep(vu_count=500, seed=42)
    by_id = {p["platform_id"]: p for p in sweep["platforms"]}

    gcp = by_id["gcp_cloud_run_10s"]
    aca_30 = by_id["azure_aca_default_30s"]
    fargate = by_id["aws_fargate_120s"]
    aca_3600 = by_id["azure_aca_tuned_3600s"]
    cf = by_id["cloudflare_workers_edge"]

    assert gcp["naive_sigkill_aborts"] > 250
    assert gcp["coordinated_sigkill_aborts"] == 0
    assert gcp["coordinated_survival_pct"] == 100.0
    assert gcp["coordinated_deploy_drain_wall_s"] < 5.0

    assert aca_30["naive_sigkill_aborts"] > fargate["naive_sigkill_aborts"] > 0
    assert aca_3600["naive_sigkill_aborts"] == 0
    assert aca_3600["naive_deploy_drain_wall_s"] > 120.0
    assert cf["naive_sigkill_aborts"] == 0


def test_byte_budget_cache_enforces_worker_cap_and_rejects_oversized_entries() -> None:
    """ByteBudgetCache must cap per-worker bytes strictly and reject oversized single bursts."""
    cache = ByteBudgetCache(process_budget_bytes=4 * 1024 * 1024, worker_count=4, ttl_s=60.0, max_entry_fraction=0.25)
    assert cache.per_worker_budget_bytes == 1024 * 1024
    assert cache.max_entry_bytes == 256 * 1024

    # Oversized 300 KB entry rejected cleanly rather than evicting the entire worker cache.
    assert cache.put_bytes("too-big", b"x" * (300 * 1024)) is False
    assert cache.oversized_rejected == 1

    # Insert 10 x 128 KB entries into 1 MB worker budget -> strict eviction keeps bytes <= 1 MB.
    for idx in range(10):
        assert cache.put_bytes(f"k{idx}", b"y" * (128 * 1024)) is True
        assert cache.current_bytes <= cache.per_worker_budget_bytes

    assert cache.evictions >= 2
    assert cache.get_bytes("k9") == b"y" * (128 * 1024)
    assert cache.get_bytes("k0") is None


def test_shallow_sys_getsizeof_amplification_vs_process_wide_byte_budget_cache() -> None:
    """Prove TTLCache(getsizeof=sys.getsizeof) under-reports >1,000x while ByteBudgetCache stays <= 32 MB."""
    bench = run_cache_memory_benchmark(container_budget_mb=32.0, uvicorn_workers=4, payload_count=180, seed=42)
    by_id = {s["strategy_id"]: s for s in bench["strategies"]}

    shallow = by_id["ttlcache_shallow_sys_getsizeof"]
    deep = by_id["ttlcache_deep_graph_walk"]
    budget = by_id["byte_budget_cache_process_wide"]

    assert shallow["shallow_underreport_ratio_x"] > 1000.0
    assert shallow["projected_4_workers_mb"] > 300.0
    assert shallow["exceeds_container_budget"] is True

    assert deep["projected_4_workers_mb"] > 100.0
    assert deep["write_latency_p99_ms"] > budget["write_latency_p99_ms"]

    assert budget["projected_4_workers_mb"] <= 32.0
    assert budget["exceeds_container_budget"] is False
    assert bench["heap_reduction_vs_shallow_pct"] >= 90.0


def test_four_cloud_drain_idle_economics_covers_all_four_providers_and_tiers() -> None:
    """Verify 4-cloud FinOps matrix emits positive USD receipts across 50 / 250 / 500 concurrent VUs."""
    econ = compute_four_cloud_drain_idle_economics()
    tiers = {t["concurrent_agents"]: t for t in econ["tiers"]}
    assert set(tiers.keys()) == {50, 250, 500}

    for vu_tier, rec in tiers.items():
        usd = rec["monthly_usd"]
        assert usd["azure_aca_idle_memory_tax_usd"] > 10.0
        assert usd["azure_aca_consumption"] > 0.0
        assert usd["aws_fargate_always_warm"] > 0.0
        assert usd["cloudflare_workers_paid"] >= 5.0
        assert usd["cloudflare_containers"] >= 5.0
        assert usd["gcp_cloud_run_request_based"] > 0.0
        assert usd["gcp_cloud_run_instance_based"] > 0.0

    # At 500 concurrent streaming agents, CPU-only Cloudflare Workers must undercut wall-clock containers.
    t500 = tiers[500]["monthly_usd"]
    assert t500["cloudflare_workers_paid"] < t500["gcp_cloud_run_request_based"]
    assert t500["cloudflare_workers_paid"] < t500["azure_aca_consumption"]
    assert t500["cloudflare_workers_paid"] < t500["aws_fargate_always_warm"]


def test_mashup_m4_end_to_end_runner_passes_all_four_checks_at_zero_dollars() -> None:
    """End-to-end Mashup M#4 runner must pass 4/4 checks at $0.00 spend."""
    res = run_all_mashup_benchmarks(vu_count=500, seed=42, write_outputs=False)
    assert res["actual_poc_spend_usd"] == 0.0
    assert res["mashup_checks_passed"] == res["total_mashup_checks"] == 4
