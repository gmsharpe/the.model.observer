#!/usr/bin/env python3
"""Studio-wide offline Terraform + FinOps guardrail validator ($0.00, zero credentials).

Validates every `articles/*/poc/infra/<provider>/main.tf` stack across the repository:
1. Checks `terraform.tfvars.example` presence.
2. Runs `terraform fmt -check -write=false` (exit 0 clean, exit 3 formatting diff, exit 2 parse error).
3. Runs `terraform init -backend=false -input=false` (reusing a local provider plugin cache when
   available so offline validation finishes quickly without redundant provider downloads).
4. Runs `terraform validate -json`.
5. Runs static FinOps & hygiene guardrails:
   - Mandatory ephemeral tags/labels (`medium-poc`, `ephemeral`)
   - No `force_destroy` typo on `aws_ecr_repository` (must be `force_delete`)
   - No accidental unguarded `aws_nat_gateway` unless gated behind `count = var.enable_nat_trap ? 1 : 0`
   - No hardcoded static cloud secrets (`AKIA...`, `sk-...`, PEM keys)

Usage:
  python shared/infra_templates/validate_all_infra.py
  python shared/infra_templates/validate_all_infra.py --slug <slug> --format
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
ARTICLES_DIR = REPO_ROOT / "articles"
BOOTSTRAP_DIR = REPO_ROOT / "shared" / "infra_templates" / "bootstrap"

SECRET_PATTERNS = [
    ("AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("API Key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{20,}\b")),
    ("PEM Key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |PRIVATE )?KEY-----")),
]


def build_local_plugin_cache(cache_dir: Path) -> Path:
    """Seed a shared local Terraform plugin cache from existing initialized stacks.

    Avoids re-downloading 100+ MB provider binaries across 60+ stacks during offline validation.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    for exe in ARTICLES_DIR.glob("*/poc/infra/*/.terraform/providers/registry.terraform.io/*/*/*/*/*.exe"):
        # Structure: .../registry.terraform.io/<ns>/<type>/<ver>/<os_arch>/<exe>
        parts = exe.parts
        try:
            idx = parts.index("registry.terraform.io")
        except ValueError:
            continue
        rel = Path(*parts[idx:])
        dst = cache_dir / rel
        if not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(exe, dst)
    return cache_dir


def run_finops_static_checks(stack_dir: Path) -> list[str]:
    """Check HCL files for studio FinOps and security guardrails."""
    issues: list[str] = []
    if stack_dir.name == "fixtures":
        return issues

    main_tf = stack_dir / "main.tf"
    if not main_tf.exists():
        return ["Missing main.tf"]

    hcl = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in sorted(stack_dir.glob("*.tf")))
    if not (stack_dir / "terraform.tfvars.example").exists():
        issues.append("Missing terraform.tfvars.example")

    # Enforce uniform lowercase 6-key FinOps attribution taxonomy across ALL clouds
    mandatory_keys = ["project", "article", "cost_center", "wave", "ephemeral", "managed_by"]
    for key in mandatory_keys:
        if not re.search(rf"\b{key}\s*=", hcl):
            issues.append(f"Missing mandatory lowercase FinOps tag/label '{key} ='")

    if "medium-poc" not in hcl:
        issues.append("Missing 'medium-poc' project attribution value")
    if "the-model-observer" not in hcl:
        issues.append("Missing 'the-model-observer' cost_center attribution value")

    # Reject inconsistent PascalCase AWS tags that fragment AWS Cost Explorer reports
    for bad_key in ("Project", "Article", "Ephemeral", "ManagedBy"):
        if re.search(rf"(?m)^\s*{bad_key}\s*=", hcl):
            issues.append(f"Inconsistent PascalCase tag '{bad_key} =' (use lowercase '{bad_key.lower()}' for Cost Explorer unity)")

    if re.search(r'resource\s+"aws_ecr_repository"[^}]*force_destroy\s*=', hcl, re.S):
        issues.append("aws_ecr_repository uses force_destroy instead of force_delete")

    # Allow aws_nat_gateway only when gated by a count variable (explicit NAT trap demo)
    for m in re.finditer(r'resource\s+"aws_nat_gateway"\s+"([^"]+)"\s*\{([^}]*)\}', hcl, re.S):
        body = m.group(2)
        if "count" not in body:
            issues.append(f"Unguarded aws_nat_gateway.{m.group(1)} ($32.85/mo idle floor without count toggle)")

    for label, pat in SECRET_PATTERNS:
        if pat.search(hcl):
            issues.append(f"Potential hardcoded {label} detected in HCL")

    # Security baseline checks for article AWS stacks (skip Stage 0 bootstrap where roles are the boundary itself)
    is_bootstrap = BOOTSTRAP_DIR in stack_dir.parents
    if not is_bootstrap:
        if 'resource "aws_iam_role"' in hcl and "permissions_boundary" not in hcl:
            issues.append("aws_iam_role missing permissions_boundary wiring (required by Stage 0 AWS boundary)")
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

    return issues


def validate_stack(stack_dir: Path, *, cache_dir: Path, auto_fmt: bool = False) -> dict[str, Any]:
    """Run fmt, offline init, validate, and FinOps guardrails on one provider stack."""
    if BOOTSTRAP_DIR in stack_dir.parents:
        slug = "shared-bootstrap"
    else:
        slug = stack_dir.parents[2].name
    provider = stack_dir.name
    env = os.environ.copy()
    env["CHECKPOINT_DISABLE"] = "1"
    env["TF_IN_AUTOMATION"] = "1"
    env["TF_PLUGIN_CACHE_DIR"] = str(cache_dir)
    env["TF_PLUGIN_CACHE_MAY_BREAK_DEPENDENCY_LOCK_FILE"] = "1"

    finops_issues = run_finops_static_checks(stack_dir)

    if auto_fmt:
        subprocess.run(
            ["terraform", f"-chdir={stack_dir}", "fmt", "-recursive"],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )

    fmt_proc = subprocess.run(
        ["terraform", f"-chdir={stack_dir}", "fmt", "-check", "-write=false", "-recursive"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    fmt_status = {0: "clean", 3: "diff"}.get(fmt_proc.returncode, f"error({fmt_proc.returncode})")

    # Initialize offline only if .terraform/providers is absent
    prov_dir = stack_dir / ".terraform" / "providers"
    if not prov_dir.exists():
        init_proc = subprocess.run(
            ["terraform", f"-chdir={stack_dir}", "init", "-backend=false", "-input=false"],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
        )
        if init_proc.returncode != 0:
            return {
                "slug": slug,
                "provider": provider,
                "valid": False,
                "fmt": fmt_status,
                "finops_issues": finops_issues,
                "error": (init_proc.stderr or init_proc.stdout).strip()[:300],
            }

    val_proc = subprocess.run(
        ["terraform", f"-chdir={stack_dir}", "validate", "-json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    valid = val_proc.returncode == 0
    err_msg = ""
    if not valid:
        try:
            diag = json.loads(val_proc.stdout)
            err_msg = "; ".join(
                f"{d.get('summary', '')}: {d.get('detail', '')}"
                for d in diag.get("diagnostics", [])
                if d.get("severity") == "error"
            )[:300]
        except Exception:  # noqa: BLE001
            err_msg = (val_proc.stderr or val_proc.stdout).strip()[:300]

    return {
        "slug": slug,
        "provider": provider,
        "valid": valid and fmt_proc.returncode in (0, 3) and not finops_issues,
        "schema_valid": valid,
        "fmt": fmt_status,
        "finops_issues": finops_issues,
        "error": err_msg,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate all Terraform PoC stacks offline ($0.00).")
    parser.add_argument("--slug", default="", help="Optional single article slug filter.")
    parser.add_argument("--format", action="store_true", help="Auto-run terraform fmt before checking.")
    parser.add_argument("--workers", type=int, default=6, help="Parallel validation workers (default: 6).")
    parser.add_argument("--json-out", default="", help="Optional path to save full JSON validation report.")
    args = parser.parse_args(argv)

    pattern = f"{args.slug}/poc/infra/*/main.tf" if args.slug else "*/poc/infra/*/main.tf"
    stack_dirs = [p.parent for p in sorted(ARTICLES_DIR.glob(pattern)) if p.parent.name != "fixtures"]
    if not args.slug and BOOTSTRAP_DIR.exists():
        stack_dirs.extend(p.parent for p in sorted(BOOTSTRAP_DIR.glob("*/main.tf")))
    if not stack_dirs:
        print("No Terraform stacks found.")
        return 0

    cache_dir = build_local_plugin_cache(Path.home() / ".cache" / "tmo-tf-plugin-cache")
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        results = list(
            pool.map(lambda d: validate_stack(d, cache_dir=cache_dir, auto_fmt=args.format), stack_dirs)
        )

    passed = sum(1 for r in results if r["valid"])
    failed = [r for r in results if not r["valid"]]
    print(f"Validated {len(results)} Terraform stacks offline ($0.00): {passed} PASS, {len(failed)} FAIL")
    for r in failed:
        print(
            f"  [FAIL] {r['slug']} :: {r['provider']} | fmt={r['fmt']} | "
            f"finops={r['finops_issues']} | err={r['error']}"
        )

    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
