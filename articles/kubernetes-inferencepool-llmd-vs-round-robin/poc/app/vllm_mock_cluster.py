#!/usr/bin/env python3
"""Live multi-replica prefix-aware mock vLLM HTTP/SSE cluster over loopback TCP.

Spawns 4 independent asyncio HTTP/1.1 servers simulating vLLM pods with
`--enable-prefix-caching` (PagedAttention LRU block tables, Prometheus-style
KV-cache telemetry, calibrated NVIDIA L4 prefill/decode physics, and optional
non-RDMA VPC TCP prefill-decode disaggregation transfer penalties).
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import json
import time
from typing import Any

from trace_generator import DEFAULT_BLOCK_SIZE, DEFAULT_HASH_SEED


@dataclass
class ReplicaConfig:
    """Hardware and vLLM engine settings for a simulated GPU replica pod.

    Attributes:
        replica_id: Pod name (e.g., `vllm-l4-pod-0`).
        max_kv_blocks: LRU KV-cache block capacity (6,400 blocks @ bs=16 = 102,400 tok).
        block_size: PagedAttention block size (`--block-size`).
        hash_seed: Seed matching `PYTHONHASHSEED` on the vLLM pod.
        prefill_tok_per_sec: Calibrated L4 compute-bound prefill throughput (tok/s).
        cached_tok_lookup_ms: Per-token HBM lookup overhead for cached prefix blocks.
        base_kernel_overhead_ms: Per-request scheduler + CUDA kernel launch floor.
        decode_tpot_ms: Baseline memory-bandwidth-bound inter-token latency (ms/tok).
        queue_penalty_ms: Contention added per concurrent in-flight prefill request.
        role: Pod pool role (`aggregated`, `prefill`, or `decode`).
    """

    replica_id: str
    # 24 GB NVIDIA L4 (Ada Lovelace FP8 KV cache, --kv-cache-dtype=fp8 -> 96 KiB/tok on Qwen2.5-14B):
    # ~5.7 GiB usable KV headroom / 96 KiB/tok = 62,400 tokens = 3,900 blocks (bs=16)
    max_kv_blocks: int = 3900
    block_size: int = DEFAULT_BLOCK_SIZE
    hash_seed: str = DEFAULT_HASH_SEED
    prefill_tok_per_sec: float = 14500.0
    cached_tok_lookup_ms: float = 0.0022
    base_kernel_overhead_ms: float = 12.0
    decode_tpot_ms: float = 16.5
    queue_penalty_ms: float = 34.0
    role: str = "aggregated"


@dataclass
class ReplicaMetrics:
    """Prometheus-compatible counters mirroring vLLM `/metrics` telemetry."""

    requests_total: int = 0
    prefix_cache_queries_total: int = 0
    prefix_cache_hits_total: int = 0
    redundant_prefill_tokens_total: int = 0
    cached_tokens_reused_total: int = 0
    kv_evictions_total: int = 0
    in_flight_requests: int = 0
    queue_depth_ema: float = 0.0
    total_prefill_gpu_ms: float = 0.0
    total_decode_gpu_ms: float = 0.0


class MockVLLMReplicaServer:
    """Single live asyncio HTTP/1.1 mock vLLM pod with LRU prefix caching.

    Exposes three HTTP endpoints over loopback TCP:
    - `POST /v1/mock-instant`: Zero-compute mock upstream for Track 1A proxy isolation.
    - `POST /v1/chat/completions`: Prefix-aware SSE endpoint for Track 1B benchmarks.
    - `GET /metrics`: Live KV-cache occupancy, hit counters, and resident block keys
      (modeling the KV-event stream consumed by `llm-d` v1.0 EPP precise mode).
    """

    def __init__(self, config: ReplicaConfig) -> None:
        self.config = config
        self.metrics = ReplicaMetrics()
        # OrderedDict preserves LRU order: oldest block at front, MRU at end
        self.kv_cache: OrderedDict[str, float] = OrderedDict()
        self._server: asyncio.AbstractServer | None = None
        self.host: str = "127.0.0.1"
        self.port: int = 0
        self._virtual_busy_until: float = 0.0

    @property
    def base_url(self) -> str:
        """Return loopback HTTP base URL once bound."""
        return f"http://{self.host}:{self.port}"

    @property
    def kv_cache_usage_perc(self) -> float:
        """Return live `vllm:kv_cache_usage_perc` ratio in `[0.0, 1.0]`."""
        return min(1.0, len(self.kv_cache) / max(1, self.config.max_kv_blocks))

    def reset_state(self) -> None:
        """Flush KV cache and reset counters for a clean cold-baseline pass."""
        self.kv_cache.clear()
        self.metrics = ReplicaMetrics()
        self._virtual_busy_until = 0.0

    def _effective_block_keys(self, payload: dict[str, Any]) -> list[str]:
        """Compute block keys as seen by this replica's local hash configuration.

        If a pod's `block_size` or `PYTHONHASHSEED` (`hash_seed`) diverges from
        the request/EPP configuration, the pod still serves HTTP 200 OK—but its
        internal block keys won't match the router's index (silent cache collapse).
        """
        raw_hashes: list[str] = payload.get("prefix_block_hashes") or []
        req_bs = int(payload.get("block_size", DEFAULT_BLOCK_SIZE))
        req_seed = str(payload.get("hash_seed", DEFAULT_HASH_SEED))

        if req_bs == self.config.block_size and req_seed == self.config.hash_seed:
            return raw_hashes

        # Re-hash locally to model silent hash-space divergence on misconfigured pods
        salt = f"skew:{self.config.hash_seed}:bs={self.config.block_size}"
        return [
            hashlib.sha256(f"{salt}|{h}".encode("utf-8")).hexdigest()[:16]
            for h in raw_hashes
        ]

    def evaluate_prefix_and_update_kv(
        self,
        payload: dict[str, Any],
        *,
        disagg_mode: str = "none",
        disagg_threshold_tokens: int = 4096,
        non_rdma_tcp_base_ms: float = 8.5,
        non_rdma_tcp_per_1k_tok_ms: float = 1.65,
        decode_pool_kv_penalty: float = 1.0,
    ) -> dict[str, Any]:
        """Score prefix-cache hit length, mutate LRU KV cache, and compute L4 timing.

        Args:
            payload: Request JSON including `prompt_tokens`, `output_tokens`, and
                `prefix_block_hashes`.
            disagg_mode: One of `none`, `unconditional`, or `conditional`.
            disagg_threshold_tokens: Uncached token cutoff for `disagg-profile-handler`.
            non_rdma_tcp_base_ms: Fixed TCP/NIXL handshake + framing overhead (ms).
            non_rdma_tcp_per_1k_tok_ms: VPC Ethernet KV-tensor transfer cost per 1k tokens.
            decode_pool_kv_penalty: Multiplier applied when P/D pool splitting shrinks
                effective decode-side prefix capacity.

        Returns:
            Dictionary of measured cache hit ratio, TTFT, ITL/TPOT, and transfer telemetry.
        """
        prompt_tokens = int(payload.get("prompt_tokens", 4096))
        output_tokens = int(payload.get("output_tokens", 160))
        block_keys = self._effective_block_keys(payload)
        total_blocks = max(1, len(block_keys))
        block_size = int(payload.get("block_size", DEFAULT_BLOCK_SIZE))

        # Prefix caching matches strictly contiguous blocks from block 0 onward
        matched_blocks = 0
        now = time.perf_counter()
        for key in block_keys:
            if key in self.kv_cache:
                self.kv_cache.move_to_end(key)
                self.kv_cache[key] = now
                matched_blocks += 1
            else:
                break

        # Insert all newly computed blocks into LRU KV table, evicting oldest if full
        evicted_now = 0
        for key in block_keys[matched_blocks:]:
            if key in self.kv_cache:
                self.kv_cache.move_to_end(key)
            else:
                if len(self.kv_cache) >= self.config.max_kv_blocks:
                    self.kv_cache.popitem(last=False)
                    evicted_now += 1
                self.kv_cache[key] = now

        cached_tokens = min(prompt_tokens, matched_blocks * block_size)
        uncached_tokens = max(0, prompt_tokens - cached_tokens)
        hit_ratio = cached_tokens / max(1, prompt_tokens)

        # Compute calibrated NVIDIA L4 prefill latency + queueing contention
        prefill_compute_ms = (
            self.config.base_kernel_overhead_ms
            + (uncached_tokens / self.config.prefill_tok_per_sec) * 1000.0
            + cached_tokens * self.config.cached_tok_lookup_ms
        )

        # Track concurrent queueing burstiness on this replica
        queue_depth_snapshot = max(0, self.metrics.in_flight_requests - 1)
        # Heavy uncached prefills build deeper virtual GPU queues than fast cached hits
        queue_wait_ms = (
            queue_depth_snapshot * self.config.queue_penalty_ms
            + (self.metrics.queue_depth_ema * 18.0)
        )
        # Update EMA of recent compute load on this pod (models continuous-batching buildup)
        load_impulse = uncached_tokens / 4096.0
        self.metrics.queue_depth_ema = 0.65 * self.metrics.queue_depth_ema + 0.35 * load_impulse

        # Non-RDMA VPC TCP Prefill-Decode Disaggregation logic (TaiChi / DepthPivot)
        disagg_triggered = False
        kv_transfer_ms = 0.0
        disagg_queue_ms = 0.0
        if disagg_mode == "unconditional":
            disagg_triggered = True
        elif disagg_mode == "conditional":
            # `llm-d` disagg-profile-handler only offloads long cold prefills
            disagg_triggered = uncached_tokens >= disagg_threshold_tokens

        if disagg_triggered:
            # Commodity cloud VPC TCP transfer tax (no InfiniBand/RoCE RDMA)
            kv_transfer_ms = (
                non_rdma_tcp_base_ms
                + (prompt_tokens / 1000.0) * non_rdma_tcp_per_1k_tok_ms
            )
            # Splitting a 4-GPU pool into 2P+2D doubles prefill-side arrival load
            disagg_queue_ms = (
                queue_wait_ms * 0.45 + 6.0 * (decode_pool_kv_penalty - 1.0)
            )

        # Decode ITL/TPOT: colocation suffers slight prefill-interference jitter on long cold prompts
        interference_itl_ms = 0.0 if disagg_triggered else (uncached_tokens / 4096.0) * 2.4
        tpot_ms = self.config.decode_tpot_ms + interference_itl_ms

        gpu_ttft_ms = prefill_compute_ms + queue_wait_ms + kv_transfer_ms + disagg_queue_ms
        decode_total_ms = output_tokens * tpot_ms

        # Update Prometheus-style counters
        self.metrics.requests_total += 1
        self.metrics.prefix_cache_queries_total += total_blocks
        self.metrics.prefix_cache_hits_total += matched_blocks
        self.metrics.cached_tokens_reused_total += cached_tokens
        self.metrics.redundant_prefill_tokens_total += uncached_tokens
        self.metrics.kv_evictions_total += evicted_now
        self.metrics.total_prefill_gpu_ms += prefill_compute_ms + queue_wait_ms
        self.metrics.total_decode_gpu_ms += decode_total_ms

        return {
            "replica_id": self.config.replica_id,
            "prompt_tokens": prompt_tokens,
            "cached_tokens": cached_tokens,
            "uncached_tokens": uncached_tokens,
            "prefix_hit_ratio": round(hit_ratio, 4),
            "kv_cache_usage_perc": round(self.kv_cache_usage_perc, 4),
            "evicted_blocks": evicted_now,
            "prefill_compute_ms": round(prefill_compute_ms, 3),
            "queue_wait_ms": round(queue_wait_ms, 3),
            "kv_transfer_ms": round(kv_transfer_ms, 3),
            "disagg_triggered": disagg_triggered,
            "gpu_ttft_ms": round(gpu_ttft_ms, 3),
            "tpot_ms": round(tpot_ms, 3),
            "output_tokens": output_tokens,
            "decode_total_ms": round(decode_total_ms, 3),
        }

    def snapshot_telemetry(self) -> dict[str, Any]:
        """Export live replica state consumed by `llm-d` EPP precise indexer."""
        return {
            "replica_id": self.config.replica_id,
            "base_url": self.base_url,
            "block_size": self.config.block_size,
            "hash_seed": self.config.hash_seed,
            "kv_cache_usage_perc": round(self.kv_cache_usage_perc, 4),
            "in_flight_requests": self.metrics.in_flight_requests,
            "queue_depth_ema": round(self.metrics.queue_depth_ema, 3),
            "requests_total": self.metrics.requests_total,
            "prefix_cache_hits_total": self.metrics.prefix_cache_hits_total,
            "prefix_cache_queries_total": self.metrics.prefix_cache_queries_total,
            "kv_evictions_total": self.metrics.kv_evictions_total,
            "total_prefill_gpu_ms": round(self.metrics.total_prefill_gpu_ms, 2),
            "total_decode_gpu_ms": round(self.metrics.total_decode_gpu_ms, 2),
        }

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        """Minimal HTTP/1.1 connection handler supporting keep-alive over loopback."""
        try:
            while True:
                request_line = await reader.readline()
                if not request_line:
                    break
                parts = request_line.decode("latin1").strip().split(" ")
                if len(parts) < 2:
                    break
                method, path = parts[0], parts[1]

                headers: dict[str, str] = {}
                while True:
                    line = await reader.readline()
                    if not line or line in (b"\r\n", b"\n"):
                        break
                    if b":" in line:
                        k, v = line.decode("latin1").split(":", 1)
                        headers[k.strip().lower()] = v.strip()

                content_length = int(headers.get("content-length", "0"))
                body = await reader.readexactly(content_length) if content_length > 0 else b""

                if path == "/v1/mock-instant":
                    # Instant mock upstream for Track 1A proxy overhead isolation (Lin Sun pattern)
                    resp_bytes = json.dumps(
                        {"ok": True, "replica_id": self.config.replica_id}
                    ).encode("utf-8")
                    extra_hdrs = {
                        "x-vllm-replica-id": self.config.replica_id,
                        "x-mock-upstream": "instant",
                    }
                    await self._write_response(writer, 200, "application/json", resp_bytes, extra_hdrs)
                elif path == "/metrics":
                    resp_bytes = json.dumps(self.snapshot_telemetry()).encode("utf-8")
                    await self._write_response(writer, 200, "application/json", resp_bytes, {})
                elif path == "/v1/chat/completions" and method == "POST":
                    self.metrics.in_flight_requests += 1
                    try:
                        payload = json.loads(body.decode("utf-8"))
                        disagg_mode = headers.get("x-disagg-mode", "none")
                        disagg_threshold = int(headers.get("x-disagg-threshold", "4096"))
                        tcp_base = float(headers.get("x-non-rdma-base-ms", "8.5"))
                        tcp_per_1k = float(headers.get("x-non-rdma-per-1k-ms", "1.65"))
                        pool_pen = float(headers.get("x-decode-pool-penalty", "1.0"))

                        result = self.evaluate_prefix_and_update_kv(
                            payload,
                            disagg_mode=disagg_mode,
                            disagg_threshold_tokens=disagg_threshold,
                            non_rdma_tcp_base_ms=tcp_base,
                            non_rdma_tcp_per_1k_tok_ms=tcp_per_1k,
                            decode_pool_kv_penalty=pool_pen,
                        )
                        # Emit genuine Server-Sent Events (SSE) framing like vLLM streaming
                        sse_payload = (
                            f"data: {json.dumps({'object': 'chat.completion.chunk', 'telemetry': result})}\n\n"
                            "data: [DONE]\n\n"
                        ).encode("utf-8")
                        extra_hdrs = {
                            "x-vllm-replica-id": self.config.replica_id,
                            "x-prefix-hit-ratio": f"{result['prefix_hit_ratio']:.4f}",
                            "x-kv-cache-usage-perc": f"{result['kv_cache_usage_perc']:.4f}",
                            "x-vllm-block-size": str(self.config.block_size),
                        }
                        await self._write_response(
                            writer, 200, "text/event-stream", sse_payload, extra_hdrs
                        )
                    finally:
                        self.metrics.in_flight_requests = max(0, self.metrics.in_flight_requests - 1)
                else:
                    await self._write_response(writer, 404, "application/json", b'{"error":"not_found"}', {})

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

    @staticmethod
    async def _write_response(
        writer: asyncio.StreamWriter,
        status: int,
        content_type: str,
        body: bytes,
        extra_headers: dict[str, str],
    ) -> None:
        reason = "OK" if status == 200 else "Not Found"
        lines = [
            f"HTTP/1.1 {status} {reason}",
            f"Content-Type: {content_type}",
            f"Content-Length: {len(body)}",
            "Connection: keep-alive",
        ]
        for k, v in extra_headers.items():
            lines.append(f"{k}: {v}")
        header_blob = ("\r\n".join(lines) + "\r\n\r\n").encode("latin1")
        writer.write(header_blob + body)
        await writer.drain()

    async def start(self) -> None:
        """Bind to an ephemeral localhost TCP port and begin serving."""
        self._server = await asyncio.start_server(self._handle_client, self.host, 0)
        sock = self._server.sockets[0]
        self.port = sock.getsockname()[1]

    async def stop(self) -> None:
        """Gracefully close listener socket."""
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None


class MockVLLMCluster:
    """Manages a pool of 4 live local prefix-aware mock vLLM HTTP replicas."""

    def __init__(
        self,
        num_replicas: int = 4,
        *,
        max_kv_blocks: int = 3900,
        block_size: int = DEFAULT_BLOCK_SIZE,
        hash_seed: str = DEFAULT_HASH_SEED,
    ) -> None:
        self.replicas: list[MockVLLMReplicaServer] = [
            MockVLLMReplicaServer(
                ReplicaConfig(
                    replica_id=f"vllm-l4-pod-{i}",
                    max_kv_blocks=max_kv_blocks,
                    block_size=block_size,
                    hash_seed=hash_seed,
                )
            )
            for i in range(num_replicas)
        ]

    async def start(self) -> None:
        """Start all mock vLLM replica servers concurrently."""
        await asyncio.gather(*(r.start() for r in self.replicas))

    async def stop(self) -> None:
        """Stop all mock vLLM replica servers concurrently."""
        await asyncio.gather(*(r.stop() for r in self.replicas))

    def reset_all(self) -> None:
        """Clear all replica KV caches and metrics before a new benchmark pass."""
        for r in self.replicas:
            r.reset_state()

    def set_replica_skew(
        self, replica_idx: int, *, block_size: int | None = None, hash_seed: str | None = None
    ) -> None:
        """Perturb a single replica's hash config to reproduce silent prefix misses."""
        cfg = self.replicas[replica_idx].config
        if block_size is not None:
            cfg.block_size = block_size
        if hash_seed is not None:
            cfg.hash_seed = hash_seed

    def cluster_summary(self) -> dict[str, Any]:
        """Aggregate cluster-wide cache hits, evictions, and GPU compute times."""
        total_queries = sum(r.metrics.prefix_cache_queries_total for r in self.replicas)
        total_hits = sum(r.metrics.prefix_cache_hits_total for r in self.replicas)
        total_cached_tok = sum(r.metrics.cached_tokens_reused_total for r in self.replicas)
        total_uncached_tok = sum(r.metrics.redundant_prefill_tokens_total for r in self.replicas)
        return {
            "replicas": [r.snapshot_telemetry() for r in self.replicas],
            "cluster_prefix_hit_rate": round(total_hits / max(1, total_queries), 4),
            "total_cached_tokens_reused": total_cached_tok,
            "total_uncached_prefill_tokens": total_uncached_tok,
            "total_kv_evictions": sum(r.metrics.kv_evictions_total for r in self.replicas),
            "total_prefill_gpu_sec": round(
                sum(r.metrics.total_prefill_gpu_ms for r in self.replicas) / 1000.0, 3
            ),
            "total_decode_gpu_sec": round(
                sum(r.metrics.total_decode_gpu_ms for r in self.replicas) / 1000.0, 3
            ),
        }
