"""Experiment 2: Normalized 10K -> 100M Monthly Docs FinOps Crossover Model.

Uses `shared/poc_tools/cost_tracker.py` (`CostTracker`) to produce apples-to-apples monthly
USD comparisons across 5 monthly document volumes (10K, 100K, 1M, 10M, 100M) and 3 document
length regimes (300, 1,500, and 4,000 tokens):
- CPU TF-IDF + Calibrated Linear Container (AWS Fargate / Cloud Run baseline)
- Self-Hosted 66M DistilBERT (ONNX CPU Container vs. Single T4 GPU)
- Snowflake Cortex Mixtral 8x7b (Medium Simplified Formula vs. Full Formula + Warehouse Credits)
- Anthropic Claude Haiku (Uncached API vs. 0.10x Prompt-Cached Static Rubric)
- Frontier LLM (Claude Sonnet / GPT-5.5 Class, 0.10x Cached Rubric)
- Confidence-Cascaded Hybrid Router (~85% CPU TF-IDF / ~15% Uncertain Boundary LLM)
"""

from __future__ import annotations

import math
from pathlib import Path
import sys
from typing import Any

# Resolve shared/poc_tools/cost_tracker.py from studio or public monorepo root, with safe fallback
_REPO_CANDIDATES = [
    Path(__file__).resolve().parents[4] / "shared" / "poc_tools",
    Path(__file__).resolve().parents[3] / "shared" / "poc_tools",
]
for _cand in _REPO_CANDIDATES:
    if (_cand / "cost_tracker.py").exists() and str(_cand) not in sys.path:
        sys.path.insert(0, str(_cand))
        break

try:
    from cost_tracker import CostTracker, DEFAULT_MODEL_RATES_PER_1M  # type: ignore
except ImportError:  # pragma: no cover — fallback only if run in an isolated copy without shared/
    DEFAULT_MODEL_RATES_PER_1M = {
        "claude-sonnet": {"input": 3.00, "cached_input": 0.30, "output": 15.00},
        "claude-haiku": {"input": 0.80, "cached_input": 0.08, "output": 4.00},
    }
    CostTracker = None  # type: ignore


MONTHLY_VOLUMES = [10_000, 100_000, 1_000_000, 10_000_000, 100_000_000]
DOC_LENGTHS = [300, 1500, 4000]

# Verified public pricing constants (USD per 1M tokens / compute unit)
STATIC_RUBRIC_TOKENS = 450
OUTPUT_JSON_TOKENS = 60  # {"score": 87, "reason": "Brief 25-word policy explanation."}

# Snowflake Cortex Mixtral 8x7b: 0.22 AI Credits / 1M tokens * $2.00/credit = $0.44 / 1M tokens
SNOWFLAKE_MIXTRAL_PER_1M = 0.44
SNOWFLAKE_XS_WAREHOUSE_PER_HR = 2.00  # 1 credit/hr at $2.00 Standard Edition
SNOWFLAKE_ROWS_PER_HR_XS = 180_000  # Realistic concurrent SQL batch throughput on XS warehouse

# Container / GPU monthly baselines (730 hrs/month)
FARGATE_1VCPU_1GB_MONTHLY = 32.35  # Matches CLOUD_COMPUTE_PROFILES in shared/poc_tools/cost_tracker.py
T4_GPU_MONTHLY = 0.526 * 730.0  # AWS g4dn.xlarge on-demand ($383.98/mo)

# Capacity ceilings per single container / GPU at safe 50% sustained utilization
CPU_TFIDF_DOCS_PER_MONTH_PER_CONTAINER = 45_000_000  # ~0.35 ms/doc -> ~35M-45M docs/mo with headroom
DISTILBERT_ONNX_CPU_DOCS_PER_MONTH_PER_CONTAINER = 2_000_000  # ~14.5 ms/doc -> ~2M docs/mo per 1-vCPU pod
DISTILBERT_T4_GPU_DOCS_PER_MONTH_PER_GPU = 300_000_000  # Batched 66M encoder > 220 docs/sec


def compute_monthly_architecture_costs(
    monthly_docs: int,
    doc_tokens: int,
    cascade_escalation_rate: float = 0.15,
) -> dict[str, float]:
    """Compute apples-to-apples monthly USD across all 8 classification architectures.

    Args:
        monthly_docs: Total documents classified per month.
        doc_tokens: Average document body length in tokens (300, 1,500, or 4,000).
        cascade_escalation_rate: Fraction of uncertain docs escalated from CPU to LLM.

    Returns:
        Dictionary mapping plain-English architecture names to monthly USD spend.
    """
    # 1. CPU TF-IDF + Calibrated Linear Container (scale-to-zero Cloud Run below 250K, always-warm Fargate above)
    if monthly_docs <= 100_000:
        # Scale-to-zero Cloud Run / ACA consumption: ~0.4 ms/doc + $0.40/M reqs + tiny floor
        cpu_tfidf_usd = max(1.50, (monthly_docs / 1_000_000.0) * 0.40 + (monthly_docs * 0.0004) * 0.000027)
    else:
        n_pods = max(1, math.ceil(monthly_docs / CPU_TFIDF_DOCS_PER_MONTH_PER_CONTAINER))
        cpu_tfidf_usd = n_pods * FARGATE_1VCPU_1GB_MONTHLY

    # 2. 66M DistilBERT (ONNX CPU Container)
    if monthly_docs <= 100_000:
        distilbert_cpu_usd = max(4.50, (monthly_docs * 0.015) * 0.000030 + (monthly_docs / 1_000_000.0) * 0.40)
    else:
        n_onnx_pods = max(1, math.ceil(monthly_docs / DISTILBERT_ONNX_CPU_DOCS_PER_MONTH_PER_CONTAINER))
        distilbert_cpu_usd = n_onnx_pods * FARGATE_1VCPU_1GB_MONTHLY

    # 3. 66M DistilBERT (Single T4 GPU — fixed floor, massive throughput)
    n_gpus = max(1, math.ceil(monthly_docs / DISTILBERT_T4_GPU_DOCS_PER_MONTH_PER_GPU))
    distilbert_gpu_usd = n_gpus * T4_GPU_MONTHLY

    # 4a. Snowflake Cortex Mixtral 8x7b — Medium Simplified Formula (Prompt tokens ONLY, no content/output/WH)
    sf_simplified_usd = (monthly_docs * STATIC_RUBRIC_TOKENS / 1_000_000.0) * SNOWFLAKE_MIXTRAL_PER_1M

    # 4b. Snowflake Cortex Mixtral 8x7b — Full Formula (Prompt + Content + Output + XS Warehouse Compute)
    sf_tokens_per_doc = STATIC_RUBRIC_TOKENS + doc_tokens + OUTPUT_JSON_TOKENS
    sf_ai_credits_usd = (monthly_docs * sf_tokens_per_doc / 1_000_000.0) * SNOWFLAKE_MIXTRAL_PER_1M
    sf_warehouse_hours = max(0.25, monthly_docs / SNOWFLAKE_ROWS_PER_HR_XS)
    sf_warehouse_usd = sf_warehouse_hours * SNOWFLAKE_XS_WAREHOUSE_PER_HR
    sf_full_usd = sf_ai_credits_usd + sf_warehouse_usd

    # 5a. Claude Haiku — Uncached API (full rubric + body input + output)
    haiku_rates = DEFAULT_MODEL_RATES_PER_1M["claude-haiku"]
    haiku_uncached_usd = (
        (monthly_docs * (STATIC_RUBRIC_TOKENS + doc_tokens) / 1_000_000.0) * haiku_rates["input"]
        + (monthly_docs * OUTPUT_JSON_TOKENS / 1_000_000.0) * haiku_rates["output"]
    )

    # 5b. Claude Haiku — 0.10x Prompt-Cached Rubric (only static rubric gets 0.10x; body stays uncached!)
    haiku_cached_usd = (
        (monthly_docs * STATIC_RUBRIC_TOKENS / 1_000_000.0) * haiku_rates["cached_input"]
        + (monthly_docs * doc_tokens / 1_000_000.0) * haiku_rates["input"]
        + (monthly_docs * OUTPUT_JSON_TOKENS / 1_000_000.0) * haiku_rates["output"]
    )

    # 6. Frontier LLM (Claude Sonnet / GPT-5.5 Class, 0.10x Cached Rubric)
    frontier_rates = DEFAULT_MODEL_RATES_PER_1M["claude-sonnet"]
    frontier_cached_usd = (
        (monthly_docs * STATIC_RUBRIC_TOKENS / 1_000_000.0) * frontier_rates["cached_input"]
        + (monthly_docs * doc_tokens / 1_000_000.0) * frontier_rates["input"]
        + (monthly_docs * OUTPUT_JSON_TOKENS / 1_000_000.0) * frontier_rates["output"]
    )

    # 7. Confidence-Cascaded Hybrid Router (CPU TF-IDF + escalates uncertain ~15% band to Cached Haiku)
    cascade_llm_docs = monthly_docs * cascade_escalation_rate
    cascade_llm_usd = (
        (cascade_llm_docs * STATIC_RUBRIC_TOKENS / 1_000_000.0) * haiku_rates["cached_input"]
        + (cascade_llm_docs * doc_tokens / 1_000_000.0) * haiku_rates["input"]
        + (cascade_llm_docs * OUTPUT_JSON_TOKENS / 1_000_000.0) * haiku_rates["output"]
    )
    cascade_hybrid_usd = cpu_tfidf_usd + cascade_llm_usd

    return {
        "CPU TF-IDF + Calibrated Linear": round(cpu_tfidf_usd, 2),
        "66M DistilBERT (ONNX CPU)": round(distilbert_cpu_usd, 2),
        "66M DistilBERT (Single T4 GPU)": round(distilbert_gpu_usd, 2),
        "Snowflake Mixtral (Medium Simplified Formula)": round(sf_simplified_usd, 2),
        "Snowflake Mixtral (Full + Warehouse)": round(sf_full_usd, 2),
        "Claude Haiku (Uncached API)": round(haiku_uncached_usd, 2),
        "Claude Haiku (0.10x Cached Rubric)": round(haiku_cached_usd, 2),
        "Frontier LLM (Sonnet/GPT-5.5 Cached)": round(frontier_cached_usd, 2),
        "Confidence-Cascaded Hybrid Router": round(cascade_hybrid_usd, 2),
    }


def _find_crossover_volume(doc_tokens: int, cascade_escalation_rate: float) -> dict[str, Any]:
    """Compute exact monthly document crossover points where classical/distilled tiers overtake LLMs."""
    # Exact analytical break-even where Snowflake Full Mixtral exceeds 1 always-warm Fargate CPU pod ($32.35)
    sf_per_doc = ((STATIC_RUBRIC_TOKENS + doc_tokens + OUTPUT_JSON_TOKENS) / 1_000_000.0) * SNOWFLAKE_MIXTRAL_PER_1M + (
        SNOWFLAKE_XS_WAREHOUSE_PER_HR / SNOWFLAKE_ROWS_PER_HR_XS
    )
    haiku_rates = DEFAULT_MODEL_RATES_PER_1M["claude-haiku"]
    haiku_cached_per_doc = (
        (STATIC_RUBRIC_TOKENS / 1_000_000.0) * haiku_rates["cached_input"]
        + (doc_tokens / 1_000_000.0) * haiku_rates["input"]
        + (OUTPUT_JSON_TOKENS / 1_000_000.0) * haiku_rates["output"]
    )
    frontier_rates = DEFAULT_MODEL_RATES_PER_1M["claude-sonnet"]
    frontier_per_doc = (
        (STATIC_RUBRIC_TOKENS / 1_000_000.0) * frontier_rates["cached_input"]
        + (doc_tokens / 1_000_000.0) * frontier_rates["input"]
        + (OUTPUT_JSON_TOKENS / 1_000_000.0) * frontier_rates["output"]
    )

    return {
        "doc_tokens": doc_tokens,
        "cpu_fargate_beats_snowflake_mixtral_above_docs_per_mo": int(math.ceil(FARGATE_1VCPU_1GB_MONTHLY / sf_per_doc)),
        "cpu_fargate_beats_cached_haiku_above_docs_per_mo": int(math.ceil(FARGATE_1VCPU_1GB_MONTHLY / haiku_cached_per_doc)),
        "cpu_fargate_beats_frontier_llm_above_docs_per_mo": int(math.ceil(FARGATE_1VCPU_1GB_MONTHLY / frontier_per_doc)),
        "t4_gpu_distilbert_beats_snowflake_mixtral_above_docs_per_mo": int(math.ceil(T4_GPU_MONTHLY / sf_per_doc)),
        "t4_gpu_distilbert_beats_cached_haiku_above_docs_per_mo": int(math.ceil(T4_GPU_MONTHLY / haiku_cached_per_doc)),
        "cascade_savings_pct_vs_cached_haiku_at_10m": round(
            (1.0 - (FARGATE_1VCPU_1GB_MONTHLY + 10_000_000 * cascade_escalation_rate * haiku_cached_per_doc)
             / (10_000_000 * haiku_cached_per_doc)) * 100.0,
            2,
        ),
    }


def run_finops_crossover_audit(
    cascade_escalation_rate: float = 0.15,
    measured_cpu_p50_ms: float = 0.35,
) -> dict[str, Any]:
    """Build the full 10K-to-100M FinOps matrix and record PoC run spend via CostTracker.

    Args:
        cascade_escalation_rate: Measured uncertain-band escalation fraction from Experiment 1.
        measured_cpu_p50_ms: Measured local CPU TF-IDF inference p50 latency in ms.

    Returns:
        Structured FinOps report suitable for saving to ``poc/outputs/cost_report.json``.
    """
    # Track actual PoC local replay spend ($0.00) with shared/poc_tools/cost_tracker.py
    poc_tracker_summary: dict[str, Any]
    cloud_hosting_matrix: dict[str, Any] = {}
    if CostTracker is not None:
        with CostTracker(
            run_name="medium-microsoft-classifiers-vs-llm-rag-audit",
            unit_label="document",
            units_processed=4000,
        ) as tracker:
            tracker.record_fixed_cost(
                label="local_deterministic_python_replay",
                service="local-cpu-scikit-learn",
                cost_usd=0.0,
                latency_ms=measured_cpu_p50_ms,
            )
            poc_tracker_summary = tracker.summary_dict()
        cloud_hosting_matrix = CostTracker.compare_cloud_hosting(
            monthly_requests=[10_000, 100_000, 1_000_000, 10_000_000],
            avg_wall_ms=max(1.0, measured_cpu_p50_ms),
            avg_cpu_ms=max(0.35, measured_cpu_p50_ms),
            vcpu=1.0,
            memory_gb=1.0,
            concurrency_per_instance=20,
        )
    else:  # pragma: no cover
        poc_tracker_summary = {"total_api_cost_usd": 0.0, "units_processed": 4000}

    # Build full 3 lengths x 5 volumes matrix
    matrix_by_length: dict[str, dict[str, dict[str, float]]] = {}
    crossovers: dict[str, dict[str, Any]] = {}
    for tok_len in DOC_LENGTHS:
        vol_map: dict[str, dict[str, float]] = {}
        for vol in MONTHLY_VOLUMES:
            vol_map[str(vol)] = compute_monthly_architecture_costs(
                monthly_docs=vol,
                doc_tokens=tok_len,
                cascade_escalation_rate=cascade_escalation_rate,
            )
        matrix_by_length[f"{tok_len}_tokens"] = vol_map
        crossovers[f"{tok_len}_tokens"] = _find_crossover_volume(tok_len, cascade_escalation_rate)

    # Highlight canonical 1,500-token article benchmark ratios at 10M and 100M monthly docs
    c_1500_10m = matrix_by_length["1500_tokens"]["10000000"]
    c_1500_100m = matrix_by_length["1500_tokens"]["100000000"]
    c_1500_1m = matrix_by_length["1500_tokens"]["1000000"]

    # Calculate how much Medium's simplified formula underestimates real 1,500-token Snowflake Cortex spend
    medium_formula_underestimate_ratio = round(
        c_1500_1m["Snowflake Mixtral (Full + Warehouse)"]
        / max(0.01, c_1500_1m["Snowflake Mixtral (Medium Simplified Formula)"]),
        2,
    )

    # Calculate exact share of Cached Haiku cost consumed by uncached document body at 1,500 tokens
    haiku_rates = DEFAULT_MODEL_RATES_PER_1M["claude-haiku"]
    cached_rubric_part = STATIC_RUBRIC_TOKENS * haiku_rates["cached_input"]
    uncached_body_part = 1500 * haiku_rates["input"]
    output_part = OUTPUT_JSON_TOKENS * haiku_rates["output"]
    body_share_pct = round((uncached_body_part / (cached_rubric_part + uncached_body_part + output_part)) * 100.0, 1)

    return {
        "poc_local_run_cost_usd": 0.0,
        "cost_tracker_receipt": poc_tracker_summary,
        "assumptions": {
            "static_rubric_tokens": STATIC_RUBRIC_TOKENS,
            "output_json_tokens": OUTPUT_JSON_TOKENS,
            "snowflake_mixtral_usd_per_1m_tokens": SNOWFLAKE_MIXTRAL_PER_1M,
            "snowflake_xs_warehouse_usd_per_hr": SNOWFLAKE_XS_WAREHOUSE_PER_HR,
            "fargate_1vcpu_1gb_monthly_usd": FARGATE_1VCPU_1GB_MONTHLY,
            "t4_gpu_monthly_usd": round(T4_GPU_MONTHLY, 2),
            "cascade_escalation_rate": round(cascade_escalation_rate, 4),
        },
        "monthly_cost_matrix_usd": matrix_by_length,
        "crossover_thresholds": crossovers,
        "headline_multipliers_1500_tokens": {
            "snowflake_mixtral_vs_cpu_tfidf_at_10m": round(
                c_1500_10m["Snowflake Mixtral (Full + Warehouse)"]
                / max(0.01, c_1500_10m["CPU TF-IDF + Calibrated Linear"]),
                1,
            ),
            "cached_haiku_vs_cpu_tfidf_at_10m": round(
                c_1500_10m["Claude Haiku (0.10x Cached Rubric)"]
                / max(0.01, c_1500_10m["CPU TF-IDF + Calibrated Linear"]),
                1,
            ),
            "frontier_llm_vs_cpu_tfidf_at_10m": round(
                c_1500_10m["Frontier LLM (Sonnet/GPT-5.5 Cached)"]
                / max(0.01, c_1500_10m["CPU TF-IDF + Calibrated Linear"]),
                1,
            ),
            "frontier_llm_vs_t4_distilbert_at_10m": round(
                c_1500_10m["Frontier LLM (Sonnet/GPT-5.5 Cached)"]
                / max(0.01, c_1500_10m["66M DistilBERT (Single T4 GPU)"]),
                1,
            ),
            "frontier_llm_vs_t4_distilbert_at_100m": round(
                c_1500_100m["Frontier LLM (Sonnet/GPT-5.5 Cached)"]
                / max(0.01, c_1500_100m["66M DistilBERT (Single T4 GPU)"]),
                1,
            ),
            "medium_simplified_formula_underestimate_ratio_1500tok": medium_formula_underestimate_ratio,
            "uncached_body_share_of_cached_haiku_bill_1500tok_pct": body_share_pct,
        },
        "cloud_hosting_cpu_classifier_comparison": cloud_hosting_matrix,
    }
