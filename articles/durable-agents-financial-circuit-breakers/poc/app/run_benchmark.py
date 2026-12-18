#!/usr/bin/env python3
"""Unified PoC Entry Point: Crash-Safe and Wallet-Safe Benchmark Suite.

Executes all three orthogonal tracks + CostTracker unit economics in deterministic
$0.00 replay mode (default) or optional budgeted live-smoke mode (<$0.50 cap):
  1. Track A (`run_durable_bench.py`)       -> `poc/outputs/durable_benchmark.json`
  2. Track B (`run_breaker_bench.py`)       -> `poc/outputs/breaker_benchmark.json`
  3. Track C (`run_pruning_and_hooks.py`)   -> `poc/outputs/otel_ccusage_reconciliation.json`
  4. Unit Economics (`model_unit_economics.py`) -> `poc/outputs/cost_report.json` + `assets/tables/arch_cost_comparison.json`
  5. Combined Summary                       -> `poc/outputs/benchmark_results.json`
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Any

from model_unit_economics import build_unit_economics_report
from run_breaker_bench import run_breaker_benchmark
from run_durable_bench import run_durable_benchmark
from run_pruning_and_hooks import run_pruning_and_hooks

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
OUTPUTS_DIR = POC_DIR / "outputs"


def run_all(
    mode: str = "replay",
    runs_per_arm: int = 50,
    cap_usd: float = 0.50,
    outputs_dir: Path | None = None,
    arch_table_path: Path | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    out_dir = outputs_dir or OUTPUTS_DIR

    track_a = run_durable_benchmark(runs_per_arm=runs_per_arm, output_path=out_dir / "durable_benchmark.json")
    track_b = run_breaker_benchmark(cap_usd=cap_usd, output_path=out_dir / "breaker_benchmark.json")
    track_c = run_pruning_and_hooks(mode=mode, output_path=out_dir / "otel_ccusage_reconciliation.json")
    cost_report = build_unit_economics_report(
        durable_results=track_a,
        pruning_results=track_c,
        mode=mode,
        cost_report_path=out_dir / "cost_report.json",
        arch_table_path=arch_table_path,
    )

    elapsed_s = round(time.perf_counter() - t0, 3)

    a1 = track_a["arms"]["A1_PiDurable"]
    a2 = track_a["arms"]["A2_DBOS"]
    a3 = track_a["arms"]["A3_Restate"]
    a4 = track_a["arms"]["A4_Temporal"]
    b1 = track_b["arm_summary"]["B1_AgentBudget_InMem"]
    b2 = track_b["arm_summary"]["B2_BudgetGuard_InMem"]
    b3 = track_b["arm_summary"]["B3_MonetiseBG_Node"]
    b4 = track_b["arm_summary"]["B4_CoJournaled_Persistent"]
    pc = track_c["pruning_comparison"]
    c4 = track_c["c4_hooks_and_reconciliation"]

    summary = {
        "slug": "durable-agents-financial-circuit-breakers",
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": mode,
        "elapsed_seconds": elapsed_s,
        "poc_actual_api_cost_usd": cost_report["total_api_cost_usd"],
        "headline_metrics": {
            "track_a_pi_durable_step_p95_ms": a1["p95_local_step_overhead_ms"],
            "track_a_dbos_step_p95_ms": a2["p95_local_step_overhead_ms"],
            "track_a_restate_step_p95_ms": a3["p95_local_step_overhead_ms"],
            "track_a_temporal_step_p95_ms": a4["p95_local_step_overhead_ms"],
            "track_a_duplicate_writes_no_idem_auto_retry_pct": a2["duplicate_writes_no_idempotency_pct"],
            "track_a_duplicate_writes_pi_durable_opt_in_pct": a1["duplicate_writes_no_idempotency_pct"],
            "track_a_duplicate_writes_with_idem_pct": a2["duplicate_writes_with_idempotency_pct"],
            "track_a_replay_tokens_saved_vs_stateless_pct": a2["tokens_saved_vs_stateless_pct"],
            "track_a_restate_64kib_action_multiplier": track_a["restate_64kib_metering"]["action_multiplier"],
            "track_b_double_sigkill_inmem_b1_spend_usd": b1["double_sigkill_drill_spend_usd"],
            "track_b_double_sigkill_inmem_b1_overshoot_pct": b1["double_sigkill_drill_overshoot_pct"],
            "track_b_double_sigkill_inmem_b2_spend_usd": b2["double_sigkill_drill_spend_usd"],
            "track_b_double_sigkill_node_b3_spend_usd": b3["double_sigkill_drill_spend_usd"],
            "track_b_double_sigkill_cojournaled_b4_spend_usd": b4["double_sigkill_drill_spend_usd"],
            "track_b_cojournaled_b4_overshoot_pct": b4["double_sigkill_drill_overshoot_pct"],
            "track_b_cojournaled_b4_bypass_rate_pct": b4["crash_restart_budget_bypass_rate_pct"],
            "track_c_c3_vs_c2_savings_5m_pct": pc["c3_vs_c2_savings_5m_pct"],
            "track_c_c3_vs_c2_savings_1h_pct": pc["c3_vs_c2_savings_1h_pct"],
            "track_c_compaction_breakeven_turns_5m": pc["breakeven_analysis"]["breakeven_remaining_turns_5m_ttl_1_25x"],
            "track_c_compaction_breakeven_turns_1h": pc["breakeven_analysis"]["breakeven_remaining_turns_1h_ttl_2_0x"],
            "track_c_c4_single_shot_pass_pct": c4["single_shot_pass_rate_pct"],
            "track_c_c4_multi_turn_hook_pass_pct": c4["multi_turn_hook_pass_rate_pct"],
            "track_c_otel_vs_ccusage_usd_drift_pct": c4["reconciliation"]["usd_drift_pct"],
        },
        "artifacts": {
            "durable_benchmark": "poc/outputs/durable_benchmark.json",
            "breaker_benchmark": "poc/outputs/breaker_benchmark.json",
            "otel_ccusage_reconciliation": "poc/outputs/otel_ccusage_reconciliation.json",
            "cost_report": "poc/outputs/cost_report.json",
            "arch_cost_comparison": "assets/tables/arch_cost_comparison.json",
        },
        "tracks": {
            "track_a": track_a,
            "track_b": track_b,
            "track_c": track_c,
            "unit_economics": cost_report,
        },
    }

    out_path = out_dir / "benchmark_results.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Run full Crash-Safe & Wallet-Safe durable agent benchmark.")
    parser.add_argument("--mode", choices=["replay", "live-smoke"], default="replay")
    parser.add_argument("--runs", type=int, default=50, help="Track A runs per arm per fault cell (default: 50)")
    parser.add_argument("--cap-usd", type=float, default=0.50, help="Track B session cap in USD (default: 0.50)")
    args = parser.parse_args()

    res = run_all(mode=args.mode, runs_per_arm=args.runs, cap_usd=args.cap_usd)
    hm = res["headline_metrics"]
    print(f"=== Benchmark Complete ({res['mode']}, {res['elapsed_seconds']}s, API spend=${res['poc_actual_api_cost_usd']:.2f}) ===")
    print(
        f"  Track A: Pi={hm['track_a_pi_durable_step_p95_ms']}ms | DBOS={hm['track_a_dbos_step_p95_ms']}ms | "
        f"Restate={hm['track_a_restate_step_p95_ms']}ms | Temporal={hm['track_a_temporal_step_p95_ms']}ms | "
        f"Dup(no-idem auto-retry)={hm['track_a_duplicate_writes_no_idem_auto_retry_pct']}% vs "
        f"Pi(opt-in)={hm['track_a_duplicate_writes_pi_durable_opt_in_pct']}% | "
        f"Dup(with-idem)={hm['track_a_duplicate_writes_with_idem_pct']}%"
    )
    print(
        f"  Track B (double-SIGKILL $0.50 cap): B1=${hm['track_b_double_sigkill_inmem_b1_spend_usd']:.4f} "
        f"(+{hm['track_b_double_sigkill_inmem_b1_overshoot_pct']:.1f}%) | "
        f"B3(Node)=${hm['track_b_double_sigkill_node_b3_spend_usd']:.4f} | "
        f"B4(Co-Journaled)=${hm['track_b_double_sigkill_cojournaled_b4_spend_usd']:.4f} "
        f"(+{hm['track_b_cojournaled_b4_overshoot_pct']:.1f}%, bypass={hm['track_b_cojournaled_b4_bypass_rate_pct']}%)"
    )
    print(
        f"  Track C: C3 saves {hm['track_c_c3_vs_c2_savings_5m_pct']}% (5m TTL) / "
        f"{hm['track_c_c3_vs_c2_savings_1h_pct']}% (1h TTL) vs C2 | "
        f"Breakeven={hm['track_c_compaction_breakeven_turns_5m']}t(5m)/{hm['track_c_compaction_breakeven_turns_1h']}t(1h) | "
        f"C4 Hooks={hm['track_c_c4_single_shot_pass_pct']}%->{hm['track_c_c4_multi_turn_hook_pass_pct']}% | "
        f"OTel-ccusage drift={hm['track_c_otel_vs_ccusage_usd_drift_pct']}%"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
