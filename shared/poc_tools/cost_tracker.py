#!/usr/bin/env python3
"""Reusable PoC cost, token, latency, and cross-cloud/architecture estimator.

Designed for the `cost-transparency` and `cross-architecture-cost-comparison` studio themes:
1. Tracks LLM, embedding, VLM/OCR, and API usage + wall-clock latency inside any Python PoC.
2. Computes exact PoC run cost in USD and extrapolates unit economics (per 1k / 100k / 1M units).
3. Compares running the measured compute profile (requests, duration, vCPU, RAM, egress) across
   serverless & container architectures on AWS, Azure, Google Cloud, and Cloudflare.
4. Emits `poc/outputs/cost_report.json` + ready-to-render table specs for `shared/asset_tools/render_table.py`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Any

# Baseline public list prices (USD per 1M tokens) — override or extend via `custom_rates` as pricing evolves.
DEFAULT_MODEL_RATES_PER_1M: dict[str, dict[str, float]] = {
    # OpenAI
    "gpt-4o": {"input": 2.50, "cached_input": 1.25, "output": 10.00},
    "gpt-4o-mini": {"input": 0.15, "cached_input": 0.075, "output": 0.60},
    "gpt-4.1": {"input": 2.00, "cached_input": 0.50, "output": 8.00},
    "gpt-4.1-mini": {"input": 0.40, "cached_input": 0.10, "output": 1.60},
    "gpt-4.1-nano": {"input": 0.10, "cached_input": 0.025, "output": 0.40},
    "gpt-4-turbo-preview": {"input": 10.00, "cached_input": 10.00, "output": 30.00},
    "text-embedding-3-small": {"input": 0.02, "cached_input": 0.02, "output": 0.0},
    "text-embedding-3-large": {"input": 0.13, "cached_input": 0.13, "output": 0.0},
    # Anthropic (Claude) — explicit prompt caching: 0.10x cache read
    "claude-opus": {"input": 15.00, "cached_input": 1.50, "output": 75.00},
    "claude-sonnet": {"input": 3.00, "cached_input": 0.30, "output": 15.00},
    "claude-haiku": {"input": 0.80, "cached_input": 0.08, "output": 4.00},
    # Google Gemini — implicit/explicit context caching (~0.25x cache read)
    "gemini-flash": {"input": 0.15, "cached_input": 0.0375, "output": 0.60},
    "gemini-2.5-flash": {"input": 0.15, "cached_input": 0.0375, "output": 0.60},
    "gemini-pro": {"input": 1.25, "cached_input": 0.3125, "output": 10.00},
    "gemini-2.5-pro": {"input": 1.25, "cached_input": 0.3125, "output": 10.00},
    # Mistral AI (Mistral Large, Small, Codestral)
    "mistral-large-latest": {"input": 2.00, "cached_input": 2.00, "output": 6.00},
    "mistral-small-latest": {"input": 0.10, "cached_input": 0.10, "output": 0.30},
    "codestral-latest": {"input": 0.30, "cached_input": 0.30, "output": 0.90},
    # OpenRouter / Open-Weights Cloud APIs (Qwen, DeepSeek, xAI Grok, Cohere)
    "openrouter-qwen": {"input": 0.06, "cached_input": 0.06, "output": 0.36},
    "deepseek-chat": {"input": 0.27, "cached_input": 0.07, "output": 1.10},
    "grok-3-mini": {"input": 0.30, "cached_input": 0.075, "output": 0.50},
    "command-r-plus": {"input": 2.50, "cached_input": 2.50, "output": 10.00},
}

# Baseline pay-as-you-go serverless/container compute rates (excluding free tiers for apples-to-apples scale modeling).
CLOUD_COMPUTE_PROFILES: dict[str, dict[str, Any]] = {
    "Azure Container Apps (Consumption)": {
        "provider": "azure",
        "billing_mode": "wall_clock",
        "vcpu_sec_usd": 0.000024,
        "gb_sec_usd": 0.000003,
        "per_million_req_usd": 0.40,
        "min_idle_monthly_usd": 0.0,
        "notes": "Scale-to-zero HTTP/SSE containers; billing pauses at 0 replicas.",
    },
    "AWS Fargate Spot / On-Demand (Always-Warm 1 Task)": {
        "provider": "aws",
        "billing_mode": "fixed",
        "vcpu_sec_usd": 0.0,
        "gb_sec_usd": 0.0,
        "per_million_req_usd": 0.0,
        "fixed_vcpu_hour_usd": 0.04048,
        "fixed_gb_hour_usd": 0.004445,
        "min_idle_monthly_usd": 32.35,  # ~730h for 1 vCPU + 1 GB baseline
        "notes": "Zero cold start, but pays 24/7 idle floor unless scaled down.",
    },
    "AWS Lambda (x86 / ARM64 Equivalent)": {
        "provider": "aws",
        "billing_mode": "wall_clock",
        "supports_concurrency": False,
        "vcpu_sec_usd": 0.0,  # Lambda bills combined GB-sec (~1.76 GB = 1 vCPU)
        "gb_sec_usd": 0.0000166667,
        "per_million_req_usd": 0.20,
        "min_idle_monthly_usd": 0.0,
        "notes": "1 req/sandbox (no intra-sandbox concurrency); full wall-clock GB-sec billing across LLM I/O waits.",
    },
    "Google Cloud Run (CPU Allocated During Request)": {
        "provider": "gcp",
        "billing_mode": "wall_clock",
        "vcpu_sec_usd": 0.000024,
        "gb_sec_usd": 0.0000025,
        "per_million_req_usd": 0.40,
        "min_idle_monthly_usd": 0.0,
        "notes": "Scale-to-zero containers with concurrent requests per instance (L4 GPU tier adds $0.0001867/GPU-sec + 4 vCPU/16 GiB floor).",
    },
    "Cloudflare Workers (Standard Paid)": {
        "provider": "cloudflare",
        "billing_mode": "cpu_only",
        "vcpu_sec_usd": 0.00002,  # $0.02 per million CPU-ms
        "gb_sec_usd": 0.0,
        "per_million_req_usd": 0.30,
        "min_idle_monthly_usd": 5.00,  # Workers Paid base plan
        "notes": "0ms global edge cold start; billed on actual CPU-ms (not I/O wait time!); strict 128 MB isolate RAM cap.",
    },
    "Cloudflare Containers (Active CPU + Wall Memory)": {
        "provider": "cloudflare",
        "billing_mode": "split_active_cpu_wall_mem",
        "vcpu_sec_usd": 0.000020,
        "gb_sec_usd": 0.0000025,
        "per_million_req_usd": 0.30,
        "min_idle_monthly_usd": 5.00,  # Workers Paid base plan
        "notes": "~648 ms median cold start; active CPU + wall RAM billing (explicitly destroy() to avoid sleepAfter memory tail).",
    },
    "Vercel Fluid Compute (Active CPU + Provisioned Memory)": {
        "provider": "vercel",
        "billing_mode": "split_active_cpu_wall_mem",
        "vcpu_sec_usd": 0.00003556,  # $0.128 / Active CPU-hr
        "gb_sec_usd": 0.000002944,  # $0.0106 / Provisioned GB-hr (ticks during SSE/LLM waits)
        "per_million_req_usd": 0.60,
        "min_idle_monthly_usd": 0.0,
        "notes": "Concurrent Node instances; Active CPU pauses during LLM waits, but Provisioned Memory keeps metering across SSE stalls.",
    },
    "Vercel Sandbox (Firecracker MicroVM)": {
        "provider": "vercel",
        "billing_mode": "split_active_cpu_wall_mem",
        "supports_concurrency": False,
        "vcpu_sec_usd": 0.00003556,  # $0.128 / Active CPU-hr
        "gb_sec_usd": 0.000005889,  # $0.0212 / Provisioned GB-hr
        "per_million_req_usd": 0.0,
        "min_idle_monthly_usd": 0.0,
        "notes": "1 session/Firecracker MicroVM; Active CPU pauses on idle, but Provisioned Memory ($0.0212/GB-hr) ticks while alive.",
    },
    "Modal Sandbox (gVisor Compute — 3x Sandbox Rate)": {
        "provider": "modal",
        "billing_mode": "wall_clock",
        "supports_concurrency": False,
        "vcpu_sec_usd": 0.0000393,  # ~3x standard Modal CPU ($0.0000131/core-sec)
        "gb_sec_usd": 0.00000666,  # ~3x standard Modal RAM ($0.00000222/GB-sec)
        "per_million_req_usd": 0.0,
        "min_idle_monthly_usd": 0.0,
        "notes": "1 session/gVisor sandbox (no multiplexing); watch 3x sandbox multiplier on max(requested, actual) reservation.",
    },
}


@dataclass
class UsageEvent:
    label: str
    model_or_service: str
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    unit_cost_override_usd: float | None = None
    latency_ms: float = 0.0
    cost_usd: float = 0.0


@dataclass
class CostTracker:
    """Track PoC API/token spend, wall-clock compute, and cross-architecture unit economics."""

    run_name: str
    unit_label: str = "request"  # e.g., "query", "PDF page", "agent task"
    units_processed: int = 1
    custom_rates: dict[str, dict[str, float]] = field(default_factory=dict)
    events: list[UsageEvent] = field(default_factory=list)
    _start_ts: float = field(default_factory=time.perf_counter)

    def __enter__(self) -> "CostTracker":
        self._start_ts = time.perf_counter()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.total_wall_seconds = time.perf_counter() - self._start_ts

    def record_llm_call(
        self,
        label: str,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_input_tokens: int = 0,
        latency_ms: float = 0.0,
    ) -> float:
        rates = {**DEFAULT_MODEL_RATES_PER_1M, **self.custom_rates}.get(model)
        if not rates:
            raise KeyError(
                f"Model '{model}' not in DEFAULT_MODEL_RATES_PER_1M. Pass `custom_rates={{'{model}': {{'input': ..., 'output': ...}}}}`."
            )
        uncached_in = max(0, input_tokens - cached_input_tokens)
        cost = (
            (uncached_in / 1_000_000) * rates["input"]
            + (cached_input_tokens / 1_000_000) * rates.get("cached_input", rates["input"])
            + (output_tokens / 1_000_000) * rates.get("output", 0.0)
        )
        self.events.append(
            UsageEvent(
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

    def record_fixed_cost(self, label: str, service: str, cost_usd: float, latency_ms: float = 0.0) -> float:
        self.events.append(
            UsageEvent(
                label=label,
                model_or_service=service,
                unit_cost_override_usd=cost_usd,
                latency_ms=latency_ms,
                cost_usd=cost_usd,
            )
        )
        return cost_usd

    @property
    def total_api_cost_usd(self) -> float:
        return sum(e.cost_usd for e in self.events)

    def summary_dict(self) -> dict[str, Any]:
        units = max(1, self.units_processed)
        per_unit = self.total_api_cost_usd / units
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
            "total_api_cost_usd": round(self.total_api_cost_usd, 6),
            "cost_per_unit_usd": round(per_unit, 6),
            "projected_cost_usd": {
                f"per_1k_{self.unit_label}s": round(per_unit * 1_000, 4),
                f"per_100k_{self.unit_label}s": round(per_unit * 100_000, 2),
                f"per_1m_{self.unit_label}s": round(per_unit * 1_000_000, 2),
            },
            "cost_by_stage_usd": {k: round(v, 6) for k, v in by_label.items()},
            "events": [asdict(e) for e in self.events],
        }

    def save_report(self, output_path: Path) -> dict[str, Any]:
        data = self.summary_dict()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return data

    @staticmethod
    def compare_cloud_hosting(
        monthly_requests: list[int],
        avg_wall_ms: float,
        avg_cpu_ms: float,
        vcpu: float = 1.0,
        memory_gb: float = 1.0,
        concurrency_per_instance: int = 1,
    ) -> dict[str, Any]:
        """Compare monthly hosting cost across cloud architectures for a measured request profile.

        Distinguishes wall-clock duration (`avg_wall_ms`, relevant for containers/Lambda waiting on
        upstream LLM I/O) from active CPU time (`avg_cpu_ms`, relevant for Cloudflare Workers CPU-ms billing).
        """
        wall_sec = avg_wall_ms / 1000.0
        cpu_sec = avg_cpu_ms / 1000.0
        eff_wall_sec = wall_sec / max(1, concurrency_per_instance)

        rows: list[list[str]] = []
        raw_matrix: dict[str, dict[str, float]] = {}

        for arch_name, prof in CLOUD_COMPUTE_PROFILES.items():
            raw_matrix[arch_name] = {}
            row = [arch_name]
            mode = prof.get("billing_mode")
            if not mode:
                if "fixed_vcpu_hour_usd" in prof:
                    mode = "fixed"
                elif prof["provider"] == "cloudflare":
                    mode = "cpu_only"
                else:
                    mode = "wall_clock"
            inst_wall_sec = eff_wall_sec if prof.get("supports_concurrency", True) else wall_sec
            for reqs in monthly_requests:
                if mode == "fixed":
                    # Always-warm baseline task (730 hrs/mo)
                    cost = 730.0 * (vcpu * prof["fixed_vcpu_hour_usd"] + memory_gb * prof["fixed_gb_hour_usd"])
                elif mode == "cpu_only":
                    # Workers Paid bills active CPU time, not upstream LLM I/O wait
                    cost = prof["min_idle_monthly_usd"] + (reqs * cpu_sec * prof["vcpu_sec_usd"]) + (
                        (reqs / 1_000_000) * prof["per_million_req_usd"]
                    )
                elif mode == "split_active_cpu_wall_mem":
                    # Active CPU pauses during I/O wait, while provisioned memory ticks over effective wall time
                    active_cpu_cost = reqs * cpu_sec * vcpu * prof["vcpu_sec_usd"]
                    wall_mem_cost = reqs * inst_wall_sec * memory_gb * prof["gb_sec_usd"]
                    req_cost = (reqs / 1_000_000) * prof["per_million_req_usd"]
                    cost = prof["min_idle_monthly_usd"] + active_cpu_cost + wall_mem_cost + req_cost
                else:
                    compute_cost = reqs * inst_wall_sec * (
                        vcpu * prof["vcpu_sec_usd"] + memory_gb * prof["gb_sec_usd"]
                    )
                    req_cost = (reqs / 1_000_000) * prof["per_million_req_usd"]
                    cost = max(prof["min_idle_monthly_usd"], compute_cost + req_cost)
                raw_matrix[arch_name][str(reqs)] = round(cost, 2)
                row.append(f"${cost:,.2f}/mo")
            row.append(prof["notes"])
            rows.append(row)

        headers = ["Architecture / Cloud"] + [f"{r:,} req/mo" for r in monthly_requests] + ["Billing Behavior"]
        return {
            "title": "Monthly Infrastructure Cost Across Cloud Architectures",
            "subtitle": (
                f"Workload profile: {avg_wall_ms:.0f} ms wall time ({avg_cpu_ms:.0f} ms active CPU), "
                f"{vcpu:g} vCPU, {memory_gb:g} GB RAM (concurrency={concurrency_per_instance} on shared containers; 1 req/sandbox on Lambda/MicroVMs)"
            ),
            "headers": headers,
            "rows": rows,
            "footnote": "Excludes one-time free-tier allowances to show true marginal scaling economics (USD/month).",
            "raw_usd": raw_matrix,
        }


if __name__ == "__main__":
    # Quick CLI utility to generate a cross-cloud table JSON from measured PoC parameters
    import argparse

    parser = argparse.ArgumentParser(description="Generate cross-architecture cloud cost comparison JSON.")
    parser.add_argument("--wall-ms", type=float, default=850.0, help="Average request wall time in ms")
    parser.add_argument("--cpu-ms", type=float, default=35.0, help="Average active CPU time in ms")
    parser.add_argument("--vcpu", type=float, default=1.0)
    parser.add_argument("--memory-gb", type=float, default=1.0)
    parser.add_argument("--concurrency", type=int, default=10, help="Concurrent requests per container instance")
    parser.add_argument("--tiers", default="10000,100000,1000000", help="Comma-separated monthly request volumes")
    parser.add_argument("--output", type=Path, required=True, help="Output JSON table spec path")
    args = parser.parse_args()

    tiers = [int(x.strip()) for x in args.tiers.split(",") if x.strip()]
    table_spec = CostTracker.compare_cloud_hosting(
        monthly_requests=tiers,
        avg_wall_ms=args.wall_ms,
        avg_cpu_ms=args.cpu_ms,
        vcpu=args.vcpu,
        memory_gb=args.memory_gb,
        concurrency_per_instance=args.concurrency,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(table_spec, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote cross-architecture cost table spec to {args.output}")
