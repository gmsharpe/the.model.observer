#!/usr/bin/env python3
"""Optional Cloud Performance & FinOps Benchmark Runner for:
Temporal vs. DBOS, Restate, and Pi Durable for AI Agent Budget Circuit Breakers (`durable-agents-financial-circuit-breakers`).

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
        expected_outputs=['name_prefix', 'aws_region', 'bedrock_inference_profile_arn', 'otel_log_group_name', 'claim_check_bucket_name'],
        profile_name='AWS Lambda (x86 / ARM64 Equivalent)',
        est_smoke_cost_usd=0.125,
        workload_description='Verify Bedrock Application Inference Profile cost attribution tags, OTel GenAI log ingestion, and Cloudflare D1/KV/R2 claim-check durability.',
        endpoint_output_key='',
        dry_run_cold_ms=320.0,
        dry_run_warm_ms=38.0,
        dry_run_cpu_ms=11.0,
    ),
    ProviderSpec(
        provider='cloudflare',
        infra_dir='cloudflare',
        expected_outputs=['name_prefix', 'ephemeral_tags', 'r2_claim_check_bucket', 'd1_ledger_database_id', 'kv_policy_namespace_id'],
        profile_name='Cloudflare Containers (Active CPU + Wall Memory)',
        est_smoke_cost_usd=0.125,
        workload_description='Verify Bedrock Application Inference Profile cost attribution tags, OTel GenAI log ingestion, and Cloudflare D1/KV/R2 claim-check durability.',
        endpoint_output_key='',
        dry_run_cold_ms=648.0,
        dry_run_warm_ms=45.0,
        dry_run_cpu_ms=10.0,
    ),
    ]
    return CloudBenchmarkHarness(
        article_slug='durable-agents-financial-circuit-breakers',
        article_title='Temporal vs. DBOS, Restate, and Pi Durable for AI Agent Budget Circuit Breakers',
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
