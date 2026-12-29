#!/usr/bin/env python3
"""Optional Cloud Performance & FinOps Benchmark Runner for:
How to Build a Zero-Trust AI Coding Agent Runtime With Honeytokens and SPIFFE/Cedar (`zero-trust-agent-honeytokens-evidence-packs`).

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
        expected_outputs=['name_prefix', 'ecs_cluster_name', 'canary_secret_arn', 'audit_log_group'],
        profile_name='AWS Fargate Spot / On-Demand (Always-Warm 1 Task)',
        est_smoke_cost_usd=0.15,
        workload_description='Trigger live AWS Secrets Manager honeytoken canary detection + CloudWatch audit log capture alongside Rust/Cedar gateway on ECS Fargate & Azure ACA.',
        endpoint_output_key='',
        dry_run_cold_ms=14200.0,
        dry_run_warm_ms=48.0,
        dry_run_cpu_ms=15.0,
    ),
    ProviderSpec(
        provider='azure',
        infra_dir='azure',
        expected_outputs=['resource_group_name', 'identity_principal_id'],
        profile_name='Azure Container Apps (Consumption)',
        est_smoke_cost_usd=0.15,
        workload_description='Trigger live AWS Secrets Manager honeytoken canary detection + CloudWatch audit log capture alongside Rust/Cedar gateway on ECS Fargate & Azure ACA.',
        endpoint_output_key='',
        dry_run_cold_ms=1850.0,
        dry_run_warm_ms=62.0,
        dry_run_cpu_ms=14.0,
    ),
    ]
    return CloudBenchmarkHarness(
        article_slug='zero-trust-agent-honeytokens-evidence-packs',
        article_title='How to Build a Zero-Trust AI Coding Agent Runtime With Honeytokens and SPIFFE/Cedar',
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
