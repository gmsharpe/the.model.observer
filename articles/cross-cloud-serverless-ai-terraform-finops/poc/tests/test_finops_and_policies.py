#!/usr/bin/env python3
"""Deterministic $0.00 unit and integration tests for the 4-cloud FinOps simulator,
OPA v1.0 Rego v1 policy gate, and offline Terraform configurations.

Run on Windows with:
    $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'; pytest -v poc/tests/test_finops_and_policies.py
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

POC_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = POC_ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import finops_cliff_simulator as sim  # noqa: E402
import opa_gate_runner as opa_gate  # noqa: E402


def test_cliff1_idle_floors_and_crossover_order() -> None:
    """Verify idle floors at zero traffic and 2s LLM Lambda-vs-Fargate crossover (~1M req/mo)."""
    c1 = sim.simulate_cliff1_compute_crossovers()
    idle = c1["idle_floors_zero_traffic_usd"]

    assert idle["azure_aca_consumption"] == 0.0
    assert idle["azure_flex_fc1_scale_to_zero"] == 0.0
    assert idle["aws_lambda_arm64"] == 0.0
    assert idle["gcp_cloud_run_request_based"] == 0.0

    # Always-on baselines incur strict non-zero monthly floors at 0 requests
    assert idle["azure_b1_always_on"] > 10.0
    assert idle["azure_flex_fc1_always_ready_1"] > 15.0
    assert idle["aws_fargate_x86_always_on"] > 30.0
    assert idle["azure_aca_dedicated_always_on"] > 200.0

    # At 2,000 ms LLM I/O wait, 1-req/sandbox Lambda x86 crosses Fargate x86 around ~1.07M req/mo
    xover_2s = c1["crossovers_lambda_vs_fargate"]["wait_2000ms"]["lambda_x86_crossover_requests"]
    assert 900_000 <= xover_2s <= 1_250_000

    # At 10M req/mo & 5 s I/O wait, CPU-time Workers stays dramatically below wall-clock Lambda
    row_10m_5s = next(
        r["costs_usd"]
        for r in c1["bursty_llm_webhook_sweeps"]["wait_5000ms"]
        if r["monthly_requests"] == 10_000_000
    )
    assert row_10m_5s["cloudflare_workers_paid"] < 20.0
    assert row_10m_5s["aws_lambda_x86"] > 800.0

    # Keep-alive billing inflation (4.35x - 5.49x) scales Lambda proportionally
    inf = c1["keep_alive_inflation_1m_2s"]
    ratio_435 = inf["empirical_4_35x"]["aws_lambda_x86"] / inf["nominal_1_00x"]["aws_lambda_x86"]
    assert 4.2 <= ratio_435 <= 4.4


def test_cliff2_r2_2027_rate_and_cf_containers_1tb_cliff() -> None:
    """Verify R2 2027 storage hike (+23.3%) and Cloudflare Containers $0.025/GB egress > 1 TB."""
    c2 = sim.simulate_cliff2_rag_egress()
    assert c2["r2_2026_storage_rate_usd_gb_mo"] == 0.015
    assert c2["r2_2027_storage_rate_usd_gb_mo"] == 0.0185
    assert c2["r2_2027_storage_increase_pct"] == pytest.approx(23.3, abs=0.1)

    # Below 1 TB/mo egress (500 GB * 1x = 500 GB), Containers -> R2 pays $0 egress
    row_500_1x = next(r for r in c2["sweeps_by_corpus"]["corpus_500gb"] if r["monthly_egress_gb"] == 500.0)
    assert row_500_1x["cloudflare_containers_to_r2_2027"] == row_500_1x["cloudflare_r2_2027_workers"]

    # Above 1 TB/mo egress (500 GB * 10x = 5,000 GB), Containers incurs 4,000 * $0.025 = $100 egress
    row_500_10x = next(r for r in c2["sweeps_by_corpus"]["corpus_500gb"] if r["monthly_egress_gb"] == 5000.0)
    assert row_500_10x["cloudflare_containers_to_r2_2027"] - row_500_10x["cloudflare_r2_2027_workers"] == pytest.approx(100.0, abs=0.01)
    assert row_500_10x["cloudflare_containers_to_r2_2027"] > row_500_10x["azure_cross_region_peering"]


def test_cliff3_otel_dcr_over50_surcharge_and_collector_savings() -> None:
    """Verify Azure DCR >50% $0.10/GB processing fee, OTelSpans non-support, and 90% collector savings."""
    c3 = sim.simulate_cliff3_otel_ingest()
    assert c3["dcr_transform_kql_limitations"]["native_otel_spans_supported"] is False

    # At 500 GB raw & 50% drop, DCR fee is $0.00; at 90% drop, excess 40% (200 GB) incurs $20.00 fee
    sweep = {r["drop_ratio_pct"]: r for r in c3["drop_ratio_sweep_500gb"]}
    assert sweep[50.0]["azure_dcr_over50_surcharge_usd"] == 0.0
    assert sweep[90.0]["azure_dcr_over50_surcharge_usd"] == pytest.approx(20.0, abs=0.01)
    assert sweep[90.0]["azure_plus_otel_collector_usd"] < sweep[0.0]["azure_pergb2018_unfiltered_usd"] * 0.15
    assert sweep[90.0]["cloudflare_wae_filtered_usd"] < sweep[90.0]["aws_cloudwatch_standard_usd"]


def test_opa_rego_v1_syntax_and_10_control_parity() -> None:
    """Verify finops_zero_secret.rego uses Rego v1 syntax and blocks 10/10 insecure controls."""
    audit = opa_gate.run_full_audit()
    assert audit["policy_syntax"]["rego_v1_compliant"] is True
    assert audit["policy_syntax"]["legacy_v0_rule_count"] == 0
    assert audit["insecure_baseline_controls_caught"] == 10
    assert audit["hardened_zero_secret_violations"] == 0
    assert audit["evaluations"]["always_on_baseline"]["status"] == "BLOCKED"
    assert audit["evaluations"]["zero_secret_hardened"]["status"] == "PASS"


def test_break_it_on_purpose_single_control_perturbation() -> None:
    """Flipping local_authentication_enabled = true on a hardened plan must trigger IAM-03."""
    hardened = json.loads((POC_ROOT / "data" / "plan_hardened_zero_secret.json").read_text(encoding="utf-8"))
    mutated = copy.deepcopy(hardened)
    for rc in mutated["resource_changes"]:
        if rc["type"] == "azurerm_search_service":
            rc["change"]["after"]["local_authentication_enabled"] = True

    violations = opa_gate.evaluate_plan_python_parity(mutated)
    assert len(violations) == 1
    assert violations[0].control_id == "IAM-03"


def test_simulator_emits_all_five_json_receipts() -> None:
    """Ensure full simulation writes all expected JSON outputs and $0.00 CostTracker receipt."""
    receipt = sim.run_all_simulations()
    assert receipt["local_poc_execution_cost_usd"] == 0.0

    for fname in (
        "cliff1_compute_crossover.json",
        "cliff2_egress_rag.json",
        "cliff3_otel_ingest.json",
        "opa_policy_audit.json",
        "cost_report.json",
    ):
        fpath = POC_ROOT / "outputs" / fname
        assert fpath.exists(), f"Missing output receipt: {fname}"
        assert json.loads(fpath.read_text(encoding="utf-8"))


@pytest.mark.parametrize("provider", ["azure", "aws", "cloudflare", "gcp"])
def test_terraform_offline_validation_passes(provider: str) -> None:
    """Run offline `terraform fmt -check` and `terraform validate` across all four cloud stacks."""
    tf_bin = shutil.which("terraform")
    if not tf_bin:
        pytest.skip("terraform CLI not installed")

    infra_dir = POC_ROOT / "infra" / provider
    assert (infra_dir / "main.tf").exists()
    assert (infra_dir / "terraform.tfvars.example").exists()

    env = {**os.environ, "CHECKPOINT_DISABLE": "1", "TF_IN_AUTOMATION": "1"}
    fmt_proc = subprocess.run(
        [tf_bin, f"-chdir={infra_dir}", "fmt", "-check", "-no-color"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert fmt_proc.returncode == 0, f"terraform fmt failed for {provider}: {fmt_proc.stdout}{fmt_proc.stderr}"

    if not (infra_dir / ".terraform").exists():
        pytest.skip(f".terraform providers not initialized for {provider}")

    val_proc = subprocess.run(
        [tf_bin, f"-chdir={infra_dir}", "validate", "-no-color"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert val_proc.returncode == 0, f"terraform validate failed for {provider}: {val_proc.stdout}{val_proc.stderr}"
