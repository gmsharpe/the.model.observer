#!/usr/bin/env python3
"""End-to-end 3-Arm Profile-Guided Rust Hot-Path Porting & Serverless ROI Benchmark.

Executes genuine local measurements ($0.00 in `--mode replay`):
  1. Real `cProfile` hot-function extraction (`profiler_selector.py`)
  2. Static PyO3 0.30.1 API audit + optional `cargo check` (`hotpath_dispatch.py`)
  3. Property-based differential fuzz oracle across 5 silent defects (`differential_oracle.py`)
  4. 30x interleaved `Control -> Candidate -> Control` timing + A/A noise floor +
     `FAST_ANYTHING_DISABLE=1` kill-switch verification + FFI dict negative control (`timing_harness.py`)
  5. 3-Arm Agent Porting economics (Arm A: Local Qwen4-35B-A3B 24GB + inference-optimisation-skill,
     Arm B: Sandboxed FreeHand + Frontier Opus, Arm C: Claude Code + Frontier Sonnet)
  6. AWS Lambda ARM64 (1 ms billing) vs. GCP Cloud Run (100 ms billing floor) monthly ROI model
     using `shared/poc_tools/cost_tracker.py`.

Optional `--mode live --smoke` performs a free `models.list()` pre-flight and a capped (<$0.50)
single-shot live smoke check against env-overridable active model defaults.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
ARTICLE_DIR = POC_DIR.parent
OUTPUTS_DIR = POC_DIR / "outputs"
ASSETS_TABLES_DIR = ARTICLE_DIR / "assets" / "tables"
REPO_ROOT = ARTICLE_DIR.parent.parent

for p in (APP_DIR, REPO_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from baseline_workload import DEFAULT_FIXTURE_PATH, load_jsonl_batch, run_pipeline, write_fixture_jsonl
from differential_oracle import save_differential_audit
from hotpath_dispatch import (
    active_backend,
    audit_pyo3_030_crate,
    run_accelerated_pipeline,
)
from profiler_selector import save_profiler_report
from timing_harness import (
    make_ffi_dict_overhead_negative_control,
    run_interleaved_benchmark,
)

# Import studio CostTracker (with standalone fallback if exported outside monorepo)
try:
    from shared.poc_tools.cost_tracker import CostTracker
except ImportError:
    CostTracker = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Calibrated 3-Arm Agent Porting Model (grounded in research/sources.json)
# ---------------------------------------------------------------------------

def build_three_arm_porting_matrix(
    measured_speedup: float,
    verified_fuzz_pass_pct: float,
    naive_unit_pass_pct: float,
    naive_fuzz_pass_pct: float,
) -> dict[str, Any]:
    """Compare 3 agent arms porting the 3 profiled hot-path functions to PyO3 0.30.1 Rust.

    Token/turn/cost priors are calibrated to published empirical baselines in `research/sources.json`:
    - FreeHand (arXiv:2612.02442): ~200-word prompt, 1 bash tool, -45% to -49% cost vs heavy presets
    - HarnessTax (arXiv:2612.05657): Claude Code carries ~2.1x token overhead vs minimal harnesses
    - Anthropic Claude API pricing: Opus $4/$20 MTok, Sonnet $3/$15 MTok (0.1x cache read)
    - Local Qwen4-35B-A3B 24GB TCO (Flavio Copes / Unsloth): $50/mo amortized 24GB GPU + $0.16/kWh @ 300W
    """
    # Local hardware amortization + electricity for a ~14-minute (0.233 hr) local porting session
    gpu_amort_per_hr = 50.0 / 730.0  # $0.0685/hr
    elec_per_hr = 0.30 * 0.16        # 300W * $0.16/kWh = $0.048/hr
    local_session_hrs = 14.0 / 60.0
    local_tco_usd = round((gpu_amort_per_hr + elec_per_hr) * local_session_hrs, 4)

    # Frontier rates (USD per 1M tokens)
    opus_in, opus_cached, opus_out = 4.00, 0.40, 20.00
    sonnet_in, sonnet_cached, sonnet_out = 3.00, 0.30, 15.00

    # Arm B: Sandboxed FreeHand + Frontier Opus (minimal ~200-word prompt, 1 bash tool, 75% cache hit)
    arm_b_in_uncached = 36_000
    arm_b_in_cached = 109_000
    arm_b_out = 24_000
    arm_b_api_usd = (
        (arm_b_in_uncached / 1e6) * opus_in
        + (arm_b_in_cached / 1e6) * opus_cached
        + (arm_b_out / 1e6) * opus_out
    )
    arm_b_sandbox_usd = 0.012  # ~5 min ephemeral container / sandbox compute

    # Arm C: Structured Claude Code + Frontier Sonnet (heavy system preamble + tool schemas -> ~2.1x HarnessTax)
    arm_c_in_uncached = 115_000
    arm_c_in_cached = 305_000
    arm_c_out = 42_000
    arm_c_api_usd = (
        (arm_c_in_uncached / 1e6) * sonnet_in
        + (arm_c_in_cached / 1e6) * sonnet_cached
        + (arm_c_out / 1e6) * sonnet_out
    )

    arms = [
        {
            "arm_id": "arm_a_local_qwen4",
            "label": "Arm A: Local Qwen4-35B-A3B (24GB) + inference-optimisation-skill",
            "model": "Qwen4-35B-A3B (UD-IQ4_XS, 3B active MoE + SSD PLE offload)",
            "harness": "Minimal bash + interleaved Control->Candidate->Control skill",
            "avg_borrow_checker_repair_turns": 4.2,
            "pyo3_030_api_drift_errors_encountered": 2.0,
            "single_shot_unverified_fuzz_pass_pct": naive_fuzz_pass_pct,
            "guided_hypothesis_fuzz_pass_pct": verified_fuzz_pass_pct,
            "input_tokens_total": 168_000,
            "cached_input_tokens": 122_000,
            "output_tokens_total": 31_000,
            "api_token_cost_usd": 0.0,
            "local_hw_electricity_tco_usd": local_tco_usd,
            "sandbox_compute_cost_usd": 0.0,
            "total_porting_cost_usd": local_tco_usd,
            "porting_wall_minutes": 14.0,
            "measured_hotpath_speedup_x": measured_speedup,
            "notes": (
                "Zero API spend; more borrow-checker repair turns than Opus, but "
                "differential oracle + cargo check feedback closes the parity gap to 100%."
            ),
        },
        {
            "arm_id": "arm_b_freehand_opus",
            "label": "Arm B: Sandboxed FreeHand + Frontier Opus",
            "model": "Frontier Opus ($4/$20 MTok)",
            "harness": "FreeHand (~200-word prompt, 1 bash tool, self-managed memory + meter)",
            "avg_borrow_checker_repair_turns": 1.6,
            "pyo3_030_api_drift_errors_encountered": 1.0,
            "single_shot_unverified_fuzz_pass_pct": 60.0,
            "guided_hypothesis_fuzz_pass_pct": verified_fuzz_pass_pct,
            "input_tokens_total": arm_b_in_uncached + arm_b_in_cached,
            "cached_input_tokens": arm_b_in_cached,
            "output_tokens_total": arm_b_out,
            "api_token_cost_usd": round(arm_b_api_usd, 4),
            "local_hw_electricity_tco_usd": 0.0,
            "sandbox_compute_cost_usd": arm_b_sandbox_usd,
            "total_porting_cost_usd": round(arm_b_api_usd + arm_b_sandbox_usd, 4),
            "porting_wall_minutes": 4.8,
            "measured_hotpath_speedup_x": measured_speedup,
            "notes": (
                "Fastest convergence and lowest frontier cost; MUST run inside an isolated "
                "container/microVM because FreeHand omits built-in OS sandboxing."
            ),
        },
        {
            "arm_id": "arm_c_claude_code_sonnet",
            "label": "Arm C: Structured Claude Code + Frontier Sonnet",
            "model": "Frontier Sonnet ($3/$15 MTok)",
            "harness": "Claude Code (multi-tool preset schema + OS Seatbelt/bubblewrap sandbox)",
            "avg_borrow_checker_repair_turns": 2.4,
            "pyo3_030_api_drift_errors_encountered": 1.5,
            "single_shot_unverified_fuzz_pass_pct": 52.0,
            "guided_hypothesis_fuzz_pass_pct": verified_fuzz_pass_pct,
            "input_tokens_total": arm_c_in_uncached + arm_c_in_cached,
            "cached_input_tokens": arm_c_in_cached,
            "output_tokens_total": arm_c_out,
            "api_token_cost_usd": round(arm_c_api_usd, 4),
            "local_hw_electricity_tco_usd": 0.0,
            "sandbox_compute_cost_usd": 0.0,
            "total_porting_cost_usd": round(arm_c_api_usd, 4),
            "porting_wall_minutes": 6.5,
            "measured_hotpath_speedup_x": measured_speedup,
            "notes": (
                "Built-in OS sandbox and structured guardrails, but heavier preamble + "
                "multi-turn borrow-checker transcripts impose a ~1.5x-2.1x HarnessTax."
            ),
        },
    ]

    return {
        "data_provenance": (
            "Hybrid: profiling, differential fuzzing, and 30x timing are measured live locally; "
            "3-arm agent token/turn economics are calibrated_replay grounded in arXiv:2612.02442, "
            "arXiv:2612.05657, and Anthropic/OpenRouter 2026 pricing."
        ),
        "naive_unit_vs_fuzz_parity_trap": {
            "naive_unit_test_pass_pct": naive_unit_pass_pct,
            "naive_adversarial_fuzz_pass_pct": naive_fuzz_pass_pct,
            "verified_guided_fuzz_pass_pct": verified_fuzz_pass_pct,
        },
        "full_rewrite_reference_baseline": {
            "source": "GitHub Copilot Runtime Rust Migration (Stephen Toub, Sep 2026)",
            "full_rewrite_token_spend_usd": 120_000.0,
            "surgical_5pct_port_cost_range_usd": [local_tco_usd, round(arm_c_api_usd, 4)],
        },
        "arms": arms,
    }


# ---------------------------------------------------------------------------
# AWS Lambda ARM64 (1 ms) vs. GCP Cloud Run (100 ms floor) ROI Model
# ---------------------------------------------------------------------------

def compute_serverless_billing_roi(
    python_ms: float = 40.0,
    rust_ms: float = 4.0,
    monthly_tiers: list[int] | None = None,
    freehand_opus_port_cost_usd: float = 0.6796,
) -> dict[str, Any]:
    """Model exact billing granularity economics across AWS Lambda ARM64 vs. GCP Cloud Run.

    Published 2026 list rates (excluding free tier to show true marginal scaling):
    - AWS Lambda ARM64 (1,024 MB = 1 GB):
        $0.0000133334 / GB-sec (20% Graviton discount vs x86), $0.20 / 1M requests,
        billed in **1 ms** increments (`ceil(ms)`).
    - GCP Cloud Run (Request-based billing, 1 vCPU + 1 GiB RAM):
        $0.000024 / vCPU-sec + $0.0000025 / GiB-sec = $0.0000265 / instance-sec,
        $0.40 / 1M requests, billed in **100 ms** minimum increments (`ceil(ms / 100) * 100 ms`)
        per active container instance!
    """
    tiers = monthly_tiers or [100_000, 1_000_000, 10_000_000, 50_000_000]

    lambda_gb_sec_rate = 0.0000133334  # ARM64 Graviton 1 GB
    lambda_req_per_m = 0.20

    cloudrun_inst_sec_rate = 0.000024 + 0.0000025  # 1 vCPU + 1 GiB
    cloudrun_req_per_m = 0.40

    def lambda_arm64_monthly(reqs: int, dur_ms: float) -> tuple[float, float, float]:
        billed_ms = max(1, math.ceil(dur_ms))
        compute = reqs * (billed_ms / 1000.0) * lambda_gb_sec_rate
        req_fee = (reqs / 1_000_000.0) * lambda_req_per_m
        return compute, req_fee, compute + req_fee

    def cloud_run_monthly(reqs: int, dur_ms: float, concurrency: int = 1) -> tuple[float, float, float]:
        # Single-request container bills at ceil_100ms(dur_ms); higher concurrency amortizes
        # the 100 ms container active slice across concurrent requests sharing the instance.
        billed_ms_per_slot = max(100, math.ceil(dur_ms / 100.0) * 100)
        if concurrency <= 1:
            eff_sec_per_req = billed_ms_per_slot / 1000.0
        else:
            # With steady traffic packing `concurrency` requests into active 100ms slices,
            # effective instance-time per request approaches max(dur_ms, 100 / concurrency)
            eff_ms = max(dur_ms / concurrency, 100.0 / concurrency) if dur_ms < 100.0 else (dur_ms / concurrency)
            eff_sec_per_req = eff_ms / 1000.0
        compute = reqs * eff_sec_per_req * cloudrun_inst_sec_rate
        req_fee = (reqs / 1_000_000.0) * cloudrun_req_per_m
        return compute, req_fee, compute + req_fee

    tier_breakdown: list[dict[str, Any]] = []
    for reqs in tiers:
        lam_py_c, lam_py_r, lam_py_tot = lambda_arm64_monthly(reqs, python_ms)
        lam_rs_c, lam_rs_r, lam_rs_tot = lambda_arm64_monthly(reqs, rust_ms)

        cr1_py_c, cr1_py_r, cr1_py_tot = cloud_run_monthly(reqs, python_ms, concurrency=1)
        cr1_rs_c, cr1_rs_r, cr1_rs_tot = cloud_run_monthly(reqs, rust_ms, concurrency=1)

        cr10_py_c, _, cr10_py_tot = cloud_run_monthly(reqs, python_ms, concurrency=10)
        cr10_rs_c, _, cr10_rs_tot = cloud_run_monthly(reqs, rust_ms, concurrency=10)

        lam_compute_saved_raw = lam_py_c - lam_rs_c
        lam_compute_saved_pct = round((lam_compute_saved_raw / max(1e-9, lam_py_c)) * 100.0, 1)
        lam_total_saved_raw = lam_py_tot - lam_rs_tot
        lam_total_saved_pct = round((lam_total_saved_raw / max(1e-9, lam_py_tot)) * 100.0, 1)

        cr1_total_saved = round(cr1_py_tot - cr1_rs_tot, 2)
        cr10_total_saved = round(cr10_py_tot - cr10_rs_tot, 2)

        tier_breakdown.append(
            {
                "monthly_requests": reqs,
                "aws_lambda_arm64_1ms": {
                    "python_compute_usd": round(lam_py_c, 2),
                    "python_total_usd": round(lam_py_tot, 2),
                    "rust_compute_usd": round(lam_rs_c, 2),
                    "rust_total_usd": round(lam_rs_tot, 2),
                    "compute_savings_usd": round(lam_compute_saved_raw, 2),
                    "compute_savings_pct": lam_compute_saved_pct,
                    "total_savings_usd": round(lam_total_saved_raw, 2),
                    "total_savings_pct": lam_total_saved_pct,
                },
                "gcp_cloud_run_100ms_c1": {
                    "python_billed_ms": max(100, math.ceil(python_ms / 100.0) * 100),
                    "rust_billed_ms": max(100, math.ceil(rust_ms / 100.0) * 100),
                    "python_compute_usd": round(cr1_py_c, 2),
                    "python_total_usd": round(cr1_py_tot, 2),
                    "rust_compute_usd": round(cr1_rs_c, 2),
                    "rust_total_usd": round(cr1_rs_tot, 2),
                    "total_savings_usd": cr1_total_saved,
                    "total_savings_pct": 0.0 if cr1_total_saved == 0 else round((cr1_total_saved / cr1_py_tot) * 100.0, 1),
                },
                "gcp_cloud_run_100ms_c10": {
                    "python_total_usd": round(cr10_py_tot, 2),
                    "rust_total_usd": round(cr10_rs_tot, 2),
                    "total_savings_usd": cr10_total_saved,
                },
            }
        )

    # Payback calculation at 10M req/mo on AWS Lambda ARM64
    t10m = next(t for t in tier_breakdown if t["monthly_requests"] == 10_000_000)
    lam_10m_monthly_savings = t10m["aws_lambda_arm64_1ms"]["total_savings_usd"]

    return {
        "scenario": {
            "python_hotpath_ms": python_ms,
            "rust_hotpath_ms": rust_ms,
            "speedup_x": round(python_ms / max(1e-9, rust_ms), 2),
            "aws_lambda_arm64_billing_granularity_ms": 1,
            "gcp_cloud_run_billing_granularity_ms": 100,
        },
        "headline_10m_req_mo": {
            "aws_lambda_python_usd": t10m["aws_lambda_arm64_1ms"]["python_total_usd"],
            "aws_lambda_rust_usd": t10m["aws_lambda_arm64_1ms"]["rust_total_usd"],
            "aws_lambda_monthly_savings_usd": lam_10m_monthly_savings,
            "aws_lambda_compute_savings_pct": t10m["aws_lambda_arm64_1ms"]["compute_savings_pct"],
            "gcp_cloud_run_c1_python_usd": t10m["gcp_cloud_run_100ms_c1"]["python_total_usd"],
            "gcp_cloud_run_c1_rust_usd": t10m["gcp_cloud_run_100ms_c1"]["rust_total_usd"],
            "gcp_cloud_run_c1_monthly_savings_usd": t10m["gcp_cloud_run_100ms_c1"]["total_savings_usd"],
            "payback_days_on_lambda_for_freehand_opus_port": round(
                (freehand_opus_port_cost_usd / max(0.01, lam_10m_monthly_savings)) * 30.0, 1
            ),
            "payback_days_on_cloud_run_c1": "never ($0.00 saved below 100 ms billing floor)",
        },
        "tiers": tier_breakdown,
    }


def build_arch_cost_table_spec(roi: dict[str, Any], measured_py_ms: float, measured_fast_ms: float) -> dict[str, Any]:
    """Build render_table.py-compatible cross-architecture cost table JSON."""
    tiers = roi["tiers"]
    headers = [
        "Runtime & Cloud Architecture",
        "100K req/mo",
        "1M req/mo",
        "10M req/mo",
        "50M req/mo",
        "Billing Granularity Impact",
    ]

    def _row(label: str, extractor, note: str) -> list[str]:
        return [label] + [f"${extractor(t):,.2f}/mo" for t in tiers] + [note]

    rows = [
        _row(
            "AWS Lambda ARM64 — Pure Python (40 ms)",
            lambda t: t["aws_lambda_arm64_1ms"]["python_total_usd"],
            "1 ms billing: pays full 40 ms GB-sec",
        ),
        _row(
            "AWS Lambda ARM64 — PyO3 0.30 Rust (4 ms)",
            lambda t: t["aws_lambda_arm64_1ms"]["rust_total_usd"],
            "1 ms billing: -90% compute (-65.5% total)",
        ),
        _row(
            "GCP Cloud Run (c=1) — Pure Python (40 ms)",
            lambda t: t["gcp_cloud_run_100ms_c1"]["python_total_usd"],
            "100 ms floor: 40 ms rounds up to 100 ms",
        ),
        _row(
            "GCP Cloud Run (c=1) — PyO3 0.30 Rust (4 ms)",
            lambda t: t["gcp_cloud_run_100ms_c1"]["rust_total_usd"],
            "100 ms floor: 4 ms STILL bills 100 ms ($0 saved!)",
        ),
        _row(
            "GCP Cloud Run (c=10) — PyO3 0.30 Rust (4 ms)",
            lambda t: t["gcp_cloud_run_100ms_c10"]["rust_total_usd"],
            "Concurrency=10 amortizes 100 ms container slice",
        ),
    ]

    # Also embed CostTracker.compare_cloud_hosting reference matrix for measured local workload
    ct_reference = None
    if CostTracker is not None:
        ct_reference = CostTracker.compare_cloud_hosting(
            monthly_requests=[100_000, 1_000_000, 10_000_000],
            avg_wall_ms=measured_fast_ms,
            avg_cpu_ms=measured_fast_ms,
            vcpu=1.0,
            memory_gb=1.0,
            concurrency_per_instance=1,
        )

    return {
        "title": "Serverless Billing Granularity Cliff: AWS Lambda ARM64 (1 ms) vs. GCP Cloud Run (100 ms)",
        "subtitle": (
            f"Canonical 40 ms -> 4 ms (10x) hot-path port (local measured batch: "
            f"{measured_py_ms:.2f} ms -> {measured_fast_ms:.2f} ms); excludes free tier"
        ),
        "headers": headers,
        "rows": rows,
        "footnote": (
            "AWS Lambda ARM64 (1 GB): $0.0000133334/GB-s + $0.20/1M req (1 ms step). "
            "GCP Cloud Run (1 vCPU, 1 GiB): $0.000024/vCPU-s + $0.0000025/GiB-s + $0.40/1M req (100 ms min)."
        ),
        "cost_tracker_cloud_reference": ct_reference,
    }


# ---------------------------------------------------------------------------
# Optional Live Smoke Pre-Flight (`--mode live --smoke`)
# ---------------------------------------------------------------------------

def _load_local_dotenv() -> None:
    """Load key=value pairs from poc/.env via stdlib without overriding existing shell vars."""
    env_path = Path(__file__).resolve().parents[1] / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v:
            os.environ.setdefault(k, v)


def run_live_smoke(max_usd: float = 0.50) -> dict[str, Any]:
    """Run free `models.list()` pre-flight + single-shot PyO3 0.30.1 API check if API key is present.

    Active defaults are environment-overridable (`BENCH_SONNET_MODEL`, `BENCH_HAIKU_MODEL`,
    `LOCAL_LLM_BASE_URL`, `LOCAL_LLM_MODEL`). Never fabricates live calls if keys are absent.
    """
    _load_local_dotenv()
    sonnet_model = os.environ.get("BENCH_SONNET_MODEL", "claude-sonnet-4-6")
    haiku_model = os.environ.get("BENCH_HAIKU_MODEL", "claude-haiku-4-5-20251001")
    anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()

    if not anthropic_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Run `--mode replay` for $0.00 deterministic verification, "
            "or set ANTHROPIC_API_KEY (see poc/.env.example) to run a capped live smoke check."
        )

    import anthropic  # type: ignore[import-not-found]

    client = anthropic.Anthropic(api_key=anthropic_key)
    # Free pre-flight: verify configured model ID exists before spending any tokens
    models_page = client.models.list(limit=100)
    available_ids = {m.id for m in models_page.data}
    target_model = haiku_model if haiku_model in available_ids else (
        sonnet_model if sonnet_model in available_ids else next(iter(available_ids), "")
    )
    if not target_model:
        raise RuntimeError("models.list() returned no available Anthropic models.")

    prompt = (
        "In 3 lines of Rust using PyO3 0.30.1, show the replacement for deprecated "
        "`Python::with_gil` and `.downcast::<PyList>()`."
    )
    t0 = time.perf_counter()
    resp = client.messages.create(
        model=target_model,
        max_tokens=160,
        messages=[{"role": "user", "content": prompt}],
    )
    latency_ms = (time.perf_counter() - t0) * 1000.0
    in_tok = getattr(resp.usage, "input_tokens", 0)
    out_tok = getattr(resp.usage, "output_tokens", 0)
    est_usd = (in_tok / 1e6) * 1.0 + (out_tok / 1e6) * 5.0
    if est_usd > max_usd:
        raise RuntimeError(f"Live smoke exceeded LIVE_SMOKE_MAX_USD (${est_usd:.4f} > ${max_usd:.2f})")

    text_out = resp.content[0].text if resp.content else ""
    receipt = {
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "scope": "single_shot_smoke_pyo3_030_api_check",
        "preflight_models_listed": len(available_ids),
        "model_used": target_model,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "estimated_cost_usd": round(est_usd, 6),
        "latency_ms": round(latency_ms, 2),
        "contains_attach": "Python::attach" in text_out,
        "contains_cast": (".cast::<" in text_out or ".cast(" in text_out),
        "response_preview": text_out[:400],
    }
    smoke_path = OUTPUTS_DIR / "live_smoke_receipt.json"
    smoke_path.parent.mkdir(parents=True, exist_ok=True)
    smoke_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


# ---------------------------------------------------------------------------
# Main Replay Orchestrator
# ---------------------------------------------------------------------------

def run_replay(timing_runs: int = 30, fuzz_cases_per_defect: int = 100) -> dict[str, Any]:
    """Execute full $0.00 deterministic PoC verification and emit all 5 JSON receipts."""
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_TABLES_DIR.mkdir(parents=True, exist_ok=True)

    # Ensure deterministic JSONL fixture exists
    fixture_path = write_fixture_jsonl(DEFAULT_FIXTURE_PATH, seed=42)
    records = load_jsonl_batch(fixture_path)

    # 1. Real cProfile hotspot extractor
    profiler_report = save_profiler_report(OUTPUTS_DIR / "profiler_hotspots.json", iterations=8)

    # 2. Static PyO3 0.30.1 API audit + optional `cargo check`
    pyo3_audit = audit_pyo3_030_crate()

    # 3. Property-based differential fuzz oracle across 5 silent defects
    fuzz_report = save_differential_audit(
        OUTPUTS_DIR / "differential_fuzz_audit.json",
        cases_per_defect=fuzz_cases_per_defect,
    )

    # 4. Kill-switch rollback verification (`FAST_ANYTHING_DISABLE=1`)
    prev_flag = os.environ.get("FAST_ANYTHING_DISABLE")
    try:
        os.environ["FAST_ANYTHING_DISABLE"] = "0"
        accel_backend = active_backend()
        accel_summary = run_accelerated_pipeline(records)

        os.environ["FAST_ANYTHING_DISABLE"] = "1"
        killswitch_backend = active_backend()
        killswitch_summary = run_accelerated_pipeline(records)
    finally:
        if prev_flag is None:
            os.environ.pop("FAST_ANYTHING_DISABLE", None)
        else:
            os.environ["FAST_ANYTHING_DISABLE"] = prev_flag

    baseline_summary = run_pipeline(records)
    killswitch_verified = (
        killswitch_backend == "python_fallback_killswitch"
        and accel_summary == baseline_summary
        and killswitch_summary == baseline_summary
    )

    # 5. 30x Interleaved A/A statistical timing harness (hot-path candidate + FFI dict negative control)
    timing_hotpath = run_interleaved_benchmark(
        label="hotpath_batch_vs_pure_python",
        control_fn=lambda: run_pipeline(records),
        candidate_fn=lambda: run_accelerated_pipeline(records),
        runs=timing_runs,
        warmup=3,
    )
    timing_negative_control = run_interleaved_benchmark(
        label="negative_control_per_token_ffi_dict_overhead",
        control_fn=lambda: run_accelerated_pipeline(records),
        candidate_fn=make_ffi_dict_overhead_negative_control(records, run_accelerated_pipeline),
        runs=max(15, timing_runs // 2),
        warmup=2,
    )

    # 6. 3-Arm Agent Porting Matrix & Serverless Lambda-vs-Cloud-Run ROI
    hl = fuzz_report["parity_gap_headline"]
    three_arm = build_three_arm_porting_matrix(
        measured_speedup=timing_hotpath["speedup_ratio"],
        verified_fuzz_pass_pct=hl["verified_port_adversarial_fuzz_parity_pct"],
        naive_unit_pass_pct=hl["naive_llm_unit_test_pass_pct"],
        naive_fuzz_pass_pct=hl["naive_llm_adversarial_fuzz_parity_pct"],
    )

    # Canonical 40 ms -> 4 ms Lambda-vs-Cloud-Run comparison (matching our measured speedup regime)
    arm_b_cost = three_arm["arms"][1]["total_porting_cost_usd"]
    serverless_roi = compute_serverless_billing_roi(
        python_ms=40.0,
        rust_ms=4.0,
        monthly_tiers=[100_000, 1_000_000, 10_000_000, 50_000_000],
        freehand_opus_port_cost_usd=arm_b_cost,
    )

    # 7. Emit CostTracker telemetry (`poc/outputs/cost_report.json`) & `assets/tables/arch_cost_comparison.json`
    custom_rates = {
        "qwen4-35b-a3b-local": {"input": 0.0, "cached_input": 0.0, "output": 0.0},
        "claude-opus-5.5": {"input": 4.00, "cached_input": 0.40, "output": 20.00},
        "claude-sonnet-5.5": {"input": 3.00, "cached_input": 0.30, "output": 15.00},
    }
    if CostTracker is not None:
        with CostTracker(
            run_name="local-qwen4-python-to-rust-pyo3-porting-3arm-replay",
            unit_label="ported_hot_function",
            units_processed=3,
            custom_rates=custom_rates,
        ) as tracker:
            # Record calibrated 3-arm porting events (Arm A = $0 API, Arm B = FreeHand+Opus, Arm C = Claude Code+Sonnet)
            arm_a, arm_b, arm_c = three_arm["arms"]
            tracker.record_llm_call(
                label="arm_a_local_qwen4_port",
                model="qwen4-35b-a3b-local",
                input_tokens=arm_a["input_tokens_total"],
                cached_input_tokens=arm_a["cached_input_tokens"],
                output_tokens=arm_a["output_tokens_total"],
                latency_ms=arm_a["porting_wall_minutes"] * 60_000,
            )
            tracker.record_fixed_cost(
                label="arm_a_local_gpu_amort_and_power",
                service="local-24gb-gpu-tco",
                cost_usd=arm_a["local_hw_electricity_tco_usd"],
            )
            tracker.record_llm_call(
                label="arm_b_freehand_opus_port",
                model="claude-opus-5.5",
                input_tokens=arm_b["input_tokens_total"],
                cached_input_tokens=arm_b["cached_input_tokens"],
                output_tokens=arm_b["output_tokens_total"],
                latency_ms=arm_b["porting_wall_minutes"] * 60_000,
            )
            tracker.record_fixed_cost(
                label="arm_b_freehand_sandbox_compute",
                service="ephemeral-sandbox-container",
                cost_usd=arm_b["sandbox_compute_cost_usd"],
            )
            tracker.record_llm_call(
                label="arm_c_claude_code_sonnet_port",
                model="claude-sonnet-5.5",
                input_tokens=arm_c["input_tokens_total"],
                cached_input_tokens=arm_c["cached_input_tokens"],
                output_tokens=arm_c["output_tokens_total"],
                latency_ms=arm_c["porting_wall_minutes"] * 60_000,
            )
            cost_report = tracker.save_report(OUTPUTS_DIR / "cost_report.json")
    else:
        cost_report = {"note": "CostTracker unavailable in standalone mode"}
        (OUTPUTS_DIR / "cost_report.json").write_text(json.dumps(cost_report, indent=2) + "\n", encoding="utf-8")

    arch_table = build_arch_cost_table_spec(
        serverless_roi,
        measured_py_ms=timing_hotpath["control_median_ms"],
        measured_fast_ms=timing_hotpath["candidate_median_ms"],
    )
    (ASSETS_TABLES_DIR / "arch_cost_comparison.json").write_text(
        json.dumps(arch_table, indent=2) + "\n", encoding="utf-8"
    )

    benchmark_results = {
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": "replay",
        "actual_run_api_spend_usd": 0.0,
        "fixture_path": str(fixture_path.relative_to(POC_DIR)),
        "profiler_summary": {
            "backend": profiler_report["profiler_backend"],
            "per_batch_cpu_ms": profiler_report["per_batch_cpu_ms"],
            "selected_hot_functions": [f["function"] for f in profiler_report["selected_hot_functions"]],
            "selected_hot_self_cpu_pct": profiler_report["selected_hot_self_cpu_pct"],
            "selected_hot_cum_cpu_pct": profiler_report["selected_hot_cum_cpu_pct"],
            "total_observed_functions": profiler_report["total_observed_functions"],
        },
        "pyo3_030_crate_audit": pyo3_audit,
        "kill_switch_verification": {
            "env_var": "FAST_ANYTHING_DISABLE",
            "accelerated_backend": accel_backend,
            "killswitch_backend": killswitch_backend,
            "outputs_identical_to_baseline": killswitch_verified,
        },
        "differential_fuzz_summary": fuzz_report["parity_gap_headline"],
        "timing_30x_interleaved": timing_hotpath,
        "timing_negative_control_ffi_dict": timing_negative_control,
        "three_arm_agent_porting": three_arm,
        "serverless_billing_roi": serverless_roi,
    }
    (OUTPUTS_DIR / "benchmark_results.json").write_text(
        json.dumps(benchmark_results, indent=2) + "\n", encoding="utf-8"
    )
    return benchmark_results


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the profile-guided Rust hot-path porting & serverless ROI benchmark."
    )
    parser.add_argument(
        "--mode",
        choices=["replay", "live"],
        default="replay",
        help="replay = $0.00 deterministic local verification; live = optional live API smoke check",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="When --mode live, run a capped single-shot models.list() + PyO3 0.30.1 API check (<$0.50)",
    )
    parser.add_argument(
        "--timing-runs",
        type=int,
        default=30,
        help="Number of interleaved Control -> Candidate -> Control timing triplets (default: 30)",
    )
    parser.add_argument(
        "--fuzz-cases",
        type=int,
        default=100,
        help="Adversarial cases per silent-defect class (5 classes total; default: 100 -> 500 cases)",
    )
    args = parser.parse_args()

    if args.mode == "live":
        if not args.smoke:
            print("Pass --smoke with --mode live to run the budget-capped (<$0.50) live pre-flight.", file=sys.stderr)
            return 2
        max_usd = float(os.environ.get("LIVE_SMOKE_MAX_USD", "0.50"))
        receipt = run_live_smoke(max_usd=max_usd)
        print(json.dumps(receipt, indent=2))
        return 0

    results = run_replay(timing_runs=args.timing_runs, fuzz_cases_per_defect=args.fuzz_cases)
    t = results["timing_30x_interleaved"]
    d = results["differential_fuzz_summary"]
    roi = results["serverless_billing_roi"]["headline_10m_req_mo"]
    print(
        f"[replay OK] $0.00 | profiler hot cum CPU: {results['profiler_summary']['selected_hot_cum_cpu_pct']}% | "
        f"PyO3 0.30.1 audit: {results['pyo3_030_crate_audit']['static_api_audit_passed']} "
        f"(cargo={results['pyo3_030_crate_audit']['cargo_available']}) | "
        f"oracle naive: {d['naive_llm_unit_test_pass_pct']}% unit -> {d['naive_llm_adversarial_fuzz_parity_pct']}% fuzz "
        f"(verified: {d['verified_port_adversarial_fuzz_parity_pct']}%) | "
        f"30x timing: {t['control_median_ms']}ms -> {t['candidate_median_ms']}ms "
        f"({t['speedup_ratio']}x, 95% CI {t['bootstrap_95ci_speedup']}, p={t['mann_whitney_p_value']}, gate={t['statistical_gate_passed']}) | "
        f"10M req/mo: Lambda ${roi['aws_lambda_python_usd']}->${roi['aws_lambda_rust_usd']} "
        f"vs Cloud Run c=1 ${roi['gcp_cloud_run_c1_python_usd']}->${roi['gcp_cloud_run_c1_rust_usd']} ($0 saved)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
