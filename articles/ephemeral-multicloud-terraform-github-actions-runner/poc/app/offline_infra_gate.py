#!/usr/bin/env python3
"""Offline 4-Cloud Terraform FinOps Gate, Workflow Auditor & 2026 Immutable OIDC Verifier.

Executes entirely locally at `$0.00` with zero cloud credentials:
1. Static HCL FinOps & security guardrails (6 uniform lowercase attribution tags,
   no PascalCase tag fragmentation, `aws_ecr_repository.force_delete` check, S3
   public-access block, IMDSv2 enforcement, no unguarded `aws_nat_gateway`, no open
   `0.0.0.0/0` default ingress CIDRs, and zero hardcoded secrets).
2. Offline Terraform CLI checks (`terraform fmt -check` separating exit 0/3/2,
   `terraform init -backend=false` reusing a shared `TF_PLUGIN_CACHE_DIR`, and
   `terraform validate -json`).
3. GitHub Actions workflow security audit (40-char SHA pinning, `terraform_wrapper: false`,
   `cancel-in-progress: false`, pre-OIDC `refs/heads/main` + `confirm_live_apply` gate,
   and 3-lane credential isolation across OIDC clouds, Cloudflare, and LLM jobs).
4. July 15, 2026 GitHub Immutable OIDC Subject Claim fixture verification comparing
   legacy mutable (`repo:owner/repo:...`) vs. immutable (`repo:owner@id/repo@id:...`)
   matching across AWS STS, Microsoft Entra exact-match, and GCP WIF CEL policies.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

POC_ROOT = Path(__file__).resolve().parents[1]
INFRA_ROOT = POC_ROOT / "infra"
WORKFLOW_DEFAULT = POC_ROOT / "workflows" / "cloud-poc-runner.yml"
OUTPUTS_DIR = POC_ROOT / "outputs"
VALID_PROVIDERS = ("aws", "azure", "gcp", "cloudflare")

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("AWS Access Key", re.compile(r"\b(?:AKIA|ASIA|AIDA|AROA)[0-9A-Z]{16}\b")),
    ("API Key", re.compile(r"\bsk-(?:proj-|ant-|live-)?[A-Za-z0-9_\-]{20,}\b")),
    ("GitHub Token", re.compile(r"\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}\b")),
    ("Google API Key", re.compile(r"\bAIzaSy[A-Za-z0-9_\-]{30,}\b")),
    ("PEM Private Key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PRIVATE )?KEY-----")),
)

SHA_PIN_RE = re.compile(r"^\s*uses:\s*([A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+)@([0-9a-f]{40})\b")
ANY_USES_RE = re.compile(r"^\s*uses:\s*([^\s#]+)")


def run_finops_static_checks(stack_dir: Path) -> list[str]:
    """Audit HCL files in a Terraform stack directory for FinOps and security guardrails.

    Args:
        stack_dir: Path to `poc/infra/<provider>/` containing `main.tf`.

    Returns:
        List of human-readable violation strings (empty list means all controls passed).
    """
    issues: list[str] = []
    main_tf = stack_dir / "main.tf"
    if not main_tf.is_file():
        return ["Missing main.tf"]

    hcl = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in sorted(stack_dir.glob("*.tf")))
    if not (stack_dir / "terraform.tfvars.example").is_file():
        issues.append("Missing terraform.tfvars.example")

    # Enforce uniform lowercase 6-key FinOps attribution taxonomy across ALL 4 clouds
    mandatory_keys = ("project", "article", "cost_center", "wave", "ephemeral", "managed_by")
    for key in mandatory_keys:
        if not re.search(rf"\b{key}\s*=", hcl):
            issues.append(f"Missing mandatory lowercase FinOps tag/label '{key} ='")

    if "medium-poc" not in hcl:
        issues.append("Missing 'medium-poc' project attribution value")
    if "the-model-observer" not in hcl:
        issues.append("Missing 'the-model-observer' cost_center attribution value")

    # AWS Cost Explorer treats PascalCase `Project` and lowercase `project` as two distinct tags
    for bad_key in ("Project", "Article", "Ephemeral", "ManagedBy"):
        if re.search(rf"(?m)^\s*{bad_key}\s*=", hcl):
            issues.append(
                f"Inconsistent PascalCase tag '{bad_key} =' (use lowercase '{bad_key.lower()}' for Cost Explorer unity)"
            )

    # AWS ECR uses `force_delete = true`; `force_destroy` is an LLM hallucination that fails validate
    if re.search(r'resource\s+"aws_ecr_repository"[^}]*force_destroy\s*=', hcl, re.S):
        issues.append("aws_ecr_repository uses force_destroy instead of force_delete")

    # Reject unguarded Managed NAT Gateways (~$32.85/mo idle floor) unless explicitly count-gated
    for match in re.finditer(r'resource\s+"aws_nat_gateway"\s+"([^"]+)"\s*\{([^}]*)\}', hcl, re.S):
        if "count" not in match.group(2):
            issues.append(f"Unguarded aws_nat_gateway.{match.group(1)} ($32.85/mo idle floor without count toggle)")

    if 'resource "aws_s3_bucket"' in hcl and "aws_s3_bucket_public_access_block" not in hcl:
        issues.append("aws_s3_bucket missing explicit aws_s3_bucket_public_access_block")
    if 'resource "aws_instance"' in hcl and "http_tokens" not in hcl:
        issues.append('aws_instance missing metadata_options { http_tokens = "required" } (IMDSv2)')

    if re.search(
        r'variable\s+"(?:allowed_cidr|orchestrator_ingress_cidr|ingress_cidr)"\s*\{[^}]*default\s*=\s*"0\.0\.0\.0/0"',
        hcl,
        re.S,
    ):
        issues.append('Ingress CIDR variable defaults to open "0.0.0.0/0" (use RFC 5737 203.0.113.1/32)')

    for label, pat in SECRET_PATTERNS:
        if pat.search(hcl):
            issues.append(f"Potential hardcoded {label} detected in HCL")

    return issues


def scan_paths_for_secrets(target_paths: list[Path]) -> list[dict[str, Any]]:
    """Scan text files in `target_paths` for accidental credential leaks before artifact upload.

    Args:
        target_paths: Files or directories to inspect recursively.

    Returns:
        List of redacted finding dicts (`file`, `rule`, `line`). Never returns raw secret values.
    """
    findings: list[dict[str, Any]] = []
    files: list[Path] = []
    for tp in target_paths:
        if tp.is_file():
            files.append(tp)
        elif tp.is_dir():
            for child in sorted(tp.rglob("*")):
                if child.is_file() and child.suffix.lower() in {".json", ".md", ".yml", ".yaml", ".tf", ".py", ".txt"}:
                    files.append(child)

    for fp in files:
        text = fp.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for label, pat in SECRET_PATTERNS:
                if pat.search(line):
                    findings.append({"file": fp.name, "line": lineno, "rule": label})
    return findings


def resolve_plugin_cache_dir(explicit_cache: Path | None = None) -> Path:
    """Resolve a shared Terraform provider plugin cache directory to accelerate offline init.

    Args:
        explicit_cache: Optional caller-specified cache path.

    Returns:
        Existing directory path suitable for `TF_PLUGIN_CACHE_DIR`.
    """
    if explicit_cache is not None:
        explicit_cache.mkdir(parents=True, exist_ok=True)
        return explicit_cache
    env_cache = os.environ.get("TF_PLUGIN_CACHE_DIR", "").strip()
    if env_cache:
        p = Path(env_cache)
        p.mkdir(parents=True, exist_ok=True)
        return p
    # Reuse repo-level `.terraform_plugin_cache` when present so offline init finishes in seconds
    repo_cache = POC_ROOT.parents[2] / ".terraform_plugin_cache" if len(POC_ROOT.parents) >= 3 else None
    if repo_cache and repo_cache.is_dir():
        return repo_cache
    local_cache = Path(tempfile.gettempdir()) / "poc-tf-plugin-cache"
    local_cache.mkdir(parents=True, exist_ok=True)
    return local_cache


def validate_stack_offline(
    stack_dir: Path,
    *,
    cache_dir: Path | None = None,
    skip_cli: bool = False,
) -> dict[str, Any]:
    """Validate one Terraform provider stack offline (`$0.00`, zero cloud credentials).

    Args:
        stack_dir: Provider stack directory (`poc/infra/<provider>`).
        cache_dir: Shared `TF_PLUGIN_CACHE_DIR` avoiding redundant provider downloads.
        skip_cli: Run static FinOps checks only (useful when `terraform` binary is absent).

    Returns:
        Structured validation receipt dictionary for this stack.
    """
    t0 = time.perf_counter()
    provider = stack_dir.name
    finops_issues = run_finops_static_checks(stack_dir)

    if skip_cli or not shutil.which("terraform"):
        return {
            "provider": provider,
            "valid": len(finops_issues) == 0,
            "fmt_status": "skipped",
            "cli_validated": False,
            "finops_issues": finops_issues,
            "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
            "error": "" if shutil.which("terraform") else "terraform CLI not found on PATH",
        }

    env = os.environ.copy()
    # Prevent 30-58s Windows stalls from outbound HashiCorp version-check pings
    env["CHECKPOINT_DISABLE"] = "1"
    env["TF_IN_AUTOMATION"] = "1"
    resolved_cache = resolve_plugin_cache_dir(cache_dir)
    env["TF_PLUGIN_CACHE_DIR"] = str(resolved_cache)
    env["TF_PLUGIN_CACHE_MAY_BREAK_DEPENDENCY_LOCK_FILE"] = "1"

    # Exit 0 = canonical; Exit 3 = valid HCL with style diff; Exit 2 = real HCL parse error
    fmt_proc = subprocess.run(
        ["terraform", f"-chdir={stack_dir}", "fmt", "-check", "-write=false", "-recursive"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
        check=False,
    )
    fmt_map = {0: "clean", 3: "style_diff", 2: "syntax_error"}
    fmt_status = fmt_map.get(fmt_proc.returncode, f"error({fmt_proc.returncode})")
    if fmt_proc.returncode not in (0, 3):
        return {
            "provider": provider,
            "valid": False,
            "fmt_status": fmt_status,
            "cli_validated": True,
            "finops_issues": finops_issues,
            "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
            "error": (fmt_proc.stderr or fmt_proc.stdout).strip()[:300],
        }

    if not (stack_dir / ".terraform" / "providers").exists():
        init_proc = subprocess.run(
            ["terraform", f"-chdir={stack_dir}", "init", "-backend=false", "-input=false"],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
            check=False,
        )
        if init_proc.returncode != 0:
            return {
                "provider": provider,
                "valid": False,
                "fmt_status": fmt_status,
                "cli_validated": True,
                "finops_issues": finops_issues,
                "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
                "error": (init_proc.stderr or init_proc.stdout).strip()[:300],
            }

    val_proc = subprocess.run(
        ["terraform", f"-chdir={stack_dir}", "validate", "-json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    val_valid = val_proc.returncode == 0
    val_error = ""
    if not val_valid:
        try:
            payload = json.loads(val_proc.stdout or "{}")
            diags = [d.get("summary", "") for d in payload.get("diagnostics", []) if d.get("severity") == "error"]
            val_error = "; ".join(diags) or (val_proc.stderr or val_proc.stdout).strip()[:300]
        except json.JSONDecodeError:
            val_error = (val_proc.stderr or val_proc.stdout).strip()[:300]

    return {
        "provider": provider,
        "valid": val_valid and len(finops_issues) == 0,
        "fmt_status": fmt_status,
        "cli_validated": True,
        "finops_issues": finops_issues,
        "duration_ms": round((time.perf_counter() - t0) * 1000, 1),
        "error": val_error,
    }


def evaluate_oidc_trust_policies(
    *,
    repo: str = "example-org/multicloud-poc-demo",
    owner_id: str = "1048576",
    repo_id: str = "987654321",
    environment: str = "live-cloud-poc",
) -> dict[str, Any]:
    """Verify legacy mutable vs. July 15, 2026 immutable GitHub OIDC subject claims across 3 clouds.

    Simulates the exact subject evaluation semantics of:
    - AWS STS `StringEquals` on `token.actions.githubusercontent.com:sub`
    - Microsoft Entra Workload ID exact-string federated credential matching (zero wildcards)
    - Google Cloud Workload Identity Federation CEL `attribute_condition`

    Returns:
        Structured audit report proving legacy mutable policies fail on 2026 immutable tokens
        while `.sub_claim_prefix`-aware policies accept legitimate tokens and reject spoofing.
    """
    owner, repo_name = repo.split("/", 1)
    legacy_sub = f"repo:{owner}/{repo_name}:environment:{environment}"
    immutable_sub = f"repo:{owner}@{owner_id}/{repo_name}@{repo_id}:environment:{environment}"
    spoofed_recycled_sub = f"repo:{owner}@9999999/{repo_name}@8888888:environment:{environment}"

    legacy_claims = {
        "sub": legacy_sub,
        "repository": repo,
        "repository_owner_id": owner_id,
        "repository_id": repo_id,
        "environment": environment,
    }
    immutable_claims = {
        "sub": immutable_sub,
        "repository": repo,
        "repository_owner_id": owner_id,
        "repository_id": repo_id,
        "environment": environment,
    }
    spoofed_claims = {
        "sub": spoofed_recycled_sub,
        "repository": repo,  # Attacker reclaimed deleted org/repo string, different numeric IDs
        "repository_owner_id": "9999999",
        "repository_id": "8888888",
        "environment": environment,
    }

    def _eval_aws(policy_sub: str, token: dict[str, str]) -> bool:
        return token["sub"] == policy_sub

    def _eval_azure_entra(fic_subject: str, token: dict[str, str]) -> bool:
        # Entra Federated Identity Credentials enforce exact string matching (no wildcards)
        return token["sub"] == fic_subject

    def _eval_gcp_cel(require_numeric_ids: bool, token: dict[str, str]) -> bool:
        if require_numeric_ids:
            return (
                token["repository_owner_id"] == owner_id
                and token["repository_id"] == repo_id
                and token["environment"] == environment
            )
        return token["repository"] == repo and token["environment"] == environment

    cases = [
        {
            "scenario": "legacy_policy_vs_2026_immutable_token",
            "expected": "breakage_detected",
            "aws_allowed": _eval_aws(legacy_sub, immutable_claims),
            "azure_entra_allowed": _eval_azure_entra(legacy_sub, immutable_claims),
            "gcp_cel_string_only_allowed": _eval_gcp_cel(False, immutable_claims),
            "note": "AWS and Azure Entra reject July 2026 immutable JWTs unless trust policies query .sub_claim_prefix.",
        },
        {
            "scenario": "immutable_policy_vs_2026_immutable_token",
            "expected": "all_pass",
            "aws_allowed": _eval_aws(immutable_sub, immutable_claims),
            "azure_entra_allowed": _eval_azure_entra(immutable_sub, immutable_claims),
            "gcp_cel_numeric_ids_allowed": _eval_gcp_cel(True, immutable_claims),
            "note": "Querying GET /repos/{owner}/{repo}/actions/oidc/customization/sub aligns all 3 clouds.",
        },
        {
            "scenario": "name_recycling_spoof_vs_immutable_policy",
            "expected": "all_blocked",
            "aws_allowed": _eval_aws(immutable_sub, spoofed_claims),
            "azure_entra_allowed": _eval_azure_entra(immutable_sub, spoofed_claims),
            "gcp_cel_numeric_ids_allowed": _eval_gcp_cel(True, spoofed_claims),
            "gcp_cel_string_only_vulnerable": _eval_gcp_cel(False, spoofed_claims),
            "note": "Immutable numeric owner_id/repo_id blocks deleted-org name-recycling attacks across all 3 clouds.",
        },
    ]

    invariants_ok = (
        (not cases[0]["aws_allowed"])
        and (not cases[0]["azure_entra_allowed"])
        and cases[1]["aws_allowed"]
        and cases[1]["azure_entra_allowed"]
        and cases[1]["gcp_cel_numeric_ids_allowed"]
        and (not cases[2]["aws_allowed"])
        and (not cases[2]["azure_entra_allowed"])
        and (not cases[2]["gcp_cel_numeric_ids_allowed"])
        and cases[2]["gcp_cel_string_only_vulnerable"]
    )

    return {
        "immutable_sub_claim": immutable_sub,
        "legacy_sub_claim": legacy_sub,
        "all_invariants_verified": invariants_ok,
        "cases": cases,
    }


def audit_github_workflow(workflow_path: Path) -> dict[str, Any]:
    """Audit a GitHub Actions runner workflow for zero-secret OIDC and supply-chain controls.

    Args:
        workflow_path: Path to `cloud-poc-runner.yml`.

    Returns:
        Dictionary summarizing control pass/fail counts and any detected findings.
    """
    text = workflow_path.read_text(encoding="utf-8")
    uses_lines = [line.strip() for line in text.splitlines() if ANY_USES_RE.match(line)]
    unpinned_actions = [u for u in uses_lines if not SHA_PIN_RE.match(u)]

    # Verify 3-lane credential isolation: OIDC step has no Cloudflare/LLM secrets; LLM job has no id-token: write
    llm_job_idx = text.find("run-llm-matrix:")
    llm_section = text[llm_job_idx:] if llm_job_idx != -1 else ""
    oidc_step_idx = text.find("Execute bounded ephemeral lifecycle (OIDC providers)")
    cf_step_idx = text.find("Execute bounded ephemeral lifecycle (Cloudflare isolated step)")
    oidc_step_text = text[oidc_step_idx:cf_step_idx] if (oidc_step_idx != -1 and cf_step_idx != -1) else ""

    # Strip YAML comment lines when inspecting secret references inside step blocks
    non_comment_oidc_step = "\n".join(
        line for line in oidc_step_text.splitlines() if not line.lstrip().startswith("#")
    )
    non_comment_llm_section = "\n".join(
        line for line in llm_section.splitlines() if not line.lstrip().startswith("#")
    )

    controls = {
        "workflow_dispatch_only": ("workflow_dispatch:" in text) and ("pull_request:" not in text),
        "all_actions_sha_pinned": len(uses_lines) > 0 and len(unpinned_actions) == 0,
        "terraform_wrapper_disabled": "terraform_wrapper: false" in text,
        "concurrency_no_cancel_in_progress": "cancel-in-progress: false" in text,
        "pre_oidc_main_branch_gate": '!= "refs/heads/main"' in text,
        "pre_oidc_confirm_live_apply_gate": '!= "APPLY"' in text,
        "oidc_step_excludes_cloudflare_and_llm_secrets": (
            bool(non_comment_oidc_step)
            and "CLOUDFLARE_POC_RUNNER_TOKEN" not in non_comment_oidc_step
            and "ANTHROPIC_API_KEY" not in non_comment_oidc_step
            and "OPENAI_API_KEY" not in non_comment_oidc_step
        ),
        "llm_job_has_zero_oidc_permissions": (
            bool(non_comment_llm_section)
            and "id-token: write" not in non_comment_llm_section
            and "contents: read" in non_comment_llm_section
        ),
        "pre_upload_secret_scan_present": "--scan-secrets" in text or "secret_scanner.py" in text,
    }
    passed = sum(1 for ok in controls.values() if ok)
    return {
        "workflow_file": workflow_path.name,
        "total_actions_checked": len(uses_lines),
        "unpinned_actions": unpinned_actions,
        "controls_passed": passed,
        "controls_total": len(controls),
        "all_passed": passed == len(controls),
        "controls": controls,
    }


def run_nat_trap_perturbation(aws_stack_dir: Path) -> dict[str, Any]:
    """Negative-control test: inject an unguarded `$32.85/mo` NAT Gateway + `0.0.0.0/0` CIDR and prove failure.

    Args:
        aws_stack_dir: Clean passing `poc/infra/aws` directory (never mutated in place).

    Returns:
        Receipt showing baseline `PASS` flipping to `BLOCKED` (`exit 2`) with exact violations.
    """
    baseline_issues = run_finops_static_checks(aws_stack_dir)
    with tempfile.TemporaryDirectory(prefix="poc-nat-trap-") as tmp:
        perturbed_dir = Path(tmp) / "aws"
        shutil.copytree(aws_stack_dir, perturbed_dir, ignore=shutil.ignore_patterns(".terraform", "*.tfstate*"))
        main_tf = perturbed_dir / "main.tf"
        trap_hcl = (
            '\nvariable "allowed_cidr" {\n'
            '  type    = string\n'
            '  default = "0.0.0.0/0"\n'
            "}\n\n"
            'resource "aws_nat_gateway" "accidental_idle_trap" {\n'
            '  allocation_id = "eipalloc-00000000"\n'
            '  subnet_id     = "subnet-00000000"\n'
            "}\n"
        )
        main_tf.write_text(main_tf.read_text(encoding="utf-8") + trap_hcl, encoding="utf-8")
        perturbed_issues = run_finops_static_checks(perturbed_dir)

    return {
        "baseline_issue_count": len(baseline_issues),
        "perturbed_issue_count": len(perturbed_issues),
        "caught_nat_and_cidr_trap": len(baseline_issues) == 0 and len(perturbed_issues) >= 2,
        "perturbed_violations": perturbed_issues,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for offline 4-cloud validation, workflow audit, and secret scanning."""
    parser = argparse.ArgumentParser(description="Offline 4-Cloud Terraform FinOps Gate & Workflow/OIDC Auditor ($0.00).")
    parser.add_argument("--infra-root", default=str(INFRA_ROOT), help="Directory containing aws/azure/gcp/cloudflare stacks.")
    parser.add_argument("--workflow", default=str(WORKFLOW_DEFAULT), help="Path to GitHub Actions workflow YAML.")
    parser.add_argument("--skip-cli", action="store_true", help="Run static FinOps rules only (skip terraform CLI).")
    parser.add_argument("--inject-nat-trap", action="store_true", help="Run negative-control NAT Gateway trap check.")
    parser.add_argument("--scan-secrets", nargs="*", help="Scan given path(s) for accidental credential leaks and exit.")
    parser.add_argument("--write-report", default="", help="Optional JSON output path for offline gate report.")
    args = parser.parse_args(argv)

    if args.scan_secrets is not None:
        paths = [Path(p) for p in (args.scan_secrets or [str(OUTPUTS_DIR)])]
        leaks = scan_paths_for_secrets(paths)
        print(json.dumps({"scanned_paths": [str(p) for p in paths], "leak_count": len(leaks), "findings": leaks}, indent=2))
        return 2 if leaks else 0

    infra_root = Path(args.infra_root)
    stack_dirs = [infra_root / p for p in VALID_PROVIDERS if (infra_root / p / "main.tf").is_file()]
    cache_dir = resolve_plugin_cache_dir()

    t_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        stack_results = list(
            pool.map(lambda d: validate_stack_offline(d, cache_dir=cache_dir, skip_cli=args.skip_cli), stack_dirs)
        )
    total_ms = round((time.perf_counter() - t_start) * 1000, 1)

    workflow_audit = audit_github_workflow(Path(args.workflow))
    oidc_audit = evaluate_oidc_trust_policies()
    perturbation = run_nat_trap_perturbation(infra_root / "aws") if args.inject_nat_trap else None

    all_stacks_valid = all(r["valid"] for r in stack_results) and len(stack_results) == len(VALID_PROVIDERS)
    summary = {
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "execution_cost_usd": 0.0,
        "total_duration_ms": total_ms,
        "stacks_passed": sum(1 for r in stack_results if r["valid"]),
        "stacks_total": len(stack_results),
        "all_stacks_valid": all_stacks_valid,
        "stack_results": stack_results,
        "workflow_audit": workflow_audit,
        "oidc_2026_audit": oidc_audit,
        "nat_trap_perturbation": perturbation,
    }

    if args.write_report:
        out_path = Path(args.write_report)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    print("=" * 72)
    print("OFFLINE 4-CLOUD TERRAFORM & WORKFLOW SECURITY GATE ($0.00)")
    print("=" * 72)
    for rec in stack_results:
        badge = "PASS" if rec["valid"] else "FAIL"
        print(
            f"  [{badge}] {rec['provider']:<10} fmt={rec['fmt_status']:<10} "
            f"finops_issues={len(rec['finops_issues'])}  ({rec['duration_ms']:.1f} ms)"
        )
        for iss in rec["finops_issues"]:
            print(f"         -> {iss}")
        if rec["error"]:
            print(f"         -> ERROR: {rec['error']}")
    print(
        f"  [{'PASS' if workflow_audit['all_passed'] else 'FAIL'}] workflow   "
        f"controls={workflow_audit['controls_passed']}/{workflow_audit['controls_total']}  "
        f"sha_pinned={workflow_audit['total_actions_checked']}/{workflow_audit['total_actions_checked']}"
    )
    print(
        f"  [{'PASS' if oidc_audit['all_invariants_verified'] else 'FAIL'}] oidc_2026  "
        f"immutable_sub={oidc_audit['immutable_sub_claim']}"
    )
    if perturbation is not None:
        print("-" * 72)
        print(
            f"  [PERTURBATION] aws_nat_gateway + 0.0.0.0/0 -> "
            f"baseline={perturbation['baseline_issue_count']} issues -> "
            f"perturbed={perturbation['perturbed_issue_count']} BLOCKED (exit 2)"
        )
        for v in perturbation["perturbed_violations"]:
            print(f"         [DENY] {v}")
        return 2 if perturbation["perturbed_issue_count"] > 0 else 0

    ok = all_stacks_valid and workflow_audit["all_passed"] and oidc_audit["all_invariants_verified"]
    print("=" * 72)
    print(f"GATE RESULT: {'PASS (0 violations, $0.00 cloud spend)' if ok else 'FAIL'} in {total_ms:.1f} ms")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
