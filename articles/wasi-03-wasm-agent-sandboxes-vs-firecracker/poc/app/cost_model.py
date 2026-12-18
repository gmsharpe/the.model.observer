#!/usr/bin/env python3
"""Unit-economics & cross-architecture cost modeling for WASI 0.3 vs. Firecracker vs. Fargate.

Uses `shared/poc_tools/cost_tracker.py` to log exact `$0.00` local PoC execution receipts
and compute `$/1,000`, `$/100k`, and `$/1M` turn unit economics plus crossover curves
across LLM-think wait durations (`5s`, `15s`, `30s`) and POSIX-fallback ratios (`0%–100%`).
"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

# Resolve studio root safely regardless of CWD
ARTICLE_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = ARTICLE_DIR.parents[1]
if str(REPO_ROOT / "shared" / "poc_tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "shared" / "poc_tools"))

from cost_tracker import CostTracker  # noqa: E402

# Verified public pricing anchors (research/sources.json)
E2B_RATE_PER_SEC_2VCPU_4GIB = 2 * 0.000014 + 4 * 0.0000045  # $0.000046 / sec
E2B_PRO_BASE_USD = 150.0  # Triggers past 100 cumulative sandbox hours / mo
E2B_PRO_FREE_HOURS = 100.0
FARGATE_HOURLY_2VCPU_4GB = 2 * 0.04048 + 4 * 0.004445  # $0.09874 / hr
FARGATE_2X_HA_MONTHLY_USD = 2.0 * 730.0 * FARGATE_HOURLY_2VCPU_4GB  # $144.16 / mo
CF_WORKERS_BASE_USD = 5.0
CF_ACTIVE_VCPU_SEC = 0.000020
CF_AWAKE_GB_SEC = 0.0000025
WASI_HOST_NODE_MONTHLY_USD = 18.0  # Compact dedicated 2 vCPU / 4 GB Wasmtime 51 host node


def monthly_cost_by_architecture(
    monthly_turns: int,
    llm_wait_sec: float,
    posix_fallback_pct: float,
    active_tool_sec: float = 0.35,
    pause_resume_active_sec: float = 0.65,
) -> dict[str, float]:
    """Compute monthly USD hosting cost across 5 sandbox architectures for a fixed workload.

    Args:
        monthly_turns: Total agent tool turns per month (e.g., 100_000).
        llm_wait_sec: Average idle wall-clock seconds waiting on LLM streaming per turn.
        posix_fallback_pct: Percentage of turns (0-100) requiring Firecracker POSIX/C-ext fallback.
        active_tool_sec: Average active compute duration of a tool call in seconds.
        pause_resume_active_sec: Active + snapshot/resume overhead seconds for paused E2B sessions.

    Returns:
        Mapping of architecture name -> monthly USD cost.
    """
    posix_frac = max(0.0, min(1.0, posix_fallback_pct / 100.0))
    wall_sec_per_turn = llm_wait_sec + active_tool_sec

    # 1. Hybrid WASI 0.3 + WASI-NN + Firecracker Fallback (Wasm host + E2B only for POSIX slice)
    fc_fallback_secs = monthly_turns * posix_frac * wall_sec_per_turn
    fc_fallback_hrs = fc_fallback_secs / 3600.0
    fc_fallback_pro = E2B_PRO_BASE_USD if fc_fallback_hrs > E2B_PRO_FREE_HOURS else 0.0
    hybrid_wasi_usd = WASI_HOST_NODE_MONTHLY_USD + (fc_fallback_secs * E2B_RATE_PER_SEC_2VCPU_4GIB) + fc_fallback_pro

    # 2. E2B Firecracker (Wall-Clock Session Held Through LLM Waits)
    e2b_wall_secs = monthly_turns * wall_sec_per_turn
    e2b_wall_hrs = e2b_wall_secs / 3600.0
    e2b_wall_pro = E2B_PRO_BASE_USD if e2b_wall_hrs > E2B_PRO_FREE_HOURS else 0.0
    e2b_wall_usd = (e2b_wall_secs * E2B_RATE_PER_SEC_2VCPU_4GIB) + e2b_wall_pro

    # 3. E2B Firecracker (Aggressive Pause/Resume Between Every Turn)
    e2b_pause_secs = monthly_turns * pause_resume_active_sec
    e2b_pause_hrs = e2b_pause_secs / 3600.0
    e2b_pause_pro = E2B_PRO_BASE_USD if e2b_pause_hrs > E2B_PRO_FREE_HOURS else 0.0
    e2b_pause_usd = (e2b_pause_secs * E2B_RATE_PER_SEC_2VCPU_4GIB) + e2b_pause_pro

    # 4. Always-On AWS Fargate (2x HA Tasks, 2 vCPU / 4 GB)
    fargate_ha_usd = FARGATE_2X_HA_MONTHLY_USD

    # 5. Cloudflare Containers / Sandbox SDK
    # (a) Explicit container.destroy() after every turn (pays ~648 ms cold start next turn)
    cf_destroy_usd = (
        CF_WORKERS_BASE_USD
        + (monthly_turns * active_tool_sec * CF_ACTIVE_VCPU_SEC)
        + (monthly_turns * wall_sec_per_turn * 4.0 * CF_AWAKE_GB_SEC)
    )
    # (b) Typical idle sleepAfter tail (~2.07x memory-tail multiplier observed without destroy())
    cf_sleep_tail_usd = (
        CF_WORKERS_BASE_USD
        + (monthly_turns * active_tool_sec * CF_ACTIVE_VCPU_SEC)
        + (monthly_turns * wall_sec_per_turn * 2.07 * 4.0 * CF_AWAKE_GB_SEC)
    )

    return {
        "hybrid_wasi03_plus_firecracker": round(hybrid_wasi_usd, 2),
        "e2b_firecracker_wall_clock": round(e2b_wall_usd, 2),
        "e2b_firecracker_pause_resume": round(e2b_pause_usd, 2),
        "aws_fargate_2x_ha": round(fargate_ha_usd, 2),
        "cloudflare_containers_sandbox": round(cf_destroy_usd, 2),
        "cloudflare_containers_sleep_tail": round(cf_sleep_tail_usd, 2),
    }


def build_cost_reports(
    measured_wasm_inst_ms: float,
    measured_onnx_pii_ms: float,
    posix_fallback_pct: float = 15.0,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Generate `cost_report.json` and `arch_cost_comparison.json` using `CostTracker`.

    Args:
        measured_wasm_inst_ms: Measured p50 Wasmtime 51 warm instantiation latency in ms.
        measured_onnx_pii_ms: Measured p50 cached ONNX Runtime PII guard latency in ms.
        posix_fallback_pct: Measured POSIX fallback traffic share from `capability_router.py`.

    Returns:
        Tuple of `(cost_report_dict, arch_cost_comparison_dict)`.
    """
    with CostTracker(
        run_name="wasi-03-local-benchmark-replay",
        unit_label="agent_turn",
        units_processed=1000,
    ) as tracker:
        tracker.record_fixed_cost(
            label="wasmtime_51_local_aot_benchmark",
            service="local-wasmtime-51",
            cost_usd=0.0,
            latency_ms=measured_wasm_inst_ms,
        )
        tracker.record_fixed_cost(
            label="onnxruntime_local_pii_guard",
            service="local-onnxruntime-cpu",
            cost_usd=0.0,
            latency_ms=measured_onnx_pii_ms,
        )
        tracker.record_fixed_cost(
            label="uniform_adversarial_canary_suite",
            service="local-loopback-canary",
            cost_usd=0.0,
            latency_ms=12.0,
        )

    base_report = tracker.summary_dict()

    # Headline scenario: 100k monthly turns, 15s LLM wait, 15% POSIX fallback (from 12-tool audit)
    baseline_100k = monthly_cost_by_architecture(100_000, llm_wait_sec=15.0, posix_fallback_pct=posix_fallback_pct)
    baseline_10k = monthly_cost_by_architecture(10_000, llm_wait_sec=15.0, posix_fallback_pct=posix_fallback_pct)
    baseline_1m = monthly_cost_by_architecture(1_000_000, llm_wait_sec=15.0, posix_fallback_pct=posix_fallback_pct)

    # Exact $/1,000 turns at 100k/mo steady-state scale
    per_1k_at_100k = {k: round(v / 100.0, 4) for k, v in baseline_100k.items()}

    # Sweep POSIX fallback share 0% -> 100% at 100k turns/mo across 5s, 15s, 30s LLM waits
    crossover_sweep: list[dict[str, Any]] = []
    for wait_s in (5.0, 15.0, 30.0):
        points = []
        for pct in range(0, 101, 10):
            costs = monthly_cost_by_architecture(100_000, llm_wait_sec=wait_s, posix_fallback_pct=float(pct))
            points.append(
                {
                    "posix_fallback_pct": pct,
                    "hybrid_per_1k_usd": round(costs["hybrid_wasi03_plus_firecracker"] / 100.0, 4),
                    "e2b_wall_per_1k_usd": round(costs["e2b_firecracker_wall_clock"] / 100.0, 4),
                    "e2b_pause_per_1k_usd": round(costs["e2b_firecracker_pause_resume"] / 100.0, 4),
                    "fargate_ha_per_1k_usd": round(costs["aws_fargate_2x_ha"] / 100.0, 4),
                    "cloudflare_per_1k_usd": round(costs["cloudflare_containers_sandbox"] / 100.0, 4),
                    "monthly_usd": costs,
                }
            )
        crossover_sweep.append({"llm_wait_sec": wait_s, "monthly_turns": 100_000, "points": points})

    # Find crossover % where Hybrid WASI exceeds Always-On Fargate HA at 100k turns / 15s wait
    fargate_crossover_pct = None
    for pt in crossover_sweep[1]["points"]:
        if pt["hybrid_per_1k_usd"] >= pt["fargate_ha_per_1k_usd"]:
            fargate_crossover_pct = pt["posix_fallback_pct"]
            break

    savings_vs_e2b_wall_pct = round(
        100.0 * (1.0 - baseline_100k["hybrid_wasi03_plus_firecracker"] / baseline_100k["e2b_firecracker_wall_clock"]),
        1,
    )
    savings_vs_fargate_pct = round(
        100.0 * (1.0 - baseline_100k["hybrid_wasi03_plus_firecracker"] / baseline_100k["aws_fargate_2x_ha"]),
        1,
    )
    savings_vs_cf_pct = round(
        100.0 * (1.0 - baseline_100k["hybrid_wasi03_plus_firecracker"] / baseline_100k["cloudflare_containers_sandbox"]),
        1,
    )

    cost_report = {
        **base_report,
        "local_poc_duplication_cost_usd": 0.0,
        "optional_aws_smoke_budget_usd": 0.30,
        "measured_active_tool_plus_pii_ms": round(measured_wasm_inst_ms + measured_onnx_pii_ms, 4),
        "default_workload_assumptions": {
            "llm_wait_sec": 15.0,
            "active_tool_sec": 0.35,
            "posix_fallback_pct": posix_fallback_pct,
            "idle_wait_share_pct": round(100.0 * 15.0 / 15.35, 1),
        },
        "monthly_tco_usd": {
            "10k_turns_mo": baseline_10k,
            "100k_turns_mo": baseline_100k,
            "1m_turns_mo": baseline_1m,
        },
        "cost_per_1k_turns_at_100k_mo_usd": per_1k_at_100k,
        "headline_savings_at_100k_turns_15s_wait": {
            "vs_e2b_wall_clock_pct": savings_vs_e2b_wall_pct,
            "vs_aws_fargate_2x_ha_pct": savings_vs_fargate_pct,
            "vs_cloudflare_containers_pct": savings_vs_cf_pct,
            "fargate_crossover_posix_pct": fargate_crossover_pct,
        },
        "crossover_sweep": crossover_sweep,
    }

    # Standard studio cross-architecture comparison table via CostTracker.compare_cloud_hosting
    # Uses realistic 15,350 ms wall-clock (15s LLM wait + 350ms active) vs measured active CPU
    arch_comparison = CostTracker.compare_cloud_hosting(
        monthly_requests=[10_000, 100_000, 1_000_000],
        avg_wall_ms=15_350.0,
        avg_cpu_ms=max(1.0, round(measured_wasm_inst_ms + measured_onnx_pii_ms, 2)),
        vcpu=2.0,
        memory_gb=4.0,
        concurrency_per_instance=1,
    )
    return cost_report, arch_comparison
