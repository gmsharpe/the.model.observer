#!/usr/bin/env python3
"""Deterministic seeded lognormal SSE & multi-turn MCP tool-call stub.

Replaces costly live LLM inference calls during application-tier load sweeps
with mathematically reproducible TTFT/ITL tail distributions, multi-turn MCP
tool pauses, OpenAI/Anthropic SSE wire framing, and controlled chaos faults.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import random
import time
from typing import Any, AsyncGenerator, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
DATA_DIR = POC_DIR / "data"

WireProtocol = Literal["openai", "anthropic"]


@dataclass(frozen=True)
class LatencyProfile:
    """Distribution and fault-injection parameters for the SSE stub.

    Separates flat mock timing from heavy-tailed lognormal TTFT/ITL behavior so
    capacity sweeps expose queueing knees that naive constant-delay mocks hide.
    """

    name: str
    label: str
    distribution: Literal["constant", "lognormal"]
    ttft_ms_median: float
    ttft_log_sigma: float
    itl_ms_median: float
    itl_log_sigma: float
    mcp_tool_pause_ms_min: float
    mcp_tool_pause_ms_max: float
    tokens_turn1: int
    tokens_turn2: int
    stuck_stream_prob: float = 0.0
    stuck_stream_stall_s: float = 0.0
    client_abort_prob: float = 0.0
    rate_limit_429_prob: float = 0.0


@dataclass(frozen=True)
class SampledTurnPlan:
    """Pre-sampled deterministic timing and fault plan for one agent turn.

    Derived solely from `(seed, vu_id, turn_index, profile.name)` so concurrent
    asyncio scheduling order never alters which virtual users hit tail latency
    or chaos faults.
    """

    vu_id: int
    turn_index: int
    ttft_ms: float
    token_delays_ms: tuple[float, ...]
    mcp_tool_pause_ms: float
    inject_stuck_stream: bool
    stuck_after_token: int
    stuck_stall_s: float
    inject_rate_limit_429: bool
    inject_client_abort: bool
    abort_after_token: int


class StubStreamRequest(BaseModel):
    """Inbound payload sent by the gateway to the deterministic SSE stub."""

    session_id: str
    tenant_id: str = "tenant-001"
    vu_id: int = 0
    turn_index: int = Field(default=1, ge=1, le=4)
    prompt: str = "Analyze customer incident telemetry and invoke MCP query."
    tool_result: str | None = None
    protocol: WireProtocol = "openai"
    profile_name: str = "realistic_lognormal_agent"
    context_tokens: int = Field(default=1400, ge=64)


def load_latency_profiles(path: Path | None = None) -> tuple[int, dict[str, LatencyProfile], dict[str, float]]:
    """Load seeded latency profiles and SLO targets from `poc/data/latency_profiles.json`.

    Args:
        path: Optional explicit path to a latency profile JSON file. Defaults
            to `poc/data/latency_profiles.json` relative to this module.

    Returns:
        A 3-tuple of `(seed, profiles_by_name, slo_targets)`.
    """
    cfg_path = path or (DATA_DIR / "latency_profiles.json")
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    profiles: dict[str, LatencyProfile] = {}
    for name, spec in raw["profiles"].items():
        profiles[name] = LatencyProfile(
            name=name,
            label=spec["label"],
            distribution=spec["distribution"],
            ttft_ms_median=float(spec["ttft_ms_median"]),
            ttft_log_sigma=float(spec["ttft_log_sigma"]),
            itl_ms_median=float(spec["itl_ms_median"]),
            itl_log_sigma=float(spec["itl_log_sigma"]),
            mcp_tool_pause_ms_min=float(spec["mcp_tool_pause_ms_min"]),
            mcp_tool_pause_ms_max=float(spec["mcp_tool_pause_ms_max"]),
            tokens_turn1=int(spec["tokens_turn1"]),
            tokens_turn2=int(spec["tokens_turn2"]),
            stuck_stream_prob=float(spec.get("stuck_stream_prob", 0.0)),
            stuck_stream_stall_s=float(spec.get("stuck_stream_stall_s", 0.0)),
            client_abort_prob=float(spec.get("client_abort_prob", 0.0)),
            rate_limit_429_prob=float(spec.get("rate_limit_429_prob", 0.0)),
        )
    return int(raw.get("seed", 42)), profiles, {k: float(v) for k, v in raw.get("slo_targets", {}).items()}


def _deterministic_rng(seed: int, vu_id: int, turn_index: int, profile_name: str) -> random.Random:
    """Create an isolated PRNG keyed to `(seed, vu_id, turn_index, profile_name)`.

    Why: Sharing one global `random.Random` instance across 500 concurrent
    asyncio coroutines breaks determinism whenever coroutine wakeup order shifts.
    """
    digest = hashlib.sha256(f"{seed}:{profile_name}:{vu_id}:{turn_index}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _sample_delay_ms(rng: random.Random, median_ms: float, sigma: float, distribution: str) -> float:
    """Sample either a flat constant delay or a clipped lognormal delay in milliseconds.

    Args:
        rng: Isolated per-turn random number generator.
        median_ms: Median latency in milliseconds (exp(mu) for lognormal).
        sigma: Log-space standard deviation controlling right-tail heaviness.
        distribution: `"constant"` for naive mocks or `"lognormal"` for LLM tails.

    Returns:
        Sampled latency in milliseconds, bounded to realistic streaming limits.
    """
    if distribution == "constant" or sigma <= 0.0:
        return round(median_ms, 3)
    # In a lognormal distribution, mu = ln(median) preserves exact median latency.
    mu = math.log(max(median_ms, 0.1))
    val = rng.lognormvariate(mu, sigma)
    # Cap extreme 6-sigma outliers so non-stuck turns stay distinct from >15s stalls.
    return round(min(val, median_ms * 12.0), 3)


def format_sse_frame(
    protocol: WireProtocol,
    chunk_id: str,
    token_text: str | None = None,
    tool_call: dict[str, Any] | None = None,
    finish_reason: str | None = None,
    is_done: bool = False,
) -> str:
    """Serialize a single SSE chunk in OpenAI or Anthropic wire format.

    Args:
        protocol: Target wire schema (`"openai"` or `"anthropic"`).
        chunk_id: Stable completion or message identifier for the stream.
        token_text: Incremental text delta to emit, if any.
        tool_call: Optional MCP tool-call delta emitted on Turn 1.
        finish_reason: Optional terminal stop reason (`"stop"` or `"tool_calls"`).
        is_done: When True, emit the protocol's stream-termination sentinel.

    Returns:
        Wire-formatted SSE frame string terminated by a blank line (`\\n\\n`).
    """
    if protocol == "anthropic":
        if is_done:
            return f"event: message_stop\ndata: {json.dumps({'type': 'message_stop', 'id': chunk_id})}\n\n"
        if tool_call is not None:
            payload = {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", **tool_call}}
            return f"event: content_block_start\ndata: {json.dumps(payload)}\n\n"
        payload = {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": token_text or ""},
        }
        return f"event: content_block_delta\ndata: {json.dumps(payload)}\n\n"

    # Default: OpenAI chat.completion.chunk SSE wire schema.
    if is_done:
        return "data: [DONE]\n\n"
    delta: dict[str, Any] = {}
    if token_text is not None:
        delta["content"] = token_text
    if tool_call is not None:
        delta["tool_calls"] = [tool_call]
    payload = {
        "id": chunk_id,
        "object": "chat.completion.chunk",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }
    return f"data: {json.dumps(payload)}\n\n"


class DeterministicSSEStub:
    """Stateful-telemetry, deterministic upstream LLM + MCP SSE stub.

    Tracks active upstream generators and orphan cancellations so the load
    harness can prove whether client disconnects cleanly abort upstream work.
    """

    def __init__(
        self,
        seed: int = 42,
        profiles: dict[str, LatencyProfile] | None = None,
        time_scale: float = 0.05,
    ) -> None:
        """Initialize the deterministic SSE stub.

        Args:
            seed: Global deterministic seed (default `42`).
            profiles: Mapping of profile names to `LatencyProfile` instances.
            time_scale: Uniform real-time compression factor (`1.0` = real clock,
                `0.025` = 40x accelerated while preserving Little's Law `L = lambda * W`).
        """
        loaded_seed, loaded_profiles, _ = load_latency_profiles()
        self.seed = seed if profiles is not None else loaded_seed
        self.profiles = profiles or loaded_profiles
        self.time_scale = max(0.001, float(time_scale))
        self.active_streams: int = 0
        self.peak_active_streams: int = 0
        self.total_started: int = 0
        self.total_completed: int = 0
        self.total_cancelled: int = 0
        self.total_stuck_injected: int = 0
        self.total_429_injected: int = 0
        self.orphan_streams_leaked: int = 0

    def reset_counters(self) -> None:
        """Reset runtime telemetry counters between experimental sweep levels."""
        self.active_streams = 0
        self.peak_active_streams = 0
        self.total_started = 0
        self.total_completed = 0
        self.total_cancelled = 0
        self.total_stuck_injected = 0
        self.total_429_injected = 0
        self.orphan_streams_leaked = 0

    def sample_turn_plan(
        self,
        vu_id: int,
        turn_index: int,
        profile_name: str,
        context_tokens: int = 1400,
    ) -> SampledTurnPlan:
        """Generate a deterministic timing and fault plan for a single agent turn.

        Args:
            vu_id: Zero-indexed virtual user identifier.
            turn_index: Conversation turn (`1` triggers MCP tool call, `2+` streams final answer).
            profile_name: Key into `self.profiles`.
            context_tokens: Prompt context length; larger Turn-2 contexts add prefill TTFT weight.

        Returns:
            Immutable `SampledTurnPlan` with pre-sampled TTFT, ITL sequence, and chaos flags.
        """
        profile = self.profiles[profile_name]
        rng = _deterministic_rng(self.seed, vu_id, turn_index, profile.name)

        # AgentPerfBench shows snowballing context inflates Turn-2+ prefill TTFT.
        context_factor = 1.0 if profile.distribution == "constant" else (1.0 + max(0, context_tokens - 1200) / 4000.0)
        ttft_ms = round(
            _sample_delay_ms(rng, profile.ttft_ms_median * context_factor, profile.ttft_log_sigma, profile.distribution),
            3,
        )

        token_count = profile.tokens_turn1 if turn_index == 1 else profile.tokens_turn2
        delays = tuple(
            _sample_delay_ms(rng, profile.itl_ms_median, profile.itl_log_sigma, profile.distribution)
            for _ in range(token_count)
        )
        mcp_pause_ms = (
            profile.mcp_tool_pause_ms_min
            if profile.distribution == "constant"
            else round(rng.uniform(profile.mcp_tool_pause_ms_min, profile.mcp_tool_pause_ms_max), 3)
        )

        inject_429 = rng.random() < profile.rate_limit_429_prob
        # Inject stuck streams primarily on Turn 2 so multi-turn continuations get stressed.
        inject_stuck = (not inject_429) and (turn_index >= 2) and (rng.random() < profile.stuck_stream_prob)
        inject_abort = (not inject_429) and (not inject_stuck) and (rng.random() < profile.client_abort_prob)

        return SampledTurnPlan(
            vu_id=vu_id,
            turn_index=turn_index,
            ttft_ms=ttft_ms,
            token_delays_ms=delays,
            mcp_tool_pause_ms=mcp_pause_ms,
            inject_stuck_stream=inject_stuck,
            stuck_after_token=min(3, max(1, token_count // 4)),
            stuck_stall_s=profile.stuck_stream_stall_s,
            inject_rate_limit_429=inject_429,
            inject_client_abort=inject_abort,
            abort_after_token=min(5, max(2, token_count // 3)),
        )

    async def stream_sse(
        self,
        req: StubStreamRequest,
        queue_pressure_factor: float = 1.0,
    ) -> AsyncGenerator[str, None]:
        """Yield deterministic OpenAI/Anthropic SSE frames for one multi-turn agent request.

        Args:
            req: Structured stub request specifying session, VU, turn, protocol, and profile.
            queue_pressure_factor: Multiplier (>= 1.0) reflecting upstream queueing when
                excessive unguarded concurrency piles up on the backend.

        Yields:
            Wire-formatted SSE event frames (`data: ...\\n\\n`).

        Raises:
            HTTPException: HTTP 429 with `Retry-After` when rate-limit chaos fires.
        """
        plan = self.sample_turn_plan(req.vu_id, req.turn_index, req.profile_name, req.context_tokens)
        if plan.inject_rate_limit_429:
            self.total_429_injected += 1
            raise HTTPException(
                status_code=429,
                detail="Deterministic upstream 429 rate-limit fault injected",
                headers={"Retry-After": "1"},
            )

        chunk_id = f"chatcmpl-{req.session_id}-t{req.turn_index}"
        self.total_started += 1
        self.active_streams += 1
        if self.active_streams > self.peak_active_streams:
            self.peak_active_streams = self.active_streams

        completed = False
        try:
            # Prefill TTFT wait scaled cleanly by queue pressure and time_scale.
            t_stream_start = time.perf_counter()
            ttft_real_s = (plan.ttft_ms * queue_pressure_factor / 1000.0) * self.time_scale
            if ttft_real_s >= 0.002:
                await asyncio.sleep(ttft_real_s)
            else:
                await asyncio.sleep(0)

            # Use a virtual-deadline accumulator so Windows 15.6 ms OS timer ticks
            # do not inflate 28 sub-tick ITL sleeps by 10-20x during fast CI sweeps.
            target_deadline = time.perf_counter()
            for idx, itl_ms in enumerate(plan.token_delays_ms):
                if idx > 0:
                    if plan.inject_stuck_stream and idx == plan.stuck_after_token:
                        # Inject a silent >15s mid-stream stall to test watchdog detection.
                        self.total_stuck_injected += 1
                        await asyncio.sleep(plan.stuck_stall_s * self.time_scale)
                        target_deadline = time.perf_counter()
                    else:
                        target_deadline += (itl_ms / 1000.0) * self.time_scale
                        rem = target_deadline - time.perf_counter()
                        if rem >= 0.016:
                            await asyncio.sleep(rem)
                        else:
                            await asyncio.sleep(0)

                token = f"tok{idx} "
                yield format_sse_frame(req.protocol, chunk_id, token_text=token)

            if req.turn_index == 1:
                # Emit structured MCP tool-call delta and simulate MCP tool execution pause.
                tool_call = {
                    "id": f"call_mcp_{req.session_id}",
                    "type": "function",
                    "function": {
                        "name": "mcp_query_ledger",
                        "arguments": json.dumps({"tenant": req.tenant_id, "session": req.session_id}),
                    },
                }
                yield format_sse_frame(req.protocol, chunk_id, tool_call=tool_call, finish_reason="tool_calls")
                pause_s = (plan.mcp_tool_pause_ms / 1000.0) * self.time_scale
                if pause_s >= 0.002:
                    await asyncio.sleep(pause_s)
                else:
                    await asyncio.sleep(0)
            else:
                yield format_sse_frame(req.protocol, chunk_id, token_text="", finish_reason="stop")

            del t_stream_start
            yield format_sse_frame(req.protocol, chunk_id, is_done=True)
            completed = True
            self.total_completed += 1
        except (asyncio.CancelledError, GeneratorExit):
            self.total_cancelled += 1
            raise
        finally:
            self.active_streams = max(0, self.active_streams - 1)
            if not completed:
                # Track cleanly closed vs. leaked cancellations in caller instrumentation.
                pass


def create_stub_app(time_scale: float = 0.025) -> tuple[FastAPI, DeterministicSSEStub]:
    """Build a standalone FastAPI server exposing the deterministic SSE stub.

    Args:
        time_scale: Time compression factor (`1.0` for real-time local server).

    Returns:
        Tuple of `(FastAPI app, DeterministicSSEStub controller)`.
    """
    stub = DeterministicSSEStub(time_scale=time_scale)
    app = FastAPI(title="Deterministic Lognormal SSE + MCP Stub", version="1.0.0")

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "active_streams": stub.active_streams,
            "total_started": stub.total_started,
            "total_completed": stub.total_completed,
            "total_cancelled": stub.total_cancelled,
        }

    @app.post("/v1/chat/completions")
    async def chat_completions(body: StubStreamRequest, request: Request) -> StreamingResponse:
        async def _guarded_gen() -> AsyncGenerator[str, None]:
            gen = stub.stream_sse(body)
            try:
                async for frame in gen:
                    if await request.is_disconnected():
                        break
                    yield frame
            finally:
                await gen.aclose()

        return StreamingResponse(_guarded_gen(), media_type="text/event-stream")

    return app, stub
