"""Heilmeier Verification Suite for the Local-to-GitHub-Actions 4-Cloud Terraform PoC Runner.

Run with:
    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -v tests/test_runner_and_gates.py
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

POC_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = POC_ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from offline_infra_gate import (  # noqa: E402
    VALID_PROVIDERS,
    audit_github_workflow,
    evaluate_oidc_trust_policies,
    run_finops_static_checks,
    run_nat_trap_perturbation,
    scan_paths_for_secrets,
    validate_stack_offline,
)
from run_cloud_poc import (  # noqa: E402
    build_remote_backend_hcl,
    discover_providers,
    execute_cloud_poc,
    parse_extra_tf_vars,
    sanitize_terraform_outputs,
)

SLUG = "ephemeral-multicloud-terraform-github-actions-runner"


def test_discover_all_four_cloud_stacks() -> None:
    """Verify all four ephemeral stacks (aws, azure, gcp, cloudflare) are discovered."""
    assert discover_providers() == ["aws", "azure", "gcp", "cloudflare"]


@pytest.mark.parametrize("provider", VALID_PROVIDERS)
def test_four_cloud_stacks_pass_offline_validation_and_finops(provider: str) -> None:
    """Every provider stack must pass fmt, offline init/validate, and 6-key FinOps guardrails."""
    result = validate_stack_offline(POC_ROOT / "infra" / provider)
    assert result["finops_issues"] == [], f"{provider} FinOps issues: {result['finops_issues']}"
    assert result["valid"], f"{provider} offline validation failed: {result['error']}"
    assert result["fmt_status"] == "clean", f"{provider} needs terraform fmt (got {result['fmt_status']})"


def test_negative_control_nat_gateway_and_open_cidr_perturbation_caught() -> None:
    """Injecting an unguarded $32.85/mo aws_nat_gateway + 0.0.0.0/0 CIDR must fail loudly."""
    report = run_nat_trap_perturbation(POC_ROOT / "infra" / "aws")
    assert report["baseline_issue_count"] == 0
    assert report["caught_nat_and_cidr_trap"] is True
    assert report["perturbed_issue_count"] >= 2


def test_github_workflow_passes_all_9_security_and_isolation_controls() -> None:
    """Verify 40-char SHA pinning, terraform_wrapper: false, APPLY gate, and 3-lane isolation."""
    audit = audit_github_workflow(POC_ROOT / "workflows" / "cloud-poc-runner.yml")
    assert audit["unpinned_actions"] == []
    assert audit["all_passed"] is True, f"Failed workflow controls: {audit['controls']}"


def test_july_2026_immutable_oidc_subject_claim_matrix() -> None:
    """Prove legacy mutable policies fail on 2026 immutable JWTs while immutable policies block spoofing."""
    oidc = evaluate_oidc_trust_policies()
    assert oidc["all_invariants_verified"] is True
    assert "@" in oidc["immutable_sub_claim"]


def test_override_tf_renders_s3_native_lockfile_without_dynamodb() -> None:
    """Dynamic override.tf must configure Terraform 1.11 use_lockfile = true with zero DynamoDB."""
    hcl = build_remote_backend_hcl("demo-tfstate-bucket", "us-west-2", SLUG, "aws")
    assert 'backend "s3"' in hcl
    assert "use_lockfile = true" in hcl
    assert "encrypt      = true" in hcl
    assert "dynamodb_table" not in hcl


def test_fail_closed_gates_block_missing_apply_missing_bucket_and_unsafe_vars(tmp_path: Path) -> None:
    """Mutating CI runs must fail closed without APPLY, without TF_STATE_BUCKET, or with denied vars."""
    ok_runner = lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, "", "")

    with pytest.raises(RuntimeError, match="confirm-live-apply APPLY"):
        execute_cloud_poc(
            slug=SLUG,
            provider="aws",
            action="run-and-destroy",
            state_bucket="demo-tfstate-bucket",
            confirm_live_apply="",
            outputs_dir=tmp_path,
            cmd_runner=ok_runner,
        )

    with pytest.raises(RuntimeError, match="TF_STATE_BUCKET is required"):
        execute_cloud_poc(
            slug=SLUG,
            provider="aws",
            action="run-and-destroy",
            state_bucket="",
            confirm_live_apply="APPLY",
            outputs_dir=tmp_path,
            cmd_runner=ok_runner,
        )

    with pytest.raises(ValueError, match="Blocked override"):
        parse_extra_tf_vars('{"enable_nat_trap": true}')


def test_mid_run_crash_retries_destroy_cleans_override_tf_and_redacts_secrets(tmp_path: Path) -> None:
    """Even when a live benchmark crashes, finally: must retry destroy, delete override.tf, and redact secrets."""
    attempts = {"destroy": 0}

    def _runner(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        sub = cmd[2] if len(cmd) > 2 else ""
        if sub == "output":
            return subprocess.CompletedProcess(
                cmd,
                0,
                json.dumps(
                    {
                        "receipts_bucket": {"sensitive": False, "value": "poc-runner-abc"},
                        "smoke_canary_secret": {"sensitive": True, "value": "secret-token-value"},
                    }
                ),
                "",
            )
        if sub == "destroy":
            attempts["destroy"] += 1
            return subprocess.CompletedProcess(cmd, 1 if attempts["destroy"] == 1 else 0, "", "eventual consistency")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def _boom(_outputs: dict[str, object]) -> None:
        raise RuntimeError("benchmark crashed")

    with pytest.raises(RuntimeError, match="benchmark crashed"):
        execute_cloud_poc(
            slug=SLUG,
            provider="aws",
            action="run-and-destroy",
            state_bucket="demo-tfstate-bucket",
            confirm_live_apply="APPLY",
            outputs_dir=tmp_path,
            cmd_runner=_runner,
            benchmark_hook=_boom,
            orphan_checker=lambda _p, _s, _e: {"status": "clean", "orphan_count": 0, "details": []},
            retry_delay_seconds=0.0,
        )

    assert not (POC_ROOT / "infra" / "aws" / "override.tf").exists()
    meta = json.loads((tmp_path / "gha_run_aws.json").read_text(encoding="utf-8"))
    infra = json.loads((tmp_path / "infra_aws.json").read_text(encoding="utf-8"))
    assert meta["destroy_status"] == "passed"
    assert meta["destroy_attempts"] == 2
    assert meta["override_tf_cleaned_up"] is True
    assert infra["outputs"]["smoke_canary_secret"] == "<REDACTED_SENSITIVE>"
    assert scan_paths_for_secrets([tmp_path]) == []


def test_negative_control_straggler_orphan_fails_run_loudly(tmp_path: Path) -> None:
    """Any lingering resource reported by post-destroy orphan check must fail the run."""
    def _runner(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        sub = cmd[2] if len(cmd) > 2 else ""
        if sub == "output":
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"resource_group_name": {"sensitive": False, "value": "rg-demo"}}), "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with pytest.raises(RuntimeError, match="Orphaned resources detected"):
        execute_cloud_poc(
            slug=SLUG,
            provider="azure",
            action="run-and-destroy",
            state_bucket="demo-tfstate-bucket",
            confirm_live_apply="APPLY",
            outputs_dir=tmp_path,
            cmd_runner=_runner,
            orphan_checker=lambda _p, _s, _e: {
                "status": "orphans_detected",
                "orphan_count": 1,
                "details": ["rg-poc-straggler"],
            },
            retry_delay_seconds=0.0,
        )


def test_sanitize_terraform_outputs_includes_azure_runner_vantage() -> None:
    """Sanitized output schema must redact sensitive values and embed runner vantage disclosure."""
    out = sanitize_terraform_outputs(
        {"public_val": {"sensitive": False, "value": "ok"}, "api_key": {"sensitive": True, "value": "sk-secret"}},
        slug=SLUG,
        provider="aws",
    )
    assert out["outputs"]["public_val"] == "ok"
    assert out["outputs"]["api_key"] == "<REDACTED_SENSITIVE>"
    assert "Azure" in out["runner_vantage"]
