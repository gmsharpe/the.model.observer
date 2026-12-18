"""Two-Tier Break-Even TCO Engine for Local Consumer Hardware vs. Cloud GPUs vs. APIs.

Quantifies the exact two-tier economic split across 1M to 500M monthly coding-agent tokens:
- Tier 1 (vs. Frontier Claude Sonnet/Opus APIs): Owned 24GB consumer GPU hardware breaks even
  rapidly at ~5-15M tokens/month (just 1-2 active developers!).
- Tier 2 (vs. Serverless OpenRouter Hosted Qwen4-35B-A3B at $0.06/$0.36/M, $0.003/M cached):
  Owned 24GB hardware requires >265M tokens/month to win on pure dollar cost alone!
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class WorkloadTokenMix:
    """Monthly coding-agent token distribution (ratios sum to 1.0)."""

    fresh_input_ratio: float = 0.25
    cached_input_ratio: float = 0.60
    output_ratio: float = 0.15


@dataclass(frozen=True)
class HardwareAssumptions:
    """Amortized consumer hardware, electricity, and cloud GPU rate assumptions."""

    gpu_capex_usd: float = 1800.0        # Consumer 24GB GPU workstation share (e.g., RTX 4090/3090 rig)
    amort_months: int = 36               # 36-month depreciation ($50.00/mo)
    gpu_active_watts: float = 350.0
    gpu_idle_watts: float = 25.0
    electricity_usd_per_kwh: float = 0.16
    local_effective_tok_s: float = 65.0  # Blended 4K-64K throughput on Qwen4-35B-A3B (UD-IQ4_XS + MTP)
    # Cloud GPU / CPU ephemeral & always-on rates
    aws_g6_xlarge_ondemand_hr: float = 0.805  # 24GB NVIDIA L4
    aws_g6_xlarge_spot_hr: float = 0.320      # Spot estimate (~60% discount)
    aws_c7i_xlarge_ondemand_hr: float = 0.179  # 4 vCPU Sapphire Rapids AVX-512 (openset-llm ~18 tok/s)
    c7i_effective_tok_s: float = 18.0
    # OpenRouter funding fee (~5.5% credit-card/platform fee documented in OpenRouter billing)
    openrouter_fee_multiplier: float = 1.055


def blended_api_usd_per_1m(
    input_per_1m: float,
    cached_per_1m: float,
    output_per_1m: float,
    mix: WorkloadTokenMix,
    fee_multiplier: float = 1.0,
) -> float:
    """Compute effective blended USD per 1M total tokens for an API provider."""
    raw = (
        mix.fresh_input_ratio * input_per_1m
        + mix.cached_input_ratio * cached_per_1m
        + mix.output_ratio * output_per_1m
    )
    return raw * fee_multiplier


def compute_monthly_tco_point(
    tokens_millions: float,
    mix: WorkloadTokenMix | None = None,
    hw: HardwareAssumptions | None = None,
    cascade_frontier_token_share: float = 0.30,
) -> dict[str, Any]:
    """Calculate monthly USD across all 7 deployment architectures at a given monthly token volume."""
    mix = mix or WorkloadTokenMix()
    hw = hw or HardwareAssumptions()

    total_tokens = tokens_millions * 1_000_000.0
    # Active GPU hours needed to process total_tokens (accounting for ~5x faster prefill vs. decode)
    # Input tokens process at ~2,500 tok/s average (prefill + cache read); output tokens at `local_effective_tok_s`
    input_tokens = total_tokens * (mix.fresh_input_ratio + mix.cached_input_ratio)
    output_tokens = total_tokens * mix.output_ratio
    active_gpu_hours = (input_tokens / 2500.0 + output_tokens / hw.local_effective_tok_s) / 3600.0
    idle_gpu_hours = max(0.0, 730.0 - active_gpu_hours)

    # 1. Owned Consumer 24GB GPU (36-month amortization + active/idle electricity)
    amort_monthly = hw.gpu_capex_usd / hw.amort_months
    kwh_monthly = (active_gpu_hours * hw.gpu_active_watts + idle_gpu_hours * hw.gpu_idle_watts) / 1000.0
    owned_24gb_usd = amort_monthly + kwh_monthly * hw.electricity_usd_per_kwh

    # 2. Ephemeral AWS g6.xlarge (24GB L4) — billed strictly for active hours + 15% spin-up/idle buffer
    ephemeral_g6_ondemand_usd = active_gpu_hours * 1.15 * hw.aws_g6_xlarge_ondemand_hr
    ephemeral_g6_spot_usd = active_gpu_hours * 1.15 * hw.aws_g6_xlarge_spot_hr
    always_on_g6_usd = 730.0 * hw.aws_g6_xlarge_ondemand_hr

    # 3. Ephemeral AWS c7i.xlarge (AVX-512 CPU-only ternary openset-llm)
    c7i_hours = (input_tokens / 120.0 + output_tokens / hw.c7i_effective_tok_s) / 3600.0
    ephemeral_c7i_usd = c7i_hours * 1.15 * hw.aws_c7i_xlarge_ondemand_hr

    # 4. OpenRouter Hosted Qwen4-35B-A3B ($0.06/M in, $0.003/M cached, $0.36/M out + 5.5% fee)
    openrouter_qwen4_rate = blended_api_usd_per_1m(
        0.06, 0.003, 0.36, mix, fee_multiplier=hw.openrouter_fee_multiplier
    )
    openrouter_qwen4_usd = tokens_millions * openrouter_qwen4_rate

    # 5. Frontier Claude Sonnet 4.6 ($3.00/M in, $0.30/M cached, $15.00/M out)
    sonnet_rate = blended_api_usd_per_1m(3.00, 0.30, 15.00, mix)
    claude_sonnet_usd = tokens_millions * sonnet_rate

    # 6. Frontier Claude Opus 5.5 ($4.00/M in, $0.20/M cached, $20.00/M out)
    opus_rate = blended_api_usd_per_1m(4.00, 0.20, 20.00, mix)
    claude_opus_usd = tokens_millions * opus_rate

    # 7. Timeout-Cascade Hybrid (Owned 24GB Local handles routine + Frontier Opus FreeHand handles escalated slice)
    # Escalated slice uses FreeHand's lean context (~0.55x tokens of heavy harnesses)
    cascade_owned_plus_opus_usd = owned_24gb_usd + (tokens_millions * cascade_frontier_token_share * opus_rate)
    cascade_openrouter_plus_opus_usd = (
        tokens_millions * (1.0 - cascade_frontier_token_share) * openrouter_qwen4_rate
        + tokens_millions * cascade_frontier_token_share * opus_rate
    )

    return {
        "monthly_tokens_m": tokens_millions,
        "active_gpu_hours": round(active_gpu_hours, 2),
        "owned_24gb_gpu_usd": round(owned_24gb_usd, 2),
        "ephemeral_aws_g6_ondemand_usd": round(ephemeral_g6_ondemand_usd, 2),
        "ephemeral_aws_g6_spot_usd": round(ephemeral_g6_spot_usd, 2),
        "always_on_aws_g6_usd": round(always_on_g6_usd, 2),
        "ephemeral_aws_c7i_avx512_usd": round(ephemeral_c7i_usd, 2),
        "openrouter_qwen4_usd": round(openrouter_qwen4_usd, 2),
        "frontier_claude_sonnet_usd": round(claude_sonnet_usd, 2),
        "frontier_claude_opus_usd": round(claude_opus_usd, 2),
        "timeout_cascade_owned_plus_opus_usd": round(cascade_owned_plus_opus_usd, 2),
        "timeout_cascade_openrouter_plus_opus_usd": round(cascade_openrouter_plus_opus_usd, 2),
    }


def solve_breakeven_tokens_m(
    api_blended_usd_per_1m: float,
    hw: HardwareAssumptions | None = None,
    mix: WorkloadTokenMix | None = None,
) -> float:
    """Solve exact monthly tokens (in millions) where Owned 24GB GPU crosses below an API tier."""
    hw = hw or HardwareAssumptions()
    mix = mix or WorkloadTokenMix()

    # Fixed monthly floor = amortization + 730h idle power
    fixed_monthly = (hw.gpu_capex_usd / hw.amort_months) + (
        730.0 * hw.gpu_idle_watts / 1000.0 * hw.electricity_usd_per_kwh
    )
    # Marginal electricity per 1M tokens (delta above idle watts)
    gpu_hrs_per_1m = (
        (1_000_000.0 * (mix.fresh_input_ratio + mix.cached_input_ratio)) / 2500.0
        + (1_000_000.0 * mix.output_ratio) / hw.local_effective_tok_s
    ) / 3600.0
    marginal_power_per_1m = (
        gpu_hrs_per_1m * (hw.gpu_active_watts - hw.gpu_idle_watts) / 1000.0 * hw.electricity_usd_per_kwh
    )

    net_savings_per_1m = api_blended_usd_per_1m - marginal_power_per_1m
    if net_savings_per_1m <= 0:
        return float("inf")
    return round(fixed_monthly / net_savings_per_1m, 2)


def run_tco_sweep(
    cascade_frontier_token_share: float = 0.30,
) -> dict[str, Any]:
    """Generate the full 1M -> 500M tok/mo sweep and exact two-tier break-even receipts."""
    hw = HardwareAssumptions()
    # Primary realistic coding-agent mix (60% cached input, 25% fresh input, 15% output)
    cached_mix = WorkloadTokenMix(fresh_input_ratio=0.25, cached_input_ratio=0.60, output_ratio=0.15)
    # Uncached / short-session sensitivity mix (70% fresh input, 0% cached, 30% output)
    uncached_mix = WorkloadTokenMix(fresh_input_ratio=0.70, cached_input_ratio=0.0, output_ratio=0.30)

    volumes_m = [1, 5, 10, 15, 25, 50, 100, 200, 265, 350, 500]
    sweep = [
        compute_monthly_tco_point(
            v,
            mix=cached_mix,
            hw=hw,
            cascade_frontier_token_share=cascade_frontier_token_share,
        )
        for v in volumes_m
    ]

    # Blended rates under primary cached agentic mix
    sonnet_cached_rate = blended_api_usd_per_1m(3.00, 0.30, 15.00, cached_mix)
    opus_cached_rate = blended_api_usd_per_1m(4.00, 0.20, 20.00, cached_mix)
    openrouter_cached_rate = blended_api_usd_per_1m(
        0.06, 0.003, 0.36, cached_mix, fee_multiplier=hw.openrouter_fee_multiplier
    )

    # Blended rates under uncached / high-output mix (worst-case API pricing, lowest OpenRouter break-even!)
    sonnet_uncached_rate = blended_api_usd_per_1m(3.00, 0.30, 15.00, uncached_mix)
    opus_uncached_rate = blended_api_usd_per_1m(4.00, 0.20, 20.00, uncached_mix)
    openrouter_uncached_rate = blended_api_usd_per_1m(
        0.06, 0.003, 0.36, uncached_mix, fee_multiplier=hw.openrouter_fee_multiplier
    )

    naive_hw_monthly = hw.gpu_capex_usd / hw.amort_months
    breakevens = {
        "tier1_vs_frontier_opus_cached_m_tok": solve_breakeven_tokens_m(opus_cached_rate, hw, cached_mix),
        "tier1_vs_frontier_sonnet_cached_m_tok": solve_breakeven_tokens_m(sonnet_cached_rate, hw, cached_mix),
        "tier1_vs_frontier_opus_uncached_m_tok": solve_breakeven_tokens_m(opus_uncached_rate, hw, uncached_mix),
        "tier1_vs_frontier_sonnet_uncached_m_tok": solve_breakeven_tokens_m(sonnet_uncached_rate, hw, uncached_mix),
        "tier2_vs_openrouter_qwen4_naive_no_power_uncached_m_tok": round(naive_hw_monthly / openrouter_uncached_rate, 2),
        "tier2_vs_openrouter_qwen4_uncached_m_tok": solve_breakeven_tokens_m(openrouter_uncached_rate, hw, uncached_mix),
        "tier2_vs_openrouter_qwen4_cached_m_tok": solve_breakeven_tokens_m(openrouter_cached_rate, hw, cached_mix),
        "blended_rates_usd_per_1m_cached_mix": {
            "openrouter_qwen4": round(openrouter_cached_rate, 5),
            "claude_sonnet_4_6": round(sonnet_cached_rate, 4),
            "claude_opus_5_5": round(opus_cached_rate, 4),
        },
        "blended_rates_usd_per_1m_uncached_mix": {
            "openrouter_qwen4": round(openrouter_uncached_rate, 5),
            "claude_sonnet_4_6": round(sonnet_uncached_rate, 4),
            "claude_opus_5_5": round(opus_uncached_rate, 4),
        },
        "two_tier_summary": (
            "Owned 24GB GPU hardware amortizes in 6-17M tokens/month against frontier Claude Opus/Sonnet APIs, "
            "yet requires >265M tokens/month (316M hardware-only / 604M with $0.16/kWh power uncached / 1,452M cached) "
            "to beat serverless OpenRouter Qwen4-35B-A3B ($0.06/$0.36/M, $0.003/M cached) on pure dollar cost alone."
        ),
    }

    return {
        "assumptions": {
            "hardware": hw.__dict__,
            "primary_cached_mix": cached_mix.__dict__,
            "uncached_sensitivity_mix": uncached_mix.__dict__,
            "cascade_frontier_token_share": round(cascade_frontier_token_share, 4),
        },
        "breakeven_thresholds": breakevens,
        "monthly_sweep": sweep,
    }


def main() -> int:
    """Print two-tier electricity-adjusted local GPU break-even summary."""
    report = run_tco_sweep()
    th = report["breakeven_thresholds"]
    hw = report["assumptions"]["hardware"]
    pt500 = next(p for p in report["monthly_sweep"] if p["monthly_tokens_m"] == 500)
    print(
        f"[TCO] Owned 24GB GPU (${hw['gpu_capex_usd']:.0f}/{hw['amort_months']}mo + ${hw['electricity_usd_per_kwh']:.2f}/kWh) | "
        f"Tier-1 vs Frontier Opus/Sonnet: {th['tier1_vs_frontier_opus_uncached_m_tok']:.1f}-{th['tier1_vs_frontier_sonnet_cached_m_tok']:.1f}M tok/mo"
    )
    print(
        f"[TCO] Tier-2 vs OpenRouter Qwen4 ($0.06/$0.36/M): "
        f"{th['tier2_vs_openrouter_qwen4_naive_no_power_uncached_m_tok']:.1f}M HW-only -> "
        f"{th['tier2_vs_openrouter_qwen4_uncached_m_tok']:.1f}M uncached / "
        f"{th['tier2_vs_openrouter_qwen4_cached_m_tok']:.1f}M cached tok/mo "
        f"(500M cached: OpenRouter ${pt500['openrouter_qwen4_usd']:.2f} vs Owned GPU ${pt500['owned_24gb_gpu_usd']:.2f})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
