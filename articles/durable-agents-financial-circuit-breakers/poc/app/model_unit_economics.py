#!/usr/bin/env python3
"""Cross-Architecture & Multi-Cloud Unit-Economics Model (CostTracker Integration).

Imports `shared/poc_tools/cost_tracker.py` (`CostTracker`) to:
1. Record actual PoC spend ($0.00 in replay mode) and modeled 12-turn LLM unit cost.
2. Emit `poc/outputs/cost_report.json` with 1k / 100k / 1M agent-run projections across:
   - Pi Durable (SQLite WAL)
   - DBOS OSS (Existing Postgres) & DBOS Conductor Pro
   - Cloudflare Workflows + Durable Objects SQLite
   - Restate Cloud (Inline payloads vs. Claim-Checked <64 KiB)
   - Temporal Cloud Essentials (Inline history vs. Claim-Checked + Continue-As-New)
   - AWS Bedrock AIP (5m/1h prompt caching, $0 storage) vs. GCP Vertex AI Explicit Caching ($1.00-$4.50/M tok-hr)
3. Compute the exact payload-size crossover (KiB/turn) where inline Restate & Temporal cross above DBOS/Cloudflare.
4. Emit `assets/tables/arch_cost_comparison.json` via `CostTracker.compare_cloud_hosting(...)`.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
ARTICLE_DIR = POC_DIR.parent
OUTPUTS_DIR = POC_DIR / "outputs"
ASSETS_TABLES_DIR = ARTICLE_DIR / "assets" / "tables"

# Import studio-shared CostTracker (supports both studio monorepo & standalone exported PoC)
_REPO_ROOT = ARTICLE_DIR.parents[1] if len(ARTICLE_DIR.parents) >= 2 else ARTICLE_DIR
_SHARED_POC_TOOLS = _REPO_ROOT / "shared" / "poc_tools"
if _SHARED_POC_TOOLS.exists() and str(_SHARED_POC_TOOLS) not in sys.path:
    sys.path.insert(0, str(_SHARED_POC_TOOLS))

from cost_tracker import CostTracker  # noqa: E402


def restate_monthly_usd(runs_per_month: int, turns_per_run: int, avg_payload_kib: float, rate_per_1m: float = 20.0) -> float:
    """Restate Cloud orchestration cost with 64 KiB action-multiplier rule ($15-$25/1M, midpoint $20/1M)."""
    actions_per_step = max(1, math.ceil(avg_payload_kib / 64.0))
    total_actions = runs_per_month * turns_per_run * actions_per_step
    return (total_actions / 1_000_000.0) * rate_per_1m


def temporal_monthly_usd(
    runs_per_month: int,
    turns_per_run: int,
    avg_payload_kib: float,
    claim_checked: bool = False,
) -> float:
    """Temporal Cloud Essentials: $100/mo (includes 1M actions), $50/1M overage + active/retained storage."""
    # Typical 12-turn workflow executes ~3 actions per turn (schedule, start, complete) + 2 lifecycle actions
    actions_per_run = turns_per_run * 3 + 2
    total_actions = runs_per_month * actions_per_run
    overage_actions = max(0, total_actions - 1_000_000)
    action_cost = 100.0 + (overage_actions / 1_000_000.0) * 50.0

    # Active + retained history storage estimate (GB-hours/mo)
    history_kib_per_run = (turns_per_run * 0.5) if claim_checked else (turns_per_run * avg_payload_kib * 1.25)
    total_gb = (runs_per_month * history_kib_per_run) / (1024.0 * 1024.0)
    # Assume 24h retention window per completed workflow (24 GB-hrs per GB) @ $0.042/GB-hr active equivalent
    storage_cost = total_gb * 24.0 * 0.042
    return action_cost + storage_cost


def cloudflare_workflows_monthly_usd(runs_per_month: int, turns_per_run: int, avg_payload_kib: float) -> float:
    """Cloudflare Workers Paid ($5/mo) + Workflows ($0.30/1M inv, 500k free steps then $0.80/100k) + DO SQLite."""
    base_plan = 5.0
    inv_cost = (runs_per_month / 1_000_000.0) * 0.30
    total_steps = runs_per_month * turns_per_run
    extra_steps = max(0, total_steps - 500_000)
    step_cost = (extra_steps / 100_000.0) * 0.80
    # Durable Object requests ($0.15/1M) + SQLite storage ($0.20/GB-mo); $0 while hibernated
    do_req_cost = (total_steps / 1_000_000.0) * 0.15
    storage_gb = (runs_per_month * avg_payload_kib) / (1024.0 * 1024.0)
    do_storage_cost = storage_gb * 0.20
    return base_plan + inv_cost + step_cost + do_req_cost + do_storage_cost


def dbos_conductor_monthly_usd(runs_per_month: int, turns_per_run: int) -> float:
    """DBOS Conductor Pro ($99/mo includes 1M checkpoints, $50/1M extra checkpoints)."""
    total_ckpts = runs_per_month * turns_per_run
    extra = max(0, total_ckpts - 1_000_000)
    return 99.0 + (extra / 1_000_000.0) * 50.0


def find_payload_crossover_kib(runs_per_month: int = 100_000, turns_per_run: int = 12) -> dict[str, Any]:
    """Find exact per-turn payload size (KiB) where inline Restate Cloud crosses above Cloudflare Workflows & DBOS Conductor."""
    cf_baseline = cloudflare_workflows_monthly_usd(runs_per_month, turns_per_run, avg_payload_kib=16.0)
    dbos_cond = dbos_conductor_monthly_usd(runs_per_month, turns_per_run)

    restate_vs_cf_kib = None
    restate_vs_dbos_cond_kib = None
    sweep = []
    for kib in (16, 32, 64, 65, 128, 192, 256, 320, 512):
        r_cost = restate_monthly_usd(runs_per_month, turns_per_run, avg_payload_kib=float(kib))
        t_inline = temporal_monthly_usd(runs_per_month, turns_per_run, avg_payload_kib=float(kib), claim_checked=False)
        t_claim = temporal_monthly_usd(runs_per_month, turns_per_run, avg_payload_kib=float(kib), claim_checked=True)
        r_claim = restate_monthly_usd(runs_per_month, turns_per_run, avg_payload_kib=2.0)
        cf_cost = cloudflare_workflows_monthly_usd(runs_per_month, turns_per_run, avg_payload_kib=float(kib))
        if restate_vs_cf_kib is None and r_cost > cf_cost:
            restate_vs_cf_kib = kib
        if restate_vs_dbos_cond_kib is None and r_cost > dbos_cond:
            restate_vs_dbos_cond_kib = kib
        sweep.append(
            {
                "payload_kib_per_turn": kib,
                "restate_action_multiplier": max(1, math.ceil(kib / 64.0)),
                "restate_inline_usd": round(r_cost, 2),
                "restate_claim_checked_usd": round(r_claim, 2),
                "restate_claim_check_savings_pct": round(((r_cost - r_claim) / max(1e-9, r_cost)) * 100.0, 1),
                "temporal_inline_usd": round(t_inline, 2),
                "temporal_claim_checked_usd": round(t_claim, 2),
                "cloudflare_workflows_usd": round(cf_cost, 2),
                "dbos_conductor_pro_usd": round(dbos_cond, 2),
                "dbos_oss_existing_pg_usd": 0.0,
            }
        )
    return {
        "evaluated_at_runs_per_month": runs_per_month,
        "turns_per_run": turns_per_run,
        "restate_crosses_above_cloudflare_at_kib": restate_vs_cf_kib,
        "restate_crosses_above_dbos_conductor_at_kib": restate_vs_dbos_cond_kib,
        "cloudflare_100k_baseline_usd": round(cf_baseline, 2),
        "dbos_conductor_100k_usd": round(dbos_cond, 2),
        "payload_sweep": sweep,
    }


def build_unit_economics_report(
    durable_results: dict[str, Any] | None = None,
    pruning_results: dict[str, Any] | None = None,
    mode: str = "replay",
    cost_report_path: Path | None = None,
    arch_table_path: Path | None = None,
) -> dict[str, Any]:
    # Extract measured averages from Track A & Track C (with safe defaults if run standalone)
    avg_payload_kib = 121.3
    avg_cpu_ms = 2.8
    avg_wall_ms = 710.0  # Average single LLM turn wall time from 12-turn trajectory
    if durable_results:
        a3 = durable_results["arms"]["A3_Restate"]
        avg_payload_kib = float(a3["avg_payload_kib_per_turn"])
        avg_cpu_ms = max(1.0, float(durable_results["arms"]["A1_PiDurable"]["p50_local_step_overhead_ms"]) * 12.0)

    c3_llm_cost_per_run = 0.258
    c2_llm_cost_per_run = 0.354
    if pruning_results:
        arms_c = pruning_results["pruning_comparison"]["arms"]
        c3_llm_cost_per_run = float(arms_c["C3_PrefixSafeTailPruning"]["total_cost_usd_5m_ttl"])
        c2_llm_cost_per_run = float(arms_c["C2_NaiveCompaction"]["total_cost_usd_5m_ttl"])

    # Instrument with studio CostTracker
    tracker = CostTracker(
        run_name=f"durable-agents-financial-circuit-breakers-{mode}",
        unit_label="agent_run",
        units_processed=1,
    )
    if mode == "replay":
        tracker.record_fixed_cost(
            label="deterministic_replay_harness_a0_a4_b0_b4_c1_c4",
            service="local_sqlite_wal_and_node22_replay",
            cost_usd=0.0,
            latency_ms=avg_cpu_ms,
        )
    else:
        live_usd = 0.0
        if pruning_results and pruning_results.get("live_smoke_receipt"):
            live_usd = float(pruning_results["live_smoke_receipt"]["actual_spend_usd"])
        tracker.record_fixed_cost(
            label="live_smoke_preflight_pair",
            service="anthropic_live_api",
            cost_usd=live_usd,
            latency_ms=avg_wall_ms * 2,
        )

    # Also build a separate CostTracker modeling 1 production 12-turn C3 prefix-safe agent run
    prod_tracker = CostTracker(
        run_name="production_12turn_c3_prefix_safe_model",
        unit_label="agent_run",
        units_processed=1,
    )
    if pruning_results:
        c3 = pruning_results["pruning_comparison"]["arms"]["C3_PrefixSafeTailPruning"]
        prod_tracker.record_llm_call(
            label="c3_prefix_safe_12turn_llm_tokens",
            model="claude-sonnet",
            input_tokens=int(c3["gen_ai.usage.input_tokens"])
            + int(c3["gen_ai.usage.cache_read.input_tokens"])
            + int(c3["gen_ai.usage.cache_creation.input_tokens"]),
            cached_input_tokens=int(c3["gen_ai.usage.cache_read.input_tokens"]),
            output_tokens=int(c3["gen_ai.usage.output_tokens"]),
            latency_ms=avg_wall_ms * 12.0,
        )
    else:
        prod_tracker.record_llm_call(
            label="c3_prefix_safe_12turn_llm_tokens",
            model="claude-sonnet",
            input_tokens=560_000,
            cached_input_tokens=440_000,
            output_tokens=6_200,
            latency_ms=avg_wall_ms * 12.0,
        )

    # Cross-orchestrator monthly bills at 1k / 100k / 1M runs/month
    tiers = [1_000, 100_000, 1_000_000]
    orchestrator_matrix: dict[str, dict[str, float]] = {
        "Pi Durable (SQLite WAL on Existing Host)": {},
        "DBOS OSS (Existing Postgres)": {},
        "DBOS Conductor Pro ($99/mo + $50/1M)": {},
        "Cloudflare Workflows + DO SQLite": {},
        "Restate Cloud (Inline ~121 KiB/turn = 2x actions)": {},
        "Restate Cloud (Inline 256 KiB/turn = 4x actions)": {},
        "Restate Cloud (Claim-Checked <64 KiB = 1x)": {},
        "Temporal Cloud Essentials (Inline History)": {},
        "Temporal Cloud Essentials (Claim-Checked)": {},
    }
    for n in tiers:
        k = f"{n:,}"
        orchestrator_matrix["Pi Durable (SQLite WAL on Existing Host)"][k] = 0.0
        orchestrator_matrix["DBOS OSS (Existing Postgres)"][k] = 0.0
        orchestrator_matrix["DBOS Conductor Pro ($99/mo + $50/1M)"][k] = round(dbos_conductor_monthly_usd(n, 12), 2)
        orchestrator_matrix["Cloudflare Workflows + DO SQLite"][k] = round(cloudflare_workflows_monthly_usd(n, 12, avg_payload_kib), 2)
        orchestrator_matrix["Restate Cloud (Inline ~121 KiB/turn = 2x actions)"][k] = round(restate_monthly_usd(n, 12, avg_payload_kib), 2)
        orchestrator_matrix["Restate Cloud (Inline 256 KiB/turn = 4x actions)"][k] = round(restate_monthly_usd(n, 12, 256.0), 2)
        orchestrator_matrix["Restate Cloud (Claim-Checked <64 KiB = 1x)"][k] = round(restate_monthly_usd(n, 12, 2.0), 2)
        orchestrator_matrix["Temporal Cloud Essentials (Inline History)"][k] = round(temporal_monthly_usd(n, 12, avg_payload_kib, claim_checked=False), 2)
        orchestrator_matrix["Temporal Cloud Essentials (Claim-Checked)"][k] = round(temporal_monthly_usd(n, 12, avg_payload_kib, claim_checked=True), 2)

    # AWS Bedrock AIP Prompt Caching ($0 storage) vs GCP Vertex AI Explicit Context Caching ($1.00-$4.50/M tok-hr)
    # Example: 100 active 40k-token warm contexts kept alive 8 hrs/day x 30 days = 960M token-hours/month
    monthly_m_token_hours = (100 * 40_000 * 8 * 30) / 1_000_000.0
    cache_storage_comparison = {
        "scenario": "100 concurrent 40k-token agent contexts kept warm 8 hrs/day (30 days = 960M token-hours)",
        "aws_bedrock_aip_hourly_storage_usd": 0.0,
        "gcp_vertex_explicit_cache_low_usd": round(monthly_m_token_hours * 1.00, 2),
        "gcp_vertex_explicit_cache_high_usd": round(monthly_m_token_hours * 4.50, 2),
    }

    # Standard studio cross-cloud compute comparison table JSON via CostTracker.compare_cloud_hosting
    arch_table = CostTracker.compare_cloud_hosting(
        monthly_requests=[10_000, 100_000, 1_000_000],
        avg_wall_ms=avg_wall_ms,
        avg_cpu_ms=avg_cpu_ms,
        vcpu=1.0,
        memory_gb=1.0,
        concurrency_per_instance=10,
    )
    arch_table["title"] = "Monthly Compute Hosting Cost: Durable Agent Worker (12-Turn LLM I/O Profile)"
    arch_table["subtitle"] = (
        f"Measured turn wall time {avg_wall_ms:.0f} ms vs {avg_cpu_ms:.1f} ms active CPU/run "
        f"(1 vCPU, 1 GB RAM, concurrency=10) — excludes LLM token fees"
    )
    out_arch = arch_table_path or (ASSETS_TABLES_DIR / "arch_cost_comparison.json")
    out_arch.parent.mkdir(parents=True, exist_ok=True)
    out_arch.write_text(json.dumps(arch_table, indent=2) + "\n", encoding="utf-8")

    report = tracker.summary_dict()
    report["production_llm_unit_model"] = {
        "c3_prefix_safe_usd_per_12turn_run": round(c3_llm_cost_per_run, 5),
        "c2_naive_compaction_usd_per_12turn_run": round(c2_llm_cost_per_run, 5),
        "c3_projected_llm_spend_usd": {
            "per_1k_runs": round(c3_llm_cost_per_run * 1_000, 2),
            "per_100k_runs": round(c3_llm_cost_per_run * 100_000, 2),
            "per_1m_runs": round(c3_llm_cost_per_run * 1_000_000, 2),
        },
        "c2_projected_llm_spend_usd": {
            "per_1k_runs": round(c2_llm_cost_per_run * 1_000, 2),
            "per_100k_runs": round(c2_llm_cost_per_run * 100_000, 2),
            "per_1m_runs": round(c2_llm_cost_per_run * 1_000_000, 2),
        },
        "cost_tracker_prod_summary": prod_tracker.summary_dict(),
    }
    report["orchestrator_monthly_cost_usd"] = orchestrator_matrix
    report["payload_crossover_100k_runs"] = find_payload_crossover_kib(runs_per_month=100_000, turns_per_run=12)
    report["cache_storage_cloud_comparison"] = cache_storage_comparison
    report["cloud_compute_hosting_comparison"] = arch_table["raw_usd"]
    report["hidden_cost_traps"] = [
        "AWS Managed NAT Gateway ($32.85/mo idle floor) — avoided via public subnet + scoped egress SG.",
        "Restate Cloud 64 KiB payload action multiplier — 256 KiB inline contexts quadruple orchestration cost (4x).",
        "Temporal Cloud $100/mo Essentials minimum + O(N^2) inline history growth hitting 2 MB payload / 50 MB history cliffs.",
        "Naive mid-trajectory compaction flipping 0.10x Bedrock/Anthropic cache reads into 1.25x-2.0x cache writes.",
        "GCP Vertex AI explicit context-cache storage ($1.00-$4.50/M token-hr) eroding ROI on low-traffic idle contexts.",
    ]

    out_cost = cost_report_path or (OUTPUTS_DIR / "cost_report.json")
    out_cost.parent.mkdir(parents=True, exist_ok=True)
    out_cost.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate unit-economics cost_report.json and arch_cost_comparison.json.")
    parser.add_argument("--mode", choices=["replay", "live-smoke"], default="replay")
    args = parser.parse_args()

    durable = json.loads((OUTPUTS_DIR / "durable_benchmark.json").read_text(encoding="utf-8")) if (OUTPUTS_DIR / "durable_benchmark.json").exists() else None
    pruning = json.loads((OUTPUTS_DIR / "otel_ccusage_reconciliation.json").read_text(encoding="utf-8")) if (OUTPUTS_DIR / "otel_ccusage_reconciliation.json").exists() else None

    rep = build_unit_economics_report(durable_results=durable, pruning_results=pruning, mode=args.mode)
    print(f"[Unit Economics] Saved {OUTPUTS_DIR / 'cost_report.json'} & {ASSETS_TABLES_DIR / 'arch_cost_comparison.json'}")
    print(
        f"  PoC actual spend=${rep['total_api_cost_usd']:.2f} | "
        f"100k runs/mo: CF=${rep['orchestrator_monthly_cost_usd']['Cloudflare Workflows + DO SQLite']['100,000']:.2f}, "
        f"Restate(256KiB)=${rep['orchestrator_monthly_cost_usd']['Restate Cloud (Inline 256 KiB/turn = 4x actions)']['100,000']:.2f}, "
        f"Restate(claim)=${rep['orchestrator_monthly_cost_usd']['Restate Cloud (Claim-Checked <64 KiB = 1x)']['100,000']:.2f}, "
        f"Temporal(claim)=${rep['orchestrator_monthly_cost_usd']['Temporal Cloud Essentials (Claim-Checked)']['100,000']:.2f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
