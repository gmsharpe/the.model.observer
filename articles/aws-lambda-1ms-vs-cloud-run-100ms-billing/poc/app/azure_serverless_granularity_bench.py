#!/usr/bin/env python3
"""Four-Runtime Cross-Cloud Serverless Billing Granularity Benchmark ($0.00 Offline Replay).

Models exact monthly bills and Python-to-Rust hot-path speedup savings across four
serverless compute runtimes plus an always-on Azure App Service B1 baseline:
  1. AWS Lambda ARM64 (1 GB, 1 ms billing granularity)
  2. Azure Functions Flex Consumption FC1 (512 MB & 2048 MB SKUs, 1 ms billing granularity,
     100,000 GB-s/mo + 250,000 req/mo free grant, scale-to-zero)
  3. Google Cloud Run Request-Based (1 vCPU / 1 GiB, 100 ms billing floor, c=1 & c=10)
  4. Azure Container Apps (ACA) Consumption (0.5 vCPU / 1 GiB, 1 s billing floor +
     non-discounted idle memory $0.000003/GiB-s when minReplicas=1)
  5. Azure App Service B1 Always-On baseline ($13.14/mo Linux - $54.75/mo Windows)

All rate cards are sourced verbatim from verified official docs in `research/sources.json`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Any

POC_DIR = Path(__file__).resolve().parents[1]
OUTPUT_PATH = POC_DIR / "outputs" / "four_runtime_granularity_receipt.json"

HOURS_PER_MONTH = 730.0
SECONDS_PER_MONTH = HOURS_PER_MONTH * 3600.0  # 2,628,000 s (standard Azure 730-hr month)

LATENCIES_MS: tuple[int, ...] = (5, 15, 50, 120)
VOLUME_TIERS: tuple[int, ...] = (100_000, 1_000_000, 10_000_000, 100_000_000)

# Verified 2026 official cloud list rates (USD, US East / us-central1 baseline)
RATES: dict[str, Any] = {
    "aws_lambda_arm64": {
        "granularity_ms": 1,
        "memory_gb": 1.0,
        "gb_sec_usd": 0.0000133334,
        "req_per_million_usd": 0.20,
        "free_gb_sec": 400_000.0,
        "free_requests": 1_000_000,
    },
    "azure_functions_fc1": {
        "granularity_ms": 1,
        "gb_sec_usd": 0.000026,
        "req_per_million_usd": 0.40,
        "always_ready_gb_sec_usd": 0.000004,
        "free_gb_sec": 100_000.0,
        "free_requests": 250_000,
    },
    "gcp_cloud_run": {
        "granularity_ms": 100,
        "vcpu": 1.0,
        "gib": 1.0,
        "vcpu_sec_usd": 0.000024,
        "gib_sec_usd": 0.0000025,
        "req_per_million_usd": 0.40,
        "free_vcpu_sec": 180_000.0,
        "free_gib_sec": 360_000.0,
        "free_requests": 2_000_000,
    },
    "azure_container_apps": {
        "granularity_ms": 1000,
        "vcpu": 0.5,
        "gib": 1.0,
        "active_vcpu_sec_usd": 0.000024,
        "idle_vcpu_sec_usd": 0.000003,
        "gib_sec_usd": 0.000003,  # Non-discounted when idle!
        "req_per_million_usd": 0.40,
        "free_vcpu_sec": 180_000.0,
        "free_gib_sec": 360_000.0,
        "free_requests": 2_000_000,
    },
    "azure_app_service_b1": {
        "linux_hourly_usd": 0.018,    # $13.14 / 730 hr
        "windows_hourly_usd": 0.075,  # $54.75 / 730 hr
        "linux_monthly_usd": round(0.018 * HOURS_PER_MONTH, 2),
        "windows_monthly_usd": round(0.075 * HOURS_PER_MONTH, 2),
    },
}


@dataclass(frozen=True)
class RuntimeMonthlyCost:
    runtime_id: str
    label: str
    granularity_ms: int
    billed_ms_per_request: float
    monthly_requests: int
    execution_ms: float
    gross_compute_usd: float
    gross_idle_usd: float
    gross_request_usd: float
    gross_total_usd: float
    net_compute_usd: float
    net_idle_usd: float
    net_request_usd: float
    net_total_usd: float
    idle_ram_usd: float = 0.0
    idle_vcpu_usd: float = 0.0


def calc_aws_lambda_arm64(reqs: int, dur_ms: float, memory_gb: float = 1.0) -> RuntimeMonthlyCost:
    cfg = RATES["aws_lambda_arm64"]
    billed_ms = float(max(1, math.ceil(dur_ms)))
    gb_sec = reqs * (billed_ms / 1000.0) * memory_gb

    gross_compute = gb_sec * cfg["gb_sec_usd"]
    gross_req = (reqs / 1_000_000.0) * cfg["req_per_million_usd"]

    net_gb_sec = max(0.0, gb_sec - cfg["free_gb_sec"])
    net_reqs = max(0, reqs - cfg["free_requests"])
    net_compute = net_gb_sec * cfg["gb_sec_usd"]
    net_req = (net_reqs / 1_000_000.0) * cfg["req_per_million_usd"]

    return RuntimeMonthlyCost(
        runtime_id="aws_lambda_arm64_1ms",
        label=f"AWS Lambda ARM64 ({int(memory_gb * 1024)} MB, 1 ms)",
        granularity_ms=1,
        billed_ms_per_request=billed_ms,
        monthly_requests=reqs,
        execution_ms=dur_ms,
        gross_compute_usd=round(gross_compute, 4),
        gross_idle_usd=0.0,
        gross_request_usd=round(gross_req, 4),
        gross_total_usd=round(gross_compute + gross_req, 2),
        net_compute_usd=round(net_compute, 4),
        net_idle_usd=0.0,
        net_request_usd=round(net_req, 4),
        net_total_usd=round(net_compute + net_req, 2),
    )


def calc_azure_functions_fc1(
    reqs: int,
    dur_ms: float,
    memory_mb: int = 512,
    always_ready_instances: int = 0,
) -> RuntimeMonthlyCost:
    """Azure Functions Flex Consumption (FC1) with 1 ms on-demand billing granularity."""
    cfg = RATES["azure_functions_fc1"]
    memory_gb = memory_mb / 1024.0
    billed_ms = float(max(1, math.ceil(dur_ms)))
    gb_sec = reqs * (billed_ms / 1000.0) * memory_gb

    gross_compute = gb_sec * cfg["gb_sec_usd"]
    gross_req = (reqs / 1_000_000.0) * cfg["req_per_million_usd"]

    # Always-ready baseline memory is NOT covered by the free grant
    always_ready_idle = (
        always_ready_instances * memory_gb * SECONDS_PER_MONTH * cfg["always_ready_gb_sec_usd"]
    )

    net_gb_sec = max(0.0, gb_sec - cfg["free_gb_sec"])
    net_reqs = max(0, reqs - cfg["free_requests"])
    net_compute = net_gb_sec * cfg["gb_sec_usd"]
    net_req = (net_reqs / 1_000_000.0) * cfg["req_per_million_usd"]

    rid = f"azure_functions_fc1_1ms_{memory_mb}mb"
    return RuntimeMonthlyCost(
        runtime_id=rid,
        label=f"Azure Functions Flex FC1 ({memory_mb} MB, 1 ms)",
        granularity_ms=1,
        billed_ms_per_request=billed_ms,
        monthly_requests=reqs,
        execution_ms=dur_ms,
        gross_compute_usd=round(gross_compute, 4),
        gross_idle_usd=round(always_ready_idle, 4),
        gross_request_usd=round(gross_req, 4),
        gross_total_usd=round(gross_compute + always_ready_idle + gross_req, 2),
        net_compute_usd=round(net_compute, 4),
        net_idle_usd=round(always_ready_idle, 4),
        net_request_usd=round(net_req, 4),
        net_total_usd=round(net_compute + always_ready_idle + net_req, 2),
    )


def calc_gcp_cloud_run(reqs: int, dur_ms: float, concurrency: int = 1) -> RuntimeMonthlyCost:
    """Google Cloud Run Request-Based billing (100 ms rounding floor)."""
    cfg = RATES["gcp_cloud_run"]
    billed_ms_slot = float(max(100, math.ceil(dur_ms / 100.0) * 100))
    if concurrency <= 1:
        eff_ms = billed_ms_slot
    else:
        eff_ms = max(dur_ms / concurrency, 100.0 / concurrency) if dur_ms < 100.0 else (dur_ms / concurrency)

    inst_sec = reqs * (eff_ms / 1000.0)
    vcpu_sec = inst_sec * cfg["vcpu"]
    gib_sec = inst_sec * cfg["gib"]

    gross_compute = vcpu_sec * cfg["vcpu_sec_usd"] + gib_sec * cfg["gib_sec_usd"]
    gross_req = (reqs / 1_000_000.0) * cfg["req_per_million_usd"]

    net_vcpu = max(0.0, vcpu_sec - cfg["free_vcpu_sec"])
    net_gib = max(0.0, gib_sec - cfg["free_gib_sec"])
    net_reqs = max(0, reqs - cfg["free_requests"])
    net_compute = net_vcpu * cfg["vcpu_sec_usd"] + net_gib * cfg["gib_sec_usd"]
    net_req = (net_reqs / 1_000_000.0) * cfg["req_per_million_usd"]

    return RuntimeMonthlyCost(
        runtime_id=f"gcp_cloud_run_100ms_c{concurrency}",
        label=f"Google Cloud Run (1 vCPU/1 GiB, 100 ms, c={concurrency})",
        granularity_ms=100,
        billed_ms_per_request=eff_ms,
        monthly_requests=reqs,
        execution_ms=dur_ms,
        gross_compute_usd=round(gross_compute, 4),
        gross_idle_usd=0.0,
        gross_request_usd=round(gross_req, 4),
        gross_total_usd=round(gross_compute + gross_req, 2),
        net_compute_usd=round(net_compute, 4),
        net_idle_usd=0.0,
        net_request_usd=round(net_req, 4),
        net_total_usd=round(net_compute + net_req, 2),
    )


def calc_azure_container_apps(
    reqs: int,
    dur_ms: float,
    min_replicas: int = 1,
    concurrency: int = 1,
) -> RuntimeMonthlyCost:
    """Azure Container Apps Consumption (1 s billing granularity + non-discounted idle memory).

    When min_replicas >= 1, the warm floor replica runs 730 hr/mo (2,628,000 s). Any seconds not
    spent actively serving requests incur idle vCPU ($0.000003/vCPU-s) AND non-discounted idle
    memory ($0.000003/GiB-s).
    """
    cfg = RATES["azure_container_apps"]
    billed_ms_slot = float(max(1000, math.ceil(dur_ms / 1000.0) * 1000))
    eff_ms = billed_ms_slot if concurrency <= 1 else max(dur_ms / concurrency, 1000.0 / concurrency)

    active_sec = reqs * (eff_ms / 1000.0)
    warm_floor_sec = min_replicas * SECONDS_PER_MONTH
    idle_sec = max(0.0, warm_floor_sec - active_sec) if min_replicas > 0 else 0.0

    active_vcpu_sec = active_sec * cfg["vcpu"]
    active_gib_sec = active_sec * cfg["gib"]
    idle_vcpu_sec = idle_sec * cfg["vcpu"]
    idle_gib_sec = idle_sec * cfg["gib"]

    gross_active = (
        active_vcpu_sec * cfg["active_vcpu_sec_usd"] + active_gib_sec * cfg["gib_sec_usd"]
    )
    idle_vcpu_usd = idle_vcpu_sec * cfg["idle_vcpu_sec_usd"]
    idle_ram_usd = idle_gib_sec * cfg["gib_sec_usd"]  # Non-discounted!
    gross_idle = idle_vcpu_usd + idle_ram_usd
    gross_req = (reqs / 1_000_000.0) * cfg["req_per_million_usd"]

    # Free grant applies first to active vCPU-s/GiB-s, then remaining grant covers idle
    rem_free_vcpu = max(0.0, cfg["free_vcpu_sec"] - active_vcpu_sec)
    net_active_vcpu = max(0.0, active_vcpu_sec - cfg["free_vcpu_sec"])
    net_idle_vcpu = max(0.0, idle_vcpu_sec - rem_free_vcpu)

    rem_free_gib = max(0.0, cfg["free_gib_sec"] - active_gib_sec)
    net_active_gib = max(0.0, active_gib_sec - cfg["free_gib_sec"])
    net_idle_gib = max(0.0, idle_gib_sec - rem_free_gib)

    net_reqs = max(0, reqs - cfg["free_requests"])

    net_active = net_active_vcpu * cfg["active_vcpu_sec_usd"] + net_active_gib * cfg["gib_sec_usd"]
    net_idle = net_idle_vcpu * cfg["idle_vcpu_sec_usd"] + net_idle_gib * cfg["gib_sec_usd"]
    net_req = (net_reqs / 1_000_000.0) * cfg["req_per_million_usd"]

    return RuntimeMonthlyCost(
        runtime_id=f"azure_container_apps_1s_min{min_replicas}_c{concurrency}",
        label=f"Azure Container Apps (0.5 vCPU/1 GiB, 1 s, minReplicas={min_replicas})",
        granularity_ms=1000,
        billed_ms_per_request=eff_ms,
        monthly_requests=reqs,
        execution_ms=dur_ms,
        gross_compute_usd=round(gross_active, 4),
        gross_idle_usd=round(gross_idle, 4),
        gross_request_usd=round(gross_req, 4),
        gross_total_usd=round(gross_active + gross_idle + gross_req, 2),
        net_compute_usd=round(net_active, 4),
        net_idle_usd=round(net_idle, 4),
        net_request_usd=round(net_req, 4),
        net_total_usd=round(net_active + net_idle + net_req, 2),
        idle_ram_usd=round(idle_ram_usd, 4),
        idle_vcpu_usd=round(idle_vcpu_usd, 4),
    )


def compute_speedup_comparison(
    slow_ms: float,
    fast_ms: float,
    reqs: int,
) -> dict[str, Any]:
    """Compare monthly compute & total savings for a slow_ms -> fast_ms hot-path port."""
    runtimes = [
        ("aws_lambda_arm64_1ms", lambda ms: calc_aws_lambda_arm64(reqs, ms)),
        ("azure_functions_fc1_1ms_512mb", lambda ms: calc_azure_functions_fc1(reqs, ms, memory_mb=512)),
        ("azure_functions_fc1_1ms_2048mb", lambda ms: calc_azure_functions_fc1(reqs, ms, memory_mb=2048)),
        ("gcp_cloud_run_100ms_c1", lambda ms: calc_gcp_cloud_run(reqs, ms, concurrency=1)),
        ("gcp_cloud_run_100ms_c10", lambda ms: calc_gcp_cloud_run(reqs, ms, concurrency=10)),
        ("azure_container_apps_1s_min1", lambda ms: calc_azure_container_apps(reqs, ms, min_replicas=1, concurrency=1)),
        ("azure_container_apps_1s_min0", lambda ms: calc_azure_container_apps(reqs, ms, min_replicas=0, concurrency=1)),
    ]
    out: dict[str, Any] = {}
    for key, fn in runtimes:
        slow = fn(slow_ms)
        fast = fn(fast_ms)
        comp_saved = slow.gross_compute_usd - fast.gross_compute_usd
        comp_pct = round((comp_saved / slow.gross_compute_usd) * 100.0, 1) if slow.gross_compute_usd > 0 else 0.0
        tot_saved = round(slow.gross_total_usd - fast.gross_total_usd, 2)
        tot_pct = round((tot_saved / slow.gross_total_usd) * 100.0, 1) if slow.gross_total_usd > 0 else 0.0
        net_saved = round(slow.net_total_usd - fast.net_total_usd, 2)
        out[key] = {
            "label": slow.label,
            "granularity_ms": slow.granularity_ms,
            "slow_billed_ms": slow.billed_ms_per_request,
            "fast_billed_ms": fast.billed_ms_per_request,
            "slow_gross_total_usd": slow.gross_total_usd,
            "fast_gross_total_usd": fast.gross_total_usd,
            "gross_compute_savings_usd": round(comp_saved, 2),
            "gross_compute_savings_pct": comp_pct,
            "gross_total_savings_usd": tot_saved,
            "gross_total_savings_pct": tot_pct,
            "slow_net_total_usd": slow.net_total_usd,
            "fast_net_total_usd": fast.net_total_usd,
            "net_total_savings_usd": net_saved,
            "slow_gross_idle_usd": round(slow.gross_idle_usd, 2),
            "idle_ram_usd": round(slow.idle_ram_usd, 2),
        }
    return out


def build_receipt() -> dict[str, Any]:
    """Generate the full 4-runtime x 4-latency x 4-volume receipt JSON."""
    matrix: list[dict[str, Any]] = []
    for reqs in VOLUME_TIERS:
        tier_latencies: dict[str, Any] = {}
        for ms in LATENCIES_MS:
            tier_latencies[f"{ms}ms"] = {
                "aws_lambda_arm64_1ms": asdict(calc_aws_lambda_arm64(reqs, ms)),
                "azure_functions_fc1_1ms_512mb": asdict(calc_azure_functions_fc1(reqs, ms, memory_mb=512)),
                "azure_functions_fc1_1ms_2048mb": asdict(calc_azure_functions_fc1(reqs, ms, memory_mb=2048)),
                "gcp_cloud_run_100ms_c1": asdict(calc_gcp_cloud_run(reqs, ms, concurrency=1)),
                "gcp_cloud_run_100ms_c10": asdict(calc_gcp_cloud_run(reqs, ms, concurrency=10)),
                "azure_container_apps_1s_min1": asdict(calc_azure_container_apps(reqs, ms, min_replicas=1, concurrency=1)),
                "azure_container_apps_1s_min0": asdict(calc_azure_container_apps(reqs, ms, min_replicas=0, concurrency=1)),
                "azure_app_service_b1_linux_usd": RATES["azure_app_service_b1"]["linux_monthly_usd"],
                "azure_app_service_b1_windows_usd": RATES["azure_app_service_b1"]["windows_monthly_usd"],
            }
        matrix.append(
            {
                "monthly_requests": reqs,
                "latencies": tier_latencies,
                "speedup_50ms_to_5ms": compute_speedup_comparison(50.0, 5.0, reqs),
                "speedup_120ms_to_5ms": compute_speedup_comparison(120.0, 5.0, reqs),
            }
        )

    # Pure idle floor math for ACA minReplicas=1 (0 requests/mo, 730 hr = 2,628,000 s)
    aca_zero_traffic_05 = calc_azure_container_apps(0, 5.0, min_replicas=1, concurrency=1)
    b1_linux = RATES["azure_app_service_b1"]["linux_monthly_usd"]
    b1_windows = RATES["azure_app_service_b1"]["windows_monthly_usd"]

    return {
        "schema_version": "2.0",
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "poc_run_cost_usd": 0.0,
        "rates_usd": RATES,
        "month_basis_hours": HOURS_PER_MONTH,
        "month_basis_seconds": SECONDS_PER_MONTH,
        "latencies_ms": list(LATENCIES_MS),
        "volume_tiers": list(VOLUME_TIERS),
        "idle_tax_receipts": {
            "aca_min1_05vcpu_1gib_zero_traffic": {
                "idle_vcpu_usd": round(aca_zero_traffic_05.idle_vcpu_usd, 2),
                "idle_ram_usd": round(aca_zero_traffic_05.idle_ram_usd, 2),
                "gross_idle_total_usd": aca_zero_traffic_05.gross_total_usd,
                "net_idle_total_usd_after_free_grant": aca_zero_traffic_05.net_total_usd,
                "ram_share_of_idle_bill_pct": round(
                    (aca_zero_traffic_05.idle_ram_usd / aca_zero_traffic_05.gross_idle_usd) * 100.0, 1
                ),
            },
            "app_service_b1_always_on_range_usd": [b1_linux, b1_windows],
            "fc1_scale_to_zero_idle_usd": 0.0,
            "lambda_scale_to_zero_idle_usd": 0.0,
            "cloud_run_min0_idle_usd": 0.0,
        },
        "headline_10m_50ms_to_5ms": compute_speedup_comparison(50.0, 5.0, 10_000_000),
        "headline_10m_120ms_to_5ms": compute_speedup_comparison(120.0, 5.0, 10_000_000),
        "matrix": matrix,
    }


def write_receipt(output_path: Path = OUTPUT_PATH) -> dict[str, Any]:
    receipt = build_receipt()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def main() -> None:
    receipt = write_receipt()
    print("Four-Runtime Serverless Granularity Receipt ($0.00 Offline Replay)")
    print("=" * 78)
    print(f"Written: {OUTPUT_PATH}")
    print("\n10M Calls/Mo — 10x Hot-Path Speedup (50 ms -> 5 ms, Gross Monthly Bill):")
    for key in (
        "aws_lambda_arm64_1ms",
        "azure_functions_fc1_1ms_512mb",
        "azure_functions_fc1_1ms_2048mb",
        "gcp_cloud_run_100ms_c1",
        "azure_container_apps_1s_min1",
    ):
        row = receipt["headline_10m_50ms_to_5ms"][key]
        print(
            f"  {row['label']:<55} | ${row['slow_gross_total_usd']:>6.2f} -> ${row['fast_gross_total_usd']:>6.2f} "
            f"| compute saved: {row['gross_compute_savings_pct']:>5.1f}% (${row['gross_total_savings_usd']:>5.2f})"
        )
    idle = receipt["idle_tax_receipts"]["aca_min1_05vcpu_1gib_zero_traffic"]
    print(
        f"\nACA minReplicas=1 Idle Floor (0.5 vCPU / 1 GiB, 0 req/mo): "
        f"${idle['gross_idle_total_usd']:.2f}/mo "
        f"(${idle['idle_ram_usd']:.2f} non-discounted RAM [{idle['ram_share_of_idle_bill_pct']}%] + "
        f"${idle['idle_vcpu_usd']:.2f} idle vCPU) vs. App Service B1 $13.14-$54.75/mo"
    )


if __name__ == "__main__":
    main()
