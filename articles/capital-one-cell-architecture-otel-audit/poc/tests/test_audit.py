"""Verification suite for Cell Architecture + OpenTelemetry FinOps Audit PoC.

Verifies mathematical invariants across Experiments 1, 2, and 3:
    1. Determinism: identical seeds yield bit-identical JSON results.
    2. Shuffle sharding shrinks noisy-neighbor blast radius to <= 1/60 (1.67%)
       without paying a multi-cluster EKS/NAT fixed infrastructure floor.
    3. Multi-cell isolation cuts botched upgrade blast radius to exactly 1/N.
    4. Centralized 2-tier OTel incurs cross-AZ transfer tax on 100% of raw spans
       and drops healthy-cell spans during a 5x error storm (shared fate), whereas
       cell-local tail sampling and edge OTTL keep healthy-cell drops at 0.0%.
    5. Backend pricing divergence: Grafana Cloud Pro (volume-billed) hits tail-sampling
       payback at a materially lower RPS than Datadog APM Pro (host-bundled).
    6. Perturbation toggles (`error-storm-5x`, `unpinned-shuffle`) visibly trip the
       expected failure and billing cliffs.
"""

from __future__ import annotations

from pathlib import Path
import sys

POC_DIR = Path(__file__).resolve().parents[1]
APP_DIR = POC_DIR / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from cell_sim import (  # noqa: E402
    CELL_TOPOLOGIES,
    compute_fixed_infrastructure_floor,
    run_cell_fault_suite,
)
from otel_sim import (  # noqa: E402
    evaluate_otel_topology_at_rps,
    run_otel_finops_suite,
)
from run_audit import run_full_audit  # noqa: E402


def test_determinism_across_runs() -> None:
    """Identical seed runs must produce byte-identical audit metrics (excluding wall ms)."""
    run_a = run_full_audit(seed=42, perturbation="none", output_dir=None)
    run_b = run_full_audit(seed=42, perturbation="none", output_dir=None)
    run_a["headline"].pop("elapsed_ms")
    run_b["headline"].pop("elapsed_ms")
    assert run_a == run_b


def test_shuffle_sharding_blast_radius_and_floor_invariant() -> None:
    """Shuffle sharding must cut noisy-neighbor impact to <= 1/60 without 4-cell fixed floor."""
    suite = run_cell_fault_suite(seed=42)
    shuffle = suite["topologies"]["shuffle_sharded_multi_az"]
    cells_4 = suite["topologies"]["cells_4_regional"]

    blast_pct = shuffle["fault_scenarios"]["poison_pill_noisy_neighbor"]["pct_tenants_impacted"]
    # C(16, 2) = 120 shards -> theoretical 0.83%, strictly <= 1/60 (1.67%)
    assert blast_pct <= (100.0 / 60.0)
    assert blast_pct < cells_4["fault_scenarios"]["poison_pill_noisy_neighbor"]["pct_tenants_impacted"]

    # Single-cluster shuffle sharding avoids 4x EKS + 12x NAT fixed floor
    shuffle_floor = compute_fixed_infrastructure_floor(CELL_TOPOLOGIES["shuffle_sharded_multi_az"])
    cells_4_floor = compute_fixed_infrastructure_floor(CELL_TOPOLOGIES["cells_4_regional"])
    assert shuffle_floor["monthly_fixed_floor_usd"] < cells_4_floor["monthly_fixed_floor_usd"] / 3.0


def test_multi_cell_bounds_botched_upgrade_blast_radius() -> None:
    """Physical multi-cell clusters must bound bad K8s/Karpenter upgrades to 1/N."""
    suite = run_cell_fault_suite(seed=42)
    assert suite["topologies"]["single_multi_az"]["fault_scenarios"]["botched_k8s_karpenter_upgrade"]["pct_tenants_impacted"] == 100.0
    assert suite["topologies"]["shuffle_sharded_multi_az"]["fault_scenarios"]["botched_k8s_karpenter_upgrade"]["pct_tenants_impacted"] == 100.0
    assert suite["topologies"]["cells_4_regional"]["fault_scenarios"]["botched_k8s_karpenter_upgrade"]["pct_tenants_impacted"] == 25.0
    assert suite["topologies"]["cells_16_regional"]["fault_scenarios"]["botched_k8s_karpenter_upgrade"]["pct_tenants_impacted"] == 6.25


def test_centralized_otel_cross_az_tax_and_shared_fate_storm() -> None:
    """Central 2-tier OTel pays cross-AZ tax and drops healthy-cell spans under 5x storm."""
    central = evaluate_otel_topology_at_rps("centralized_2tier_gateway", rps=1000, cell_count=4, error_storm_5x=True)
    local_tail = evaluate_otel_topology_at_rps("per_cell_local_tail", rps=1000, cell_count=4, error_storm_5x=True)
    edge = evaluate_otel_topology_at_rps("edge_head_sampled_ottl", rps=1000, cell_count=4, error_storm_5x=True)

    # Cross-AZ transfer tax is paid on 100% of raw spans (31,104 GB * $0.02 = $622.08/mo at 1k RPS)
    assert central["cross_az_transfer_usd"] > 600.0
    assert edge["cross_az_transfer_usd"] == 0.0

    # Shared-fate collapse drops spans across healthy cells during 5x storm
    assert central["storm_5x_shared_fate_triggered"] is True
    assert central["active_storm_drop_pct"] > 50.0
    assert local_tail["active_storm_drop_pct"] == 0.0
    assert edge["active_storm_drop_pct"] == 0.0


def test_grafana_vs_datadog_payback_crossover_divergence() -> None:
    """Volume-billed Grafana Cloud hits tail-sampling payback earlier than host-bundled Datadog."""
    suite = run_otel_finops_suite(cell_count=4)
    g_rps = suite["payback_crossovers"]["grafana_cloud_pro_vs_unfiltered"]["payback_rps"]
    d_rps = suite["payback_crossovers"]["datadog_apm_pro_vs_unfiltered"]["payback_rps"]

    assert g_rps is not None and g_rps > 0
    # Host-bundled Datadog APM Pro requires materially higher RPS (> 4x Grafana) to pay back gateway costs
    assert d_rps is not None and d_rps >= g_rps * 4


def test_break_it_on_purpose_perturbations() -> None:
    """Perturbation flags must visibly trigger shared-fate drops and cross-AZ shuffle tax."""
    base = run_full_audit(seed=42, perturbation="none", output_dir=None)["headline"]
    storm = run_full_audit(seed=42, perturbation="error-storm-5x", output_dir=None)["headline"]
    unpinned = run_full_audit(seed=42, perturbation="unpinned-shuffle", output_dir=None)["headline"]

    assert base["central_gateway_active_healthy_cell_drop_pct"] == 0.0
    assert storm["central_gateway_active_healthy_cell_drop_pct"] > 50.0

    assert base["monthly_cross_az_shuffle_at_1000_rps_usd"] == 0.0
    assert unpinned["monthly_cross_az_shuffle_at_1000_rps_usd"] > 300.0


def test_low_scale_overpay_cliff_exceeds_3x() -> None:
    """At 50 RPS, 4-cell and 16-cell + central OTel must overpay >= 3x vs baseline."""
    audit = run_full_audit(seed=42, perturbation="none", output_dir=None)
    headline = audit["headline"]
    assert headline["overpay_4cell_central_at_50_rps"] >= 3.0
    assert headline["overpay_16cell_central_at_50_rps"] >= 5.0
    # Overpay ratio compresses > 8x by 25,000 RPS hyperscale (12.36x -> 1.40x),
    # while cross-AZ telemetry + sidecar tax prevents 16-cell central OTel from reaching 1.0x.
    assert headline["overpay_16cell_central_at_25000_rps"] < 1.5
    assert headline["overpay_16cell_central_at_50_rps"] / headline["overpay_16cell_central_at_25000_rps"] > 8.0

    # At 25,000 RPS, 4-cell local tail sampling beats 4-cell centralized OTel by avoiding $0.02/GB cross-AZ tax
    tier_25k = next(r for r in audit["combined_rps_matrix"] if r["rps"] == 25000)["bundles"]
    assert tier_25k["cells_4_local_tail"]["grafana_combined_monthly_usd"] < tier_25k["cells_4_central_otel"]["grafana_combined_monthly_usd"]
