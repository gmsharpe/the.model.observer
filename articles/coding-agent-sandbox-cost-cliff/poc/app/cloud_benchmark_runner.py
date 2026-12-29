#!/usr/bin/env python3
"""Optional Cloud Performance & FinOps Benchmark Runner for:
Cloudflare vs. E2B, AWS, and Azure for AI Coding Agent Sandboxes: 100k-Run TCO (`coding-agent-sandbox-idle-wait-costs`).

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
        expected_outputs=['name_prefix', 'aws_region', 'ecr_repository_url', 'ecs_cluster_arn', 'ecs_task_definition_arn'],
        profile_name='AWS Fargate Spot / On-Demand (Always-Warm 1 Task)',
        est_smoke_cost_usd=0.15,
        workload_description='Measure real cold starts (~0.8s Cloudflare / ~3.4s ACA / ~18.2s Fargate) and 76.7% LLM idle-wait billing vs explicit container.destroy().',
        endpoint_output_key='sandbox_endpoint',
        dry_run_cold_ms=14200.0,
        dry_run_warm_ms=48.0,
        dry_run_cpu_ms=15.0,
    ),
    ProviderSpec(
        provider='azure',
        infra_dir='azure',
        expected_outputs=['resource_group_name', 'location', 'container_app_name', 'sandbox_https_fqdn'],
        profile_name='Azure Container Apps (Consumption)',
        est_smoke_cost_usd=0.15,
        workload_description='Measure real cold starts (~0.8s Cloudflare / ~3.4s ACA / ~18.2s Fargate) and 76.7% LLM idle-wait billing vs explicit container.destroy().',
        endpoint_output_key='sandbox_url',
        dry_run_cold_ms=1850.0,
        dry_run_warm_ms=62.0,
        dry_run_cpu_ms=14.0,
    ),
    ProviderSpec(
        provider='cloudflare',
        infra_dir='cloudflare',
        expected_outputs=['name_prefix', 'r2_snapshot_bucket_name', 'worker_service_name', 'ephemeral_tags'],
        profile_name='Cloudflare Containers (Active CPU + Wall Memory)',
        est_smoke_cost_usd=0.15,
        workload_description='Measure real cold starts (~0.8s Cloudflare / ~3.4s ACA / ~18.2s Fargate) and 76.7% LLM idle-wait billing vs explicit container.destroy().',
        endpoint_output_key='worker_url',
        dry_run_cold_ms=648.0,
        dry_run_warm_ms=45.0,
        dry_run_cpu_ms=10.0,
    ),
    ]
    return CloudBenchmarkHarness(
        article_slug='coding-agent-sandbox-idle-wait-costs',
        article_title='Cloudflare vs. E2B, AWS, and Azure for AI Coding Agent Sandboxes: 100k-Run TCO',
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
