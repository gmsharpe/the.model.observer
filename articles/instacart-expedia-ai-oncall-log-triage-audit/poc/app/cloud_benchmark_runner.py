#!/usr/bin/env python3
"""Optional Cloud Performance & FinOps Benchmark Runner for:
AI On-Call Log Triage Architecture: OpenTelemetry + Drain3 vs. 3-MCP and Spark Polling (`instacart-expedia-ai-oncall-log-triage-audit`).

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
        expected_outputs=['name_prefix', 'log_group_name', 'triage_bucket'],
        profile_name='AWS Lambda (x86 / ARM64 Equivalent)',
        est_smoke_cost_usd=0.125,
        workload_description='Benchmark live alert-storm log ingestion + Drain3 template compression across AWS CloudWatch/S3 and Azure Log Analytics/ACA.',
        endpoint_output_key='',
        dry_run_cold_ms=320.0,
        dry_run_warm_ms=38.0,
        dry_run_cpu_ms=11.0,
    ),
    ProviderSpec(
        provider='azure',
        infra_dir='azure',
        expected_outputs=['resource_group_name', 'log_analytics_workspace_id'],
        profile_name='Azure Container Apps (Consumption)',
        est_smoke_cost_usd=0.125,
        workload_description='Benchmark live alert-storm log ingestion + Drain3 template compression across AWS CloudWatch/S3 and Azure Log Analytics/ACA.',
        endpoint_output_key='',
        dry_run_cold_ms=1850.0,
        dry_run_warm_ms=62.0,
        dry_run_cpu_ms=14.0,
    ),
    ]
    return CloudBenchmarkHarness(
        article_slug='instacart-expedia-ai-oncall-log-triage-audit',
        article_title='AI On-Call Log Triage Architecture: OpenTelemetry + Drain3 vs. 3-MCP and Spark Polling',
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
