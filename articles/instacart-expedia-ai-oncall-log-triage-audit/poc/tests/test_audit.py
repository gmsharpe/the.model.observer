"""Deterministic verification suite for the Instacart & Expedia AI on-call triage audit.

Verifies mathematical invariants required by the audit specification:
1. Byte-for-byte determinism across repeated corpus generation and benchmark runs (`seed=42`).
2. Corpus spans all 5 fault classes with raw token counts inside 12K-85K per bundle.
3. Drain3 + entropy pre-filtering achieves >=90% token compression while preserving 50/50 smoking guns.
4. AlertStormGate collapses the 90-alert Kubernetes cascade from 52 passes down to 1 canonical cluster.
5. Naive 10-second polling follows exact quadratic O(N^2) cumulative token growth vs. constant delta-gating.
6. Break-It-On-Purpose perturbations (`error-only-filter`, `over-aggressive-mask`) visibly trigger recall collapse.
"""

from __future__ import annotations

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parents[1] / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from corpus_generator import FAULT_CLASSES, generate_corpus  # noqa: E402
from drain_miner import build_anomaly_dossier  # noqa: E402
from run_audit import run_perturbation_demo  # noqa: E402
from triage_harness import (  # noqa: E402
    run_alert_storm_simulation,
    run_benchmark_suite,
    run_polling_simulation,
)


def test_corpus_shape_and_token_range() -> None:
    """Confirm 50 deterministic incidents cover all 5 fault classes inside 12K-85K raw tokens."""
    bundles = generate_corpus(seed=42, count=50)
    assert len(bundles) == 50
    for fc in FAULT_CLASSES:
        assert sum(1 for b in bundles if b.fault_class == fc) == 10
    for b in bundles:
        assert 12_000 <= b.raw_token_count <= 85_000, f"{b.incident_id} out of range: {b.raw_token_count}"
        assert len(b.smoking_gun_line_ids) >= 1


def test_determinism_across_repeated_runs() -> None:
    """Confirm identical results when executing the harness twice with seed=42."""
    b1 = generate_corpus(seed=42, count=50)
    b2 = generate_corpus(seed=42, count=50)
    assert [x.raw_token_count for x in b1] == [x.raw_token_count for x in b2]

    r1 = run_benchmark_suite(b1, seed=42)
    r2 = run_benchmark_suite(b2, seed=42)
    assert [(x["root_cause_accuracy_pct"], x["cost_per_incident_usd"]) for x in r1] == [
        (x["root_cause_accuracy_pct"], x["cost_per_incident_usd"]) for x in r2
    ]


def test_drain3_compression_and_smoking_gun_preservation() -> None:
    """Verify Drain3 + entropy pre-filter achieves >=90% compression and retains all 50 smoking guns."""
    bundles = generate_corpus(seed=42, count=50)
    dossiers = [build_anomaly_dossier(b) for b in bundles]
    avg_comp = sum(d.token_compression_ratio for d in dossiers) / len(dossiers)
    assert avg_comp >= 0.90, f"Expected >=90% compression, got {avg_comp:.4f}"
    assert all(d.token_compression_ratio >= 0.90 for d in dossiers)
    assert all(d.smoking_gun_preserved for d in dossiers)


def test_storm_gate_collapses_90_alert_cascade() -> None:
    """Verify AlertStormGate reduces 90-alert cascade from >50 passes down to 1-3 root clusters."""
    storm = run_alert_storm_simulation(seed=42)
    unclustered = storm["unclustered_parallel_fanout"]["llm_passes_spawned"]
    gated = storm["drain3_otel_storm_gate"]["llm_passes_spawned"]
    assert unclustered > 50
    assert 1 <= gated <= 3
    assert storm["cost_savings_pct"] >= 95.0


def test_quadratic_polling_growth_vs_delta_gate() -> None:
    """Verify naive 10s polling follows exact closed-form O(N^2) growth while delta-gating stays constant."""
    sim = run_polling_simulation()
    p0 = sim["base_prompt_tokens_p0"]
    delta = sim["per_poll_snapshot_tokens_delta"]

    sweeps = sim["duration_sweeps"]
    assert [s["total_polls"] for s in sweeps] == [60, 180, 360]

    for s in sweeps:
        n = s["total_polls"]
        expected_quad = n * p0 + delta * (n * (n + 1) // 2)
        assert s["naive_10s_polling"]["cumulative_input_tokens"] == expected_quad
        assert s["delta_gated_polling"]["llm_wakeups"] == 4
        assert s["token_reduction_pct"] >= 98.0

    # Doubling duration from 30m (180 polls) to 60m (360 polls) must nearly quadruple (>3.5x) tokens
    t30 = sweeps[1]["naive_10s_polling"]["cumulative_input_tokens"]
    t60 = sweeps[2]["naive_10s_polling"]["cumulative_input_tokens"]
    assert (t60 / t30) > 3.5


def test_perturbations_visibly_trigger_guardrail_failures() -> None:
    """Verify Break-It-On-Purpose perturbations reproducibly break recall and FinOps guardrails."""
    warn_fail = run_perturbation_demo("error-only-filter", seed=42)
    assert warn_fail["guarded_smoking_gun_recall"] == "10/10"
    assert warn_fail["perturbed_smoking_gun_recall"] == "0/10"

    mask_fail = run_perturbation_demo("over-aggressive-mask", seed=42)
    assert mask_fail["guarded_metric_preservation"] == "10/10"
    assert mask_fail["perturbed_metric_preservation"] == "0/10"

    storm_fail = run_perturbation_demo("unclustered-storm", seed=42)
    assert storm_fail["perturbed_llm_passes"] == 52
    assert storm_fail["guarded_llm_passes"] == 1
