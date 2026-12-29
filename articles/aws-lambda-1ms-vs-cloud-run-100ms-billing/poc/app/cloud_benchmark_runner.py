#!/usr/bin/env python3
"""Optional Cloud Performance & FinOps Benchmark Runner for:
AWS Lambda (1 ms) vs. Cloud Run (100 ms): Serverless Billing Math (`aws-lambda-1ms-vs-cloud-run-100ms-billing`).

Runs in `$0.00` offline `--mode dry-run` by default (zero cloud credentials required) to
verify Terraform stack readiness, expected outputs, budget caps, and FinOps extrapolations.
Once Terraform stacks under `poc/infra/` are provisioned with `poc-infra.ps1 -Action up`,
switch to `--mode live --budget-cap-usd 0.75` to capture live cloud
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
        expected_outputs=['name_prefix', 'ecr_repository_url', 'function_url'],
        profile_name='AWS Lambda (x86 / ARM64 Equivalent)',
        est_smoke_cost_usd=0.0833,
        workload_description='Benchmark all 4 serverless billing granularities live: AWS Lambda (1 ms), Azure Functions Flex Consumption FC1 (1 ms), GCP Cloud Run (100 ms), and Azure ACA.',
        endpoint_output_key='function_url',
        dry_run_cold_ms=320.0,
        dry_run_warm_ms=38.0,
        dry_run_cpu_ms=11.0,
    ),
    ProviderSpec(
        provider='azure',
        infra_dir='azure',
        expected_outputs=['name_prefix'],
        profile_name='Azure Container Apps (Consumption)',
        est_smoke_cost_usd=0.0833,
        workload_description='Benchmark all 4 serverless billing granularities live: AWS Lambda (1 ms), Azure Functions Flex Consumption FC1 (1 ms), GCP Cloud Run (100 ms), and Azure ACA.',
        endpoint_output_key='aca_url',
        dry_run_cold_ms=1850.0,
        dry_run_warm_ms=62.0,
        dry_run_cpu_ms=14.0,
    ),
    ProviderSpec(
        provider='gcp',
        infra_dir='gcp',
        expected_outputs=['service_url', 'name_prefix'],
        profile_name='Google Cloud Run (CPU Allocated During Request)',
        est_smoke_cost_usd=0.0833,
        workload_description='Benchmark all 4 serverless billing granularities live: AWS Lambda (1 ms), Azure Functions Flex Consumption FC1 (1 ms), GCP Cloud Run (100 ms), and Azure ACA.',
        endpoint_output_key='service_url',
        dry_run_cold_ms=1150.0,
        dry_run_warm_ms=54.0,
        dry_run_cpu_ms=14.0,
    ),
    ]
    return CloudBenchmarkHarness(
        article_slug='aws-lambda-1ms-vs-cloud-run-100ms-billing',
        article_title='AWS Lambda (1 ms) vs. Cloud Run (100 ms): Serverless Billing Math',
        poc_dir=POC_DIR,
        providers=providers,
        default_budget_cap_usd=0.75,
        concurrency=8,
        warm_requests=20,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for dry-run ($0.00) or live credentialed cloud benchmarking."""
    return build_harness().cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
