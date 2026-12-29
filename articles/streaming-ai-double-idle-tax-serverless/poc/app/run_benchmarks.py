#!/usr/bin/env python3
"""Master $0.00 local PoC benchmark runner for `streaming-ai-double-idle-tax-serverless`.

Orchestrates all 4 benchmark scenarios, invokes `shared/poc_tools/cost_tracker.py`
(`CostTracker` + `compare_cloud_hosting`), verifies the Node.js ESM Effect 4.0 /
TanStack Start seam if `node` is on PATH, and writes deterministic JSON receipts to:
- `poc/outputs/benchmark_results.json`
- `poc/outputs/occ_simulation.json`
- `poc/outputs/cost_report.json`
- `poc/outputs/arch_cost_comparison.json`
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
ARTICLE_DIR = POC_DIR.parent
REPO_ROOT = ARTICLE_DIR.parents[1]
OUTPUTS_DIR = POC_DIR / "outputs"

# Allow importing local app modules and shared studio CostTracker from any CWD
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
SHARED_POC_TOOLS = REPO_ROOT / "shared" / "poc_tools"
if SHARED_POC_TOOLS.exists() and str(SHARED_POC_TOOLS) not in sys.path:
    sys.path.insert(0, str(SHARED_POC_TOOLS))

from azure_aca_fastapi_sse_drain import run_azure_aca_fastapi_sse_benchmark  # noqa: E402
from cost_tracker import CostTracker  # noqa: E402
from occ_simulator import run_occ_discrete_event_simulation  # noqa: E402
from pricing import (  # noqa: E402
    compute_cloud_run_monthly,
    compute_fluid_monthly,
    compute_workers_monthly,
    model_serverless_sql_monthly,
)
from sql_bench import (  # noqa: E402
    run_cow_branching_and_wake_benchmark,
    run_d1_sqlite_scan_and_session_benchmark,
)
from sse_workbench import run_sse_compute_benchmark  # noqa: E402


def _run_node_ts_seam_check() -> dict[str, Any]:
    """Run the local Node.js ESM Effect 4.0 / TanStack Start seam verification script."""
    node_bin = shutil.which("node")
    script = APP_DIR / "ts_effect" / "verify_ts_seams.mjs"
    if not node_bin or not script.exists():
        return {"executed": False, "reason": "node or verify_ts_seams.mjs unavailable"}
    proc = subprocess.run([node_bin, str(script)], capture_output=True, text=True, check=True)
    return json.loads(proc.stdout.strip())


def _build_full_stack_matrix(
    active_cpu_ms: float,
    sse_wall_s: float,
    occ_dpu_mult_effect: float,
    occ_dpu_mult_naive: float,
) -> list[dict[str, Any]]:
    """Build combined Compute + Database monthly stack costs at 100k streaming sessions/mo."""
    sql_effect = model_serverless_sql_monthly(
        monthly_txns=500_000,
        pr_branches_per_month=100,
        active_min_per_branch=20.0,
        occ_dpu_multiplier=occ_dpu_mult_effect,
    )
    sql_naive = model_serverless_sql_monthly(
        monthly_txns=500_000,
        pr_branches_per_month=100,
        active_min_per_branch=20.0,
        occ_dpu_multiplier=occ_dpu_mult_naive,
    )

    w = compute_workers_monthly(100_000, active_cpu_ms, sse_wall_s)
    f_c1 = compute_fluid_monthly(100_000, active_cpu_ms, sse_wall_s, concurrency=1, memory_gb=2.0)
    f_c1_aurora = compute_fluid_monthly(100_000, active_cpu_ms, sse_wall_s + 15.0, concurrency=1, memory_gb=2.0)
    f_c16 = compute_fluid_monthly(100_000, active_cpu_ms, sse_wall_s, concurrency=16, memory_gb=2.0)
    cr_c1 = compute_cloud_run_monthly(100_000, active_cpu_ms, sse_wall_s, concurrency=1, vcpu=1.0, memory_gib=0.5)
    cr_c16 = compute_cloud_run_monthly(100_000, active_cpu_ms, sse_wall_s, concurrency=16, vcpu=1.0, memory_gib=0.5)

    return [
        {
            "stack": "Cloudflare Workers + D1 (Indexed + Sessions)",
            "compute_usd": w.total_monthly_usd,
            "db_usd": 0.0,  # D1 included in $5 Workers Paid base
            "total_100k_usd": w.total_monthly_usd,
            "cold_wake_ms": 8.0,
            "hard_limit": "128 MB isolate RAM; 10 GB/DB cap; single primary write",
        },
        {
            "stack": "Cloudflare Workers + Neon Launch (CoW)",
            "compute_usd": w.total_monthly_usd,
            "db_usd": sql_effect["neon_launch"]["total_monthly_usd"],
            "total_100k_usd": round(w.total_monthly_usd + sql_effect["neon_launch"]["total_monthly_usd"], 2),
            "cold_wake_ms": 520.0,
            "hard_limit": "128 MB isolate RAM; HTTP/WS driver; shallow CoW depth",
        },
        {
            "stack": "Cloudflare Workers + Aurora DSQL (Effect 4 Jitter)",
            "compute_usd": w.total_monthly_usd,
            "db_usd": sql_effect["aurora_dsql_single"]["total_monthly_usd"],
            "total_100k_usd": round(w.total_monthly_usd + sql_effect["aurora_dsql_single"]["total_monthly_usd"], 2),
            "cold_wake_ms": 20.0,
            "hard_limit": "No CoW branching; 3,000-row / 10 MiB cap; 40001 OCC retries",
        },
        {
            "stack": "Vercel Fluid (2 GB, c=16) + Neon Launch",
            "compute_usd": f_c16.total_monthly_usd,
            "db_usd": sql_effect["neon_launch"]["total_monthly_usd"],
            "total_100k_usd": round(f_c16.total_monthly_usd + sql_effect["neon_launch"]["total_monthly_usd"], 2),
            "cold_wake_ms": 520.0,
            "hard_limit": "Requires c>=16 sustained concurrency to amortize 2 GB RAM",
        },
        {
            "stack": "Vercel Fluid (2 GB, c=1) + Neon Launch",
            "compute_usd": f_c1.total_monthly_usd,
            "db_usd": sql_effect["neon_launch"]["total_monthly_usd"],
            "total_100k_usd": round(f_c1.total_monthly_usd + sql_effect["neon_launch"]["total_monthly_usd"], 2),
            "cold_wake_ms": 520.0,
            "hard_limit": "Provisioned Memory ticks at 2 GB across entire 15 s SSE wait",
        },
        {
            "stack": "Vercel Fluid (2 GB, c=1) + Aurora PG 17 (0-ACU)",
            "compute_usd": f_c1_aurora.total_monthly_usd,
            "db_usd": sql_effect["aurora_pg17_branching"]["total_monthly_usd"],
            "total_100k_usd": round(
                f_c1_aurora.total_monthly_usd + sql_effect["aurora_pg17_branching"]["total_monthly_usd"], 2
            ),
            "cold_wake_ms": 15_000.0,
            "hard_limit": "Double Idle Tax: 15s wake + 15s SSE doubles RAM bill & TTFT",
        },
        {
            "stack": "Google Cloud Run (c=16) + Aurora DSQL (Effect 4)",
            "compute_usd": cr_c16.total_monthly_usd,
            "db_usd": sql_effect["aurora_dsql_single"]["total_monthly_usd"],
            "total_100k_usd": round(cr_c16.total_monthly_usd + sql_effect["aurora_dsql_single"]["total_monthly_usd"], 2),
            "cold_wake_ms": 20.0,
            "hard_limit": "Container cold start; full POSIX/native addons supported",
        },
        {
            "stack": "Google Cloud Run (c=1) + Aurora DSQL (Naive Retry)",
            "compute_usd": cr_c1.total_monthly_usd,
            "db_usd": sql_naive["aurora_dsql_single"]["total_monthly_usd"],
            "total_100k_usd": round(cr_c1.total_monthly_usd + sql_naive["aurora_dsql_single"]["total_monthly_usd"], 2),
            "cold_wake_ms": 20.0,
            "hard_limit": "Unshared vCPU wall billing + OCC DPU & LLM retry amplification",
        },
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run all $0.00 local Double Idle Tax PoC benchmarks.")
    parser.add_argument("--sessions", type=int, default=200, help="SSE sessions per stall profile (default: 200)")
    parser.add_argument("--sqlite-rows", type=int, default=50_000, help="Rows inserted into local SQLite WAL benchmark")
    parser.add_argument("--occ-writers", type=int, default=50, help="Concurrent OCC writers per wave")
    parser.add_argument("--occ-trials", type=int, default=200, help="OCC tasks simulated per seed")
    parser.add_argument("--time-scale", type=float, default=0.0012, help="Loopback SSE sleep compression factor")
    parser.add_argument("--seed", type=int, default=20261216, help="Deterministic PRNG seed")
    args = parser.parse_args()

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    captured_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # 1. Execute all 4 empirical benchmark scenarios locally ($0.00)
    with CostTracker(run_name="double-idle-tax-local-replay", unit_label="session", units_processed=args.sessions) as tracker:
        sse_res = run_sse_compute_benchmark(
            num_sessions_per_profile=args.sessions,
            time_scale=args.time_scale,
            seed=args.seed,
        )
        branch_res = run_cow_branching_and_wake_benchmark(seed=args.seed)
        occ_res = run_occ_discrete_event_simulation(
            num_writers=args.occ_writers,
            num_trials=args.occ_trials,
            seeds=(args.seed, args.seed + 1, args.seed + 2),
        )
        d1_res = run_d1_sqlite_scan_and_session_benchmark(
            num_rows=args.sqlite_rows,
            num_queries=40,
            seed=args.seed,
        )
        aca_drain_res = run_azure_aca_fastapi_sse_benchmark(
            num_sessions=500,
            seeds=(args.seed, args.seed + 1, args.seed + 2),
            write_output=True,
        )
        ts_seam_res = _run_node_ts_seam_check()

        # Record representative simulated LLM + DB telemetry via CostTracker for cost_report.json
        # Note: Actual local replay spend is $0.00; we record modeled production-equivalent unit spend
        # and explicitly tag `actual_local_replay_usd: 0.0` in cost_report.json.
        p15 = sse_res["profiles"]["15s"]
        eff_occ = occ_res["strategies"]["effect4_scoped_jitter"]
        naive_occ = occ_res["strategies"]["async_await_naive"]

        tracker.record_llm_call(
            label="streaming_agent_llm_baseline_200_sessions",
            model="claude-haiku",
            input_tokens=p15["total_input_tokens"],
            output_tokens=p15["total_output_tokens"],
            latency_ms=p15["avg_logical_wall_s"] * 1000.0,
        )
        tracker.record_llm_call(
            label="naive_retry_wasted_tokens_200_sessions",
            model="claude-haiku",
            input_tokens=int(naive_occ["wasted_retry_tokens_mean"] * 0.80),
            output_tokens=int(naive_occ["wasted_retry_tokens_mean"] * 0.20),
            latency_ms=naive_occ["p95_commit_ms_mean"],
        )
        tracker.record_llm_call(
            label="effect4_retry_wasted_tokens_200_sessions",
            model="claude-haiku",
            input_tokens=int(eff_occ["wasted_retry_tokens_mean"] * 0.80),
            output_tokens=int(eff_occ["wasted_retry_tokens_mean"] * 0.20),
            latency_ms=eff_occ["p95_commit_ms_mean"],
        )
        tracker.record_fixed_cost(
            label="local_deterministic_replay_execution",
            service="localhost-asyncio-sqlite-node",
            cost_usd=0.0,
            latency_ms=p15["avg_active_cpu_ms"],
        )

    # Save cost_report.json with explicit $0.00 local vs. <$3 optional cloud provenance
    cost_summary = tracker.summary_dict()
    cost_summary["execution_mode"] = "deterministic_local_replay"
    cost_summary["actual_local_replay_usd"] = 0.0
    cost_summary["optional_cloud_smoke_budget_usd"] = 2.50
    (OUTPUTS_DIR / "cost_report.json").write_text(json.dumps(cost_summary, indent=2) + "\n", encoding="utf-8")

    # Generate cross-architecture cloud hosting table via CostTracker.compare_cloud_hosting
    avg_wall_ms = round(p15["avg_logical_wall_s"] * 1000.0, 1)
    avg_cpu_ms = round(p15["avg_active_cpu_ms"], 1)
    arch_c1 = CostTracker.compare_cloud_hosting(
        monthly_requests=[10_000, 100_000, 1_000_000],
        avg_wall_ms=avg_wall_ms,
        avg_cpu_ms=avg_cpu_ms,
        vcpu=1.0,
        memory_gb=2.0,
        concurrency_per_instance=1,
    )
    arch_c16 = CostTracker.compare_cloud_hosting(
        monthly_requests=[10_000, 100_000, 1_000_000],
        avg_wall_ms=avg_wall_ms,
        avg_cpu_ms=avg_cpu_ms,
        vcpu=1.0,
        memory_gb=2.0,
        concurrency_per_instance=16,
    )
    full_stack_100k = _build_full_stack_matrix(
        active_cpu_ms=avg_cpu_ms,
        sse_wall_s=p15["avg_logical_wall_s"],
        occ_dpu_mult_effect=eff_occ["dpu_multiplier_x_mean"],
        occ_dpu_mult_naive=naive_occ["dpu_multiplier_x_mean"],
    )
    arch_payload = {
        "captured_utc": captured_utc,
        "workload_profile": {
            "avg_wall_ms": avg_wall_ms,
            "avg_cpu_ms": avg_cpu_ms,
            "cpu_idle_wait_pct": p15["cpu_idle_wait_pct"],
            "memory_gb_modeled": 2.0,
        },
        "compare_cloud_hosting_c1": arch_c1,
        "compare_cloud_hosting_c16": arch_c16,
        "full_stack_100k_sessions_mo": full_stack_100k,
    }
    (OUTPUTS_DIR / "arch_cost_comparison.json").write_text(json.dumps(arch_payload, indent=2) + "\n", encoding="utf-8")

    # Save dedicated occ_simulation.json
    occ_res["captured_utc"] = captured_utc
    (OUTPUTS_DIR / "occ_simulation.json").write_text(json.dumps(occ_res, indent=2) + "\n", encoding="utf-8")

    # Save unified benchmark_results.json
    master = {
        "article_slug": "streaming-ai-double-idle-tax-serverless",
        "captured_utc": captured_utc,
        "execution_mode": "deterministic_local_replay",
        "actual_run_cost_usd": 0.0,
        "scenario_1_sse_compute": sse_res,
        "scenario_2_db_branching": branch_res,
        "scenario_3_occ_reliability": occ_res,
        "scenario_4_d1_scans": d1_res,
        "scenario_5_azure_aca_fastapi_sse_drain": aca_drain_res["headline_receipts"],
        "ts_effect_seam_verification": ts_seam_res,
        "full_stack_100k_sessions_mo": full_stack_100k,
    }
    (OUTPUTS_DIR / "benchmark_results.json").write_text(json.dumps(master, indent=2) + "\n", encoding="utf-8")

    print(
        f"[OK] Wrote benchmark_results.json, occ_simulation.json, cost_report.json, arch_cost_comparison.json "
        f"to {OUTPUTS_DIR} ($0.00 local replay)."
    )
    print(
        f"     15s SSE profile: {avg_cpu_ms:.1f} ms active CPU ({p15['cpu_idle_wait_pct']}% CPU-idle) | "
        f"Fluid 2GB c=1 vs Workers crossover c*={sse_res['crossover_concurrency_2gb_vs_workers_100k']['stall_15s_c_star']}x"
    )
    print(
        f"     Aurora vs Neon wake: {branch_res['aurora_vs_neon_wake_ratio_x']}x | "
        f"Effect 4 vs Naive retry token cut: {occ_res['headline_deltas']['wasted_retry_token_reduction_pct']}% | "
        f"D1 local scan reduction: {d1_res['local_scan_reduction_factor']}x"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
