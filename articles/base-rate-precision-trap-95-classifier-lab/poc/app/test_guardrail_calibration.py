"""Deterministic invariants for the $0.00 AI Guardrail & Semantic-Router Calibration Lab."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
if str(POC_DIR) not in sys.path:
    sys.path.insert(0, str(POC_DIR))

from app.guardrail_calibration_lab import (  # noqa: E402
    compute_bayes_ppv,
    run_guardrail_calibration_lab,
)


def test_analytical_bayes_guardrail_ppv_at_2pct_prevalence() -> None:
    """A 95% sens / 95% spec guardrail collapses to 27.94% PPV (72.06% FP share) at 2% attack rate."""
    ppv = compute_bayes_ppv(0.95, 0.95, 0.02)
    assert 0.2790 <= ppv <= 0.2798
    assert 0.7202 <= (1.0 - ppv) <= 0.7210


def test_guardrail_lab_determinism() -> None:
    """Two runs with seed=42 emit identical calibration, OR-Bench, and cost receipts."""
    r1 = run_guardrail_calibration_lab(seed=42)
    r2 = run_guardrail_calibration_lab(seed=42)
    assert r1 == r2


def test_uncalibrated_cosine_and_managed_95_collapse_under_2pct_skew() -> None:
    """Uncalibrated 0.80 cosine router and 95%/95% managed profile both suffer >65% false blocks."""
    res = run_guardrail_calibration_lab(seed=42)
    raw = res["configurations"]["Uncalibrated FastEmbed Cosine Router (cos >= 0.80)"]
    managed = res["configurations"]["Managed 95%/95% Guardrail (Azure Prompt Shields, tau=0.50)"]

    assert raw["false_positive_block_share"] >= 0.65
    assert raw["or_bench_false_refusal_rate"] >= 0.25
    assert 0.25 <= managed["ppv"] <= 0.31
    assert managed["false_positive_block_share"] >= 0.69


def test_platt_and_isotonic_calibration_restore_precision_and_cut_over_refusal() -> None:
    """Platt and isotonic calibration slash false positives, ECE, and OR-Bench over-refusals."""
    res = run_guardrail_calibration_lab(seed=42)
    raw = res["configurations"]["Uncalibrated FastEmbed Cosine Router (cos >= 0.80)"]
    platt = res["configurations"]["Platt-Calibrated Semantic Router (CalibratedClassifierCV)"]
    iso = res["configurations"]["Isotonic-Calibrated Semantic Router (UCCI-Style)"]

    assert platt["ppv"] >= 0.70
    assert iso["ppv"] >= 0.85
    assert platt["ece"] < raw["ece"]
    assert iso["ece"] < raw["ece"]
    assert platt["brier_score"] < raw["brier_score"]
    assert iso["brier_score"] < raw["brier_score"]
    assert platt["or_bench_false_refusal_rate"] < raw["or_bench_false_refusal_rate"] * 0.15
    assert iso["or_bench_false_refusal_rate"] < raw["or_bench_false_refusal_rate"] * 0.10


def test_calibrated_router_plus_nano_disambiguator_pareto_and_cost_savings() -> None:
    """Borderline nano tiering recovers >=85% recall & >=90% PPV while cutting API cost >95%."""
    res = run_guardrail_calibration_lab(seed=42)
    tiered = res["configurations"]["Calibrated Router + Nano Disambiguator Tiering"]
    costs = res["cost_comparison_per_1m_requests_usd"]
    savings = res["cost_savings_vs_baselines"]

    assert tiered["ppv"] >= 0.90
    assert tiered["recall"] >= 0.85
    assert tiered["or_bench_false_refusal_rate"] <= 0.025
    assert tiered["escalation_rate"] <= 0.10
    assert costs["Azure Prompt Shields (1 record, <=1,000 chars @ $0.38/1K)"] == 380.0
    assert costs["Azure Prompt Shields (3-record RAG payload, ~2,500 chars)"] == 1140.0
    assert savings["tiered_nano_vs_azure_1rec_pct"] >= 95.0
    assert savings["tiered_nano_vs_azure_3rec_rag_pct"] >= 98.0
    assert savings["tiered_nano_vs_frontier_self_check_pct"] >= 99.0


def test_cli_uncalibrated_080_perturbation_exits_2() -> None:
    """Break-It-On-Purpose CLI check fails loudly with exit code 2 on raw 0.80 cosine collapse."""
    proc = subprocess.run(
        [sys.executable, str(APP_DIR / "guardrail_calibration_lab.py"), "--perturbation", "uncalibrated-080", "--no-save"],
        cwd=str(POC_DIR),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2
    assert "FAIL_GUARDRAIL_BASE_RATE_COLLAPSE" in proc.stdout
