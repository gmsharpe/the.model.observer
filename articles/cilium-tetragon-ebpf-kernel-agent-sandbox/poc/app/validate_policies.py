#!/usr/bin/env python3
"""Static policy linter for Cilium Tetragon v1.8 TracingPolicies, CiliumNetworkPolicies, and OBI Config v2.

Catches high-blast-radius AI-generated eBPF policy bugs at `$0.00` before `kubectl apply`:
- T001: Cluster-wide `TracingPolicy` instead of namespace-scoped `TracingPolicyNamespaced`
- T002: Missing `spec.podSelector.matchLabels` (risks killing kubelet/CoreDNS on the node)
- T003: Static blocklist on `/bin/bash` or `/bin/sh` (breaks autonomous coding-agent turns)
- T004: Wrong `security_file_permission` kprobe argument index (`index: 0` is `struct file*`, not `1`)
- T005: Unscoped `/tmp/` blocking without Tetragon v1.8 stateful `matchStates` transition
- T006: `lsmHooks` policy requires host kernel `bpf` in `/sys/kernel/security/lsm`
- O001: OBI v1.0 Config v2 missing `/healthz` / `/metrics` route exclusions (prevents ingest shock)
- C001: `CiliumNetworkPolicy` missing explicit `169.254.169.254/32` IMDS deny rule
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

import yaml

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
DEFAULT_K8S_DIR = POC_DIR / "k8s"
DEFAULT_OUTPUT_PATH = POC_DIR / "outputs" / "policy_lint_report.json"

CODING_AGENT_REQUIRED_SHELLS = {"/bin/bash", "/bin/sh", "/usr/bin/python3", "python3"}


@dataclass
class LintFinding:
    """Single deterministic lint violation or advisory for a Kubernetes eBPF/OBI manifest."""

    rule_id: str
    severity: str  # "ERROR" | "WARN"
    file: str
    resource_name: str
    kind: str
    message: str
    remediation: str


def lint_tetragon_doc(doc: dict[str, Any], rel_path: str) -> list[LintFinding]:
    """Validate a single Cilium Tetragon CRD document against coding-agent sandbox guardrails.

    Args:
        doc: Parsed YAML document dictionary for a Tetragon CRD.
        rel_path: Repository-relative file path for actionable diagnostics.

    Returns:
        List of `LintFinding` objects (empty if the policy passes all strict checks).
    """
    findings: list[LintFinding] = []
    kind = str(doc.get("kind", ""))
    meta = doc.get("metadata") or {}
    name = str(meta.get("name", "<unnamed>"))
    spec = doc.get("spec") or {}

    # T001: Never allow cluster-wide TracingPolicy for agent sandboxes; kubelet/CoreDNS share the node.
    if kind == "TracingPolicy":
        findings.append(
            LintFinding(
                rule_id="T001",
                severity="ERROR",
                file=rel_path,
                resource_name=name,
                kind=kind,
                message="Cluster-scoped `TracingPolicy` applies to kube-system and host daemons (kubelet/CoreDNS).",
                remediation="Use `kind: TracingPolicyNamespaced` in a dedicated `agent-sandboxes` namespace.",
            )
        )

    # T002: Enforce explicit podSelector even inside TracingPolicyNamespaced to isolate agent pods.
    pod_sel = (spec.get("podSelector") or {}).get("matchLabels") or {}
    if not pod_sel:
        findings.append(
            LintFinding(
                rule_id="T002",
                severity="ERROR",
                file=rel_path,
                resource_name=name,
                kind=kind,
                message="Missing `spec.podSelector.matchLabels`; enforcement leaks to every pod in scope.",
                remediation="Add `spec.podSelector.matchLabels: {app: coding-agent-sandbox}`.",
            )
        )

    kprobes = spec.get("kprobes") or []
    lsm_hooks = spec.get("lsmHooks") or []
    has_stateful_set = False

    for kp in kprobes:
        call_name = str(kp.get("call", ""))
        args_spec = kp.get("args") or []
        selectors = kp.get("selectors") or []

        # T004: Catch the classic AI hallucination swapping arg 0 (struct file*) with arg 1 (int mask).
        if call_name == "security_file_permission":
            for arg in args_spec:
                if arg.get("type") == "file" and int(arg.get("index", -1)) != 0:
                    findings.append(
                        LintFinding(
                            rule_id="T004",
                            severity="ERROR",
                            file=rel_path,
                            resource_name=name,
                            kind=kind,
                            message=(
                                f"`security_file_permission` maps `type: file` to index {arg.get('index')} "
                                "(kernel arg 0 is `struct file *`, arg 1 is `int mask`)."
                            ),
                            remediation="Bind `type: file` to `index: 0` and `type: int` (MAY_WRITE=2) to `index: 1`.",
                        )
                    )

        for sel in selectors:
            actions = [str(a.get("action", "")) for a in (sel.get("matchActions") or [])]
            if "SetState" in actions:
                has_stateful_set = True

            for ma in sel.get("matchArgs") or []:
                vals = [str(v) for v in (ma.get("values") or [])]
                # T003: Blocking /bin/bash or /bin/sh unconditionally kills legitimate coding agents.
                if call_name == "sys_execve" and any(v in CODING_AGENT_REQUIRED_SHELLS for v in vals):
                    if not sel.get("matchStates"):
                        findings.append(
                            LintFinding(
                                rule_id="T003",
                                severity="ERROR",
                                file=rel_path,
                                resource_name=name,
                                kind=kind,
                                message=(
                                    f"Stateless `sys_execve` kill on {vals} breaks autonomous coding agents "
                                    "that legitimately invoke shells/pytest."
                                ),
                                remediation="Gate shell/interpreter kills behind Tetragon v1.8 `matchStates` + CLI-arg filters.",
                            )
                        )
                # T005: Killing any `/tmp/` file access without stateful write->execve breaks pip/pytest.
                if (
                    call_name == "security_file_permission"
                    and "/tmp/" in vals
                    and "Sigkill" in actions
                    and "SetState" not in actions
                ):
                    findings.append(
                        LintFinding(
                            rule_id="T005",
                            severity="ERROR",
                            file=rel_path,
                            resource_name=name,
                            kind=kind,
                            message="Direct `Sigkill` on `/tmp/` file access breaks benign pytest/pip scratch files.",
                            remediation="Use `action: SetState` on `/tmp/` writes and `Sigkill` only on correlated `/tmp/` `execve`.",
                        )
                    )

    # T006: Remind operators to verify BPF LSM boot support before applying lsmHooks CRDs.
    if lsm_hooks:
        findings.append(
            LintFinding(
                rule_id="T006",
                severity="WARN",
                file=rel_path,
                resource_name=name,
                kind=kind,
                message=(
                    "Policy uses `lsmHooks` (`BPF_PROG_TYPE_LSM`); host kernel must list `bpf` in "
                    "`/sys/kernel/security/lsm` (absent on default WSL2/Docker Desktop kernels)."
                ),
                remediation="Run pre-flight `/sys/kernel/security/lsm` check; deploy on EKS AL2023 or enable `lsm=...,bpf`.",
            )
        )

    _ = has_stateful_set
    return findings


def lint_obi_doc(doc: dict[str, Any], rel_path: str) -> list[LintFinding]:
    """Validate OpenTelemetry OBI v1.0 Config v2 manifests for route-exclusion FinOps guardrails.

    Args:
        doc: Parsed Kubernetes ConfigMap containing `obi-config.yaml`.
        rel_path: Repository-relative file path for diagnostics.

    Returns:
        List of `LintFinding` objects.
    """
    findings: list[LintFinding] = []
    if doc.get("kind") != "ConfigMap":
        return findings
    raw_cfg = (doc.get("data") or {}).get("obi-config.yaml")
    if not raw_cfg:
        return findings

    cfg = yaml.safe_load(raw_cfg) or {}
    name = str((doc.get("metadata") or {}).get("name", "obi-config"))
    if cfg.get("version") != 2:
        findings.append(
            LintFinding(
                rule_id="O002",
                severity="ERROR",
                file=rel_path,
                resource_name=name,
                kind="OBI-Config",
                message=f"Expected OBI Config `version: 2`, found `{cfg.get('version')}`.",
                remediation="Migrate to OBI v1.0.0 Config v2 schema and verify with `obi config validate`.",
            )
        )

    ignore_routes = set((cfg.get("routes") or {}).get("ignore_routes") or [])
    required_ignores = {"/healthz", "/metrics"}
    missing = sorted(required_ignores - ignore_routes)
    if missing:
        findings.append(
            LintFinding(
                rule_id="O001",
                severity="ERROR",
                file=rel_path,
                resource_name=name,
                kind="OBI-Config",
                message=f"Missing OBI `routes.ignore_routes` exclusions for {missing}; risks BPF ring-buffer & SaaS ingest shock.",
                remediation="Add `/healthz`, `/readyz`, and `/metrics` to `routes.ignore_routes`.",
            )
        )
    return findings


def lint_cilium_doc(doc: dict[str, Any], rel_path: str) -> list[LintFinding]:
    """Validate CiliumNetworkPolicy manifests for mandatory cloud IMDS egress denial.

    Args:
        doc: Parsed CiliumNetworkPolicy YAML document.
        rel_path: Repository-relative file path for diagnostics.

    Returns:
        List of `LintFinding` objects.
    """
    findings: list[LintFinding] = []
    if doc.get("kind") != "CiliumNetworkPolicy":
        return findings

    name = str((doc.get("metadata") or {}).get("name", "cnp"))
    egress_deny = (doc.get("spec") or {}).get("egressDeny") or []
    denied_cidrs = {cidr for rule in egress_deny for cidr in (rule.get("toCIDR") or [])}
    if "169.254.169.254/32" not in denied_cidrs:
        findings.append(
            LintFinding(
                rule_id="C001",
                severity="ERROR",
                file=rel_path,
                resource_name=name,
                kind="CiliumNetworkPolicy",
                message="CiliumNetworkPolicy does not explicitly deny cloud IMDS (`169.254.169.254/32`).",
                remediation="Add `spec.egressDeny[].toCIDR: ['169.254.169.254/32']`.",
            )
        )
    return findings


def lint_k8s_directory(k8s_dir: Path = DEFAULT_K8S_DIR) -> dict[str, Any]:
    """Lint all Tetragon, Cilium, and OBI YAML manifests under `k8s_dir`.

    Args:
        k8s_dir: Root directory containing `tetragon/`, `cilium/`, and `obi/` subdirectories.

    Returns:
        Structured report separating intentional anti-pattern files from production manifests.
    """
    yaml_files = sorted(k8s_dir.rglob("*.yaml"))
    file_reports: list[dict[str, Any]] = []
    total_prod_errors = 0
    total_antipattern_errors = 0

    for yml in yaml_files:
        rel = yml.relative_to(POC_DIR).as_posix()
        docs = [d for d in yaml.safe_load_all(yml.read_text(encoding="utf-8")) if isinstance(d, dict)]
        findings: list[LintFinding] = []
        is_antipattern = False

        for doc in docs:
            annotations = (doc.get("metadata") or {}).get("annotations") or {}
            if str(annotations.get("poc.sandbox/intentional-antipattern", "")).lower() == "true":
                is_antipattern = True
            kind = str(doc.get("kind", ""))
            if kind in {"TracingPolicy", "TracingPolicyNamespaced"}:
                findings.extend(lint_tetragon_doc(doc, rel))
            elif kind == "CiliumNetworkPolicy":
                findings.extend(lint_cilium_doc(doc, rel))
            elif kind == "ConfigMap":
                findings.extend(lint_obi_doc(doc, rel))

        errors = [f for f in findings if f.severity == "ERROR"]
        warnings = [f for f in findings if f.severity == "WARN"]
        if is_antipattern:
            total_antipattern_errors += len(errors)
        else:
            total_prod_errors += len(errors)

        file_reports.append(
            {
                "file": rel,
                "intentional_antipattern": is_antipattern,
                "status": "FAIL_EXPECTED_ANTIPATTERN"
                if (is_antipattern and errors)
                else ("FAIL" if errors else "PASS"),
                "error_count": len(errors),
                "warning_count": len(warnings),
                "findings": [asdict(f) for f in findings],
            }
        )

    return {
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "scanned_files": len(yaml_files),
        "production_manifest_errors": total_prod_errors,
        "antipattern_bugs_caught": total_antipattern_errors,
        "ci_gate_passed": total_prod_errors == 0 and total_antipattern_errors >= 4,
        "files": file_reports,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Lint Tetragon v1.8, Cilium, and OBI Config v2 manifests.")
    parser.add_argument("--k8s-dir", type=Path, default=DEFAULT_K8S_DIR)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    args = parser.parse_args()

    report = lint_k8s_directory(args.k8s_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print("=== Static eBPF / Cilium / OBI Policy CI Linter ($0.00 Pre-Apply Gate) ===")
    for fr in report["files"]:
        tag = fr["status"]
        print(f"  [{tag:25s}] {fr['file']} (errors={fr['error_count']}, warnings={fr['warning_count']})")
        for finding in fr["findings"]:
            sev = finding["severity"]
            rid = finding["rule_id"]
            msg = finding["message"]
            print(f"      -> {sev:5s} [{rid}] {msg}")
    print(
        f"\nLinted {report['scanned_files']} manifests: "
        f"prod_errors={report['production_manifest_errors']}, "
        f"ai_antipattern_bugs_caught={report['antipattern_bugs_caught']}, "
        f"ci_gate_passed={report['ci_gate_passed']}"
    )
    return 0 if report["ci_gate_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
