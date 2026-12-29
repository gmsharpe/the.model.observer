#!/usr/bin/env python3
"""Optional Cloud Performance & FinOps Benchmark Runner for:
Azure vs. AWS vs. Cloudflare Serverless AI Cost: Terraform Benchmark (`cross-cloud-serverless-ai-terraform-finops`).

Runs in `$0.00` offline `--mode dry-run` by default (zero cloud credentials required) to
verify Terraform stack readiness, expected outputs, budget caps, and FinOps extrapolations.
Once Terraform stacks under `poc/infra/` are provisioned with `poc-infra.ps1 -Action up`,
switch to `--mode live --budget-cap-usd 2.00` to capture live cloud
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
        expected_outputs=['name_prefix', 'ecr_repository_url', 'rag_bucket_name', 'fargate_desired_count', 'lambda_function_url'],
        profile_name='AWS Fargate Spot / On-Demand (Always-Warm 1 Task)',
        est_smoke_cost_usd=0.2125,
        workload_description='Deploy and verify all 4 zero-secret serverless AI stacks (AWS Lambda/Fargate, Azure ACA/FC1/AI Search, GCP Cloud Run/WIF, Cloudflare R2/Queues) head-to-head.',
        endpoint_output_key='lambda_function_url',
        health_path='/',
        dry_run_cold_ms=14200.0,
        dry_run_warm_ms=48.0,
        dry_run_cpu_ms=15.0,
    ),
    ProviderSpec(
        provider='azure',
        infra_dir='azure',
        expected_outputs=['resource_group_name', 'container_app_name', 'flex_function_name', 'managed_identity_client_id', 'gateway_url'],
        profile_name='Azure Container Apps (Consumption)',
        est_smoke_cost_usd=0.2125,
        workload_description='Deploy and verify all 4 zero-secret serverless AI stacks (AWS Lambda/Fargate, Azure ACA/FC1/AI Search, GCP Cloud Run/WIF, Cloudflare R2/Queues) head-to-head.',
        endpoint_output_key='gateway_url',
        health_path='/',
        dry_run_cold_ms=1850.0,
        dry_run_warm_ms=62.0,
        dry_run_cpu_ms=14.0,
    ),
    ProviderSpec(
        provider='cloudflare',
        infra_dir='cloudflare',
        expected_outputs=['r2_bucket_name', 'queue_name'],
        profile_name='Cloudflare Containers (Active CPU + Wall Memory)',
        est_smoke_cost_usd=0.2125,
        workload_description='Deploy and verify all 4 zero-secret serverless AI stacks (AWS Lambda/Fargate, Azure ACA/FC1/AI Search, GCP Cloud Run/WIF, Cloudflare R2/Queues) head-to-head.',
        endpoint_output_key='',
        dry_run_cold_ms=648.0,
        dry_run_warm_ms=45.0,
        dry_run_cpu_ms=10.0,
    ),
    ProviderSpec(
        provider='gcp',
        infra_dir='gcp',
        expected_outputs=['cloud_run_service_name', 'workload_identity_provider_name', 'common_labels', 'cloud_run_url'],
        profile_name='Google Cloud Run (CPU Allocated During Request)',
        est_smoke_cost_usd=0.2125,
        workload_description='Deploy and verify all 4 zero-secret serverless AI stacks (AWS Lambda/Fargate, Azure ACA/FC1/AI Search, GCP Cloud Run/WIF, Cloudflare R2/Queues) head-to-head.',
        endpoint_output_key='cloud_run_url',
        health_path='/',
        dry_run_cold_ms=1150.0,
        dry_run_warm_ms=54.0,
        dry_run_cpu_ms=14.0,
    ),
    ]
    return CloudBenchmarkHarness(
        article_slug='cross-cloud-serverless-ai-terraform-finops',
        article_title='Azure vs. AWS vs. Cloudflare Serverless AI Cost: Terraform Benchmark',
        poc_dir=POC_DIR,
        providers=providers,
        default_budget_cap_usd=2.00,
        concurrency=8,
        warm_requests=20,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for dry-run ($0.00) or live credentialed cloud benchmarking."""
    return build_harness().cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
