"""FinOps unit-economics and observability-baseline model powered by CostTracker.

Computes exact per-incident USD spend, monthly sweeps across 100 to 50,000 monthly
incidents (including Instacart's April 2026 ~25,000-pass scale), provider/caching
sensitivity (Claude Sonnet/Haiku uncached vs. 0.10x cached, OpenAI standard/budget),
and commercial observability log budgets (Datadog Log Management & AWS CloudWatch).
"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any


def _load_cost_tracker():
    """Import shared studio CostTracker from parent repo root with clean standalone fallback."""
    cur = Path(__file__).resolve()
    for parent in cur.parents:
        candidate = parent / "shared" / "poc_tools" / "cost_tracker.py"
        if candidate.exists():
            if str(candidate.parent) not in sys.path:
                sys.path.insert(0, str(candidate.parent))
            from cost_tracker import CostTracker, DEFAULT_MODEL_RATES_PER_1M

            return CostTracker, DEFAULT_MODEL_RATES_PER_1M

    # Minimal stdlib-only standalone fallback when exported outside the studio monorepo
    from dataclasses import asdict, dataclass, field
    from datetime import datetime, timezone

    fallback_rates: dict[str, dict[str, float]] = {
        "gpt-4o": {"input": 2.50, "cached_input": 1.25, "output": 10.00},
        "gpt-4o-mini": {"input": 0.15, "cached_input": 0.075, "output": 0.60},
        "claude-sonnet": {"input": 3.00, "cached_input": 0.30, "output": 15.00},
        "claude-haiku": {"input": 0.80, "cached_input": 0.08, "output": 4.00},
    }

    @dataclass
    class _UsageEvent:
        label: str
        model_or_service: str
        input_tokens: int = 0
        cached_input_tokens: int = 0
        output_tokens: int = 0
        unit_cost_override_usd: float | None = None
        latency_ms: float = 0.0
        cost_usd: float = 0.0

    @dataclass
    class _StandaloneCostTracker:
        run_name: str
        unit_label: str = "request"
        units_processed: int = 1
        events: list[_UsageEvent] = field(default_factory=list)

        def record_llm_call(
            self,
            label: str,
            model: str,
            input_tokens: int = 0,
            output_tokens: int = 0,
            cached_input_tokens: int = 0,
            latency_ms: float = 0.0,
        ) -> float:
            rates = fallback_rates[model]
            uncached_in = max(0, input_tokens - cached_input_tokens)
            cost = (
                (uncached_in / 1_000_000.0) * rates["input"]
                + (cached_input_tokens / 1_000_000.0) * rates["cached_input"]
                + (output_tokens / 1_000_000.0) * rates["output"]
            )
            self.events.append(
                _UsageEvent(
                    label=label,
                    model_or_service=model,
                    input_tokens=input_tokens,
                    cached_input_tokens=cached_input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=latency_ms,
                    cost_usd=cost,
                )
            )
            return cost

        def summary_dict(self) -> dict[str, Any]:
            units = max(1, self.units_processed)
            total_cost = sum(e.cost_usd for e in self.events)
            per_unit = total_cost / units
            by_label: dict[str, float] = {}
            for e in self.events:
                by_label[e.label] = by_label.get(e.label, 0.0) + e.cost_usd
            return {
                "run_name": self.run_name,
                "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "unit_label": self.unit_label,
                "units_processed": units,
                "total_events": len(self.events),
                "total_input_tokens": sum(e.input_tokens for e in self.events),
                "total_output_tokens": sum(e.output_tokens for e in self.events),
                "total_api_cost_usd": round(total_cost, 6),
                "cost_per_unit_usd": round(per_unit, 6),
                "projected_cost_usd": {
                    f"per_1k_{self.unit_label}s": round(per_unit * 1_000, 4),
                    f"per_100k_{self.unit_label}s": round(per_unit * 100_000, 2),
                    f"per_1m_{self.unit_label}s": round(per_unit * 1_000_000, 2),
                },
                "cost_by_stage_usd": {k: round(v, 6) for k, v in by_label.items()},
                "events": [asdict(e) for e in self.events],
            }

    return _StandaloneCostTracker, fallback_rates


CostTracker, DEFAULT_MODEL_RATES_PER_1M = _load_cost_tracker()

MONTHLY_VOLUME_TIERS: tuple[int, ...] = (100, 1_000, 5_000, 25_000, 50_000)

# Verified public observability list rates (sources.json: Datadog & AWS CloudWatch pricing)
OBSERVABILITY_RATES: dict[str, float] = {
    "datadog_ingest_per_gb_usd": 0.10,
    "datadog_index_15d_per_million_events_usd": 1.70,
    "cloudwatch_ingest_per_gb_usd": 0.50,
    "cloudwatch_insights_scan_per_gb_usd": 0.005,
    # Transparent normalization: 25 MB raw OTel logs (~25,000 events) per incident window
    "raw_log_mb_per_incident_window": 25.0,
    "events_per_incident_window": 25_000,
    "cloudwatch_scans_per_incident": 4.0,
}

# Monthly fixed platform maintenance floor (amortized platform engineering + infra upkeep)
# Modeling the hidden cost of maintaining 60 team profiles + 3 MCP surfaces vs. lean shared prefix.
PLATFORM_FIXED_MONTHLY_USD: dict[str, float] = {
    "Raw Log-Stuffing": 0.0,
    "Drain3 + Entropy Pre-Filter": 120.0,
    "Unclustered 3-MCP Multi-Agent (Instacart Pattern)": 2_400.0,
    "Storm-Gated Static-Prefix Tool-Query": 450.0,
    "Naive 10s Live Polling (Expedia Pattern)": 250.0,
    "Delta-Gated Live Polling + Drain3": 280.0,
}

# Provider pricing matrix matching Anthropic & OpenAI official pricing pages
PROVIDER_TIERS: dict[str, dict[str, Any]] = {
    "claude-sonnet-uncached": {"model": "claude-sonnet", "use_cache": False, "label": "Claude Sonnet (Uncached)"},
    "claude-sonnet-cached": {"model": "claude-sonnet", "use_cache": True, "label": "Claude Sonnet (0.10x Cached)"},
    "claude-haiku-cached": {"model": "claude-haiku", "use_cache": True, "label": "Claude Haiku (0.10x Cached)"},
    "gpt-4o-cached": {"model": "gpt-4o", "use_cache": True, "label": "OpenAI GPT-4o (0.50x Cached)"},
    "gpt-4o-mini-cached": {"model": "gpt-4o-mini", "use_cache": True, "label": "OpenAI GPT-4o-mini (0.50x Cached)"},
}


def compute_call_cost_usd(
    model: str,
    input_tokens: int,
    cached_input_tokens: int,
    output_tokens: int,
) -> float:
    """Calculate exact USD cost for one LLM call using official CostTracker rates.

    Args:
        model: Model key in `DEFAULT_MODEL_RATES_PER_1M`.
        input_tokens: Total input tokens (cached + uncached).
        cached_input_tokens: Portion of `input_tokens` billed at provider cache-read rate.
        output_tokens: Output completion tokens generated.

    Returns:
        Exact USD cost for this invocation.
    """
    rates = DEFAULT_MODEL_RATES_PER_1M[model]
    cached = min(max(0, cached_input_tokens), max(0, input_tokens))
    uncached = max(0, input_tokens - cached)
    return (
        (uncached / 1_000_000.0) * rates["input"]
        + (cached / 1_000_000.0) * rates["cached_input"]
        + (output_tokens / 1_000_000.0) * rates["output"]
    )


def compute_observability_baseline(monthly_incidents: int) -> dict[str, float]:
    """Compute monthly Datadog and AWS CloudWatch log budgets for an incident workload.

    Args:
        monthly_incidents: Number of triage-worthy incidents per month.

    Returns:
        Dictionary of monthly GB ingested and USD costs for Datadog (full & 20% index)
        and AWS CloudWatch Logs + Logs Insights scans.
    """
    gb_per_month = (monthly_incidents * OBSERVABILITY_RATES["raw_log_mb_per_incident_window"]) / 1024.0
    million_events = (monthly_incidents * OBSERVABILITY_RATES["events_per_incident_window"]) / 1_000_000.0

    # Datadog bills raw ingestion ($/GB) separately from 15-day searchable indexing ($/M events)
    dd_ingest = gb_per_month * OBSERVABILITY_RATES["datadog_ingest_per_gb_usd"]
    dd_index_100 = million_events * OBSERVABILITY_RATES["datadog_index_15d_per_million_events_usd"]
    dd_index_20 = dd_index_100 * 0.20  # Common selective-indexing budget (keep 20% of events hot)

    # AWS CloudWatch bundles ingestion ($0.50/GB) plus per-GB Logs Insights query scans during triage
    cw_ingest = gb_per_month * OBSERVABILITY_RATES["cloudwatch_ingest_per_gb_usd"]
    cw_scan = (
        gb_per_month
        * OBSERVABILITY_RATES["cloudwatch_scans_per_incident"]
        * OBSERVABILITY_RATES["cloudwatch_insights_scan_per_gb_usd"]
    )

    return {
        "monthly_incidents": monthly_incidents,
        "monthly_raw_log_gb": round(gb_per_month, 2),
        "datadog_full_index_usd": round(dd_ingest + dd_index_100, 2),
        "datadog_20pct_index_usd": round(dd_ingest + dd_index_20, 2),
        "cloudwatch_logs_usd": round(cw_ingest + cw_scan, 2),
    }


def build_finops_report(
    strategy_summaries: list[dict[str, Any]],
    output_path: Path,
) -> dict[str, Any]:
    """Build and persist the full CostTracker unit-economics & scale-sweep report.

    Args:
        strategy_summaries: Measured per-strategy metrics from `triage_harness.py`.
        output_path: Destination JSON file path (`poc/outputs/cost_report.json`).

    Returns:
        Full FinOps dictionary combining CostTracker event totals, volume sweeps
        (`100..50,000` incidents/mo), provider sensitivity, and observability baselines.
    """
    tracker = CostTracker(
        run_name="instacart-expedia-ai-oncall-log-triage-audit-50-incidents",
        unit_label="incident",
        units_processed=50,
    )

    # Record every strategy's aggregate 50-incident token usage inside CostTracker
    for strat in strategy_summaries:
        tracker.record_llm_call(
            label=strat["strategy_name"],
            model=strat["default_model"],
            input_tokens=int(strat["total_input_tokens_50"]),
            cached_input_tokens=int(strat["total_cached_input_tokens_50"]),
            output_tokens=int(strat["total_output_tokens_50"]),
            latency_ms=float(strat["p50_latency_ms"]),
        )

    base_report = tracker.summary_dict()

    # Build monthly spend sweep across 100 -> 50,000 incidents/month
    volume_sweep: list[dict[str, Any]] = []
    for vol in MONTHLY_VOLUME_TIERS:
        obs = compute_observability_baseline(vol)
        strat_costs: dict[str, dict[str, float]] = {}
        for strat in strategy_summaries:
            name = strat["strategy_name"]
            per_inc_llm = float(strat["cost_per_incident_usd"])
            fixed_floor = PLATFORM_FIXED_MONTHLY_USD.get(name, 0.0)
            llm_monthly = per_inc_llm * vol
            strat_costs[name] = {
                "llm_only_usd": round(llm_monthly, 2),
                "all_in_with_platform_floor_usd": round(llm_monthly + fixed_floor, 2),
                "effective_per_incident_all_in_usd": round((llm_monthly + fixed_floor) / max(1, vol), 4),
            }
        volume_sweep.append(
            {
                "monthly_incidents": vol,
                "observability_baseline": obs,
                "strategies": strat_costs,
            }
        )

    # Provider/tier sensitivity at Instacart's 25,000 monthly passes scale
    provider_sensitivity_25k: dict[str, dict[str, float]] = {}
    for strat in strategy_summaries:
        avg_in = strat["avg_input_tokens_per_incident"]
        avg_cached = strat["avg_cached_input_tokens_per_incident"]
        avg_out = strat["avg_output_tokens_per_incident"]
        row: dict[str, float] = {}
        for tier_id, tier_cfg in PROVIDER_TIERS.items():
            cached_toks = int(avg_cached) if tier_cfg["use_cache"] else 0
            c_inc = compute_call_cost_usd(tier_cfg["model"], int(avg_in), cached_toks, int(avg_out))
            row[tier_id] = round(c_inc * 25_000, 2)
        provider_sensitivity_25k[strat["strategy_name"]] = row

    # Exact crossover point: Storm-Gated Static-Prefix vs. Unclustered 3-MCP (all-in with platform floor)
    # Also Drain3 + Entropy Pre-Filter vs. Storm-Gated Static-Prefix
    by_name = {s["strategy_name"]: s for s in strategy_summaries}
    raw_c = by_name["Raw Log-Stuffing"]["cost_per_incident_usd"]
    drain_c = by_name["Drain3 + Entropy Pre-Filter"]["cost_per_incident_usd"]
    gated_c = by_name["Storm-Gated Static-Prefix Tool-Query"]["cost_per_incident_usd"]
    unclust_c = by_name["Unclustered 3-MCP Multi-Agent (Instacart Pattern)"]["cost_per_incident_usd"]

    # Crossover where Drain3 + Entropy all-in beats Raw Log-Stuffing
    drain_vs_raw_crossover = int(
        round(
            (PLATFORM_FIXED_MONTHLY_USD["Drain3 + Entropy Pre-Filter"] - PLATFORM_FIXED_MONTHLY_USD["Raw Log-Stuffing"])
            / max(1e-6, raw_c - drain_c)
        )
    )
    # Crossover where Storm-Gated all-in beats Raw Log-Stuffing
    gated_vs_raw_crossover = int(
        round(
            (
                PLATFORM_FIXED_MONTHLY_USD["Storm-Gated Static-Prefix Tool-Query"]
                - PLATFORM_FIXED_MONTHLY_USD["Raw Log-Stuffing"]
            )
            / max(1e-6, raw_c - gated_c)
        )
    )

    full_report = {
        **base_report,
        "local_replay_spend_usd": 0.0,
        "pricing_rates_per_1m_tokens": {
            k: DEFAULT_MODEL_RATES_PER_1M[k] for k in ("claude-sonnet", "claude-haiku", "gpt-4o", "gpt-4o-mini")
        },
        "observability_rates": OBSERVABILITY_RATES,
        "platform_fixed_monthly_usd": PLATFORM_FIXED_MONTHLY_USD,
        "crossovers": {
            "drain3_beats_raw_log_stuffing_all_in_incidents_per_mo": drain_vs_raw_crossover,
            "storm_gated_beats_raw_log_stuffing_all_in_incidents_per_mo": gated_vs_raw_crossover,
            "unclustered_vs_storm_gated_savings_pct_at_25k": round(
                (1.0 - (gated_c / max(1e-9, unclust_c))) * 100.0, 1
            ),
        },
        "monthly_volume_sweep": volume_sweep,
        "provider_sensitivity_at_25k_incidents_usd": provider_sensitivity_25k,
    }

    import json

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(full_report, indent=2) + "\n", encoding="utf-8")
    return full_report
