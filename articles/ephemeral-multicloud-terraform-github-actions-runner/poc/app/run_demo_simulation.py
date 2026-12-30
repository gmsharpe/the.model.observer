#!/usr/bin/env python3
"""Deterministic $0.00 Lifecycle Simulation, Security Audit & FinOps Telemetry Runner.

Executes every Heilmeier verification test for the Local-to-GitHub-Actions 4-Cloud
Terraform PoC Runner without spending a single cent or requiring cloud credentials:
1. Runs `offline_infra_gate.py` across all 4 stacks (AWS, Azure, GCP, Cloudflare), the
   workflow security auditor, the July 2026 immutable OIDC fixture suite, and the
   negative-control NAT Gateway trap perturbation.
2. Runs 7 deterministic lifecycle scenarios through `run_cloud_poc.execute_cloud_poc`,
   including: missing `APPLY` gate block, missing `TF_STATE_BUCKET` block, unsafe
   `enable_nat_trap` variable override block, `terraform_wrapper: true` stdout corruption
   proof, simulated mid-benchmark crash proving `finally:` 2-attempt destroy recovery +
   `override.tf` cleanup + `<REDACTED_SENSITIVE>` output redaction + 0 orphans, and a
   negative-control orphan injection proving `orphans_detected` fails the run loudly.
3. Computes transparent unit economics (1 / 10 / 100 / 1,000 monthly ephemeral PoC runs)
   comparing S3 Native Lockfile (`use_lockfile = true`) + GitHub Actions OIDC vs. Legacy
   S3 + DynamoDB Lock Table + Always-On Sandbox, saving `poc/outputs/cost_report.json`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

_THIS_DIR = Path(__file__).resolve().parent
POC_ROOT = _THIS_DIR.parent
OUTPUTS_DIR = POC_ROOT / "outputs"
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from offline_infra_gate import (  # noqa: E402
    VALID_PROVIDERS,
    audit_github_workflow,
    evaluate_oidc_trust_policies,
    resolve_plugin_cache_dir,
    run_nat_trap_perturbation,
    scan_paths_for_secrets,
    validate_stack_offline,
)
from run_cloud_poc import execute_cloud_poc  # noqa: E402

# Optional import of studio CostTracker (graceful fallback in exported standalone public repo)
_STUDIO_POC_TOOLS = POC_ROOT.parents[2] / "shared" / "poc_tools" if len(POC_ROOT.parents) >= 3 else None
if _STUDIO_POC_TOOLS and _STUDIO_POC_TOOLS.is_dir() and str(_STUDIO_POC_TOOLS) not in sys.path:
    sys.path.insert(0, str(_STUDIO_POC_TOOLS))
try:
    from cost_tracker import CostTracker  # type: ignore  # noqa: E402
except ImportError:
    CostTracker = None  # type: ignore

ARTICLE_SLUG = "ephemeral-multicloud-terraform-github-actions-runner"
DEMO_STATE_BUCKET = "demo-poc-tfstate-us-west-2"


def _ok_proc(stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["terraform"], returncode=0, stdout=stdout, stderr="")


def _fail_proc(rc: int = 1, stderr: str = "transient error") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=["terraform"], returncode=rc, stdout="", stderr=stderr)


def run_lifecycle_scenarios() -> dict[str, Any]:
    """Execute 7 deterministic CI runner lifecycle & negative-control scenarios at $0.00."""
    scenarios: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="poc-sim-out-") as tmp:
        sim_out = Path(tmp)
        summary_md = sim_out / "step_summary.md"

        # Scenario 1: Read-only plan succeeds without confirm_live_apply or TF_STATE_BUCKET
        plan_cmds: list[str] = []

        def _plan_runner(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            plan_cmds.append(" ".join(cmd[:4]))
            return _ok_proc()

        res_plan = execute_cloud_poc(
            slug=ARTICLE_SLUG,
            provider="aws",
            action="plan",
            outputs_dir=sim_out,
            summary_file=str(summary_md),
            cmd_runner=_plan_runner,
            retry_delay_seconds=0.0,
        )
        scenarios.append(
            {
                "id": "S1_readonly_plan",
                "passed": res_plan["status"] == "passed" and not res_plan["override_tf_injected"],
                "outcome": res_plan["status"],
                "detail": "Read-only plan succeeded without APPLY confirmation or remote state mutation.",
            }
        )

        # Scenario 2: Mutating run-and-destroy WITHOUT confirm_live_apply=APPLY fails closed
        s2_blocked = False
        s2_msg = ""
        try:
            execute_cloud_poc(
                slug=ARTICLE_SLUG,
                provider="aws",
                action="run-and-destroy",
                state_bucket=DEMO_STATE_BUCKET,
                confirm_live_apply="",
                outputs_dir=sim_out,
                cmd_runner=_plan_runner,
            )
        except RuntimeError as exc:
            s2_blocked = "confirm-live-apply APPLY" in str(exc)
            s2_msg = str(exc)
        scenarios.append(
            {
                "id": "S2_missing_apply_gate_blocked",
                "passed": s2_blocked,
                "outcome": "BLOCKED" if s2_blocked else "FAIL_OPEN",
                "detail": s2_msg,
            }
        )

        # Scenario 3: Mutating run-and-destroy WITHOUT TF_STATE_BUCKET fails closed (anti-orphan)
        s3_blocked = False
        s3_msg = ""
        try:
            execute_cloud_poc(
                slug=ARTICLE_SLUG,
                provider="aws",
                action="run-and-destroy",
                state_bucket="",
                confirm_live_apply="APPLY",
                outputs_dir=sim_out,
                cmd_runner=_plan_runner,
            )
        except RuntimeError as exc:
            s3_blocked = "TF_STATE_BUCKET is required" in str(exc)
            s3_msg = str(exc)
        scenarios.append(
            {
                "id": "S3_missing_remote_state_blocked",
                "passed": s3_blocked,
                "outcome": "BLOCKED" if s3_blocked else "FAIL_OPEN",
                "detail": s3_msg,
            }
        )

        # Scenario 4: Unsafe FinOps override (`enable_nat_trap: true`) rejected before init
        s4_blocked = False
        s4_msg = ""
        try:
            execute_cloud_poc(
                slug=ARTICLE_SLUG,
                provider="aws",
                action="plan",
                extra_tf_vars_json='{"enable_nat_trap": true}',
                outputs_dir=sim_out,
                cmd_runner=_plan_runner,
            )
        except ValueError as exc:
            s4_blocked = "Blocked override" in str(exc)
            s4_msg = str(exc)
        scenarios.append(
            {
                "id": "S4_unsafe_tf_var_override_blocked",
                "passed": s4_blocked,
                "outcome": "BLOCKED" if s4_blocked else "FAIL_OPEN",
                "detail": s4_msg,
            }
        )

        # Scenario 5: `terraform_wrapper: true` stdout pollution breaks JSON parsing (demonstrating why false is mandatory)
        wrapper_polluted_stdout = (
            "[command]/usr/local/bin/terraform output -json\n"
            '{"receipts_bucket": {"sensitive": false, "value": "poc-runner-abc123"}}\n'
            "::debug::Terraform exited with code 0.\n"
        )
        s5_corrupted = False
        try:
            json.loads(wrapper_polluted_stdout)
        except json.JSONDecodeError:
            s5_corrupted = True
        scenarios.append(
            {
                "id": "S5_setup_terraform_wrapper_corruption_proof",
                "passed": s5_corrupted,
                "outcome": "JSONDecodeError_proven" if s5_corrupted else "unexpected_parse",
                "detail": "Default terraform_wrapper: true prepends [command] banner, breaking json.loads / jq.",
            }
        )

        # Scenario 6: Mid-benchmark crash -> proves finally: 2-attempt destroy retry, override.tf removal,
        # sensitive output redaction, and 0-orphan verification
        destroy_calls = {"count": 0}
        override_seen_during_apply = {"present": False, "has_use_lockfile": False}

        def _crash_recovery_runner(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            subcmd = cmd[2] if len(cmd) > 2 else ""
            override_file = POC_ROOT / "infra" / "aws" / "override.tf"
            if subcmd == "apply":
                if override_file.is_file():
                    body = override_file.read_text(encoding="utf-8")
                    override_seen_during_apply["present"] = True
                    override_seen_during_apply["has_use_lockfile"] = "use_lockfile = true" in body
                return _ok_proc()
            if subcmd == "output":
                return _ok_proc(
                    json.dumps(
                        {
                            "receipts_bucket": {"sensitive": False, "value": "poc-runner-demo-receipts"},
                            "smoke_canary_secret": {"sensitive": True, "value": "canary-super-secret-value"},
                        }
                    )
                )
            if subcmd == "destroy":
                destroy_calls["count"] += 1
                # First destroy hits transient cloud eventual consistency; second succeeds
                return _fail_proc(1, "BucketNotEmpty transient eventual consistency") if destroy_calls["count"] == 1 else _ok_proc()
            return _ok_proc()

        def _crashing_benchmark(_outputs: dict[str, Any]) -> None:
            raise RuntimeError("Simulated mid-benchmark timeout crash")

        s6_caught_crash = False
        try:
            execute_cloud_poc(
                slug=ARTICLE_SLUG,
                provider="aws",
                action="run-and-destroy",
                state_bucket=DEMO_STATE_BUCKET,
                confirm_live_apply="APPLY",
                outputs_dir=sim_out,
                summary_file=str(summary_md),
                cmd_runner=_crash_recovery_runner,
                benchmark_hook=_crashing_benchmark,
                orphan_checker=lambda _p, _s, _e: {"status": "clean", "orphan_count": 0, "details": []},
                retry_delay_seconds=0.0,
            )
        except RuntimeError:
            s6_caught_crash = True

        s6_meta = json.loads((sim_out / "gha_run_aws.json").read_text(encoding="utf-8"))
        s6_infra = json.loads((sim_out / "infra_aws.json").read_text(encoding="utf-8"))
        s6_ok = (
            s6_caught_crash
            and override_seen_during_apply["present"]
            and override_seen_during_apply["has_use_lockfile"]
            and s6_meta["override_tf_cleaned_up"]
            and s6_meta["destroy_status"] == "passed"
            and s6_meta["destroy_attempts"] == 2
            and s6_meta["orphan_check"]["orphan_count"] == 0
            and s6_infra["outputs"]["smoke_canary_secret"] == "<REDACTED_SENSITIVE>"
        )
        scenarios.append(
            {
                "id": "S6_crash_recovery_retry_redaction_and_cleanup",
                "passed": s6_ok,
                "outcome": "RECOVERED_TO_ZERO_ORPHANS" if s6_ok else "FAILED",
                "destroy_attempts": s6_meta["destroy_attempts"],
                "override_tf_injected": override_seen_during_apply["present"],
                "override_tf_use_lockfile": override_seen_during_apply["has_use_lockfile"],
                "override_tf_cleaned_up": s6_meta["override_tf_cleaned_up"],
                "redacted_secret_output": s6_infra["outputs"]["smoke_canary_secret"],
                "orphan_count": s6_meta["orphan_check"]["orphan_count"],
                "detail": "Benchmark crashed -> finally: retried destroy (2/2 PASS), deleted override.tf, redacted secret, 0 orphans.",
            }
        )

        # Scenario 7: Negative-control straggler injection proves orphan audit fails run loudly
        def _clean_tf_runner(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            subcmd = cmd[2] if len(cmd) > 2 else ""
            if subcmd == "output":
                return _ok_proc(json.dumps({"receipts_bucket": {"sensitive": False, "value": "poc-runner-demo"}}))
            return _ok_proc()

        s7_failed_loudly = False
        s7_err = ""
        try:
            execute_cloud_poc(
                slug=ARTICLE_SLUG,
                provider="azure",
                action="run-and-destroy",
                state_bucket=DEMO_STATE_BUCKET,
                confirm_live_apply="APPLY",
                outputs_dir=sim_out,
                cmd_runner=_clean_tf_runner,
                orphan_checker=lambda _p, _s, _e: {
                    "status": "orphans_detected",
                    "orphan_count": 1,
                    "details": ["rg-poc-runner-straggler-demo"],
                },
                retry_delay_seconds=0.0,
            )
        except RuntimeError as exc:
            s7_failed_loudly = "Orphaned resources detected" in str(exc)
            s7_err = str(exc)
        scenarios.append(
            {
                "id": "S7_negative_control_orphan_detected",
                "passed": s7_failed_loudly,
                "outcome": "ORPHAN_ALARM_FIRED" if s7_failed_loudly else "MISSED_ORPHAN",
                "detail": s7_err,
            }
        )

    passed_count = sum(1 for s in scenarios if s["passed"])
    return {
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "scenarios_passed": passed_count,
        "scenarios_total": len(scenarios),
        "all_passed": passed_count == len(scenarios),
        "scenarios": scenarios,
    }


def compute_unit_economics() -> dict[str, Any]:
    """Compute transparent PoC and production CI/cloud unit economics across 1 to 1,000 runs/month."""
    # Published 2026 baseline rates:
    # - GitHub Actions Linux `ubuntu-latest`: $0.008/min (2,000 free mins/mo on Free private repos)
    # - Ephemeral 4-cloud smoke run duration: ~6 min CI runner time, ~$0.15 ephemeral cloud compute/storage
    # - S3 native state + `.tflock` storage (<10 MB + ~40 PUT/GET/DELETE ops/run): ~$0.0003/run + $0.001/mo
    # - Legacy DynamoDB On-Demand lock table vs. Provisioned + always-on 4-cloud sandbox comparison:
    #   Always-on 4-cloud dev sandbox floor (AWS NAT $32.85 + ECS/RDS/ACA/Cloud Run min=1 ~$82.40): ~$115.25/mo
    gha_min_per_run = 6.0
    gha_rate_per_min = 0.008
    ephemeral_cloud_per_run = 0.15
    s3_lockfile_per_run = 0.0003
    s3_storage_floor = 0.01
    legacy_dynamodb_floor = 1.25  # Low-traffic provisioned or backup/PITR overhead on persistent lock table
    always_on_sandbox_floor = 115.25  # AWS NAT ($32.85) + 4-cloud min_replicas=1 idle floor ($82.40)

    scales = []
    for runs in (1, 10, 100, 1000):
        billable_gha_mins = max(0.0, (runs * gha_min_per_run) - 2000.0)
        gha_paid_usd = round(billable_gha_mins * gha_rate_per_min, 4)
        ephemeral_s3_total = round(s3_storage_floor + runs * (ephemeral_cloud_per_run + s3_lockfile_per_run) + gha_paid_usd, 2)
        legacy_ddb_total = round(
            s3_storage_floor + legacy_dynamodb_floor + runs * (ephemeral_cloud_per_run + 0.0015) + gha_paid_usd, 2
        )
        always_on_total = round(always_on_sandbox_floor + runs * 0.05, 2)
        scales.append(
            {
                "monthly_runs": runs,
                "local_offline_replay_usd": 0.00,
                "ephemeral_gha_s3_lockfile_usd": ephemeral_s3_total,
                "legacy_gha_dynamodb_lock_usd": legacy_ddb_total,
                "always_on_4cloud_sandbox_usd": always_on_total,
                "savings_vs_always_on_pct": round((1.0 - (ephemeral_s3_total / always_on_total)) * 100.0, 1)
                if always_on_total > 0
                else 0.0,
            }
        )

    tracker_receipt: dict[str, Any] = {}
    if CostTracker is not None:
        tracker = CostTracker(run_name=ARTICLE_SLUG, unit_label="ephemeral_4cloud_run", units_processed=1)
        tracker.record_fixed_cost(
            label="offline_4cloud_validation_and_sim",
            service="local_python_and_terraform_cli",
            cost_usd=0.0,
        )
        tracker_receipt = tracker.summary_dict()

    return {
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "poc_local_execution_usd": 0.00,
        "optional_live_4cloud_smoke_usd": 0.15,
        "assumptions": {
            "gha_minutes_per_4cloud_run": gha_min_per_run,
            "gha_linux_rate_per_min_usd": gha_rate_per_min,
            "gha_free_tier_minutes_per_month": 2000,
            "ephemeral_4cloud_smoke_compute_usd": ephemeral_cloud_per_run,
            "s3_native_lockfile_per_run_usd": s3_lockfile_per_run,
            "always_on_4cloud_sandbox_idle_floor_usd": always_on_sandbox_floor,
        },
        "scale_projections": scales,
        "cost_tracker_receipt": tracker_receipt,
    }


def main() -> int:
    """Run all deterministic $0.00 checks and persist JSON receipts to `poc/outputs/`."""
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    cache_dir = resolve_plugin_cache_dir()

    stack_results = [
        validate_stack_offline(POC_ROOT / "infra" / p, cache_dir=cache_dir) for p in VALID_PROVIDERS
    ]
    workflow_audit = audit_github_workflow(POC_ROOT / "workflows" / "cloud-poc-runner.yml")
    oidc_audit = evaluate_oidc_trust_policies()
    nat_perturbation = run_nat_trap_perturbation(POC_ROOT / "infra" / "aws")
    lifecycle_receipt = run_lifecycle_scenarios()
    cost_report = compute_unit_economics()

    offline_report = {
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "execution_cost_usd": 0.0,
        "stacks_passed": sum(1 for r in stack_results if r["valid"]),
        "stacks_total": len(stack_results),
        "all_stacks_valid": all(r["valid"] for r in stack_results),
        "stack_results": stack_results,
        "nat_trap_perturbation": nat_perturbation,
    }
    oidc_workflow_report = {
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "workflow_audit": workflow_audit,
        "oidc_2026_audit": oidc_audit,
    }

    (OUTPUTS_DIR / "offline_gate_report.json").write_text(json.dumps(offline_report, indent=2) + "\n", encoding="utf-8")
    (OUTPUTS_DIR / "oidc_workflow_audit.json").write_text(
        json.dumps(oidc_workflow_report, indent=2) + "\n", encoding="utf-8"
    )
    (OUTPUTS_DIR / "lifecycle_simulation_receipt.json").write_text(
        json.dumps(lifecycle_receipt, indent=2) + "\n", encoding="utf-8"
    )
    (OUTPUTS_DIR / "cost_report.json").write_text(json.dumps(cost_report, indent=2) + "\n", encoding="utf-8")

    # Pre-upload secret scan on emitted receipts
    leaks = scan_paths_for_secrets([OUTPUTS_DIR])

    print("=" * 74)
    print("EPHEMERAL 4-CLOUD POC RUNNER — DETERMINISTIC VERIFICATION RECEIPT ($0.00)")
    print("=" * 74)
    print(f"  4-Cloud Offline Terraform Gate : {offline_report['stacks_passed']}/{offline_report['stacks_total']} PASS")
    print(
        f"  NAT + 0.0.0.0/0 Perturbation   : "
        f"{'CAUGHT (' + str(nat_perturbation['perturbed_issue_count']) + ' violations)' if nat_perturbation['caught_nat_and_cidr_trap'] else 'FAIL'}"
    )
    print(
        f"  Workflow Security Audit        : "
        f"{workflow_audit['controls_passed']}/{workflow_audit['controls_total']} controls "
        f"({workflow_audit['total_actions_checked']} actions 40-char SHA-pinned)"
    )
    print(
        f"  2026 Immutable OIDC Audit      : "
        f"{'PASS' if oidc_audit['all_invariants_verified'] else 'FAIL'} "
        f"({oidc_audit['immutable_sub_claim']})"
    )
    print(
        f"  Lifecycle & Recovery Scenarios : "
        f"{lifecycle_receipt['scenarios_passed']}/{lifecycle_receipt['scenarios_total']} PASS"
    )
    for sc in lifecycle_receipt["scenarios"]:
        print(f"    [{'PASS' if sc['passed'] else 'FAIL'}] {sc['id']:<44} -> {sc['outcome']}")
    print(f"  Pre-Upload Secret Scan         : {len(leaks)} leaks detected across outputs/")
    print(f"  Local Verification Spend       : ${cost_report['poc_local_execution_usd']:.2f}")
    print("=" * 74)

    all_ok = (
        offline_report["all_stacks_valid"]
        and nat_perturbation["caught_nat_and_cidr_trap"]
        and workflow_audit["all_passed"]
        and oidc_audit["all_invariants_verified"]
        and lifecycle_receipt["all_passed"]
        and len(leaks) == 0
    )
    return 0 if all_ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
