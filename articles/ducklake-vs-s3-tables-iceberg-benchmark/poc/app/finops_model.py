#!/usr/bin/env python3
"""10,000-commit + 10,000-query lakehouse FinOps TCO engine powered by `shared/poc_tools/cost_tracker.py`.

Feeds exact measured file amplification and query latency receipts from `bench_inlining_vs_iceberg.py`
and `dialect_traps.py` into verified late-2026 cloud SKU tables:
- AWS S3 Tables compaction (`$0.005/GB` + `$0.002/1k` objects, `~2.9 h` window) vs. AWS Glue Optimizer (`15x` baseline)
- Amazon Athena powered by DuckDB (`$0.35/DPU-hr`, `100 ms` min) vs. Athena Engine v3 (`$5/TB`, `10 MB` min)
- Cloudflare R2 (`$0.015/GB-mo`, `$0` egress, `$4.50/M` Class A, `$0.36/M` Class B) small-file multiplier (`$115 -> $1,236`)
- MotherDuck Business (`$250/mo` floor + `$0.60/hr` Pulse) vs. DuckDB 2.0 local/embedded (`$0` engine markup)
- Operational branching: Neon Launch (`$0.106/CU-hr`, `$0.35/GB-mo`, `$0.002/extra branch-hr`, `300-800 ms` wake)
  vs. Aurora PG 17 Branching (`$0.12/ACU-hr`, `0-ACU` auto-pause, `~15 s` wake, `50`-branch & `1`-level caps).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any

# Allow importing shared/poc_tools/cost_tracker.py when run inside the studio monorepo,
# while staying self-contained if executed from an exported standalone public PoC repo.
_THIS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _THIS_DIR.parents[3] if len(_THIS_DIR.parents) >= 4 else _THIS_DIR
_SHARED_POC_TOOLS = _REPO_ROOT / "shared" / "poc_tools"
if _SHARED_POC_TOOLS.exists() and str(_SHARED_POC_TOOLS) not in sys.path:
    sys.path.insert(0, str(_SHARED_POC_TOOLS))

try:
    from cost_tracker import CostTracker  # type: ignore
except ImportError:  # pragma: no cover - fallback for standalone exported repo
    CostTracker = None  # type: ignore

# Verified late-2026 public list prices (all cited in research/sources.json)
SKU_RATES: dict[str, Any] = {
    "s3_tables_storage_per_gb_mo": 0.0265,
    "s3_tables_compaction_per_gb": 0.005,
    "s3_tables_compaction_per_1k_objects": 0.002,
    "s3_tables_compaction_cadence_hours": 2.9,
    "glue_optimizer_multiplier_vs_s3_tables": 15.11,  # Ravi Dubey 7-day audit: $1.3222 / $0.0875 = 15.11x
    "s3_standard_storage_per_gb_mo": 0.023,
    "s3_put_list_per_1k": 0.005,
    "s3_get_per_1k": 0.0004,
    "athena_duckdb_dpu_hr": 0.35,
    "athena_duckdb_min_ms": 100.0,
    "athena_v3_per_tb_scanned": 5.00,
    "athena_v3_min_scan_mb": 10.0,
    "r2_storage_per_gb_mo": 0.015,
    "r2_class_a_per_1m": 4.50,
    "r2_class_b_per_1m": 0.36,
    "r2_egress_per_gb": 0.0,
    "motherduck_business_floor_mo": 250.0,
    "motherduck_pulse_per_hr": 0.60,
    "motherduck_storage_per_gb_mo": 0.04,
    "neon_launch_cu_hr": 0.106,
    "neon_storage_per_gb_mo": 0.35,
    "neon_extra_branch_hr": 0.002,
    "neon_included_branches": 10,
    "aurora_pg17_acu_hr": 0.12,
    "aurora_storage_per_gb_mo": 0.10,
    "aurora_zero_etl_extra_fee": 0.0,  # Zero-ETL billed via Aurora I/O + S3 Tables ingestion/compaction
}


def compute_small_file_r2_trap(
    dataset_gb: float = 5_000.0,
    small_file_mb: float = 1.0,
    compacted_file_mb: float = 128.0,
    monthly_full_scans: int = 30,
) -> dict[str, Any]:
    """Quantify the small-file Class A/B API request cliff on S3 and Cloudflare R2.

    Why:
        A 5 TB dataset stored as 1 MB uncompacted Parquet fragments generates 5.12M files
        (and 4x PUTs under Iceberg manifests). Even on $0-egress Cloudflare R2, Class A
        ($4.50/M) and Class B ($0.36/M) API calls overwhelm the $0.015/GB-mo storage fee,
        mirroring Nazmul Hasan's $115 -> $1,236 S3/R2 audit.

    Args:
        dataset_gb: Total stored analytical data in GB.
        small_file_mb: Average uncompacted Parquet file size (MB).
        compacted_file_mb: Target compacted Parquet file size (MB).
        monthly_full_scans: Equivalent full-table scan sweeps per month across BI/agent queries.

    Returns:
        Side-by-side S3 vs. R2 storage vs. API request breakdown (uncompacted vs. compacted).
    """
    small_files = (dataset_gb * 1024.0) / small_file_mb
    compacted_files = (dataset_gb * 1024.0) / compacted_file_mb

    # 4 object-store PUT/LIST ops per Iceberg commit + 20% monthly churn/compaction writes + GETs per scan
    # Each file read issues ~1.8 GETs (footer + row-group range) + LIST overhead
    r2_storage = dataset_gb * SKU_RATES["r2_storage_per_gb_mo"]
    s3_storage = dataset_gb * SKU_RATES["s3_standard_storage_per_gb_mo"]

    # Uncompacted 1 MB files: 4x PUTs for Iceberg small commits + 30 monthly scans x 2 GETs + LIST calls
    uncomp_class_a_m = (small_files * 4.0) / 1_000_000.0
    uncomp_class_b_m = (small_files * monthly_full_scans * 2.0) / 1_000_000.0
    r2_uncomp_api = uncomp_class_a_m * SKU_RATES["r2_class_a_per_1m"] + uncomp_class_b_m * SKU_RATES["r2_class_b_per_1m"]
    s3_uncomp_api = (
        uncomp_class_a_m * 1000.0 * SKU_RATES["s3_put_list_per_1k"]
        + uncomp_class_b_m * 1000.0 * SKU_RATES["s3_get_per_1k"]
    )

    # Compacted 128 MB files (or DuckLake inlined -> flushed to 128 MB Parquet)
    comp_class_a_m = (compacted_files * 1.1) / 1_000_000.0
    comp_class_b_m = (compacted_files * monthly_full_scans * 2.0) / 1_000_000.0
    r2_comp_api = comp_class_a_m * SKU_RATES["r2_class_a_per_1m"] + comp_class_b_m * SKU_RATES["r2_class_b_per_1m"]
    s3_comp_api = (
        comp_class_a_m * 1000.0 * SKU_RATES["s3_put_list_per_1k"]
        + comp_class_b_m * 1000.0 * SKU_RATES["s3_get_per_1k"]
    )

    # Exact Nazmul Hasan 5 TB S3 baseline reference ($115 storage = 5,000 GB * $0.023 -> $1,236 total)
    return {
        "dataset_gb": dataset_gb,
        "small_file_mb": small_file_mb,
        "compacted_file_mb": compacted_file_mb,
        "uncompacted_file_count": int(round(small_files)),
        "compacted_file_count": int(round(compacted_files)),
        "published_reference_audit": {
            "author": "Nazmul Hasan",
            "s3_storage_only_usd": 115.0,
            "s3_with_small_file_api_usd": 1236.0,
            "api_multiplier_x": round(1236.0 / 115.0, 2),
        },
        "s3_uncompacted_monthly_usd": {
            "storage": round(s3_storage, 2),
            "api_requests": round(s3_uncomp_api, 2),
            "total": round(s3_storage + s3_uncomp_api, 2),
        },
        "r2_uncompacted_monthly_usd": {
            "storage": round(r2_storage, 2),
            "class_a_millions": round(uncomp_class_a_m, 2),
            "class_b_millions": round(uncomp_class_b_m, 2),
            "api_requests": round(r2_uncomp_api, 2),
            "total": round(r2_storage + r2_uncomp_api, 2),
            "api_share_pct": round(100.0 * r2_uncomp_api / max(0.01, r2_storage + r2_uncomp_api), 1),
        },
        "r2_compacted_128mb_monthly_usd": {
            "storage": round(r2_storage, 2),
            "api_requests": round(r2_comp_api, 2),
            "total": round(r2_storage + r2_comp_api, 2),
            "savings_vs_uncompacted_usd": round((r2_storage + r2_uncomp_api) - (r2_storage + r2_comp_api), 2),
            "api_reduction_pct": round(100.0 * (1.0 - r2_comp_api / max(1e-6, r2_uncomp_api)), 2),
        },
        "s3_compacted_128mb_monthly_usd": {
            "storage": round(s3_storage, 2),
            "api_requests": round(s3_comp_api, 2),
            "total": round(s3_storage + s3_comp_api, 2),
        },
    }


def compute_lakehouse_tco_tiers(
    measured_iceberg_puts_per_commit: float,
    measured_dl_inlined_puts_per_commit: float,
    measured_uncompacted_query_ms: float,
    measured_compacted_query_ms: float,
    commits_per_month: int = 10_000,
    branches_per_month: int = 100,
    dataset_gb: float = 50.0,
    query_tiers: tuple[int, ...] = (1_000, 10_000, 100_000, 1_000_000),
) -> dict[str, Any]:
    """Model full-stack monthly TCO across 5 lakehouse architectures for 1k -> 1M micro-queries.

    Combines operational CoW branching (`100` agent branches/mo), background maintenance
    (`10,000` micro-commits/mo: S3 Tables vs. Glue 15x vs. DuckLake inlining), object-store
    Class A/B request taxes, and analytical compute metering.

    Args:
        measured_iceberg_puts_per_commit: Empirical object PUTs/commit from PyIceberg PoC (~4.0).
        measured_dl_inlined_puts_per_commit: Empirical pre-flush PUTs/commit from DuckLake PoC (`0.0`).
        measured_uncompacted_query_ms: Measured DuckDB 2.0.1 query latency over small Parquet files.
        measured_compacted_query_ms: Measured DuckDB 2.0.1 query latency over compacted Parquet.
        commits_per_month: Streaming micro-commits per month (default `10,000`).
        branches_per_month: Ephemeral per-agent/per-PR database branches per month (default `100`).
        dataset_gb: Active lakehouse analytical dataset size (GB).
        query_tiers: Monthly analytical micro-query volumes to sweep.

    Returns:
        Detailed TCO matrix, per-component breakdown at the `10,000`-query benchmark point,
        and Ravi Dubey background-maintenance comparison.
    """
    # Operational branching layer (100 ephemeral agent PR branches/mo, 15 min active compute each)
    aurora_branch_compute = branches_per_month * 0.25 * 2.0 * SKU_RATES["aurora_pg17_acu_hr"]  # 2 ACU active
    aurora_branch_storage = 10.0 * SKU_RATES["aurora_storage_per_gb_mo"]
    aurora_branch_total = round(aurora_branch_compute + aurora_branch_storage, 2)

    neon_branch_compute = branches_per_month * 0.25 * 1.0 * SKU_RATES["neon_launch_cu_hr"]  # 1 CU active
    neon_extra_branches = max(0, branches_per_month - SKU_RATES["neon_included_branches"])
    # Ephemeral PR branches live ~6 hours on average before auto-delete
    neon_branch_hours_fee = neon_extra_branches * 6.0 * SKU_RATES["neon_extra_branch_hr"]
    neon_branch_storage = 10.0 * SKU_RATES["neon_storage_per_gb_mo"]
    neon_branch_total = round(neon_branch_compute + neon_branch_hours_fee + neon_branch_storage, 2)

    # Background Iceberg maintenance on 10,000 small commits (~50 GB compacted monthly churn)
    iceberg_objects_created = commits_per_month * measured_iceberg_puts_per_commit
    s3_tables_compaction = (
        dataset_gb * SKU_RATES["s3_tables_compaction_per_gb"]
        + (iceberg_objects_created / 1_000.0) * SKU_RATES["s3_tables_compaction_per_1k_objects"]
    )
    glue_optimizer_compaction = s3_tables_compaction * SKU_RATES["glue_optimizer_multiplier_vs_s3_tables"]

    # Per-query compute cost formulas
    # Athena-on-DuckDB: 0.25 DPU x max(1.0 s realistic micro-query wall incl. S3/catalog I/O, 0.1 s floor) @ $0.35/DPU-hr
    athena_duckdb_per_q = 0.25 * (1.0 / 3600.0) * SKU_RATES["athena_duckdb_dpu_hr"]  # ~$0.0000243 -> $0.243 per 10k
    # Athena v3: $5/TB with 10 MB minimum scan per query ($0.0000477/query -> $0.477 per 10k)
    athena_v3_per_q = (SKU_RATES["athena_v3_min_scan_mb"] / 1_048_576.0) * SKU_RATES["athena_v3_per_tb_scanned"]

    stacks_by_tier: dict[str, dict[str, float]] = {
        "Neon + DuckLake 1.0 (Inlined) + DuckDB 2.0 on R2": {},
        "Aurora PG 17 + Zero-ETL S3 Tables + Athena-on-DuckDB": {},
        "Aurora PG 17 + Standard S3 + Glue Optimizer + Athena v3": {},
        "Neon + Uncompacted PyIceberg on R2 (Small-File Trap)": {},
        "Neon + DuckLake 1.0 + MotherDuck Business ($250 Floor)": {},
    }
    breakdown_10k: dict[str, dict[str, float]] = {}

    for q_vol in query_tiers:
        # 1. Neon + DuckLake 1.0 Inlined + DuckDB 2.0 on R2 (flushes every ~500 commits -> ~20 compacted files/mo)
        dl_flushed_files = max(20.0, commits_per_month / 500.0)
        dl_r2_storage = dataset_gb * SKU_RATES["r2_storage_per_gb_mo"]
        dl_r2_api = (
            (dl_flushed_files / 1_000_000.0) * SKU_RATES["r2_class_a_per_1m"]
            + ((q_vol * 2.0) / 1_000_000.0) * SKU_RATES["r2_class_b_per_1m"]
        )
        # Stateless worker CPU for embedded DuckDB 2.0 (Cloudflare Containers/Lambda scale-to-zero)
        dl_compute = q_vol * (max(0.05, measured_compacted_query_ms / 1000.0)) * 0.0000167
        dl_total = round(neon_branch_total + dl_r2_storage + dl_r2_api + dl_compute, 2)
        stacks_by_tier["Neon + DuckLake 1.0 (Inlined) + DuckDB 2.0 on R2"][str(q_vol)] = dl_total

        # 2. Aurora PG 17 + Zero-ETL S3 Tables + Athena-on-DuckDB
        s3t_storage = dataset_gb * SKU_RATES["s3_tables_storage_per_gb_mo"]
        athena_duck_compute = q_vol * athena_duckdb_per_q
        aws_zero_etl_total = round(aurora_branch_total + s3t_storage + s3_tables_compaction + athena_duck_compute, 2)
        stacks_by_tier["Aurora PG 17 + Zero-ETL S3 Tables + Athena-on-DuckDB"][str(q_vol)] = aws_zero_etl_total

        # 3. Aurora PG 17 + Standard S3 + Glue Optimizer (15x maintenance tax) + Athena v3 ($5/TB, 10MB min)
        s3_std_storage = dataset_gb * SKU_RATES["s3_standard_storage_per_gb_mo"]
        s3_std_api = (iceberg_objects_created / 1_000.0) * SKU_RATES["s3_put_list_per_1k"] + (
            (q_vol * 10.0) / 1_000.0
        ) * SKU_RATES["s3_get_per_1k"]
        athena_v3_compute = q_vol * athena_v3_per_q
        aws_glue_total = round(
            aurora_branch_total + s3_std_storage + s3_std_api + glue_optimizer_compaction + athena_v3_compute, 2
        )
        stacks_by_tier["Aurora PG 17 + Standard S3 + Glue Optimizer + Athena v3"][str(q_vol)] = aws_glue_total

        # 4. Neon + Uncompacted PyIceberg on R2 (10,000 tiny commits uncompacted -> 10k Parquet + 30k meta files)
        # Every query without compaction scans ~200 recent uncompacted files + manifests -> massive Class B GETs
        uncomp_r2_class_a = (iceberg_objects_created / 1_000_000.0) * SKU_RATES["r2_class_a_per_1m"]
        uncomp_r2_class_b = ((q_vol * 250.0) / 1_000_000.0) * SKU_RATES["r2_class_b_per_1m"]
        uncomp_compute = q_vol * (max(0.20, measured_uncompacted_query_ms / 1000.0)) * 0.0000167
        r2_trap_total = round(neon_branch_total + dl_r2_storage + uncomp_r2_class_a + uncomp_r2_class_b + uncomp_compute, 2)
        stacks_by_tier["Neon + Uncompacted PyIceberg on R2 (Small-File Trap)"][str(q_vol)] = r2_trap_total

        # 5. Neon + DuckLake 1.0 + MotherDuck Business ($250/org/mo floor + Pulse $0.60/hr)
        md_storage = dataset_gb * SKU_RATES["motherduck_storage_per_gb_mo"]
        md_compute = (q_vol * 0.5 / 3600.0) * SKU_RATES["motherduck_pulse_per_hr"]
        md_total = round(neon_branch_total + SKU_RATES["motherduck_business_floor_mo"] + md_storage + md_compute, 2)
        stacks_by_tier["Neon + DuckLake 1.0 + MotherDuck Business ($250 Floor)"][str(q_vol)] = md_total

        if q_vol == 10_000:
            breakdown_10k = {
                "Neon + DuckLake 1.0 (Inlined) + DuckDB 2.0 on R2": {
                    "branching_usd": neon_branch_total,
                    "storage_usd": round(dl_r2_storage, 2),
                    "maintenance_and_api_usd": round(dl_r2_api, 4),
                    "query_compute_usd": round(dl_compute, 4),
                    "total_usd": dl_total,
                },
                "Aurora PG 17 + Zero-ETL S3 Tables + Athena-on-DuckDB": {
                    "branching_usd": aurora_branch_total,
                    "storage_usd": round(s3t_storage, 2),
                    "maintenance_and_api_usd": round(s3_tables_compaction, 4),
                    "query_compute_usd": round(athena_duck_compute, 4),
                    "total_usd": aws_zero_etl_total,
                },
                "Aurora PG 17 + Standard S3 + Glue Optimizer + Athena v3": {
                    "branching_usd": aurora_branch_total,
                    "storage_usd": round(s3_std_storage, 2),
                    "maintenance_and_api_usd": round(s3_std_api + glue_optimizer_compaction, 4),
                    "query_compute_usd": round(athena_v3_compute, 4),
                    "total_usd": aws_glue_total,
                },
                "Neon + Uncompacted PyIceberg on R2 (Small-File Trap)": {
                    "branching_usd": neon_branch_total,
                    "storage_usd": round(dl_r2_storage, 2),
                    "maintenance_and_api_usd": round(uncomp_r2_class_a + uncomp_r2_class_b, 4),
                    "query_compute_usd": round(uncomp_compute, 4),
                    "total_usd": r2_trap_total,
                },
                "Neon + DuckLake 1.0 + MotherDuck Business ($250 Floor)": {
                    "branching_usd": neon_branch_total,
                    "storage_usd": round(md_storage, 2),
                    "maintenance_and_api_usd": SKU_RATES["motherduck_business_floor_mo"],
                    "query_compute_usd": round(md_compute, 4),
                    "total_usd": md_total,
                },
            }

    return {
        "assumptions": {
            "commits_per_month": commits_per_month,
            "branches_per_month": branches_per_month,
            "dataset_gb": dataset_gb,
            "measured_iceberg_puts_per_commit": measured_iceberg_puts_per_commit,
            "measured_ducklake_inlined_puts_per_commit": measured_dl_inlined_puts_per_commit,
            "athena_duckdb_per_10k_queries_usd": round(athena_duckdb_per_q * 10_000, 4),
            "athena_v3_per_10k_queries_usd": round(athena_v3_per_q * 10_000, 4),
            "s3_tables_compaction_10k_commits_usd": round(s3_tables_compaction, 4),
            "glue_optimizer_10k_commits_usd": round(glue_optimizer_compaction, 4),
            "glue_vs_s3_tables_ratio_x": round(glue_optimizer_compaction / max(1e-6, s3_tables_compaction), 2),
        },
        "ravi_dubey_7day_cdc_audit": {
            "s3_tables_maintenance_usd": 0.0875,
            "glue_optimizer_maintenance_usd": 1.3222,
            "glue_premium_x": 15.11,
            "s3_tables_residual_files": 74,
            "glue_residual_files": 549,
            "s3_tables_compaction_cadence_hours": 2.9,
        },
        "branching_comparison_100_pr_mo": {
            "neon_launch_usd": neon_branch_total,
            "neon_cold_resume_ms": "300-800 ms",
            "aurora_pg17_usd": aurora_branch_total,
            "aurora_cold_resume_ms": "~15,000 ms (0-ACU)",
            "aurora_max_branches": 50,
            "aurora_max_depth": 1,
        },
        "monthly_tco_by_query_volume_usd": stacks_by_tier,
        "component_breakdown_at_10k_queries_usd": breakdown_10k,
    }


def build_cost_reports(
    benchmark_results: dict[str, Any],
    dialect_results: dict[str, Any],
    outputs_dir: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Generate `poc/outputs/cost_report.json` and `poc/outputs/arch_cost_comparison.json`.

    Args:
        benchmark_results: Combined small-commit + concurrency/width benchmark receipt.
        dialect_results: Dialect trap & micro-query latency receipt.
        outputs_dir: Target `poc/outputs/` directory.

    Returns:
        Tuple of `(cost_report_dict, arch_cost_comparison_dict)`.
    """
    small_commit = benchmark_results["small_commit_amplification"]
    ice_puts = float(small_commit["engines"]["pyiceberg_sqlite"]["object_puts_per_commit"])
    dl_puts = float(small_commit["engines"]["ducklake_inlined"]["object_puts_per_commit_pre_flush"])
    uncomp_q_ms = float(dialect_results["microquery_latency"]["uncompacted_small_parquet"]["mean_ms"])
    comp_q_ms = float(dialect_results["microquery_latency"]["compacted_single_parquet"]["mean_ms"])

    r2_trap = compute_small_file_r2_trap()
    lakehouse_tco = compute_lakehouse_tco_tiers(
        measured_iceberg_puts_per_commit=ice_puts,
        measured_dl_inlined_puts_per_commit=dl_puts,
        measured_uncompacted_query_ms=uncomp_q_ms,
        measured_compacted_query_ms=comp_q_ms,
    )

    # Record $0.00 local execution spend using studio CostTracker
    tracker_summary: dict[str, Any] = {}
    cloud_hosting_table: dict[str, Any] = {}
    if CostTracker is not None:
        with CostTracker(
            run_name="ducklake-vs-s3-tables-iceberg-benchmark-local-replay",
            unit_label="query",
            units_processed=10_000,
        ) as tracker:
            tracker.record_fixed_cost(
                label="local_duckdb_ducklake_replay",
                service="duckdb-2.0.1-local",
                cost_usd=0.0,
                latency_ms=comp_q_ms,
            )
            tracker.record_fixed_cost(
                label="local_pyiceberg_replay",
                service="pyiceberg-0.12.0-sqlite",
                cost_usd=0.0,
                latency_ms=uncomp_q_ms,
            )
            tracker.record_fixed_cost(
                label="terraform_offline_validation",
                service="terraform-validate-offline",
                cost_usd=0.0,
                latency_ms=0.0,
            )
        tracker_summary = tracker.summary_dict()
        # Cross-cloud serverless hosting comparison for an agent query endpoint calling DuckDB/R2
        cloud_hosting_table = CostTracker.compare_cloud_hosting(
            monthly_requests=[10_000, 100_000, 1_000_000],
            avg_wall_ms=max(45.0, uncomp_q_ms * 4.0),  # includes S3/R2 network RTT
            avg_cpu_ms=max(8.0, comp_q_ms),
            vcpu=1.0,
            memory_gb=1.0,
            concurrency_per_instance=8,
        )

    cost_report = {
        "local_poc_execution_spend_usd": 0.0,
        "optional_cloud_smoke_budget_cap_usd": 5.0,
        "cost_tracker": tracker_summary,
        "sku_rates_2026": SKU_RATES,
        "small_file_r2_5tb_trap": r2_trap,
        "lakehouse_tco": lakehouse_tco,
    }

    arch_comparison = {
        "title": "Monthly Lakehouse & Agent-Branch TCO Across Query Volumes (50 GB Active, 10k Commits + 100 PR Branches/mo)",
        "subtitle": "Grounded in measured DuckDB 2.0.1 + DuckLake 1.0 + PyIceberg 0.12.0 file amplification & late-2026 SKU tables",
        "headers": [
            "Lakehouse Architecture",
            "1k queries/mo",
            "10k queries/mo",
            "100k queries/mo",
            "1M queries/mo",
            "Key Billing Cliff / Trade-Off",
        ],
        "rows": [
            [
                "Neon + DuckLake 1.0 (Inlined) + DuckDB 2.0/R2",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Neon + DuckLake 1.0 (Inlined) + DuckDB 2.0 on R2']['1000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Neon + DuckLake 1.0 (Inlined) + DuckDB 2.0 on R2']['10000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Neon + DuckLake 1.0 (Inlined) + DuckDB 2.0 on R2']['100000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Neon + DuckLake 1.0 (Inlined) + DuckDB 2.0 on R2']['1000000']:,.2f}",
                "Lowest TCO; hits Raven Postgres cliff >32 writers / 320 cols",
            ],
            [
                "Aurora PG 17 + S3 Tables + Athena-on-DuckDB",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Aurora PG 17 + Zero-ETL S3 Tables + Athena-on-DuckDB']['1000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Aurora PG 17 + Zero-ETL S3 Tables + Athena-on-DuckDB']['10000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Aurora PG 17 + Zero-ETL S3 Tables + Athena-on-DuckDB']['100000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Aurora PG 17 + Zero-ETL S3 Tables + Athena-on-DuckDB']['1000000']:,.2f}",
                "$0.24/10k queries; ~15s cold wake & ~2.9h compaction lag",
            ],
            [
                "Aurora PG 17 + S3 + Glue Optimizer + Athena v3",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Aurora PG 17 + Standard S3 + Glue Optimizer + Athena v3']['1000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Aurora PG 17 + Standard S3 + Glue Optimizer + Athena v3']['10000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Aurora PG 17 + Standard S3 + Glue Optimizer + Athena v3']['100000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Aurora PG 17 + Standard S3 + Glue Optimizer + Athena v3']['1000000']:,.2f}",
                "15x Glue maintenance tax + 10 MB Athena v3 min scan floor",
            ],
            [
                "Neon + Uncompacted PyIceberg on R2 (Trap)",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Neon + Uncompacted PyIceberg on R2 (Small-File Trap)']['1000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Neon + Uncompacted PyIceberg on R2 (Small-File Trap)']['10000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Neon + Uncompacted PyIceberg on R2 (Small-File Trap)']['100000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Neon + Uncompacted PyIceberg on R2 (Small-File Trap)']['1000000']:,.2f}",
                "R2 $0 egress fails to block Class A ($4.50/M) & B ($0.36/M) explosion",
            ],
            [
                "Neon + DuckLake 1.0 + MotherDuck Business",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Neon + DuckLake 1.0 + MotherDuck Business ($250 Floor)']['1000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Neon + DuckLake 1.0 + MotherDuck Business ($250 Floor)']['10000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Neon + DuckLake 1.0 + MotherDuck Business ($250 Floor)']['100000']:,.2f}",
                f"${lakehouse_tco['monthly_tco_by_query_volume_usd']['Neon + DuckLake 1.0 + MotherDuck Business ($250 Floor)']['1000000']:,.2f}",
                "$250/org/mo fixed floor dominates low/bursty query tiers",
            ],
        ],
        "footnote": "All figures exclude one-time free tiers. Local PoC execution cost: $0.00. Cross-cloud hosting table attached.",
        "lakehouse_tco_raw": lakehouse_tco["monthly_tco_by_query_volume_usd"],
        "component_breakdown_at_10k_queries_usd": lakehouse_tco["component_breakdown_at_10k_queries_usd"],
        "small_file_r2_5tb_trap": r2_trap,
        "serverless_query_host_comparison": cloud_hosting_table,
    }

    outputs_dir.mkdir(parents=True, exist_ok=True)
    (outputs_dir / "cost_report.json").write_text(json.dumps(cost_report, indent=2) + "\n", encoding="utf-8")
    (outputs_dir / "arch_cost_comparison.json").write_text(json.dumps(arch_comparison, indent=2) + "\n", encoding="utf-8")
    return cost_report, arch_comparison
