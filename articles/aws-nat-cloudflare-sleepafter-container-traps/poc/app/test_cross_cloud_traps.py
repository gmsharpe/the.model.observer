"""Pytest verification suite for the 4-cloud serverless container FinOps model and offline HCL auditor."""

from __future__ import annotations

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from cross_cloud_container_traps import (  # noqa: E402
    audit_directory,
    audit_hcl_and_worker_text,
    build_report,
    cloud_run_billable_sec,
    compute_monthly_cost,
)


def test_canonical_aws_and_cloudflare_numbers_match_article() -> None:
    assert round(compute_monthly_cost("aws_fargate_warm_plus_nat_trap", 100), 2) == 65.65
    assert round(compute_monthly_cost("aws_fargate_zero_nat", 100), 2) == 0.04
    assert round(compute_monthly_cost("aws_fargate_zero_nat", 10_000), 2) == 4.44
    assert round(compute_monthly_cost("cloudflare_destroy", 10_000), 2) == 5.81
    assert round(compute_monthly_cost("cloudflare_destroy", 100_000), 2) == 13.12
    assert round(compute_monthly_cost("cloudflare_sleepafter_300s_trap", 10_000), 2) == 13.31
    assert round(compute_monthly_cost("cloudflare_sleepafter_300s_trap", 100_000), 2) == 88.12


def test_azure_container_apps_undiscounted_idle_memory_trap() -> None:
    zero_1k = compute_monthly_cost("azure_aca_scale_to_zero", 1_000)
    zero_10k = compute_monthly_cost("azure_aca_scale_to_zero", 10_000)
    trap_1k = compute_monthly_cost("azure_aca_min_replicas_1_trap", 1_000)
    trap_10k = compute_monthly_cost("azure_aca_min_replicas_1_trap", 10_000)
    idle_floor_0 = compute_monthly_cost("azure_aca_min_replicas_1_trap", 0)

    assert round(idle_floor_0, 2) == 15.77
    assert round(zero_1k, 2) == 0.32
    assert round(zero_10k, 2) == 3.19
    assert round(trap_1k, 2) == 16.02
    assert round(trap_10k, 2) == 18.25
    assert trap_10k / zero_10k > 5.7


def test_gcp_cloud_run_min_instances_and_100ms_floor() -> None:
    zero_10k = compute_monthly_cost("gcp_cloud_run_scale_to_zero", 10_000)
    trap_10k = compute_monthly_cost("gcp_cloud_run_min_instances_1_trap", 10_000)
    always_alloc_0 = compute_monthly_cost("gcp_cloud_run_always_allocated_trap", 0)

    assert round(zero_10k, 2) == 3.13
    assert round(trap_10k, 2) == 15.68
    assert round(always_alloc_0, 2) == 52.56
    assert cloud_run_billable_sec(0.015) == 0.1
    assert round(cloud_run_billable_sec(0.015) / 0.015, 2) == 6.67


def test_offline_terraform_hcl_auditor_catches_all_four_clouds() -> None:
    fixtures_root = POC_DIR / "infra" / "fixtures"
    trapped_findings = audit_directory(fixtures_root / "trapped")
    hardened_findings = audit_directory(fixtures_root / "hardened")

    caught_clouds = {f.cloud for f in trapped_findings}
    caught_rules = {f.rule_id for f in trapped_findings}

    assert caught_clouds == {"aws", "azure", "cloudflare", "gcp"}
    assert {"FINOPS-AWS-001", "FINOPS-AWS-002", "FINOPS-CF-001", "FINOPS-AZ-001", "FINOPS-GCP-001", "FINOPS-GCP-002"} <= caught_rules
    assert hardened_findings == []


def test_auditor_flags_omitted_min_replicas_and_long_sleepafter() -> None:
    hcl = '''
resource "azurerm_container_app" "no_min" {
  template { max_replicas = 2 }
}
resource "cloudflare_workers_script" "slow_sleep" {
  sleep_after = "10m"
  content = "export default { async fetch() {} };"
}
'''
    findings = audit_hcl_and_worker_text("inline.tf", hcl)
    assert {f.rule_id for f in findings} == {"FINOPS-AZ-001", "FINOPS-CF-001"}


def test_build_report_emits_consistent_crossovers() -> None:
    report = build_report(fixtures_root=POC_DIR / "infra" / "fixtures")
    assert 21_000 <= report["crossovers_runs_per_mo"]["cloudflare_destroy_beats_gcp_cloud_run"] <= 22_000
    assert 20_500 <= report["crossovers_runs_per_mo"]["cloudflare_destroy_beats_azure_aca"] <= 21_500
    assert report["offline_terraform_audit"]["trapped_fixture_findings_count"] == 6
    assert report["offline_terraform_audit"]["hardened_fixture_findings_count"] == 0
