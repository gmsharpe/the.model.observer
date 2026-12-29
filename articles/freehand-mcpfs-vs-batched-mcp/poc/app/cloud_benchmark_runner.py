#!/usr/bin/env python3
"""Optional Cloud Performance & FinOps Benchmark Runner for:
Claude Code + openai/mcpfs vs. Batched MCP Servers: Cost, Latency, and Security Audit (`freehand-mcpfs-vs-batched-mcp`).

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
        expected_outputs=['name_prefix', 'ecs_cluster_name', 'ecs_task_definition_arn', 'ecr_repository_url', 'public_subnet_id'],
        profile_name='AWS Fargate Spot / On-Demand (Always-Warm 1 Task)',
        est_smoke_cost_usd=0.1333,
        workload_description='Benchmark FUSE/sandbox execution latency and zero-NAT container hosting across AWS Fargate, GCP Cloud Run v2, and Cloudflare Workers/R2.',
        endpoint_output_key='',
        dry_run_cold_ms=14200.0,
        dry_run_warm_ms=48.0,
        dry_run_cpu_ms=15.0,
    ),
    ProviderSpec(
        provider='cloudflare',
        infra_dir='cloudflare',
        expected_outputs=['name_prefix', 'worker_script_name', 'r2_bucket_name'],
        profile_name='Cloudflare Workers (Standard Paid)',
        est_smoke_cost_usd=0.1333,
        workload_description='Benchmark FUSE/sandbox execution latency and zero-NAT container hosting across AWS Fargate, GCP Cloud Run v2, and Cloudflare Workers/R2.',
        endpoint_output_key='worker_url',
        dry_run_cold_ms=18.0,
        dry_run_warm_ms=24.0,
        dry_run_cpu_ms=6.0,
    ),
    ProviderSpec(
        provider='gcp',
        infra_dir='gcp',
        expected_outputs=['name_prefix', 'cloud_run_service_uri', 'artifact_registry_repo', 'common_labels'],
        profile_name='Google Cloud Run (CPU Allocated During Request)',
        est_smoke_cost_usd=0.1333,
        workload_description='Benchmark FUSE/sandbox execution latency and zero-NAT container hosting across AWS Fargate, GCP Cloud Run v2, and Cloudflare Workers/R2.',
        endpoint_output_key='cloud_run_url',
        dry_run_cold_ms=1150.0,
        dry_run_warm_ms=54.0,
        dry_run_cpu_ms=14.0,
    ),
    ]
    return CloudBenchmarkHarness(
        article_slug='freehand-mcpfs-vs-batched-mcp',
        article_title='Claude Code + openai/mcpfs vs. Batched MCP Servers: Cost, Latency, and Security Audit',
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
