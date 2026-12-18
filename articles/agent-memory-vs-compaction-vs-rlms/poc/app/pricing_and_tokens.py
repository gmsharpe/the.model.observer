#!/usr/bin/env python3
"""Token counting (tiktoken) and exact prompt-cache / RLM / vLLM billing utilities."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import sys
from typing import Any

import tiktoken

# Resolve repository root so shared/poc_tools/cost_tracker.py imports from any CWD
APP_DIR = Path(__file__).resolve().parent
REPO_ROOT = APP_DIR.parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from shared.poc_tools.cost_tracker import CostTracker  # noqa: E402

# List pricing (USD per 1M tokens) matching Anthropic Prompt Caching & OpenAI schedules
MODEL_PRICING_PER_1M: dict[str, dict[str, float]] = {
    "claude-sonnet-4": {
        "input": 3.00,
        "cache_read": 0.30,      # 0.10x input
        "cache_write_5m": 3.75,  # 1.25x input (5-min TTL)
        "cache_write_1h": 6.00,  # 2.00x input (1-hr TTL)
        "output": 15.00,         # 5.00x input
    },
    "claude-haiku-3.5": {
        "input": 0.80,
        "cache_read": 0.08,
        "cache_write_5m": 1.00,
        "cache_write_1h": 1.60,
        "output": 4.00,
    },
    "gpt-4o-mini": {
        "input": 0.15,
        "cache_read": 0.075,
        "cache_write_5m": 0.15,
        "cache_write_1h": 0.15,
        "output": 0.60,
    },
    "text-embedding-3-small": {
        "input": 0.02,
        "cache_read": 0.02,
        "cache_write_5m": 0.02,
        "cache_write_1h": 0.02,
        "output": 0.0,
    },
}

GPU_HOURLY_RATES_USD: dict[str, dict[str, Any]] = {
    "aws_g5_xlarge_a10g": {
        "provider": "aws",
        "instance_type": "g5.xlarge (1x A10G 24GB)",
        "ondemand_usd_hr": 1.006,
        "spot_usd_hr": 0.38,
        "monthly_730h_ondemand_usd": round(1.006 * 730, 2),
        "prefill_toks_per_sec": 5800.0,
        "batched_decode_toks_per_sec": 540.0,
    },
    "gcp_g2_standard_4_l4": {
        "provider": "gcp",
        "instance_type": "g2-standard-4 (1x L4 24GB)",
        "ondemand_usd_hr": 0.708,
        "spot_usd_hr": 0.28,
        "monthly_730h_ondemand_usd": round(0.708 * 730, 2),
        "prefill_toks_per_sec": 4200.0,
        "batched_decode_toks_per_sec": 410.0,
    },
}


@lru_cache(maxsize=1)
def _get_encoder() -> tiktoken.Encoding:
    return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    """Count exact BPE tokens using tiktoken cl100k_base."""
    if not text:
        return 0
    return len(_get_encoder().encode(text, disallowed_special=()))


@dataclass
class TurnCostBreakdown:
    uncached_input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    uncached_input_usd: float
    cache_read_usd: float
    cache_write_usd: float
    output_usd: float
    total_usd: float


def compute_turn_cost(
    model: str,
    uncached_input_tokens: int,
    cache_read_tokens: int,
    cache_write_tokens: int,
    output_tokens: int,
    ttl_tier: str = "5m",
) -> TurnCostBreakdown:
    """Compute exact USD cost separating uncached, 0.10x cached reads, 1.25x/2.0x writes, and 5x output."""
    rates = MODEL_PRICING_PER_1M[model]
    write_rate = rates["cache_write_1h"] if ttl_tier == "1h" else rates["cache_write_5m"]

    u_usd = (max(0, uncached_input_tokens) / 1_000_000) * rates["input"]
    r_usd = (max(0, cache_read_tokens) / 1_000_000) * rates["cache_read"]
    w_usd = (max(0, cache_write_tokens) / 1_000_000) * write_rate
    o_usd = (max(0, output_tokens) / 1_000_000) * rates["output"]
    total = u_usd + r_usd + w_usd + o_usd

    return TurnCostBreakdown(
        uncached_input_tokens=uncached_input_tokens,
        cache_read_tokens=cache_read_tokens,
        cache_write_tokens=cache_write_tokens,
        output_tokens=output_tokens,
        uncached_input_usd=u_usd,
        cache_read_usd=r_usd,
        cache_write_usd=w_usd,
        output_usd=o_usd,
        total_usd=total,
    )


def build_cost_tracker(run_name: str, units_processed: int = 1) -> CostTracker:
    """Create a studio CostTracker pre-loaded with our exact cache-tier model rates."""
    custom_rates = {
        "claude-sonnet-4": {"input": 3.00, "cached_input": 0.30, "output": 15.00},
        "claude-sonnet-4-cache-write-5m": {"input": 3.75, "cached_input": 3.75, "output": 0.0},
        "claude-sonnet-4-cache-write-1h": {"input": 6.00, "cached_input": 6.00, "output": 0.0},
        "claude-haiku-3.5": {"input": 0.80, "cached_input": 0.08, "output": 4.00},
        "gpt-4o-mini": {"input": 0.15, "cached_input": 0.075, "output": 0.60},
        "text-embedding-3-small": {"input": 0.02, "cached_input": 0.02, "output": 0.0},
    }
    return CostTracker(
        run_name=run_name,
        unit_label="session",
        units_processed=units_processed,
        custom_rates=custom_rates,
    )


def compute_vllm_breakeven(
    frontier_api_cost_per_session_usd: float,
    rlm_qwen_input_tokens_per_session: int,
    rlm_qwen_output_tokens_per_session: int,
    gpu_profile_key: str,
) -> dict[str, Any]:
    """Model hourly & monthly break-even sessions for self-hosted RLM-Qwen3-8B-v0.1 on vLLM.

    Separates vLLM prefill throughput from PagedAttention continuous-batched decode throughput.
    """
    prof = GPU_HOURLY_RATES_USD[gpu_profile_key]
    ondemand_hr = prof["ondemand_usd_hr"]
    spot_hr = prof["spot_usd_hr"]

    prefill_sec = rlm_qwen_input_tokens_per_session / prof["prefill_toks_per_sec"]
    decode_sec = rlm_qwen_output_tokens_per_session / prof["batched_decode_toks_per_sec"]
    sec_per_session = prefill_sec + decode_sec
    # Max capacity sessions/hr on 1 GPU at 75% safe utilization headroom
    max_sessions_per_hour = (3600.0 * 0.75) / max(1.0, sec_per_session)

    # Break-even sessions/hr where fixed GPU rent equals frontier API cost
    breakeven_sessions_hr_ondemand = ondemand_hr / max(1e-6, frontier_api_cost_per_session_usd)
    breakeven_sessions_hr_spot = spot_hr / max(1e-6, frontier_api_cost_per_session_usd)

    return {
        "gpu_profile": gpu_profile_key,
        "provider": prof["provider"],
        "instance_type": prof["instance_type"],
        "ondemand_usd_hr": ondemand_hr,
        "spot_usd_hr": spot_hr,
        "monthly_730h_ondemand_usd": prof["monthly_730h_ondemand_usd"],
        "monthly_730h_spot_usd": round(spot_hr * 730, 2),
        "estimated_gpu_sec_per_session": round(sec_per_session, 2),
        "max_safe_sessions_per_hour": round(max_sessions_per_hour, 2),
        "breakeven_sessions_per_hour_ondemand": round(breakeven_sessions_hr_ondemand, 2),
        "breakeven_sessions_per_month_ondemand": round(breakeven_sessions_hr_ondemand * 730, 0),
        "breakeven_sessions_per_hour_spot": round(breakeven_sessions_hr_spot, 2),
        "breakeven_sessions_per_month_spot": round(breakeven_sessions_hr_spot * 730, 0),
        "breakeven_utilization_pct_ondemand": round(
            min(100.0, (breakeven_sessions_hr_ondemand / max(0.01, max_sessions_per_hour)) * 100.0), 2
        ),
    }
