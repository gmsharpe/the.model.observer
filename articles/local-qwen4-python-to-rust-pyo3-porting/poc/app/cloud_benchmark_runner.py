#!/usr/bin/env python3
"""Optional Cloud Performance & FinOps Benchmark Runner for:
Local 24GB Qwen4-35B-A3B vs. Claude Opus for Python-to-Rust PyO3 0.30 Code Porting (`local-qwen4-python-to-rust-pyo3-porting`).

Runs in `$0.00` offline `--mode dry-run` by default (zero cloud credentials required) to
verify Terraform stack readiness, expected outputs, budget caps, and FinOps extrapolations.
Once Terraform stacks under `poc/infra/` are provisioned with `poc-infra.ps1 -Action up`,
switch to `--mode live --budget-cap-usd 0.50` to capture live cloud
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
        expected_outputs=['name_prefix', 'aws_region', 'lambda_function_name', 'lambda_function_url'],
        profile_name='AWS Lambda (x86 / ARM64 Equivalent)',
        est_smoke_cost_usd=0.1,
        workload_description="Verify live 1 ms AWS Lambda ARM64 billing savings from PyO3 Rust hot-path speedups vs GCP Cloud Run's 100 ms billing floor.",
        endpoint_output_key='lambda_function_url',
        dry_run_cold_ms=320.0,
        dry_run_warm_ms=38.0,
        dry_run_cpu_ms=11.0,
    ),
    ProviderSpec(
        provider='gcp',
        infra_dir='gcp',
        expected_outputs=['name_prefix', 'common_labels', 'cloud_run_service_name', 'cloud_run_uri'],
        profile_name='Google Cloud Run (CPU Allocated During Request)',
        est_smoke_cost_usd=0.1,
        workload_description="Verify live 1 ms AWS Lambda ARM64 billing savings from PyO3 Rust hot-path speedups vs GCP Cloud Run's 100 ms billing floor.",
        endpoint_output_key='cloud_run_url',
        dry_run_cold_ms=1150.0,
        dry_run_warm_ms=54.0,
        dry_run_cpu_ms=14.0,
    ),
    ]
    return CloudBenchmarkHarness(
        article_slug='local-qwen4-python-to-rust-pyo3-porting',
        article_title='Local 24GB Qwen4-35B-A3B vs. Claude Opus for Python-to-Rust PyO3 0.30 Code Porting',
        poc_dir=POC_DIR,
        providers=providers,
        default_budget_cap_usd=0.50,
        concurrency=8,
        warm_requests=20,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for dry-run ($0.00) or live credentialed cloud benchmarking."""
    return build_harness().cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
