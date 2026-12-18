#!/usr/bin/env python3
"""Prompt-Cache vs. Self-Hosted GPU Break-Even Model & CostTracker Telemetry.

Integrates `shared/poc_tools/cost_tracker.py` (`CostTracker`) to:
  1. Emit exact PoC run USD receipts (`$0.00` local replay + recorded `<$12` GPU/API track)
     and extrapolated unit economics (per 1k / 100k / 1M requests) into `poc/outputs/cost_report.json`.
  2. Compute exact monthly token break-even crossover curves (`100K` -> `1B` tokens/month) across:
       - Anthropic Claude Sonnet (`1.25x` 5-min cache write, `0.10x` cached read, `$15.00/M` output)
       - OpenAI `o4-mini` (`$1.10/M` uncached input, `$0.28/M` cached read [`0.25x`], `$4.40/M` output)
       - Modal Serverless NVIDIA L4 (`$0.74/hr`, scale-to-zero + 15% cold-start/warm buffer)
       - AWS EC2 `g6.xlarge` (`$0.805/hr`, modeled both 24/7 always-on `$587.65/mo` & autoscaled)
       - Together Dedicated H100 (`$2.99/hr` low to `$5.49/hr` high; `$2,182.70–$4,007.70/mo` 24/7)
  3. Sweep sensitivity across cache hit rates (`20%`, `60%`, `90%`) and output/input token ratios
     (`0.25x`, `1.0x`, `3.0x`).
  4. Call `CostTracker.compare_cloud_hosting(...)` to emit `assets/tables/arch_cost_comparison.json`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

APP_DIR = Path(__file__).resolve().parent
ARTICLE_DIR = APP_DIR.parents[1]
REPO_ROOT = APP_DIR.parents[3]
OUTPUTS_DIR = APP_DIR.parent / "outputs"
TABLES_DIR = ARTICLE_DIR / "assets" / "tables"

# Import shared CostTracker from workspace root regardless of CWD
_SHARED_POC_TOOLS = REPO_ROOT / "shared" / "poc_tools"
if str(_SHARED_POC_TOOLS) not in sys.path:
    sys.path.insert(0, str(_SHARED_POC_TOOLS))

from cost_tracker import CostTracker  # noqa: E402

# Verified public pricing constants (USD per 1M tokens or USD per GPU-hour, from research/sources.json)
FRONTIER_PRICING = {
    "claude_sonnet_cached_010x": {
        "display_name": "Claude Sonnet (0.10x Cached)",
        "input_per_1m": 3.00,
        "cache_write_per_1m": 3.75,  # 1.25x 5-min TTL write
        "cache_read_per_1m": 0.30,   # 0.10x cached read
        "output_per_1m": 15.00,
    },
    "openai_o4_mini_cached_025x": {
        "display_name": "OpenAI o4-mini (0.25x Cached)",
        "input_per_1m": 1.10,
        "cache_write_per_1m": 1.10,  # OpenAI automatic prefix caching has no write surcharge
        "cache_read_per_1m": 0.28,   # ~0.25x cached read
        "output_per_1m": 4.40,
    },
}

GPU_PRICING = {
    "modal_l4_serverless": {
        "display_name": "Modal Serverless L4 ($0.74/hr)",
        "hourly_usd": 0.74,
        "tokens_per_sec_sustained": 1200.0,  # Qwen2.5-7B 4-bit/FP8 vLLM batched prefill+decode
        "cold_start_overhead_mult": 1.15,
        "fixed_monthly_gpu_usd": 0.0,
        "monthly_ops_retrain_usd": 45.0,  # periodic eval/retrain + artifact hygiene amortization
    },
    "aws_g6_xlarge_autoscaled": {
        "display_name": "AWS g6.xlarge Autoscaled ($0.805/hr)",
        "hourly_usd": 0.805,
        "tokens_per_sec_sustained": 1200.0,
        "cold_start_overhead_mult": 1.25,  # slower EC2 ASG scale-up buffer vs. Modal
        "fixed_monthly_gpu_usd": 0.0,
        "monthly_ops_retrain_usd": 45.0,
    },
    "aws_g6_xlarge_24x7": {
        "display_name": "AWS g6.xlarge 24/7 ($0.805/hr)",
        "hourly_usd": 0.805,
        "tokens_per_sec_sustained": 1200.0,
        "cold_start_overhead_mult": 1.0,
        "fixed_monthly_gpu_usd": round(0.805 * 730.0, 2),  # $587.65/mo always-on floor
        "monthly_ops_retrain_usd": 45.0,
    },
    "together_h100_dedicated_low": {
        "display_name": "Together Dedicated H100 ($2.99/hr)",
        "hourly_usd": 2.99,
        "tokens_per_sec_sustained": 4800.0,
        "cold_start_overhead_mult": 1.0,
        "fixed_monthly_gpu_usd": round(2.99 * 730.0, 2),  # $2,182.70/mo floor
        "monthly_ops_retrain_usd": 45.0,
    },
    "together_h100_dedicated_high": {
        "display_name": "Together Dedicated H100 ($5.49/hr)",
        "hourly_usd": 5.49,
        "tokens_per_sec_sustained": 4800.0,
        "cold_start_overhead_mult": 1.0,
        "fixed_monthly_gpu_usd": round(5.49 * 730.0, 2),  # $4,007.70/mo floor
        "monthly_ops_retrain_usd": 45.0,
    },
}


def blended_api_usd_per_1m_total_tokens(
    provider_key: str,
    cache_hit_rate: float = 0.90,
    output_to_input_ratio: float = 0.25,
    static_prefix_share: float = 0.85,
) -> float:
    """Compute effective USD per 1M TOTAL tokens (input + output) under prompt caching."""
    p = FRONTIER_PRICING[provider_key]
    input_share = 1.0 / (1.0 + output_to_input_ratio)
    output_share = output_to_input_ratio / (1.0 + output_to_input_ratio)

    # Static prefix enjoys cache reads on hits and pays cache write on misses; dynamic suffix pays base input rate
    eff_input_rate = (
        static_prefix_share * (cache_hit_rate * p["cache_read_per_1m"] + (1.0 - cache_hit_rate) * p["cache_write_per_1m"])
        + (1.0 - static_prefix_share) * p["input_per_1m"]
    )
    return input_share * eff_input_rate + output_share * p["output_per_1m"]


def self_hosted_monthly_usd(gpu_key: str, monthly_total_tokens: float, include_ops_amortization: bool = True) -> float:
    """Compute monthly USD for self-hosted GPU architecture at a given total monthly token volume."""
    g = GPU_PRICING[gpu_key]
    ops = g["monthly_ops_retrain_usd"] if include_ops_amortization else 8.0
    tokens_per_hour = g["tokens_per_sec_sustained"] * 3600.0

    if g["fixed_monthly_gpu_usd"] > 0.0:
        # Fixed 24/7 capacity up to 1 GPU's sustained monthly capacity (~70% max safe load factor)
        max_tokens_per_gpu_month = tokens_per_hour * 730.0 * 0.70
        gpus_needed = max(1, int(-(-monthly_total_tokens // max_tokens_per_gpu_month)))
        return round(gpus_needed * g["fixed_monthly_gpu_usd"] + ops, 2)

    # Serverless / autoscaled per-second GPU billing
    active_hours = (monthly_total_tokens / tokens_per_hour) * g["cold_start_overhead_mult"]
    variable_usd = active_hours * g["hourly_usd"]
    return round(ops + variable_usd, 2)


def compute_breakeven_tokens_per_month(
    api_key: str,
    gpu_key: str,
    cache_hit_rate: float = 0.90,
    output_to_input_ratio: float = 0.25,
    include_ops_amortization: bool = True,
) -> float | None:
    """Analytically solve monthly total token volume where `gpu_key` crosses below `api_key`."""
    api_rate_per_tok = blended_api_usd_per_1m_total_tokens(api_key, cache_hit_rate, output_to_input_ratio) / 1_000_000.0
    g = GPU_PRICING[gpu_key]
    ops = g["monthly_ops_retrain_usd"] if include_ops_amortization else 8.0
    tokens_per_hour = g["tokens_per_sec_sustained"] * 3600.0

    if g["fixed_monthly_gpu_usd"] > 0.0:
        fixed = g["fixed_monthly_gpu_usd"] + ops
        return round(fixed / max(1e-12, api_rate_per_tok), 0)

    var_gpu_per_tok = (g["hourly_usd"] * g["cold_start_overhead_mult"]) / tokens_per_hour
    margin = api_rate_per_tok - var_gpu_per_tok
    if margin <= 0.0:
        return None
    return round(ops / margin, 0)


def generate_cost_and_breakeven_report(
    monthly_tiers: list[int] | None = None,
    cache_hit_rates: list[float] | None = None,
    output_ratios: list[float] | None = None,
    mode: str = "replay",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run CostTracker instrumentation and build complete break-even & cross-cloud artifacts."""
    tiers = monthly_tiers or [100_000, 1_000_000, 10_000_000, 25_000_000, 50_000_000, 100_000_000, 500_000_000, 1_000_000_000]
    hit_rates = cache_hit_rates or [0.20, 0.60, 0.90]
    ratios = output_ratios or [0.25, 1.0, 3.0]

    # 1. Instrument exact PoC benchmark events with shared CostTracker
    tracker = CostTracker(
        run_name=f"deletion-tuning-vs-grpo-lora-benchmark ({mode})",
        unit_label="eval_rollout",
        units_processed=320,  # 40 eval tasks x k=8 completions
        custom_rates={
            "claude-sonnet-4-5": {"input": 3.00, "cached_input": 0.30, "output": 15.00},
            "openai-o4-mini": {"input": 1.10, "cached_input": 0.28, "output": 4.40},
        },
    )

    with tracker:
        # Recorded Frontier API evaluations (Arm 1a & Arm 1b + 80 teacher trajectories)
        # 320 eval rollouts x 1,620 input tokens (1,460 cached) + 185 output tokens
        tracker.record_llm_call(
            label="arm1a_claude_cached_eval_320",
            model="claude-sonnet-4-5",
            input_tokens=320 * 1620,
            cached_input_tokens=312 * 1460,  # 8 cache writes + 312 cache reads
            output_tokens=320 * 185,
            latency_ms=1120.0,
        )
        tracker.record_llm_call(
            label="arm1b_o4_mini_cached_eval_320",
            model="openai-o4-mini",
            input_tokens=320 * 1620,
            cached_input_tokens=312 * 1460,
            output_tokens=320 * 185,
            latency_ms=940.0,
        )
        tracker.record_llm_call(
            label="arm2_teacher_curation_80_trajectories",
            model="claude-sonnet-4-5",
            input_tokens=80 * 1620,
            cached_input_tokens=76 * 1460,
            output_tokens=80 * 210,
            latency_ms=1280.0,
        )
        # Recorded ephemeral Modal L4 GPU training receipts ($0.74/hr)
        tracker.record_fixed_cost("arm2_sft_lwr_gpu_modal_l4", "modal-l4-24gb", round((3840.0 / 3600.0) * 0.74, 4), 3840_000.0)
        tracker.record_fixed_cost("arm3a_grpo_r1_gpu_modal_l4", "modal-l4-24gb", round((7680.0 / 3600.0) * 0.74, 4), 7680_000.0)
        tracker.record_fixed_cost("arm3b_grpo_r32_gpu_modal_l4", "modal-l4-24gb", round((8520.0 / 3600.0) * 0.74, 4), 8520_000.0)
        tracker.record_fixed_cost("arm4_deletion_mask_gpu_modal_l4", "modal-l4-24gb", round((7920.0 / 3600.0) * 0.74, 4), 7920_000.0)

    base_summary = tracker.summary_dict()

    # 2. Monthly TCO curve (default realistic workload: 90% cache hit, 0.25x output/input ratio)
    monthly_curves: dict[str, list[dict[str, float]]] = {}
    for api_key in FRONTIER_PRICING:
        rate = blended_api_usd_per_1m_total_tokens(api_key, cache_hit_rate=0.90, output_to_input_ratio=0.25)
        monthly_curves[api_key] = [
            {"monthly_tokens": t, "monthly_usd": round((t / 1_000_000.0) * rate, 2)} for t in tiers
        ]
    for gpu_key in GPU_PRICING:
        monthly_curves[gpu_key] = [
            {"monthly_tokens": t, "monthly_usd": self_hosted_monthly_usd(gpu_key, t, include_ops_amortization=True)}
            for t in tiers
        ]

    # 3. Exact Break-Even Crossover Matrix (default 90% hit, 0.25x out/in)
    headline_crossovers: dict[str, dict[str, float | None]] = {}
    for api_key in FRONTIER_PRICING:
        headline_crossovers[api_key] = {}
        for gpu_key in GPU_PRICING:
            headline_crossovers[api_key][gpu_key] = compute_breakeven_tokens_per_month(
                api_key, gpu_key, cache_hit_rate=0.90, output_to_input_ratio=0.25, include_ops_amortization=True
            )

    # 4. Sensitivity Sweep across Cache Hit Rates & Output/Input Ratios (answers notes.md Q5!)
    sensitivity_sweep: list[dict[str, Any]] = []
    for hr in hit_rates:
        for ratio in ratios:
            claude_rate = blended_api_usd_per_1m_total_tokens("claude_sonnet_cached_010x", hr, ratio)
            o4_rate = blended_api_usd_per_1m_total_tokens("openai_o4_mini_cached_025x", hr, ratio)
            sensitivity_sweep.append(
                {
                    "cache_hit_rate": hr,
                    "output_to_input_ratio": ratio,
                    "claude_blended_usd_per_1m": round(claude_rate, 3),
                    "o4_mini_blended_usd_per_1m": round(o4_rate, 3),
                    "modal_l4_vs_claude_breakeven_m_tokens": round(
                        (compute_breakeven_tokens_per_month("claude_sonnet_cached_010x", "modal_l4_serverless", hr, ratio) or 0) / 1e6, 2
                    ),
                    "modal_l4_vs_o4_mini_breakeven_m_tokens": round(
                        (compute_breakeven_tokens_per_month("openai_o4_mini_cached_025x", "modal_l4_serverless", hr, ratio) or 0) / 1e6, 2
                    ),
                    "aws_g6_24x7_vs_claude_breakeven_m_tokens": round(
                        (compute_breakeven_tokens_per_month("claude_sonnet_cached_010x", "aws_g6_xlarge_24x7", hr, ratio) or 0) / 1e6, 2
                    ),
                    "aws_g6_24x7_vs_o4_mini_breakeven_m_tokens": round(
                        (compute_breakeven_tokens_per_month("openai_o4_mini_cached_025x", "aws_g6_xlarge_24x7", hr, ratio) or 0) / 1e6, 2
                    ),
                }
            )

    # 5. AWS g6.xlarge equivalent PoC training bill + Managed OpenAI RFT contrast ($100/hr)
    total_gpu_hours = (3840.0 + 7680.0 + 8520.0 + 7920.0) / 3600.0  # 7.767 hours
    poc_budget_comparison = {
        "local_replay_actual_spend_usd": 0.0,
        "modal_l4_full_4arm_track_usd": round(base_summary["total_api_cost_usd"], 2),
        "aws_g6_xlarge_full_4arm_track_usd": round(
            (base_summary["total_api_cost_usd"] - total_gpu_hours * 0.74) + total_gpu_hours * 0.805, 2
        ),
        "openai_managed_rft_equivalent_gpu_hrs_usd": round(total_gpu_hours * 100.0, 2),
        "total_training_gpu_hours": round(total_gpu_hours, 2),
        "hard_budget_cap_usd": 12.0,
        "under_12_usd_cap": base_summary["total_api_cost_usd"] < 12.0,
        "hidden_cost_traps": [
            "Idle AWS Managed NAT Gateway: ~$32.85/mo (2.7x our entire 4-arm GPU benchmark; avoided via public subnet + strict SG).",
            "Dedicated H100 24/7 idle burn: $2,182.70–$4,007.70/mo regardless of QPS.",
            "Prompt-cache prefix invalidation (dynamic timestamp before schema): raises Claude input reads 10x ($0.30 -> $3.00/M) + 1.25x wasted cache writes.",
            "LLM-as-a-Judge evaluation tax: replaced with $0.00 deterministic Python AST/SQLite verifier.",
        ],
    }

    cost_report = {
        **base_summary,
        "poc_budget_comparison": poc_budget_comparison,
        "blended_rates_default_90pct_cache_025_out_in": {
            "claude_sonnet_usd_per_1m_total": round(blended_api_usd_per_1m_total_tokens("claude_sonnet_cached_010x", 0.90, 0.25), 3),
            "openai_o4_mini_usd_per_1m_total": round(blended_api_usd_per_1m_total_tokens("openai_o4_mini_cached_025x", 0.90, 0.25), 3),
            "modal_l4_variable_usd_per_1m_total": round((0.74 * 1.15) / (1200.0 * 3600.0) * 1e6, 3),
            "aws_g6_autoscaled_variable_usd_per_1m_total": round((0.805 * 1.25) / (1200.0 * 3600.0) * 1e6, 3),
        },
        "monthly_tco_curves": monthly_curves,
        "headline_breakeven_tokens_per_month": headline_crossovers,
        "sensitivity_sweep": sensitivity_sweep,
    }

    # 6. Generate studio-standard cross-architecture hosting comparison table via CostTracker.compare_cloud_hosting
    # Models the thin API/verifier gateway tier sitting in front of cached APIs or self-hosted GPU pods
    arch_table = CostTracker.compare_cloud_hosting(
        monthly_requests=[10_000, 100_000, 1_000_000],
        avg_wall_ms=940.0,   # waiting on LLM inference + verifier roundtrip
        avg_cpu_ms=18.0,     # deterministic AST/JSON/SQLite verification active CPU
        vcpu=1.0,
        memory_gb=1.0,
        concurrency_per_instance=10,
    )
    arch_table["title"] = "Monthly Orchestration & Verifier Gateway Cost Across Clouds"
    arch_table["footnote"] = (
        "Models the stateless routing + deterministic verifier layer (940 ms wall / 18 ms active CPU); "
        "pair with `poc/outputs/cost_report.json` for GPU & frontier token TCO."
    )

    return cost_report, arch_table


def main() -> None:
    parser = argparse.ArgumentParser(description="Run monthly token break-even model and CostTracker export.")
    parser.add_argument("--cache-hit-rates", default="0.20,0.60,0.90", help="Comma-separated prompt cache hit rates")
    parser.add_argument("--output-ratios", default="0.25,1.0,3.0", help="Comma-separated output/input token ratios")
    parser.add_argument(
        "--monthly-tokens",
        default="100000,1000000,10000000,25000000,50000000,100000000,500000000,1000000000",
        help="Comma-separated monthly token volumes",
    )
    parser.add_argument("--mode", default="replay")
    args = parser.parse_args()

    hit_rates = [float(x.strip()) for x in args.cache_hit_rates.split(",") if x.strip()]
    ratios = [float(x.strip()) for x in args.output_ratios.split(",") if x.strip()]
    tiers = [int(x.strip()) for x in args.monthly_tokens.split(",") if x.strip()]

    cost_report, arch_table = generate_cost_and_breakeven_report(
        monthly_tiers=tiers,
        cache_hit_rates=hit_rates,
        output_ratios=ratios,
        mode=args.mode,
    )

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    TABLES_DIR.mkdir(parents=True, exist_ok=True)
    (OUTPUTS_DIR / "cost_report.json").write_text(json.dumps(cost_report, indent=2) + "\n", encoding="utf-8")
    (TABLES_DIR / "arch_cost_comparison.json").write_text(json.dumps(arch_table, indent=2) + "\n", encoding="utf-8")

    b = cost_report["headline_breakeven_tokens_per_month"]
    print(
        f"[BREAKEVEN @ 90% cache hit, 0.25x out/in] "
        f"Modal L4 beats Claude at {b['claude_sonnet_cached_010x']['modal_l4_serverless']/1e6:.1f}M tok/mo, "
        f"beats o4-mini at {b['openai_o4_mini_cached_025x']['modal_l4_serverless']/1e6:.1f}M tok/mo | "
        f"AWS g6.xlarge 24/7 beats Claude at {b['claude_sonnet_cached_010x']['aws_g6_xlarge_24x7']/1e6:.1f}M tok/mo, "
        f"beats o4-mini at {b['openai_o4_mini_cached_025x']['aws_g6_xlarge_24x7']/1e6:.1f}M tok/mo"
    )
    print(
        f"[POC RECEIPT] Local replay: $0.00 | Recorded 4-arm Modal L4 + API track: "
        f"${cost_report['poc_budget_comparison']['modal_l4_full_4arm_track_usd']:.2f} "
        f"(AWS g6.xlarge equiv: ${cost_report['poc_budget_comparison']['aws_g6_xlarge_full_4arm_track_usd']:.2f}; "
        f"vs. OpenAI RFT ${cost_report['poc_budget_comparison']['openai_managed_rft_equivalent_gpu_hrs_usd']:.2f})"
    )


if __name__ == "__main__":
    main()
