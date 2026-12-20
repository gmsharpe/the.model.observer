#!/usr/bin/env python3
"""Experiment 3: Combined Cell Architecture + OpenTelemetry FinOps Audit Runner.

Orchestrates Experiments 1 (`cell_sim.py`) and 2 (`otel_sim.py`), records
local PoC spend ($0.00) and extrapolated monthly cloud/observability spend via
`shared/poc_tools/cost_tracker.py` (`CostTracker`), writes deterministic JSON
receipts into `poc/outputs/`, and prints a concise JSON summary to stdout.

CLI Usage:
    python app/run_audit.py
    python app/run_audit.py --perturbation error-storm-5x
    python app/run_audit.py --perturbation unpinned-shuffle
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
DEFAULT_OUTPUT_DIR = POC_DIR / "outputs"

# Allow running both from `poc/` (`python app/run_audit.py`) and as module import
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from cell_sim import (  # noqa: E402
    CELL_TOPOLOGIES,
    compute_monthly_compute_economics,
    run_cell_fault_suite,
)
from otel_sim import (  # noqa: E402
    RPS_TIERS,
    evaluate_otel_topology_at_rps,
    run_otel_finops_suite,
)


def _load_cost_tracker_cls():
    """Import studio CostTracker from shared/poc_tools when present, else use local shim."""
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "shared" / "poc_tools" / "cost_tracker.py"
        if candidate.exists():
            if str(candidate.parent) not in sys.path:
                sys.path.insert(0, str(candidate.parent))
            from cost_tracker import CostTracker  # type: ignore

            return CostTracker

    # Portable zero-dependency fallback when run completely standalone (e.g., Google Colab)
    @dataclass
    class _StandaloneEvent:
        label: str
        model_or_service: str
        unit_cost_override_usd: float = 0.0
        latency_ms: float = 0.0
        cost_usd: float = 0.0

    @dataclass
    class _StandaloneCostTracker:
        run_name: str
        unit_label: str = "tier"
        units_processed: int = 1
        events: list[_StandaloneEvent] = field(default_factory=list)
        _start_ts: float = field(default_factory=time.perf_counter)

        def __enter__(self) -> "_StandaloneCostTracker":
            self._start_ts = time.perf_counter()
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            self.total_wall_seconds = time.perf_counter() - self._start_ts

        def record_fixed_cost(self, label: str, service: str, cost_usd: float, latency_ms: float = 0.0) -> float:
            self.events.append(_StandaloneEvent(label, service, cost_usd, latency_ms, cost_usd))
            return cost_usd

        def summary_dict(self) -> dict[str, Any]:
            total = sum(e.cost_usd for e in self.events)
            units = max(1, self.units_processed)
            return {
                "run_name": self.run_name,
                "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "unit_label": self.unit_label,
                "units_processed": units,
                "total_events": len(self.events),
                "total_api_cost_usd": round(total, 6),
                "cost_per_unit_usd": round(total / units, 6),
                "events": [asdict(e) for e in self.events],
            }

        def save_report(self, output_path: Path) -> dict[str, Any]:
            data = self.summary_dict()
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            return data

    return _StandaloneCostTracker


CostTracker = _load_cost_tracker_cls()

# Named combined architecture bundles audited end-to-end
COMBINED_ARCHITECTURES: list[dict[str, str]] = [
    {
        "key": "single_cluster_edge_ottl",
        "label": "Single Multi-AZ + Edge OTTL",
        "cell_key": "single_multi_az",
        "otel_key": "edge_head_sampled_ottl",
    },
    {
        "key": "shuffle_sharded_edge_ottl",
        "label": "Shuffle-Sharded Multi-AZ + Edge OTTL",
        "cell_key": "shuffle_sharded_multi_az",
        "otel_key": "edge_head_sampled_ottl",
    },
    {
        "key": "cells_4_local_tail",
        "label": "4 Regional Cells + Cell-Local Tail",
        "cell_key": "cells_4_regional",
        "otel_key": "per_cell_local_tail",
    },
    {
        "key": "cells_4_central_otel",
        "label": "4 Regional Cells + Central 2-Tier OTel",
        "cell_key": "cells_4_regional",
        "otel_key": "centralized_2tier_gateway",
    },
    {
        "key": "cells_16_central_otel",
        "label": "16 Regional Cells + Central 2-Tier OTel",
        "cell_key": "cells_16_regional",
        "otel_key": "centralized_2tier_gateway",
    },
]


def run_full_audit(
    seed: int = 42,
    perturbation: str = "none",
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute Experiments 1, 2, and 3 and persist all JSON receipts.

    Args:
        seed: Deterministic PRNG seed (`42` by default).
        perturbation: Optional Break-It-On-Purpose failure perturbation:
            - ``"none"``: Baseline steady-state audit (single-AZ pinned slots).
            - ``"error-storm-5x"``: Injects a 5x multi-cell error storm into the
              OTel collector tier, triggering shared-fate drops in the central ring.
            - ``"unpinned-shuffle"``: Disables single-AZ zonal slot pinning so
              Spark/Ray shuffles incur $0.02/GB cross-AZ transfer taxes.
        output_dir: Optional directory for writing JSON receipts (skipped if None).

    Returns:
        Combined audit summary dictionary written to `audit_results.json`.
    """
    error_storm_5x = perturbation == "error-storm-5x"
    unpinned_shuffle = perturbation == "unpinned-shuffle"

    t0 = time.perf_counter()
    with CostTracker(
        run_name=f"capital-one-cell-otel-audit-{perturbation}",
        unit_label="rps_tier",
        units_processed=len(RPS_TIERS),
    ) as tracker:
        # Step 1: Run Cell Topology & Blast-Radius Fault-Injection Simulator
        t_cell = time.perf_counter()
        cell_results = run_cell_fault_suite(seed=seed, unpinned_shuffle=unpinned_shuffle)
        tracker.record_fixed_cost(
            label="exp1_cell_fault_simulation",
            service="local-python-replay",
            cost_usd=0.0,
            latency_ms=round((time.perf_counter() - t_cell) * 1000.0, 2),
        )

        # Step 2: Run OpenTelemetry Telemetry & Cross-AZ FinOps Simulator
        t_otel = time.perf_counter()
        otel_results = run_otel_finops_suite(cell_count=4, error_storm_5x=error_storm_5x)
        tracker.record_fixed_cost(
            label="exp2_otel_finops_simulation",
            service="local-python-replay",
            cost_usd=0.0,
            latency_ms=round((time.perf_counter() - t_otel) * 1000.0, 2),
        )

        # Step 3: Build Combined Monthly TCO & Overpay Matrix across all 6 RPS tiers
        t_comb = time.perf_counter()
        combined_matrix: list[dict[str, Any]] = []
        for tier in RPS_TIERS:
            rps = tier["rps"]
            tenants = tier["tenants"]
            bundles: dict[str, Any] = {}
            for bundle in COMBINED_ARCHITECTURES:
                c_key = bundle["cell_key"]
                o_key = bundle["otel_key"]
                c_spec = CELL_TOPOLOGIES[c_key]
                stranded_pct = cell_results["topologies"][c_key]["fault_scenarios"][
                    "ray_vs_spark_contention"
                ]["stranded_idle_capacity_pct"]
                c_econ = compute_monthly_compute_economics(
                    c_spec,
                    rps=rps,
                    stranded_idle_pct=stranded_pct,
                    unpinned_shuffle=unpinned_shuffle,
                )
                o_econ = evaluate_otel_topology_at_rps(
                    o_key,
                    rps=rps,
                    cell_count=c_spec.cell_count,
                    error_storm_5x=error_storm_5x,
                )
                grafana_combined = round(c_econ["total_monthly_compute_usd"] + o_econ["grafana_total_monthly_usd"], 2)
                datadog_combined = round(c_econ["total_monthly_compute_usd"] + o_econ["datadog_total_monthly_usd"], 2)
                bundles[bundle["key"]] = {
                    "label": bundle["label"],
                    "compute_monthly_usd": c_econ["total_monthly_compute_usd"],
                    "fixed_floor_usd": c_econ["monthly_fixed_floor_usd"],
                    "cross_az_shuffle_usd": c_econ["monthly_cross_az_shuffle_usd"],
                    "otel_gateway_infra_usd": o_econ["gateway_infra_total_usd"],
                    "otel_cross_az_usd": o_econ["cross_az_transfer_usd"],
                    "grafana_combined_monthly_usd": grafana_combined,
                    "datadog_combined_monthly_usd": datadog_combined,
                    "poison_pill_blast_radius_pct": cell_results["topologies"][c_key]["fault_scenarios"][
                        "poison_pill_noisy_neighbor"
                    ]["pct_tenants_impacted"],
                    "upgrade_blast_radius_pct": cell_results["topologies"][c_key]["fault_scenarios"][
                        "botched_k8s_karpenter_upgrade"
                    ]["pct_tenants_impacted"],
                    "storm_5x_healthy_drop_pct": o_econ["storm_5x_healthy_cell_drop_pct"],
                    "active_storm_drop_pct": o_econ["active_storm_drop_pct"],
                }

            # Compute exact overpay ratios vs. Single Multi-AZ + Edge OTTL (Grafana Cloud Pro)
            base_g = bundles["single_cluster_edge_ottl"]["grafana_combined_monthly_usd"]
            for b_data in bundles.values():
                b_data["overpay_ratio_vs_baseline_grafana"] = round(
                    b_data["grafana_combined_monthly_usd"] / max(0.01, base_g), 2
                )

            combined_matrix.append(
                {
                    "rps": rps,
                    "tenants": tenants,
                    "bundles": bundles,
                }
            )

        tracker.record_fixed_cost(
            label="exp3_combined_crossover_matrix",
            service="local-python-replay",
            cost_usd=0.0,
            latency_ms=round((time.perf_counter() - t_comb) * 1000.0, 2),
        )

    # Extract headline numbers for concise terminal receipts & automated assertions
    tier_50 = next(r for r in combined_matrix if r["rps"] == 50)["bundles"]
    tier_250 = next(r for r in combined_matrix if r["rps"] == 250)["bundles"]
    tier_1000 = next(r for r in combined_matrix if r["rps"] == 1000)["bundles"]
    tier_5000 = next(r for r in combined_matrix if r["rps"] == 5000)["bundles"]
    tier_25000 = next(r for r in combined_matrix if r["rps"] == 25000)["bundles"]

    headline_summary = {
        "local_poc_replay_cost_usd": 0.0,
        "perturbation_active": perturbation,
        "seed": seed,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        "shuffle_sharding_poison_pill_blast_radius_pct": cell_results["topologies"]["shuffle_sharded_multi_az"][
            "fault_scenarios"
        ]["poison_pill_noisy_neighbor"]["pct_tenants_impacted"],
        "cells_4_poison_pill_blast_radius_pct": cell_results["topologies"]["cells_4_regional"]["fault_scenarios"][
            "poison_pill_noisy_neighbor"
        ]["pct_tenants_impacted"],
        "cells_16_upgrade_blast_radius_pct": cell_results["topologies"]["cells_16_regional"]["fault_scenarios"][
            "botched_k8s_karpenter_upgrade"
        ]["pct_tenants_impacted"],
        "overpay_4cell_central_at_50_rps": tier_50["cells_4_central_otel"]["overpay_ratio_vs_baseline_grafana"],
        "overpay_16cell_central_at_50_rps": tier_50["cells_16_central_otel"]["overpay_ratio_vs_baseline_grafana"],
        "overpay_16cell_central_at_250_rps": tier_250["cells_16_central_otel"]["overpay_ratio_vs_baseline_grafana"],
        "overpay_16cell_central_at_5000_rps": tier_5000["cells_16_central_otel"]["overpay_ratio_vs_baseline_grafana"],
        "overpay_16cell_central_at_25000_rps": tier_25000["cells_16_central_otel"][
            "overpay_ratio_vs_baseline_grafana"
        ],
        "monthly_cross_az_shuffle_at_1000_rps_usd": tier_1000["cells_4_central_otel"]["cross_az_shuffle_usd"],
        "otel_central_cross_az_tax_at_5000_rps_usd": tier_5000["cells_4_central_otel"]["otel_cross_az_usd"],
        "grafana_tail_sampling_payback_rps": otel_results["payback_crossovers"][
            "grafana_cloud_pro_vs_unfiltered"
        ]["payback_rps"],
        "datadog_tail_sampling_payback_rps": otel_results["payback_crossovers"][
            "datadog_apm_pro_vs_unfiltered"
        ]["payback_rps"],
        "central_gateway_active_healthy_cell_drop_pct": tier_1000["cells_4_central_otel"]["active_storm_drop_pct"],
        "central_gateway_5x_storm_healthy_drop_pct": tier_1000["cells_4_central_otel"]["storm_5x_healthy_drop_pct"],
        "local_tail_5x_storm_healthy_drop_pct": tier_1000["cells_4_local_tail"]["storm_5x_healthy_drop_pct"],
    }

    audit_payload = {
        "headline": headline_summary,
        "combined_rps_matrix": combined_matrix,
        "payback_crossovers": otel_results["payback_crossovers"],
        "cell_fault_summary": {
            k: {
                "label": v["label"],
                "fixed_floor_usd": v["fixed_infrastructure_floor"]["monthly_fixed_floor_usd"],
                "poison_pill_pct": v["fault_scenarios"]["poison_pill_noisy_neighbor"]["pct_tenants_impacted"],
                "upgrade_pct": v["fault_scenarios"]["botched_k8s_karpenter_upgrade"]["pct_tenants_impacted"],
                "ray_p99_wait_sec": v["fault_scenarios"]["ray_vs_spark_contention"]["ray_gang_p99_queue_delay_sec"],
                "stranded_idle_pct": v["fault_scenarios"]["ray_vs_spark_contention"]["stranded_idle_capacity_pct"],
            }
            for k, v in cell_results["topologies"].items()
        },
    }

    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "cell_fault_results.json").write_text(
            json.dumps(cell_results, indent=2) + "\n", encoding="utf-8"
        )
        (output_dir / "otel_finops_results.json").write_text(
            json.dumps(otel_results, indent=2) + "\n", encoding="utf-8"
        )
        (output_dir / "audit_results.json").write_text(
            json.dumps(audit_payload, indent=2) + "\n", encoding="utf-8"
        )
        tracker.save_report(output_dir / "cost_report.json")

    return audit_payload


def main() -> int:
    """CLI entrypoint printing concise structured JSON audit telemetry to stdout."""
    parser = argparse.ArgumentParser(
        description="Run the $0.00 Cell Architecture + OpenTelemetry FinOps Field Audit."
    )
    parser.add_argument("--seed", type=int, default=42, help="Deterministic PRNG seed (default: 42).")
    parser.add_argument(
        "--perturbation",
        choices=["none", "error-storm-5x", "unpinned-shuffle"],
        default="none",
        help="Optional Break-It-On-Purpose failure injection.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Output directory for JSON receipts (default: poc/outputs).",
    )
    parser.add_argument(
        "--no-write",
        action="store_true",
        help="Compute and print stdout JSON without overwriting saved poc/outputs/*.json.",
    )
    args = parser.parse_args()

    out_dir = None if args.no_write else args.output_dir
    payload = run_full_audit(seed=args.seed, perturbation=args.perturbation, output_dir=out_dir)
    print(json.dumps(payload["headline"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
