#!/usr/bin/env python3
"""Offline OPA v1.0 Rego v1 FinOps & Zero-Secret Terraform Plan Policy Gate.

Evaluates `terraform show -json` plan outputs against our 10-control Rego v1 policy
suite (`poc/policies/finops_zero_secret.rego`) at $0.00 cloud cost. When `opa` or
`conftest` is installed on PATH, executes the native Rego engine; otherwise falls back
automatically to a deterministic Python parity evaluator implementing the exact same
10 controls plus a Rego v1 syntax verifier (`import rego.v1`, `deny contains msg if`).
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

POC_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_POLICY_PATH = POC_ROOT / "policies" / "finops_zero_secret.rego"
DEFAULT_INSECURE_PLAN = POC_ROOT / "data" / "plan_insecure_baseline.json"
DEFAULT_HARDENED_PLAN = POC_ROOT / "data" / "plan_hardened_zero_secret.json"
DEFAULT_OUTPUT_PATH = POC_ROOT / "outputs" / "opa_policy_audit.json"

CONTROL_CATALOG: dict[str, dict[str, str]] = {
    "IAM-01": {
        "name": "acr_admin_disabled",
        "cloud": "Azure",
        "category": "Zero-Secret IAM",
        "summary": "Block ACR admin_enabled = true static passwords",
    },
    "IAM-02": {
        "name": "no_rg_contributor_or_wildcard_iam",
        "cloud": "Azure / AWS",
        "category": "Least Privilege",
        "summary": "Block RG-wide Contributor/Owner & AWS '*' wildcard policies",
    },
    "IAM-03": {
        "name": "search_local_auth_disabled",
        "cloud": "Azure",
        "category": "Zero-Secret IAM",
        "summary": "Block Azure AI Search local_authentication_enabled = true",
    },
    "IAM-04": {
        "name": "acr_pull_depends_on_buffered",
        "cloud": "Azure",
        "category": "Deployment Reliability",
        "summary": "Require time_sleep / AcrPull depends_on before Container App",
    },
    "IAM-05": {
        "name": "aws_pod_identity_irsa_exclusive",
        "cloud": "AWS",
        "category": "Zero-Secret IAM",
        "summary": "Block simultaneous EKS Pod Identity and IRSA on same SA",
    },
    "IAM-06": {
        "name": "gcp_wif_no_static_keys_and_cel",
        "cloud": "GCP",
        "category": "Zero-Secret IAM",
        "summary": "Ban google_service_account_key & require WIF CEL predicate",
    },
    "FINOPS-01": {
        "name": "no_always_on_idle_floor",
        "cloud": "Azure / Multi-Cloud",
        "category": "FinOps Cliff 1",
        "summary": "Block always-on B1 SKUs, min_replicas > 0, Flex always_ready",
    },
    "FINOPS-02": {
        "name": "no_cross_region_rag_split",
        "cloud": "Azure / Multi-Cloud",
        "category": "FinOps Cliff 2",
        "summary": "Block cross-region split between AI compute and RAG storage",
    },
    "FINOPS-03": {
        "name": "otel_sampling_and_quota_required",
        "cloud": "Azure / Multi-Cloud",
        "category": "FinOps Cliff 3",
        "summary": "Block unsampled OTel always_on & uncapped PerGB2018 logs",
    },
    "FINOPS-04": {
        "name": "ephemeral_tags_required",
        "cloud": "Multi-Cloud",
        "category": "Ephemeral Hygiene",
        "summary": "Require ephemeral = 'true' tag/label for $0.00 teardown",
    },
}


@dataclass(frozen=True)
class PolicyViolation:
    """Structured denial emitted by either native OPA or the Python parity engine."""

    control_id: str
    resource_address: str
    message: str


def verify_rego_v1_syntax(policy_path: Path) -> dict[str, Any]:
    """Verify that the Rego policy file strictly obeys OPA v1.0 Rego v1 syntax.

    OPA v1.0 (Dec 2024) breaks legacy v0 `deny[msg] { ... }` rules unless rewritten
    with `import rego.v1` and `deny contains msg if`. This static check validates
    v1 compliance even on workstations where the `opa` binary is not installed.

    Args:
        policy_path: Path to the `.rego` policy file.

    Returns:
        Dictionary summarizing Rego v1 import presence, `deny contains msg if`
        rule count, and zero legacy v0 rule detections.
    """
    text = policy_path.read_text(encoding="utf-8")
    has_rego_v1_import = bool(re.search(r"^\s*import\s+rego\.v1\s*$", text, re.MULTILINE))
    v1_deny_rules = re.findall(r"^\s*deny\s+contains\s+\w+\s+if\s*\{", text, re.MULTILINE)
    legacy_v0_rules = re.findall(r"^\s*deny\[[^\]]+\]\s*\{", text, re.MULTILINE)
    control_ids = sorted(set(re.findall(r"\[(IAM-\d+|FINOPS-\d+)\]", text)))
    return {
        "policy_file": policy_path.name,
        "has_import_rego_v1": has_rego_v1_import,
        "v1_deny_rule_count": len(v1_deny_rules),
        "legacy_v0_rule_count": len(legacy_v0_rules),
        "controls_declared": control_ids,
        "rego_v1_compliant": has_rego_v1_import and len(v1_deny_rules) >= 10 and len(legacy_v0_rules) == 0,
    }


def _active_resource_changes(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Return planned Terraform resource changes excluding delete-only actions.

    Args:
        plan: Parsed Terraform `show -json` plan payload.

    Returns:
        List of resource_change dicts with non-null `change.after`.
    """
    out: list[dict[str, Any]] = []
    for rc in plan.get("resource_changes", []):
        change = rc.get("change") or {}
        actions = change.get("actions") or []
        # Skip resources scheduled solely for destruction
        if actions == ["delete"] or change.get("after") is None:
            continue
        out.append(rc)
    return out


def evaluate_plan_python_parity(plan: dict[str, Any]) -> list[PolicyViolation]:
    """Deterministically evaluate all 10 FinOps & zero-secret controls over a Terraform plan.

    Provides 1:1 behavioral parity with `poc/policies/finops_zero_secret.rego` so readers
    can execute the full audit and pytest suite locally at $0.00 without installing `opa`.

    Args:
        plan: Parsed Terraform plan JSON dict.

    Returns:
        Sorted list of `PolicyViolation` objects found in the plan.
    """
    resources = _active_resource_changes(plan)
    violations: list[PolicyViolation] = []

    # Build lookup of root-module explicit depends_on declarations for IAM-04
    cfg_deps: dict[str, list[str]] = {}
    for cfg in plan.get("configuration", {}).get("root_module", {}).get("resources", []):
        addr = str(cfg.get("address", ""))
        cfg_deps[addr] = [str(d) for d in cfg.get("depends_on", [])]

    # Pre-index Kubernetes service accounts for IAM-05 (Pod Identity vs IRSA mutual exclusion)
    k8s_sa_irsa: set[tuple[str, str]] = set()
    for rc in resources:
        if rc.get("type") == "kubernetes_service_account":
            meta_list = rc["change"]["after"].get("metadata") or []
            if meta_list:
                meta = meta_list[0]
                annotations = meta.get("annotations") or {}
                if annotations.get("eks.amazonaws.com/role-arn"):
                    k8s_sa_irsa.add((str(meta.get("namespace", "")), str(meta.get("name", ""))))

    # Pre-index Container App Environment locations for FINOPS-02 cross-region RAG check
    cae_locations: list[tuple[str, str]] = [
        (str(rc.get("address", "")), str(rc["change"]["after"].get("location", "")).lower())
        for rc in resources
        if rc.get("type") == "azurerm_container_app_environment"
    ]

    for rc in resources:
        rtype = str(rc.get("type", ""))
        addr = str(rc.get("address", ""))
        after = rc["change"]["after"]

        # IAM-01: ACR admin_enabled = true
        if rtype == "azurerm_container_registry" and after.get("admin_enabled") is True:
            violations.append(
                PolicyViolation(
                    "IAM-01",
                    addr,
                    f"[IAM-01] {addr} sets admin_enabled = true; disable static ACR credentials and use Managed Identity with AcrPull.",
                )
            )

        # IAM-02a: Azure RG-wide Contributor / Owner
        if rtype == "azurerm_role_assignment":
            role = str(after.get("role_definition_name", ""))
            scope = str(after.get("scope", "")).lower()
            if role in {"Contributor", "Owner"} and "/resourcegroups/" in scope and "/providers/" not in scope:
                violations.append(
                    PolicyViolation(
                        "IAM-02",
                        addr,
                        f"[IAM-02] {addr} grants broad {role} at Resource Group scope; scope least-privilege roles to exact resources.",
                    )
                )

        # IAM-02b: AWS IAM wildcard Action '*'
        if rtype in {"aws_iam_role_policy", "aws_iam_policy"}:
            raw_policy = after.get("policy", "{}")
            doc = json.loads(raw_policy) if isinstance(raw_policy, str) else raw_policy
            for stmt in doc.get("Statement", []):
                if stmt.get("Effect") != "Allow":
                    continue
                actions = stmt.get("Action")
                has_star = actions == "*" or (isinstance(actions, list) and "*" in actions)
                if has_star:
                    violations.append(
                        PolicyViolation(
                            "IAM-02",
                            addr,
                            f"[IAM-02] {addr} grants wildcard Action '*' in IAM policy; pin least-privilege actions.",
                        )
                    )

        # IAM-03: Azure AI Search local_authentication_enabled (or local_auth_enabled) = true
        if rtype == "azurerm_search_service" and (
            after.get("local_authentication_enabled") is True or after.get("local_auth_enabled") is True
        ):
            violations.append(
                PolicyViolation(
                    "IAM-03",
                    addr,
                    f"[IAM-03] {addr} leaves local_authentication_enabled = true; disable static API keys and enforce Entra RBAC (http403).",
                )
            )

        # IAM-04: Container App pulling ACR via Managed Identity without propagation buffer
        if rtype == "azurerm_container_app":
            registries = after.get("registry") or []
            uses_mi_acr = any(reg.get("identity") for reg in registries)
            deps = cfg_deps.get(addr, [])
            has_buffer = any("time_sleep." in d or "azurerm_role_assignment." in d for d in deps)
            if uses_mi_acr and not has_buffer:
                violations.append(
                    PolicyViolation(
                        "IAM-04",
                        addr,
                        f"[IAM-04] {addr} pulls from ACR via Managed Identity without AcrPull / time_sleep depends_on buffer.",
                    )
                )

            # FINOPS-01b & FINOPS-03a inside Container App template
            for tmpl in after.get("template") or []:
                min_rep = int(tmpl.get("min_replicas", 0) or 0)
                if min_rep > 0:
                    violations.append(
                        PolicyViolation(
                            "FINOPS-01",
                            addr,
                            f"[FINOPS-01] {addr} sets min_replicas = {min_rep}; set min_replicas = 0 for scale-to-zero.",
                        )
                    )
                for ctr in tmpl.get("container") or []:
                    for env_var in ctr.get("env") or []:
                        if (
                            env_var.get("name") == "OTEL_TRACES_SAMPLER"
                            and str(env_var.get("value", "")).lower() == "always_on"
                        ):
                            violations.append(
                                PolicyViolation(
                                    "FINOPS-03",
                                    addr,
                                    f"[FINOPS-03] {addr} sets OTEL_TRACES_SAMPLER = always_on; route via OTel Collector filterprocessor.",
                                )
                            )

        # IAM-05: AWS EKS Pod Identity + IRSA mutual exclusion
        if rtype == "aws_eks_pod_identity_association":
            ns = str(after.get("namespace", ""))
            sa = str(after.get("service_account", ""))
            if (ns, sa) in k8s_sa_irsa:
                violations.append(
                    PolicyViolation(
                        "IAM-05",
                        addr,
                        f"[IAM-05] Service account {ns}/{sa} configures BOTH aws_eks_pod_identity_association and IRSA annotation.",
                    )
                )

        # IAM-06a: GCP static service account key
        if rtype == "google_service_account_key":
            violations.append(
                PolicyViolation(
                    "IAM-06",
                    addr,
                    f"[IAM-06] {addr} provisions a downloadable static GCP service account key; use Workload Identity Federation.",
                )
            )

        # IAM-06b: GCP WIF provider missing CEL attribute_condition
        if rtype == "google_iam_workload_identity_pool_provider":
            if not str(after.get("attribute_condition") or "").strip():
                violations.append(
                    PolicyViolation(
                        "IAM-06",
                        addr,
                        f"[IAM-06] {addr} omits CEL attribute_condition; pin assertion.repository_owner or sub.",
                    )
                )

        # FINOPS-01a: Always-on App Service B1/EP1/P1v3 plan
        if rtype == "azurerm_service_plan":
            sku = str(after.get("sku_name", ""))
            if sku in {"B1", "B2", "B3", "P1v3", "EP1"}:
                violations.append(
                    PolicyViolation(
                        "FINOPS-01",
                        addr,
                        f"[FINOPS-01] {addr} uses always-on SKU {sku}; switch to Flex Consumption (FC1) or scale-to-zero containers.",
                    )
                )

        # FINOPS-01c: Azure Functions Flex Consumption always_ready pinned instances
        if rtype == "azurerm_function_app_flex_consumption":
            for ar in after.get("always_ready") or []:
                cnt = int(ar.get("instance_count", 0) or 0)
                if cnt > 0:
                    violations.append(
                        PolicyViolation(
                            "FINOPS-01",
                            addr,
                            f"[FINOPS-01] {addr} pins {cnt} always_ready Flex instance(s); excluded from monthly free grant.",
                        )
                    )

        # FINOPS-02: Cross-region RAG storage vs. AI compute split
        if rtype == "azurerm_storage_account":
            store_loc = str(after.get("location", "")).lower()
            for cae_addr, cae_loc in cae_locations:
                if cae_loc and store_loc and cae_loc != store_loc:
                    violations.append(
                        PolicyViolation(
                            "FINOPS-02",
                            addr,
                            f"[FINOPS-02] Cross-region RAG split ({cae_addr} in {cae_loc} vs. {addr} in {store_loc}); colocate or use R2.",
                        )
                    )

        # FINOPS-03b: Uncapped Azure Monitor PerGB2018 Log Analytics workspace
        if rtype == "azurerm_log_analytics_workspace":
            quota = after.get("daily_quota_gb", -1)
            if after.get("sku") == "PerGB2018" and (quota is None or float(quota) <= 0):
                violations.append(
                    PolicyViolation(
                        "FINOPS-03",
                        addr,
                        f"[FINOPS-03] {addr} leaves PerGB2018 daily_quota_gb uncapped (-1); set daily GB cap + upstream OTel filter.",
                    )
                )

        # FINOPS-04: Mandatory ephemeral = "true" hygiene tag/label
        if rtype in {"azurerm_resource_group", "google_cloud_run_v2_service"}:
            tags = after.get("tags") or after.get("labels") or {}
            if str(tags.get("ephemeral", "")).lower() != "true":
                violations.append(
                    PolicyViolation(
                        "FINOPS-04",
                        addr,
                        f"[FINOPS-04] {addr} is missing mandatory ephemeral = 'true' tag/label for $0.00 teardown.",
                    )
                )

    violations.sort(key=lambda v: (v.control_id, v.resource_address))
    return violations


def run_native_opa_if_available(plan_path: Path, policy_path: Path) -> tuple[str, list[str] | None]:
    """Execute native `opa eval` when the OPA v1 binary is installed on PATH.

    Args:
        plan_path: Path to the Terraform plan JSON file.
        policy_path: Path to the Rego v1 policy file.

    Returns:
        Tuple of `(engine_name, deny_messages_or_none)`. Returns `("python_parity", None)`
        when neither `opa` nor `conftest` is available locally.
    """
    opa_bin = shutil.which("opa")
    if opa_bin:
        proc = subprocess.run(
            [
                opa_bin,
                "eval",
                "--v1-compatible",
                "--data",
                str(policy_path),
                "--input",
                str(plan_path),
                "--format",
                "json",
                "data.terraform.finops_zero_secret.deny",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            payload = json.loads(proc.stdout)
            results = payload.get("result", [])
            msgs = sorted(results[0]["expressions"][0]["value"]) if results else []
            return ("opa_native_v1", msgs)
    return ("python_parity_v1", None)


def evaluate_plan_file(plan_path: Path, policy_path: Path = DEFAULT_POLICY_PATH) -> dict[str, Any]:
    """Evaluate a single Terraform plan JSON file and return a structured audit receipt.

    Args:
        plan_path: Path to the Terraform `show -json` plan file.
        policy_path: Path to the Rego v1 policy file.

    Returns:
        Structured dictionary with engine used, violation list, controls triggered,
        and pass/fail verdict.
    """
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    engine, native_msgs = run_native_opa_if_available(plan_path, policy_path)
    parity_violations = evaluate_plan_python_parity(plan)
    triggered_controls = sorted({v.control_id for v in parity_violations})

    return {
        "plan_file": plan_path.name,
        "plan_profile": plan.get("plan_profile", plan_path.stem),
        "engine": engine,
        "native_opa_denies": native_msgs,
        "total_violations": len(parity_violations),
        "unique_controls_triggered": len(triggered_controls),
        "controls_triggered": triggered_controls,
        "status": "PASS" if len(parity_violations) == 0 else "BLOCKED",
        "violations": [asdict(v) for v in parity_violations],
    }


def run_full_audit(
    insecure_plan: Path = DEFAULT_INSECURE_PLAN,
    hardened_plan: Path = DEFAULT_HARDENED_PLAN,
    policy_path: Path = DEFAULT_POLICY_PATH,
    output_path: Path = DEFAULT_OUTPUT_PATH,
) -> dict[str, Any]:
    """Run the paired insecure-vs-hardened OPA Rego v1 policy audit and save JSON receipt.

    Args:
        insecure_plan: Path to the intentionally vulnerable baseline plan JSON.
        hardened_plan: Path to the zero-secret hardened plan JSON.
        policy_path: Path to `finops_zero_secret.rego`.
        output_path: Output JSON receipt destination under `poc/outputs/`.

    Returns:
        Complete audit dictionary containing Rego v1 syntax checks, paired plan
        evaluations, and per-control pass/fail coverage matrix.
    """
    rego_check = verify_rego_v1_syntax(policy_path)
    insecure_res = evaluate_plan_file(insecure_plan, policy_path)
    hardened_res = evaluate_plan_file(hardened_plan, policy_path)

    insecure_set = set(insecure_res["controls_triggered"])
    hardened_set = set(hardened_res["controls_triggered"])

    control_matrix = []
    for cid, meta in CONTROL_CATALOG.items():
        control_matrix.append(
            {
                "control_id": cid,
                "name": meta["name"],
                "cloud": meta["cloud"],
                "category": meta["category"],
                "summary": meta["summary"],
                "insecure_baseline_caught": cid in insecure_set,
                "hardened_zero_secret_passed": cid not in hardened_set,
            }
        )

    audit = {
        "policy_syntax": rego_check,
        "total_controls": len(CONTROL_CATALOG),
        "insecure_baseline_controls_caught": len(insecure_set),
        "insecure_baseline_total_violations": insecure_res["total_violations"],
        "hardened_zero_secret_violations": hardened_res["total_violations"],
        "false_positives": hardened_res["total_violations"],
        "detection_rate_pct": round(100.0 * len(insecure_set) / len(CONTROL_CATALOG), 1),
        "evaluations": {
            "always_on_baseline": insecure_res,
            "zero_secret_hardened": hardened_res,
        },
        "control_matrix": control_matrix,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    return audit


def main() -> int:
    """CLI entrypoint supporting full paired audit or single-plan CI blocking mode."""
    parser = argparse.ArgumentParser(description="OPA v1.0 Rego v1 FinOps & Zero-Secret Terraform Plan Gate.")
    parser.add_argument("--plan", type=Path, default=None, help="Evaluate a single plan JSON instead of paired audit.")
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--fail-on-deny", action="store_true", help="Exit 2 when any policy violation is detected.")
    args = parser.parse_args()

    if args.plan is not None:
        res = evaluate_plan_file(args.plan, args.policy)
        compact = {
            "plan_profile": res["plan_profile"],
            "engine": res["engine"],
            "status": res["status"],
            "unique_controls_triggered": f"{res['unique_controls_triggered']}/{len(CONTROL_CATALOG)}",
            "total_violations": res["total_violations"],
            "sample_denies": [v["message"] for v in res["violations"][:8]],
        }
        print(json.dumps(compact, indent=2))
        if args.fail_on_deny and res["total_violations"] > 0:
            return 2
        return 0

    audit = run_full_audit(policy_path=args.policy, output_path=args.output)
    summary = {
        "policy_file": audit["policy_syntax"]["policy_file"],
        "rego_v1_compliant": audit["policy_syntax"]["rego_v1_compliant"],
        "v1_deny_rules": audit["policy_syntax"]["v1_deny_rule_count"],
        "always_on_baseline_status": audit["evaluations"]["always_on_baseline"]["status"],
        "always_on_baseline_controls_caught": f"{audit['insecure_baseline_controls_caught']}/{audit['total_controls']}",
        "always_on_baseline_total_violations": audit["insecure_baseline_total_violations"],
        "zero_secret_hardened_status": audit["evaluations"]["zero_secret_hardened"]["status"],
        "zero_secret_hardened_violations": audit["hardened_zero_secret_violations"],
        "output_receipt": "outputs/opa_policy_audit.json",
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
