#!/usr/bin/env python3
"""Optional Cloud Performance & FinOps Benchmark Runner for:
Cloudflare Workers vs. Vercel Fluid Compute and Cloud Run for Streaming AI + Postgres (`streaming-ai-double-idle-tax-serverless`).

Runs in `$0.00` offline `--mode dry-run` by default (zero cloud credentials required) to
verify Terraform stack readiness, expected outputs, budget caps, and FinOps extrapolations.
Once Terraform stacks under `poc/infra/` are provisioned with `poc-infra.ps1 -Action up`,
switch to `--mode live --budget-cap-usd 1.50` to capture live cloud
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
        expected_outputs=['name_prefix', 'aws_region', 'aurora_pg17_endpoint', 'aurora_dsql_cluster_identifier'],
        profile_name='AWS Lambda (x86 / ARM64 Equivalent)',
        est_smoke_cost_usd=0.2167,
        workload_description='Measure real SSE streaming idle-wait billing across Cloudflare Workers/D1, GCP Cloud Run v2, and AWS Aurora PG 17 (0-ACU ~15s cold resume) vs Aurora DSQL OCC.',
        endpoint_output_key='',
        dry_run_cold_ms=320.0,
        dry_run_warm_ms=38.0,
        dry_run_cpu_ms=11.0,
    ),
    ProviderSpec(
        provider='cloudflare',
        infra_dir='cloudflare',
        expected_outputs=['name_prefix', 'd1_database_id', 'worker_script_name', 'ephemeral_metadata'],
        profile_name='Cloudflare Workers (Standard Paid)',
        est_smoke_cost_usd=0.2167,
        workload_description='Measure real SSE streaming idle-wait billing across Cloudflare Workers/D1, GCP Cloud Run v2, and AWS Aurora PG 17 (0-ACU ~15s cold resume) vs Aurora DSQL OCC.',
        endpoint_output_key='worker_url',
        dry_run_cold_ms=18.0,
        dry_run_warm_ms=24.0,
        dry_run_cpu_ms=6.0,
    ),
    ProviderSpec(
        provider='gcp',
        infra_dir='gcp',
        expected_outputs=['name_prefix', 'cloud_run_uri', 'common_labels'],
        profile_name='Google Cloud Run (CPU Allocated During Request)',
        est_smoke_cost_usd=0.2167,
        workload_description='Measure real SSE streaming idle-wait billing across Cloudflare Workers/D1, GCP Cloud Run v2, and AWS Aurora PG 17 (0-ACU ~15s cold resume) vs Aurora DSQL OCC.',
        endpoint_output_key='cloud_run_url',
        dry_run_cold_ms=1150.0,
        dry_run_warm_ms=54.0,
        dry_run_cpu_ms=14.0,
    ),
    ]
    return CloudBenchmarkHarness(
        article_slug='streaming-ai-double-idle-tax-serverless',
        article_title='Cloudflare Workers vs. Vercel Fluid Compute and Cloud Run for Streaming AI + Postgres',
        poc_dir=POC_DIR,
        providers=providers,
        default_budget_cap_usd=1.50,
        concurrency=8,
        warm_requests=20,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for dry-run ($0.00) or live credentialed cloud benchmarking."""
    return build_harness().cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
