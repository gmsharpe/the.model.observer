"""Late-2026 published cloud compute & serverless SQL unit-economics models.

Encodes exact vendor billing equations verified in `research/sources.json` for:
- Compute runtimes: Cloudflare Workers Paid, Vercel Fluid Compute (2 GB Standard /
  4 GB Performance), and Google Cloud Run (Request-Based vs. Instance-Based).
- Serverless SQL backends: Neon (Launch/Scale CoW), Amazon Aurora PostgreSQL 17
  Database Branching (`0-ACU` `~15 s` resume), Amazon Aurora DSQL (`$8/1M` DPUs),
  Cloudflare D1 (`$0.001/1M` reads vs. `$1.00/1M` writes), and Turso Developer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Published Late-2026 Compute SKU Rates (USD)
# ---------------------------------------------------------------------------
WORKERS_BASE_MONTHLY_USD = 5.00
WORKERS_INCLUDED_REQUESTS = 10_000_000
WORKERS_INCLUDED_CPU_MS = 30_000_000
WORKERS_EXTRA_REQ_PER_1M_USD = 0.30
WORKERS_EXTRA_CPU_MS_PER_1M_USD = 0.02
WORKERS_ISOLATE_RAM_CAP_MB = 128.0

FLUID_PRO_BASE_MONTHLY_USD = 20.00
FLUID_ACTIVE_CPU_PER_HR_USD = 0.128          # Pauses during upstream SSE / DB network I/O
FLUID_PROV_MEM_PER_GB_HR_USD = 0.0106        # Ticks continuously across union of open requests
FLUID_INVOCATION_PER_1M_USD = 0.60

CLOUD_RUN_REQ_VCPU_PER_SEC_USD = 0.000024    # Request-based: billed while any SSE stream is open
CLOUD_RUN_REQ_GIB_PER_SEC_USD = 0.0000025
CLOUD_RUN_REQ_PER_1M_USD = 0.40
CLOUD_RUN_FREE_REQUESTS = 2_000_000

CLOUD_RUN_INST_VCPU_PER_SEC_USD = 0.000018   # Instance-based: continuous 24/7 floor per min instance
CLOUD_RUN_INST_GIB_PER_SEC_USD = 0.0000020

# ---------------------------------------------------------------------------
# Published Late-2026 Serverless SQL SKU Rates (USD)
# ---------------------------------------------------------------------------
NEON_LAUNCH_CU_HR_USD = 0.106
NEON_SCALE_CU_HR_USD = 0.222
NEON_STORAGE_GB_MO_USD = 0.35
NEON_EXTRA_BRANCH_HR_USD = 0.002             # Extra branches beyond plan allowance
NEON_FREE_BRANCHES = 10

AURORA_PG17_ACU_HR_USD = 0.12                # us-east-2 Serverless v2 ACU-hour baseline
AURORA_PG17_STORAGE_GB_MO_USD = 0.10
AURORA_PG17_COLD_RESUME_S = 15.0             # Measured/documented 0-ACU auto-resume cliff
AURORA_PG17_AUTO_PAUSE_S = 300.0

DSQL_DPU_PER_1M_USD = 8.00                   # us-east-2; 100k free DPUs/mo
DSQL_FREE_DPUS = 100_000
DSQL_STORAGE_GB_MO_USD = 0.33
DSQL_MAX_ROWS_PER_TXN = 3_000
DSQL_MAX_BYTES_PER_TXN = 10 * 1024 * 1024    # 10 MiB hard quota (SQLSTATE 54000)

D1_INCLUDED_ROWS_READ = 25_000_000_000       # Included with $5/mo Workers Paid
D1_INCLUDED_ROWS_WRITTEN = 50_000_000
D1_EXTRA_ROWS_READ_PER_1M_USD = 0.001
D1_EXTRA_ROWS_WRITTEN_PER_1M_USD = 1.00      # 1,000x read/write price asymmetry
D1_MAX_DB_SIZE_GB = 10.0

TURSO_DEV_MONTHLY_USD = 4.99                 # Annual Developer plan ($4.99/mo)
TURSO_DEV_INCLUDED_READS = 2_500_000_000
TURSO_DEV_INCLUDED_WRITES = 25_000_000
TURSO_EXTRA_WRITES_PER_1M_USD = 1.00
TURSO_EXTRA_READS_PER_1M_USD = 0.001


@dataclass(frozen=True)
class ComputeCostBreakdown:
    """Itemized monthly compute cost separating active CPU from idle-wait memory/vCPU taxes."""

    runtime: str
    monthly_sessions: int
    wall_s: float
    active_cpu_ms: float
    concurrency: int
    memory_gb: float
    base_plan_usd: float
    active_cpu_usd: float
    idle_wait_meter_usd: float
    request_fee_usd: float
    total_monthly_usd: float
    marginal_monthly_usd: float

    @property
    def idle_share_pct(self) -> float:
        """Percentage of marginal compute spend consumed strictly by waiting on I/O."""
        if self.marginal_monthly_usd <= 0.0:
            return 0.0
        return round((self.idle_wait_meter_usd / self.marginal_monthly_usd) * 100.0, 2)


def compute_workers_monthly(
    monthly_sessions: int,
    active_cpu_ms: float,
    wall_s: float,
    include_base_plan: bool = True,
) -> ComputeCostBreakdown:
    """Calculate Cloudflare Workers Paid monthly cost for streaming SSE sessions.

    Cloudflare Workers bills strictly on active V8 CPU-ms and request count; network
    I/O wait (`wall_s`) contributes $0.00 to compute billing.

    Args:
        monthly_sessions: Number of streaming agent sessions per month.
        active_cpu_ms: Synchronous JS execution CPU milliseconds per session.
        wall_s: Total open SSE wall-clock duration in seconds (unbilled on Workers).
        include_base_plan: Include the $5/mo Workers Paid base subscription.

    Returns:
        Itemized `ComputeCostBreakdown` showing $0.00 idle-wait tax.
    """
    base = WORKERS_BASE_MONTHLY_USD if include_base_plan else 0.0
    total_cpu_ms = monthly_sessions * active_cpu_ms
    extra_cpu_ms = max(0.0, total_cpu_ms - WORKERS_INCLUDED_CPU_MS)
    extra_reqs = max(0, monthly_sessions - WORKERS_INCLUDED_REQUESTS)

    cpu_usd = (extra_cpu_ms / 1_000_000.0) * WORKERS_EXTRA_CPU_MS_PER_1M_USD
    req_usd = (extra_reqs / 1_000_000.0) * WORKERS_EXTRA_REQ_PER_1M_USD
    marginal = cpu_usd + req_usd
    return ComputeCostBreakdown(
        runtime="Cloudflare Workers Paid",
        monthly_sessions=monthly_sessions,
        wall_s=wall_s,
        active_cpu_ms=active_cpu_ms,
        concurrency=1,
        memory_gb=0.125,
        base_plan_usd=round(base, 4),
        active_cpu_usd=round(cpu_usd, 4),
        idle_wait_meter_usd=0.0,
        request_fee_usd=round(req_usd, 4),
        total_monthly_usd=round(base + marginal, 2),
        marginal_monthly_usd=round(marginal, 4),
    )


def compute_fluid_monthly(
    monthly_sessions: int,
    active_cpu_ms: float,
    wall_s: float,
    concurrency: int = 1,
    memory_gb: float = 2.0,
    include_base_plan: bool = False,
) -> ComputeCostBreakdown:
    """Calculate Vercel Fluid Compute monthly cost splitting Active CPU vs. Provisioned Memory.

    Active CPU (`$0.128/CPU-hr`) pauses while awaiting upstream LLM tokens, but
    Provisioned Memory (`$0.0106/GB-hr`) ticks continuously across `wall_s / concurrency`.

    Args:
        monthly_sessions: Number of streaming agent sessions per month.
        active_cpu_ms: Synchronous JS CPU time per session in milliseconds.
        wall_s: Open SSE wall-clock duration in seconds (including any DB cold-resume stall).
        concurrency: Average overlapping streams multiplexed per warm Fluid instance.
        memory_gb: Provisioned instance RAM (2.0 GB Standard or 4.0 GB Performance).
        include_base_plan: Optionally add the $20/mo Vercel Pro seat fee.

    Returns:
        Itemized `ComputeCostBreakdown` exposing Provisioned Memory creep.
    """
    c = max(1, concurrency)
    base = FLUID_PRO_BASE_MONTHLY_USD if include_base_plan else 0.0
    cpu_hours = (monthly_sessions * (active_cpu_ms / 1000.0)) / 3600.0
    active_cpu_usd = cpu_hours * FLUID_ACTIVE_CPU_PER_HR_USD

    # Provisioned memory ticks across the effective active instance wall-hours (wall_s / c)
    eff_instance_hours = (monthly_sessions * wall_s / c) / 3600.0
    prov_mem_usd = eff_instance_hours * memory_gb * FLUID_PROV_MEM_PER_GB_HR_USD
    req_usd = (monthly_sessions / 1_000_000.0) * FLUID_INVOCATION_PER_1M_USD
    marginal = active_cpu_usd + prov_mem_usd + req_usd

    tier = "2 GB Std" if memory_gb <= 2.0 else f"{memory_gb:g} GB Perf"
    return ComputeCostBreakdown(
        runtime=f"Vercel Fluid Compute ({tier})",
        monthly_sessions=monthly_sessions,
        wall_s=wall_s,
        active_cpu_ms=active_cpu_ms,
        concurrency=c,
        memory_gb=memory_gb,
        base_plan_usd=round(base, 4),
        active_cpu_usd=round(active_cpu_usd, 4),
        idle_wait_meter_usd=round(prov_mem_usd, 4),
        request_fee_usd=round(req_usd, 4),
        total_monthly_usd=round(base + marginal, 2),
        marginal_monthly_usd=round(marginal, 4),
    )


def compute_cloud_run_monthly(
    monthly_sessions: int,
    active_cpu_ms: float,
    wall_s: float,
    concurrency: int = 1,
    vcpu: float = 1.0,
    memory_gib: float = 0.5,
    instance_based: bool = False,
    min_instances: int = 1,
) -> ComputeCostBreakdown:
    """Calculate Google Cloud Run request-based or instance-based monthly cost.

    Under request-based billing, both vCPU and GiB-seconds meter across the entire
    open SSE stream (`wall_s / concurrency`). Under instance-based billing, at least
    `min_instances` run 730 hours/month at lower unit rates.

    Args:
        monthly_sessions: Number of streaming agent sessions per month.
        active_cpu_ms: Actual active CPU milliseconds per session (used to split useful vs. idle).
        wall_s: Total open SSE stream duration in seconds.
        concurrency: Concurrent requests multiplexed per Cloud Run container.
        vcpu: Allocated container vCPUs.
        memory_gib: Allocated container memory in GiB.
        instance_based: If True, compute 24/7 instance-based floor + peak burst.
        min_instances: Always-warm instances when `instance_based=True`.

    Returns:
        Itemized `ComputeCostBreakdown`.
    """
    c = max(1, concurrency)
    cpu_sec_total = monthly_sessions * (active_cpu_ms / 1000.0)
    eff_wall_sec_total = monthly_sessions * (wall_s / c)
    idle_wall_sec_total = max(0.0, eff_wall_sec_total - cpu_sec_total)

    if instance_based:
        # 730 hours/mo = 2,628,000 sec per always-warm instance
        inst_sec = max(eff_wall_sec_total, min_instances * 730.0 * 3600.0)
        useful_usd = cpu_sec_total * (vcpu * CLOUD_RUN_INST_VCPU_PER_SEC_USD + memory_gib * CLOUD_RUN_INST_GIB_PER_SEC_USD)
        idle_usd = max(0.0, inst_sec - cpu_sec_total) * (
            vcpu * CLOUD_RUN_INST_VCPU_PER_SEC_USD + memory_gib * CLOUD_RUN_INST_GIB_PER_SEC_USD
        )
        req_usd = 0.0
        total = useful_usd + idle_usd
        label = f"Google Cloud Run (Instance-Based, {vcpu:g}vCPU/{memory_gib:g}GiB)"
    else:
        rate_per_sec = vcpu * CLOUD_RUN_REQ_VCPU_PER_SEC_USD + memory_gib * CLOUD_RUN_REQ_GIB_PER_SEC_USD
        useful_usd = min(cpu_sec_total, eff_wall_sec_total) * rate_per_sec
        idle_usd = idle_wall_sec_total * rate_per_sec
        extra_reqs = max(0, monthly_sessions - CLOUD_RUN_FREE_REQUESTS)
        req_usd = (extra_reqs / 1_000_000.0) * CLOUD_RUN_REQ_PER_1M_USD
        total = useful_usd + idle_usd + req_usd
        label = f"Google Cloud Run (Request-Based, {vcpu:g}vCPU/{memory_gib:g}GiB)"

    return ComputeCostBreakdown(
        runtime=label,
        monthly_sessions=monthly_sessions,
        wall_s=wall_s,
        active_cpu_ms=active_cpu_ms,
        concurrency=c,
        memory_gb=memory_gib,
        base_plan_usd=0.0,
        active_cpu_usd=round(useful_usd, 4),
        idle_wait_meter_usd=round(idle_usd, 4),
        request_fee_usd=round(req_usd, 4),
        total_monthly_usd=round(total, 2),
        marginal_monthly_usd=round(total, 4),
    )


def compute_fluid_workers_crossover_concurrency(
    monthly_sessions: int,
    wall_s: float,
    active_cpu_ms: float,
    memory_gb: float = 2.0,
    include_workers_base: bool = True,
) -> float:
    """Solve analytically for concurrency `c*` where Fluid Compute matches Workers.

    Args:
        monthly_sessions: Monthly streaming agent sessions (e.g., 100_000 or 1_000_000).
        wall_s: Open SSE wall-clock duration in seconds (including any DB wake stall).
        active_cpu_ms: Synchronous JS active CPU execution time per session in ms.
        memory_gb: Provisioned Fluid Compute RAM tier (2.0 GB Standard or 4.0 GB Perf).
        include_workers_base: Include the $5/mo Cloudflare Workers Paid base fee.

    Returns:
        Minimum overlapping streams `c*` per warm Fluid instance to break even with
        Workers, or `float("inf")` if Fluid CPU + invocations alone exceed Workers.
    """
    workers_total = compute_workers_monthly(
        monthly_sessions=monthly_sessions,
        active_cpu_ms=active_cpu_ms,
        wall_s=wall_s,
        include_base_plan=include_workers_base,
    ).total_monthly_usd
    cpu_usd = ((monthly_sessions * (active_cpu_ms / 1000.0)) / 3600.0) * FLUID_ACTIVE_CPU_PER_HR_USD
    req_usd = (monthly_sessions / 1_000_000.0) * FLUID_INVOCATION_PER_1M_USD
    # Remaining budget Fluid Compute can spend on Provisioned Memory before exceeding Workers
    budget_for_mem = workers_total - cpu_usd - req_usd
    if budget_for_mem <= 0.0:
        return float("inf")
    # Unshared (c = 1) Provisioned Memory spend; dividing by c yields break-even concurrency c*
    unshared_mem_usd = ((monthly_sessions * wall_s) / 3600.0) * memory_gb * FLUID_PROV_MEM_PER_GB_HR_USD
    return round(unshared_mem_usd / budget_for_mem, 2)


def model_serverless_sql_monthly(
    monthly_txns: int,
    pr_branches_per_month: int = 100,
    active_min_per_branch: float = 20.0,
    storage_gb: float = 10.0,
    occ_dpu_multiplier: float = 1.0,
    d1_rows_read_per_txn: int = 20,
    d1_rows_written_per_txn: int = 4,
    neon_health_ping_blocks_s2z: bool = False,
) -> dict[str, dict[str, Any]]:
    """Compute normalized monthly SQL backend costs across all 5 late-2026 serverless engines.

    Args:
        monthly_txns: Total agent SQL read/write transactions per month.
        pr_branches_per_month: Ephemeral AI agent PR database branches created per month.
        active_min_per_branch: Active execution minutes per branch before idle suspension.
        storage_gb: Logical database footprint in GB.
        occ_dpu_multiplier: Measured DPU inflation factor from Aurora DSQL OCC `40001` retries.
        d1_rows_read_per_txn: Billed `rows_read` scanned per transaction on Cloudflare D1.
        d1_rows_written_per_txn: Billed `rows_written` per transaction on Cloudflare D1.
        neon_health_ping_blocks_s2z: Perturbation flag simulating a 60s health ping blocking
            Neon's 5-minute scale-to-zero suspension.

    Returns:
        Dictionary keyed by engine slug with itemized compute, storage, branch, and total USD.
    """
    # 1. Neon Launch (0.5 CU active; 10 free branches; extra branch-hours at $0.002/hr over 24h TTL)
    if neon_health_ping_blocks_s2z:
        # Health ping keeps main + active preview branches awake 24/7 (730h main + 24h per branch)
        neon_cu_hrs = (730.0 + pr_branches_per_month * 24.0) * 0.5
    else:
        # 5-min auto-suspend after active work (~5 min tail per active burst)
        neon_cu_hrs = (pr_branches_per_month * ((active_min_per_branch + 5.0) / 60.0) + 40.0) * 0.5
    neon_compute = neon_cu_hrs * NEON_LAUNCH_CU_HR_USD
    neon_storage = storage_gb * NEON_STORAGE_GB_MO_USD
    neon_extra_branches = max(0, pr_branches_per_month - NEON_FREE_BRANCHES) * 24.0 * NEON_EXTRA_BRANCH_HR_USD
    neon_total = neon_compute + neon_storage + neon_extra_branches

    # 2. AWS Aurora PG 17 Database Branching (1 ACU active + 5-min auto-pause tail; ~15s cold resume)
    aurora_acu_hrs = (pr_branches_per_month * ((active_min_per_branch + 5.0) / 60.0) + 40.0) * 1.0
    aurora_compute = aurora_acu_hrs * AURORA_PG17_ACU_HR_USD
    aurora_storage = storage_gb * AURORA_PG17_STORAGE_GB_MO_USD
    aurora_total = aurora_compute + aurora_storage

    # 3. AWS Aurora DSQL (Single-Region vs Multi-Region 2x Write DPU; 6 base DPUs/txn)
    base_dpus_sr = monthly_txns * 6.0 * occ_dpu_multiplier
    billable_dpus_sr = max(0.0, base_dpus_sr - DSQL_FREE_DPUS)
    dsql_sr_compute = (billable_dpus_sr / 1_000_000.0) * DSQL_DPU_PER_1M_USD
    dsql_storage = storage_gb * DSQL_STORAGE_GB_MO_USD
    dsql_sr_total = dsql_sr_compute + dsql_storage

    base_dpus_mr = monthly_txns * 10.0 * occ_dpu_multiplier  # 2x write DPU surcharge on multi-region
    billable_dpus_mr = max(0.0, base_dpus_mr - DSQL_FREE_DPUS)
    dsql_mr_compute = (billable_dpus_mr / 1_000_000.0) * DSQL_DPU_PER_1M_USD
    dsql_mr_total = dsql_mr_compute + dsql_storage

    # 4. Cloudflare D1 (Workers Paid $5 base includes 25B reads, 50M writes; 10 GB hard cap)
    d1_reads = monthly_txns * d1_rows_read_per_txn
    d1_writes = monthly_txns * d1_rows_written_per_txn
    d1_read_usd = (max(0, d1_reads - D1_INCLUDED_ROWS_READ) / 1_000_000.0) * D1_EXTRA_ROWS_READ_PER_1M_USD
    d1_write_usd = (max(0, d1_writes - D1_INCLUDED_ROWS_WRITTEN) / 1_000_000.0) * D1_EXTRA_ROWS_WRITTEN_PER_1M_USD
    d1_total = WORKERS_BASE_MONTHLY_USD + d1_read_usd + d1_write_usd

    # 5. Turso Developer ($4.99/mo annual includes 2.5B reads, 25M writes, 9 GB storage)
    turso_read_usd = (max(0, d1_reads - TURSO_DEV_INCLUDED_READS) / 1_000_000.0) * TURSO_EXTRA_READS_PER_1M_USD
    turso_write_usd = (max(0, d1_writes - TURSO_DEV_INCLUDED_WRITES) / 1_000_000.0) * TURSO_EXTRA_WRITES_PER_1M_USD
    turso_total = TURSO_DEV_MONTHLY_USD + turso_read_usd + turso_write_usd

    return {
        "neon_launch": {
            "engine": "Neon Launch (CoW Postgres)",
            "compute_usd": round(neon_compute, 2),
            "storage_usd": round(neon_storage, 2),
            "branch_overhead_usd": round(neon_extra_branches, 2),
            "total_monthly_usd": round(neon_total, 2),
            "cost_per_100_pr_branches_usd": round(
                (100 * ((active_min_per_branch + 5.0) / 60.0) * 0.5 * NEON_LAUNCH_CU_HR_USD)
                + max(0, 100 - NEON_FREE_BRANCHES) * 24.0 * NEON_EXTRA_BRANCH_HR_USD,
                2,
            ),
            "cold_wake_ms": 520.0,
            "cow_branching": True,
            "hard_ceiling": "BranchBench 5x-4,000x read amp at deep trees; health pings block scale-to-zero",
        },
        "aurora_pg17_branching": {
            "engine": "Aurora PG 17 Branching (0-ACU)",
            "compute_usd": round(aurora_compute, 2),
            "storage_usd": round(aurora_storage, 2),
            "branch_overhead_usd": 0.0,
            "total_monthly_usd": round(aurora_total, 2),
            "cost_per_100_pr_branches_usd": round(
                100 * ((active_min_per_branch + 5.0) / 60.0) * 1.0 * AURORA_PG17_ACU_HR_USD,
                2,
            ),
            "cold_wake_ms": 15_000.0,
            "cow_branching": True,
            "hard_ceiling": "~15 s 0-ACU cold resume; max 50 branches; 1-level depth; 1h-90d TTL; single-AZ",
        },
        "aurora_dsql_single": {
            "engine": "Aurora DSQL (Single-Region)",
            "compute_usd": round(dsql_sr_compute, 2),
            "storage_usd": round(dsql_storage, 2),
            "branch_overhead_usd": 0.0,
            "total_monthly_usd": round(dsql_sr_total, 2),
            "cost_per_100_pr_branches_usd": None,  # No CoW branching supported
            "cold_wake_ms": 0.0,
            "cow_branching": False,
            "hard_ceiling": "No CoW branching; 3,000-row / 10 MiB / 5-min txn cap; 40001/OC000 OCC aborts",
        },
        "aurora_dsql_multi": {
            "engine": "Aurora DSQL (Multi-Region 2x Write)",
            "compute_usd": round(dsql_mr_compute, 2),
            "storage_usd": round(dsql_storage, 2),
            "branch_overhead_usd": 0.0,
            "total_monthly_usd": round(dsql_mr_total, 2),
            "cost_per_100_pr_branches_usd": None,
            "cold_wake_ms": 0.0,
            "cow_branching": False,
            "hard_ceiling": "2x MultiRegionWriteDPU + 3,000-row cap + 15-min IAM token / 1-hr conn cap",
        },
        "cloudflare_d1": {
            "engine": "Cloudflare D1 (Sessions API)",
            "compute_usd": round(d1_read_usd + d1_write_usd, 2),
            "storage_usd": 0.0,
            "branch_overhead_usd": WORKERS_BASE_MONTHLY_USD,
            "total_monthly_usd": round(d1_total, 2),
            "cost_per_100_pr_branches_usd": 0.0,
            "cold_wake_ms": 0.0,
            "cow_branching": False,
            "hard_ceiling": "10 GB/DB hard cap; 1,000x read/write asymmetry; bills rows SCANNED not returned",
        },
        "turso_developer": {
            "engine": "Turso / libSQL (Embedded Replicas)",
            "compute_usd": round(turso_read_usd + turso_write_usd, 2),
            "storage_usd": 0.0,
            "branch_overhead_usd": TURSO_DEV_MONTHLY_USD,
            "total_monthly_usd": round(turso_total, 2),
            "cost_per_100_pr_branches_usd": 0.0,
            "cold_wake_ms": 0.5,
            "cow_branching": True,
            "hard_ceiling": "Single primary write RTT (50-200 ms); 25M write quota cliff on $4.99 Developer",
        },
    }
