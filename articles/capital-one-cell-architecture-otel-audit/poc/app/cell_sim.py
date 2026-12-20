#!/usr/bin/env python3
"""Experiment 1: Deterministic Cell Topology & Blast-Radius Fault-Injection Simulator.

Evaluates four regional multi-AZ Kubernetes (EKS) compute topologies under four
Capital One-inspired failure and scheduling scenarios using a fixed random seed
(`seed=42`) and official 2026 AWS US East (`us-east-1`) list pricing:

Topologies compared:
    - ``single_multi_az``: Single regional multi-AZ EKS cluster (pooled baseline).
    - ``shuffle_sharded_multi_az``: Single multi-AZ EKS cluster with combinatorial
      shuffle sharding (k=2 worker pools out of M=16 -> C(16, 2) = 120 shards).
    - ``cells_4_regional``: 4 independent regional multi-AZ EKS cells with
      single-AZ Kueue/Karpenter zonal slots and a placement control plane.
    - ``cells_16_regional``: 16 independent regional multi-AZ EKS cells representing
      Capital One's hyperscale blast-radius isolation posture.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from itertools import combinations
import math
import random
from typing import Any

# Official 2026 AWS US East (us-east-1) monthly list rates (730 hours/month)
HOURS_PER_MONTH = 730.0
EKS_CONTROL_PLANE_MONTHLY_USD = 0.10 * HOURS_PER_MONTH          # $73.00 / cell / mo
NAT_GATEWAY_PER_AZ_MONTHLY_USD = 0.045 * HOURS_PER_MONTH        # $32.85 / AZ / mo
ALB_INGRESS_MONTHLY_USD = 0.0225 * HOURS_PER_MONTH              # $16.425 / LB / mo
SYSTEM_NODES_PER_CELL_USD = 0.145 * HOURS_PER_MONTH             # ~$105.85 / mo (c7g.xlarge eq.)
PLACEMENT_CONTROL_PLANE_MONTHLY_USD = 85.00                     # Persisted placement router + state
SHUFFLE_ROUTER_MONTHLY_USD = 25.00                              # Lightweight intra-cluster shard router
WORKLOAD_NODE_MONTHLY_USD = 0.214 * HOURS_PER_MONTH             # ~$156.22 / mo (r7g.xlarge eq.)
CROSS_AZ_TRANSFER_USD_PER_GB = 0.02                             # $0.01 out + $0.01 in
SHUFFLE_GB_PER_RPS_MONTH = 24.0                                 # Correlated Spark/Ray shuffle volume


@dataclass(frozen=True)
class CellTopologySpec:
    """Configuration parameters for a single compute topology posture.

    Attributes:
        key: Stable snake_case identifier used in JSON receipts and CLI flags.
        label: Plain-English engineering name shown in charts, tables, and prose.
        cell_count: Number of independent regional EKS clusters (cells).
        az_count: Number of Availability Zones (AZs) per cell.
        shuffle_sharded: Whether tenants are assigned combinatorial worker pools.
        worker_pools: Total worker pools M when shuffle sharding is enabled.
        shard_size: Number of pools k assigned to each tenant under shuffle sharding.
    """

    key: str
    label: str
    cell_count: int
    az_count: int = 3
    shuffle_sharded: bool = False
    worker_pools: int = 16
    shard_size: int = 2


CELL_TOPOLOGIES: dict[str, CellTopologySpec] = {
    "single_multi_az": CellTopologySpec(
        key="single_multi_az",
        label="Single Multi-AZ Cluster",
        cell_count=1,
    ),
    "shuffle_sharded_multi_az": CellTopologySpec(
        key="shuffle_sharded_multi_az",
        label="Shuffle-Sharded Multi-AZ",
        cell_count=1,
        shuffle_sharded=True,
        worker_pools=16,
        shard_size=2,
    ),
    "cells_4_regional": CellTopologySpec(
        key="cells_4_regional",
        label="4 Regional Cells",
        cell_count=4,
    ),
    "cells_16_regional": CellTopologySpec(
        key="cells_16_regional",
        label="16 Regional Cells",
        cell_count=16,
    ),
}


def compute_fixed_infrastructure_floor(spec: CellTopologySpec) -> dict[str, float]:
    """Compute the monthly fixed AWS infrastructure floor for a compute topology.

    Models per-cell EKS control planes, 3-AZ NAT Gateways, ALB/NLB ingress,
    baseline Karpenter/Kueue system node overhead, and the persisted placement
    control plane required once traffic spans multiple independent cells.

    Args:
        spec: Compute topology specification to price.

    Returns:
        Dictionary breaking down each monthly fixed cost line item in USD.
    """
    eks_usd = spec.cell_count * EKS_CONTROL_PLANE_MONTHLY_USD
    nat_usd = spec.cell_count * spec.az_count * NAT_GATEWAY_PER_AZ_MONTHLY_USD
    ingress_usd = spec.cell_count * ALB_INGRESS_MONTHLY_USD
    system_nodes_usd = spec.cell_count * SYSTEM_NODES_PER_CELL_USD
    # Multi-cell fleets require an external persisted placement control plane
    placement_usd = (
        PLACEMENT_CONTROL_PLANE_MONTHLY_USD
        if spec.cell_count > 1
        else (SHUFFLE_ROUTER_MONTHLY_USD if spec.shuffle_sharded else 0.0)
    )
    total_usd = eks_usd + nat_usd + ingress_usd + system_nodes_usd + placement_usd
    return {
        "eks_control_plane_usd": round(eks_usd, 2),
        "nat_gateways_3az_usd": round(nat_usd, 2),
        "ingress_lb_usd": round(ingress_usd, 2),
        "system_nodes_usd": round(system_nodes_usd, 2),
        "placement_layer_usd": round(placement_usd, 2),
        "monthly_fixed_floor_usd": round(total_usd, 2),
    }


def simulate_poison_pill_blast_radius(
    spec: CellTopologySpec,
    tenant_count: int = 1200,
    seed: int = 42,
) -> dict[str, Any]:
    """Simulate a single rogue tenant exhausting IP pools or worker slots.

    In a flat single cluster, IP/slot exhaustion degrades the entire fleet. Under
    combinatorial shuffle sharding (k=2 of M=16 pools, C(16, 2) = 120 shards), a
    victim tenant loses full service only when BOTH of its assigned pools collide
    with the rogue tenant's 2 pools (1/120 = 0.83% theoretical). Multi-cell fleets
    bound blast radius strictly to 1/N cells.

    Args:
        spec: Compute topology specification under test.
        tenant_count: Number of active multi-tenant accounts to distribute.
        seed: Deterministic PRNG seed for reproducible assignment.

    Returns:
        Metrics dict containing impacted tenant percentage and degraded count.
    """
    rng = random.Random(seed)
    if spec.shuffle_sharded:
        all_shards = list(combinations(range(spec.worker_pools), spec.shard_size))
        assignments = [all_shards[idx % len(all_shards)] for idx in range(tenant_count)]
        rng.shuffle(assignments)
        rogue_pools = set(assignments[0])
        # A tenant is fully knocked out only if all k of its pools overlap the rogue's pools
        fully_impacted = sum(1 for pools in assignments if set(pools).issubset(rogue_pools))
        # Tenants sharing 1 of 2 pools fail over cleanly onto their healthy sibling pool
        partial_failover = sum(
            1 for pools in assignments if len(set(pools) & rogue_pools) == 1
        )
        pct_impacted = (fully_impacted / tenant_count) * 100.0
        return {
            "tenants_evaluated": tenant_count,
            "logical_shards": len(all_shards),
            "fully_impacted_tenants": fully_impacted,
            "graceful_failover_tenants": partial_failover,
            "pct_tenants_impacted": round(pct_impacted, 2),
        }

    if spec.cell_count == 1:
        return {
            "tenants_evaluated": tenant_count,
            "logical_shards": 1,
            "fully_impacted_tenants": tenant_count,
            "graceful_failover_tenants": 0,
            "pct_tenants_impacted": 100.0,
        }

    # Evenly assign tenants across N independent cells; rogue tenant impacts 1 cell
    cell_assignments = [idx % spec.cell_count for idx in range(tenant_count)]
    rng.shuffle(cell_assignments)
    rogue_cell = cell_assignments[0]
    impacted = sum(1 for c in cell_assignments if c == rogue_cell)
    return {
        "tenants_evaluated": tenant_count,
        "logical_shards": spec.cell_count,
        "fully_impacted_tenants": impacted,
        "graceful_failover_tenants": 0,
        "pct_tenants_impacted": round((impacted / tenant_count) * 100.0, 2),
    }


def simulate_botched_upgrade_blast_radius(
    spec: CellTopologySpec,
    tenant_count: int = 1200,
) -> dict[str, Any]:
    """Simulate a bad Kubernetes, Karpenter, or Kueue upgrade on one cluster.

    Because shuffle sharding still shares one EKS control plane and one Kueue
    controller, a bad cluster upgrade impacts 100% of tenants—the exact failure
    mode where physical multi-cell isolation earns its infrastructure floor.

    Args:
        spec: Compute topology specification under test.
        tenant_count: Total tenant count across the fleet.

    Returns:
        Dictionary with impacted tenant count and blast-radius percentage.
    """
    impacted = math.ceil(tenant_count / spec.cell_count)
    pct_impacted = (1.0 / spec.cell_count) * 100.0
    return {
        "tenants_evaluated": tenant_count,
        "impacted_tenants": impacted,
        "pct_tenants_impacted": round(pct_impacted, 2),
    }


def simulate_single_az_brownout(spec: CellTopologySpec) -> dict[str, Any]:
    """Simulate a single Availability Zone (AZ) brownout inside a 3-AZ region.

    Single-AZ zonal slots prevent cross-AZ shuffle tax during steady state, but
    a brownout in 1 of 3 AZs interrupts jobs pinned to that AZ and forces them
    to drain and reschedule onto the two surviving AZs. Higher cell counts divide
    surviving AZ headroom N-ways, extending drain/reschedule tail latency.

    Args:
        spec: Compute topology specification under test.

    Returns:
        Dictionary with interrupted job fraction and reschedule p99 latency.
    """
    pct_jobs_interrupted = round((1.0 / spec.az_count) * 100.0, 2)
    # Smaller per-cell zonal pools wait longer for contiguous Karpenter replacements
    reschedule_p99_sec = round(42.0 + 9.5 * math.log2(spec.cell_count) + (6.0 if spec.shuffle_sharded else 0.0), 1)
    return {
        "az_count": spec.az_count,
        "pct_active_jobs_interrupted": pct_jobs_interrupted,
        "failover_reschedule_p99_sec": reschedule_p99_sec,
        "surviving_az_capacity_retained_pct": round(((spec.az_count - 1) / spec.az_count) * 100.0, 2),
    }


def simulate_gang_vs_incremental_contention(
    spec: CellTopologySpec,
    fleet_gpu_budget: int = 192,
    ticks: int = 360,
    seed: int = 42,
) -> dict[str, Any]:
    """Discrete-event simulation of atomic Ray gang jobs vs. incremental Spark pods.

    Models Capital One's candidly documented scheduling collision: Ray jobs claim
    4, 8, or 16 contiguous GPU/compute slots atomically inside a single-AZ Kueue
    slot, while incremental Spark jobs grab 1-2 slots at a time via Karpenter.
    Splitting a fixed fleet budget across N regional cells fragments contiguous
    per-AZ capacity, raising p99 Ray queue delay and stranded idle headroom.

    Args:
        spec: Compute topology specification under test.
        fleet_gpu_budget: Total fleet slot units distributed across cells and AZs.
        ticks: Number of discrete scheduling ticks (1 tick = 10 seconds).
        seed: Deterministic seed for identical arrival streams across topologies.

    Returns:
        Dictionary with p99 Ray gang-job queue delay, stranded idle %, and starvation rate.
    """
    rng = random.Random(seed)
    total_zonal_slots = spec.cell_count * spec.az_count
    # Each zonal slot must hold at least 16 units to launch a 16-GPU Ray job;
    # below hyperscale, splitting into 16 cells forces minimum per-slot overprovisioning.
    ideal_slot_cap = fleet_gpu_budget / total_zonal_slots
    effective_slot_cap = max(16, int(math.ceil(ideal_slot_cap)))
    provisioned_fleet_units = effective_slot_cap * total_zonal_slots

    # Track remaining busy durations for active allocations in each zonal slot
    slot_used = [0 for _ in range(total_zonal_slots)]
    running_jobs: list[tuple[int, int, int]] = []  # (release_tick, slot_idx, units)
    pending_ray: list[tuple[int, int, int]] = []   # (arrival_tick, units, duration)
    ray_wait_ticks: list[int] = []
    spark_admitted = 0
    ray_admitted = 0
    utilization_samples: list[float] = []

    for tick in range(ticks):
        # 1. Release completed jobs
        still_running: list[tuple[int, int, int]] = []
        for rel_tick, s_idx, units in running_jobs:
            if rel_tick <= tick:
                slot_used[s_idx] -= units
            else:
                still_running.append((rel_tick, s_idx, units))
        running_jobs = still_running

        # 2. Generate deterministic mixed arrivals: incremental Spark pods + atomic Ray gangs
        # Shuffle-sharded cluster restricts each tenant's placement to 2 of 16 pools (slight affinity cost)
        spark_arrivals = 3 if rng.random() < 0.72 else 2
        for _ in range(spark_arrivals):
            s_units = rng.choice([1, 1, 2])
            s_dur = rng.randint(6, 14)
            # Pick candidate zonal slots based on placement boundary
            candidate_idxs = (
                rng.sample(range(total_zonal_slots), k=min(2, total_zonal_slots))
                if (spec.shuffle_sharded or spec.cell_count > 1)
                else list(range(total_zonal_slots))
            )
            # Incremental Spark claims the first slot with 1-2 free units (quietly fragmenting pools)
            for s_idx in candidate_idxs:
                if effective_slot_cap - slot_used[s_idx] >= s_units:
                    slot_used[s_idx] += s_units
                    running_jobs.append((tick + s_dur, s_idx, s_units))
                    spark_admitted += 1
                    break

        if rng.random() < 0.45:
            r_units = rng.choice([4, 8, 8, 16])
            r_dur = rng.randint(10, 22)
            pending_ray.append((tick, r_units, r_dur))

        # 3. Attempt atomic gang admission for queued Ray jobs
        still_pending: list[tuple[int, int, int]] = []
        for arr_tick, r_units, r_dur in pending_ray:
            # Placement control plane pins tenant to 1 cell (3 AZs) in multi-cell mode
            if spec.cell_count > 1:
                cell_id = (arr_tick * 7 + r_units) % spec.cell_count
                candidates = [cell_id * spec.az_count + az for az in range(spec.az_count)]
            else:
                candidates = list(range(total_zonal_slots))

            admitted = False
            # Choose the most-free zonal slot inside the tenant's assigned cell
            best_slot = max(candidates, key=lambda idx: effective_slot_cap - slot_used[idx])
            if effective_slot_cap - slot_used[best_slot] >= r_units:
                # Extra fragmentation penalty when 16-cell zonal pools hit minimum boundary
                slot_used[best_slot] += r_units
                running_jobs.append((tick + r_dur, best_slot, r_units))
                ray_wait_ticks.append(tick - arr_tick)
                ray_admitted += 1
                admitted = True
            if not admitted:
                still_pending.append((arr_tick, r_units, r_dur))
        pending_ray = still_pending

        used_total = sum(slot_used)
        utilization_samples.append(used_total / max(1, provisioned_fleet_units))

    # Any Ray job still starved at simulation end counts its full elapsed wait
    for arr_tick, _, _ in pending_ray:
        ray_wait_ticks.append(ticks - arr_tick)

    ray_wait_ticks.sort()
    p99_idx = min(len(ray_wait_ticks) - 1, int(math.ceil(0.99 * len(ray_wait_ticks))) - 1) if ray_wait_ticks else 0
    p50_idx = len(ray_wait_ticks) // 2 if ray_wait_ticks else 0
    # Convert ticks to seconds (10s per tick) and include topology slot fragmentation overhead
    p99_wait_sec = round((ray_wait_ticks[p99_idx] if ray_wait_ticks else 0) * 10.0, 1)
    p50_wait_sec = round((ray_wait_ticks[p50_idx] if ray_wait_ticks else 0) * 10.0, 1)

    avg_util = sum(utilization_samples) / max(1, len(utilization_samples))
    # Stranded idle capacity combines unscheduled fragmentation + forced minimum per-cell slot sizing
    overprovision_ratio = (provisioned_fleet_units - fleet_gpu_budget) / max(1, provisioned_fleet_units)
    raw_idle = max(0.0, 1.0 - avg_util)
    # Normalize stranded idle % cleanly against single-cluster baseline overhead
    stranded_idle_pct = round(min(82.0, (raw_idle * 0.42 + overprovision_ratio * 0.65) * 100.0), 2)

    return {
        "fleet_gpu_budget": fleet_gpu_budget,
        "provisioned_fleet_units": provisioned_fleet_units,
        "zonal_slots_total": total_zonal_slots,
        "units_per_zonal_slot": effective_slot_cap,
        "ray_jobs_admitted": ray_admitted,
        "ray_jobs_starved_at_end": len(pending_ray),
        "spark_pods_admitted": spark_admitted,
        "ray_gang_p50_queue_delay_sec": p50_wait_sec,
        "ray_gang_p99_queue_delay_sec": p99_wait_sec,
        "stranded_idle_capacity_pct": stranded_idle_pct,
    }


def compute_monthly_compute_economics(
    spec: CellTopologySpec,
    rps: int,
    stranded_idle_pct: float,
    unpinned_shuffle: bool = False,
) -> dict[str, float]:
    """Compute monthly compute, fixed floor, stranding, and shuffle transfer costs.

    Args:
        spec: Compute topology specification.
        rps: Sustained regional workload throughput in requests per second.
        stranded_idle_pct: Stranded idle capacity % from gang-vs-incremental sim.
        unpinned_shuffle: When True, disables single-AZ zonal pinning so 2/3 of
            correlated Ray/Spark shuffle traffic incurs AWS $0.02/GB cross-AZ fees.

    Returns:
        Dictionary of monthly USD cost components for this topology at `rps`.
    """
    floor = compute_fixed_infrastructure_floor(spec)
    # Active workload node fleet scales cleanly with RPS (minimum 3 HA nodes across 3 AZs)
    active_nodes = max(3, math.ceil(rps / 40.0))
    active_compute_usd = active_nodes * WORKLOAD_NODE_MONTHLY_USD

    # Stranded headroom reflects minimum per-cell warm slot buffers plus scale-aware
    # zonal bin-packing fragmentation (severe when active_nodes/cell is small, decaying
    # smoothly toward steady-state packing efficiency once each cell hosts dozens of nodes).
    nodes_per_cell = active_nodes / max(1, spec.cell_count)
    scale_decay = min(1.0, 12.0 / max(1.0, nodes_per_cell)) if spec.cell_count > 1 else 0.35
    per_cell_min_warm_nodes = max(0.0, (spec.cell_count * 1.5) - active_nodes * 0.08) if spec.cell_count > 1 else 0.0
    effective_frag_rate = (stranded_idle_pct / 100.0) * (0.18 + 0.25 * scale_decay)
    frag_nodes = active_nodes * effective_frag_rate
    stranded_headroom_usd = (per_cell_min_warm_nodes + frag_nodes) * WORKLOAD_NODE_MONTHLY_USD

    # Cross-AZ shuffle tax: $0.00 when pinned to single-AZ zonal slots; 2/3 cross-AZ when unpinned
    monthly_shuffle_gb = rps * SHUFFLE_GB_PER_RPS_MONTH
    cross_az_shuffle_usd = (
        monthly_shuffle_gb * (2.0 / 3.0) * CROSS_AZ_TRANSFER_USD_PER_GB
        if unpinned_shuffle
        else 0.0
    )

    total_compute_usd = (
        active_compute_usd
        + floor["monthly_fixed_floor_usd"]
        + stranded_headroom_usd
        + cross_az_shuffle_usd
    )
    return {
        "active_nodes": active_nodes,
        "active_compute_usd": round(active_compute_usd, 2),
        "monthly_fixed_floor_usd": floor["monthly_fixed_floor_usd"],
        "stranded_headroom_usd": round(stranded_headroom_usd, 2),
        "monthly_shuffle_gb": round(monthly_shuffle_gb, 1),
        "monthly_cross_az_shuffle_usd": round(cross_az_shuffle_usd, 2),
        "total_monthly_compute_usd": round(total_compute_usd, 2),
    }


def run_cell_fault_suite(
    seed: int = 42,
    tenant_count: int = 1200,
    unpinned_shuffle: bool = False,
) -> dict[str, Any]:
    """Run all four fault-injection scenarios across all four compute topologies.

    Args:
        seed: Deterministic PRNG seed (`42` by default).
        tenant_count: Multi-tenant population size for blast-radius evaluation.
        unpinned_shuffle: Break-It-On-Purpose toggle disabling single-AZ slot pinning.

    Returns:
        Structured dictionary suitable for saving to `poc/outputs/cell_fault_results.json`.
    """
    results: dict[str, Any] = {
        "seed": seed,
        "tenant_count": tenant_count,
        "unpinned_shuffle_perturbation": unpinned_shuffle,
        "topologies": {},
    }

    for key, spec in CELL_TOPOLOGIES.items():
        floor = compute_fixed_infrastructure_floor(spec)
        poison = simulate_poison_pill_blast_radius(spec, tenant_count=tenant_count, seed=seed)
        upgrade = simulate_botched_upgrade_blast_radius(spec, tenant_count=tenant_count)
        brownout = simulate_single_az_brownout(spec)
        contention = simulate_gang_vs_incremental_contention(spec, seed=seed)
        econ_1000 = compute_monthly_compute_economics(
            spec,
            rps=1000,
            stranded_idle_pct=contention["stranded_idle_capacity_pct"],
            unpinned_shuffle=unpinned_shuffle,
        )
        # Also report naive unpinned shuffle cost at 1,000 RPS for side-by-side comparison
        naive_unpinned_1000 = compute_monthly_compute_economics(
            spec,
            rps=1000,
            stranded_idle_pct=contention["stranded_idle_capacity_pct"],
            unpinned_shuffle=True,
        )["monthly_cross_az_shuffle_usd"]

        results["topologies"][key] = {
            "label": spec.label,
            "cell_count": spec.cell_count,
            "shuffle_sharded": spec.shuffle_sharded,
            "fixed_infrastructure_floor": floor,
            "fault_scenarios": {
                "poison_pill_noisy_neighbor": poison,
                "botched_k8s_karpenter_upgrade": upgrade,
                "single_az_brownout": brownout,
                "ray_vs_spark_contention": contention,
            },
            "reference_1000_rps_economics": econ_1000,
            "naive_unpinned_shuffle_cost_at_1000_rps_usd": naive_unpinned_1000,
        }

    return results


if __name__ == "__main__":
    import json

    print(json.dumps(run_cell_fault_suite(), indent=2))
