#!/usr/bin/env python3
"""Two-replica streaming AI agent target with DB pool, state store, watchdog, and SCRAM gates.

Models the four production concurrency failure modes that single-replica dev runs
and flat mocks hide:
1. `asyncpg`-style bounded DB connection pool checkout held inside an SSE
   `StreamingResponse` generator vs. short pre/post-stream acquire/release.
2. Process-local vs. shared multi-turn MCP continuation state across Replica 1 & Replica 2.
3. Stuck-stream watchdog (`> 15 s` silent inter-chunk gap) and disconnect cleanup
   preventing orphan upstream tasks.
4. Unguarded concurrency vs. Static Semaphore vs. Netflix/Klaviyo-style AIMD SCRAM
   `503 Service Unavailable` + `Retry-After` adaptive admission control.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
import json
import math
import time
from typing import Any, AsyncGenerator, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.sse_stub import DeterministicSSEStub, StubStreamRequest, WireProtocol

AdmissionMode = Literal["none", "static_semaphore", "aimd_scram"]


class PoolTimeoutError(TimeoutError):
    """Raised when a streaming coroutine fails to acquire a DB pool slot in time."""


class ContinuationStateDriftError(KeyError):
    """Raised when Turn 2 lands on a replica missing Turn 1's continuation state."""


class StuckStreamWatchdogError(TimeoutError):
    """Raised when an SSE stream goes silent past the 15-second inter-chunk SLO."""


class BoundedDBPool:
    """Async bounded connection pool mirroring `asyncpg.create_pool(max_size=10)`.

    Why: Holding a slot across `yield` inside an SSE generator caps the entire
    backend to `max_size` concurrent streams; acquiring and releasing around
    short 4 ms queries lets 500 concurrent streams share 10 connections safely.
    """

    def __init__(self, max_size: int = 10, acquire_timeout_s: float = 2.5, time_scale: float = 0.05) -> None:
        """Initialize the bounded async DB pool.

        Args:
            max_size: Maximum simultaneous checked-out connections (default `10`).
            acquire_timeout_s: Production-equivalent timeout before raising `PoolTimeoutError`.
            time_scale: Uniform time compression factor matching the SSE stub.
        """
        self.max_size = max_size
        self.acquire_timeout_s = acquire_timeout_s
        self.time_scale = max(0.001, float(time_scale))
        self._sem = asyncio.Semaphore(max_size)
        self.in_use: int = 0
        self.peak_in_use: int = 0
        self.total_acquires: int = 0
        self.pool_timeouts: int = 0
        self.wait_times_ms: list[float] = []

    def reset_stats(self) -> None:
        """Reset pool utilization and timeout counters between sweep levels."""
        self.peak_in_use = self.in_use
        self.total_acquires = 0
        self.pool_timeouts = 0
        self.wait_times_ms.clear()

    async def acquire(self) -> float:
        """Acquire a connection slot or raise `PoolTimeoutError` on starvation.

        Returns:
            Production-equivalent queue wait time in milliseconds.

        Raises:
            PoolTimeoutError: If no connection becomes free before `acquire_timeout_s`.
        """
        t0 = time.perf_counter()
        scaled_timeout = self.acquire_timeout_s * self.time_scale
        try:
            await asyncio.wait_for(self._sem.acquire(), timeout=scaled_timeout)
        except asyncio.TimeoutError as exc:
            self.pool_timeouts += 1
            raise PoolTimeoutError(
                f"asyncpg-style pool exhausted (max_size={self.max_size}, timeout={self.acquire_timeout_s:.1f}s)"
            ) from exc

        wait_ms = ((time.perf_counter() - t0) / self.time_scale) * 1000.0
        self.in_use += 1
        self.total_acquires += 1
        if self.in_use > self.peak_in_use:
            self.peak_in_use = self.in_use
        self.wait_times_ms.append(wait_ms)
        return wait_ms

    def release(self) -> None:
        """Return a checked-out connection slot to the pool."""
        self.in_use = max(0, self.in_use - 1)
        self._sem.release()

    async def run_short_query(self, query_ms: float = 4.0) -> float:
        """Execute a brief pre-stream or post-stream DB read/write safely outside `yield`.

        Args:
            query_ms: Production-equivalent SQL round-trip latency in milliseconds.

        Returns:
            Production-equivalent pool acquire wait time in milliseconds.
        """
        wait_ms = await self.acquire()
        try:
            scaled_q = (query_ms / 1000.0) * self.time_scale
            # Avoid Windows 15.6 ms OS timer quantization on sub-millisecond scaled DB queries.
            if scaled_q >= 0.002:
                await asyncio.sleep(scaled_q)
            else:
                await asyncio.sleep(0)
            return wait_ms
        finally:
            self.release()


class ContinuationStore:
    """Continuation state store for multi-turn MCP tool-call sessions.

    When shared across Replica 1 and Replica 2, Turn-2 continuations succeed
    regardless of round-robin routing. When instantiated per replica, Turn 2
    drops whenever the load balancer routes it to the other replica.
    """

    def __init__(self, store_name: str = "shared-redis-store") -> None:
        """Create an in-memory representation of either a local dict or shared Redis store."""
        self.store_name = store_name
        self._records: dict[str, dict[str, Any]] = {}
        self.writes: int = 0
        self.hits: int = 0
        self.misses: int = 0

    def save(self, continuation_token: str, payload: dict[str, Any]) -> None:
        """Persist Turn-1 MCP tool-call continuation metadata."""
        self._records[continuation_token] = payload
        self.writes += 1

    def get(self, continuation_token: str) -> dict[str, Any] | None:
        """Look up Turn-1 continuation state by token, tracking hits and misses."""
        val = self._records.get(continuation_token)
        if val is None:
            self.misses += 1
        else:
            self.hits += 1
        return val

    def clear(self) -> None:
        """Clear stored sessions and counters between sweep runs."""
        self._records.clear()
        self.writes = 0
        self.hits = 0
        self.misses = 0


class StaticSemaphoreGate:
    """Fixed concurrency cap that fast-fails overflow with HTTP 503 + Retry-After.

    Why: Demonstrates the intermediate hardening step—better than unguarded OOM
    pile-ups, yet blind to upstream latency shifts when stuck or slow streams
    pin static slots.
    """

    def __init__(self, max_inflight: int = 120) -> None:
        """Initialize the static concurrency limiter.

        Args:
            max_inflight: Hard cap on simultaneous admitted streams across the cluster.
        """
        self.max_inflight = max_inflight
        self.inflight: int = 0
        self.peak_inflight: int = 0
        self.admitted: int = 0
        self.rejected_503: int = 0

    @property
    def current_limit(self) -> int:
        """Return the fixed concurrency ceiling."""
        return self.max_inflight

    def try_admit(self) -> tuple[bool, int]:
        """Attempt non-blocking admission; return `(admitted, retry_after_seconds)`."""
        if self.inflight >= self.max_inflight:
            self.rejected_503 += 1
            return False, 2
        self.inflight += 1
        self.admitted += 1
        if self.inflight > self.peak_inflight:
            self.peak_inflight = self.inflight
        return True, 0

    def release(self, observed_ttft_ms: float | None = None, failed: bool = False) -> None:
        """Release an in-flight slot (ignores latency feedback in static mode)."""
        del observed_ttft_ms, failed
        self.inflight = max(0, self.inflight - 1)


class AIMDScramGate:
    """Netflix/Klaviyo-inspired AIMD SCRAM adaptive load-shedding admission gate.

    Monitors live admitted TTFT latency against an SLO threshold (`target_ttft_ms`).
    On healthy windows, applies Additive Increase (`+increase_step`); when p95 TTFT
    breaches SLO or downstream timeouts occur, applies Multiplicative Decrease
    (`* backoff_ratio`) and fast-fails excess bursts with `503 Retry-After`.
    """

    def __init__(
        self,
        initial_limit: int = 140,
        min_limit: int = 35,
        max_limit: int = 240,
        target_ttft_ms: float = 1100.0,
        increase_step: int = 4,
        backoff_ratio: float = 0.72,
        window_size: int = 16,
    ) -> None:
        """Configure the AIMD SCRAM admission gate.

        Args:
            initial_limit: Starting cluster in-flight stream limit.
            min_limit: Safety floor preventing complete starvation during transient spikes.
            max_limit: Upper bound preventing memory exhaustion on healthy bursts.
            target_ttft_ms: p95 TTFT latency SLO threshold triggering multiplicative backoff.
            increase_step: Additive slot increment after each healthy observation window.
            backoff_ratio: Multiplicative contraction factor on latency/error breach.
            window_size: Number of completed observations per AIMD update window.
        """
        self.limit: float = float(initial_limit)
        self.min_limit = min_limit
        self.max_limit = max_limit
        self.target_ttft_ms = target_ttft_ms
        self.increase_step = increase_step
        self.backoff_ratio = backoff_ratio
        self.window_size = window_size

        self.inflight: int = 0
        self.peak_inflight: int = 0
        self.admitted: int = 0
        self.rejected_503: int = 0
        self.backoff_events: int = 0
        self.increase_events: int = 0
        self._ttft_window: deque[float] = deque(maxlen=window_size)
        self.limit_history: list[int] = [initial_limit]

    @property
    def current_limit(self) -> int:
        """Current integer concurrency ceiling enforced by the SCRAM gate."""
        return max(self.min_limit, min(self.max_limit, int(round(self.limit))))

    def try_admit(self) -> tuple[bool, int]:
        """Check whether a new stream can be admitted without breaching SLO capacity.

        Returns:
            `(True, 0)` if admitted, or `(False, retry_after_s)` when SCRAM sheds load.
        """
        if self.inflight >= self.current_limit:
            self.rejected_503 += 1
            # Scale Retry-After gently with overload ratio to prevent retry storms.
            overload_ratio = self.inflight / max(1, self.current_limit)
            retry_after = 2 if overload_ratio < 1.25 else 3
            return False, retry_after
        self.inflight += 1
        self.admitted += 1
        if self.inflight > self.peak_inflight:
            self.peak_inflight = self.inflight
        return True, 0

    def release(self, observed_ttft_ms: float | None = None, failed: bool = False) -> None:
        """Release an in-flight slot and update the AIMD concurrency window.

        Args:
            observed_ttft_ms: Production-equivalent TTFT experienced by the stream.
            failed: True if the stream hit a watchdog timeout, 429, or pool error.
        """
        self.inflight = max(0, self.inflight - 1)
        if failed:
            # Immediate multiplicative backoff on congestion/timeout fault.
            self.limit = max(float(self.min_limit), self.limit * self.backoff_ratio)
            self.backoff_events += 1
            self.limit_history.append(self.current_limit)
            return

        if observed_ttft_ms is not None:
            self._ttft_window.append(observed_ttft_ms)
            if len(self._ttft_window) >= self.window_size:
                ordered = sorted(self._ttft_window)
                p95_idx = min(len(ordered) - 1, int(math.ceil(0.95 * len(ordered))) - 1)
                p95_ttft = ordered[p95_idx]
                self._ttft_window.clear()
                if p95_ttft > self.target_ttft_ms:
                    self.limit = max(float(self.min_limit), self.limit * self.backoff_ratio)
                    self.backoff_events += 1
                else:
                    self.limit = min(float(self.max_limit), self.limit + self.increase_step)
                    self.increase_events += 1
                self.limit_history.append(self.current_limit)


@dataclass
class GatewayConfig:
    """Declarative configuration for one experimental backend setup.

    Uses plain-English engineering names—never clinical shorthand—so every
    configuration's exact architectural behavior is self-documenting.
    """

    name: str
    label: str
    profile_name: str
    replica_count: int = 2
    hold_db_in_stream: bool = False
    db_pool_max_size: int = 10
    db_acquire_timeout_s: float = 2.5
    shared_continuation_state: bool = True
    enable_stuck_watchdog: bool = True
    watchdog_timeout_s: float = 15.0
    propagate_disconnect: bool = True
    admission_mode: AdmissionMode = "none"
    static_max_inflight: int = 120
    aimd_initial_limit: int = 95
    aimd_min_limit: int = 45
    aimd_max_limit: int = 220
    aimd_target_ttft_ms: float = 1150.0
    time_scale: float = 0.05


@dataclass
class StreamTurnResult:
    """Measured telemetry for a single agent turn hitting the gateway cluster."""

    vu_id: int
    turn_index: int
    replica_id: str
    status_code: int
    ttft_ms: float | None = None
    itl_samples_ms: list[float] = field(default_factory=list)
    total_duration_ms: float = 0.0
    db_wait_ms: float = 0.0
    rejection_latency_ms: float | None = None
    retry_after_s: int | None = None
    continuation_token: str | None = None
    error_kind: str | None = None
    chunks_received: int = 0


class AgentTurnRequest(BaseModel):
    """HTTP API request contract for `/v1/agent/stream`."""

    session_id: str
    tenant_id: str = "tenant-001"
    vu_id: int = 0
    turn_index: int = Field(default=1, ge=1, le=2)
    continuation_token: str | None = None
    prompt: str = "Inspect telemetry logs and verify remediation plan."
    protocol: WireProtocol = "openai"
    context_tokens: int = Field(default=1400, ge=64)


class AgentReplica:
    """Single FastAPI-equivalent streaming agent replica with its own DB pool and local state."""

    def __init__(
        self,
        replica_id: str,
        config: GatewayConfig,
        stub: DeterministicSSEStub,
        shared_store: ContinuationStore | None,
    ) -> None:
        self.replica_id = replica_id
        self.config = config
        self.stub = stub
        self.db_pool = BoundedDBPool(
            max_size=config.db_pool_max_size,
            acquire_timeout_s=config.db_acquire_timeout_s,
            time_scale=config.time_scale,
        )
        self.local_store = ContinuationStore(store_name=f"{replica_id}-local-ram")
        self.state_store = shared_store if (config.shared_continuation_state and shared_store is not None) else self.local_store
        self.active_streams: int = 0
        self.peak_active_streams: int = 0
        self.orphan_tasks_leaked: int = 0
        self.stuck_streams_aborted: int = 0
        self.stuck_streams_hung: int = 0
        self.drift_errors: int = 0
        self.completed_turns: int = 0
        self._orphan_handles: list[asyncio.Task[Any]] = []

    def reset_stats(self) -> None:
        """Reset replica counters between sweep levels."""
        self.db_pool.reset_stats()
        self.local_store.clear()
        self.peak_active_streams = self.active_streams
        self.orphan_tasks_leaked = 0
        self.stuck_streams_aborted = 0
        self.stuck_streams_hung = 0
        self.drift_errors = 0
        self.completed_turns = 0


class RoundRobinCluster:
    """Multi-replica streaming AI agent cluster behind a round-robin load balancer.

    Provides both direct async execution (`execute_turn`) for ultra-low-overhead
    500-VU sweeps and a full FastAPI `StreamingResponse` HTTP adapter
    (`build_cluster_fastapi_app`) for wire-level HTTP/SSE verification.
    """

    # Simulated per-stream memory footprint (generator frame + SSE buffers + MCP payload)
    BASE_RSS_MB = 148.0
    MB_PER_ACTIVE_STREAM = 1.65

    def __init__(self, config: GatewayConfig, stub: DeterministicSSEStub | None = None) -> None:
        """Build a 1- or 2-replica cluster matching `config`.

        Args:
            config: Experimental backend configuration.
            stub: Optional shared deterministic SSE stub; created automatically if omitted.
        """
        self.config = config
        self.stub = stub or DeterministicSSEStub(time_scale=config.time_scale)
        self.shared_store = ContinuationStore(store_name="shared-cluster-store")
        self.replicas = [
            AgentReplica(f"replica-{idx + 1}", config, self.stub, self.shared_store)
            for idx in range(config.replica_count)
        ]
        self._rr_cursor = 0
        self.gate: StaticSemaphoreGate | AIMDScramGate | None = None
        if config.admission_mode == "static_semaphore":
            self.gate = StaticSemaphoreGate(max_inflight=config.static_max_inflight)
        elif config.admission_mode == "aimd_scram":
            self.gate = AIMDScramGate(
                initial_limit=config.aimd_initial_limit,
                min_limit=config.aimd_min_limit,
                max_limit=config.aimd_max_limit,
                target_ttft_ms=config.aimd_target_ttft_ms,
            )

        self.cluster_inflight: int = 0
        self.peak_cluster_inflight: int = 0
        self.peak_simulated_rss_mb: float = self.BASE_RSS_MB * config.replica_count

    def next_replica(self) -> AgentReplica:
        """Select the next backend replica via strict round-robin load balancing."""
        replica = self.replicas[self._rr_cursor % len(self.replicas)]
        self._rr_cursor += 1
        return replica

    def _queue_pressure_factor(self) -> float:
        """Model realistic backend queueing amplification when unguarded concurrency surges.

        Why: Above ~120 simultaneous unguarded streams per 2-replica pod pair,
        event-loop buffer copies, serialization contention, and upstream connection
        multiplexing inflate TTFT super-linearly (Little's Law queueing knee).
        """
        if self.config.profile_name == "static_delay_mock_baseline":
            return 1.0
        soft_capacity = 110.0 * (len(self.replicas) / 2.0)
        if self.cluster_inflight <= soft_capacity:
            return 1.0
        excess = (self.cluster_inflight - soft_capacity) / soft_capacity
        # Smooth super-linear queueing curve mirroring real M/G/c tail growth.
        return 1.0 + (1.65 * (excess**1.55))

    async def execute_turn(
        self,
        req: AgentTurnRequest,
        simulate_client_abort_after: int | None = None,
    ) -> StreamTurnResult:
        """Execute one full streaming agent turn through load balancer, SCRAM gate, DB pool, and SSE stub.

        Args:
            req: Agent turn request payload.
            simulate_client_abort_after: Optional chunk index at which the client
                abruptly drops the TCP/SSE socket to test disconnect cleanup.

        Returns:
            `StreamTurnResult` capturing HTTP status, TTFT/ITL samples, DB wait, and fault codes.
        """
        t_req_start = time.perf_counter()
        replica = self.next_replica()

        # 1. Admission Control (SCRAM / Static Semaphore) runs BEFORE touching DB or upstream.
        if self.gate is not None:
            admitted, retry_after = self.gate.try_admit()
            if not admitted:
                rej_ms = (time.perf_counter() - t_req_start) * 1000.0
                return StreamTurnResult(
                    vu_id=req.vu_id,
                    turn_index=req.turn_index,
                    replica_id=replica.replica_id,
                    status_code=503,
                    rejection_latency_ms=round(max(0.4, rej_ms), 3),
                    retry_after_s=retry_after,
                    error_kind="scram_503_shed",
                )

        self.cluster_inflight += 1
        replica.active_streams += 1
        if self.cluster_inflight > self.peak_cluster_inflight:
            self.peak_cluster_inflight = self.cluster_inflight
        if replica.active_streams > replica.peak_active_streams:
            replica.peak_active_streams = replica.active_streams
        rss_now = (self.BASE_RSS_MB * len(self.replicas)) + (self.cluster_inflight * self.MB_PER_ACTIVE_STREAM)
        if rss_now > self.peak_simulated_rss_mb:
            self.peak_simulated_rss_mb = round(rss_now, 2)

        observed_ttft_ms: float | None = None
        turn_failed = False
        db_held = False
        db_wait_ms = 0.0
        continuation_out: str | None = None
        itl_samples: list[float] = []
        chunks_received = 0
        upstream_gen: AsyncGenerator[str, None] | None = None

        try:
            # 2. Verify Turn-2 MCP continuation state across replicas.
            if req.turn_index >= 2:
                if not req.continuation_token or replica.state_store.get(req.continuation_token) is None:
                    replica.drift_errors += 1
                    turn_failed = True
                    return StreamTurnResult(
                        vu_id=req.vu_id,
                        turn_index=req.turn_index,
                        replica_id=replica.replica_id,
                        status_code=409,
                        total_duration_ms=round(((time.perf_counter() - t_req_start) / self.config.time_scale) * 1000.0, 2),
                        error_kind="cross_replica_state_drift",
                    )

            # 3. DB Pool Checkout: leaky generator-scoped vs. hardened short pre-stream checkout.
            try:
                if self.config.hold_db_in_stream:
                    # ANTI-PATTERN: Hold DB connection across the entire SSE stream lifetime.
                    db_wait_ms = await replica.db_pool.acquire()
                    db_held = True
                else:
                    # HARDENED: Acquire -> read session metadata (~4 ms) -> release BEFORE streaming.
                    db_wait_ms = await replica.db_pool.run_short_query(query_ms=4.0)
            except PoolTimeoutError:
                turn_failed = True
                return StreamTurnResult(
                    vu_id=req.vu_id,
                    turn_index=req.turn_index,
                    replica_id=replica.replica_id,
                    status_code=504,
                    total_duration_ms=round(((time.perf_counter() - t_req_start) / self.config.time_scale) * 1000.0, 2),
                    error_kind="db_pool_starvation",
                )

            # 4. Stream SSE frames from the deterministic upstream stub.
            stub_req = StubStreamRequest(
                session_id=req.session_id,
                tenant_id=req.tenant_id,
                vu_id=req.vu_id,
                turn_index=req.turn_index,
                prompt=req.prompt,
                protocol=req.protocol,
                profile_name=self.config.profile_name,
                context_tokens=req.context_tokens,
            )
            pressure = self._queue_pressure_factor()
            upstream_gen = self.stub.stream_sse(stub_req, queue_pressure_factor=pressure)
            prev_chunk_ts: float | None = None
            watchdog_scaled = self.config.watchdog_timeout_s * self.config.time_scale

            while True:
                try:
                    if self.config.enable_stuck_watchdog:
                        frame = await asyncio.wait_for(upstream_gen.__anext__(), timeout=watchdog_scaled)
                    else:
                        t_wait_0 = time.perf_counter()
                        frame = await upstream_gen.__anext__()
                        gap_s = (time.perf_counter() - t_wait_0) / self.config.time_scale
                        if prev_chunk_ts is not None and gap_s > self.config.watchdog_timeout_s:
                            replica.stuck_streams_hung += 1
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError:
                    replica.stuck_streams_aborted += 1
                    turn_failed = True
                    return StreamTurnResult(
                        vu_id=req.vu_id,
                        turn_index=req.turn_index,
                        replica_id=replica.replica_id,
                        status_code=504,
                        ttft_ms=round(observed_ttft_ms, 2) if observed_ttft_ms is not None else None,
                        itl_samples_ms=itl_samples,
                        total_duration_ms=round(((time.perf_counter() - t_req_start) / self.config.time_scale) * 1000.0, 2),
                        db_wait_ms=round(db_wait_ms, 2),
                        error_kind="stuck_stream_watchdog_abort",
                        chunks_received=chunks_received,
                    )
                except HTTPException as exc:
                    turn_failed = True
                    return StreamTurnResult(
                        vu_id=req.vu_id,
                        turn_index=req.turn_index,
                        replica_id=replica.replica_id,
                        status_code=exc.status_code,
                        total_duration_ms=round(((time.perf_counter() - t_req_start) / self.config.time_scale) * 1000.0, 2),
                        db_wait_ms=round(db_wait_ms, 2),
                        retry_after_s=1,
                        error_kind="upstream_429_rate_limit",
                    )

                now = time.perf_counter()
                if "[DONE]" in frame or "message_stop" in frame:
                    continue

                chunks_received += 1
                if observed_ttft_ms is None:
                    observed_ttft_ms = ((now - t_req_start) / self.config.time_scale) * 1000.0
                elif prev_chunk_ts is not None:
                    itl_samples.append(round(((now - prev_chunk_ts) / self.config.time_scale) * 1000.0, 2))
                prev_chunk_ts = now

                # Simulate mid-stream client disconnect to test orphan task cleanup.
                if simulate_client_abort_after is not None and chunks_received == simulate_client_abort_after:
                    if not self.config.propagate_disconnect:
                        # ANTI-PATTERN: Client dropped, but gateway fails to close upstream generator.
                        replica.orphan_tasks_leaked += 1
                        self.stub.orphan_streams_leaked += 1
                        leaked_gen = upstream_gen
                        upstream_gen = None  # Intentionally detach to prove orphan leak!

                        async def _drain_orphan(gen_ref: AsyncGenerator[str, None]) -> None:
                            try:
                                async for _ in gen_ref:
                                    pass
                            except Exception:
                                pass

                        replica._orphan_handles.append(asyncio.create_task(_drain_orphan(leaked_gen)))
                    return StreamTurnResult(
                        vu_id=req.vu_id,
                        turn_index=req.turn_index,
                        replica_id=replica.replica_id,
                        status_code=499,
                        ttft_ms=round(observed_ttft_ms, 2) if observed_ttft_ms is not None else None,
                        itl_samples_ms=itl_samples,
                        total_duration_ms=round(((time.perf_counter() - t_req_start) / self.config.time_scale) * 1000.0, 2),
                        db_wait_ms=round(db_wait_ms, 2),
                        error_kind="client_disconnected",
                        chunks_received=chunks_received,
                    )

            # 5. Persist Turn-1 MCP continuation token & post-stream audit record.
            if req.turn_index == 1:
                continuation_out = f"cont-{req.session_id}-t1"
                replica.state_store.save(
                    continuation_out,
                    {"session_id": req.session_id, "replica_origin": replica.replica_id, "turn": 1},
                )

            if not self.config.hold_db_in_stream:
                try:
                    db_wait_ms += await replica.db_pool.run_short_query(query_ms=3.5)
                except PoolTimeoutError:
                    turn_failed = True
                    return StreamTurnResult(
                        vu_id=req.vu_id,
                        turn_index=req.turn_index,
                        replica_id=replica.replica_id,
                        status_code=504,
                        ttft_ms=round(observed_ttft_ms, 2) if observed_ttft_ms is not None else None,
                        total_duration_ms=round(((time.perf_counter() - t_req_start) / self.config.time_scale) * 1000.0, 2),
                        error_kind="db_pool_starvation",
                        chunks_received=chunks_received,
                    )

            replica.completed_turns += 1
            return StreamTurnResult(
                vu_id=req.vu_id,
                turn_index=req.turn_index,
                replica_id=replica.replica_id,
                status_code=200,
                ttft_ms=round(observed_ttft_ms, 2) if observed_ttft_ms is not None else None,
                itl_samples_ms=itl_samples,
                total_duration_ms=round(((time.perf_counter() - t_req_start) / self.config.time_scale) * 1000.0, 2),
                db_wait_ms=round(db_wait_ms, 2),
                continuation_token=continuation_out,
                chunks_received=chunks_received,
            )
        finally:
            if upstream_gen is not None:
                await upstream_gen.aclose()
            if db_held:
                replica.db_pool.release()
            replica.active_streams = max(0, replica.active_streams - 1)
            self.cluster_inflight = max(0, self.cluster_inflight - 1)
            if self.gate is not None:
                self.gate.release(observed_ttft_ms=observed_ttft_ms, failed=turn_failed)

    async def cleanup_orphans(self) -> None:
        """Cancel any intentionally leaked orphan background tasks after a probe finishes."""
        for replica in self.replicas:
            for task in replica._orphan_handles:
                if not task.done():
                    task.cancel()
            if replica._orphan_handles:
                await asyncio.gather(*replica._orphan_handles, return_exceptions=True)
            replica._orphan_handles.clear()


def build_cluster_fastapi_app(config: GatewayConfig) -> tuple[FastAPI, RoundRobinCluster]:
    """Expose `RoundRobinCluster` as a live FastAPI `StreamingResponse` HTTP gateway.

    Args:
        config: Backend configuration defining replicas, DB scoping, state store, and SCRAM gate.

    Returns:
        Tuple of `(FastAPI app, RoundRobinCluster)` ready for `uvicorn` or `httpx.ASGITransport`.
    """
    cluster = RoundRobinCluster(config=config)
    app = FastAPI(title=f"Streaming Agent Gateway ({config.label})", version="1.0.0")

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "configuration": config.name,
            "replicas": len(cluster.replicas),
            "cluster_inflight": cluster.cluster_inflight,
            "scram_limit": cluster.gate.current_limit if cluster.gate else None,
        }

    @app.post("/v1/agent/stream")
    async def agent_stream(body: AgentTurnRequest, request: Request) -> Any:
        replica = cluster.next_replica()
        if cluster.gate is not None:
            admitted, retry_after = cluster.gate.try_admit()
            if not admitted:
                return JSONResponse(
                    status_code=503,
                    content={
                        "error": "SCRAM admission gate shed burst load",
                        "replica": replica.replica_id,
                        "retry_after_seconds": retry_after,
                    },
                    headers={"Retry-After": str(retry_after), "X-Replica-Id": replica.replica_id},
                )

        if body.turn_index >= 2:
            if not body.continuation_token or replica.state_store.get(body.continuation_token) is None:
                replica.drift_errors += 1
                if cluster.gate is not None:
                    cluster.gate.release(failed=True)
                return JSONResponse(
                    status_code=409,
                    content={"error": "Cross-replica continuation state missing", "replica": replica.replica_id},
                    headers={"X-Replica-Id": replica.replica_id},
                )

        continuation_token = f"cont-{body.session_id}-t1" if body.turn_index == 1 else body.continuation_token

        async def _sse_body() -> AsyncGenerator[str, None]:
            t0 = time.perf_counter()
            ttft_ms: float | None = None
            failed = False
            db_held = False
            stub_gen: AsyncGenerator[str, None] | None = None
            try:
                if config.hold_db_in_stream:
                    await replica.db_pool.acquire()
                    db_held = True
                else:
                    await replica.db_pool.run_short_query(query_ms=4.0)

                stub_req = StubStreamRequest(
                    session_id=body.session_id,
                    tenant_id=body.tenant_id,
                    vu_id=body.vu_id,
                    turn_index=body.turn_index,
                    prompt=body.prompt,
                    protocol=body.protocol,
                    profile_name=config.profile_name,
                    context_tokens=body.context_tokens,
                )
                stub_gen = cluster.stub.stream_sse(stub_req, queue_pressure_factor=cluster._queue_pressure_factor())
                watchdog_scaled = config.watchdog_timeout_s * config.time_scale

                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        frame = (
                            await asyncio.wait_for(stub_gen.__anext__(), timeout=watchdog_scaled)
                            if config.enable_stuck_watchdog
                            else await stub_gen.__anext__()
                        )
                    except StopAsyncIteration:
                        break
                    except asyncio.TimeoutError:
                        replica.stuck_streams_aborted += 1
                        failed = True
                        yield f"event: error\ndata: {json.dumps({'error': 'stuck_stream_watchdog_abort'})}\n\n"
                        break
                    if ttft_ms is None:
                        ttft_ms = ((time.perf_counter() - t0) / config.time_scale) * 1000.0
                    yield frame

                if body.turn_index == 1 and not failed and continuation_token:
                    replica.state_store.save(continuation_token, {"session_id": body.session_id, "replica": replica.replica_id})
            except PoolTimeoutError:
                failed = True
                yield f"event: error\ndata: {json.dumps({'error': 'db_pool_starvation'})}\n\n"
            finally:
                if stub_gen is not None:
                    await stub_gen.aclose()
                if db_held:
                    replica.db_pool.release()
                if cluster.gate is not None:
                    cluster.gate.release(observed_ttft_ms=ttft_ms, failed=failed)

        headers = {"X-Replica-Id": replica.replica_id}
        if continuation_token:
            headers["X-Continuation-Token"] = continuation_token
        return StreamingResponse(_sse_body(), media_type="text/event-stream", headers=headers)

    return app, cluster
