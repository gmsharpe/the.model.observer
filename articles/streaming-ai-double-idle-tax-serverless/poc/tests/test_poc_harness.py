"""Pytest verification suite for the Double Idle Tax PoC benchmark harness.

Run fast on Windows with:
    $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
    pytest articles/streaming-ai-double-idle-tax-serverless/poc/tests
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

POC_DIR = Path(__file__).resolve().parents[1]
APP_DIR = POC_DIR / "app"
OUTPUTS_DIR = POC_DIR / "outputs"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from occ_simulator import run_occ_discrete_event_simulation  # noqa: E402
from pricing import (  # noqa: E402
    compute_cloud_run_monthly,
    compute_fluid_monthly,
    compute_fluid_workers_crossover_concurrency,
    compute_workers_monthly,
    model_serverless_sql_monthly,
)
from sql_bench import (  # noqa: E402
    run_cow_branching_and_wake_benchmark,
    run_d1_sqlite_scan_and_session_benchmark,
)
from sse_workbench import run_sse_compute_benchmark  # noqa: E402


def test_pricing_double_idle_tax_invariants() -> None:
    """Verify Workers pays $0 idle wait while Fluid Provisioned Memory dominates at c=1."""
    workers = compute_workers_monthly(100_000, active_cpu_ms=30.0, wall_s=15.0)
    fluid_c1 = compute_fluid_monthly(100_000, active_cpu_ms=30.0, wall_s=15.0, concurrency=1, memory_gb=2.0)
    fluid_c16 = compute_fluid_monthly(100_000, active_cpu_ms=30.0, wall_s=15.0, concurrency=16, memory_gb=2.0)
    cr_c1 = compute_cloud_run_monthly(100_000, active_cpu_ms=30.0, wall_s=15.0, concurrency=1, vcpu=1.0, memory_gib=0.5)

    assert workers.idle_wait_meter_usd == 0.0
    assert workers.total_monthly_usd == 5.0
    assert fluid_c1.idle_share_pct > 90.0
    assert fluid_c1.total_monthly_usd > fluid_c16.total_monthly_usd * 5.0
    assert cr_c1.total_monthly_usd > fluid_c1.total_monthly_usd

    c_star = compute_fluid_workers_crossover_concurrency(100_000, wall_s=15.0, active_cpu_ms=30.0, memory_gb=2.0)
    assert 1.5 <= c_star <= 4.0


def test_sse_loopback_workbench_faults_and_abort_cleanup() -> None:
    """Verify real local loopback asyncio SSE server injects faults and stops zombie streams."""
    res = run_sse_compute_benchmark(num_sessions_per_profile=40, time_scale=0.0008, seed=20261216)
    p15 = res["profiles"]["15s"]
    zombie = res["zombie_abort_perturbation_15s"]

    assert p15["sessions_run"] == 40
    assert p15["cpu_idle_wait_pct"] > 95.0
    assert p15["peak_harness_heap_mb"] < p15["workers_isolate_ram_cap_mb"]
    assert p15["zombie_stream_seconds_total"] == 0.0
    assert zombie["zombie_stream_seconds_total"] > 0.0
    assert p15["completion_rate_pct"] > zombie["completion_rate_pct"]


def test_sqlite_wal_d1_scan_cliff_and_bookmarks() -> None:
    """Verify real SQLite EXPLAIN QUERY PLAN shifts from full SCAN to indexed SEARCH."""
    res = run_d1_sqlite_scan_and_session_benchmark(num_rows=10_000, num_queries=15, seed=20261216)

    assert any("SCAN" in step for step in res["unindexed"]["explain_query_plan"])
    assert any("SEARCH" in step for step in res["indexed"]["explain_query_plan"])
    assert res["local_scan_reduction_factor"] == 500.0
    assert res["d1_250k_table_1m_queries_mo"]["unindexed_overage_usd"] > 200.0
    assert res["d1_250k_table_1m_queries_mo"]["indexed_overage_usd"] == 0.0
    assert res["sessions_bookmark_consistency_200_turns"]["with_bookmark_stale_reads"] == 0
    assert res["sessions_bookmark_consistency_200_turns"]["without_bookmark_stale_reads"] > 0


def test_cow_branch_depth_and_aurora_cold_resume_coupling() -> None:
    """Verify Aurora 0-ACU ~15s wake dwarfs Neon and doubles Fluid Compute c=1 memory cost."""
    res = run_cow_branching_and_wake_benchmark(seed=20261216)
    assert res["aurora_vs_neon_wake_ratio_x"] >= 20.0
    depths = {d["branch_depth"]: d for d in res["branch_depth_amplification"]}
    assert depths[1]["aurora_pg17_supported"] is True
    assert depths[3]["aurora_pg17_supported"] is False
    assert depths[5]["avg_overlay_hops"] > depths[1]["avg_overlay_hops"]

    coupling = res["double_idle_coupling_100k_c1"]
    assert coupling["fluid_2gb_with_aurora_wake_usd"] > coupling["fluid_2gb_warm_usd"] * 1.8
    assert coupling["workers_with_aurora_wake_usd"] == 5.0
    assert res["neon_health_ping_perturbation"]["inflation_multiplier_x"] > 5.0


def test_occ_discrete_event_effect4_beats_naive_async_await() -> None:
    """Verify Effect 4.0 scoped jittered retry + 500-row chunking dominates naive async/await."""
    res = run_occ_discrete_event_simulation(num_writers=50, num_trials=200, hot_keys=12)
    naive = res["strategies"]["async_await_naive"]
    no_jitter = res["strategies"]["effect4_no_jitter"]
    effect = res["strategies"]["effect4_scoped_jitter"]

    assert effect["completion_rate_pct_mean"] > naive["completion_rate_pct_mean"]
    assert effect["failed_54000_quota_mean"] == 0.0
    assert naive["failed_54000_quota_mean"] > 0.0
    assert effect["partial_corrupt_commits_mean"] == 0.0
    assert naive["partial_corrupt_commits_mean"] > 0.0
    assert res["headline_deltas"]["wasted_retry_token_reduction_pct"] > 40.0
    assert effect["occ_40001_aborts_mean"] < no_jitter["occ_40001_aborts_mean"]
    assert effect["dpu_multiplier_x_mean"] < naive["dpu_multiplier_x_mean"]


def test_sql_unit_economics_models_all_five_engines() -> None:
    """Verify all 5 serverless SQL backends report consistent pricing and capabilities."""
    models = model_serverless_sql_monthly(monthly_txns=500_000, pr_branches_per_month=100)
    for key in (
        "neon_launch",
        "aurora_pg17_branching",
        "aurora_dsql_single",
        "aurora_dsql_multi",
        "cloudflare_d1",
        "turso_developer",
    ):
        assert key in models
        assert models[key]["total_monthly_usd"] > 0.0
    assert models["aurora_dsql_multi"]["total_monthly_usd"] > models["aurora_dsql_single"]["total_monthly_usd"]
    assert models["aurora_dsql_single"]["cow_branching"] is False
    assert models["aurora_pg17_branching"]["cow_branching"] is True


def test_node_ts_effect_seams_script() -> None:
    """Verify Node.js ESM verification harness for Effect 4.0 & TanStack Start seams passes."""
    script = APP_DIR / "ts_effect" / "verify_ts_seams.mjs"
    proc = subprocess.run(["node", str(script)], capture_output=True, text=True, check=True)
    payload = json.loads(proc.stdout.strip())
    assert payload["passed"] is True
    assert payload["chunk_check_3500_rows"]["chunksCommitted"] == 7
    assert payload["chunk_check_3500_rows"]["llmInvocations"] == 1
    assert payload["abort_signal_cleanup_verified"] is True


def test_master_benchmark_outputs_exist_and_valid() -> None:
    """Verify run_benchmarks.py outputs exist with $0.00 local replay provenance."""
    required = [
        OUTPUTS_DIR / "benchmark_results.json",
        OUTPUTS_DIR / "occ_simulation.json",
        OUTPUTS_DIR / "cost_report.json",
        OUTPUTS_DIR / "arch_cost_comparison.json",
    ]
    for path in required:
        assert path.exists(), f"Missing receipt: {path}"
        data = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict)

    cost = json.loads((OUTPUTS_DIR / "cost_report.json").read_text(encoding="utf-8"))
    assert cost["actual_local_replay_usd"] == 0.0
    bench = json.loads((OUTPUTS_DIR / "benchmark_results.json").read_text(encoding="utf-8"))
    assert bench["actual_run_cost_usd"] == 0.0
