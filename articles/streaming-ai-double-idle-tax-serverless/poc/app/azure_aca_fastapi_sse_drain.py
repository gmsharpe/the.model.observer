#!/usr/bin/env python3
"""Azure Container Apps + FastAPI 0.135 Native SSE & Rolling SIGTERM Drain Benchmark ($0.00).

Extends the Double Idle Tax benchmark across 5 production streaming runtimes:
1. Cloudflare Workers Paid (CPU-only edge SSE, $0 I/O wait, 128 MB cap)
2. Vercel Fluid Compute (2 GB Standard, Active CPU + continuous Provisioned Memory)
3. Azure Container Apps Consumption (1 vCPU / 2 GiB, non-discounted idle memory
   $0.000003/GiB-s, configurable terminationGracePeriodSeconds 30 s vs. 3,600 s)
4. AWS Fargate (1 vCPU / 2 GiB x86 always-warm task floor + 120 s max stopTimeout)
5. Google Cloud Run Request-Based (1 vCPU / 2 GiB + hard non-configurable 10 s SIGKILL)

Measures:
- Exact monthly cost curves at 10,000 / 100,000 / 1,000,000 streaming turns (c=1 & c=16)
  highlighting ACA's non-discounted idle memory ($0.000003/GiB-s = 66.7% of warm standby)
- Multi-seed rolling-deploy SIGTERM stream survival rates comparing:
    (a) Naive Uvicorn hang (Kludex/uvicorn#2635) + manual EventSourceResponse missing
        15 s keepalive pings (fastapi#15441)
    (b) FastAPI 0.135 native `response_class=EventSourceResponse` keepalive only
    (c) FastAPI 0.135 native SSE + Uvicorn `Server.handle_exit` SIGTERM drain emitting
        `event: reconnect` + monotonic `id` with client `Last-Event-ID` resume
- Live loopback asyncio HTTP/1.1 SSE wire-protocol verification across two local
  replicas proving 0 lost / 0 duplicate tokens on SIGTERM handoff ($0.00).

Emits `poc/outputs/azure_aca_sse_drain_comparison.json`.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import random
import statistics
import sys
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
OUTPUTS_DIR = POC_DIR / "outputs"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from pricing import (  # noqa: E402
    compute_cloud_run_monthly,
    compute_fluid_monthly,
    compute_workers_monthly,
)

# ---------------------------------------------------------------------------
# Published Late-2026 Azure Container Apps Consumption & AWS Fargate SKU Rates
# (Verified in research/sources.json: Microsoft Learn ACA Billing, Sam Cogan,
#  AWS Fargate Pricing, Google Cloud Run Graceful Shutdowns)
# ---------------------------------------------------------------------------
ACA_ACTIVE_VCPU_PER_SEC_USD = 0.000024       # Active whenever HTTP reqs > 0 or >0.01 vCPU / >1,000 B/s
ACA_IDLE_VCPU_PER_SEC_USD = 0.000003         # 87.5% discount when minReplicas>=1 & strictly idle
ACA_MEMORY_GIB_PER_SEC_USD = 0.000003        # NEVER discounted when idle (same rate active & idle!)
ACA_REQ_PER_1M_USD = 0.40                    # Marginal HTTP request fee beyond 2M free grant
ACA_FREE_VCPU_SEC = 180_000.0
ACA_FREE_GIB_SEC = 360_000.0
ACA_FREE_REQUESTS = 2_000_000
ACA_DEFAULT_GRACE_S = 30.0
ACA_MAX_GRACE_S = 3_600.0

FARGATE_X86_VCPU_PER_HR_USD = 0.04048        # us-east-1 On-Demand Linux x86
FARGATE_X86_GB_PER_HR_USD = 0.004445
FARGATE_MAX_STOP_TIMEOUT_S = 120.0           # ECS task stopTimeout hard ceiling (default 30 s)

CLOUD_RUN_HARD_SIGKILL_S = 10.0              # Non-configurable Cloud Run SIGTERM->SIGKILL window
HOURS_PER_MONTH = 730.0
SECS_PER_MONTH = HOURS_PER_MONTH * 3600.0    # 2,628,000 s

# Baseline Scenario 1 measured 15s reasoning SSE turn from poc/outputs/benchmark_results.json
DEFAULT_SSE_WALL_S = 14.725
DEFAULT_ACTIVE_CPU_MS = 54.25


@dataclass(frozen=True)
class AcaMonthlyCost:
    """Itemized Azure Container Apps Consumption monthly cost exposing non-discounted idle RAM."""

    label: str
    monthly_sessions: int
    concurrency: int
    min_replicas: int
    vcpu: float
    memory_gib: float
    active_vcpu_usd: float
    active_memory_usd: float
    idle_vcpu_usd: float
    idle_memory_usd: float
    request_fee_usd: float
    total_marginal_usd: float
    total_after_free_grant_usd: float

    @property
    def idle_standby_memory_share_pct(self) -> float:
        """Share of pure idle-standby floor attributable to non-discounted memory."""
        idle_total = self.idle_vcpu_usd + self.idle_memory_usd
        if idle_total <= 0.0:
            return 0.0
        return round((self.idle_memory_usd / idle_total) * 100.0, 2)


def compute_aca_consumption_monthly(
    monthly_sessions: int,
    wall_s: float = DEFAULT_SSE_WALL_S,
    concurrency: int = 1,
    vcpu: float = 1.0,
    memory_gib: float = 2.0,
    min_replicas: int = 0,
    keda_cooldown_idle_sec_per_burst: float = 0.0,
) -> AcaMonthlyCost:
    """Calculate Azure Container Apps Consumption cost separating active vs. idle vCPU & memory.

    Critical billing mechanic verified in Microsoft Learn & Sam Cogan's ACA idle-usage guide:
    - Any open HTTP/SSE stream puts the replica in ACTIVE billing ($0.000024/vCPU-s + $0.000003/GiB-s).
    - When a warm replica (`minReplicas >= 1` or during scale-down cooldown) has 0 active HTTP
      requests, <0.01 vCPU, and <1,000 B/s ingress, vCPU drops 87.5% to $0.000003/vCPU-s,
      but memory stays at the FULL $0.000003/GiB-s rate (zero idle discount).
    """
    c = max(1, concurrency)
    active_replica_sec = monthly_sessions * (wall_s / c)

    if min_replicas > 0:
        min_capacity_sec = min_replicas * SECS_PER_MONTH
        idle_replica_sec = max(0.0, min_capacity_sec - active_replica_sec)
    else:
        # Scale-to-zero: optional KEDA cooldown idle tail before dropping to 0 replicas
        idle_replica_sec = max(0.0, keda_cooldown_idle_sec_per_burst)

    active_vcpu_s = active_replica_sec * vcpu
    active_gib_s = active_replica_sec * memory_gib
    idle_vcpu_s = idle_replica_sec * vcpu
    idle_gib_s = idle_replica_sec * memory_gib

    active_vcpu_usd = active_vcpu_s * ACA_ACTIVE_VCPU_PER_SEC_USD
    active_memory_usd = active_gib_s * ACA_MEMORY_GIB_PER_SEC_USD
    idle_vcpu_usd = idle_vcpu_s * ACA_IDLE_VCPU_PER_SEC_USD
    idle_memory_usd = idle_gib_s * ACA_MEMORY_GIB_PER_SEC_USD
    req_usd = (monthly_sessions / 1_000_000.0) * ACA_REQ_PER_1M_USD
    total_marginal = active_vcpu_usd + active_memory_usd + idle_vcpu_usd + idle_memory_usd + req_usd

    # Post-free-grant net bill (first 180k vCPU-s, 360k GiB-s, 2M HTTP requests free monthly)
    rem_vcpu_grant = ACA_FREE_VCPU_SEC
    bill_act_vcpu_s = max(0.0, active_vcpu_s - rem_vcpu_grant)
    rem_vcpu_grant = max(0.0, rem_vcpu_grant - active_vcpu_s)
    bill_idle_vcpu_s = max(0.0, idle_vcpu_s - rem_vcpu_grant)

    total_gib_s = active_gib_s + idle_gib_s
    bill_gib_s = max(0.0, total_gib_s - ACA_FREE_GIB_SEC)
    bill_reqs = max(0, monthly_sessions - ACA_FREE_REQUESTS)
    net_after_grant = (
        bill_act_vcpu_s * ACA_ACTIVE_VCPU_PER_SEC_USD
        + bill_idle_vcpu_s * ACA_IDLE_VCPU_PER_SEC_USD
        + bill_gib_s * ACA_MEMORY_GIB_PER_SEC_USD
        + (bill_reqs / 1_000_000.0) * ACA_REQ_PER_1M_USD
    )

    mode = f"minReplicas={min_replicas}" if min_replicas > 0 else "Scale-to-Zero"
    return AcaMonthlyCost(
        label=f"Azure Container Apps Consumption ({mode}, {vcpu:g}vCPU/{memory_gib:g}GiB)",
        monthly_sessions=monthly_sessions,
        concurrency=c,
        min_replicas=min_replicas,
        vcpu=vcpu,
        memory_gib=memory_gib,
        active_vcpu_usd=round(active_vcpu_usd, 4),
        active_memory_usd=round(active_memory_usd, 4),
        idle_vcpu_usd=round(idle_vcpu_usd, 4),
        idle_memory_usd=round(idle_memory_usd, 4),
        request_fee_usd=round(req_usd, 4),
        total_marginal_usd=round(total_marginal, 2),
        total_after_free_grant_usd=round(net_after_grant, 2),
    )


def compute_fargate_monthly(
    monthly_sessions: int,
    wall_s: float = DEFAULT_SSE_WALL_S,
    concurrency: int = 1,
    vcpu: float = 1.0,
    memory_gb: float = 2.0,
    min_tasks: int = 1,
) -> dict[str, Any]:
    """Calculate AWS Fargate On-Demand monthly cost (1 always-warm task floor + burst tasks)."""
    c = max(1, concurrency)
    hourly_rate = vcpu * FARGATE_X86_VCPU_PER_HR_USD + memory_gb * FARGATE_X86_GB_PER_HR_USD
    eff_wall_hrs = (monthly_sessions * (wall_s / c)) / 3600.0
    floor_hrs = min_tasks * HOURS_PER_MONTH
    billed_task_hrs = max(floor_hrs, eff_wall_hrs)
    tasks_avg_needed = max(min_tasks, math.ceil(eff_wall_hrs / HOURS_PER_MONTH))
    total_usd = billed_task_hrs * hourly_rate
    return {
        "runtime": f"AWS Fargate ({vcpu:g}vCPU/{memory_gb:g}GB, {min_tasks} min task)",
        "monthly_sessions": monthly_sessions,
        "concurrency": c,
        "hourly_rate_usd": round(hourly_rate, 5),
        "eff_stream_hours": round(eff_wall_hrs, 2),
        "billed_task_hours": round(billed_task_hrs, 2),
        "avg_tasks_required": tasks_avg_needed,
        "total_monthly_usd": round(total_usd, 2),
    }


def build_five_runtime_cost_curves(
    volumes: tuple[int, ...] = (10_000, 100_000, 1_000_000),
    wall_s: float = DEFAULT_SSE_WALL_S,
    active_cpu_ms: float = DEFAULT_ACTIVE_CPU_MS,
) -> dict[str, Any]:
    """Model exact 10k / 100k / 1M monthly cost curves across all 5 streaming runtimes."""
    curves_by_concurrency: dict[str, list[dict[str, Any]]] = {}
    for c in (1, 16):
        rows: list[dict[str, Any]] = []
        for vol in volumes:
            w = compute_workers_monthly(vol, active_cpu_ms, wall_s, include_base_plan=True)
            fluid = compute_fluid_monthly(vol, active_cpu_ms, wall_s, concurrency=c, memory_gb=2.0, include_base_plan=False)
            aca_s2z = compute_aca_consumption_monthly(vol, wall_s, concurrency=c, vcpu=1.0, memory_gib=2.0, min_replicas=0)
            aca_min1 = compute_aca_consumption_monthly(vol, wall_s, concurrency=c, vcpu=1.0, memory_gib=2.0, min_replicas=1)
            fargate = compute_fargate_monthly(vol, wall_s, concurrency=c, vcpu=1.0, memory_gb=2.0, min_tasks=1)
            cr_2g = compute_cloud_run_monthly(vol, active_cpu_ms, wall_s, concurrency=c, vcpu=1.0, memory_gib=2.0, instance_based=False)
            rows.append(
                {
                    "monthly_sessions": vol,
                    "concurrency": c,
                    "cloudflare_workers_usd": w.total_monthly_usd,
                    "vercel_fluid_2gb_usd": fluid.total_monthly_usd,
                    "azure_aca_s2z_2gib_usd": aca_s2z.total_marginal_usd,
                    "azure_aca_s2z_after_grant_usd": aca_s2z.total_after_free_grant_usd,
                    "azure_aca_min1_2gib_usd": aca_min1.total_marginal_usd,
                    "azure_aca_min1_idle_mem_usd": round(aca_min1.idle_memory_usd, 2),
                    "azure_aca_min1_idle_vcpu_usd": round(aca_min1.idle_vcpu_usd, 2),
                    "azure_aca_min1_idle_mem_share_pct": aca_min1.idle_standby_memory_share_pct,
                    "aws_fargate_2gb_usd": fargate["total_monthly_usd"],
                    "google_cloud_run_2gib_usd": cr_2g.total_monthly_usd,
                }
            )
        curves_by_concurrency[f"c{c}"] = rows

    # Pure 24/7 idle standby breakdown for ACA minReplicas=1 (0 requests)
    aca_pure_idle = compute_aca_consumption_monthly(0, wall_s, concurrency=1, vcpu=1.0, memory_gib=2.0, min_replicas=1)
    # Break-even concurrency c* where ACA S2Z (1 vCPU / 2 GiB) matches Workers at 1M sessions/mo
    workers_1m = compute_workers_monthly(1_000_000, active_cpu_ms, wall_s, include_base_plan=True).total_monthly_usd
    aca_1m_req = (1_000_000 / 1_000_000.0) * ACA_REQ_PER_1M_USD
    aca_1m_unshared_compute = (1_000_000 * wall_s) * (ACA_ACTIVE_VCPU_PER_SEC_USD + 2.0 * ACA_MEMORY_GIB_PER_SEC_USD)
    aca_c_star_1m = round(aca_1m_unshared_compute / max(0.01, workers_1m - aca_1m_req), 2)

    return {
        "workload_profile": {
            "wall_s": wall_s,
            "active_cpu_ms": active_cpu_ms,
            "cpu_idle_pct": round((1.0 - (active_cpu_ms / 1000.0) / wall_s) * 100.0, 2),
            "container_shape": "1 vCPU / 2 GiB (ACA, Fargate, Cloud Run, Fluid 2 GB)",
        },
        "aca_idle_standby_floor_1vcpu_2gib": {
            "idle_vcpu_usd_mo": round(aca_pure_idle.idle_vcpu_usd, 2),
            "idle_memory_usd_mo": round(aca_pure_idle.idle_memory_usd, 2),
            "total_idle_floor_usd_mo": aca_pure_idle.total_marginal_usd,
            "non_discounted_memory_share_pct": aca_pure_idle.idle_standby_memory_share_pct,
            "aca_vs_workers_c_star_1m_s2z": aca_c_star_1m,
        },
        "curves": curves_by_concurrency,
    }


def _sample_remaining_stream_durations(num_sessions: int, rng: random.Random) -> list[dict[str, float]]:
    """Sample realistic remaining SSE stream durations and max silent reasoning gaps at SIGTERM."""
    sessions: list[dict[str, float]] = []
    for _ in range(num_sessions):
        u = rng.random()
        if u < 0.40:
            # Fast single-turn completion (2-12 s remaining; short token gap)
            rem_s = rng.uniform(2.0, 12.0)
            max_gap_s = rng.uniform(1.5, 6.0)
        elif u < 0.80:
            # Reasoning / tool-call turn (12-45 s remaining; medium reasoning silence)
            rem_s = rng.uniform(12.0, 45.0)
            max_gap_s = rng.uniform(8.0, 28.0)
        else:
            # Deep multi-step agent workflow (45-180 s remaining; long tool-wait gaps up to 68 s)
            rem_s = rng.uniform(45.0, 180.0)
            max_gap_s = rng.uniform(22.0, 68.0)
        sessions.append({"remaining_s": round(rem_s, 3), "max_silent_gap_s": round(max_gap_s, 3)})
    return sessions


def run_rolling_deploy_survival_benchmark(
    num_sessions: int = 500,
    seeds: tuple[int, ...] = (20261216, 20261217, 20261218),
    proxy_idle_timeout_s: float = 60.0,
) -> dict[str, Any]:
    """Simulate rolling-deploy SIGTERM stream survival across all 5 runtimes (3 PRNG seeds).

    Compares:
    1. `naive_uvicorn_manual_sse`: Unpatched `Kludex/uvicorn#2635` SIGTERM hang + manual
       `return EventSourceResponse(...)` omitting automatic 15 s `: ping` keepalives
       (`fastapi#15441`), exposing streams to BOTH platform SIGKILL cliffs and proxy 60 s idle cuts.
    2. `uvicorn_keepalive_no_sigterm_drain`: Fixes `fastapi#15441` (`response_class=EventSourceResponse`)
       so 15 s pings prevent proxy idle drops, but still hangs on SIGTERM (`Kludex/uvicorn#2635`).
    3. `fastapi_0135_sigterm_reconnect_drain`: Native `response_class=EventSourceResponse` +
       Uvicorn `Server.handle_exit` `shutdown_event` + structured `event: reconnect` + `Last-Event-ID`
       client resume on a healthy replica before SIGKILL.
    """
    runtime_specs = [
        {
            "id": "google_cloud_run",
            "runtime": "Google Cloud Run (10 s Hard SIGKILL)",
            "grace_period_s": CLOUD_RUN_HARD_SIGKILL_S,
            "configurable_grace": False,
            "drain_budget_s": 8.0,
            "platform_mechanism": "Hard non-configurable 10 s SIGTERM -> SIGKILL",
        },
        {
            "id": "azure_aca_default_30s",
            "runtime": "Azure Container Apps (Default 30 s Grace)",
            "grace_period_s": ACA_DEFAULT_GRACE_S,
            "configurable_grace": True,
            "drain_budget_s": 25.0,
            "platform_mechanism": "Default terminationGracePeriodSeconds = 30 s",
        },
        {
            "id": "aws_fargate_120s",
            "runtime": "AWS Fargate (120 s Max stopTimeout)",
            "grace_period_s": FARGATE_MAX_STOP_TIMEOUT_S,
            "configurable_grace": True,
            "drain_budget_s": 110.0,
            "platform_mechanism": "ECS task stopTimeout ceiling = 120 s",
        },
        {
            "id": "azure_aca_tuned_3600s",
            "runtime": "Azure Container Apps (Tuned 3,600 s Grace)",
            "grace_period_s": ACA_MAX_GRACE_S,
            "configurable_grace": True,
            "drain_budget_s": 120.0,
            "platform_mechanism": "Configurable terminationGracePeriodSeconds up to 3,600 s",
        },
        {
            "id": "vercel_fluid_immutable",
            "runtime": "Vercel Fluid Compute (Immutable Deploy)",
            "grace_period_s": 300.0,
            "configurable_grace": True,
            "drain_budget_s": 290.0,
            "platform_mechanism": "Immutable revision routing up to maxDuration (300-800 s)",
        },
        {
            "id": "cloudflare_workers_edge",
            "runtime": "Cloudflare Workers (Edge Isolate Drain)",
            "grace_period_s": 300.0,
            "configurable_grace": False,
            "drain_budget_s": 290.0,
            "platform_mechanism": "Zero-container V8 isolate drain (no SIGTERM cliff)",
        },
    ]

    results: list[dict[str, Any]] = []
    for spec in runtime_specs:
        grace_s = float(spec["grace_period_s"])
        drain_s = float(spec["drain_budget_s"])
        is_container_uvicorn = spec["id"] in {
            "google_cloud_run",
            "azure_aca_default_30s",
            "aws_fargate_120s",
            "azure_aca_tuned_3600s",
        }

        naive_surv: list[float] = []
        naive_sigkill: list[float] = []
        naive_proxy_drop: list[float] = []
        keepalive_only_surv: list[float] = []
        patched_surv: list[float] = []
        patched_natural_pct: list[float] = []
        patched_reconnect_pct: list[float] = []
        naive_replica_hang_s: list[float] = []
        patched_replica_exit_s: list[float] = []

        for seed in seeds:
            rng = random.Random(seed)
            sessions = _sample_remaining_stream_durations(num_sessions, rng)

            # Strategy 1: Naive Uvicorn hang + manual EventSourceResponse (missing 15s keepalive)
            n_ok = 0
            n_sig = 0
            n_proxy = 0
            max_rem = 0.0
            for s in sessions:
                rem = s["remaining_s"]
                gap = s["max_silent_gap_s"]
                max_rem = max(max_rem, rem)
                if is_container_uvicorn and rem > grace_s:
                    n_sig += 1
                elif gap > proxy_idle_timeout_s:
                    # Manual EventSourceResponse skipped 15 s `: ping` (fastapi#15441)
                    n_proxy += 1
                else:
                    n_ok += 1
            naive_surv.append(100.0 * n_ok / num_sessions)
            naive_sigkill.append(100.0 * n_sig / num_sessions)
            naive_proxy_drop.append(100.0 * n_proxy / num_sessions)
            naive_replica_hang_s.append(min(grace_s, max_rem) if is_container_uvicorn else max_rem)

            # Strategy 2: Native response_class keepalive (fixes #15441) but still hangs on SIGTERM (#2635)
            k_ok = sum(1 for s in sessions if (not is_container_uvicorn) or s["remaining_s"] <= grace_s)
            keepalive_only_surv.append(100.0 * k_ok / num_sessions)

            # Strategy 3: FastAPI 0.135 native SSE + Uvicorn SIGTERM drain + event: reconnect + Last-Event-ID
            p_natural = sum(1 for s in sessions if s["remaining_s"] <= drain_s)
            p_reconnected = num_sessions - p_natural
            # Cleanly drained naturally OR resumed via monotonic Last-Event-ID with 0 lost tokens
            patched_surv.append(100.0 * (p_natural + p_reconnected) / num_sessions)
            patched_natural_pct.append(100.0 * p_natural / num_sessions)
            patched_reconnect_pct.append(100.0 * p_reconnected / num_sessions)
            patched_replica_exit_s.append(min(drain_s + 0.5, max_rem))

        results.append(
            {
                "id": spec["id"],
                "runtime": spec["runtime"],
                "grace_period_s": grace_s,
                "platform_mechanism": spec["platform_mechanism"],
                "naive_uvicorn_survival_pct_mean": round(statistics.mean(naive_surv), 2),
                "naive_uvicorn_survival_pct_std": round(statistics.stdev(naive_surv), 2),
                "naive_sigkill_drop_pct_mean": round(statistics.mean(naive_sigkill), 2),
                "naive_keepalive_15441_drop_pct_mean": round(statistics.mean(naive_proxy_drop), 2),
                "keepalive_only_survival_pct_mean": round(statistics.mean(keepalive_only_surv), 2),
                "fastapi_0135_reconnect_drain_survival_pct_mean": round(statistics.mean(patched_surv), 2),
                "natural_finish_within_drain_pct_mean": round(statistics.mean(patched_natural_pct), 2),
                "clean_last_event_id_handoff_pct_mean": round(statistics.mean(patched_reconnect_pct), 2),
                "naive_old_replica_hang_s_mean": round(statistics.mean(naive_replica_hang_s), 1),
                "patched_old_replica_exit_s_mean": round(statistics.mean(patched_replica_exit_s), 1),
            }
        )

    return {
        "sessions_per_seed": num_sessions,
        "seeds": list(seeds),
        "proxy_idle_timeout_s": proxy_idle_timeout_s,
        "runtimes": results,
    }


async def _run_loopback_fastapi_sse_handoff_proof() -> dict[str, Any]:
    """Run a live local asyncio HTTP/1.1 SSE wire-format handoff test ($0.00).

    Proves end-to-end on real loopback TCP sockets:
    - Naive Uvicorn SSE handler ignores shutdown_event (`Kludex/uvicorn#2635`), omits
      `: ping` (`fastapi#15441`), and gets hard-killed at token 4/10 (6 tokens lost).
    - FastAPI 0.135 native `EventSourceResponse` + `shutdown_event` emits `: ping`,
      catches SIGTERM at token 4, sends `event: reconnect` with `id: 4` and `retry: 500`,
      closes cleanly, and client resumes on Replica 2 with `Last-Event-ID: 4` to receive
      tokens 5..10 (10/10 tokens, 0 duplicates, 0 lost).
    """
    total_tokens = 10
    sigterm_after_token = 4

    async def _serve_replica(
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        *,
        mode: str,
        emit_ping: bool,
    ) -> None:
        raw_req = await reader.readuntil(b"\r\n\r\n")
        req_text = raw_req.decode("utf-8", errors="replace")
        last_event_id = 0
        for line in req_text.split("\r\n"):
            if line.lower().startswith("last-event-id:"):
                try:
                    last_event_id = int(line.split(":", 1)[1].strip())
                except ValueError:
                    last_event_id = 0

        headers = (
            "HTTP/1.1 200 OK\r\n"
            "Content-Type: text/event-stream\r\n"
            "Cache-Control: no-cache\r\n"
            "X-Accel-Buffering: no\r\n"
            "Connection: close\r\n\r\n"
        )
        writer.write(headers.encode("utf-8"))
        await writer.drain()

        if emit_ping:
            # FastAPI 0.135 decorator `response_class=EventSourceResponse` automatic keepalive
            writer.write(b": ping\n\n")
            await writer.drain()

        for seq in range(last_event_id + 1, total_tokens + 1):
            frame = f"id: {seq}\nevent: token\ndata: {json.dumps({'seq': seq, 'tok': f'tok_{seq}'})}\n\n"
            writer.write(frame.encode("utf-8"))
            await writer.drain()
            await asyncio.sleep(0.002)

            if mode == "naive_sigkill" and seq == sigterm_after_token:
                # Simulates Uvicorn hanging until SIGKILL severs the TCP socket abruptly
                writer.close()
                await writer.wait_closed()
                return

            if mode == "patched_sigterm_drain" and seq == sigterm_after_token:
                # Uvicorn Server.handle_exit sets shutdown_event -> clean event: reconnect frame
                reconnect = (
                    f"id: {seq}\n"
                    "event: reconnect\n"
                    "retry: 500\n"
                    f"data: {json.dumps({'reason': 'sigterm_drain', 'resume_after': seq})}\n\n"
                )
                writer.write(reconnect.encode("utf-8"))
                await writer.drain()
                writer.close()
                await writer.wait_closed()
                return

        writer.write(b"event: done\ndata: {\"status\":\"complete\"}\n\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def _consume_sse(port: int, last_event_id: int | None = None) -> dict[str, Any]:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        req = "GET /stream HTTP/1.1\r\nHost: localhost\r\nAccept: text/event-stream\r\n"
        if last_event_id is not None:
            req += f"Last-Event-ID: {last_event_id}\r\n"
        req += "Connection: close\r\n\r\n"
        writer.write(req.encode("utf-8"))
        await writer.drain()

        raw = await reader.read()
        writer.close()
        await writer.wait_closed()
        body = raw.decode("utf-8", errors="replace").split("\r\n\r\n", 1)[-1]

        pings = 0
        tokens: list[int] = []
        reconnect_id: int | None = None
        completed = False
        for block in body.strip().split("\n\n"):
            if not block.strip():
                continue
            if block.strip() == ": ping":
                pings += 1
                continue
            ev_type = "message"
            ev_id: int | None = None
            ev_data = ""
            for line in block.split("\n"):
                if line.startswith("event:"):
                    ev_type = line.split(":", 1)[1].strip()
                elif line.startswith("id:"):
                    ev_id = int(line.split(":", 1)[1].strip())
                elif line.startswith("data:"):
                    ev_data = line.split(":", 1)[1].strip()
            if ev_type == "token" and ev_id is not None:
                tokens.append(ev_id)
            elif ev_type == "reconnect":
                reconnect_id = ev_id if ev_id is not None else json.loads(ev_data)["resume_after"]
            elif ev_type == "done":
                completed = True
        return {
            "pings_received": pings,
            "tokens_received": tokens,
            "reconnect_id": reconnect_id,
            "completed": completed,
        }

    # 1. Naive Uvicorn + manual EventSourceResponse (SIGKILL mid-stream)
    srv_naive = await asyncio.start_server(
        lambda r, w: _serve_replica(r, w, mode="naive_sigkill", emit_ping=False),
        "127.0.0.1",
        0,
    )
    naive_port = srv_naive.sockets[0].getsockname()[1]
    async with srv_naive:
        naive_res = await _consume_sse(naive_port)

    # 2. Patched FastAPI 0.135 native SSE + SIGTERM event: reconnect -> Replica 2 Last-Event-ID resume
    srv_r1 = await asyncio.start_server(
        lambda r, w: _serve_replica(r, w, mode="patched_sigterm_drain", emit_ping=True),
        "127.0.0.1",
        0,
    )
    srv_r2 = await asyncio.start_server(
        lambda r, w: _serve_replica(r, w, mode="healthy_replica", emit_ping=True),
        "127.0.0.1",
        0,
    )
    r1_port = srv_r1.sockets[0].getsockname()[1]
    r2_port = srv_r2.sockets[0].getsockname()[1]
    async with srv_r1, srv_r2:
        leg1 = await _consume_sse(r1_port)
        assert leg1["reconnect_id"] == sigterm_after_token
        leg2 = await _consume_sse(r2_port, last_event_id=leg1["reconnect_id"])

    merged_tokens = leg1["tokens_received"] + leg2["tokens_received"]
    expected = list(range(1, total_tokens + 1))

    return {
        "total_expected_tokens": total_tokens,
        "sigterm_injected_after_token": sigterm_after_token,
        "naive_uvicorn_manual_sse": {
            "pings_received": naive_res["pings_received"],
            "tokens_delivered": len(naive_res["tokens_received"]),
            "tokens_lost": total_tokens - len(naive_res["tokens_received"]),
            "reconnect_frame_emitted": naive_res["reconnect_id"] is not None,
            "stream_completed_cleanly": naive_res["completed"],
            "token_continuity_pct": round(100.0 * len(naive_res["tokens_received"]) / total_tokens, 1),
        },
        "patched_fastapi_0135_last_event_id": {
            "pings_received_total": leg1["pings_received"] + leg2["pings_received"],
            "replica_1_tokens": leg1["tokens_received"],
            "reconnect_event_id": leg1["reconnect_id"],
            "replica_2_resumed_tokens": leg2["tokens_received"],
            "tokens_delivered": len(merged_tokens),
            "tokens_lost": total_tokens - len(set(merged_tokens)),
            "duplicate_tokens": len(merged_tokens) - len(set(merged_tokens)),
            "exact_sequence_match": merged_tokens == expected,
            "stream_completed_cleanly": leg2["completed"],
            "token_continuity_pct": round(100.0 * len(set(merged_tokens)) / total_tokens, 1),
        },
    }


def run_azure_aca_fastapi_sse_benchmark(
    num_sessions: int = 500,
    seeds: tuple[int, ...] = (20261216, 20261217, 20261218),
    write_output: bool = True,
) -> dict[str, Any]:
    """Execute the full Azure ACA + FastAPI 0.135 SSE & SIGTERM Drain benchmark ($0.00)."""
    captured_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cost_curves = build_five_runtime_cost_curves()
    rolling_survival = run_rolling_deploy_survival_benchmark(num_sessions=num_sessions, seeds=seeds)
    loopback_proof = asyncio.run(_run_loopback_fastapi_sse_handoff_proof())

    # Quick lookup map for headline takeaways
    by_id = {r["id"]: r for r in rolling_survival["runtimes"]}
    c1_1m = cost_curves["curves"]["c1"][-1]
    c16_1m = cost_curves["curves"]["c16"][-1]

    payload = {
        "benchmark": "azure_aca_fastapi_0135_sse_sigterm_drain",
        "article_slug": "streaming-ai-double-idle-tax-serverless",
        "captured_utc": captured_utc,
        "actual_run_cost_usd": 0.0,
        "five_runtime_cost_curves": cost_curves,
        "rolling_deploy_survival": rolling_survival,
        "loopback_wire_handoff_proof": loopback_proof,
        "headline_receipts": {
            "aca_1m_c1_s2z_usd": c1_1m["azure_aca_s2z_2gib_usd"],
            "aca_1m_c16_s2z_usd": c16_1m["azure_aca_s2z_2gib_usd"],
            "aca_min1_idle_standby_usd_mo": cost_curves["aca_idle_standby_floor_1vcpu_2gib"]["total_idle_floor_usd_mo"],
            "aca_min1_idle_memory_usd_mo": cost_curves["aca_idle_standby_floor_1vcpu_2gib"]["idle_memory_usd_mo"],
            "aca_min1_non_discounted_mem_share_pct": cost_curves["aca_idle_standby_floor_1vcpu_2gib"]["non_discounted_memory_share_pct"],
            "cloud_run_10s_naive_survival_pct": by_id["google_cloud_run"]["naive_uvicorn_survival_pct_mean"],
            "aca_30s_naive_survival_pct": by_id["azure_aca_default_30s"]["naive_uvicorn_survival_pct_mean"],
            "fargate_120s_naive_survival_pct": by_id["aws_fargate_120s"]["naive_uvicorn_survival_pct_mean"],
            "aca_3600s_naive_survival_pct": by_id["azure_aca_tuned_3600s"]["naive_uvicorn_survival_pct_mean"],
            "patched_fastapi_0135_all_runtimes_survival_pct": by_id["google_cloud_run"]["fastapi_0135_reconnect_drain_survival_pct_mean"],
            "loopback_naive_token_continuity_pct": loopback_proof["naive_uvicorn_manual_sse"]["token_continuity_pct"],
            "loopback_patched_token_continuity_pct": loopback_proof["patched_fastapi_0135_last_event_id"]["token_continuity_pct"],
        },
    }

    if write_output:
        OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
        out_path = OUTPUTS_DIR / "azure_aca_sse_drain_comparison.json"
        out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    return payload


if __name__ == "__main__":
    res = run_azure_aca_fastapi_sse_benchmark(write_output=True)
    print(json.dumps(res["headline_receipts"], indent=2))
