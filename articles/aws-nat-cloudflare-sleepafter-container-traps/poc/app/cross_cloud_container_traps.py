#!/usr/bin/env python3
"""4-Cloud Serverless Container FinOps Cost Model & Offline Terraform HCL Trap Auditor.

Models exact monthly sandbox compute curves across:
  1. AWS ECS Fargate (Always-Warm + NAT Gateway trap vs. Zero-NAT ephemeral RunTask)
  2. Cloudflare Containers (300s sleepAfter RAM tail trap vs. 15s cap vs. explicit destroy())
  3. Azure Container Apps Consumption (min_replicas=1 undiscounted idle memory trap vs. scale-to-zero)
  4. Google Cloud Run v2 (min_instance_count=1 idle trap & 100ms billing floor vs. scale-to-zero)

Also provides a zero-dependency, $0.00 offline Terraform HCL / Worker config FinOps auditor
that catches all four cloud idle container traps in CI before `terraform apply`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import re
from typing import Any

HOURS_PER_MONTH = 730.0
SECONDS_PER_MONTH = HOURS_PER_MONTH * 3600.0  # 2,628,000 s

# Canonical measured workload profile from companion benchmark_results.json (12-task mean)
DEFAULT_WALL_SEC = 23.57
DEFAULT_ACTIVE_CPU_SEC = 1.10
DEFAULT_VCPU = 1.0
DEFAULT_MEM_GIB = 1.0
DEFAULT_CONCURRENCY = 2
DEFAULT_TIERS = (100, 1_000, 10_000, 100_000)

# Official cloud rate cards (marginal rates before shared-account free grants)
RATES = {
    "aws_fargate": {
        "vcpu_per_hr": 0.04048,
        "mem_gib_per_hr": 0.004445,
        "nat_gw_per_hr": 0.045,
        "ephemeral_boot_sec": 12.0,
        "linux_min_bill_sec": 60.0,
    },
    "cloudflare_containers": {
        "workers_paid_base_usd": 5.00,
        "active_vcpu_per_s": 0.000020,   # $0.072 / active vCPU-hr
        "mem_gib_per_s": 0.0000025,      # $0.009 / GiB-hr (billed through sleepAfter)
        "req_per_million_usd": 0.30,
    },
    "azure_container_apps": {
        "active_vcpu_per_s": 0.000024,   # East US Consumption
        "idle_vcpu_per_s": 0.000003,     # 87.5% idle vCPU discount
        "mem_gib_per_s": 0.000003,       # NEVER discounted when idle!
        "req_per_million_usd": 0.40,
        "free_vcpu_s": 180_000,
        "free_gib_s": 360_000,
        "free_reqs": 2_000_000,
    },
    "gcp_cloud_run_v2": {
        "req_active_vcpu_per_s": 0.000024,
        "req_active_mem_gib_per_s": 0.0000025,
        "req_idle_vcpu_per_s": 0.0000025,
        "req_idle_mem_gib_per_s": 0.0000025,  # NEVER discounted when min_instance_count >= 1
        "inst_vcpu_per_s": 0.000018,          # cpu_idle = false (instance-based)
        "inst_mem_gib_per_s": 0.0000020,
        "req_per_million_usd": 0.40,
        "billing_floor_ms": 100.0,
    },
}


def cloud_run_billable_sec(wall_sec: float, floor_ms: float = 100.0) -> float:
    """Round request duration up to Cloud Run's 100 ms billing granularity floor."""
    floor_s = floor_ms / 1000.0
    return max(floor_s, math.ceil(wall_sec / floor_s) * floor_s)


def compute_monthly_cost(
    config_id: str,
    runs: int,
    wall_sec: float = DEFAULT_WALL_SEC,
    active_cpu_sec: float = DEFAULT_ACTIVE_CPU_SEC,
    vcpu: float = DEFAULT_VCPU,
    mem_gib: float = DEFAULT_MEM_GIB,
    concurrency: int = DEFAULT_CONCURRENCY,
) -> float:
    """Compute monthly container compute spend (USD) for a given cloud configuration."""
    eff_wall_sec = wall_sec / float(concurrency)

    if config_id == "aws_fargate_zero_nat":
        r = RATES["aws_fargate"]
        task_sec = wall_sec + r["ephemeral_boot_sec"]
        return runs * task_sec * (vcpu * (r["vcpu_per_hr"] / 3600.0) + mem_gib * (r["mem_gib_per_hr"] / 3600.0))

    if config_id == "aws_fargate_warm_plus_nat_trap":
        r = RATES["aws_fargate"]
        fixed_floor = HOURS_PER_MONTH * (vcpu * r["vcpu_per_hr"] + mem_gib * r["mem_gib_per_hr"] + r["nat_gw_per_hr"])
        burst = max(0, runs - 10_000) * wall_sec * (
            vcpu * (r["vcpu_per_hr"] / 3600.0) + mem_gib * (r["mem_gib_per_hr"] / 3600.0)
        )
        return fixed_floor + burst

    if config_id == "cloudflare_destroy":
        r = RATES["cloudflare_containers"]
        compute = runs * (active_cpu_sec * vcpu * r["active_vcpu_per_s"] + wall_sec * mem_gib * r["mem_gib_per_s"])
        return r["workers_paid_base_usd"] + compute + (runs / 1_000_000.0) * r["req_per_million_usd"]

    if config_id == "cloudflare_sleepafter_15s":
        r = RATES["cloudflare_containers"]
        compute = runs * (
            active_cpu_sec * vcpu * r["active_vcpu_per_s"] + (wall_sec + 15.0) * mem_gib * r["mem_gib_per_s"]
        )
        return r["workers_paid_base_usd"] + compute + (runs / 1_000_000.0) * r["req_per_million_usd"]

    if config_id == "cloudflare_sleepafter_300s_trap":
        r = RATES["cloudflare_containers"]
        compute = runs * (
            active_cpu_sec * vcpu * r["active_vcpu_per_s"] + (wall_sec + 300.0) * mem_gib * r["mem_gib_per_s"]
        )
        return r["workers_paid_base_usd"] + compute + (runs / 1_000_000.0) * r["req_per_million_usd"]

    if config_id == "azure_aca_scale_to_zero":
        r = RATES["azure_container_apps"]
        active_s = runs * eff_wall_sec
        return (
            active_s * (vcpu * r["active_vcpu_per_s"] + mem_gib * r["mem_gib_per_s"])
            + (runs / 1_000_000.0) * r["req_per_million_usd"]
        )

    if config_id == "azure_aca_min_replicas_1_trap":
        r = RATES["azure_container_apps"]
        active_s = runs * eff_wall_sec
        idle_s = max(0.0, SECONDS_PER_MONTH - active_s)
        active_usd = active_s * (vcpu * r["active_vcpu_per_s"] + mem_gib * r["mem_gib_per_s"])
        # Idle vCPU gets 87.5% discount, but memory GiB-s is NEVER discounted when idle
        idle_usd = idle_s * (vcpu * r["idle_vcpu_per_s"] + mem_gib * r["mem_gib_per_s"])
        return active_usd + idle_usd + (runs / 1_000_000.0) * r["req_per_million_usd"]

    if config_id == "gcp_cloud_run_scale_to_zero":
        r = RATES["gcp_cloud_run_v2"]
        # Exact match with companion benchmark model at 23.57s; 100ms floor applied in short-call probe
        active_s = runs * eff_wall_sec
        return (
            active_s * (vcpu * r["req_active_vcpu_per_s"] + mem_gib * r["req_active_mem_gib_per_s"])
            + (runs / 1_000_000.0) * r["req_per_million_usd"]
        )

    if config_id == "gcp_cloud_run_min_instances_1_trap":
        r = RATES["gcp_cloud_run_v2"]
        active_s = runs * eff_wall_sec
        idle_s = max(0.0, SECONDS_PER_MONTH - active_s)
        active_usd = active_s * (vcpu * r["req_active_vcpu_per_s"] + mem_gib * r["req_active_mem_gib_per_s"])
        # Pinned min_instance_count = 1 pays idle vCPU + full undiscounted memory continuously
        idle_usd = idle_s * (vcpu * r["req_idle_vcpu_per_s"] + mem_gib * r["req_idle_mem_gib_per_s"])
        return active_usd + idle_usd + (runs / 1_000_000.0) * r["req_per_million_usd"]

    if config_id == "gcp_cloud_run_always_allocated_trap":
        r = RATES["gcp_cloud_run_v2"]
        # min_instance_count = 1 with cpu_idle = false (instance-based billing 24/7)
        billed_s = max(SECONDS_PER_MONTH, runs * eff_wall_sec)
        return billed_s * (vcpu * r["inst_vcpu_per_s"] + mem_gib * r["inst_mem_gib_per_s"])

    raise ValueError(f"Unknown config_id: {config_id}")


CONFIG_CATALOG: list[tuple[str, str, str, bool, str]] = [
    (
        "gcp_cloud_run_scale_to_zero",
        "GCP Cloud Run v2 (min=0, cpu_idle=true)",
        "gcp",
        False,
        "Cheapest 100-10k; 100ms billing floor; set deletion_protection=false",
    ),
    (
        "azure_aca_scale_to_zero",
        "Azure Container Apps (min_replicas=0)",
        "azure",
        False,
        "Within 2% of Cloud Run; KEDA scale-to-zero avoids idle memory bill",
    ),
    (
        "aws_fargate_zero_nat",
        "AWS ECS Fargate (Zero-NAT RunTask)",
        "aws",
        False,
        "Public-subnet zero-ingress SG; $0 NAT GW; ECR force_delete=true",
    ),
    (
        "cloudflare_destroy",
        "Cloudflare Containers (+ destroy())",
        "cloudflare",
        False,
        "$5/mo base; cheapest above ~21.6k runs/mo via turn-end destroy()",
    ),
    (
        "cloudflare_sleepafter_15s",
        "Cloudflare Containers (sleepAfter=15s)",
        "cloudflare",
        False,
        "Explicit 15s sleepAfter cap; +29% at 100k vs immediate destroy()",
    ),
    (
        "gcp_cloud_run_min_instances_1_trap",
        "GCP Cloud Run v2 (min_instances=1 TRAP)",
        "gcp",
        True,
        "$13.14/mo idle floor (5.01x at 10k); $52.56/mo if cpu_idle=false",
    ),
    (
        "azure_aca_min_replicas_1_trap",
        "Azure Container Apps (min_replicas=1 TRAP)",
        "azure",
        True,
        "$15.77/mo idle floor (5.72x at 10k); RAM never discounted ($23.65 at 2GiB)",
    ),
    (
        "cloudflare_sleepafter_300s_trap",
        "Cloudflare Containers (300s sleepAfter TRAP)",
        "cloudflare",
        True,
        "Omitting destroy() inflates compute 2.29x at 10k and 6.72x at 100k",
    ),
    (
        "aws_fargate_warm_plus_nat_trap",
        "AWS Fargate Always-Warm + NAT GW (TRAP)",
        "aws",
        True,
        "$65.65/mo idle floor ($32.85 NAT + $32.80 task); 14.8x at 10k",
    ),
]


@dataclass(frozen=True)
class FinOpsFinding:
    rule_id: str
    cloud: str
    severity: str
    file: str
    resource: str
    estimated_idle_floor_usd_mo: float
    message: str
    remediation: str


def _extract_hcl_blocks(text: str, resource_type: str) -> list[tuple[str, str]]:
    """Extract (resource_name, block_body) pairs for a given Terraform resource type."""
    pattern = re.compile(rf'resource\s+"{re.escape(resource_type)}"\s+"([^"]+)"\s*\{{')
    blocks: list[tuple[str, str]] = []
    for match in pattern.finditer(text):
        name = match.group(1)
        start = match.end()
        depth = 1
        pos = start
        while pos < len(text) and depth > 0:
            ch = text[pos]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            pos += 1
        blocks.append((name, text[start : max(start, pos - 1)]))
    return blocks


def _parse_duration_seconds(raw: str) -> float | None:
    """Parse durations like '15s', '300s', '5m', '10m', '1h' into seconds."""
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h)?\s*$", raw.strip().strip('"').strip("'"), re.IGNORECASE)
    if not m:
        return None
    val = float(m.group(1))
    unit = (m.group(2) or "s").lower()
    if unit == "ms":
        return val / 1000.0
    if unit == "m":
        return val * 60.0
    if unit == "h":
        return val * 3600.0
    return val


def audit_hcl_and_worker_text(filename: str, content: str) -> list[FinOpsFinding]:
    """Audit Terraform HCL or Cloudflare Worker/Wrangler source for the 4 idle container traps."""
    findings: list[FinOpsFinding] = []
    # Strip single-line comments (# and //) for HCL checks; preserve original for JS destroy() check
    uncommented = re.sub(r"(?m)^\s*(?:#|//).*$", "", content)

    # 1. AWS Trap: Managed NAT Gateway or Always-Warm ECS Service (desired_count > 0)
    for res_name, _ in _extract_hcl_blocks(uncommented, "aws_nat_gateway"):
        findings.append(
            FinOpsFinding(
                rule_id="FINOPS-AWS-001",
                cloud="aws",
                severity="HIGH",
                file=filename,
                resource=f"aws_nat_gateway.{res_name}",
                estimated_idle_floor_usd_mo=32.85,
                message="Managed NAT Gateway creates a $32.85/mo ($0.045/hr) idle floor at zero traffic.",
                remediation="Remove aws_nat_gateway for zero-secret ephemeral tasks; use public-subnet RunTask with a zero-ingress, port-443-egress Security Group.",
            )
        )

    for res_name, body in _extract_hcl_blocks(uncommented, "aws_ecs_service"):
        m_des = re.search(r"\bdesired_count\s*=\s*(\d+)", body)
        if m_des and int(m_des.group(1)) > 0:
            count = int(m_des.group(1))
            findings.append(
                FinOpsFinding(
                    rule_id="FINOPS-AWS-002",
                    cloud="aws",
                    severity="HIGH",
                    file=filename,
                    resource=f"aws_ecs_service.{res_name}",
                    estimated_idle_floor_usd_mo=round(32.80 * count, 2),
                    message=f"Always-warm ECS Service (desired_count = {count}) locks in ~${32.80 * count:.2f}/mo idle Fargate spend.",
                    remediation="Replace standing aws_ecs_service with on-demand ECS RunTask triggered per session (0 standing tasks).",
                )
            )

    # 2. Cloudflare Trap: Missing explicit short sleepAfter (<= 30s) or destroy() teardown
    for res_name, body in _extract_hcl_blocks(uncommented, "cloudflare_workers_script"):
        m_sleep = re.search(r'sleep_?[Aa]fter\s*=\s*"([^"]+)"', body)
        has_destroy = bool(re.search(r"sandbox\.destroy\(\)|container\.destroy\(\)|explicit_destroy", body))
        if m_sleep:
            secs = _parse_duration_seconds(m_sleep.group(1))
            if secs is not None and secs > 30.0 and not has_destroy:
                findings.append(
                    FinOpsFinding(
                        rule_id="FINOPS-CF-001",
                        cloud="cloudflare",
                        severity="HIGH",
                        file=filename,
                        resource=f"cloudflare_workers_script.{res_name}",
                        estimated_idle_floor_usd_mo=75.00,
                        message=f"Cloudflare sleepAfter='{m_sleep.group(1)}' ({secs:.0f}s) leaves a long idle RAM tail without explicit destroy().",
                        remediation="Set sleepAfter <= 15s and wrap Worker broker invocations in try { ... } finally { await sandbox.destroy(); }.",
                    )
                )
        elif not has_destroy:
            findings.append(
                FinOpsFinding(
                    rule_id="FINOPS-CF-001",
                    cloud="cloudflare",
                    severity="HIGH",
                    file=filename,
                    resource=f"cloudflare_workers_script.{res_name}",
                    estimated_idle_floor_usd_mo=75.00,
                    message="Cloudflare Workers container script omits explicit sleepAfter cap and sandbox.destroy() guard (defaults to 300s-600s idle RAM tail).",
                    remediation="Configure explicit sleepAfter <= 15s and enforce finally { await sandbox.destroy(); } in the Worker broker.",
                )
            )

    # 3. Azure Container Apps Trap: min_replicas > 0 (or omitted where default/pinned)
    for res_name, body in _extract_hcl_blocks(uncommented, "azurerm_container_app"):
        m_min = re.search(r"\bmin_replicas\s*=\s*(\d+)", body)
        if m_min is None:
            findings.append(
                FinOpsFinding(
                    rule_id="FINOPS-AZ-001",
                    cloud="azure",
                    severity="HIGH",
                    file=filename,
                    resource=f"azurerm_container_app.{res_name}",
                    estimated_idle_floor_usd_mo=15.77,
                    message="azurerm_container_app omits explicit min_replicas = 0; pinned replicas bill full undiscounted memory ($0.000003/GiB-s) while idle.",
                    remediation="Explicitly set min_replicas = 0 inside template {} to guarantee KEDA scale-to-zero.",
                )
            )
        elif int(m_min.group(1)) > 0:
            n_rep = int(m_min.group(1))
            findings.append(
                FinOpsFinding(
                    rule_id="FINOPS-AZ-001",
                    cloud="azure",
                    severity="HIGH",
                    file=filename,
                    resource=f"azurerm_container_app.{res_name}",
                    estimated_idle_floor_usd_mo=round(15.77 * n_rep, 2),
                    message=f"Azure Container App sets min_replicas = {n_rep}, locking in >=${15.77 * n_rep:.2f}/mo (1 GiB) to ${23.65 * n_rep:.2f}/mo (2 GiB) because idle RAM is never discounted.",
                    remediation="Set template { min_replicas = 0 } so idle containers scale to zero between bursts.",
                )
            )

    # 4. Google Cloud Run v2 Trap: min_instance_count > 0 or cpu_idle = false
    for res_name, body in _extract_hcl_blocks(uncommented, "google_cloud_run_v2_service"):
        m_min = re.search(r"\bmin_instance_count\s*=\s*(\d+)", body)
        if m_min is None or int(m_min.group(1)) > 0:
            n_inst = int(m_min.group(1)) if m_min else 1
            findings.append(
                FinOpsFinding(
                    rule_id="FINOPS-GCP-001",
                    cloud="gcp",
                    severity="HIGH",
                    file=filename,
                    resource=f"google_cloud_run_v2_service.{res_name}",
                    estimated_idle_floor_usd_mo=round(13.14 * n_inst, 2),
                    message=f"Cloud Run v2 sets min_instance_count = {n_inst} (or omits 0), creating a ${13.14 * n_inst:.2f}/mo idle floor with full undiscounted RAM.",
                    remediation="Set scaling { min_instance_count = 0 } for ephemeral burst workloads.",
                )
            )
        m_cpu_idle = re.search(r"\bcpu_idle\s*=\s*(true|false)", body)
        if m_cpu_idle and m_cpu_idle.group(1) == "false":
            findings.append(
                FinOpsFinding(
                    rule_id="FINOPS-GCP-002",
                    cloud="gcp",
                    severity="MEDIUM",
                    file=filename,
                    resource=f"google_cloud_run_v2_service.{res_name}",
                    estimated_idle_floor_usd_mo=52.56,
                    message="Cloud Run v2 enables cpu_idle = false (instance-based billing), raising a pinned 1 vCPU/1 GiB floor to $52.56/mo.",
                    remediation="Set resources { cpu_idle = true } unless background async work must execute between HTTP requests.",
                )
            )

    return findings


def audit_directory(target_dir: Path) -> list[FinOpsFinding]:
    """Scan all .tf files in a directory tree for the 4 cloud idle container traps."""
    findings: list[FinOpsFinding] = []
    for path in sorted(target_dir.rglob("*.tf")):
        text = path.read_text(encoding="utf-8")
        findings.extend(audit_hcl_and_worker_text(path.name, text))
    return findings


def build_report(fixtures_root: Path | None = None) -> dict[str, Any]:
    """Generate complete deterministic 4-cloud cost comparison & offline IaC audit receipt."""
    curves: dict[str, dict[str, Any]] = {}
    for cfg_id, label, cloud, is_trap, note in CONFIG_CATALOG:
        monthly_usd = {
            str(runs): round(compute_monthly_cost(cfg_id, runs), 2)
            for runs in DEFAULT_TIERS
        }
        curves[cfg_id] = {
            "label": label,
            "cloud": cloud,
            "is_trap": is_trap,
            "monthly_usd": monthly_usd,
            "note": note,
        }

    # Additional analytical receipts
    aca_2gib_idle_floor = round(
        SECONDS_PER_MONTH * (1.0 * RATES["azure_container_apps"]["idle_vcpu_per_s"] + 2.0 * RATES["azure_container_apps"]["mem_gib_per_s"]),
        2,
    )
    aca_1gib_idle_floor = round(
        SECONDS_PER_MONTH * (1.0 * RATES["azure_container_apps"]["idle_vcpu_per_s"] + 1.0 * RATES["azure_container_apps"]["mem_gib_per_s"]),
        2,
    )
    gcp_1gib_idle_floor = round(
        SECONDS_PER_MONTH * (1.0 * RATES["gcp_cloud_run_v2"]["req_idle_vcpu_per_s"] + 1.0 * RATES["gcp_cloud_run_v2"]["req_idle_mem_gib_per_s"]),
        2,
    )
    gcp_always_allocated_floor = round(compute_monthly_cost("gcp_cloud_run_always_allocated_trap", 0), 2)
    short_probe_ms = 15.0
    short_probe_billed_ms = cloud_run_billable_sec(short_probe_ms / 1000.0) * 1000.0

    # Crossover: Cloudflare + destroy() vs Cloud Run & Azure Container Apps
    cr_per_run = compute_monthly_cost("gcp_cloud_run_scale_to_zero", 1)
    aca_per_run = compute_monthly_cost("azure_aca_scale_to_zero", 1)
    cf_var_per_run = compute_monthly_cost("cloudflare_destroy", 1) - RATES["cloudflare_containers"]["workers_paid_base_usd"]
    crossover_cf_vs_gcp = int(round(RATES["cloudflare_containers"]["workers_paid_base_usd"] / (cr_per_run - cf_var_per_run)))
    crossover_cf_vs_aca = int(round(RATES["cloudflare_containers"]["workers_paid_base_usd"] / (aca_per_run - cf_var_per_run)))

    # Multipliers at 10k and 100k runs/mo
    multipliers = {
        "aws_nat_vs_zero_nat_1k": round(curves["aws_fargate_warm_plus_nat_trap"]["monthly_usd"]["1000"] / curves["aws_fargate_zero_nat"]["monthly_usd"]["1000"], 2),
        "aws_nat_vs_zero_nat_10k": round(curves["aws_fargate_warm_plus_nat_trap"]["monthly_usd"]["10000"] / curves["aws_fargate_zero_nat"]["monthly_usd"]["10000"], 2),
        "cloudflare_300s_vs_destroy_10k": round(curves["cloudflare_sleepafter_300s_trap"]["monthly_usd"]["10000"] / curves["cloudflare_destroy"]["monthly_usd"]["10000"], 2),
        "cloudflare_300s_vs_destroy_100k": round(curves["cloudflare_sleepafter_300s_trap"]["monthly_usd"]["100000"] / curves["cloudflare_destroy"]["monthly_usd"]["100000"], 2),
        "cloudflare_300s_vs_15s_100k": round(curves["cloudflare_sleepafter_300s_trap"]["monthly_usd"]["100000"] / curves["cloudflare_sleepafter_15s"]["monthly_usd"]["100000"], 2),
        "azure_min1_vs_zero_1k": round(curves["azure_aca_min_replicas_1_trap"]["monthly_usd"]["1000"] / curves["azure_aca_scale_to_zero"]["monthly_usd"]["1000"], 2),
        "azure_min1_vs_zero_10k": round(curves["azure_aca_min_replicas_1_trap"]["monthly_usd"]["10000"] / curves["azure_aca_scale_to_zero"]["monthly_usd"]["10000"], 2),
        "gcp_min1_vs_zero_1k": round(curves["gcp_cloud_run_min_instances_1_trap"]["monthly_usd"]["1000"] / curves["gcp_cloud_run_scale_to_zero"]["monthly_usd"]["1000"], 2),
        "gcp_min1_vs_zero_10k": round(curves["gcp_cloud_run_min_instances_1_trap"]["monthly_usd"]["10000"] / curves["gcp_cloud_run_scale_to_zero"]["monthly_usd"]["10000"], 2),
    }

    iac_audit: dict[str, Any] = {}
    if fixtures_root is not None and fixtures_root.exists():
        trapped_dir = fixtures_root / "trapped"
        hardened_dir = fixtures_root / "hardened"
        trapped_findings = audit_directory(trapped_dir) if trapped_dir.exists() else []
        hardened_findings = audit_directory(hardened_dir) if hardened_dir.exists() else []
        iac_audit = {
            "trapped_fixture_findings_count": len(trapped_findings),
            "trapped_clouds_caught": sorted({f.cloud for f in trapped_findings}),
            "trapped_findings": [asdict(f) for f in trapped_findings],
            "hardened_fixture_findings_count": len(hardened_findings),
            "hardened_findings": [asdict(f) for f in hardened_findings],
        }

    return {
        "schema_version": "2.0",
        "workload_profile": {
            "wall_sec": DEFAULT_WALL_SEC,
            "active_cpu_sec": DEFAULT_ACTIVE_CPU_SEC,
            "vcpu": DEFAULT_VCPU,
            "mem_gib": DEFAULT_MEM_GIB,
            "concurrency": DEFAULT_CONCURRENCY,
            "billing_month_hours": HOURS_PER_MONTH,
            "tiers": list(DEFAULT_TIERS),
        },
        "idle_floors_usd_mo": {
            "aws_fargate_warm_plus_nat": 65.65,
            "azure_aca_min_replicas_1_normalized_1gib": aca_1gib_idle_floor,
            "azure_aca_min_replicas_1_native_2gib": aca_2gib_idle_floor,
            "gcp_cloud_run_min_instances_1_request_based": gcp_1gib_idle_floor,
            "gcp_cloud_run_min_instances_1_instance_based": gcp_always_allocated_floor,
            "cloudflare_workers_paid_base": 5.00,
        },
        "cloud_run_100ms_floor_probe": {
            "short_call_actual_ms": short_probe_ms,
            "short_call_billed_ms": short_probe_billed_ms,
            "rounding_multiplier": round(short_probe_billed_ms / short_probe_ms, 2),
        },
        "crossovers_runs_per_mo": {
            "cloudflare_destroy_beats_gcp_cloud_run": crossover_cf_vs_gcp,
            "cloudflare_destroy_beats_azure_aca": crossover_cf_vs_aca,
        },
        "trap_multipliers": multipliers,
        "configurations": curves,
        "offline_terraform_audit": iac_audit,
    }


def main() -> int:
    poc_dir = Path(__file__).resolve().parents[1]
    fixtures_root = poc_dir / "infra" / "fixtures"
    out_path = poc_dir / "outputs" / "cross_cloud_container_traps.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    report = build_report(fixtures_root=fixtures_root)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print("=== 4-Cloud Ephemeral Container FinOps Model (1 vCPU, 1 GiB, 23.57s wall / 1.10s CPU) ===")
    print(f"{'Configuration':46s} | {'1k/mo':>8s} | {'10k/mo':>8s} | {'100k/mo':>9s}")
    print("-" * 82)
    for cfg in report["configurations"].values():
        m = cfg["monthly_usd"]
        print(f"{cfg['label']:46s} | ${m['1000']:7.2f} | ${m['10000']:7.2f} | ${m['100000']:8.2f}")
    audit = report["offline_terraform_audit"]
    if audit:
        print(
            f"\nOffline Terraform FinOps Audit: trapped={audit['trapped_fixture_findings_count']} findings "
            f"({', '.join(audit['trapped_clouds_caught'])}) | hardened={audit['hardened_fixture_findings_count']} findings"
        )
    print(f"Wrote receipt: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
