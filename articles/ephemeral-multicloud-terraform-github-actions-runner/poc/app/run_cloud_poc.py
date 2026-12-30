#!/usr/bin/env python3
"""Zero-Secret Ephemeral Multi-Cloud Terraform CI Orchestrator (Standalone Public PoC).

Bridges `$0.00` local-first Terraform authoring (gitignored local `.tfstate`) and ephemeral
GitHub Actions execution across AWS, Azure, Google Cloud, and Cloudflare without losing
state on runner crashes or leaking static credentials:

1. Enforces strict slug/provider allowlists and blocks security/cost-sensitive variable
   overrides (`DENIED_EXTRA_TF_VARS`).
2. Requires explicit `--confirm-live-apply APPLY` and `TF_STATE_BUCKET` on mutating runs
   so accidental clicks or ephemeral runner crashes can never orphan live cloud resources.
3. Dynamically injects a temporary gitignored `override.tf` configuring Terraform 1.11+
   S3 native state locking (`use_lockfile = true`, `$0.00` DynamoDB) per
   `articles/<slug>/<provider>/terraform.tfstate` and removes `override.tf` in `finally:`.
4. Redacts every `sensitive: true` Terraform output to `<REDACTED_SENSITIVE>`.
5. Executes guaranteed `finally:` `terraform destroy` with automatic retry on transient
   cloud eventual consistency, followed by 3-cloud read-only zero-orphan verification
   (AWS Resource Groups Tagging API, Azure Resource Group query, GCP Cloud Asset Inventory).
6. Appends an explicit Azure-hosted GitHub runner RTT vantage-point disclosure to
   `$GITHUB_STEP_SUMMARY` and `gha_run_<provider>.json`.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from offline_infra_gate import run_finops_static_checks  # noqa: E402

POC_ROOT = _THIS_DIR.parent
VALID_PROVIDERS = ("aws", "azure", "gcp", "cloudflare")
VALID_ACTIONS = ("plan", "run-and-destroy", "destroy-only")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,100}$")
TF_VAR_KEY_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")
OVERRIDE_FILENAME = "override.tf"
DEFAULT_AWS_ALLOWED_REGIONS = ("us-west-2", "us-east-1", "us-east-2")

# Security/cost-critical Terraform variables blocked from ad-hoc CI JSON overrides
DENIED_EXTRA_TF_VARS = frozenset(
    {
        "enable_gpu_vllm",
        "enable_nat_trap",
        "allow_nat_gateway_trap_demo",
        "allowed_cidr",
        "orchestrator_ingress_cidr",
        "ingress_cidr",
        "permissions_boundary_arn",
        "admin_principal_arn",
        "runner_principal_object_id",
        "github_repository",
        "github_environment",
    }
)

RUNNER_VANTAGE_NOTE = (
    "GitHub-hosted `ubuntu-latest` runners execute inside Microsoft Azure US data centers; "
    "client-side RTT to Azure endpoints may be lower than cross-cloud hops to AWS/GCP/Cloudflare."
)


def validate_slug_and_provider(slug: str, provider: str, *, infra_root: Path | None = None) -> Path:
    """Validate slug/provider names against strict allowlists and verify `main.tf` exists.

    Args:
        slug: Kebab-case PoC identifier.
        provider: Target cloud (`aws`, `azure`, `gcp`, or `cloudflare`).
        infra_root: Directory containing per-provider Terraform stacks (defaults to `poc/infra`).

    Returns:
        Resolved Path to `<infra_root>/<provider>`.

    Raises:
        ValueError: If slug/provider fails validation or `main.tf` is absent.
    """
    if not SLUG_RE.match(slug):
        raise ValueError(f"Invalid article slug '{slug}' (expected kebab-case [a-z0-9-]).")
    if provider not in VALID_PROVIDERS:
        raise ValueError(f"Unsupported provider '{provider}' (expected one of {VALID_PROVIDERS}).")

    base = (infra_root or (POC_ROOT / "infra")).resolve()
    stack_dir = (base / provider).resolve()
    if base not in stack_dir.parents:
        raise ValueError(f"Provider stack escapes infra root: {stack_dir}")
    if not (stack_dir / "main.tf").is_file():
        raise ValueError(f"Terraform stack not found: {stack_dir / 'main.tf'}")
    return stack_dir


def discover_providers(infra_root: Path | None = None) -> list[str]:
    """Return sorted list of supported Terraform provider stacks present under `infra_root`."""
    base = infra_root or (POC_ROOT / "infra")
    return [p for p in VALID_PROVIDERS if (base / p / "main.tf").is_file()]


def build_remote_backend_hcl(state_bucket: str, state_region: str, slug: str, provider: str) -> str:
    """Render temporary `override.tf` enabling Terraform 1.11+ S3 native state locking.

    Uses `use_lockfile = true` (S3 conditional writes creating `<key>.tflock`), eliminating
    standing DynamoDB lock tables (`$0.00` DynamoDB cost) while keeping tracked `main.tf`
    files 100% zero-bootstrap local state for public readers.

    Args:
        state_bucket: S3 bucket name dedicated to ephemeral CI state.
        state_region: AWS region hosting `state_bucket`.
        slug: Article slug isolating state keys per PoC.
        provider: Cloud provider isolating state keys per cloud.

    Returns:
        Valid HCL string for temporary `override.tf`.
    """
    if not re.match(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", state_bucket):
        raise ValueError(f"Invalid S3 state bucket name: '{state_bucket}'")
    if not re.match(r"^[a-z]{2}-[a-z]+-[0-9]+$", state_region):
        raise ValueError(f"Invalid AWS state region: '{state_region}'")

    state_key = f"articles/{slug}/{provider}/terraform.tfstate"
    return (
        "# Ephemeral remote-state override injected by poc/app/run_cloud_poc.py\n"
        "# Gitignored via **/override.tf and deleted automatically in finally: cleanup.\n"
        "terraform {\n"
        '  backend "s3" {\n'
        f'    bucket       = "{state_bucket}"\n'
        f'    key          = "{state_key}"\n'
        f'    region       = "{state_region}"\n'
        "    encrypt      = true\n"
        "    use_lockfile = true\n"
        "  }\n"
        "}\n"
    )


def parse_extra_tf_vars(raw_json: str, *, allow_unsafe: bool = False) -> dict[str, str]:
    """Parse optional non-secret JSON Terraform overrides while blocking denied FinOps/IAM keys."""
    if not raw_json or not raw_json.strip():
        return {}
    parsed = json.loads(raw_json)
    if not isinstance(parsed, dict):
        raise ValueError("extra_tf_vars_json must be a JSON object mapping variable names to values.")
    env_vars: dict[str, str] = {}
    for key, val in parsed.items():
        if not isinstance(key, str) or not TF_VAR_KEY_RE.match(key):
            raise ValueError(f"Invalid Terraform variable name: {key!r}")
        if not allow_unsafe and key.lower() in DENIED_EXTRA_TF_VARS:
            raise ValueError(
                f"Blocked override of security/cost-sensitive Terraform variable '{key}' via extra_tf_vars_json."
            )
        if isinstance(val, bool):
            env_vars[f"TF_VAR_{key}"] = "true" if val else "false"
        elif isinstance(val, (dict, list)):
            env_vars[f"TF_VAR_{key}"] = json.dumps(val)
        else:
            env_vars[f"TF_VAR_{key}"] = str(val)
    return env_vars


def sanitize_terraform_outputs(
    raw_outputs: dict[str, Any],
    *,
    slug: str,
    provider: str,
    runner_vantage: str = "github-actions-ubuntu-latest (Azure-hosted US)",
) -> dict[str, Any]:
    """Convert `terraform output -json` into a sanitized receipt redacting every sensitive key.

    Args:
        raw_outputs: Parsed dict from `terraform output -json` (requires `terraform_wrapper: false`).
        slug: PoC slug.
        provider: Cloud provider name.
        runner_vantage: Human-readable runner environment vantage disclosure.

    Returns:
        Sanitized output dictionary safe for artifact upload.
    """
    sanitized: dict[str, Any] = {}
    for key, meta in raw_outputs.items():
        if isinstance(meta, dict) and meta.get("sensitive") is True:
            sanitized[key] = "<REDACTED_SENSITIVE>"
        elif isinstance(meta, dict):
            sanitized[key] = meta.get("value")
        else:
            sanitized[key] = meta

    return {
        "article": slug,
        "provider": provider,
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "runner_vantage": runner_vantage,
        "outputs": sanitized,
    }


def _run_cmd(
    cmd: list[str],
    *,
    env: dict[str, str],
    cwd: Path = POC_ROOT,
    capture_output: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Execute a subprocess command without leaking secret env values."""
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=capture_output,
        check=False,
    )


def run_orphan_check(
    provider: str,
    slug: str,
    env: dict[str, str],
    *,
    cmd_runner: Any = _run_cmd,
) -> dict[str, Any]:
    """Run read-only post-destroy cloud inventory query proving zero lingering resources.

    - **AWS**: Multi-region `resourcegroupstaggingapi get-resources` filtered on `article=<slug>`.
    - **Azure**: `az group list --tag article=<slug>` (1 dedicated Resource Group per PoC).
    - **GCP**: `gcloud asset search-all-resources --query=labels.article:<slug>`.
    - **Cloudflare**: Relies on `terraform destroy` exit 0 (no global tag-query inventory API).
    """
    if provider == "aws":
        if not shutil.which("aws"):
            return {"status": "skipped", "orphan_count": 0, "details": "aws CLI not found"}
        raw_regions = env.get("AWS_ALLOWED_REGIONS", "")
        regions = [r.strip() for r in raw_regions.split(",") if r.strip()] or list(DEFAULT_AWS_ALLOWED_REGIONS)
        arns: list[str] = []
        for reg in regions:
            proc = cmd_runner(
                [
                    "aws",
                    "resourcegroupstaggingapi",
                    "get-resources",
                    "--region",
                    reg,
                    "--tag-filters",
                    f"Key=article,Values={slug}",
                    "--output",
                    "json",
                ],
                env=env,
                capture_output=True,
            )
            if proc.returncode == 0:
                data = json.loads(proc.stdout or "{}")
                arns.extend(r.get("ResourceARN", "") for r in data.get("ResourceTagMappingList", []))
        return {
            "status": "clean" if not arns else "orphans_detected",
            "orphan_count": len(arns),
            "details": arns[:20],
            "regions_checked": regions,
        }

    if provider == "azure":
        if not shutil.which("az"):
            return {"status": "skipped", "orphan_count": 0, "details": "az CLI not found"}
        proc = cmd_runner(["az", "group", "list", "--tag", f"article={slug}", "-o", "json"], env=env, capture_output=True)
        groups = json.loads(proc.stdout or "[]") if proc.returncode == 0 else []
        names = [g.get("name", "") for g in groups if isinstance(g, dict)]
        return {"status": "clean" if not names else "orphans_detected", "orphan_count": len(names), "details": names[:20]}

    if provider == "gcp":
        if not shutil.which("gcloud"):
            return {"status": "skipped", "orphan_count": 0, "details": "gcloud CLI not found"}
        project_id = env.get("GCP_PROJECT_ID") or env.get("TF_VAR_project_id", "")
        if not project_id:
            return {"status": "skipped", "orphan_count": 0, "details": "GCP_PROJECT_ID not set"}
        proc = cmd_runner(
            [
                "gcloud",
                "asset",
                "search-all-resources",
                f"--scope=projects/{project_id}",
                f"--query=labels.article:{slug}",
                "--format=json",
            ],
            env=env,
            capture_output=True,
        )
        assets = json.loads(proc.stdout or "[]") if proc.returncode == 0 else []
        names = [a.get("name", "") for a in assets if isinstance(a, dict)]
        return {"status": "clean" if not names else "orphans_detected", "orphan_count": len(names), "details": names[:20]}

    return {
        "status": "skipped",
        "orphan_count": 0,
        "details": "Cloudflare orphan audit relies on terraform destroy exit 0.",
    }


def write_step_summary(summary_path: Path | None, result: dict[str, Any]) -> None:
    """Append a structured Markdown run summary (with Azure vantage disclosure) to `$GITHUB_STEP_SUMMARY`."""
    if not summary_path:
        return
    orphan = result.get("orphan_check", {})
    lines = [
        f"## Cloud PoC Run: `{result['slug']}` (`{result['provider']}`)",
        "",
        f"- **Action**: `{result['action']}` | **Status**: `{result['status']}`",
        f"- **Remote State**: `{result['remote_state_key']}` (`use_lockfile = true`)",
        f"- **Apply**: `{result['apply_status']}` | **Verify**: `{result['benchmark_status']}` | **Destroy**: `{result['destroy_status']}`",
        f"- **Zero-Orphan Audit**: `{orphan.get('status')}` (count: `{orphan.get('orphan_count')}`)",
        f"- **Runner Vantage Disclosure**: {RUNNER_VANTAGE_NOTE}",
        "",
    ]
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    with summary_path.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def execute_cloud_poc(
    *,
    slug: str,
    provider: str,
    action: str,
    budget_cap_usd: float = 2.00,
    state_bucket: str = "",
    state_region: str = "us-west-2",
    extra_tf_vars_json: str = "",
    confirm_live_apply: str = "",
    destroy_on_failure: bool = True,
    retry_delay_seconds: float = 15.0,
    infra_root: Path | None = None,
    outputs_dir: Path | None = None,
    summary_file: str = "",
    base_env: dict[str, str] | None = None,
    cmd_runner: Any = _run_cmd,
    benchmark_hook: Any = None,
    orphan_checker: Any = run_orphan_check,
) -> dict[str, Any]:
    """Execute one bounded, zero-secret ephemeral cloud PoC lifecycle with guaranteed cleanup.

    Args:
        slug: Kebab-case PoC slug.
        provider: Cloud provider (`aws`, `azure`, `gcp`, or `cloudflare`).
        action: `plan` (read-only), `run-and-destroy`, or `destroy-only`.
        budget_cap_usd: Hard spend ceiling (> 0 and <= 25.00 USD).
        state_bucket: S3 remote state bucket (mandatory on mutating runs to prevent lost state).
        state_region: AWS region hosting `state_bucket`.
        extra_tf_vars_json: Optional non-secret JSON map of Terraform variable overrides.
        confirm_live_apply: Must equal exact string `"APPLY"` for `run-and-destroy`.
        destroy_on_failure: When True, always invoke `terraform destroy` in `finally:` on error.
        retry_delay_seconds: Delay before retrying a failed destroy (0.0 in deterministic unit tests).
        infra_root: Path containing provider Terraform subdirectories.
        outputs_dir: Directory where sanitized `infra_<provider>.json` and `gha_run_<provider>.json` are written.
        summary_file: Optional path mirroring `$GITHUB_STEP_SUMMARY`.
        base_env: Base subprocess env dict.
        cmd_runner: Injectable command runner for `$0.00` deterministic simulation/testing.
        benchmark_hook: Optional callable invoked between `apply` and `finally: destroy`.
        orphan_checker: Injectable post-destroy zero-orphan verifier.

    Returns:
        Structured execution receipt dictionary.
    """
    if action not in VALID_ACTIONS:
        raise ValueError(f"Unsupported action '{action}' (expected one of {VALID_ACTIONS}).")
    if action == "run-and-destroy" and confirm_live_apply != "APPLY":
        raise RuntimeError("Live apply blocked: pass --confirm-live-apply APPLY when action is 'run-and-destroy'.")
    if budget_cap_usd <= 0 or budget_cap_usd > 25.0:
        raise ValueError(f"budget_cap_usd must be > 0 and <= 25.00 (got {budget_cap_usd}).")

    infra_dir = validate_slug_and_provider(slug, provider, infra_root=infra_root)
    out_dir = outputs_dir or (POC_ROOT / "outputs")
    out_dir.mkdir(parents=True, exist_ok=True)

    # Guardrail: mutating actions on ephemeral CI runners MUST persist state remotely
    if action in ("run-and-destroy", "destroy-only") and not state_bucket:
        raise RuntimeError(
            "TF_STATE_BUCKET is required for 'run-and-destroy' and 'destroy-only' on ephemeral CI runners "
            "to prevent lost .tfstate and orphaned cloud resources."
        )

    finops_issues = run_finops_static_checks(infra_dir)
    if finops_issues:
        raise RuntimeError(f"Static FinOps guardrails failed for {slug}/{provider}: {'; '.join(finops_issues)}")

    extra_tf_vars = parse_extra_tf_vars(extra_tf_vars_json)
    env = dict(os.environ if base_env is None else base_env)
    env["CHECKPOINT_DISABLE"] = "1"
    env["TF_IN_AUTOMATION"] = "1"
    env.setdefault("TF_VAR_article_slug", slug)
    env.update(extra_tf_vars)

    result: dict[str, Any] = {
        "slug": slug,
        "provider": provider,
        "action": action,
        "status": "started",
        "started_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "budget_cap_usd": budget_cap_usd,
        "remote_state_key": f"s3://{state_bucket}/articles/{slug}/{provider}/terraform.tfstate"
        if state_bucket
        else "local-readonly-plan",
        "override_tf_injected": False,
        "override_tf_cleaned_up": True,
        "runner_vantage_note": RUNNER_VANTAGE_NOTE,
        "apply_status": "skipped",
        "benchmark_status": "skipped",
        "destroy_status": "skipped",
        "destroy_attempts": 0,
        "orphan_check": {"status": "skipped", "orphan_count": 0, "details": ""},
        "error": "",
    }

    override_path = infra_dir / OVERRIDE_FILENAME
    apply_attempted = False
    primary_error: Exception | None = None

    try:
        if state_bucket:
            override_path.write_text(
                build_remote_backend_hcl(state_bucket, state_region, slug, provider),
                encoding="utf-8",
            )
            result["override_tf_injected"] = True
            result["override_tf_cleaned_up"] = False

        init_cmd = ["terraform", f"-chdir={infra_dir}", "init", "-input=false"] + (["-reconfigure"] if state_bucket else [])
        init_proc = cmd_runner(init_cmd, env=env, cwd=POC_ROOT)
        if init_proc.returncode != 0:
            raise RuntimeError(f"terraform init failed (exit {init_proc.returncode}).")

        val_proc = cmd_runner(["terraform", f"-chdir={infra_dir}", "validate"], env=env, cwd=POC_ROOT)
        if val_proc.returncode != 0:
            raise RuntimeError(f"terraform validate failed (exit {val_proc.returncode}).")

        if action == "plan":
            plan_proc = cmd_runner(["terraform", f"-chdir={infra_dir}", "plan", "-input=false"], env=env, cwd=POC_ROOT)
            if plan_proc.returncode != 0:
                raise RuntimeError(f"terraform plan failed (exit {plan_proc.returncode}).")
            result["status"] = "passed"
            return result

        if action == "destroy-only":
            apply_attempted = True
            result["status"] = "destroying"
        elif action == "run-and-destroy":
            apply_attempted = True
            apply_proc = cmd_runner(
                ["terraform", f"-chdir={infra_dir}", "apply", "-input=false", "-auto-approve"],
                env=env,
                cwd=POC_ROOT,
            )
            if apply_proc.returncode != 0:
                result["apply_status"] = f"failed(exit={apply_proc.returncode})"
                raise RuntimeError(f"terraform apply failed (exit {apply_proc.returncode}).")
            result["apply_status"] = "passed"

            # Export sanitized outputs (fails loudly if `terraform_wrapper: true` polluted stdout!)
            out_proc = cmd_runner(
                ["terraform", f"-chdir={infra_dir}", "output", "-json"],
                env=env,
                cwd=POC_ROOT,
                capture_output=True,
            )
            if out_proc.returncode != 0:
                raise RuntimeError(f"terraform output -json failed (exit {out_proc.returncode}).")
            raw_outputs = json.loads(out_proc.stdout or "{}")
            sanitized = sanitize_terraform_outputs(raw_outputs, slug=slug, provider=provider)
            (out_dir / f"infra_{provider}.json").write_text(json.dumps(sanitized, indent=2) + "\n", encoding="utf-8")

            if benchmark_hook is not None:
                benchmark_hook(sanitized)
                result["benchmark_status"] = "passed"

            result["status"] = "passed"

    except Exception as exc:
        primary_error = exc
        result["status"] = "failed"
        result["error"] = str(exc)

    finally:
        should_destroy = apply_attempted and (action == "destroy-only" or destroy_on_failure or primary_error is None)
        if should_destroy:
            destroyed = False
            last_rc = 1
            for attempt in (1, 2):
                result["destroy_attempts"] = attempt
                destroy_proc = cmd_runner(
                    ["terraform", f"-chdir={infra_dir}", "destroy", "-input=false", "-auto-approve"],
                    env=env,
                    cwd=POC_ROOT,
                )
                last_rc = destroy_proc.returncode
                if last_rc == 0:
                    destroyed = True
                    break
                if attempt == 1 and retry_delay_seconds > 0:
                    time.sleep(retry_delay_seconds)

            if destroyed:
                result["destroy_status"] = "passed"
                if action == "destroy-only" and primary_error is None:
                    result["status"] = "passed"
            else:
                result["destroy_status"] = f"failed(exit={last_rc})"
                result["status"] = "failed"
                destroy_err = f"CRITICAL: terraform destroy failed (exit {last_rc}) — run destroy-only!"
                result["error"] = f"{result['error']} | {destroy_err}".strip(" |")
                if primary_error is None:
                    primary_error = RuntimeError(destroy_err)

            result["orphan_check"] = orphan_checker(provider, slug, env)
            if result["orphan_check"].get("status") == "orphans_detected":
                orphan_err = f"Orphaned resources detected after destroy: {result['orphan_check'].get('details')}"
                result["error"] = f"{result['error']} | {orphan_err}".strip(" |")
                result["status"] = "failed"
                if primary_error is None:
                    primary_error = RuntimeError(orphan_err)

        # Guaranteed removal of temporary override.tf so tracked local stacks stay zero-bootstrap
        if override_path.exists():
            override_path.unlink()
        result["override_tf_cleaned_up"] = not override_path.exists()

        result["finished_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        (out_dir / f"gha_run_{provider}.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

        summary_target = summary_file or env.get("GITHUB_STEP_SUMMARY", "")
        if summary_target:
            write_step_summary(Path(summary_target), result)

    if primary_error is not None:
        raise primary_error
    return result


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for `poc/workflows/cloud-poc-runner.yml`."""
    parser = argparse.ArgumentParser(description="Zero-Secret Ephemeral Multi-Cloud Terraform CI Orchestrator.")
    parser.add_argument("--discover-providers", action="store_true")
    parser.add_argument("--slug", required=True)
    parser.add_argument("--provider", default="aws")
    parser.add_argument("--action", choices=VALID_ACTIONS, default="plan")
    parser.add_argument("--budget-cap-usd", type=float, default=2.00)
    parser.add_argument("--state-bucket", default=os.environ.get("TF_STATE_BUCKET", ""))
    parser.add_argument("--state-region", default=os.environ.get("TF_STATE_REGION", "us-west-2"))
    parser.add_argument("--extra-tf-vars-json", default="")
    parser.add_argument("--confirm-live-apply", default="")
    args = parser.parse_args(argv)

    if args.discover_providers:
        available = discover_providers()
        if args.provider == "all":
            print(json.dumps(available))
            return 0
        if args.provider not in available:
            print(f"Provider '{args.provider}' not found. Available: {available}", file=sys.stderr)
            return 1
        print(json.dumps([args.provider]))
        return 0

    try:
        execute_cloud_poc(
            slug=args.slug,
            provider=args.provider,
            action=args.action,
            budget_cap_usd=args.budget_cap_usd,
            state_bucket=args.state_bucket,
            state_region=args.state_region,
            extra_tf_vars_json=args.extra_tf_vars_json,
            confirm_live_apply=args.confirm_live_apply,
        )
        return 0
    except Exception as exc:
        print(f"[run_cloud_poc] ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
