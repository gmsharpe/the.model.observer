#!/usr/bin/env python3
"""Experiment 4: Cross-Cloud OTel Ingest FinOps Cliff & GenAI Cached-Token Audit.

Extends the Capital One EKS Cell Architecture + OpenTelemetry audit with two
$0.00-runnable deterministic audits spanning AWS, Azure, and Cloudflare:

1. **Cross-Cloud OTel Ingest FinOps Cliff** (`50`, `500`, and `5,000` RPS):
   Compares unsampled OpenTelemetry ingestion (100% raw spans, 12 spans/req,
   1.0 KB/span) across:
   - Azure Monitor Log Analytics `PerGB2018` ($2.30/GB East US; $2.76/GB high region)
   - AWS CloudWatch Logs Standard ($0.50/GB ingest + $0.03/GB-mo storage)
   - Azure Monitor Rate-Limited (`5 traces/sec` healthy + 1.5% error tail) +
     OTel Collector `filterprocessor` + Azure DCR `transformKql` edge-drop (35%
     payload/row trim, staying under Azure's 50% free filter threshold)
   - Cloudflare Workers Analytics Engine ($5/mo base + $0.25/1M data points
     written, 100k writes/day free, $0/GB storage — 100% trace-level coverage)

2. **Normalized `gen_ai.usage` Cached-Token Double-Counting Audit**:
   Reproduces two 2026 production telemetry bugs (`pydantic-ai#4364` and
   `langfuse#13571`) where central OTel collectors aggregating AI cell spans
   double-count or drop `gen_ai.usage.cache_read.input_tokens`, inflating
   reported LLM bills by +117.9% to +145.3%, and verifies a deterministic
   normalizer that achieves 0.0% phantom cost delta across Anthropic & OpenAI.

CLI Usage:
    python app/azure_dcr_otel_genai_audit.py
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import time
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
DEFAULT_OUTPUT_PATH = POC_DIR / "outputs" / "azure_dcr_otel_genai_receipt.json"

# Shared telemetry constants aligned with app/otel_sim.py
SPANS_PER_REQUEST = 12
KB_PER_SPAN = 1.0
SECONDS_PER_MONTH = 30.0 * 86_400.0  # 2,592,000 sec/month
ERROR_SLOW_TAIL_RATE = 0.015         # 1.5% error/slow traces preserved 100%

# Official 2026 Cross-Cloud Ingestion Pricing (from research/sources.json)
AZURE_PERGB2018_USD_PER_GB = 2.30          # East US Log Analytics Analytics tier
AZURE_PERGB2018_HIGH_REGION_USD_PER_GB = 2.76  # Higher-cost Azure regions (e.g., West Europe)
AZURE_FREE_GRANT_GB = 5.0                  # 5 GB/month free grant
AZURE_DCR_OVER50_FEE_USD_PER_GB = 0.10     # $0.10/GB processing fee only on volume filtered >50%
AZURE_RATE_LIMIT_TRACES_PER_SEC = 5.0      # Azure Monitor OTel Distro default (5 traces/sec)
AZURE_DCR_TRANSFORM_DROP_FRACTION = 0.35   # 35% row/payload trim via DCR transformKql (<50% free cap)

AWS_CLOUDWATCH_INGEST_USD_PER_GB = 0.50    # us-east-1 CloudWatch Logs Standard ingest
AWS_CLOUDWATCH_STORAGE_USD_PER_GB = 0.03   # 30-day archive/storage per GB-month
AWS_CLOUDWATCH_FREE_GB = 5.0

CF_WORKERS_PAID_BASE_USD = 5.00
CF_WAE_USD_PER_MILLION_WRITES = 0.25       # Workers Analytics Engine writes ($0/GB storage)
CF_WAE_FREE_MILLION_WRITES_MONTH = 3.0     # 100,000 writes/day * 30 days = 3.0M/mo

CROSS_CLOUD_RPS_TIERS: tuple[int, ...] = (50, 500, 5000)


@dataclass(frozen=True)
class ModelRatesPerMillion:
    """Published 2026 LLM token rates (USD per 1,000,000 tokens)."""

    provider: str
    model: str
    input_uncached_usd: float
    cache_read_usd: float
    cache_creation_usd: float
    output_usd: float


MODEL_RATES: dict[str, ModelRatesPerMillion] = {
    "anthropic": ModelRatesPerMillion(
        provider="anthropic",
        model="claude-sonnet-4",
        input_uncached_usd=3.00,
        cache_read_usd=0.30,       # 0.1x base input rate
        cache_creation_usd=3.75,   # 1.25x base input rate (5-minute TTL)
        output_usd=15.00,
    ),
    "openai": ModelRatesPerMillion(
        provider="openai",
        model="gpt-4o",
        input_uncached_usd=2.50,
        cache_read_usd=1.25,       # 0.5x base input rate
        cache_creation_usd=2.50,   # OpenAI automatic caching has no write surcharge
        output_usd=10.00,
    ),
}

# Verified Azure Monitor DCR transformKql & OTel Collector OTTL reference rules
AZURE_DCR_TRANSFORM_KQL = (
    "source\n"
    "| where SeverityText !in ('Trace', 'Debug') "
    "and not(Body has_any ('/healthz', '/readyz', 'Heartbeat'))\n"
    "| project-away Attributes_RawPayload, Resource_ProcessCommandArgs"
)


def compute_cross_cloud_otel_ingest_tier(rps: int) -> dict[str, Any]:
    """Price monthly OTel ingestion across AWS, Azure, and Cloudflare at a given RPS.

    Args:
        rps: Sustained regional or cell request rate (requests per second).

    Returns:
        Dictionary comparing unsampled Azure Monitor PerGB2018, unsampled AWS
        CloudWatch Logs, Azure Monitor 5 traces/sec + DCR transformKql edge-drop,
        and Cloudflare Workers Analytics Engine (100% trace-level & span-level).
    """
    raw_traces_month = rps * SECONDS_PER_MONTH
    raw_spans_month = raw_traces_month * SPANS_PER_REQUEST
    raw_gb_month = (raw_spans_month * KB_PER_SPAN) / 1_000_000.0
    raw_millions_traces = raw_traces_month / 1_000_000.0
    raw_millions_spans = raw_spans_month / 1_000_000.0

    # 1. Azure Monitor PerGB2018 — 100% Unsampled Raw Ingestion
    azure_raw_billable_gb = max(0.0, raw_gb_month - AZURE_FREE_GRANT_GB)
    azure_raw_usd = azure_raw_billable_gb * AZURE_PERGB2018_USD_PER_GB
    azure_raw_high_region_usd = azure_raw_billable_gb * AZURE_PERGB2018_HIGH_REGION_USD_PER_GB

    # 2. AWS CloudWatch Logs Standard — 100% Unsampled Raw Ingestion + 30d Storage
    aws_cw_billable_gb = max(0.0, raw_gb_month - AWS_CLOUDWATCH_FREE_GB)
    aws_cw_raw_usd = (
        aws_cw_billable_gb * AWS_CLOUDWATCH_INGEST_USD_PER_GB
        + raw_gb_month * AWS_CLOUDWATCH_STORAGE_USD_PER_GB
    )

    # 3. Azure Monitor Rate-Limited (5 traces/sec) + Error Tail (1.5%) + DCR transformKql (35% trim)
    # Upstream OTel Collector filterprocessor + rate-limiting caps healthy traces at 5/sec while
    # preserving 100% of 1.5% error/slow traces; DCR transformKql trims 35% noisy log/payload bytes
    # (<50% free filter band -> $0.00/GB DCR transform surcharge).
    sampled_traces_sec = min(float(rps), AZURE_RATE_LIMIT_TRACES_PER_SEC + (rps * ERROR_SLOW_TAIL_RATE))
    pre_dcr_gb_month = (sampled_traces_sec * SPANS_PER_REQUEST * KB_PER_SPAN * SECONDS_PER_MONTH) / 1_000_000.0
    post_dcr_gb_month = pre_dcr_gb_month * (1.0 - AZURE_DCR_TRANSFORM_DROP_FRACTION)
    azure_dcr_processing_fee_usd = (
        max(0.0, AZURE_DCR_TRANSFORM_DROP_FRACTION - 0.50) * pre_dcr_gb_month * AZURE_DCR_OVER50_FEE_USD_PER_GB
    )
    azure_opt_billable_gb = max(0.0, post_dcr_gb_month - AZURE_FREE_GRANT_GB)
    azure_opt_usd = azure_opt_billable_gb * AZURE_PERGB2018_USD_PER_GB + azure_dcr_processing_fee_usd
    azure_opt_high_region_usd = (
        azure_opt_billable_gb * AZURE_PERGB2018_HIGH_REGION_USD_PER_GB + azure_dcr_processing_fee_usd
    )

    # Counterfactual: shipping 100% raw logs directly into DCR transformKql and dropping 95%
    # triggers Azure's $0.10/GB processing fee on the (95% - 50% = 45%) filtered volume above 50%.
    dcr_naive_over50_surcharge_usd = raw_gb_month * (0.95 - 0.50) * AZURE_DCR_OVER50_FEE_USD_PER_GB

    # 4. Cloudflare Workers Analytics Engine (100% trace-level: 1 structured row per request)
    cf_trace_billable_m = max(0.0, raw_millions_traces - CF_WAE_FREE_MILLION_WRITES_MONTH)
    cf_trace_usd = CF_WORKERS_PAID_BASE_USD + cf_trace_billable_m * CF_WAE_USD_PER_MILLION_WRITES

    # Secondary Cloudflare reference: 1 row per raw span (12x writes, still $0/GB storage)
    cf_span_billable_m = max(0.0, raw_millions_spans - CF_WAE_FREE_MILLION_WRITES_MONTH)
    cf_span_usd = CF_WORKERS_PAID_BASE_USD + cf_span_billable_m * CF_WAE_USD_PER_MILLION_WRITES

    azure_monthly_savings_usd = azure_raw_usd - azure_opt_usd
    azure_savings_pct = (azure_monthly_savings_usd / azure_raw_usd) * 100.0 if azure_raw_usd > 0 else 0.0

    return {
        "rps": rps,
        "raw_gb_per_month": round(raw_gb_month, 2),
        "raw_millions_traces_per_month": round(raw_millions_traces, 2),
        "azure_pergb2018_unsampled_usd": round(azure_raw_usd, 2),
        "azure_pergb2018_unsampled_high_region_usd": round(azure_raw_high_region_usd, 2),
        "aws_cloudwatch_unsampled_usd": round(aws_cw_raw_usd, 2),
        "azure_5tps_dcr_edge_filtered_gb": round(post_dcr_gb_month, 2),
        "azure_5tps_dcr_processing_fee_usd": round(azure_dcr_processing_fee_usd, 2),
        "azure_5tps_dcr_edge_filtered_usd": round(azure_opt_usd, 2),
        "azure_5tps_dcr_edge_filtered_high_region_usd": round(azure_opt_high_region_usd, 2),
        "azure_dcr_naive_95pct_over50_surcharge_usd": round(dcr_naive_over50_surcharge_usd, 2),
        "azure_monthly_savings_usd": round(azure_monthly_savings_usd, 2),
        "azure_savings_pct": round(azure_savings_pct, 2),
        "cloudflare_wae_100pct_trace_usd": round(cf_trace_usd, 2),
        "cloudflare_wae_100pct_span_usd": round(cf_span_usd, 2),
        "azure_raw_vs_cf_trace_ratio": round(azure_raw_usd / max(0.01, cf_trace_usd), 1),
        "aws_cw_vs_cf_trace_ratio": round(aws_cw_raw_usd / max(0.01, cf_trace_usd), 1),
    }


def _bill_tokens_usd(
    rates: ModelRatesPerMillion,
    uncached_input: int,
    cache_read: int,
    cache_creation: int,
    output_tokens: int,
) -> float:
    """Compute exact USD cost for disjoint token buckets."""
    return (
        (uncached_input * rates.input_uncached_usd)
        + (cache_read * rates.cache_read_usd)
        + (cache_creation * rates.cache_creation_usd)
        + (output_tokens * rates.output_usd)
    ) / 1_000_000.0


def normalize_genai_span_usage(span_attrs: dict[str, Any]) -> dict[str, Any]:
    """Deterministically normalize OTel/OpenInference `gen_ai.usage.*` span attributes.

    Prevents both production metering bugs:
      - ``pydantic-ai#4364``: When `gen_ai.usage.input_tokens` already includes
        cached tokens (OpenTelemetry GenAI SemConv / OpenAI convention), subtracts
        `cache_read` and `cache_creation` so uncached tokens are never billed twice.
      - ``langfuse#13571``: Maps fallback OpenInference attribute names
        (`llm.token_count.prompt_details.cache_read`, `cache_write`) into canonical
        `gen_ai.usage.cache_read.input_tokens` so 0.1x/0.5x discounts apply cleanly.

    Args:
        span_attrs: Raw span attribute dictionary emitted by an AI cell workload.

    Returns:
        Canonical disjoint token counts, inclusive total input tokens, cache hit
        ratio, and exact normalized USD cost per turn.
    """
    provider = str(span_attrs.get("gen_ai.system", "anthropic")).lower()
    rates = MODEL_RATES[provider]

    # Step 1: Resolve canonical cache_read & cache_creation (including OpenInference fallbacks)
    cache_read = int(
        span_attrs.get(
            "gen_ai.usage.cache_read.input_tokens",
            span_attrs.get("llm.token_count.prompt_details.cache_read", 0),
        )
    )
    cache_creation = int(
        span_attrs.get(
            "gen_ai.usage.cache_creation.input_tokens",
            span_attrs.get("llm.token_count.prompt_details.cache_write", 0),
        )
    )
    raw_input = int(
        span_attrs.get(
            "gen_ai.usage.input_tokens",
            span_attrs.get("llm.token_count.prompt", 0),
        )
    )
    output_tokens = int(
        span_attrs.get(
            "gen_ai.usage.output_tokens",
            span_attrs.get("llm.token_count.completion", 0),
        )
    )

    # Step 2: Detect inclusive OTel SemConv vs. disjoint raw Anthropic SDK payload
    explicit_mode = str(span_attrs.get("telemetry.input_tokens_mode", "auto")).lower()
    if explicit_mode == "disjoint":
        is_inclusive = False
    elif explicit_mode == "inclusive":
        is_inclusive = True
    else:
        # OTel SemConv & OpenAI emit inclusive input_tokens >= cache_read + cache_creation
        is_inclusive = raw_input >= (cache_read + cache_creation) and (cache_read + cache_creation) > 0

    if is_inclusive:
        total_input_tokens = raw_input
        uncached_input_tokens = max(0, raw_input - cache_read - cache_creation)
    else:
        uncached_input_tokens = raw_input
        total_input_tokens = raw_input + cache_read + cache_creation

    cache_hit_ratio_pct = (cache_read / total_input_tokens) * 100.0 if total_input_tokens > 0 else 0.0
    normalized_cost_usd = _bill_tokens_usd(
        rates,
        uncached_input=uncached_input_tokens,
        cache_read=cache_read,
        cache_creation=cache_creation,
        output_tokens=output_tokens,
    )

    return {
        "provider": provider,
        "model": rates.model,
        "gen_ai.usage.input_tokens": total_input_tokens,
        "gen_ai.usage.uncached_input_tokens": uncached_input_tokens,
        "gen_ai.usage.cache_read.input_tokens": cache_read,
        "gen_ai.usage.cache_creation.input_tokens": cache_creation,
        "gen_ai.usage.output_tokens": output_tokens,
        "cache_hit_ratio_pct": round(cache_hit_ratio_pct, 2),
        "normalized_cost_per_turn_usd": round(normalized_cost_usd, 6),
    }


def run_genai_cached_token_audit(turns_per_day: int = 10_000) -> dict[str, Any]:
    """Audit naive OTel collectors vs. normalized metering across 3 real bug scenarios.

    Args:
        turns_per_day: Daily multi-turn AI agent invocations per cell (default 10,000).

    Returns:
        Dictionary of ground-truth, naive buggy, and normalized monthly USD bills,
        phantom inflation percentages, and apparent cache-hit-rate distortion.
    """
    monthly_turns = turns_per_day * 30

    scenarios: list[dict[str, Any]] = [
        {
            "id": "anthropic_pydantic_ai_4364_double_count",
            "label": "Anthropic Claude Sonnet (pydantic-ai#4364 Double-Count)",
            "bug_ref": "pydantic/pydantic-ai#4364",
            "failure_mode": "double_count_inclusive_input",
            "ground_truth": {
                "provider": "anthropic",
                "uncached_input": 1200,
                "cache_read": 7200,
                "cache_creation": 600,
                "output": 540,
            },
            # Inclusive OTel SemConv span emitted into a naive collector assuming disjoint input
            "emitted_span": {
                "gen_ai.system": "anthropic",
                "gen_ai.usage.input_tokens": 9000,
                "gen_ai.usage.cache_read.input_tokens": 7200,
                "gen_ai.usage.cache_creation.input_tokens": 600,
                "gen_ai.usage.output_tokens": 540,
                "telemetry.input_tokens_mode": "inclusive",
            },
        },
        {
            "id": "openai_pydantic_ai_4364_double_count",
            "label": "OpenAI GPT-4o (pydantic-ai#4364 Double-Count)",
            "bug_ref": "pydantic/pydantic-ai#4364",
            "failure_mode": "double_count_inclusive_input",
            "ground_truth": {
                "provider": "openai",
                "uncached_input": 800,
                "cache_read": 9200,
                "cache_creation": 0,
                "output": 450,
            },
            "emitted_span": {
                "gen_ai.system": "openai",
                "gen_ai.usage.input_tokens": 10000,
                "gen_ai.usage.cache_read.input_tokens": 9200,
                "gen_ai.usage.cache_creation.input_tokens": 0,
                "gen_ai.usage.output_tokens": 450,
                "telemetry.input_tokens_mode": "inclusive",
            },
        },
        {
            "id": "anthropic_langfuse_13571_unmapped_openinference",
            "label": "Anthropic OpenInference (langfuse#13571 Unmapped Cache Key)",
            "bug_ref": "langfuse/langfuse#13571",
            "failure_mode": "unmapped_openinference_cache_read",
            "ground_truth": {
                "provider": "anthropic",
                "uncached_input": 1200,
                "cache_read": 7200,
                "cache_creation": 600,
                "output": 540,
            },
            # OpenInference span where cache_read/cache_write land in unmapped keys
            "emitted_span": {
                "gen_ai.system": "anthropic",
                "llm.token_count.prompt": 9000,
                "llm.token_count.prompt_details.cache_read": 7200,
                "llm.token_count.prompt_details.cache_write": 600,
                "llm.token_count.completion": 540,
                "telemetry.input_tokens_mode": "inclusive",
            },
        },
    ]

    results: list[dict[str, Any]] = []
    for sc in scenarios:
        gt = sc["ground_truth"]
        rates = MODEL_RATES[gt["provider"]]
        true_total_prompt = gt["uncached_input"] + gt["cache_read"] + gt["cache_creation"]
        true_hit_rate_pct = (gt["cache_read"] / true_total_prompt) * 100.0
        true_turn_usd = _bill_tokens_usd(
            rates,
            uncached_input=gt["uncached_input"],
            cache_read=gt["cache_read"],
            cache_creation=gt["cache_creation"],
            output_tokens=gt["output"],
        )
        true_monthly_usd = true_turn_usd * monthly_turns

        span = sc["emitted_span"]
        if sc["failure_mode"] == "double_count_inclusive_input":
            # Bug: collector bills full inclusive gen_ai.usage.input_tokens at 1.0x AND adds cache buckets again
            naive_in = int(span["gen_ai.usage.input_tokens"])
            naive_cr = int(span["gen_ai.usage.cache_read.input_tokens"])
            naive_cw = int(span["gen_ai.usage.cache_creation.input_tokens"])
            naive_out = int(span["gen_ai.usage.output_tokens"])
            naive_turn_usd = _bill_tokens_usd(rates, naive_in, naive_cr, naive_cw, naive_out)
            naive_apparent_total = naive_in + naive_cr + naive_cw
            naive_reported_hit_pct = (naive_cr / naive_apparent_total) * 100.0
        else:
            # Bug: unmapped OpenInference keys are ignored; all prompt tokens billed at 1.0x uncached rate
            naive_in = int(span["llm.token_count.prompt"])
            naive_out = int(span["llm.token_count.completion"])
            naive_turn_usd = _bill_tokens_usd(rates, naive_in, 0, 0, naive_out)
            naive_reported_hit_pct = 0.0

        naive_monthly_usd = naive_turn_usd * monthly_turns
        phantom_inflation_pct = ((naive_monthly_usd - true_monthly_usd) / true_monthly_usd) * 100.0

        # Apply deterministic OTel Collector normalizer
        normalized = normalize_genai_span_usage(span)
        norm_monthly_usd = normalized["normalized_cost_per_turn_usd"] * monthly_turns
        norm_delta_pct = ((norm_monthly_usd - true_monthly_usd) / true_monthly_usd) * 100.0

        results.append(
            {
                "id": sc["id"],
                "label": sc["label"],
                "bug_ref": sc["bug_ref"],
                "provider": gt["provider"],
                "model": rates.model,
                "true_cache_hit_pct": round(true_hit_rate_pct, 2),
                "naive_reported_cache_hit_pct": round(naive_reported_hit_pct, 2),
                "normalized_cache_hit_pct": normalized["cache_hit_ratio_pct"],
                "true_monthly_usd": round(true_monthly_usd, 2),
                "naive_buggy_monthly_usd": round(naive_monthly_usd, 2),
                "normalized_monthly_usd": round(norm_monthly_usd, 2),
                "phantom_monthly_overbill_usd": round(naive_monthly_usd - true_monthly_usd, 2),
                "naive_phantom_inflation_pct": round(phantom_inflation_pct, 2),
                "normalized_phantom_delta_pct": round(norm_delta_pct, 4),
            }
        )

    return {
        "turns_per_day": turns_per_day,
        "monthly_turns": monthly_turns,
        "scenarios": results,
    }


def run_azure_dcr_otel_genai_audit(output_path: Path | None = DEFAULT_OUTPUT_PATH) -> dict[str, Any]:
    """Run both Experiment 4 audits and persist deterministic JSON receipt."""
    t0 = time.perf_counter()
    cross_cloud_tiers = [compute_cross_cloud_otel_ingest_tier(rps) for rps in CROSS_CLOUD_RPS_TIERS]
    genai_audit = run_genai_cached_token_audit(turns_per_day=10_000)

    t50, t500, t5000 = cross_cloud_tiers
    anth_dc = next(s for s in genai_audit["scenarios"] if s["id"] == "anthropic_pydantic_ai_4364_double_count")
    oai_dc = next(s for s in genai_audit["scenarios"] if s["id"] == "openai_pydantic_ai_4364_double_count")
    lf_unmapped = next(
        s for s in genai_audit["scenarios"] if s["id"] == "anthropic_langfuse_13571_unmapped_openinference"
    )

    payload: dict[str, Any] = {
        "local_replay_cost_usd": 0.0,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "headline": {
            "azure_unsampled_50_rps_usd": t50["azure_pergb2018_unsampled_usd"],
            "azure_5tps_dcr_50_rps_usd": t50["azure_5tps_dcr_edge_filtered_usd"],
            "azure_savings_50_rps_usd": t50["azure_monthly_savings_usd"],
            "azure_unsampled_500_rps_usd": t500["azure_pergb2018_unsampled_usd"],
            "azure_5tps_dcr_500_rps_usd": t500["azure_5tps_dcr_edge_filtered_usd"],
            "azure_savings_500_rps_usd": t500["azure_monthly_savings_usd"],
            "azure_unsampled_5000_rps_usd": t5000["azure_pergb2018_unsampled_usd"],
            "azure_5tps_dcr_5000_rps_usd": t5000["azure_5tps_dcr_edge_filtered_usd"],
            "azure_savings_5000_rps_usd": t5000["azure_monthly_savings_usd"],
            "aws_cloudwatch_5000_rps_usd": t5000["aws_cloudwatch_unsampled_usd"],
            "cloudflare_wae_5000_rps_usd": t5000["cloudflare_wae_100pct_trace_usd"],
            "anthropic_double_count_inflation_pct": anth_dc["naive_phantom_inflation_pct"],
            "openai_double_count_inflation_pct": oai_dc["naive_phantom_inflation_pct"],
            "langfuse_unmapped_inflation_pct": lf_unmapped["naive_phantom_inflation_pct"],
            "normalized_phantom_delta_pct": max(
                abs(s["normalized_phantom_delta_pct"]) for s in genai_audit["scenarios"]
            ),
        },
        "azure_dcr_transform_kql": AZURE_DCR_TRANSFORM_KQL,
        "cross_cloud_otel_ingest": cross_cloud_tiers,
        "genai_cached_token_audit": genai_audit,
    }

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    return payload


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the $0.00 Azure Monitor DCR + Cross-Cloud OTel & GenAI Cached-Token Audit."
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Destination JSON receipt path (default: poc/outputs/azure_dcr_otel_genai_receipt.json).",
    )
    parser.add_argument("--no-write", action="store_true", help="Print headline JSON without writing file.")
    args = parser.parse_args()

    out = None if args.no_write else args.output
    res = run_azure_dcr_otel_genai_audit(output_path=out)
    print(json.dumps(res["headline"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
