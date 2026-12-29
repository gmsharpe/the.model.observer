"""Verification suite for Experiment 4: Azure Monitor DCR + GenAI OTel Audit.

Verifies deterministic invariants for:
    1. Cross-cloud OTel ingest FinOps cliff across 50, 500, and 5,000 RPS:
       Azure Monitor PerGB2018 unsampled vs. AWS CloudWatch vs. Azure 5 traces/sec
       + DCR transformKql edge-drop vs. Cloudflare Workers Analytics Engine.
    2. Azure DCR 50% free filter threshold enforcement ($0.00 processing fee when
       trimming 35% at DCR after upstream OTel edge filtering vs. $0.10/GB
       over-50% surcharge if dropping 95% directly inside DCR).
    3. Reproducible pydantic-ai#4364 (+125% to +147% phantom LLM bill inflation)
       and langfuse#13571 unmapped OpenInference cached-token distortion.
    4. Deterministic `normalize_genai_span_usage()` achieving 0.0% phantom cost
       delta across inclusive OTel SemConv, disjoint raw Anthropic SDK, and
       OpenInference span formats.
"""

from __future__ import annotations

from pathlib import Path
import sys

POC_DIR = Path(__file__).resolve().parents[1]
APP_DIR = POC_DIR / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from azure_dcr_otel_genai_audit import (  # noqa: E402
    compute_cross_cloud_otel_ingest_tier,
    normalize_genai_span_usage,
    run_azure_dcr_otel_genai_audit,
    run_genai_cached_token_audit,
)


def test_cross_cloud_otel_ingest_ordering_and_savings() -> None:
    """Unsampled Azure PerGB2018 must exceed CloudWatch, DCR edge-drop, and Cloudflare WAE."""
    for rps in (50, 500, 5000):
        tier = compute_cross_cloud_otel_ingest_tier(rps)
        # Unsampled Azure PerGB2018 ($2.30/GB) is >4x CloudWatch ($0.50/GB)
        assert tier["azure_pergb2018_unsampled_usd"] > tier["aws_cloudwatch_unsampled_usd"] * 4.0
        # 5 traces/sec + 35% DCR transformKql saves >92% on Azure Monitor
        assert tier["azure_savings_pct"] >= 92.0
        # Staying under 50% DCR filter band keeps DCR transform surcharge strictly $0.00
        assert tier["azure_5tps_dcr_processing_fee_usd"] == 0.0
        # Counterfactual naive 95% DCR drop incurs non-zero $0.10/GB >50% processing fee
        assert tier["azure_dcr_naive_95pct_over50_surcharge_usd"] > 60.0
        # Cloudflare Workers Analytics Engine (100% trace-level) undercuts even sampled Azure
        assert tier["cloudflare_wae_100pct_trace_usd"] < tier["azure_5tps_dcr_edge_filtered_usd"]
        assert tier["azure_raw_vs_cf_trace_ratio"] >= 90.0


def test_genai_cached_token_double_counting_and_zero_delta_normalizer() -> None:
    """pydantic-ai#4364 & langfuse#13571 inflate bills >115%; normalizer enforces 0.0% delta."""
    audit = run_genai_cached_token_audit(turns_per_day=10_000)
    by_id = {s["id"]: s for s in audit["scenarios"]}

    anth_dc = by_id["anthropic_pydantic_ai_4364_double_count"]
    oai_dc = by_id["openai_pydantic_ai_4364_double_count"]
    lf_unmapped = by_id["anthropic_langfuse_13571_unmapped_openinference"]

    # Double-counting falls inside the +125% to +147% phantom inflation envelope
    assert 140.0 <= anth_dc["naive_phantom_inflation_pct"] <= 147.0
    assert 125.0 <= oai_dc["naive_phantom_inflation_pct"] <= 135.0
    assert lf_unmapped["naive_phantom_inflation_pct"] > 115.0
    assert lf_unmapped["naive_reported_cache_hit_pct"] == 0.0

    # Normalizer recovers exact ground truth (0.0% phantom cost delta & exact hit rate)
    for sc in audit["scenarios"]:
        assert sc["normalized_phantom_delta_pct"] == 0.0
        assert sc["normalized_cache_hit_pct"] == sc["true_cache_hit_pct"]
        assert sc["normalized_monthly_usd"] == sc["true_monthly_usd"]


def test_normalizer_handles_disjoint_raw_anthropic_sdk_payload() -> None:
    """Raw disjoint Anthropic payloads must normalize identically to inclusive OTel spans."""
    inclusive_norm = normalize_genai_span_usage(
        {
            "gen_ai.system": "anthropic",
            "gen_ai.usage.input_tokens": 9000,
            "gen_ai.usage.cache_read.input_tokens": 7200,
            "gen_ai.usage.cache_creation.input_tokens": 600,
            "gen_ai.usage.output_tokens": 540,
            "telemetry.input_tokens_mode": "inclusive",
        }
    )
    disjoint_norm = normalize_genai_span_usage(
        {
            "gen_ai.system": "anthropic",
            "gen_ai.usage.input_tokens": 1200,
            "gen_ai.usage.cache_read.input_tokens": 7200,
            "gen_ai.usage.cache_creation.input_tokens": 600,
            "gen_ai.usage.output_tokens": 540,
            "telemetry.input_tokens_mode": "disjoint",
        }
    )
    assert inclusive_norm == disjoint_norm
    assert inclusive_norm["gen_ai.usage.uncached_input_tokens"] == 1200
    assert inclusive_norm["gen_ai.usage.input_tokens"] == 9000
    assert inclusive_norm["cache_hit_ratio_pct"] == 80.0


def test_end_to_end_receipt_determinism() -> None:
    """Running Experiment 4 without file writes must be deterministic and $0.00 cost."""
    r1 = run_azure_dcr_otel_genai_audit(output_path=None)
    r2 = run_azure_dcr_otel_genai_audit(output_path=None)
    r1.pop("elapsed_ms")
    r2.pop("elapsed_ms")
    assert r1 == r2
    assert r1["local_replay_cost_usd"] == 0.0
    assert r1["headline"]["normalized_phantom_delta_pct"] == 0.0
