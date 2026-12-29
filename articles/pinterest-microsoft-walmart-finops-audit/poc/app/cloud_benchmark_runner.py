#!/usr/bin/env python3
"""Optional Cloud Performance & FinOps Benchmark Runner for:
Auditing Big Tech Cloud FinOps Playbooks: Shared Pools, Azure Routing, and BigQuery SQL (`pinterest-microsoft-walmart-finops-audit`).

Runs in `$0.00` offline `--mode dry-run` by default (zero cloud credentials required) to
verify Terraform stack readiness, expected outputs, budget caps, and FinOps extrapolations.
Once Terraform stacks under `poc/infra/` are provisioned with `poc-infra.ps1 -Action up`,
switch to `--mode live --budget-cap-usd 1.25` to capture live cloud
latency and FinOps receipts in `poc/outputs/live_cloud_benchmark.json`.
"""

from __future__ import annotations

from pathlib import Path
import sys

POC_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = POC_DIR.parents[2]
sys.path.insert(0, str(REPO_ROOT / "shared" / "poc_tools"))

from cloud_benchmark_harness import CloudBenchmarkHarness, ProviderSpec  # noqa: E402


def build_harness() -> CloudBenchmarkHarness:
    """Construct the article-specific multi-cloud performance and FinOps harness.

    Returns:
        Configured `CloudBenchmarkHarness` wired to this article's Terraform stacks.
    """
    providers = [
    ProviderSpec(
        provider='aws',
        infra_dir='aws',
        expected_outputs=['name_prefix', 'receipts_bucket'],
        profile_name='AWS Lambda (x86 / ARM64 Equivalent)',
        est_smoke_cost_usd=0.1667,
        workload_description='Live-verify all 3 Big Tech FinOps pillars: AWS Valkey Lua shared pools, Azure ACA calibrated semantic router, and GCP BigQuery time-travel forensics.',
        endpoint_output_key='',
        dry_run_cold_ms=320.0,
        dry_run_warm_ms=38.0,
        dry_run_cpu_ms=11.0,
    ),
    ProviderSpec(
        provider='azure',
        infra_dir='azure',
        expected_outputs=['resource_group_name', 'service_url'],
        profile_name='Azure Container Apps (Consumption)',
        est_smoke_cost_usd=0.1667,
        workload_description='Live-verify all 3 Big Tech FinOps pillars: AWS Valkey Lua shared pools, Azure ACA calibrated semantic router, and GCP BigQuery time-travel forensics.',
        endpoint_output_key='service_url',
        dry_run_cold_ms=1850.0,
        dry_run_warm_ms=62.0,
        dry_run_cpu_ms=14.0,
    ),
    ProviderSpec(
        provider='gcp',
        infra_dir='gcp',
        expected_outputs=['dataset_id', 'name_prefix'],
        profile_name='Google Cloud Run (CPU Allocated During Request)',
        est_smoke_cost_usd=0.1667,
        workload_description='Live-verify all 3 Big Tech FinOps pillars: AWS Valkey Lua shared pools, Azure ACA calibrated semantic router, and GCP BigQuery time-travel forensics.',
        endpoint_output_key='',
        dry_run_cold_ms=1150.0,
        dry_run_warm_ms=54.0,
        dry_run_cpu_ms=14.0,
    ),
    ]
    return CloudBenchmarkHarness(
        article_slug='pinterest-microsoft-walmart-finops-audit',
        article_title='Auditing Big Tech Cloud FinOps Playbooks: Shared Pools, Azure Routing, and BigQuery SQL',
        poc_dir=POC_DIR,
        providers=providers,
        default_budget_cap_usd=1.25,
        concurrency=8,
        warm_requests=20,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for dry-run ($0.00) or live credentialed cloud benchmarking."""
    return build_harness().cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
