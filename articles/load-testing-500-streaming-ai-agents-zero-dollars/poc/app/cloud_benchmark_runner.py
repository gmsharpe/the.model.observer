#!/usr/bin/env python3
"""Optional Cloud Performance & FinOps Benchmark Runner for:
FastAPI SSE vs. AIMD 503 Gates: Load-Testing 500 MCP AI Agents for $0 (`load-testing-500-streaming-ai-agents-zero-dollars`).

Runs in `$0.00` offline `--mode dry-run` by default (zero cloud credentials required) to
verify Terraform stack readiness, expected outputs, budget caps, and FinOps extrapolations.
Once Terraform stacks under `poc/infra/` are provisioned with `poc-infra.ps1 -Action up`,
switch to `--mode live --budget-cap-usd 1.00` to capture live cloud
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
        expected_outputs=['name_prefix', 'ecr_repository_url', 'aws_region'],
        profile_name='AWS Lambda (x86 / ARM64 Equivalent)',
        est_smoke_cost_usd=0.15,
        workload_description='Stress-test live 500-VU streaming agent fan-out, AIMD 503 Retry-After shedding, and SIGTERM draining on Azure ACA, AWS Lambda/ECR, and Cloudflare KV/R2.',
        endpoint_output_key='',
        dry_run_cold_ms=320.0,
        dry_run_warm_ms=38.0,
        dry_run_cpu_ms=11.0,
    ),
    ProviderSpec(
        provider='azure',
        infra_dir='azure',
        expected_outputs=['resource_group_name', 'container_app_fqdn'],
        profile_name='Azure Container Apps (Consumption)',
        est_smoke_cost_usd=0.15,
        workload_description='Stress-test live 500-VU streaming agent fan-out, AIMD 503 Retry-After shedding, and SIGTERM draining on Azure ACA, AWS Lambda/ECR, and Cloudflare KV/R2.',
        endpoint_output_key='gateway_url',
        dry_run_cold_ms=1850.0,
        dry_run_warm_ms=62.0,
        dry_run_cpu_ms=14.0,
    ),
    ProviderSpec(
        provider='cloudflare',
        infra_dir='cloudflare',
        expected_outputs=['name_prefix', 'kv_namespace_id'],
        profile_name='Cloudflare Containers (Active CPU + Wall Memory)',
        est_smoke_cost_usd=0.15,
        workload_description='Stress-test live 500-VU streaming agent fan-out, AIMD 503 Retry-After shedding, and SIGTERM draining on Azure ACA, AWS Lambda/ECR, and Cloudflare KV/R2.',
        endpoint_output_key='',
        dry_run_cold_ms=648.0,
        dry_run_warm_ms=45.0,
        dry_run_cpu_ms=10.0,
    ),
    ]
    return CloudBenchmarkHarness(
        article_slug='load-testing-500-streaming-ai-agents-zero-dollars',
        article_title='FastAPI SSE vs. AIMD 503 Gates: Load-Testing 500 MCP AI Agents for $0',
        poc_dir=POC_DIR,
        providers=providers,
        default_budget_cap_usd=1.00,
        concurrency=8,
        warm_requests=20,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for dry-run ($0.00) or live credentialed cloud benchmarking."""
    return build_harness().cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
