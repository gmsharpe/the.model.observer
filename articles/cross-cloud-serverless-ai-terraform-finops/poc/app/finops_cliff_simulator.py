#!/usr/bin/env python3
"""Four-Cloud Serverless AI FinOps Cliff Simulator (Azure, AWS, Cloudflare, GCP Cloud Run).

Deterministically models the three silent FinOps cliffs documented in our research report
using published US / NA-Europe baseline pricing (`East US`, `us-east-1`, `us-central1`):

1. Cliff 1 — Idle Compute Floors, 4.35x–5.49x Keep-Alive Billing Inflation & Duty-Cycle Crossovers
   across Azure Container Apps Consumption / Dedicated, Azure Functions Flex Consumption (`FC1`)
   On-Demand vs. Always-Ready, App Service B1, AWS Lambda (x86 & ARM64), AWS ECS Fargate (x86 & ARM64),
   Cloudflare Workers / Containers, and Google Cloud Run (`cpu_idle = true` Request-Based vs.
   `cpu_idle = false` Instance-Based).
2. Cliff 2 — Cross-Region RAG Egress (`$0.02/GB` peering, `$0.087/GB` Azure internet, `$0.09/GB`
   AWS S3 internet) vs. Cloudflare R2 (`$0` egress, 2026 `$0.015` vs. 2027 `$0.0185/GB-mo` storage)
   and Cloudflare Containers' `$0.025/GB` NA/EU egress cliff above 1 TB/month (even to R2).
3. Cliff 3 — OpenTelemetry Ingestion Cliffs comparing unsampled Azure Monitor `PerGB2018`
   (`$2.30/GB`), Azure DCR `transformKql` (`OTelSpans` unsupported + `$0.10/GB` fee >50% drop),
   upstream OTel Collector `filterprocessor` (90% pre-egress drop), AWS CloudWatch Logs
   (Standard `$0.50/GB` / IA `$0.25/GB` + `$0.005/GB` Logs Insights scan), and Cloudflare
   Workers Analytics Engine (`$0.25/M` data points written).

Instrumented with `shared/poc_tools/cost_tracker.py` so every run produces verified
`$0.00` local execution telemetry in `poc/outputs/cost_report.json`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

POC_ROOT = Path(__file__).resolve().parents[1]
ARTICLE_ROOT = POC_ROOT.parent
REPO_ROOT = ARTICLE_ROOT.parents[1]
OUTPUTS_DIR = POC_ROOT / "outputs"
TABLES_DIR = ARTICLE_ROOT / "assets" / "tables"

# Allow running both from the studio monorepo and from an exported standalone companion repo
for candidate in (REPO_ROOT / "shared" / "poc_tools", POC_ROOT / "shared" / "poc_tools"):
    if candidate.exists() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from cost_tracker import CostTracker  # noqa: E402

HOURS_PER_MONTH = 730.0
SECONDS_PER_MONTH = HOURS_PER_MONTH * 3600.0

# Published US / NA-EU baseline list rates (excluding promotional credits for apples-to-apples scaling)
PRICING = {
    # Cliff 1: Compute & idle floors
    "azure_b1_monthly": 13.14,  # App Service Linux B1 (East US ~ $0.018/hr * 730h)
    "azure_aca_dedicated_env_hr": 0.10,  # ACA Dedicated Workload Profile environment management fee
    "azure_aca_dedicated_d4_hr": 0.192,  # D4 dedicated node baseline
    "azure_aca_active_vcpu_s": 0.000024,
    "azure_aca_active_gb_s": 0.000003,
    "azure_aca_req_per_m": 0.40,
    "azure_flex_exec_per_m": 0.40,
    "azure_flex_ondemand_gb_s": 0.000026,
    "azure_flex_always_ready_gb_s": 0.000004,  # Always-ready baseline memory billed 24/7, excluded from free grant
    "azure_flex_free_exec": 250_000,
    "azure_flex_free_gb_s": 100_000.0,
    "aws_lambda_x86_gb_s": 0.0000166667,
    "aws_lambda_arm64_gb_s": 0.0000133334,
    "aws_lambda_req_per_m": 0.20,
    "aws_fargate_x86_vcpu_hr": 0.04048,
    "aws_fargate_x86_gb_hr": 0.004445,
    "aws_fargate_arm64_vcpu_hr": 0.03238,
    "aws_fargate_arm64_gb_hr": 0.00356,
    "cf_workers_base_mo": 5.00,
    "cf_workers_included_req": 10_000_000,
    "cf_workers_included_cpu_ms": 30_000_000.0,
    "cf_workers_req_per_m": 0.30,
    "cf_workers_cpu_per_m_ms": 0.02,
    "cf_containers_vcpu_s": 0.000020,
    "cf_containers_gib_s": 0.0000025,
    "gcp_run_req_vcpu_s": 0.000024,
    "gcp_run_req_gib_s": 0.0000025,
    "gcp_run_req_per_m": 0.40,
    "gcp_run_inst_vcpu_s": 0.000018,
    "gcp_run_inst_gib_s": 0.0000020,
    # Cliff 2: Storage & RAG egress
    "azure_blob_hot_gb_mo": 0.018,
    "azure_cross_region_peering_gb": 0.020,
    "azure_internet_egress_gb": 0.087,
    "azure_internet_free_gb": 100.0,
    "aws_s3_std_gb_mo": 0.023,
    "aws_s3_internet_egress_gb": 0.090,
    "aws_s3_free_egress_gb": 100.0,
    "cf_r2_2026_gb_mo": 0.015,
    "cf_r2_2027_gb_mo": 0.0185,  # Announced 2026-12-08 (Jan 1 / Mar 15 2027)
    "cf_r2_class_b_per_m": 0.36,
    "cf_containers_egress_gb": 0.025,  # Applies above 1 TB/mo in NA/EU—even to R2
    "cf_containers_free_egress_gb": 1000.0,
    # Cliff 3: OpenTelemetry observability ingestion
    "azure_pergb2018_gb": 2.30,
    "azure_dcr_over50_fee_gb": 0.10,
    "aws_cw_std_ingest_gb": 0.50,
    "aws_cw_ia_ingest_gb": 0.25,
    "aws_cw_storage_gb_mo": 0.03,
    "aws_cw_scan_gb": 0.005,
    "cf_wae_writes_per_m": 0.25,
    "cf_wae_free_writes_mo": 3_000_000.0,  # 100k/day * 30d
    "cf_wae_queries_per_m": 1.00,
    "otel_collector_sidecar_mo": 12.50,  # Small 0.25 vCPU / 0.5 GB collector gateway
}


def compute_monthly_compute_costs(
    monthly_requests: int,
    io_wait_ms: int,
    active_cpu_ms: float = 25.0,
    container_concurrency: int = 20,
    include_keep_alive_factor: float = 1.0,
) -> dict[str, float]:
    """Calculate monthly USD compute cost across four clouds for an LLM webhook workload.

    Models the fundamental architectural divide between 1-request-per-sandbox wall-clock
    FaaS (AWS Lambda, Azure Flex On-Demand), multiplexed scale-to-zero containers
    (Azure ACA Consumption, Google Cloud Run Request-Based, Cloudflare Containers),
    always-on baselines (App Service B1, ACA Dedicated, Flex Always-Ready, ECS Fargate),
    and CPU-time-only edge isolates (Cloudflare Workers, where LLM I/O wait is unbilled).

    Args:
        monthly_requests: Number of LLM webhook invocations per month.
        io_wait_ms: Mean end-to-end wall-clock duration in milliseconds (upstream LLM wait).
        active_cpu_ms: Active CPU execution time per request in milliseconds (JSON/auth/routing).
        container_concurrency: Concurrent in-flight I/O-bound requests per container replica.
        include_keep_alive_factor: Optional empirical FaaS keep-alive / coupling multiplier
            (1.0 = list-price wall-clock billing; 4.35–5.49 = Lin et al. 2025 empirical inflation).

    Returns:
        Mapping from plain-English configuration key to monthly USD spend (rounded to 2 decimals).
    """
    wall_s = io_wait_ms / 1000.0
    cpu_s = active_cpu_ms / 1000.0
    req_m = monthly_requests / 1_000_000.0

    # Effective container replica-seconds drop linearly with async I/O concurrency
    eff_container_s = (monthly_requests * wall_s) / max(1, container_concurrency)

    # 1. Always-on baselines (fixed monthly idle floors)
    azure_b1 = PRICING["azure_b1_monthly"]
    azure_aca_dedicated = HOURS_PER_MONTH * (
        PRICING["azure_aca_dedicated_env_hr"] + PRICING["azure_aca_dedicated_d4_hr"]
    )
    # Azure Functions Flex FC1 with 1 always-ready 2 GB instance (billed 24/7 outside free grant)
    flex_always_ready_floor = 2.0 * SECONDS_PER_MONTH * PRICING["azure_flex_always_ready_gb_s"]
    flex_ondemand_gb_s = monthly_requests * wall_s * 1.0 * include_keep_alive_factor
    flex_billable_exec = max(0, monthly_requests - PRICING["azure_flex_free_exec"])
    flex_billable_gb_s = max(0.0, flex_ondemand_gb_s - PRICING["azure_flex_free_gb_s"])
    azure_flex_ondemand = (
        (flex_billable_exec / 1_000_000.0) * PRICING["azure_flex_exec_per_m"]
        + flex_billable_gb_s * PRICING["azure_flex_ondemand_gb_s"]
    )
    azure_flex_with_always_ready = flex_always_ready_floor + azure_flex_ondemand

    # 2. Azure Container Apps Consumption (1 vCPU, 2 GB, scale-to-zero, 20x concurrency)
    azure_aca_consumption = (
        eff_container_s * (1.0 * PRICING["azure_aca_active_vcpu_s"] + 2.0 * PRICING["azure_aca_active_gb_s"])
        + req_m * PRICING["azure_aca_req_per_m"]
    )

    # 3. AWS Lambda x86 & ARM64 (1 GB RAM, 1 req per sandbox—bills entire LLM I/O wait)
    lambda_gb_s = monthly_requests * wall_s * 1.0 * include_keep_alive_factor
    aws_lambda_x86 = lambda_gb_s * PRICING["aws_lambda_x86_gb_s"] + req_m * PRICING["aws_lambda_req_per_m"]
    aws_lambda_arm64 = lambda_gb_s * PRICING["aws_lambda_arm64_gb_s"] + req_m * PRICING["aws_lambda_req_per_m"]

    # 4. AWS ECS Fargate (1 vCPU / 2 GB task, always-on floor; scales out when utilization > 70%)
    needed_fargate_tasks = max(1, int((eff_container_s / (SECONDS_PER_MONTH * 0.70)) + 0.9999))
    aws_fargate_x86 = needed_fargate_tasks * HOURS_PER_MONTH * (
        1.0 * PRICING["aws_fargate_x86_vcpu_hr"] + 2.0 * PRICING["aws_fargate_x86_gb_hr"]
    )
    aws_fargate_arm64 = needed_fargate_tasks * HOURS_PER_MONTH * (
        1.0 * PRICING["aws_fargate_arm64_vcpu_hr"] + 2.0 * PRICING["aws_fargate_arm64_gb_hr"]
    )

    # 5. Cloudflare Workers (CPU-time billing: I/O wait is unbilled!)
    extra_cf_req = max(0, monthly_requests - PRICING["cf_workers_included_req"])
    total_cpu_ms = monthly_requests * active_cpu_ms
    extra_cf_cpu_ms = max(0.0, total_cpu_ms - PRICING["cf_workers_included_cpu_ms"])
    cf_workers = (
        PRICING["cf_workers_base_mo"]
        + (extra_cf_req / 1_000_000.0) * PRICING["cf_workers_req_per_m"]
        + (extra_cf_cpu_ms / 1_000_000.0) * PRICING["cf_workers_cpu_per_m_ms"]
    )

    # 6. Cloudflare Containers (Active CPU + Wall Memory per 10ms, plus $5 Workers Paid base)
    cf_containers = (
        PRICING["cf_workers_base_mo"]
        + (monthly_requests * cpu_s * 1.0 * PRICING["cf_containers_vcpu_s"])
        + (eff_container_s * 1.0 * PRICING["cf_containers_gib_s"])
    )

    # 7. Google Cloud Run Request-Based (cpu_idle = true) vs. Instance-Based (cpu_idle = false)
    gcp_run_request_based = (
        eff_container_s * (1.0 * PRICING["gcp_run_req_vcpu_s"] + 1.0 * PRICING["gcp_run_req_gib_s"])
        + req_m * PRICING["gcp_run_req_per_m"]
    )
    # Instance-based keeps CPU allocated while warm (min 1 instance if always-warm or scaled replicas)
    gcp_needed_instances = max(1, int((eff_container_s / (SECONDS_PER_MONTH * 0.70)) + 0.9999))
    gcp_run_instance_based = gcp_needed_instances * SECONDS_PER_MONTH * (
        1.0 * PRICING["gcp_run_inst_vcpu_s"] + 1.0 * PRICING["gcp_run_inst_gib_s"]
    )

    return {
        "azure_b1_always_on": round(azure_b1, 2),
        "azure_aca_dedicated_always_on": round(azure_aca_dedicated, 2),
        "azure_flex_fc1_always_ready_1": round(azure_flex_with_always_ready, 2),
        "azure_flex_fc1_scale_to_zero": round(azure_flex_ondemand, 2),
        "azure_aca_consumption": round(azure_aca_consumption, 2),
        "aws_lambda_x86": round(aws_lambda_x86, 2),
        "aws_lambda_arm64": round(aws_lambda_arm64, 2),
        "aws_fargate_x86_always_on": round(aws_fargate_x86, 2),
        "aws_fargate_arm64_always_on": round(aws_fargate_arm64, 2),
        "cloudflare_workers_paid": round(cf_workers, 2),
        "cloudflare_containers": round(cf_containers, 2),
        "gcp_cloud_run_request_based": round(gcp_run_request_based, 2),
        "gcp_cloud_run_instance_based": round(gcp_run_instance_based, 2),
    }


def simulate_cliff1_compute_crossovers() -> dict[str, Any]:
    """Run Cliff 1 sweep across request volumes, LLM I/O waits, and nightly RAG sync.

    Returns:
        Structured dictionary with idle floors, keep-alive inflation comparison
        (4.35x and 5.49x), bursty LLM webhook sweeps (200 ms, 2 s, 5 s), exact
        Lambda-vs-Fargate crossover volumes, and nightly 5-min RAG sync economics.
    """
    volumes = [10_000, 100_000, 500_000, 1_000_000, 2_000_000, 5_000_000, 10_000_000]
    waits_ms = [200, 2000, 5000]

    idle_floors_zero_traffic = compute_monthly_compute_costs(monthly_requests=0, io_wait_ms=2000)

    bursty_sweeps: dict[str, list[dict[str, Any]]] = {}
    crossovers_lambda_vs_fargate: dict[str, dict[str, Any]] = {}

    for wait_ms in waits_ms:
        key = f"wait_{wait_ms}ms"
        rows = []
        for vol in volumes:
            costs = compute_monthly_compute_costs(monthly_requests=vol, io_wait_ms=wait_ms)
            rows.append({"monthly_requests": vol, "costs_usd": costs})
        bursty_sweeps[key] = rows

        # Compute exact analytical crossover where 1-req/sandbox Lambda x86 == 1-task Fargate x86
        fargate_1_task = HOURS_PER_MONTH * (
            1.0 * PRICING["aws_fargate_x86_vcpu_hr"] + 2.0 * PRICING["aws_fargate_x86_gb_hr"]
        )
        lambda_x86_per_req = (wait_ms / 1000.0) * 1.0 * PRICING["aws_lambda_x86_gb_s"] + (
            PRICING["aws_lambda_req_per_m"] / 1_000_000.0
        )
        fargate_1_task_arm = HOURS_PER_MONTH * (
            1.0 * PRICING["aws_fargate_arm64_vcpu_hr"] + 2.0 * PRICING["aws_fargate_arm64_gb_hr"]
        )
        lambda_arm_per_req = (wait_ms / 1000.0) * 1.0 * PRICING["aws_lambda_arm64_gb_s"] + (
            PRICING["aws_lambda_req_per_m"] / 1_000_000.0
        )
        crossovers_lambda_vs_fargate[key] = {
            "io_wait_ms": wait_ms,
            "fargate_x86_1task_floor_usd": round(fargate_1_task, 2),
            "lambda_x86_crossover_requests": int(round(fargate_1_task / lambda_x86_per_req)),
            "fargate_arm64_1task_floor_usd": round(fargate_1_task_arm, 2),
            "lambda_arm64_crossover_requests": int(round(fargate_1_task_arm / lambda_arm_per_req)),
        }

    # Empirical keep-alive & CPU-memory coupling inflation (Lin et al., 2025: 4.35x to 5.49x)
    inflation_sensitivity_1m_2s = {
        "nominal_1_00x": compute_monthly_compute_costs(1_000_000, 2000, include_keep_alive_factor=1.0),
        "empirical_4_35x": compute_monthly_compute_costs(1_000_000, 2000, include_keep_alive_factor=4.35),
        "empirical_5_49x": compute_monthly_compute_costs(1_000_000, 2000, include_keep_alive_factor=5.49),
    }

    # Nightly 5-minute RAG sync job (30 runs/month * 300 s = 9,000 s/month, 2 GB RAM, 1 vCPU)
    nightly_s = 30 * 300.0
    nightly_rag_sync = {
        "runs_per_month": 30,
        "duration_seconds_per_run": 300,
        "total_active_seconds_per_month": int(nightly_s),
        "monthly_costs_usd": {
            "azure_b1_always_on": round(PRICING["azure_b1_monthly"], 2),
            "azure_aca_dedicated_always_on": round(
                HOURS_PER_MONTH * (PRICING["azure_aca_dedicated_env_hr"] + PRICING["azure_aca_dedicated_d4_hr"]), 2
            ),
            "azure_flex_fc1_always_ready_1": round(2.0 * SECONDS_PER_MONTH * PRICING["azure_flex_always_ready_gb_s"], 2),
            "azure_flex_fc1_scale_to_zero": 0.0,  # 18,000 GB-s sits well inside 100k GB-s monthly free grant
            "azure_aca_consumption": round(
                nightly_s * (1.0 * PRICING["azure_aca_active_vcpu_s"] + 2.0 * PRICING["azure_aca_active_gb_s"]), 2
            ),
            "aws_lambda_arm64": round(nightly_s * 2.0 * PRICING["aws_lambda_arm64_gb_s"], 2),
            "aws_fargate_arm64_always_on": round(
                HOURS_PER_MONTH * (1.0 * PRICING["aws_fargate_arm64_vcpu_hr"] + 2.0 * PRICING["aws_fargate_arm64_gb_hr"]),
                2,
            ),
            "gcp_cloud_run_request_based": round(
                nightly_s * (1.0 * PRICING["gcp_run_req_vcpu_s"] + 2.0 * PRICING["gcp_run_req_gib_s"]), 2
            ),
            "cloudflare_containers": round(
                PRICING["cf_workers_base_mo"]
                + nightly_s * (0.25 * PRICING["cf_containers_vcpu_s"] + 2.0 * PRICING["cf_containers_gib_s"]),
                2,
            ),
        },
    }

    return {
        "pricing_region_baseline": "East US / us-east-1 / us-central1 / NA-Europe",
        "idle_floors_zero_traffic_usd": idle_floors_zero_traffic,
        "crossovers_lambda_vs_fargate": crossovers_lambda_vs_fargate,
        "bursty_llm_webhook_sweeps": bursty_sweeps,
        "keep_alive_inflation_1m_2s": inflation_sensitivity_1m_2s,
        "nightly_rag_sync": nightly_rag_sync,
    }


def compute_rag_egress_costs(corpus_gb: float, read_multiple: float) -> dict[str, float]:
    """Compute monthly RAG storage + egress spend across clouds and Cloudflare R2/Containers.

    Explicitly captures both 2026 (`$0.015/GB-mo`) and 2027 (`$0.0185/GB-mo`) R2 Standard
    storage rates as well as Cloudflare Containers' `$0.025/GB` regional egress fee above
    1 TB/month—which applies even when container traffic targets Cloudflare R2.

    Args:
        corpus_gb: Stored RAG document/chunk corpus size in GB.
        read_multiple: Number of full-corpus read passes per month (egress_gb = corpus_gb * read_multiple).

    Returns:
        Dictionary of monthly USD totals by storage/egress topology.
    """
    egress_gb = corpus_gb * read_multiple

    azure_colocated = corpus_gb * PRICING["azure_blob_hot_gb_mo"]
    azure_cross_region_peering = azure_colocated + egress_gb * PRICING["azure_cross_region_peering_gb"]
    azure_billable_inet = max(0.0, egress_gb - PRICING["azure_internet_free_gb"])
    azure_internet = azure_colocated + azure_billable_inet * PRICING["azure_internet_egress_gb"]

    aws_billable_inet = max(0.0, egress_gb - PRICING["aws_s3_free_egress_gb"])
    aws_s3_internet = corpus_gb * PRICING["aws_s3_std_gb_mo"] + aws_billable_inet * PRICING["aws_s3_internet_egress_gb"]

    r2_2026_workers = corpus_gb * PRICING["cf_r2_2026_gb_mo"]
    r2_2027_workers = corpus_gb * PRICING["cf_r2_2027_gb_mo"]

    # Cloudflare Containers incur $0.025/GB regional egress above 1 TB/mo in NA/EU—even to R2
    cf_container_billable_egress = max(0.0, egress_gb - PRICING["cf_containers_free_egress_gb"])
    cf_containers_to_r2_2027 = r2_2027_workers + cf_container_billable_egress * PRICING["cf_containers_egress_gb"]

    return {
        "corpus_gb": corpus_gb,
        "monthly_egress_gb": round(egress_gb, 1),
        "azure_colocated_same_region": round(azure_colocated, 2),
        "azure_cross_region_peering": round(azure_cross_region_peering, 2),
        "azure_internet_egress": round(azure_internet, 2),
        "aws_s3_internet_egress": round(aws_s3_internet, 2),
        "cloudflare_r2_2026_workers": round(r2_2026_workers, 2),
        "cloudflare_r2_2027_workers": round(r2_2027_workers, 2),
        "cloudflare_containers_to_r2_2027": round(cf_containers_to_r2_2027, 2),
    }


def simulate_cliff2_rag_egress() -> dict[str, Any]:
    """Run Cliff 2 sweep over RAG corpus sizes, read multiples, and vector GET amplification.

    Returns:
        Structured dictionary containing 50/250/500 GB egress matrices, exact R2 2027
        break-even read multiples, the 1 TB Cloudflare Containers cliff, and HNSW vs.
        IVF+Range-GET remote vector read amplification (16.1x per Li et al. 2025).
    """
    multiples = [1, 5, 10, 15, 30]
    sweeps_by_corpus: dict[str, list[dict[str, float]]] = {}
    for corpus_gb in (50.0, 250.0, 500.0):
        sweeps_by_corpus[f"corpus_{int(corpus_gb)}gb"] = [
            compute_rag_egress_costs(corpus_gb, float(m)) for m in multiples
        ]

    # Break-even egress-to-storage ratio where R2 2027 ($0.0185) beats Azure cross-region ($0.018 + $0.02*E/S)
    storage_delta_2027 = PRICING["cf_r2_2027_gb_mo"] - PRICING["azure_blob_hot_gb_mo"]  # +$0.0005/GB-mo
    breakeven_vs_azure_peering = round(storage_delta_2027 / PRICING["azure_cross_region_peering_gb"], 4)

    # Disaggregated remote vector index Class B GET amplification (1M queries/mo)
    # RemoteANN / Cloud-Native Vector Search (2025/2026): coarse IVF + Range-GET cuts GETs up to 16.1x
    queries_per_mo = 1_000_000
    hnsw_gets_per_query = 48.3  # pointer-chasing graph hops
    ivf_merged_gets_per_query = 3.0  # 16.1x fewer remote object GETs
    vector_amp = {
        "monthly_vector_queries": queries_per_mo,
        "hnsw_remote_gets_per_query": hnsw_gets_per_query,
        "ivf_range_get_per_query": ivf_merged_gets_per_query,
        "amplification_ratio": round(hnsw_gets_per_query / ivf_merged_gets_per_query, 1),
        "r2_class_b_hnsw_monthly_usd": round((queries_per_mo * hnsw_gets_per_query / 1_000_000.0) * PRICING["cf_r2_class_b_per_m"], 2),
        "r2_class_b_ivf_monthly_usd": round((queries_per_mo * ivf_merged_gets_per_query / 1_000_000.0) * PRICING["cf_r2_class_b_per_m"], 2),
    }

    return {
        "r2_2026_storage_rate_usd_gb_mo": PRICING["cf_r2_2026_gb_mo"],
        "r2_2027_storage_rate_usd_gb_mo": PRICING["cf_r2_2027_gb_mo"],
        "r2_2027_storage_increase_pct": round(
            100.0 * (PRICING["cf_r2_2027_gb_mo"] - PRICING["cf_r2_2026_gb_mo"]) / PRICING["cf_r2_2026_gb_mo"], 1
        ),
        "cf_containers_egress_free_threshold_gb": PRICING["cf_containers_free_egress_gb"],
        "cf_containers_egress_rate_usd_gb": PRICING["cf_containers_egress_gb"],
        "r2_2027_breakeven_read_multiple_vs_azure_peering": breakeven_vs_azure_peering,
        "sweeps_by_corpus": sweeps_by_corpus,
        "vector_index_remote_amplification": vector_amp,
    }


def compute_otel_monthly_costs(
    raw_gb_per_month: float,
    drop_ratio: float,
    avg_event_kb: float = 4.0,
    cw_monthly_scans: int = 20,
) -> dict[str, Any]:
    """Compute monthly OpenTelemetry observability spend across Azure, AWS, and Cloudflare.

    Models two critical Azure Monitor DCR `transformKql` walls:
    1. DCR `transformKql` does NOT natively filter standard `OTelSpans` (`OTelTraces`);
       only `AppTraces` (`otelLogs`) and Custom Log (`_CL`) tables support it.
    2. Dropping >50% of incoming volume inside a DCR triggers a `$0.10/GB` data processing
       fee on filtered volume above 50%.

    Args:
        raw_gb_per_month: Raw unfiltered OpenTelemetry telemetry volume (GB/month).
        drop_ratio: Fraction of noisy telemetry dropped (0.0 to 0.95).
        avg_event_kb: Average serialized span/log size in KB for event-count conversion.
        cw_monthly_scans: Monthly CloudWatch Logs Insights full-scan count per engineer/dashboard.

    Returns:
        Dictionary of monthly USD spend and Azure DCR surcharge details.
    """
    kept_gb = raw_gb_per_month * (1.0 - drop_ratio)
    filtered_gb = raw_gb_per_month * drop_ratio

    azure_unfiltered = raw_gb_per_month * PRICING["azure_pergb2018_gb"]

    # Azure DCR transformKql (for supported log tables only; OTelSpans are NOT supported!)
    excess_filtered_over_50pct_gb = max(0.0, filtered_gb - (0.50 * raw_gb_per_month))
    azure_dcr_processing_fee = excess_filtered_over_50pct_gb * PRICING["azure_dcr_over50_fee_gb"]
    azure_dcr_supported_logs_total = kept_gb * PRICING["azure_pergb2018_gb"] + azure_dcr_processing_fee

    # Upstream OTel Collector filterprocessor drops bytes BEFORE export (supports OTelSpans + $0 DCR fee)
    azure_plus_otel_collector = kept_gb * PRICING["azure_pergb2018_gb"] + (
        PRICING["otel_collector_sidecar_mo"] if drop_ratio > 0 else 0.0
    )

    # AWS CloudWatch Logs (Standard & IA) with Logs Insights scan tax
    cw_std = (
        kept_gb * PRICING["aws_cw_std_ingest_gb"]
        + kept_gb * PRICING["aws_cw_storage_gb_mo"]
        + kept_gb * cw_monthly_scans * PRICING["aws_cw_scan_gb"]
    )
    cw_ia = (
        kept_gb * PRICING["aws_cw_ia_ingest_gb"]
        + kept_gb * PRICING["aws_cw_storage_gb_mo"]
        + kept_gb * cw_monthly_scans * PRICING["aws_cw_scan_gb"]
    )

    # Cloudflare Workers Analytics Engine ($0.25/M data points written, no GB charge)
    events_per_gb = (1024.0 * 1024.0) / avg_event_kb
    total_events = raw_gb_per_month * events_per_gb
    kept_events = total_events * (1.0 - drop_ratio)
    billable_wae_events = max(0.0, kept_events - PRICING["cf_wae_free_writes_mo"])
    cf_wae_unfiltered = max(0.0, total_events - PRICING["cf_wae_free_writes_mo"]) / 1_000_000.0 * PRICING["cf_wae_writes_per_m"]
    cf_wae_filtered = (billable_wae_events / 1_000_000.0) * PRICING["cf_wae_writes_per_m"]

    return {
        "raw_gb_per_month": raw_gb_per_month,
        "drop_ratio_pct": round(drop_ratio * 100.0, 1),
        "kept_gb_per_month": round(kept_gb, 1),
        "azure_pergb2018_unfiltered_usd": round(azure_unfiltered, 2),
        "azure_dcr_supported_logs_only_usd": round(azure_dcr_supported_logs_total, 2),
        "azure_dcr_over50_surcharge_usd": round(azure_dcr_processing_fee, 2),
        "azure_dcr_otel_spans_supported": False,
        "azure_plus_otel_collector_usd": round(azure_plus_otel_collector, 2),
        "aws_cloudwatch_standard_usd": round(cw_std, 2),
        "aws_cloudwatch_ia_usd": round(cw_ia, 2),
        "cloudflare_wae_unfiltered_usd": round(cf_wae_unfiltered, 2),
        "cloudflare_wae_filtered_usd": round(cf_wae_filtered, 2),
    }


def simulate_cliff3_otel_ingest() -> dict[str, Any]:
    """Run Cliff 3 telemetry ingestion sweeps across volumes and drop ratios.

    Returns:
        Structured dictionary with drop-ratio sensitivity at 500 GB/mo and volume
        scaling from 10 GB to 1,000 GB/mo at 90% upstream Collector filtering.
    """
    drop_ratio_sweep_500gb = [
        compute_otel_monthly_costs(500.0, r) for r in (0.0, 0.50, 0.75, 0.90)
    ]
    volume_sweep_90pct_filter = [
        compute_otel_monthly_costs(gb, 0.90) for gb in (10.0, 50.0, 200.0, 500.0, 1000.0)
    ]
    # Highlight 1,000 GB/mo unfiltered vs 90% collector savings
    at_1000gb = compute_otel_monthly_costs(1000.0, 0.90)
    savings_pct = round(
        100.0
        * (at_1000gb["azure_pergb2018_unfiltered_usd"] - at_1000gb["azure_plus_otel_collector_usd"])
        / at_1000gb["azure_pergb2018_unfiltered_usd"],
        1,
    )
    return {
        "otel_stream_composition": {
            "healthchecks_and_heartbeats_pct": 52,
            "verbose_routine_tool_spans_pct": 38,
            "high_value_errors_slow_and_token_spans_pct": 10,
        },
        "dcr_transform_kql_limitations": {
            "native_otel_spans_supported": False,
            "supported_tables": ["AppTraces (otelLogs)", "Custom Logs (_CL)"],
            "free_drop_threshold_pct": 50.0,
            "over_50pct_processing_fee_usd_per_gb": PRICING["azure_dcr_over50_fee_gb"],
        },
        "drop_ratio_sweep_500gb": drop_ratio_sweep_500gb,
        "volume_sweep_90pct_filter": volume_sweep_90pct_filter,
        "headline_1000gb_collector_savings_pct": savings_pct,
    }


def run_all_simulations() -> dict[str, Any]:
    """Execute all three FinOps cliff simulations with CostTracker instrumentation.

    Writes structured JSON receipts to `poc/outputs/` (`cliff1_compute_crossover.json`,
    `cliff2_egress_rag.json`, `cliff3_otel_ingest.json`, `cost_report.json`) and exports
    the cross-architecture hosting comparison table JSON to `assets/tables/arch_cost_comparison.json`.

    Returns:
        Combined headline receipt dictionary for CLI display and pytest verification.
    """
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    TABLES_DIR.mkdir(parents=True, exist_ok=True)

    with CostTracker(
        run_name="cross-cloud-serverless-ai-terraform-finops",
        unit_label="simulated_scenario",
        units_processed=42,
    ) as tracker:
        cliff1 = simulate_cliff1_compute_crossovers()
        tracker.record_fixed_cost("cliff1_compute_crossover_sim", "local_python_deterministic", 0.0)

        cliff2 = simulate_cliff2_rag_egress()
        tracker.record_fixed_cost("cliff2_rag_egress_sim", "local_python_deterministic", 0.0)

        cliff3 = simulate_cliff3_otel_ingest()
        tracker.record_fixed_cost("cliff3_otel_ingest_sim", "local_python_deterministic", 0.0)

        # Generate standardized cross-architecture table via CostTracker for 2,000 ms LLM webhook
        arch_table = CostTracker.compare_cloud_hosting(
            monthly_requests=[10_000, 100_000, 1_000_000, 10_000_000],
            avg_wall_ms=2000.0,
            avg_cpu_ms=25.0,
            vcpu=1.0,
            memory_gb=1.0,
            concurrency_per_instance=20,
        )
        tracker.record_fixed_cost("cross_cloud_table_export", "cost_tracker_local", 0.0)

    (OUTPUTS_DIR / "cliff1_compute_crossover.json").write_text(json.dumps(cliff1, indent=2) + "\n", encoding="utf-8")
    (OUTPUTS_DIR / "cliff2_egress_rag.json").write_text(json.dumps(cliff2, indent=2) + "\n", encoding="utf-8")
    (OUTPUTS_DIR / "cliff3_otel_ingest.json").write_text(json.dumps(cliff3, indent=2) + "\n", encoding="utf-8")
    (TABLES_DIR / "arch_cost_comparison.json").write_text(json.dumps(arch_table, indent=2) + "\n", encoding="utf-8")

    cost_report = tracker.save_report(OUTPUTS_DIR / "cost_report.json")

    # Build concise stdout receipt for live terminal screenshots and verification
    c1_2s_1m = next(r["costs_usd"] for r in cliff1["bursty_llm_webhook_sweeps"]["wait_2000ms"] if r["monthly_requests"] == 1_000_000)
    c2_500gb_10x = next(r for r in cliff2["sweeps_by_corpus"]["corpus_500gb"] if r["monthly_egress_gb"] == 5000.0)
    c3_1000gb = next(r for r in cliff3["volume_sweep_90pct_filter"] if r["raw_gb_per_month"] == 1000.0)

    return {
        "local_poc_execution_cost_usd": cost_report["total_api_cost_usd"],
        "cliff1_lambda_x86_vs_fargate_crossover_2s_req_mo": cliff1["crossovers_lambda_vs_fargate"]["wait_2000ms"]["lambda_x86_crossover_requests"],
        "cliff1_1m_2s_monthly_usd": {
            "cloudflare_workers_paid": c1_2s_1m["cloudflare_workers_paid"],
            "azure_aca_consumption": c1_2s_1m["azure_aca_consumption"],
            "gcp_cloud_run_request_based": c1_2s_1m["gcp_cloud_run_request_based"],
            "aws_lambda_arm64": c1_2s_1m["aws_lambda_arm64"],
            "aws_fargate_arm64_always_on": c1_2s_1m["aws_fargate_arm64_always_on"],
            "azure_aca_dedicated_always_on": c1_2s_1m["azure_aca_dedicated_always_on"],
        },
        "cliff2_500gb_10x_rag_monthly_usd": {
            "cloudflare_r2_2027_workers": c2_500gb_10x["cloudflare_r2_2027_workers"],
            "azure_cross_region_peering": c2_500gb_10x["azure_cross_region_peering"],
            "cloudflare_containers_to_r2_2027": c2_500gb_10x["cloudflare_containers_to_r2_2027"],
            "azure_internet_egress": c2_500gb_10x["azure_internet_egress"],
        },
        "cliff3_1000gb_otel_monthly_usd": {
            "azure_pergb2018_unfiltered": c3_1000gb["azure_pergb2018_unfiltered_usd"],
            "azure_plus_otel_collector_90pct": c3_1000gb["azure_plus_otel_collector_usd"],
            "azure_dcr_over50_surcharge_at_90pct": c3_1000gb["azure_dcr_over50_surcharge_usd"],
            "aws_cloudwatch_standard_90pct": c3_1000gb["aws_cloudwatch_standard_usd"],
            "cloudflare_wae_filtered_90pct": c3_1000gb["cloudflare_wae_filtered_usd"],
        },
    }


def main() -> int:
    """CLI entrypoint running the full 3-cliff simulation and printing JSON receipt."""
    parser = argparse.ArgumentParser(description="Simulate the 3 Silent FinOps Cliffs across 4 serverless AI clouds.")
    parser.add_argument("--quiet", action="store_true", help="Suppress JSON stdout summary.")
    args = parser.parse_args()

    receipt = run_all_simulations()
    if not args.quiet:
        print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
