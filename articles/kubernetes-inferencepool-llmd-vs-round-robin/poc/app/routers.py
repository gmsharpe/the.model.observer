#!/usr/bin/env python3
"""Live local HTTP gateway routers and llm-d v1.0 Endpoint Picker (EPP) server.

Implements all 5 Kubernetes inference routing architectures over real loopback
HTTP/1.1 sockets, including an out-of-band `LLMdEPPServer` modeling Envoy's
`ext-proc` gRPC scoring hop and response-header mode verification (Lin Sun pattern).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import hmac
import json
import time
from typing import Any

import httpx

from vllm_mock_cluster import MockVLLMCluster, MockVLLMReplicaServer


@dataclass(frozen=True)
class EPPScorerWeights:
    """Composite scoring weights for `llm-d` v1.0 GAIE Endpoint Picker.

    Formula:
        score(i) = w_prefix * effective_prefix_ratio(i)
                 - w_kv * (kv_cache_usage_perc(i) ** 1.5)
                 - w_queue * normalized_queue_depth(i)

    Note on Turn-1 Thundering-Herd Prevention:
        Without `min_sticky_prefix_ratio` (default 0.35) and convex KV pressure,
        a small shared system prompt (e.g., 1,024 tokens = 25% of Turn 1) acts as
        a gravity well that piles new sessions onto Pods 0–1 until their L4 KV VRAM
        overflows on Turns 28–32. Requiring >=35% match to override KV headroom
        spreads cold sessions evenly while keeping Turns 2–32 strictly cache-sticky.
    """

    w_prefix: float = 0.60
    w_kv: float = 0.45
    w_queue: float = 0.20
    min_sticky_prefix_ratio: float = 0.35
    kv_saturation_filter: float = 0.96


class LLMdEPPServer:
    """Out-of-band GAIE Endpoint Picker (EPP) HTTP service modeling `ext-proc`.

    Inspects incoming prompt block hashes against live `vLLM` KV-cache block
    indices (precise mode), combines prefix affinity with live KV-cache
    headroom and queue depth, and returns the winning pod endpoint + score breakdown.
    """

    def __init__(
        self,
        cluster: MockVLLMCluster,
        weights: EPPScorerWeights | None = None,
        *,
        simulated_ext_proc_ms: float = 1.4,
    ) -> None:
        self.cluster = cluster
        self.weights = weights or EPPScorerWeights()
        self.simulated_ext_proc_ms = simulated_ext_proc_ms
        self._server: asyncio.AbstractServer | None = None
        self.host = "127.0.0.1"
        self.port = 0
        self.picks_total = 0
        # Tracks cold-session placements per replica so concurrent Turn-1
        # arrivals spread evenly (4-4-4-4) instead of creating a 5-3-3-5
        # hotspot that overflows L4 KV VRAM on Turns 27–32.
        self._cold_placements: dict[str, int] = {}

    def reset_epp_state(self) -> None:
        """Clear cold-placement counters between benchmark passes."""
        self._cold_placements.clear()

    @property
    def pick_url(self) -> str:
        """Return live EPP `/v1/epp/pick` loopback URL."""
        return f"http://{self.host}:{self.port}/v1/epp/pick"

    def score_replicas(self, block_hashes: list[str]) -> tuple[MockVLLMReplicaServer, dict[str, Any]]:
        """Evaluate every replica using llm-d's Filter -> Score -> Pick pipeline.

        Args:
            block_hashes: Incoming prompt's chained PagedAttention block digests.

        Returns:
            Tuple of `(winning_replica, score_debug_metadata)`.
        """
        replicas = self.cluster.replicas
        # Step 1: Filter saturated pods unless all replicas exceed threshold
        healthy = [
            r for r in replicas if r.kv_cache_usage_perc < self.weights.kv_saturation_filter
        ]
        candidates = healthy if healthy else replicas

        total_blocks = max(1, len(block_hashes))
        max_queue = max(
            1.0,
            max(r.metrics.queue_depth_ema + r.metrics.in_flight_requests for r in candidates),
        )

        # Check if any replica has a strong session prefix match (>=35%)
        prefix_ratios: dict[str, float] = {}
        for r in candidates:
            matched = 0
            for h in block_hashes:
                if h in r.kv_cache:
                    matched += 1
                else:
                    break
            prefix_ratios[r.config.replica_id] = matched / total_blocks

        has_warm_match = any(
            ratio >= self.weights.min_sticky_prefix_ratio for ratio in prefix_ratios.values()
        )

        # For cold Turn-1 sessions (no pod holds >=35% of the prompt), balance by
        # lowest KV occupancy + fewest prior cold placements to prevent Turn-27 VRAM cliffs.
        if not has_warm_match:
            best_replica = min(
                candidates,
                key=lambda r: (
                    self._cold_placements.get(r.config.replica_id, 0),
                    r.kv_cache_usage_perc,
                    r.metrics.requests_total,
                ),
            )
            self._cold_placements[best_replica.config.replica_id] = (
                self._cold_placements.get(best_replica.config.replica_id, 0) + 1
            )
            self.picks_total += 1
            return best_replica, {
                "selected_replica": best_replica.config.replica_id,
                "selected_url": best_replica.base_url,
                "predicted_prefix_hit_ratio": round(
                    prefix_ratios[best_replica.config.replica_id], 4
                ),
                "winning_score": 0.0,
                "scores_by_pod": {
                    r.config.replica_id: round(-r.kv_cache_usage_perc, 4) for r in candidates
                },
            }

        best_replica = candidates[0]
        best_score = -1e9
        best_hit_ratio = 0.0
        scores_by_pod: dict[str, float] = {}

        # Step 2: Score warm turns on precise prefix match, convex KV headroom, and queue depth
        for r in candidates:
            prefix_ratio = prefix_ratios[r.config.replica_id]
            kv_usage = r.kv_cache_usage_perc
            live_queue = r.metrics.queue_depth_ema + (r.metrics.in_flight_requests * 0.5)
            norm_queue = live_queue / max_queue

            composite = (
                self.weights.w_prefix * prefix_ratio
                - self.weights.w_kv * (kv_usage ** 1.5)
                - self.weights.w_queue * norm_queue
            )
            scores_by_pod[r.config.replica_id] = round(composite, 4)

            if composite > best_score:
                best_score = composite
                best_replica = r
                best_hit_ratio = prefix_ratio

        self.picks_total += 1
        return best_replica, {
            "selected_replica": best_replica.config.replica_id,
            "selected_url": best_replica.base_url,
            "predicted_prefix_hit_ratio": round(best_hit_ratio, 4),
            "winning_score": round(best_score, 4),
            "scores_by_pod": scores_by_pod,
        }

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            while True:
                req_line = await reader.readline()
                if not req_line:
                    break
                headers: dict[str, str] = {}
                while True:
                    line = await reader.readline()
                    if not line or line in (b"\r\n", b"\n"):
                        break
                    if b":" in line:
                        k, v = line.decode("latin1").split(":", 1)
                        headers[k.strip().lower()] = v.strip()

                clen = int(headers.get("content-length", "0"))
                body = await reader.readexactly(clen) if clen > 0 else b"{}"
                payload = json.loads(body.decode("utf-8"))
                block_hashes = payload.get("prefix_block_hashes") or []

                t0 = time.perf_counter()
                _, decision = self.score_replicas(block_hashes)
                compute_ms = (time.perf_counter() - t0) * 1000.0
                decision["epp_compute_ms"] = round(compute_ms, 4)
                decision["epp_modeled_grpc_ms"] = self.simulated_ext_proc_ms

                resp = json.dumps(decision).encode("utf-8")
                hdr = (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: application/json\r\n"
                    f"Content-Length: {len(resp)}\r\n"
                    "Connection: keep-alive\r\n\r\n"
                ).encode("latin1")
                writer.write(hdr + resp)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle_client, self.host, 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None


class InferenceGatewayRouterServer:
    """Live local HTTP proxy modeling one of the 5 Kubernetes routing architectures.

    Strategies supported:
    1. `k8s_service_rr`     : Stateless Kubernetes `Service` (`kube-proxy`) round-robin.
    2. `litellm_proxy`      : Python ASGI proxy (JSON validation + virtual-key middleware + RR).
    3. `envoy_agent_router` : Envoy Agent Router v1.0 (`aigateway.envoyproxy.io`) with
                              `ext-proc` model header + approximate rolling-hash prefix routing.
    4. `rust_agentgateway`  : Ultra-low-overhead Rust `agentgateway` data plane (least-conn,
                              no EPP—isolates proxy speed vs. cache-aware routing).
    5. `gaie_llmd_epp`      : GAIE `InferencePool` v1 + live `llm-d` v1.0 EPP `ext-proc` scorer.
    """

    def __init__(
        self,
        strategy: str,
        cluster: MockVLLMCluster,
        epp_server: LLMdEPPServer | None = None,
    ) -> None:
        self.strategy = strategy
        self.cluster = cluster
        self.epp_server = epp_server
        self._rr_cursor = 0
        # Approximate router-side prefix table used by Envoy Agent Router (no live eviction feed)
        self._approx_prefix_map: dict[str, int] = {}
        # Python worker concurrency cap modeling GIL/uvicorn saturation under high load
        self._litellm_workers = asyncio.Semaphore(4)
        self._client: httpx.AsyncClient | None = None
        self._server: asyncio.AbstractServer | None = None
        self.host = "127.0.0.1"
        self.port = 0

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def reset_router_state(self) -> None:
        """Reset round-robin cursors and approximate hash tables between runs."""
        self._rr_cursor = 0
        self._approx_prefix_map.clear()

    def _next_rr_replica(self) -> MockVLLMReplicaServer:
        replica = self.cluster.replicas[self._rr_cursor % len(self.cluster.replicas)]
        self._rr_cursor += 1
        return replica

    def _pick_least_conn(self) -> MockVLLMReplicaServer:
        return min(
            self.cluster.replicas,
            key=lambda r: (r.metrics.in_flight_requests, r.metrics.requests_total),
        )

    def _pick_approx_prefix_replica(self, payload: dict[str, Any]) -> MockVLLMReplicaServer:
        """Approximate router-side prefix affinity (blind to replica LRU evictions).

        Hashes the first 16 blocks (shared system/toolset preamble + early session
        context) to an affinity ring, falling back to least-request on cold bursts.
        Because it has no live KV-eviction feedback from `vLLM`, its hit rate sits
        between round-robin and `llm-d` precise mode.
        """
        hashes: list[str] = payload.get("prefix_block_hashes") or []
        session_id = str(payload.get("session_id", ""))
        turn_idx = int(payload.get("turn_index", 1))

        # Approximate hash keys on a coarse prefix slice (subject to hash-ring drift & eviction)
        if len(hashes) >= 32:
            # Anchor on early session slice + periodic window boundary (models approx drift on long turns)
            window_bucket = turn_idx // 10
            key = f"{hashes[31]}:{session_id}:w{window_bucket}"
        elif hashes:
            key = hashes[0]
        else:
            return self._next_rr_replica()

        idx = self._approx_prefix_map.get(key)
        if idx is None:
            digest = int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:8], 16)
            idx = digest % len(self.cluster.replicas)
            self._approx_prefix_map[key] = idx
        return self.cluster.replicas[idx]

    async def _run_litellm_python_middleware(self, raw_body: bytes) -> dict[str, Any]:
        """Execute realistic Python ASGI proxy work (JSON parse, HMAC virtual key, validation).

        Uses real CPU-bound Python JSON/HMAC serialization instead of `asyncio.sleep()`
        to avoid Windows' 15.6 ms OS timer tick quantization while faithfully surfacing
        Python GIL/serialization overhead when `x-litellm-rust: false`.
        """
        async with self._litellm_workers:
            parsed = json.loads(raw_body.decode("utf-8"))
            # Virtual-key auth + budget ledger HMAC + Pydantic-style recursive schema normalization
            # Calibrated to ~3.2 ms real Python CPU/GIL overhead without Windows sleep() jitter
            digest = raw_body[:512]
            for _ in range(1200):
                digest = hmac.new(b"virtual-key-secret", digest, hashlib.sha256).digest()
            normalized = json.dumps(parsed, sort_keys=True)
            return json.loads(normalized)

    async def _route_and_forward(
        self, path: str, body: bytes, req_headers: dict[str, str]
    ) -> tuple[int, str, bytes, dict[str, str]]:
        """Select a target replica per strategy, forward over live HTTP, and tag headers."""
        assert self._client is not None
        t_proxy_start = time.perf_counter()
        epp_hop_ms = 0.0
        mode_headers: dict[str, str] = {}

        if path == "/v1/mock-instant":
            # Track 1A: Isolate pure proxy + optional ext-proc overhead against instant mock upstream
            if self.strategy == "k8s_service_rr":
                target = self._next_rr_replica()
                mode_headers = {
                    "x-routing-mode": "k8s-service-round-robin",
                    "x-proxy-engine": "kube-proxy-rr",
                }
            elif self.strategy == "litellm_proxy":
                await self._run_litellm_python_middleware(body)
                target = self._next_rr_replica()
                mode_headers = {
                    "x-routing-mode": "litellm-python-rr",
                    "x-proxy-engine": "litellm-python-asgi",
                    "x-litellm-rust": "false",
                }
            elif self.strategy == "envoy_agent_router":
                # Envoy C++ data plane + lightweight JSON model-name extraction
                _ = json.loads(body.decode("utf-8")).get("model", "qwen2.5-14b-instruct")
                target = self._next_rr_replica()
                mode_headers = {
                    "x-routing-mode": "envoy-agent-router-approx",
                    "x-proxy-engine": "envoy-agent-router-v1.0",
                    "x-ai-eg-model": "qwen2.5-14b-instruct",
                }
            elif self.strategy == "rust_agentgateway":
                # Zero-copy async Rust data plane (minimal overhead)
                target = self._pick_least_conn()
                mode_headers = {
                    "x-routing-mode": "agentgateway-least-conn",
                    "x-proxy-engine": "rust-agentgateway",
                    "x-agentgateway-dataplane": "rust-zero-copy",
                }
            elif self.strategy == "gaie_llmd_epp":
                assert self.epp_server is not None
                t_epp = time.perf_counter()
                epp_resp = await self._client.post(
                    self.epp_server.pick_url,
                    json={"prefix_block_hashes": ["mock_blk_0"]},
                )
                epp_data = epp_resp.json()
                epp_hop_ms = (time.perf_counter() - t_epp) * 1000.0
                target_url = epp_data["selected_url"]
                upstream = await self._client.post(f"{target_url}{path}", content=body)
                proxy_ms = (time.perf_counter() - t_proxy_start) * 1000.0
                out_hdrs = {
                    "x-routing-mode": "gaie-llmd-epp-precise",
                    "x-proxy-engine": "gaie-inferencepool-v1",
                    "x-inference-pool": "vllm-agent-pool-v1",
                    "x-epp-scorer": "llmd-precise-v1.0",
                    "x-epp-hop-ms": f"{epp_hop_ms:.3f}",
                    "x-proxy-measured-ms": f"{proxy_ms:.3f}",
                    "x-vllm-replica-id": upstream.headers.get("x-vllm-replica-id", ""),
                }
                return upstream.status_code, upstream.headers.get("content-type", "application/json"), upstream.content, out_hdrs
            else:
                raise ValueError(f"Unknown routing strategy: {self.strategy}")

            upstream = await self._client.post(f"{target.base_url}{path}", content=body)
            proxy_ms = (time.perf_counter() - t_proxy_start) * 1000.0
            mode_headers["x-proxy-measured-ms"] = f"{proxy_ms:.3f}"
            mode_headers["x-vllm-replica-id"] = upstream.headers.get("x-vllm-replica-id", "")
            return upstream.status_code, upstream.headers.get("content-type", "application/json"), upstream.content, mode_headers

        # Track 1B: Multi-turn /v1/chat/completions benchmark
        payload = json.loads(body.decode("utf-8"))
        forward_headers = {
            k: v
            for k, v in req_headers.items()
            if k.startswith("x-disagg") or k.startswith("x-non-rdma") or k.startswith("x-decode")
        }

        if self.strategy == "k8s_service_rr":
            target = self._next_rr_replica()
            mode_headers = {
                "x-routing-mode": "k8s-service-round-robin",
                "x-proxy-engine": "kube-proxy-rr",
            }
        elif self.strategy == "litellm_proxy":
            await self._run_litellm_python_middleware(body)
            target = self._next_rr_replica()
            mode_headers = {
                "x-routing-mode": "litellm-python-rr",
                "x-proxy-engine": "litellm-python-asgi",
                "x-litellm-rust": "false",
            }
        elif self.strategy == "envoy_agent_router":
            target = self._pick_approx_prefix_replica(payload)
            mode_headers = {
                "x-routing-mode": "envoy-agent-router-approx",
                "x-proxy-engine": "envoy-agent-router-v1.0",
                "x-ai-eg-model": "qwen2.5-14b-instruct",
            }
        elif self.strategy == "rust_agentgateway":
            # Fast data plane WITHOUT GAIE EPP -> cache-blind least-connections
            target = self._pick_least_conn()
            mode_headers = {
                "x-routing-mode": "agentgateway-least-conn",
                "x-proxy-engine": "rust-agentgateway",
                "x-agentgateway-dataplane": "rust-zero-copy",
            }
        elif self.strategy == "gaie_llmd_epp":
            assert self.epp_server is not None
            t_epp = time.perf_counter()
            epp_resp = await self._client.post(
                self.epp_server.pick_url,
                json={"prefix_block_hashes": payload.get("prefix_block_hashes", [])},
            )
            epp_data = epp_resp.json()
            epp_hop_ms = (time.perf_counter() - t_epp) * 1000.0
            target_url = epp_data["selected_url"]
            upstream = await self._client.post(
                f"{target_url}{path}", content=body, headers=forward_headers
            )
            proxy_ms = (time.perf_counter() - t_proxy_start) * 1000.0
            out_hdrs = {
                "x-routing-mode": "gaie-llmd-epp-precise",
                "x-proxy-engine": "gaie-inferencepool-v1",
                "x-inference-pool": "vllm-agent-pool-v1",
                "x-epp-scorer": "llmd-precise-v1.0",
                "x-epp-hop-ms": f"{epp_hop_ms:.3f}",
                "x-proxy-measured-ms": f"{proxy_ms:.3f}",
                "x-vllm-replica-id": upstream.headers.get("x-vllm-replica-id", ""),
                "x-prefix-hit-ratio": upstream.headers.get("x-prefix-hit-ratio", "0"),
                "x-kv-cache-usage-perc": upstream.headers.get("x-kv-cache-usage-perc", "0"),
            }
            return upstream.status_code, upstream.headers.get("content-type", "text/event-stream"), upstream.content, out_hdrs
        else:
            raise ValueError(f"Unknown routing strategy: {self.strategy}")

        upstream = await self._client.post(
            f"{target.base_url}{path}", content=body, headers=forward_headers
        )
        proxy_ms = (time.perf_counter() - t_proxy_start) * 1000.0
        mode_headers["x-proxy-measured-ms"] = f"{proxy_ms:.3f}"
        mode_headers["x-vllm-replica-id"] = upstream.headers.get("x-vllm-replica-id", "")
        mode_headers["x-prefix-hit-ratio"] = upstream.headers.get("x-prefix-hit-ratio", "0")
        mode_headers["x-kv-cache-usage-perc"] = upstream.headers.get("x-kv-cache-usage-perc", "0")
        return upstream.status_code, upstream.headers.get("content-type", "text/event-stream"), upstream.content, mode_headers

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            while True:
                req_line = await reader.readline()
                if not req_line:
                    break
                parts = req_line.decode("latin1").strip().split(" ")
                if len(parts) < 2:
                    break
                _, path = parts[0], parts[1]

                headers: dict[str, str] = {}
                while True:
                    line = await reader.readline()
                    if not line or line in (b"\r\n", b"\n"):
                        break
                    if b":" in line:
                        k, v = line.decode("latin1").split(":", 1)
                        headers[k.strip().lower()] = v.strip()

                clen = int(headers.get("content-length", "0"))
                body = await reader.readexactly(clen) if clen > 0 else b""
                status, ctype, resp_body, out_hdrs = await self._route_and_forward(
                    path, body, headers
                )
                lines = [
                    f"HTTP/1.1 {status} OK",
                    f"Content-Type: {ctype}",
                    f"Content-Length: {len(resp_body)}",
                    "Connection: keep-alive",
                ]
                for k, v in out_hdrs.items():
                    lines.append(f"{k}: {v}")
                writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin1") + resp_body)
                await writer.drain()
                if headers.get("connection", "").lower() == "close":
                    break
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def start(self) -> None:
        self._client = httpx.AsyncClient(
            limits=httpx.Limits(max_connections=128, max_keepalive_connections=64),
            timeout=15.0,
        )
        self._server = await asyncio.start_server(self._handle_client, self.host, 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        if self._client is not None:
            await self._client.aclose()
            self._client = None
