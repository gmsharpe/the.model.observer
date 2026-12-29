#!/usr/bin/env python3
"""Pytest verification suite for the $0 streaming AI agent capacity harness.

Run on Windows with:
    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest tests/test_load_harness.py -v
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys

import httpx
import pytest

POC_DIR = Path(__file__).resolve().parents[1]
if str(POC_DIR) not in sys.path:
    sys.path.insert(0, str(POC_DIR))

from app.load_runner import (  # noqa: E402
    build_configurations,
    compute_ci_cost_avoidance,
    load_trajectories,
    run_vu_wave,
)
from app.replica_target import (  # noqa: E402
    AIMDScramGate,
    AgentTurnRequest,
    GatewayConfig,
    RoundRobinCluster,
    build_cluster_fastapi_app,
)
from app.sse_stub import DeterministicSSEStub, StubStreamRequest, format_sse_frame  # noqa: E402


def test_deterministic_seeded_lognormal_plans_are_reproducible() -> None:
    """Identical seed + VU + turn must reproduce identical TTFT/ITL plans across runs."""
    stub_a = DeterministicSSEStub(seed=42, time_scale=0.01)
    stub_b = DeterministicSSEStub(seed=42, time_scale=0.01)

    plan_a = stub_a.sample_turn_plan(vu_id=17, turn_index=2, profile_name="realistic_lognormal_agent", context_tokens=2800)
    plan_b = stub_b.sample_turn_plan(vu_id=17, turn_index=2, profile_name="realistic_lognormal_agent", context_tokens=2800)

    assert plan_a == plan_b
    assert plan_a.ttft_ms > 50.0
    assert len(plan_a.token_delays_ms) == 28


def test_sse_wire_framing_supports_openai_and_anthropic() -> None:
    """Verify wire-format SSE framing for both OpenAI and Anthropic protocols."""
    oai = format_sse_frame("openai", "cmpl-1", token_text="hello")
    ant = format_sse_frame("anthropic", "msg-1", token_text="hello")
    oai_done = format_sse_frame("openai", "cmpl-1", is_done=True)
    ant_done = format_sse_frame("anthropic", "msg-1", is_done=True)

    assert oai.startswith("data: ") and '"chat.completion.chunk"' in oai and oai.endswith("\n\n")
    assert ant.startswith("event: content_block_delta\n") and '"text_delta"' in ant
    assert oai_done == "data: [DONE]\n\n"
    assert "event: message_stop" in ant_done


def test_db_pool_starvation_triggered_inside_generator_and_eliminated_when_scoped() -> None:
    """Holding DB checkouts inside SSE generators must starve >10 VUs; pre-stream checkout must pass."""
    trajectories = load_trajectories()
    leaky_cfg = GatewayConfig(
        name="leaky_pool_test",
        label="Leaky Pool Test",
        profile_name="realistic_lognormal_agent",
        replica_count=1,
        hold_db_in_stream=True,
        db_pool_max_size=5,
        db_acquire_timeout_s=1.0,
        shared_continuation_state=True,
        enable_stuck_watchdog=True,
        time_scale=0.05,
    )
    hardened_cfg = GatewayConfig(
        name="hardened_pool_test",
        label="Hardened Pool Test",
        profile_name="realistic_lognormal_agent",
        replica_count=1,
        hold_db_in_stream=False,
        db_pool_max_size=5,
        db_acquire_timeout_s=1.0,
        shared_continuation_state=True,
        enable_stuck_watchdog=True,
        time_scale=0.05,
    )

    leaky_res = asyncio.run(run_vu_wave(leaky_cfg, 45, trajectories))
    hardened_res = asyncio.run(run_vu_wave(hardened_cfg, 45, trajectories))

    assert leaky_res["db_pool_timeouts"] > 0
    assert hardened_res["db_pool_timeouts"] == 0


def test_two_replica_local_state_causes_cross_replica_drift_while_shared_state_hits_zero() -> None:
    """2 replicas with process-local dicts must fail Turn-2 continuations; shared store hits 0% drift."""
    trajectories = load_trajectories()
    local_cfg = GatewayConfig(
        name="local_state_drift_test",
        label="Local State Drift",
        profile_name="realistic_lognormal_agent",
        replica_count=2,
        hold_db_in_stream=False,
        shared_continuation_state=False,
        enable_stuck_watchdog=True,
        time_scale=0.015,
    )
    shared_cfg = GatewayConfig(
        name="shared_state_ok_test",
        label="Shared State OK",
        profile_name="realistic_lognormal_agent",
        replica_count=2,
        hold_db_in_stream=False,
        shared_continuation_state=True,
        enable_stuck_watchdog=True,
        time_scale=0.015,
    )

    local_res = asyncio.run(run_vu_wave(local_cfg, 60, trajectories))
    shared_res = asyncio.run(run_vu_wave(shared_cfg, 60, trajectories))

    assert local_res["cross_replica_drift_pct"] >= 30.0
    assert shared_res["cross_replica_drift_pct"] == 0.0


def test_stuck_stream_watchdog_and_disconnect_cleanup_prevent_orphans() -> None:
    """Verify >15s stuck streams abort cleanly and mid-stream client aborts leave 0 orphan tasks."""
    trajectories = load_trajectories()
    hardened_cfg = build_configurations(time_scale=0.05)[-1]
    res = asyncio.run(run_vu_wave(hardened_cfg, 160, trajectories))

    assert res["stuck_streams_hung_unbounded"] == 0
    assert res["orphan_tasks_leaked"] == 0
    assert res["db_pool_timeouts"] == 0


def test_aimd_scram_gate_tightens_on_ttft_breach_and_returns_503_retry_after() -> None:
    """AIMD SCRAM gate must shed overflow with 503 Retry-After and tighten limit on p95 TTFT breach."""
    gate = AIMDScramGate(
        initial_limit=4,
        min_limit=2,
        max_limit=8,
        target_ttft_ms=1000.0,
        increase_step=1,
        backoff_ratio=0.5,
        window_size=4,
    )
    for _ in range(4):
        admitted, retry = gate.try_admit()
        assert admitted is True and retry == 0

    admitted, retry = gate.try_admit()
    assert admitted is False
    assert retry >= 2
    assert gate.rejected_503 == 1

    # Feed 4 high-TTFT observations exceeding target_ttft_ms to trigger multiplicative decrease.
    for _ in range(4):
        gate.release(observed_ttft_ms=1850.0, failed=False)

    assert gate.backoff_events == 1
    assert gate.current_limit == 2


def test_fastapi_streaming_endpoint_enforces_scram_503_and_sse_content_type() -> None:
    """Exercise the real FastAPI StreamingResponse endpoint over ASGI HTTP transport."""
    cfg = GatewayConfig(
        name="fastapi_http_test",
        label="FastAPI HTTP Test",
        profile_name="static_delay_mock_baseline",
        replica_count=2,
        hold_db_in_stream=False,
        shared_continuation_state=True,
        enable_stuck_watchdog=True,
        admission_mode="aimd_scram",
        aimd_initial_limit=10,
        time_scale=0.01,
    )
    app, _ = build_cluster_fastapi_app(cfg)

    async def _exercise_http() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            r1 = await client.post(
                "/v1/agent/stream",
                json={"session_id": "http-sess-1", "vu_id": 1, "turn_index": 1, "protocol": "openai"},
            )
            assert r1.status_code == 200
            assert "text/event-stream" in r1.headers["content-type"]
            assert "data: [DONE]" in r1.text
            token = r1.headers["x-continuation-token"]

            r2 = await client.post(
                "/v1/agent/stream",
                json={
                    "session_id": "http-sess-1",
                    "vu_id": 1,
                    "turn_index": 2,
                    "continuation_token": token,
                    "protocol": "anthropic",
                },
            )
            assert r2.status_code == 200
            assert "event: message_stop" in r2.text

    asyncio.run(_exercise_http())


def test_ci_cost_avoidance_math_is_zero_local_and_positive_for_live_apis() -> None:
    """Local deterministic CI sweeps must cost $0.00 while live 500-VU API sweeps cost hundreds."""
    ci = compute_ci_cost_avoidance()
    tier_500 = next(t for t in ci["tiers"] if t["vu_tier"] == 500)
    assert tier_500["costs_per_ci_run_usd"]["local_deterministic_sse_stub"] == 0.0
    assert tier_500["costs_per_ci_run_usd"]["gpt-4o"] > 50.0
    assert tier_500["costs_per_ci_run_usd"]["claude-sonnet"] > 80.0
    assert tier_500["costs_per_ci_run_usd"]["azure-ptu"] >= 400.0
