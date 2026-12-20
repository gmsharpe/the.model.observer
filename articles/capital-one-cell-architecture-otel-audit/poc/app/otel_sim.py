#!/usr/bin/env python3
"""Experiment 2: OpenTelemetry (OTel) Topology & Cross-AZ FinOps Simulator.

Sweeps regional traffic from 10 to 25,000 RPS across three OpenTelemetry
collection topologies (plus an unfiltered direct reference baseline) and
normalizes monthly total cost of ownership across two divergent observability
billing regimes:

Topologies compared:
    - ``edge_head_sampled_ottl``: Node DaemonSet running local OTTL health-check
      drops + 5% head sampling ($0 cross-AZ gateway hop, $0 central collector).
    - ``per_cell_local_tail``: Cell-local stateful tail-sampling pool keeping
      raw spans inside each cell boundary (preserves cell failure isolation).
    - ``centralized_2tier_gateway``: Capital One Dec 8 pattern — host/sidecar
      collectors -> Tier-1 loadbalancing router (traceID hash) -> Tier-2
      stateful tailsamplingprocessor across a central VPC/AZ boundary.
    - ``unfiltered_direct_otlp``: Reference baseline sending 100% of post-OTTL
      spans straight to the backend without sampling (isolates tail-sampling ROI).

Backends normalized (2026 official list pricing):
    - **Grafana Cloud Pro**: $19/mo + $0.05/GB processed + $0.40/GB written (50 GB free).
    - **Datadog APM Pro**: $31/host/mo + $15/host/mo Infra Pro (150 GB ingested &
      1M indexed spans/host included; overages $0.10/GB ingested, $1.70/1M indexed).
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

# Workload telemetry parameters (anchored to SPECIFICATION.md & research_report.md)
RPS_TIERS: list[dict[str, int]] = [
    {"rps": 10, "tenants": 10},
    {"rps": 50, "tenants": 50},
    {"rps": 250, "tenants": 150},
    {"rps": 1000, "tenants": 500},
    {"rps": 5000, "tenants": 1500},
    {"rps": 25000, "tenants": 5000},
]

SPANS_PER_REQUEST = 12
KB_PER_SPAN = 1.0
SECONDS_PER_MONTH = 30.0 * 86_400.0        # 2,592,000 sec/month
HOURS_PER_MONTH = 730.0
ERROR_SLOW_TAIL_RATE = 0.015               # 1.5% error/slow traces kept 100% by tail sampling
HEALTHY_BASELINE_TAIL_KEEP = 0.020         # 2.0% healthy baseline retained alongside errors
TAIL_TOTAL_KEEP_RATE = ERROR_SLOW_TAIL_RATE + HEALTHY_BASELINE_TAIL_KEEP  # 3.5% total
EDGE_OTTL_DROP_RATE = 0.20                 # Local OTTL drops 20% noisy health-check spans
EDGE_HEAD_SAMPLE_RATE = 0.05               # 5% probabilistic head sample on remaining 80% -> 4.0%
DECISION_WAIT_SECONDS = 10.0               # Stateful RAM buffer window in tailsamplingprocessor

# Official 2026 AWS US East (us-east-1) collector & network list rates
CROSS_AZ_USD_PER_GB = 0.02                 # $0.01 out + $0.01 in
NLB_FIXED_MONTHLY_USD = 0.0225 * HOURS_PER_MONTH    # $16.43 / mo
NLB_PER_NLCU_HR_USD = 0.006                # 1 NLCU handles ~1 GB/hr processed bytes
C7G_XLARGE_MONTHLY_USD = 0.145 * HOURS_PER_MONTH    # $105.85 / mo (4 vCPU, 8 GiB RAM)
R7G_XLARGE_MONTHLY_USD = 0.214 * HOURS_PER_MONTH    # $156.22 / mo (4 vCPU, 32 GiB RAM)
SIDECAR_RAM_OVERHEAD_USD_PER_HOST = 9.50   # Per-pod sidecar CPU/RAM duplication vs node DaemonSet

# Official 2026 Observability Backend List Pricing
GRAFANA_BASE_MONTHLY_USD = 19.00
GRAFANA_FREE_GB = 50.0
GRAFANA_PROCESSED_USD_PER_GB = 0.05
GRAFANA_WRITTEN_USD_PER_GB = 0.40

DATADOG_APM_HOST_MONTHLY_USD = 31.00
DATADOG_INFRA_HOST_MONTHLY_USD = 15.00
DATADOG_INCLUDED_INGEST_GB_PER_HOST = 150.0
DATADOG_INCLUDED_INDEXED_MILLIONS_PER_HOST = 1.0
DATADOG_INGEST_OVERAGE_USD_PER_GB = 0.10
DATADOG_INDEXED_OVERAGE_USD_PER_MILLION = 1.70


@dataclass(frozen=True)
class OtelTopologySpec:
    """Configuration descriptor for an OpenTelemetry collection topology."""

    key: str
    label: str
    error_capture_pct: float
    centralized_pii_boundary: bool
    preserves_cell_isolation: bool


OTEL_TOPOLOGIES: dict[str, OtelTopologySpec] = {
    "edge_head_sampled_ottl": OtelTopologySpec(
        key="edge_head_sampled_ottl",
        label="Edge Head-Sampled OTTL",
        error_capture_pct=5.0,
        centralized_pii_boundary=False,
        preserves_cell_isolation=True,
    ),
    "per_cell_local_tail": OtelTopologySpec(
        key="per_cell_local_tail",
        label="Cell-Local Tail Sampling",
        error_capture_pct=100.0,
        centralized_pii_boundary=False,
        preserves_cell_isolation=True,
    ),
    "centralized_2tier_gateway": OtelTopologySpec(
        key="centralized_2tier_gateway",
        label="Centralized 2-Tier OTel Gateway",
        error_capture_pct=100.0,
        centralized_pii_boundary=True,
        preserves_cell_isolation=False,
    ),
    "unfiltered_direct_otlp": OtelTopologySpec(
        key="unfiltered_direct_otlp",
        label="Unfiltered Direct OTLP (Baseline)",
        error_capture_pct=100.0,
        centralized_pii_boundary=False,
        preserves_cell_isolation=True,
    ),
}


def compute_raw_telemetry_volume(rps: int) -> dict[str, float]:
    """Compute raw span throughput, daily GB, monthly GB, and stateful RAM buffer.

    Args:
        rps: Sustained regional request rate (requests per second).

    Returns:
        Dictionary of raw volume metrics using 12 spans/req and 1.0 KB/span.
    """
    spans_per_sec = rps * SPANS_PER_REQUEST
    mb_per_sec = (spans_per_sec * KB_PER_SPAN) / 1_000.0
    gb_per_day = (mb_per_sec * 86_400.0) / 1_000.0
    gb_per_month = (mb_per_sec * SECONDS_PER_MONTH) / 1_000.0
    millions_spans_per_month = (spans_per_sec * SECONDS_PER_MONTH) / 1_000_000.0
    # Stateful Go collector memory = raw bytes held over decision_wait * 3.0x Go heap/index factor
    stateful_ram_gb = ((mb_per_sec * DECISION_WAIT_SECONDS) / 1_000.0) * 3.0
    return {
        "spans_per_sec": spans_per_sec,
        "mb_per_sec": round(mb_per_sec, 3),
        "raw_gb_per_day": round(gb_per_day, 2),
        "raw_gb_per_month": round(gb_per_month, 2),
        "raw_millions_spans_per_month": round(millions_spans_per_month, 2),
        "stateful_buffer_ram_gb": round(stateful_ram_gb, 3),
    }


def price_grafana_cloud_pro(kept_gb_month: float) -> dict[str, float]:
    """Price monthly trace ingestion on Grafana Cloud Pro (volume-billed model).

    Args:
        kept_gb_month: Monthly GB of traces exported to Grafana Cloud Tempo.

    Returns:
        Breakdown of base plan, processed fee, written fee, and total USD/month.
    """
    billable_gb = max(0.0, kept_gb_month - GRAFANA_FREE_GB)
    processed_usd = billable_gb * GRAFANA_PROCESSED_USD_PER_GB
    written_usd = billable_gb * GRAFANA_WRITTEN_USD_PER_GB
    total_usd = GRAFANA_BASE_MONTHLY_USD + processed_usd + written_usd
    return {
        "base_plan_usd": GRAFANA_BASE_MONTHLY_USD,
        "billable_gb": round(billable_gb, 2),
        "processed_usd": round(processed_usd, 2),
        "written_usd": round(written_usd, 2),
        "total_backend_usd": round(total_usd, 2),
    }


def price_datadog_apm_pro(
    hosts: int,
    kept_gb_month: float,
    kept_millions_spans_month: float,
    indexed_fraction: float = 1.0,
) -> dict[str, float]:
    """Price monthly trace ingestion on Datadog APM Pro (host-bundled + overages).

    Args:
        hosts: Number of monitored compute hosts in the fleet.
        kept_gb_month: Monthly GB of spans shipped into Datadog APM.
        kept_millions_spans_month: Monthly millions of spans shipped into Datadog.
        indexed_fraction: Fraction of shipped spans retained as indexed spans.

    Returns:
        Breakdown of host fees, ingest overage, indexed overage, and total USD/month.
    """
    host_fee_usd = hosts * (DATADOG_APM_HOST_MONTHLY_USD + DATADOG_INFRA_HOST_MONTHLY_USD)
    # Each paid APM host bundles 150 GB/mo ingested before $0.10/GB overage kicks in
    included_gb = hosts * DATADOG_INCLUDED_INGEST_GB_PER_HOST
    overage_gb = max(0.0, kept_gb_month - included_gb)
    ingest_overage_usd = overage_gb * DATADOG_INGEST_OVERAGE_USD_PER_GB
    # Each paid APM host also bundles 1M indexed spans/mo before $1.70/1M overage
    indexed_millions = kept_millions_spans_month * indexed_fraction
    included_indexed_m = hosts * DATADOG_INCLUDED_INDEXED_MILLIONS_PER_HOST
    overage_indexed_m = max(0.0, indexed_millions - included_indexed_m)
    indexed_overage_usd = overage_indexed_m * DATADOG_INDEXED_OVERAGE_USD_PER_MILLION
    total_usd = host_fee_usd + ingest_overage_usd + indexed_overage_usd
    return {
        "hosts": hosts,
        "host_base_fee_usd": round(host_fee_usd, 2),
        "included_ingest_gb": round(included_gb, 1),
        "ingest_overage_gb": round(overage_gb, 2),
        "ingest_overage_usd": round(ingest_overage_usd, 2),
        "indexed_overage_millions": round(overage_indexed_m, 2),
        "indexed_overage_usd": round(indexed_overage_usd, 2),
        "total_backend_usd": round(total_usd, 2),
    }


def simulate_error_storm_shared_fate(
    topology_key: str,
    cell_count: int,
    storm_multiplier: float = 5.0,
) -> dict[str, float]:
    """Compute span drop rates on healthy cells during an error storm burst.

    Args:
        topology_key: Telemetry topology identifier (`OTEL_TOPOLOGIES` key).
        cell_count: Number of isolated compute cells feeding the collector tier.
        storm_multiplier: Burst multiplier on incoming telemetry volume (`5.0` = 5x).

    Returns:
        Dictionary with healthy-cell span drop %, storm-cell drop %, and shared-fate flag.
    """
    if topology_key in ("edge_head_sampled_ottl", "unfiltered_direct_otlp"):
        return {"storm_multiplier": storm_multiplier, "healthy_cell_span_drop_pct": 0.0,
                "storm_cell_span_drop_pct": 0.0, "shared_fate_triggered": False}
    steady_headroom_cap = 1.30  # Collectors provisioned with 30% steady-state RAM headroom
    if topology_key == "per_cell_local_tail":
        # Storm stays strictly inside the affected cell; healthy cells keep 0.0% drops
        local_drop = max(0.0, (storm_multiplier - steady_headroom_cap) / storm_multiplier) * 100.0
        return {"storm_multiplier": storm_multiplier, "healthy_cell_span_drop_pct": 0.0,
                "storm_cell_span_drop_pct": round(local_drop, 2), "shared_fate_triggered": False}
    # Centralized 2-Tier ring: 5x regional burst sheds (5.0 - 1.3) / 5.0 = 74.0% across ALL cells
    multi_drop_pct = max(0.0, (storm_multiplier - steady_headroom_cap) / storm_multiplier) * 100.0
    # Even a single noisy cell storm at 5x overloads a 4-cell shared ring (2.0x -> 35.0% drop)
    single_cell_load = (storm_multiplier + max(0, cell_count - 1)) / max(1, cell_count)
    single_drop_pct = max(0.0, (single_cell_load - steady_headroom_cap) / single_cell_load) * 100.0
    return {
        "storm_multiplier": storm_multiplier,
        "single_cell_storm_healthy_drop_pct": round(single_drop_pct, 2),
        "healthy_cell_span_drop_pct": round(multi_drop_pct, 2),
        "storm_cell_span_drop_pct": round(multi_drop_pct, 2),
        "shared_fate_triggered": multi_drop_pct > 0.0,
    }


def evaluate_otel_topology_at_rps(
    topology_key: str,
    rps: int,
    cell_count: int = 4,
    error_storm_5x: bool = False,
) -> dict[str, Any]:
    """Price and simulate one OpenTelemetry topology at a specific RPS tier.

    Args:
        topology_key: Key in `OTEL_TOPOLOGIES`.
        rps: Sustained regional request rate (requests per second).
        cell_count: Number of compute cells emitting telemetry (`1`, `4`, or `16`).
        error_storm_5x: Break-It-On-Purpose flag simulating a 5x error storm.

    Returns:
        Full telemetry infrastructure, cross-AZ transfer, Grafana, Datadog, and
        error-storm resilience metrics dictionary.
    """
    spec = OTEL_TOPOLOGIES[topology_key]
    vol = compute_raw_telemetry_volume(rps)
    hosts = max(3, math.ceil(rps / 40.0))
    raw_gb = vol["raw_gb_per_month"]
    raw_m_spans = vol["raw_millions_spans_per_month"]

    # Determine collector compute, cross-AZ transfer, NLB, and kept export fraction
    if topology_key == "edge_head_sampled_ottl":
        kept_fraction = (1.0 - EDGE_OTTL_DROP_RATE) * EDGE_HEAD_SAMPLE_RATE  # 4.0%
        cross_az_gb = 0.0
        cross_az_usd = 0.0
        nlb_usd = 0.0
        collector_compute_usd = 0.0
        sidecar_tax_usd = 0.0
        tier1_nodes = 0
        tier2_nodes = 0
        indexed_fraction_dd = 1.0  # All 4% head-sampled spans are indexed

    elif topology_key == "unfiltered_direct_otlp":
        kept_fraction = 1.0 - EDGE_OTTL_DROP_RATE  # 80.0% (only noisy health checks dropped)
        cross_az_gb = 0.0
        cross_az_usd = 0.0
        nlb_usd = 0.0
        collector_compute_usd = 0.0
        sidecar_tax_usd = 0.0
        tier1_nodes = 0
        tier2_nodes = 0
        # Apples-to-apples Datadog retention: server-side retention filters index the exact
        # same 3.5% error+baseline spans as tail sampling (3.5% / 80% = 4.375% of ingested),
        # isolating pure volume-based vs. host-bundled ingestion overage economics.
        indexed_fraction_dd = TAIL_TOTAL_KEEP_RATE / (1.0 - EDGE_OTTL_DROP_RATE)

    elif topology_key == "per_cell_local_tail":
        kept_fraction = TAIL_TOTAL_KEEP_RATE  # 3.5% (100% errors/slow + 2% healthy)
        # Intra-cell collector keeps raw spans inside the cell; ~1/3 cross-AZ intra-cell routing
        cross_az_gb = raw_gb * (1.0 / 3.0)
        cross_az_usd = cross_az_gb * CROSS_AZ_USD_PER_GB
        nlb_usd = cell_count * NLB_FIXED_MONTHLY_USD + (raw_gb / HOURS_PER_MONTH) * NLB_PER_NLCU_HR_USD * HOURS_PER_MONTH
        # Each cell requires at least 2 HA stateful tail-sampling collectors; scales with CPU+RAM
        per_cell_spans_sec = vol["spans_per_sec"] / max(1, cell_count)
        per_cell_ram_gb = vol["stateful_buffer_ram_gb"] / max(1, cell_count)
        # Per Kalman Meth's benchmark: ~25,000 spans/sec per r7g.xlarge w/ +1.0 core tail-sampling tax
        nodes_per_cell = max(2, math.ceil(per_cell_spans_sec / 25_000.0), math.ceil(per_cell_ram_gb / 18.0))
        tier1_nodes = 0
        tier2_nodes = cell_count * nodes_per_cell
        collector_compute_usd = tier2_nodes * R7G_XLARGE_MONTHLY_USD
        sidecar_tax_usd = 0.0  # Uses lightweight node DaemonSet
        indexed_fraction_dd = 1.0

    elif topology_key == "centralized_2tier_gateway":
        kept_fraction = TAIL_TOTAL_KEEP_RATE  # 3.5% (100% errors/slow + 2% healthy)
        # Capital One Dec 8 centralizes filtering/PII scrubbing at the gateway, so 100% of raw
        # spans traverse the cross-AZ/VPC boundary into the Tier-1 -> Tier-2 gateway ring.
        cross_az_gb = raw_gb
        cross_az_usd = cross_az_gb * CROSS_AZ_USD_PER_GB
        # Internal NLB fronting Tier-1 loadbalancing collectors + NLCU byte processing
        nlb_usd = (2 * NLB_FIXED_MONTHLY_USD) + (raw_gb * NLB_PER_NLCU_HR_USD)
        # Tier-1 stateless loadbalancing router (min 3 HA c7g.xlarge across 3 AZs; 60k spans/s/node)
        tier1_nodes = max(3, math.ceil(vol["spans_per_sec"] / 60_000.0))
        # Tier-2 stateful tailsamplingprocessor (min 3 HA r7g.xlarge across 3 AZs;
        # incorporates Kalman Meth's +0.5-1.5 core tail-sampling tax -> ~25k spans/s/node)
        tier2_nodes = max(
            3,
            math.ceil(vol["spans_per_sec"] / 25_000.0),
            math.ceil(vol["stateful_buffer_ram_gb"] / 18.0),
        )
        collector_compute_usd = (
            tier1_nodes * C7G_XLARGE_MONTHLY_USD + tier2_nodes * R7G_XLARGE_MONTHLY_USD
        )
        # Retaining per-pod sidecar collectors adds host RAM/CPU duplication (Yorn counterpoint)
        sidecar_tax_usd = hosts * SIDECAR_RAM_OVERHEAD_USD_PER_HOST
        indexed_fraction_dd = 1.0
    else:
        raise ValueError(f"Unknown OTel topology: {topology_key}")

    kept_gb = raw_gb * kept_fraction
    kept_m_spans = raw_m_spans * kept_fraction
    gateway_infra_usd = collector_compute_usd + cross_az_usd + nlb_usd + sidecar_tax_usd

    grafana = price_grafana_cloud_pro(kept_gb)
    datadog = price_datadog_apm_pro(hosts, kept_gb, kept_m_spans, indexed_fraction=indexed_fraction_dd)

    storm_metrics = simulate_error_storm_shared_fate(
        topology_key,
        cell_count=cell_count,
        storm_multiplier=5.0 if error_storm_5x else 1.0,
    )
    # Always include the 5x storm stress metric as a named field for comparison tables
    storm_5x_probe = simulate_error_storm_shared_fate(topology_key, cell_count=cell_count, storm_multiplier=5.0)

    return {
        "topology": topology_key,
        "label": spec.label,
        "rps": rps,
        "cell_count": cell_count,
        "hosts": hosts,
        "raw_gb_per_month": vol["raw_gb_per_month"],
        "raw_gb_per_day": vol["raw_gb_per_day"],
        "kept_fraction_pct": round(kept_fraction * 100.0, 2),
        "kept_gb_per_month": round(kept_gb, 2),
        "error_capture_pct": spec.error_capture_pct,
        "centralized_pii_boundary": spec.centralized_pii_boundary,
        "preserves_cell_isolation": spec.preserves_cell_isolation,
        "tier1_router_nodes": tier1_nodes,
        "tier2_stateful_nodes": tier2_nodes,
        "collector_compute_usd": round(collector_compute_usd, 2),
        "cross_az_transfer_usd": round(cross_az_usd, 2),
        "nlb_processing_usd": round(nlb_usd, 2),
        "sidecar_overhead_usd": round(sidecar_tax_usd, 2),
        "gateway_infra_total_usd": round(gateway_infra_usd, 2),
        "grafana_backend_usd": grafana["total_backend_usd"],
        "grafana_total_monthly_usd": round(gateway_infra_usd + grafana["total_backend_usd"], 2),
        "datadog_backend_usd": datadog["total_backend_usd"],
        "datadog_total_monthly_usd": round(gateway_infra_usd + datadog["total_backend_usd"], 2),
        "datadog_detail": datadog,
        "grafana_detail": grafana,
        "active_storm_drop_pct": storm_metrics["healthy_cell_span_drop_pct"],
        "storm_5x_healthy_cell_drop_pct": storm_5x_probe["healthy_cell_span_drop_pct"],
        "storm_5x_single_cell_healthy_drop_pct": storm_5x_probe.get(
            "single_cell_storm_healthy_drop_pct", storm_5x_probe["healthy_cell_span_drop_pct"]
        ),
        "storm_5x_shared_fate_triggered": storm_5x_probe["shared_fate_triggered"],
    }


def find_tail_sampling_payback_rps(
    backend: str = "grafana",
    max_rps: int = 25000,
) -> dict[str, Any]:
    """Find the exact RPS where Centralized 2-Tier OTel beats Unfiltered Direct OTLP.

    Sweeps integer RPS values to pinpoint the exact break-even crossover between
    paying the centralized gateway fixed + cross-AZ floor vs. shipping unfiltered
    post-OTTL spans straight to Grafana Cloud Pro or Datadog APM Pro.

    Args:
        backend: Target backend billing model (`"grafana"` or `"datadog"`).
        max_rps: Maximum RPS to sweep.

    Returns:
        Dictionary with crossover RPS, raw GB/day, and monthly costs at break-even.
    """
    cost_key = "grafana_total_monthly_usd" if backend == "grafana" else "datadog_total_monthly_usd"
    for rps in range(10, max_rps + 1, 5):
        central = evaluate_otel_topology_at_rps("centralized_2tier_gateway", rps=rps, cell_count=4)
        unfiltered = evaluate_otel_topology_at_rps("unfiltered_direct_otlp", rps=rps, cell_count=4)
        if central[cost_key] < unfiltered[cost_key]:
            return {
                "backend": backend,
                "payback_rps": rps,
                "payback_raw_gb_per_day": central["raw_gb_per_day"],
                "centralized_monthly_usd": central[cost_key],
                "unfiltered_monthly_usd": unfiltered[cost_key],
            }
    return {
        "backend": backend,
        "payback_rps": None,
        "payback_raw_gb_per_day": None,
        "centralized_monthly_usd": None,
        "unfiltered_monthly_usd": None,
    }


def run_otel_finops_suite(
    cell_count: int = 4,
    error_storm_5x: bool = False,
) -> dict[str, Any]:
    """Run the full Experiment 2 OpenTelemetry sweep across all 6 RPS tiers.

    Args:
        cell_count: Default regional cell count used when pricing per-cell local tailing.
        error_storm_5x: When True, activates the 5x error storm perturbation.

    Returns:
        Structured dictionary saved to `poc/outputs/otel_finops_results.json`.
    """
    sweep_rows: list[dict[str, Any]] = []
    for tier in RPS_TIERS:
        rps = tier["rps"]
        row: dict[str, Any] = {
            "rps": rps,
            "tenants": tier["tenants"],
            "raw_volume": compute_raw_telemetry_volume(rps),
            "topologies": {},
        }
        for topo_key in OTEL_TOPOLOGIES:
            row["topologies"][topo_key] = evaluate_otel_topology_at_rps(
                topo_key,
                rps=rps,
                cell_count=cell_count,
                error_storm_5x=error_storm_5x,
            )
        sweep_rows.append(row)

    grafana_payback = find_tail_sampling_payback_rps("grafana")
    datadog_payback = find_tail_sampling_payback_rps("datadog")

    # Also find crossover where Centralized 2-Tier beats 4-Cell Local Tail on Grafana
    local_vs_central_4cell_rps: int | None = None
    for rps in range(50, 25001, 50):
        c_cost = evaluate_otel_topology_at_rps("centralized_2tier_gateway", rps=rps, cell_count=4)[
            "grafana_total_monthly_usd"
        ]
        l_cost = evaluate_otel_topology_at_rps("per_cell_local_tail", rps=rps, cell_count=4)[
            "grafana_total_monthly_usd"
        ]
        if l_cost < c_cost:
            local_vs_central_4cell_rps = rps
            break

    return {
        "cell_count_reference": cell_count,
        "error_storm_5x_perturbation": error_storm_5x,
        "constants": {
            "spans_per_request": SPANS_PER_REQUEST,
            "kb_per_span": KB_PER_SPAN,
            "error_slow_tail_rate": ERROR_SLOW_TAIL_RATE,
            "decision_wait_seconds": DECISION_WAIT_SECONDS,
            "cross_az_usd_per_gb": CROSS_AZ_USD_PER_GB,
        },
        "payback_crossovers": {
            "grafana_cloud_pro_vs_unfiltered": grafana_payback,
            "datadog_apm_pro_vs_unfiltered": datadog_payback,
            "per_cell_local_tail_beats_central_4cell_rps": local_vs_central_4cell_rps,
        },
        "rps_sweep": sweep_rows,
    }


if __name__ == "__main__":
    import json

    print(json.dumps(run_otel_finops_suite(), indent=2))
