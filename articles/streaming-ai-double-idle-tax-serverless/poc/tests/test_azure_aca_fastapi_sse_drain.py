"""Pytest verification suite for the Azure Container Apps + FastAPI 0.135 SSE & SIGTERM drain module.

Run fast on Windows with:
    $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
    pytest -v articles/streaming-ai-double-idle-tax-serverless/poc/tests/test_azure_aca_fastapi_sse_drain.py
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

POC_DIR = Path(__file__).resolve().parents[1]
APP_DIR = POC_DIR / "app"
OUTPUTS_DIR = POC_DIR / "outputs"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from azure_aca_fastapi_sse_drain import (  # noqa: E402
    build_five_runtime_cost_curves,
    compute_aca_consumption_monthly,
    compute_fargate_monthly,
    run_azure_aca_fastapi_sse_benchmark,
    run_rolling_deploy_survival_benchmark,
)


def test_aca_non_discounted_idle_memory_invariants() -> None:
    """Verify ACA Consumption idle memory is never discounted (66.7% of 1vCPU/2GiB standby floor)."""
    pure_idle = compute_aca_consumption_monthly(
        monthly_sessions=0,
        concurrency=1,
        vcpu=1.0,
        memory_gib=2.0,
        min_replicas=1,
    )
    assert pure_idle.idle_vcpu_usd == 7.884
    assert pure_idle.idle_memory_usd == 15.768
    assert pure_idle.total_marginal_usd == 23.65
    assert pure_idle.idle_standby_memory_share_pct == 66.67

    s2z_1m_c1 = compute_aca_consumption_monthly(1_000_000, concurrency=1, vcpu=1.0, memory_gib=2.0, min_replicas=0)
    s2z_1m_c16 = compute_aca_consumption_monthly(1_000_000, concurrency=16, vcpu=1.0, memory_gib=2.0, min_replicas=0)
    assert s2z_1m_c1.total_marginal_usd > 400.0
    assert s2z_1m_c16.total_marginal_usd < 30.0
    assert s2z_1m_c1.total_after_free_grant_usd < s2z_1m_c1.total_marginal_usd


def test_five_runtime_cost_curves_cover_10k_100k_1m() -> None:
    """Verify all 5 runtimes (Workers, Fluid, ACA, Fargate, Cloud Run) compute cleanly at 10k/100k/1M."""
    curves = build_five_runtime_cost_curves()
    c1 = {r["monthly_sessions"]: r for r in curves["curves"]["c1"]}
    c16 = {r["monthly_sessions"]: r for r in curves["curves"]["c16"]}

    assert set(c1.keys()) == {10_000, 100_000, 1_000_000}
    # At 1M c=1, Workers beats Fluid, Fargate, Cloud Run, and ACA S2Z
    assert c1[1_000_000]["cloudflare_workers_usd"] < c1[1_000_000]["vercel_fluid_2gb_usd"]
    assert c1[1_000_000]["vercel_fluid_2gb_usd"] < c1[1_000_000]["aws_fargate_2gb_usd"]
    assert c1[1_000_000]["aws_fargate_2gb_usd"] < c1[1_000_000]["google_cloud_run_2gib_usd"]
    assert c1[1_000_000]["google_cloud_run_2gib_usd"] < c1[1_000_000]["azure_aca_s2z_2gib_usd"]

    # Fargate 1-task always-warm floor is $36.04/mo at 10k & 100k, and holds at c=16 1M
    fg_10k = compute_fargate_monthly(10_000, concurrency=1)
    assert fg_10k["total_monthly_usd"] == 36.04
    assert c16[1_000_000]["aws_fargate_2gb_usd"] == 36.04
    # At c=16 1M, ACA S2Z and Cloud Run drop below Fargate's $36.04 always-warm floor
    assert c16[1_000_000]["azure_aca_s2z_2gib_usd"] < c16[1_000_000]["aws_fargate_2gb_usd"]
    assert c16[1_000_000]["google_cloud_run_2gib_usd"] < c16[1_000_000]["aws_fargate_2gb_usd"]


def test_rolling_deploy_sigterm_survival_and_reconnect_recovery() -> None:
    """Verify Cloud Run 10s SIGKILL cliff vs ACA 30s/3600s & Fargate 120s, and 100% FastAPI 0.135 recovery."""
    res = run_rolling_deploy_survival_benchmark(num_sessions=500)
    by_id = {r["id"]: r for r in res["runtimes"]}

    cr = by_id["google_cloud_run"]
    aca_30 = by_id["azure_aca_default_30s"]
    fg_120 = by_id["aws_fargate_120s"]
    aca_3600 = by_id["azure_aca_tuned_3600s"]

    # Strict monotonic naive survival ordering by grace window: 10s < 30s < 120s < 3600s
    assert cr["naive_uvicorn_survival_pct_mean"] < aca_30["naive_uvicorn_survival_pct_mean"]
    assert aca_30["naive_uvicorn_survival_pct_mean"] < fg_120["naive_uvicorn_survival_pct_mean"]
    assert fg_120["naive_uvicorn_survival_pct_mean"] < aca_3600["naive_uvicorn_survival_pct_mean"]

    # Cloud Run 10s cliff kills >60% of naive Uvicorn SSE streams mid-flight
    assert cr["naive_sigkill_drop_pct_mean"] > 60.0
    # Manual EventSourceResponse missing 15s keepalive (fastapi#15441) causes proxy idle drops on long runs
    assert aca_3600["naive_keepalive_15441_drop_pct_mean"] > 0.0
    assert aca_3600["keepalive_only_survival_pct_mean"] == 100.0

    # FastAPI 0.135 native SSE + SIGTERM event: reconnect + Last-Event-ID achieves 100% continuity everywhere
    for r in res["runtimes"]:
        assert r["fastapi_0135_reconnect_drain_survival_pct_mean"] == 100.0


def test_loopback_fastapi_0135_wire_handoff_and_output_receipt() -> None:
    """Verify real loopback asyncio SSE handoff delivers 10/10 tokens with 0 drops and emits JSON receipt."""
    res = run_azure_aca_fastapi_sse_benchmark(num_sessions=500, write_output=True)
    proof = res["loopback_wire_handoff_proof"]

    naive = proof["naive_uvicorn_manual_sse"]
    patched = proof["patched_fastapi_0135_last_event_id"]

    assert naive["pings_received"] == 0
    assert naive["tokens_lost"] == 6
    assert naive["reconnect_frame_emitted"] is False
    assert naive["stream_completed_cleanly"] is False

    assert patched["pings_received_total"] >= 2
    assert patched["reconnect_event_id"] == 4
    assert patched["tokens_delivered"] == 10
    assert patched["tokens_lost"] == 0
    assert patched["duplicate_tokens"] == 0
    assert patched["exact_sequence_match"] is True
    assert patched["stream_completed_cleanly"] is True

    out_path = OUTPUTS_DIR / "azure_aca_sse_drain_comparison.json"
    assert out_path.exists()
    loaded = json.loads(out_path.read_text(encoding="utf-8"))
    assert loaded["actual_run_cost_usd"] == 0.0
    assert loaded["headline_receipts"]["patched_fastapi_0135_all_runtimes_survival_pct"] == 100.0
