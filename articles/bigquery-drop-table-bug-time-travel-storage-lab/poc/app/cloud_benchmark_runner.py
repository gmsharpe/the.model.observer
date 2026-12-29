#!/usr/bin/env python3
"""Optional Cloud Performance & FinOps Benchmark Runner for:
How to Audit BigQuery DROP TABLE Cleanup SQL and Time-Travel Storage Billing (`bigquery-drop-table-bug-time-travel-storage-lab`).

Runs in `$0.00` offline `--mode dry-run` by default (zero cloud credentials required) to
verify Terraform stack readiness, expected outputs, budget caps, and FinOps extrapolations.
Once Terraform stacks under `poc/infra/` are provisioned with `poc-infra.ps1 -Action up`,
switch to `--mode live --budget-cap-usd 0.25` to capture live cloud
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
        provider='gcp',
        infra_dir='gcp',
        expected_outputs=['dataset_id', 'reference_table', 'staging_table'],
        profile_name='Google Cloud Run (CPU Allocated During Request)',
        est_smoke_cost_usd=0.05,
        workload_description='Query live BigQuery `INFORMATION_SCHEMA.TABLE_STORAGE` to verify 168h time-travel + fail-safe physical byte billing and safe reference-table DROP guards.',
        endpoint_output_key='',
        dry_run_cold_ms=1150.0,
        dry_run_warm_ms=54.0,
        dry_run_cpu_ms=14.0,
    ),
    ]
    return CloudBenchmarkHarness(
        article_slug='bigquery-drop-table-bug-time-travel-storage-lab',
        article_title='How to Audit BigQuery DROP TABLE Cleanup SQL and Time-Travel Storage Billing',
        poc_dir=POC_DIR,
        providers=providers,
        default_budget_cap_usd=0.25,
        concurrency=8,
        warm_requests=20,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for dry-run ($0.00) or live credentialed cloud benchmarking."""
    return build_harness().cli(argv)


if __name__ == "__main__":
    raise SystemExit(main())
