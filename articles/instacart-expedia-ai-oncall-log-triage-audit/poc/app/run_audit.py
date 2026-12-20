#!/usr/bin/env python3
"""Reproducible $0.00 CLI entrypoint for the Instacart & Expedia AI on-call triage audit.

Generates the 50-incident OTel corpus (`seed=42`), executes all six triage strategies,
runs the 90-alert Kubernetes storm simulation and 10-second live polling sweep, computes
CostTracker FinOps unit economics across 100-50,000 monthly incidents, writes JSON
receipts into `outputs/`, and prints a concise JSON summary to stdout.

Supports Break-It-On-Purpose perturbations via `--perturbation`:
  - `none`                : Full baseline audit + writes all JSON receipts to `outputs/`
  - `unclustered-storm`   : Disables Drain3/OTel storm gate on the 90-alert K8s cascade
  - `naive-10s-poll`      : Disables state-delta watchdog on 60-min 10-second Spark polling
  - `error-only-filter`   : Drops WARN/INFO lines before Drain3 (breaks 34-hr WARN recall)
  - `over-aggressive-mask`: Masks all numerics in Drain3 (blurs 14% JVM heap & exit 137)
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

# Ensure sibling imports work whether executed from `poc/` or workspace root
APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from corpus_generator import generate_corpus, save_corpus_summary  # noqa: E402
from drain_miner import build_anomaly_dossier  # noqa: E402
from finops_model import build_finops_report  # noqa: E402
from triage_harness import (  # noqa: E402
    run_alert_storm_simulation,
    run_benchmark_suite,
    run_polling_simulation,
)


def run_perturbation_demo(perturbation: str, seed: int = 42) -> dict[str, Any]:
    """Execute one targeted Break-It-On-Purpose perturbation and return before/after delta.

    Args:
        perturbation: Guardrail failure mode to trigger.
        seed: Deterministic seed matching the main audit run.

    Returns:
        Compact verbatim receipt dict contrasting guarded vs. perturbed behavior.
    """
    if perturbation == "unclustered-storm":
        storm = run_alert_storm_simulation(seed=seed)
        return {
            "perturbation": "unclustered-storm",
            "guardrail_disabled": "Drain3 + OTel Resource AlertStormGate",
            "alerts_fired_under_3_min": storm["total_alerts"],
            "guarded_llm_passes": storm["drain3_otel_storm_gate"]["llm_passes_spawned"],
            "perturbed_llm_passes": storm["unclustered_parallel_fanout"]["llm_passes_spawned"],
            "storm_duplication_multiplier_x": storm["unclustered_parallel_fanout"]["storm_duplication_multiplier"],
            "guarded_storm_cost_usd": storm["drain3_otel_storm_gate"]["total_storm_cost_usd"],
            "perturbed_storm_cost_usd": storm["unclustered_parallel_fanout"]["total_storm_cost_usd"],
            "cost_explosion_factor_x": storm["cost_reduction_factor_x"],
            "status": "GUARDRAIL_BYPASSED_52X_REDUNDANT_FANOUT",
        }

    if perturbation == "naive-10s-poll":
        poll = run_polling_simulation()
        s60 = poll["duration_sweeps"][-1]
        return {
            "perturbation": "naive-10s-poll",
            "guardrail_disabled": "Deterministic State-Delta Watchdog (60-min Spark deploy)",
            "total_10s_polls": s60["total_polls"],
            "guarded_llm_wakeups": s60["delta_gated_polling"]["llm_wakeups"],
            "perturbed_llm_calls": s60["naive_10s_polling"]["llm_calls"],
            "guarded_input_tokens": s60["delta_gated_polling"]["cumulative_input_tokens"],
            "perturbed_input_tokens": s60["naive_10s_polling"]["cumulative_input_tokens"],
            "reread_token_share_pct": s60["naive_10s_polling"]["reread_token_share_pct"],
            "guarded_deploy_cost_usd": s60["delta_gated_polling"]["cost_sonnet_usd"],
            "perturbed_uncached_cost_usd": s60["naive_10s_polling"]["cost_uncached_sonnet_usd"],
            "perturbed_cached_cost_usd": s60["naive_10s_polling"]["cost_cached_sonnet_usd"],
            "status": "QUADRATIC_ON2_POLLING_CLIFF_TRIGGERED",
        }

    bundles = generate_corpus(seed=seed, count=50)
    if perturbation == "error-only-filter":
        base_ok = sum(
            1 for b in bundles if b.fault_class == "buried_warn_smoking_gun" and build_anomaly_dossier(b).smoking_gun_preserved
        )
        pert_ok = sum(
            1
            for b in bundles
            if b.fault_class == "buried_warn_smoking_gun"
            and build_anomaly_dossier(b, error_only_filter=True).smoking_gun_preserved
        )
        return {
            "perturbation": "error-only-filter",
            "guardrail_disabled": "Drain3 WARN/INFO Novelty Retention",
            "fault_class_tested": "buried_warn_smoking_gun (10 incidents)",
            "guarded_smoking_gun_recall": f"{base_ok}/10",
            "perturbed_smoking_gun_recall": f"{pert_ok}/10",
            "status": "SILENT_RECALL_COLLAPSE_ON_34HR_WARN",
        }

    if perturbation == "over-aggressive-mask":
        oom_bundles = [b for b in bundles if b.fault_class == "offheap_python_driver_oom"]
        base_ok = sum(1 for b in oom_bundles if build_anomaly_dossier(b).smoking_gun_preserved)
        pert_ok = sum(
            1 for b in oom_bundles if build_anomaly_dossier(b, over_aggressive_mask=True).smoking_gun_preserved
        )
        return {
            "perturbation": "over-aggressive-mask",
            "guardrail_disabled": "Diagnostic Metric Preservation in Drain3 Masking",
            "fault_class_tested": "offheap_python_driver_oom (10 incidents)",
            "guarded_metric_preservation": f"{base_ok}/10",
            "perturbed_metric_preservation": f"{pert_ok}/10",
            "status": "DIAGNOSTIC_HEAP_AND_EXIT_137_ERASED",
        }

    raise ValueError(f"Unsupported perturbation mode: {perturbation}")


def run_full_audit(seed: int = 42, output_dir: Path | None = None) -> dict[str, Any]:
    """Run the full 50-incident benchmark + simulations and write all JSON receipts.

    Args:
        seed: Deterministic PRNG seed (`default=42`).
        output_dir: Optional directory for output JSONs (defaults to `poc/outputs/`).

    Returns:
        Compact summary dictionary suitable for verbatim CLI stdout capture.
    """
    out_dir = output_dir or (POC_DIR / "outputs")
    data_dir = POC_DIR / "data"
    out_dir.mkdir(parents=True, exist_ok=True)

    bundles = generate_corpus(seed=seed, count=50)
    corpus_summary = save_corpus_summary(bundles, data_dir / "incidents_50_summary.json")

    strategies = run_benchmark_suite(bundles, seed=seed)
    storm_sim = run_alert_storm_simulation(seed=seed)
    polling_sim = run_polling_simulation()
    cost_report = build_finops_report(strategies, out_dir / "cost_report.json")

    # Compute exact Drain3 compression statistics directly across all 50 bundles
    dossiers = [build_anomaly_dossier(b) for b in bundles]
    drain_stats = {
        "avg_compression_pct": round(
            (sum(d.token_compression_ratio for d in dossiers) / len(dossiers)) * 100.0, 2
        ),
        "min_compression_pct": round(min(d.token_compression_ratio for d in dossiers) * 100.0, 2),
        "max_compression_pct": round(max(d.token_compression_ratio for d in dossiers) * 100.0, 2),
        "smoking_guns_preserved": sum(1 for d in dossiers if d.smoking_gun_preserved),
        "total_incidents": len(dossiers),
        "avg_parse_latency_ms": round(sum(d.parse_latency_ms for d in dossiers) / len(dossiers), 2),
    }

    audit_payload = {
        "seed": seed,
        "local_replay_cost_usd": 0.0,
        "corpus": {
            "incident_count": corpus_summary["incident_count"],
            "fault_class_counts": corpus_summary["fault_class_counts"],
            "raw_token_min": corpus_summary["raw_token_min"],
            "raw_token_median": corpus_summary["raw_token_median"],
            "raw_token_max": corpus_summary["raw_token_max"],
            "raw_token_mean": corpus_summary["raw_token_mean"],
        },
        "drain3_measured_reduction": drain_stats,
        "strategies": strategies,
    }

    (out_dir / "audit_results.json").write_text(json.dumps(audit_payload, indent=2) + "\n", encoding="utf-8")
    (out_dir / "alert_storm_sim.json").write_text(json.dumps(storm_sim, indent=2) + "\n", encoding="utf-8")
    (out_dir / "polling_sim.json").write_text(json.dumps(polling_sim, indent=2) + "\n", encoding="utf-8")

    # Build crisp stdout receipt (ideal 22-line payload for live terminal screenshots)
    by_id = {s["strategy_id"]: s for s in strategies}
    sweep_25k = next(row for row in cost_report["monthly_volume_sweep"] if row["monthly_incidents"] == 25_000)
    poll_60 = polling_sim["duration_sweeps"][-1]

    return {
        "audit_corpus": f"50 OTel incidents ({corpus_summary['raw_token_min']:,}-{corpus_summary['raw_token_max']:,} raw tokens, seed={seed})",
        "local_replay_spend_usd": 0.0,
        "drain3_avg_token_reduction_pct": drain_stats["avg_compression_pct"],
        "drain3_smoking_guns_preserved": f"{drain_stats['smoking_guns_preserved']}/50",
        "raw_log_stuffing_accuracy_pct": by_id["raw_log_stuffing"]["root_cause_accuracy_pct"],
        "raw_log_stuffing_hallucination_pct": by_id["raw_log_stuffing"]["hallucination_false_attribution_pct"],
        "drain3_prefilter_accuracy_pct": by_id["drain3_entropy_prefilter"]["root_cause_accuracy_pct"],
        "storm_gated_tool_query_accuracy_pct": by_id["storm_gated_static_prefix_mcp"]["root_cause_accuracy_pct"],
        "instacart_unclustered_25k_mo_usd": sweep_25k["strategies"]["Unclustered 3-MCP Multi-Agent (Instacart Pattern)"]["llm_only_usd"],
        "storm_gated_static_25k_mo_usd": sweep_25k["strategies"]["Storm-Gated Static-Prefix Tool-Query"]["llm_only_usd"],
        "drain3_prefilter_25k_mo_usd": sweep_25k["strategies"]["Drain3 + Entropy Pre-Filter"]["llm_only_usd"],
        "datadog_25k_log_baseline_usd": sweep_25k["observability_baseline"]["datadog_full_index_usd"],
        "storm_90_alerts_passes_unclustered_vs_gated": f"{storm_sim['unclustered_parallel_fanout']['llm_passes_spawned']} -> {storm_sim['drain3_otel_storm_gate']['llm_passes_spawned']}",
        "polling_60m_tokens_naive_vs_delta_gated": f"{poll_60['naive_10s_polling']['cumulative_input_tokens']:,} -> {poll_60['delta_gated_polling']['cumulative_input_tokens']:,}",
    }


def main() -> int:
    """CLI entrypoint parsing flags and emitting structured JSON receipt to stdout."""
    parser = argparse.ArgumentParser(description="Run Instacart & Expedia AI on-call triage audit ($0.00 local replay).")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic seed (default: 42).")
    parser.add_argument(
        "--perturbation",
        choices=("none", "unclustered-storm", "naive-10s-poll", "error-only-filter", "over-aggressive-mask"),
        default="none",
        help="Optional Break-It-On-Purpose guardrail perturbation.",
    )
    parser.add_argument("--output-dir", type=Path, default=None, help="Optional override for JSON output directory.")
    args = parser.parse_args()

    if args.perturbation != "none":
        receipt = run_perturbation_demo(args.perturbation, seed=args.seed)
        print(json.dumps(receipt, indent=2))
        return 0

    summary = run_full_audit(seed=args.seed, output_dir=args.output_dir)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
