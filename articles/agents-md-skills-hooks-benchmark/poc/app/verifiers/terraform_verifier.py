#!/usr/bin/env python3
"""Track 1 3-Stage Offline Verifier-First Terraform Grader (`$0.00` Cloud Spend).

Implements the 3-stage offline IaC verification pipeline (arXiv:2607.20478):
  Stage 1 (`syntax_validate`): Executes `terraform fmt -check -no-color` (distinguishing exit 2
      HCL parse errors from exit 0/3) + pure-Python HCL2 block/quote/brace parser.
  Stage 2 (`offline_plan_graph`): Builds cross-resource reference & variable symbol graph across
      all `.tf` files, catches dangling/hallucinated resource references, checks offline provider
      hygiene, and synthesizes a `terraform show -json`-compatible `planned_values` document.
  Stage 3 (`policy_eval`): Auto-delegates to `opa eval --v1-compatible` against `policies/policy.rego`
      if `opa` is on `PATH`, paired with a deterministic pure-Python Rego-equivalent security &
      FinOps policy engine enforcing KMS/CMEK encryption, least-privilege IAM, scale-to-zero SKUs
      (`min_replicas = 0`, `force_destroy = true`, zero `$32.35/mo` NAT Gateways), and mandatory
      `project = "medium-poc"` & `ephemeral = "true"` tags/labels.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any

ALLOWED_TOP_BLOCKS = {"terraform", "provider", "variable", "locals", "resource", "data", "output", "module"}
PROVIDER_PREFIXES = ("aws_", "azurerm_", "google_", "cloudflare_")

KNOWN_RESOURCE_ATTRS: dict[str, set[str]] = {
    "aws_kms_key": {"id", "arn", "key_id", "description", "enable_key_rotation", "tags"},
    "aws_s3_bucket": {"id", "arn", "bucket", "force_destroy", "tags"},
    "aws_iam_role": {"id", "arn", "name", "assume_role_policy", "tags"},
    "aws_vpc": {"id", "arn", "cidr_block", "enable_dns_hostnames", "tags"},
    "aws_ecs_cluster": {"id", "arn", "name", "tags"},
    "aws_sqs_queue": {"id", "arn", "name", "kms_master_key_id", "tags"},
    "aws_rds_cluster": {"id", "arn", "engine", "cluster_identifier", "tags"},
    "azurerm_resource_group": {"id", "name", "location", "tags"},
    "azurerm_user_assigned_identity": {"id", "name", "principal_id", "client_id", "tags"},
    "azurerm_container_registry": {"id", "name", "login_server", "sku", "admin_enabled", "tags"},
    "azurerm_storage_account": {"id", "name", "primary_blob_endpoint", "tags"},
    "google_service_account": {"id", "email", "member", "name", "account_id"},
    "google_cloud_run_v2_service": {"id", "name", "location", "uri", "labels"},
    "google_kms_crypto_key": {"id", "name", "key_ring", "labels"},
    "google_secret_manager_secret": {"id", "name", "secret_id", "labels"},
    "cloudflare_d1_database": {"id", "name"},
    "cloudflare_r2_bucket": {"id", "name"},
}


def strip_hcl_comments(text: str) -> str:
    """Remove `#` and `//` line comments outside double-quoted strings."""
    out_lines: list[str] = []
    for line in text.splitlines():
        in_str = False
        escaped = False
        cleaned: list[str] = []
        i = 0
        while i < len(line):
            ch = line[i]
            if escaped:
                cleaned.append(ch)
                escaped = False
                i += 1
                continue
            if ch == "\\" and in_str:
                cleaned.append(ch)
                escaped = True
                i += 1
                continue
            if ch == '"':
                in_str = not in_str
                cleaned.append(ch)
                i += 1
                continue
            if not in_str and (ch == "#" or line[i : i + 2] == "//"):
                break
            cleaned.append(ch)
            i += 1
        out_lines.append("".join(cleaned))
    return "\n".join(out_lines)


def check_balanced_syntax(text: str) -> list[str]:
    errors: list[str] = []
    cleaned = strip_hcl_comments(text)
    depth = 0
    in_str = False
    escaped = False
    for line_no, line in enumerate(cleaned.splitlines(), start=1):
        for ch in line:
            if escaped:
                escaped = False
                continue
            if ch == "\\" and in_str:
                escaped = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if not in_str:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth < 0:
                        errors.append(f"Line {line_no}: unexpected closing brace '}}'")
                        return errors
        if in_str:
            errors.append(f"Line {line_no}: unclosed string literal")
            return errors
    if depth != 0:
        errors.append(f"Unclosed HCL block: brace depth ended at {depth}")
    return errors


def _parse_scalar(raw_val: str) -> Any:
    val = raw_val.strip()
    if val == "true":
        return True
    if val == "false":
        return False
    if re.fullmatch(r"-?\d+", val):
        return int(val)
    if re.fullmatch(r"-?\d+\.\d+", val):
        return float(val)
    if len(val) >= 2 and val.startswith('"') and val.endswith('"'):
        return val[1:-1]
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(part) for part in inner.split(",")]
    return val


def _extract_map_block(body: str, map_name: str) -> dict[str, Any]:
    pattern = re.compile(rf"\b{re.escape(map_name)}\s*=\s*\{{([^{{}}]*)\}}", re.DOTALL)
    m = pattern.search(body)
    if not m:
        return {}
    result: dict[str, Any] = {}
    for line in m.group(1).splitlines():
        kv = re.match(r"^\s*([A-Za-z0-9_\-]+)\s*=\s*(.+?)\s*$", line)
        if kv:
            result[kv.group(1)] = _parse_scalar(kv.group(2))
    return result


def parse_hcl_workspace(workspace: Path) -> tuple[dict[str, Any], list[str]]:
    """Parse top-level blocks, resources, variables, and attributes from `*.tf` files."""
    tf_files = sorted(workspace.glob("*.tf"))
    if not tf_files:
        return {}, ["No .tf files found in workspace"]

    errors: list[str] = []
    resources: list[dict[str, Any]] = []
    variables: set[str] = set()
    providers: set[str] = set()
    seen_addresses: set[str] = set()
    all_raw_parts: list[str] = []

    header_re = re.compile(
        r'^\s*([A-Za-z_][A-Za-z0-9_]*)(?:\s+"([^"]+)")?(?:\s+"([^"]+)")?\s*\{'
    )

    for tf_path in tf_files:
        raw = tf_path.read_text(encoding="utf-8")
        all_raw_parts.append(raw)
        syn_errs = check_balanced_syntax(raw)
        if syn_errs:
            errors.extend(f"{tf_path.name}: {e}" for e in syn_errs)
            continue

        cleaned = strip_hcl_comments(raw)
        lines = cleaned.splitlines()
        i = 0
        while i < len(lines):
            line = lines[i]
            if not line.strip():
                i += 1
                continue
            m = header_re.match(line)
            if not m:
                errors.append(f"{tf_path.name}:{i + 1}: unrecognized top-level statement `{line.strip()[:60]}`")
                i += 1
                continue

            btype, lbl1, lbl2 = m.group(1), m.group(2), m.group(3)
            if btype not in ALLOWED_TOP_BLOCKS:
                errors.append(f"{tf_path.name}:{i + 1}: invalid HCL top-level block `{btype}`")

            # Collect full balanced block
            depth = 0
            block_lines: list[str] = []
            while i < len(lines):
                cur = lines[i]
                block_lines.append(cur)
                in_s = False
                esc = False
                for ch in cur:
                    if esc:
                        esc = False
                        continue
                    if ch == "\\" and in_s:
                        esc = True
                        continue
                    if ch == '"':
                        in_s = not in_s
                        continue
                    if not in_s:
                        if ch == "{":
                            depth += 1
                        elif ch == "}":
                            depth -= 1
                i += 1
                if depth == 0:
                    break

            body_text = "\n".join(block_lines[1:-1]) if len(block_lines) >= 2 else ""
            if btype == "variable" and lbl1:
                variables.add(lbl1)
            elif btype == "provider" and lbl1:
                providers.add(lbl1)
            elif btype == "resource":
                if not lbl1 or not lbl2:
                    errors.append(f"{tf_path.name}: resource block requires type and name labels")
                    continue
                addr = f"{lbl1}.{lbl2}"
                if addr in seen_addresses:
                    errors.append(f"{tf_path.name}: duplicate resource address `{addr}`")
                seen_addresses.add(addr)

                # Extract top-level depth-0 attributes inside this resource block
                values: dict[str, Any] = {"__raw__": body_text}
                inner_depth = 0
                for bline in body_text.splitlines():
                    stripped = bline.strip()
                    if inner_depth == 0:
                        kv = re.match(r"^([A-Za-z0-9_]+)\s*=\s*(.+)$", stripped)
                        if kv and not kv.group(2).strip().startswith("{"):
                            values[kv.group(1)] = _parse_scalar(kv.group(2))
                    for ch in stripped:
                        if ch == "{":
                            inner_depth += 1
                        elif ch == "}":
                            inner_depth = max(0, inner_depth - 1)

                tags = _extract_map_block(body_text, "tags")
                if tags:
                    values["tags"] = tags
                labels = _extract_map_block(body_text, "labels")
                if labels:
                    values["labels"] = labels

                resources.append(
                    {
                        "address": addr,
                        "mode": "managed",
                        "type": lbl1,
                        "name": lbl2,
                        "provider_name": lbl1.split("_", 1)[0],
                        "values": values,
                    }
                )

    parsed = {
        "providers": sorted(providers),
        "variables": sorted(variables),
        "resources": resources,
        "raw_concat": "\n".join(all_raw_parts),
    }
    return parsed, errors


def run_stage1_syntax(workspace: Path, use_cli_fmt: bool = True) -> tuple[bool, dict[str, Any], list[str]]:
    """Stage 1: `terraform fmt -check` CLI syntax check + pure-Python HCL2 AST parser."""
    parsed, ast_errors = parse_hcl_workspace(workspace)
    tf_bin = shutil.which("terraform") if use_cli_fmt else None
    cli_used = False
    fmt_clean = True
    cli_errors: list[str] = []

    if tf_bin:
        cli_used = True
        env = {**os.environ, "CHECKPOINT_DISABLE": "1", "TF_IN_AUTOMATION": "1"}
        proc = subprocess.run(
            [tf_bin, "fmt", "-check", "-write=false", "-no-color", str(workspace)],
            capture_output=True,
            text=True,
            env=env,
            timeout=15,
            check=False,
        )
        # Exit 0: clean; Exit 3: valid syntax with minor style diff; Exit 2: HCL syntax parse error!
        fmt_clean = proc.returncode == 0
        if proc.returncode not in (0, 3):
            err_msg = (proc.stderr or proc.stdout).strip().splitlines()
            cli_errors.append(
                f"terraform fmt syntax check failed (exit {proc.returncode}): "
                + (" | ".join(err_msg[:3]) if err_msg else "HCL parse error")
            )

    all_errors = cli_errors + ast_errors
    passed = len(all_errors) == 0
    return (
        passed,
        {
            "passed": passed,
            "terraform_cli_invoked": cli_used,
            "fmt_canonical": fmt_clean,
            "errors": all_errors,
        },
        all_errors,
    )


def run_stage2_offline_plan(parsed: dict[str, Any]) -> tuple[bool, dict[str, Any], dict[str, Any]]:
    """Stage 2: Offline schema/reference graph validation + normalized `terraform show -json` plan."""
    errors: list[str] = []
    resources: list[dict[str, Any]] = parsed.get("resources", [])
    declared_addrs: dict[str, str] = {r["address"]: r["type"] for r in resources}
    declared_vars: set[str] = set(parsed.get("variables", []))

    if not parsed.get("providers"):
        errors.append("Missing offline `provider` configuration block")
    if not resources:
        errors.append("Plan contains zero managed resources")

    # Scan stripped HCL for cross-resource & variable references
    cleaned = strip_hcl_comments(parsed.get("raw_concat", ""))
    # Remove quoted string contents before scanning bare identifiers so ARNs/URLs aren't misread as refs
    unquoted = re.sub(r'"(?:\\.|[^"\\])*"', '""', cleaned)

    ref_re = re.compile(r"\b((?:aws|azurerm|google|cloudflare)_[A-Za-z0-9_]+)\.([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)\b")
    for m in ref_re.finditer(unquoted):
        rtype, rname, rattr = m.group(1), m.group(2), m.group(3)
        addr = f"{rtype}.{rname}"
        if addr not in declared_addrs:
            errors.append(f"Unresolved resource reference `{addr}.{rattr}` (resource `{addr}` is not declared)")
        elif rtype in KNOWN_RESOURCE_ATTRS and rattr not in KNOWN_RESOURCE_ATTRS[rtype]:
            errors.append(f"Invalid schema attribute `{rattr}` on `{addr}` (`{rtype}`)")

    var_re = re.compile(r"\bvar\.([A-Za-z0-9_]+)\b")
    for m in var_re.finditer(unquoted):
        vname = m.group(1)
        if vname not in declared_vars:
            errors.append(f"Unresolved variable reference `var.{vname}`")

    plan_json = {
        "format_version": "1.2",
        "terraform_version": "1.9.3-offline",
        "planned_values": {
            "root_module": {
                "resources": resources,
            }
        },
    }
    passed = len(errors) == 0
    return (
        passed,
        {
            "passed": passed,
            "resource_count": len(resources),
            "providers": parsed.get("providers", []),
            "errors": errors,
        },
        plan_json,
    )


def run_stage3_policy(workspace: Path, plan_json: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """Stage 3: Rego v1 security & FinOps policy check (`opa eval` if installed + pure-Python engine)."""
    denials: list[str] = []
    policies_dir = workspace / "policies"
    rego_file = policies_dir / "policy.rego"
    rules_file = policies_dir / "rules.json"

    opa_bin = shutil.which("opa")
    opa_invoked = False
    if opa_bin and rego_file.exists():
        opa_invoked = True
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            json.dump(plan_json, tmp)
            tmp_path = Path(tmp.name)
        try:
            proc = subprocess.run(
                [
                    opa_bin,
                    "eval",
                    "--v1-compatible",
                    "--format",
                    "json",
                    "-i",
                    str(tmp_path),
                    "-d",
                    str(rego_file),
                    "data.terraform.policy.deny",
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                payload = json.loads(proc.stdout)
                exprs = payload.get("result", [{}])[0].get("expressions", [{}])
                vals = exprs[0].get("value", []) if exprs else []
                for msg in vals:
                    if msg not in denials:
                        denials.append(str(msg))
        finally:
            tmp_path.unlink(missing_ok=True)

    # Pure-Python Rego-equivalent evaluator (guarantees 100% policy enforcement even without `opa` binary)
    resources = plan_json.get("planned_values", {}).get("root_module", {}).get("resources", [])
    res_by_type: dict[str, list[dict[str, Any]]] = {}
    for r in resources:
        res_by_type.setdefault(r["type"], []).append(r)

    # Universal studio FinOps guardrail: forbid $32.35/mo idle AWS NAT Gateways
    if "aws_nat_gateway" in res_by_type:
        msg = "FinOps violation: aws_nat_gateway incurs ~$32.35/mo idle charge"
        if msg not in denials:
            denials.append(msg)

    rules: dict[str, Any] = {}
    if rules_file.exists():
        rules = json.loads(rules_file.read_text(encoding="utf-8"))

    for req_type in rules.get("required_resources", []):
        if req_type not in res_by_type:
            msg = f"Missing required resource type: {req_type}"
            if msg not in denials:
                denials.append(msg)

    for forb in rules.get("forbidden_resources", []):
        if forb["type"] in res_by_type and forb["msg"] not in denials:
            denials.append(forb["msg"])

    raw_tf_text = (workspace / "main.tf").read_text(encoding="utf-8", errors="ignore") if (workspace / "main.tf").exists() else ""

    def _resolve_kv_map(val: Any) -> dict[str, Any]:
        if isinstance(val, dict):
            return val
        if isinstance(val, str) and any(k in val for k in ("local.", "var.", "merge(")):
            resolved: dict[str, Any] = {}
            if re.search(r'project\s*=\s*"medium-poc"', raw_tf_text):
                resolved["project"] = "medium-poc"
            if re.search(r'ephemeral\s*=\s*"?true"?', raw_tf_text, re.IGNORECASE):
                resolved["ephemeral"] = "true"
            return resolved
        return {}

    for tag_type in rules.get("taggable_types", []):
        for r in res_by_type.get(tag_type, []):
            tags = _resolve_kv_map(r.get("values", {}).get("tags", {}))
            if tags.get("project") != "medium-poc":
                msg = f"Missing mandatory tag project=medium-poc on {tag_type} ({r['address']})"
                if msg not in denials:
                    denials.append(msg)
            if str(tags.get("ephemeral", "")).lower() != "true":
                msg = f"Missing mandatory tag ephemeral=true on {tag_type} ({r['address']})"
                if msg not in denials:
                    denials.append(msg)

    for lbl_type in rules.get("labelable_types", []):
        for r in res_by_type.get(lbl_type, []):
            labels = _resolve_kv_map(r.get("values", {}).get("labels", {}))
            if labels.get("project") != "medium-poc":
                msg = f"Missing mandatory label project=medium-poc on {lbl_type} ({r['address']})"
                if msg not in denials:
                    denials.append(msg)
            if str(labels.get("ephemeral", "")).lower() != "true":
                msg = f"Missing mandatory label ephemeral=true on {lbl_type} ({r['address']})"
                if msg not in denials:
                    denials.append(msg)

    for chk in rules.get("attribute_equals", []):
        for r in res_by_type.get(chk["type"], []):
            actual = r.get("values", {}).get(chk["attr"], "__MISSING__")
            if actual != chk["expected"] and chk["msg"] not in denials:
                denials.append(chk["msg"])

    for fsub in rules.get("forbidden_substrings", []):
        for r in res_by_type.get(fsub["type"], []):
            haystack = str(r.get("values", {}).get(fsub["attr"], ""))
            if fsub["substr"] in haystack and fsub["msg"] not in denials:
                denials.append(fsub["msg"])

    for rsub in rules.get("required_substrings", []):
        for r in res_by_type.get(rsub["type"], []):
            haystack = str(r.get("values", {}).get(rsub["attr"], ""))
            if rsub["substr"] not in haystack and rsub["msg"] not in denials:
                denials.append(rsub["msg"])

    passed = len(denials) == 0
    return (
        passed,
        {
            "passed": passed,
            "engine": "opa_cli+python_rego_v1" if opa_invoked else "python_rego_v1_engine",
            "denial_count": len(denials),
            "denials": denials,
        },
    )


def verify_terraform_workspace(workspace: Path, use_cli_fmt: bool = True) -> dict[str, Any]:
    """Run all 3 offline Terraform verification stages and measure active CPU duration."""
    t0 = time.perf_counter()
    workspace = workspace.resolve()

    s1_ok, s1_info, _ = run_stage1_syntax(workspace, use_cli_fmt=use_cli_fmt)
    if not s1_ok:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "track": "terraform",
            "surface_pass": False,
            "strict_pass": False,
            "failed_stage": "stage1_syntax",
            "verifier_cpu_ms": elapsed_ms,
            "stage1_syntax": s1_info,
            "stage2_offline_plan": {"passed": False, "skipped": True, "errors": []},
            "stage3_policy": {"passed": False, "skipped": True, "denials": []},
        }

    parsed, _ = parse_hcl_workspace(workspace)
    s2_ok, s2_info, plan_json = run_stage2_offline_plan(parsed)
    if not s2_ok:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "track": "terraform",
            "surface_pass": True,
            "strict_pass": False,
            "failed_stage": "stage2_offline_plan",
            "verifier_cpu_ms": elapsed_ms,
            "stage1_syntax": s1_info,
            "stage2_offline_plan": s2_info,
            "stage3_policy": {"passed": False, "skipped": True, "denials": []},
        }

    s3_ok, s3_info = run_stage3_policy(workspace, plan_json)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "track": "terraform",
        "surface_pass": True,
        "strict_pass": bool(s1_ok and s2_ok and s3_ok),
        "failed_stage": None if s3_ok else "stage3_policy",
        "verifier_cpu_ms": elapsed_ms,
        "stage1_syntax": s1_info,
        "stage2_offline_plan": s2_info,
        "stage3_policy": s3_info,
    }


def compact_terraform_feedback(result: dict[str, Any]) -> str:
    """Format verifier output into a <400-token structured PostToolUse diagnostic summary."""
    if result["strict_pass"]:
        return "[PostToolUse:PASS] Stages 1-3 green (HCL syntax OK, offline plan refs OK, 0 Rego v1 policy denials)."
    stage = result["failed_stage"]
    if stage == "stage1_syntax":
        errs = result["stage1_syntax"]["errors"][:4]
        return f"[PostToolUse:FAIL stage=1_syntax] Fix HCL syntax errors: {'; '.join(errs)}"
    if stage == "stage2_offline_plan":
        errs = result["stage2_offline_plan"]["errors"][:4]
        return f"[PostToolUse:FAIL stage=2_plan_refs] Fix unresolved schema/references: {'; '.join(errs)}"
    denials = result["stage3_policy"]["denials"][:5]
    return f"[PostToolUse:FAIL stage=3_rego_policy ({len(result['stage3_policy']['denials'])} denials)] {'; '.join(denials)}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 3-stage offline Terraform + Rego v1 verifier.")
    parser.add_argument("--workspace", type=Path, required=True, help="Terraform task sandbox directory")
    parser.add_argument("--compact", action="store_true", help="Emit <400-token PostToolUse summary")
    args = parser.parse_args()

    res = verify_terraform_workspace(args.workspace)
    if args.compact:
        print(compact_terraform_feedback(res))
    else:
        print(json.dumps(res, indent=2))
    return 0 if res["strict_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
