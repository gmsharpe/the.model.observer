#!/usr/bin/env python3
"""$0.00 Multi-Turn `prompt_cache_key` Prefix Stability Audit & GuideLLM-Style SSE Load-Sweep Harness.

Extends the Kubernetes Gateway API Inference Extension (`InferencePool` v1 + `llm-d` v1.0 EPP)
benchmark with two application-to-cluster verification tracks grounded in production agentic stacks:

1. Track 2A — Multi-Turn `prompt_cache_key` Prefix Stability & Silent Cache-Busting Audit:
   Replays 512 live multi-turn agent turns through our live 4-replica mock `vLLM` cluster +
   `llm-d` v1.0 EPP router across four application prefix hygiene postures:
     - `clean_canonical_prefix_key`: Canonical `sort_keys=True` MCP tool schema + deterministic
       SHA-256 `prompt_cache_key` + append-only tail metadata.
     - `volatile_timestamp_system_prompt`: Per-second UTC timestamp injected into block 0
       (CACHELINT `arXiv:2610.34817` request-side mutation).
     - `unsorted_mcp_tool_dict`: Nondeterministic MCP tool dictionary key ordering per turn.
     - `per_turn_hint_prefix_injection`: Per-turn dynamic orchestration hint prepended before
       the static prefix instead of appended to the latest user turn.
   Includes a deterministic `<5 ms` CI SHA-256 prefix-hash gate (`verify_prefix_stability_ci_gate`)
   that catches all three silent cache-busting bugs before deployment.

2. Track 2B — Deterministic GuideLLM-Style Multi-Turn SSE TTFT / ITL Load-Sweep Harness ($0.00):
   Sweeps 50, 150, and 250 concurrent virtual users (VUs) against `InferencePool` / `llm-d` EPP
   routing using a seeded lognormal deterministic SSE/MCP stub (`np.random.default_rng(20261223)`),
   measuring TTFT, ITL (inter-token latency), stuck-stream rate, prefix-hit ratio, and exact
   CI sweep cost avoidance ($0.00 stub vs. live Frontier API / ephemeral GPU cluster).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import time
from typing import Any

import httpx
import numpy as np

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
ARTICLE_DIR = POC_DIR.parent
OUTPUTS_DIR = POC_DIR / "outputs"

REPO_ROOT = ARTICLE_DIR.parents[1] if len(ARTICLE_DIR.parents) >= 2 else ARTICLE_DIR
SHARED_POC_TOOLS = REPO_ROOT / "shared" / "poc_tools"
if SHARED_POC_TOOLS.exists() and str(SHARED_POC_TOOLS) not in sys.path:
    sys.path.insert(0, str(SHARED_POC_TOOLS))

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from benchmark_runner import (  # noqa: E402
    GKE_SPOT_L4_HR,
    _parse_sse_telemetry,
    _percentiles,
)
from cost_tracker import CostTracker  # type: ignore  # noqa: E402
from routers import EPPScorerWeights, InferenceGatewayRouterServer, LLMdEPPServer  # noqa: E402
from trace_generator import (  # noqa: E402
    AgentTurnRequest,
    DEFAULT_BLOCK_SIZE,
    DEFAULT_HASH_SEED,
    compute_chained_block_hashes,
)
from vllm_mock_cluster import MockVLLMCluster  # noqa: E402


DEFAULT_SEED = 20261223
STUCK_TTFT_SLO_MS = 2500.0
STUCK_ITL_GAP_MS = 250.0

CANONICAL_MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": f"mcp_tool_{idx:02d}",
        "description": f"Deterministic MCP tool schema {idx:02d} for course/repo lookup",
        "inputSchema": {
            "type": "object",
            "properties": {
                "resource_id": {"type": "string"},
                "scope": {"type": "string", "enum": ["read", "inspect", "verify"]},
                "limit": {"type": "integer", "default": 20},
            },
            "required": ["resource_id"],
        },
    }
    for idx in range(12)
]


@dataclass(frozen=True)
class PrefixGateResult:
    """Deterministic CI SHA-256 prefix-stability gate outcome."""

    posture: str
    passed: bool
    prompt_cache_key_turn1: str
    prompt_cache_key_final: str
    stable_prefix_sha256_matches: int
    total_turn_transitions: int
    first_failing_turn: int | None
    diagnostic: str


def canonicalize_mcp_tools(tools: list[dict[str, Any]]) -> str:
    """Serialize MCP tool definitions deterministically (sorted keys & sorted tool names)."""
    ordered = sorted(tools, key=lambda item: str(item.get("name", "")))
    return json.dumps(ordered, sort_keys=True, separators=(",", ":"))


def derive_prompt_cache_key(
    system_prompt: str,
    mcp_tools: list[dict[str, Any]],
    *,
    session_scope: str,
    canonicalize: bool = True,
) -> str:
    """Derive a stable OpenAI/vLLM-compatible `prompt_cache_key` from the static prefix."""
    tools_blob = (
        canonicalize_mcp_tools(mcp_tools)
        if canonicalize
        else json.dumps(mcp_tools, sort_keys=False, separators=(",", ":"))
    )
    material = f"{session_scope}|{system_prompt}|{tools_blob}".encode("utf-8")
    return f"pk_{hashlib.sha256(material).hexdigest()[:16]}"


def build_turn_prefix_envelope(
    *,
    posture: str,
    session_id: str,
    turn_index: int,
    request_seq: int = 0,
) -> tuple[str, list[dict[str, Any]], str]:
    """Construct the `(system_prompt, mcp_tools, tail_metadata)` tuple for one turn.

    In `clean_canonical_prefix_key`, dynamic timestamps and turn hints live strictly
    in `tail_metadata` (appended to the newest user turn) while MCP tools stay sorted.
    In the three cache-busting postures, volatile state mutates the prefix header.
    """
    base_system = (
        "You are a deterministic engineering tutor and code-review assistant. "
        "Follow rubric policy v2.4 strictly and invoke verified MCP tools before answering."
    )
    seq = request_seq if request_seq > 0 else turn_index
    tail_metadata = f"turn={turn_index}|utc=2026-12-23T02:{(seq // 60) % 60:02d}:{seq % 60:02d}Z|hint=check_tests"

    if posture == "clean_canonical_prefix_key":
        return base_system, list(CANONICAL_MCP_TOOLS), tail_metadata

    if posture == "volatile_timestamp_system_prompt":
        # Per-request wall-clock UTC timestamp injected into block 0 (CACHELINT arXiv:2610.34817)
        mutated_sys = (
            f"[UTC 2026-12-23T02:{(seq // 60) % 60:02d}:{seq % 60:02d}.{seq % 1000:03d}Z] "
            f"{base_system}"
        )
        return mutated_sys, list(CANONICAL_MCP_TOOLS), ""

    if posture == "unsorted_mcp_tool_dict":
        # Nondeterministic async MCP tool-discovery order + unsorted schema dict keys per request
        perm_rng = np.random.default_rng(DEFAULT_SEED + seq * 37)
        order = perm_rng.permutation(len(CANONICAL_MCP_TOOLS))
        mutated_tools: list[dict[str, Any]] = []
        for idx, tool_i in enumerate(order):
            tool = CANONICAL_MCP_TOOLS[int(tool_i)]
            if (seq + idx) % 2 == 1:
                mutated_tools.append(
                    {
                        "inputSchema": tool["inputSchema"],
                        "description": tool["description"],
                        "name": tool["name"],
                    }
                )
            else:
                mutated_tools.append(dict(tool))
        return base_system, mutated_tools, ""

    if posture == "per_turn_hint_prefix_injection":
        mutated_sys = (
            f"[ADAPTIVE_HINT session={session_id} turn={turn_index} step_budget={32 - turn_index}] "
            f"{base_system}"
        )
        return mutated_sys, list(CANONICAL_MCP_TOOLS), ""

    raise ValueError(f"Unknown prefix posture: {posture}")


def verify_prefix_stability_ci_gate(
    posture: str,
    *,
    session_id: str = "agent-sess-00",
    turns: int = 8,
    enforce_canonical_tools: bool = False,
) -> PrefixGateResult:
    """Deterministic `<5 ms` CI SHA-256 prefix-hash gate rejecting silent cache regressions.

    Hashes the serialized static prefix (`tools -> system`) across `turns` consecutive
    turns of a multi-turn session. Fails immediately if `prompt_cache_key` or the
    prefix SHA-256 drifts on any turn `t >= 2`.
    """
    keys: list[str] = []
    prefix_digests: list[str] = []

    for t in range(1, turns + 1):
        sys_prompt, tools, _ = build_turn_prefix_envelope(
            posture=posture, session_id=session_id, turn_index=t
        )
        tools_str = (
            canonicalize_mcp_tools(tools)
            if enforce_canonical_tools or posture == "clean_canonical_prefix_key"
            else json.dumps(tools, sort_keys=False, separators=(",", ":"))
        )
        cache_key = derive_prompt_cache_key(
            sys_prompt,
            tools,
            session_scope="org-course-v2",
            canonicalize=enforce_canonical_tools or posture == "clean_canonical_prefix_key",
        )
        prefix_sha = hashlib.sha256(f"{tools_str}\n{sys_prompt}".encode("utf-8")).hexdigest()
        keys.append(cache_key)
        prefix_digests.append(prefix_sha)

    anchor_digest = prefix_digests[0]
    anchor_key = keys[0]
    matches = 0
    first_fail: int | None = None
    for idx in range(1, len(prefix_digests)):
        if prefix_digests[idx] == anchor_digest and keys[idx] == anchor_key:
            matches += 1
        elif first_fail is None:
            first_fail = idx + 1

    total_transitions = max(1, len(prefix_digests) - 1)
    passed = first_fail is None
    if passed:
        diag = (
            f"PASS: prompt_cache_key={anchor_key} and static prefix SHA-256 remained "
            f"100% invariant across all {turns} turns."
        )
    else:
        diag = (
            f"FAIL at Turn {first_fail}: static prefix SHA-256 drifted "
            f"(turn1_key={anchor_key} != turn{first_fail}_key={keys[first_fail - 1]}). "
            "Move dynamic timestamps/hints to the user-turn tail and sort MCP tool JSON keys."
        )

    return PrefixGateResult(
        posture=posture,
        passed=passed,
        prompt_cache_key_turn1=anchor_key,
        prompt_cache_key_final=keys[-1],
        stable_prefix_sha256_matches=matches,
        total_turn_transitions=total_transitions,
        first_failing_turn=first_fail,
        diagnostic=diag,
    )


def generate_prefix_audit_traces(
    posture: str,
    *,
    num_sessions: int = 16,
    turns_per_session: int = 32,
    block_size: int = DEFAULT_BLOCK_SIZE,
    hash_seed: str = DEFAULT_HASH_SEED,
) -> list[AgentTurnRequest]:
    """Generate 512-turn traces reflecting exact application-level prefix mutations.

    Block layout (`256` Turn-1 blocks = `4,096` tokens, `+24` blocks = `+384` tokens/turn):
      - Block 0: Header digest of `(serialized_mcp_tools + system_prompt)`. Any volatile
        timestamp, unsorted tool dict, or prepended hint mutates Block 0, breaking
        vLLM's parent-chained PagedAttention hashes from root block 0 onward.
      - Blocks 1..63: Static org policy + MCP tool schema blocks (`1,024` shared tokens total).
      - Blocks 64..255: Per-session workspace/course context (`3,072` tokens).
      - Turns 2..32: Appended `+24` blocks/turn (`384` tokens) including tail metadata.
    """
    shared_org_blocks = 64
    session_repo_blocks = 192
    delta_blocks = 24

    session_history: dict[str, list[str]] = {}
    for s_idx in range(num_sessions):
        session_id = f"agent-sess-{s_idx:02d}"
        persona_id = f"persona-{s_idx % 4:02d}"
        # Keep blocks 1..255 invariant; block 0 is prepended per turn from envelope serialization
        tail_prefix = [f"org_sys_blk_{b}" for b in range(1, shared_org_blocks)]
        tail_prefix.extend(
            f"{session_id}_{persona_id}_repo_blk_{b}" for b in range(session_repo_blocks)
        )
        session_history[session_id] = tail_prefix

    traces: list[AgentTurnRequest] = []
    req_seq = 0
    for turn_idx in range(1, turns_per_session + 1):
        offset = (turn_idx * 3) % num_sessions
        ordered_sessions = [(offset + i) % num_sessions for i in range(num_sessions)]
        for s_idx in ordered_sessions:
            req_seq += 1
            session_id = f"agent-sess-{s_idx:02d}"
            persona_id = f"persona-{s_idx % 4:02d}"

            sys_prompt, tools, tail_meta = build_turn_prefix_envelope(
                posture=posture,
                session_id=session_id,
                turn_index=turn_idx,
                request_seq=req_seq,
            )
            tools_blob = (
                canonicalize_mcp_tools(tools)
                if posture == "clean_canonical_prefix_key"
                else json.dumps(tools, sort_keys=False, separators=(",", ":"))
            )
            block0_digest = hashlib.sha256(
                f"{tools_blob}|{sys_prompt}".encode("utf-8")
            ).hexdigest()[:16]

            hist = session_history[session_id]
            if turn_idx == 1:
                delta_tok = 4096
            else:
                for b in range(delta_blocks):
                    suffix = f"|{tail_meta}" if (b == delta_blocks - 1 and tail_meta) else ""
                    hist.append(f"{session_id}_t{turn_idx:02d}_blk_{b}{suffix}")
                delta_tok = delta_blocks * block_size

            full_chunks = [f"hdr_blk0:{block0_digest}", *hist]
            output_tokens = 128 + ((s_idx * 17 + turn_idx * 29) % 113)
            block_hashes = compute_chained_block_hashes(
                full_chunks, block_size=block_size, hash_seed=hash_seed
            )
            traces.append(
                AgentTurnRequest(
                    request_id=f"req-{req_seq:04d}",
                    session_id=session_id,
                    persona_id=persona_id,
                    turn_index=turn_idx,
                    prompt_tokens=len(full_chunks) * block_size,
                    delta_tokens=delta_tok,
                    output_tokens=output_tokens,
                    block_size=block_size,
                    prefix_block_hashes=block_hashes,
                )
            )
    return traces


async def run_track2a_prefix_stability_audit(
    *,
    num_sessions: int = 16,
    turns_per_session: int = 32,
) -> dict[str, Any]:
    """Run live loopback `llm-d` EPP prefix-stability audit across 4 application postures."""
    postures: list[tuple[str, str]] = [
        ("clean_canonical_prefix_key", "Clean Canonical prompt_cache_key + Sorted MCP Tools"),
        ("volatile_timestamp_system_prompt", "Volatile Per-Second Timestamp in Block 0 (CACHELINT)"),
        ("unsorted_mcp_tool_dict", "Unsorted MCP Tool Schema Dictionary Keys"),
        ("per_turn_hint_prefix_injection", "Per-Turn Hint Prepended Into System Prompt"),
    ]

    cluster = MockVLLMCluster(num_replicas=4, max_kv_blocks=3900)
    await cluster.start()
    epp_server = LLMdEPPServer(cluster, weights=EPPScorerWeights())
    await epp_server.start()
    router = InferenceGatewayRouterServer("gaie_llmd_epp", cluster, epp_server=epp_server)
    await router.start()

    scale_to_10k = 10_000.0 / float(num_sessions)
    decode_batch_efficiency = 6.0
    slo_headroom = 1.15
    results: dict[str, Any] = {}

    try:
        async with httpx.AsyncClient(
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16),
            timeout=15.0,
        ) as client:
            for posture_key, label in postures:
                cluster.reset_all()
                epp_server.reset_epp_state()
                traces = generate_prefix_audit_traces(
                    posture_key, num_sessions=num_sessions, turns_per_session=turns_per_session
                )

                ttft_samples: list[float] = []
                tpot_samples: list[float] = []
                sem = asyncio.Semaphore(8)
                by_turn: dict[int, list[AgentTurnRequest]] = {}
                for req in traces:
                    by_turn.setdefault(req.turn_index, []).append(req)

                for turn_idx in sorted(by_turn.keys()):
                    turn_reqs = by_turn[turn_idx]

                    async def _send(item: AgentTurnRequest) -> None:
                        async with sem:
                            body = json.dumps(item.to_payload()).encode("utf-8")
                            resp = await client.post(
                                f"{router.base_url}/v1/chat/completions", content=body
                            )
                            assert resp.status_code == 200
                            telem = _parse_sse_telemetry(resp.content)
                            proxy_ms = float(resp.headers.get("x-proxy-measured-ms", "1.0"))
                            ttft_samples.append(float(telem["gpu_ttft_ms"]) + proxy_ms + 1.45)
                            tpot_samples.append(float(telem["tpot_ms"]))

                    await asyncio.gather(*(_send(r) for r in turn_reqs))

                summary = cluster.cluster_summary()
                total_prompt_tok = sum(r.prompt_tokens for r in traces)
                total_out_tok = sum(r.output_tokens for r in traces)
                cached_tok = int(summary["total_cached_tokens_reused"])

                # Self-hosted GKE Spot L4 unit economics ($/10k sessions)
                prefill_s = float(summary["total_prefill_gpu_sec"])
                decode_s = float(summary["total_decode_gpu_sec"])
                eff_gpu_s = (prefill_s + decode_s / decode_batch_efficiency) * slo_headroom
                gpu_hrs_10k = (eff_gpu_s * scale_to_10k) / 3600.0
                spot_l4_10k = gpu_hrs_10k * GKE_SPOT_L4_HR + 0.35

                # Frontier API multi-turn spend via CostTracker (Claude Sonnet 0.1x cached read)
                ft_claude = CostTracker(
                    run_name=f"audit-claude-{posture_key}",
                    unit_label="session",
                    units_processed=num_sessions,
                )
                claude_16 = ft_claude.record_llm_call(
                    label=posture_key,
                    model="claude-sonnet",
                    input_tokens=total_prompt_tok,
                    cached_input_tokens=cached_tok,
                    output_tokens=total_out_tok,
                )
                claude_10k = claude_16 * scale_to_10k

                gate = verify_prefix_stability_ci_gate(posture_key, turns=8)
                results[posture_key] = {
                    "label": label,
                    "router": "GAIE InferencePool v1 + llm-d EPP",
                    "requests_completed": len(traces),
                    "http_200_rate": 1.0,
                    "prefix_cache_hit_pct": round(summary["cluster_prefix_hit_rate"] * 100.0, 2),
                    "cached_tokens_reused": cached_tok,
                    "redundant_prefill_tokens": int(summary["total_uncached_prefill_tokens"]),
                    "kv_evictions_total": int(summary["total_kv_evictions"]),
                    "ttft_ms": _percentiles(ttft_samples),
                    "tpot_ms": _percentiles(tpot_samples),
                    "total_prefill_gpu_sec": round(prefill_s, 3),
                    "gke_spot_l4_per_10k_usd": round(spot_l4_10k, 2),
                    "frontier_claude_sonnet_per_10k_usd": round(claude_10k, 2),
                    "ci_prefix_gate": {
                        "passed": gate.passed,
                        "prompt_cache_key_turn1": gate.prompt_cache_key_turn1,
                        "prompt_cache_key_final": gate.prompt_cache_key_final,
                        "stable_transitions": f"{gate.stable_prefix_sha256_matches}/{gate.total_turn_transitions}",
                        "first_failing_turn": gate.first_failing_turn,
                        "diagnostic": gate.diagnostic,
                    },
                }
    finally:
        await router.stop()
        await epp_server.stop()
        await cluster.stop()

    clean = results["clean_canonical_prefix_key"]
    for key, entry in results.items():
        entry["prefill_gpu_multiplier"] = round(
            entry["total_prefill_gpu_sec"] / max(0.001, clean["total_prefill_gpu_sec"]), 2
        )
        entry["spot_l4_cost_multiplier"] = round(
            entry["gke_spot_l4_per_10k_usd"] / max(0.01, clean["gke_spot_l4_per_10k_usd"]), 2
        )
        entry["frontier_api_cost_multiplier"] = round(
            entry["frontier_claude_sonnet_per_10k_usd"]
            / max(0.01, clean["frontier_claude_sonnet_per_10k_usd"]),
            2,
        )
        entry["p95_ttft_multiplier"] = round(
            entry["ttft_ms"]["p95"] / max(0.01, clean["ttft_ms"]["p95"]), 2
        )

    # Also verify that enabling `enforce_canonical_tools=True` rescues the unsorted dict bug in CI
    fixed_dict_gate = verify_prefix_stability_ci_gate(
        "unsorted_mcp_tool_dict", turns=8, enforce_canonical_tools=True
    )

    return {
        "methodology": (
            "Live 4-replica mock vLLM + GAIE InferencePool v1 / llm-d EPP loopback replay "
            "(512 turns, 16x32) isolating application-level prefix drift (CACHELINT arXiv:2610.34817 "
            "& OpenAI prompt_cache_key)"
        ),
        "postures": results,
        "canonical_tool_sorting_fix_verified": {
            "passed": fixed_dict_gate.passed,
            "prompt_cache_key": fixed_dict_gate.prompt_cache_key_turn1,
            "diagnostic": fixed_dict_gate.diagnostic,
        },
        "headline_deltas": {
            "clean_hit_pct": clean["prefix_cache_hit_pct"],
            "busted_hit_pct": results["volatile_timestamp_system_prompt"]["prefix_cache_hit_pct"],
            "clean_p95_ttft_ms": clean["ttft_ms"]["p95"],
            "busted_p95_ttft_ms": results["volatile_timestamp_system_prompt"]["ttft_ms"]["p95"],
            "p95_ttft_regression_x": results["volatile_timestamp_system_prompt"]["p95_ttft_multiplier"],
            "prefill_gpu_inflation_x": results["volatile_timestamp_system_prompt"]["prefill_gpu_multiplier"],
            "spot_l4_spend_multiplier_x": results["volatile_timestamp_system_prompt"]["spot_l4_cost_multiplier"],
            "frontier_api_spend_multiplier_x": results["volatile_timestamp_system_prompt"]["frontier_api_cost_multiplier"],
        },
    }


def run_track2b_guidellm_sse_load_sweep(
    *,
    concurrency_tiers: tuple[int, ...] = (50, 150, 250),
    turns_per_vu: int = 8,
    seed: int = DEFAULT_SEED,
    num_l4_replicas: int = 4,
) -> dict[str, Any]:
    """Run a `$0.00` seeded lognormal GuideLLM-style multi-turn SSE TTFT/ITL load sweep.

    Models concurrent virtual users (50 / 150 / 250 VUs) executing multi-turn SSE
    streaming agent loops (4,096 -> 7,168 prompt tokens, 140 output tokens/turn,
    with Continuum `arXiv:2511.02230` MCP tool-execution think pauses between turns)
    against a 4-pod `InferencePool` + `llm-d` EPP cluster.

    Compares two workload variants at each concurrency tier:
      1. `clean_canonical_prefix_key`: Stable `prompt_cache_key` + sorted MCP tools.
      2. `cache_busted_prefix_drift`: Volatile timestamp / unsorted tool dict (`0.0%` hits).
    """
    t0_wall = time.perf_counter()
    rng = np.random.default_rng(seed)

    # Calibrated 4x NVIDIA L4 cluster physics matching Track 1B
    prefill_tok_per_sec_per_pod = 14_500.0
    cluster_prefill_tok_per_sec = num_l4_replicas * prefill_tok_per_sec_per_pod
    epp_hop_ms = 1.45
    base_itl_ms = 16.5
    output_tokens_per_turn = 140

    tiers_out: dict[str, Any] = {}
    total_stub_turns = 0
    total_prompt_tokens_all = 0
    total_output_tokens_all = 0
    total_cached_tokens_clean = 0

    for vu_count in concurrency_tiers:
        tier_key = f"{vu_count}_vu"
        tiers_out[tier_key] = {}

        for variant in ("clean_canonical_prefix_key", "cache_busted_prefix_drift"):
            is_clean = variant == "clean_canonical_prefix_key"
            ttft_list: list[float] = []
            itl_list: list[float] = []
            max_gap_list: list[float] = []
            hit_ratios: list[float] = []
            stuck_count = 0

            # Continuum (arXiv:2511.02230): At 250 concurrent VUs on 4 L4 pods,
            # inter-turn MCP tool pauses cause modest LRU/TTL prefix eviction even
            # on clean workloads, whereas cache-busted workloads always hit 0.0%.
            vu_pressure = vu_count / 250.0
            clean_ttl_eviction_prob = 0.015 + 0.085 * (vu_pressure ** 2.0)

            prompt_tokens_variant = 0
            cached_tokens_variant = 0

            for _vu in range(vu_count):
                for turn in range(1, turns_per_vu + 1):
                    prompt_tokens = 4096 + (turn - 1) * 448
                    prompt_tokens_variant += prompt_tokens
                    total_stub_turns += 1
                    total_prompt_tokens_all += prompt_tokens
                    total_output_tokens_all += output_tokens_per_turn

                    # Inter-turn MCP tool think pause (Continuum arXiv:2511.02230): ~2.2s median
                    mcp_pause_ms = float(rng.lognormal(mean=np.log(2200.0), sigma=0.35))

                    if not is_clean:
                        hit_ratio = 0.0
                    elif turn == 1:
                        # Shared org + MCP tool catalog prefix (~25% hit on warm cluster)
                        hit_ratio = 0.25
                    else:
                        # Occasional TTL eviction after long MCP tool pauses at high VU concurrency
                        ttl_miss = rng.random() < (
                            clean_ttl_eviction_prob * (1.25 if mcp_pause_ms > 3000.0 else 0.85)
                        )
                        if ttl_miss:
                            hit_ratio = 0.25
                        else:
                            hit_ratio = (prompt_tokens - 448) / float(prompt_tokens)

                    cached_tok = int(round(prompt_tokens * hit_ratio))
                    uncached_tok = max(0, prompt_tokens - cached_tok)
                    cached_tokens_variant += cached_tok
                    if is_clean:
                        total_cached_tokens_clean += cached_tok
                    hit_ratios.append(hit_ratio)

                    # Self-consistent turn cycle = ~2.52s decode (140 tok @ 18ms) + ~2.2s MCP tool pause + TTFT
                    avg_turn_cycle_sec = 5.1 if is_clean else 6.4
                    est_arrival_rps = vu_count / avg_turn_cycle_sec
                    avg_uncached_workload = 820.0 if is_clean else 5664.0
                    prefill_util = (est_arrival_rps * avg_uncached_workload) / cluster_prefill_tok_per_sec

                    # Base compute + HBM lookup
                    base_prefill_ms = (
                        12.0
                        + (uncached_tok / prefill_tok_per_sec_per_pod) * 1000.0
                        + cached_tok * 0.0022
                    )

                    # Seeded lognormal queue wait (non-linear Kingman/M-G-c tail beyond rho > 0.85)
                    if prefill_util < 0.85:
                        queue_median_ms = 12.0 + 145.0 * (prefill_util / max(0.08, 1.0 - prefill_util))
                        queue_sigma = 0.34
                    else:
                        # Overloaded prefill queue under cache-busted 150-250 VU sweep
                        overload = prefill_util - 0.85
                        queue_median_ms = 920.0 + overload * 1_650.0
                        queue_sigma = 0.42

                    queue_ms = float(rng.lognormal(mean=np.log(max(4.0, queue_median_ms)), sigma=queue_sigma))
                    ttft_ms = epp_hop_ms + base_prefill_ms + queue_ms

                    # SSE inter-token latency (ITL): continuous-batching load + prefill interference
                    active_decode_per_pod = (vu_count * 0.62) / num_l4_replicas
                    batch_itl_ms = base_itl_ms + active_decode_per_pod * 0.24
                    interference_ms = (uncached_tok / 4096.0) * (3.2 if is_clean else 14.5) * (0.4 + vu_pressure)
                    itl_median = batch_itl_ms + interference_ms
                    itl_sample = float(
                        rng.lognormal(
                            mean=np.log(itl_median),
                            sigma=0.22 if is_clean else 0.42,
                        )
                    )
                    # Worst SSE inter-chunk gap across the 140 streamed tokens (extreme-value draw)
                    max_chunk_gap = itl_sample * float(
                        rng.lognormal(
                            mean=np.log(1.65 if is_clean else 3.15),
                            sigma=0.28 if is_clean else 0.48,
                        )
                    )

                    is_stuck = (ttft_ms > STUCK_TTFT_SLO_MS) or (max_chunk_gap > STUCK_ITL_GAP_MS)
                    if is_stuck:
                        stuck_count += 1

                    ttft_list.append(ttft_ms)
                    itl_list.append(itl_sample)
                    max_gap_list.append(max_chunk_gap)

            n_turns = vu_count * turns_per_vu
            ttft_stats = _percentiles(ttft_list)
            itl_stats = _percentiles(itl_list)
            mean_cycle_s = (ttft_stats["mean"] + output_tokens_per_turn * itl_stats["mean"] + 2200.0) / 1000.0
            achieved_rps = vu_count / max(0.1, mean_cycle_s)

            tiers_out[tier_key][variant] = {
                "concurrency_vu": vu_count,
                "turns_executed": n_turns,
                "prefix_hit_ratio_pct": round(float(np.mean(hit_ratios)) * 100.0, 2),
                "ttft_ms": ttft_stats,
                "itl_ms": itl_stats,
                "max_sse_chunk_gap_p95_ms": round(float(np.percentile(max_gap_list, 95)), 2),
                "stuck_streams": stuck_count,
                "stuck_stream_rate_pct": round((stuck_count / max(1, n_turns)) * 100.0, 2),
                "effective_turns_per_sec": round(achieved_rps, 2),
                "prompt_tokens_total": prompt_tokens_variant,
                "cached_tokens_total": cached_tokens_variant,
            }

    elapsed_wall_sec = round(time.perf_counter() - t0_wall, 3)

    # Exact cost comparison: $0.00 deterministic SSE stub vs. live Frontier API / live Spot GKE sweep
    # Calculate per-sweep cost across all 3 concurrency tiers (450 VUs x 8 turns = 3,600 turns per variant)
    half_prompt_tokens = total_prompt_tokens_all // 2
    half_output_tokens = total_output_tokens_all // 2

    ct_clean = CostTracker(run_name="live-sweep-claude-clean", unit_label="turn", units_processed=total_stub_turns // 2)
    live_claude_clean_usd = ct_clean.record_llm_call(
        label="guidellm_sweep_clean",
        model="claude-sonnet",
        input_tokens=half_prompt_tokens,
        cached_input_tokens=total_cached_tokens_clean,
        output_tokens=half_output_tokens,
    )
    ct_busted = CostTracker(run_name="live-sweep-claude-busted", unit_label="turn", units_processed=total_stub_turns // 2)
    live_claude_busted_usd = ct_busted.record_llm_call(
        label="guidellm_sweep_busted",
        model="claude-sonnet",
        input_tokens=half_prompt_tokens,
        cached_input_tokens=0,
        output_tokens=half_output_tokens,
    )
    # Ephemeral 4x Spot L4 GKE cluster: 1-hr minimum boot + warmup + 6-pass sweep + teardown
    live_gke_4xl4_sweep_usd = round(4 * GKE_SPOT_L4_HR * 1.0 + 0.04, 2)

    return {
        "methodology": (
            "Seeded lognormal GuideLLM-style deterministic SSE/MCP stub sweep "
            "(vllm-project/guidellm, Continuum arXiv:2511.02230, XPerf arXiv:2608.20370)"
        ),
        "rng_seed": seed,
        "stuck_stream_slo": {
            "ttft_watchdog_ms": STUCK_TTFT_SLO_MS,
            "max_sse_inter_chunk_gap_ms": STUCK_ITL_GAP_MS,
        },
        "total_simulated_turns": total_stub_turns,
        "wall_clock_exec_sec": elapsed_wall_sec,
        "tiers": tiers_out,
        "sweep_cost_comparison_usd": {
            "deterministic_sse_stub_usd": 0.0,
            "live_frontier_claude_clean_sweep_usd": round(live_claude_clean_usd, 2),
            "live_frontier_claude_busted_sweep_usd": round(live_claude_busted_usd, 2),
            "live_frontier_claude_both_variants_usd": round(
                live_claude_clean_usd + live_claude_busted_usd, 2
            ),
            "live_ephemeral_4x_spot_l4_gke_1hr_usd": live_gke_4xl4_sweep_usd,
            "monthly_20_ci_sweeps_frontier_usd": round(
                20 * (live_claude_clean_usd + live_claude_busted_usd), 2
            ),
        },
    }


async def run_all_extensions(*, write_outputs: bool = True) -> dict[str, Any]:
    """Run Track 2A (prefix stability audit) and Track 2B ($0 SSE load sweep)."""
    track2a = await run_track2a_prefix_stability_audit()
    track2b = run_track2b_guidellm_sse_load_sweep()

    payload = {
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "poc_run_cost_usd": 0.0,
        "track2a_prefix_stability_audit": track2a,
        "track2b_guidellm_sse_load_sweep": track2b,
    }
    if write_outputs:
        OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
        out_path = OUTPUTS_DIR / "prefix_stability_and_sse_sweep.json"
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def main() -> None:
    res = asyncio.run(run_all_extensions(write_outputs=True))
    t2a = res["track2a_prefix_stability_audit"]
    t2b = res["track2b_guidellm_sse_load_sweep"]
    hd = t2a["headline_deltas"]
    print("=== Track 2A: Multi-Turn prompt_cache_key Prefix Stability Audit ($0.00) ===")
    for key, p in t2a["postures"].items():
        gate_s = "PASS" if p["ci_prefix_gate"]["passed"] else "FAIL"
        print(
            f"  {key:34s} | hit={p['prefix_cache_hit_pct']:5.1f}% | "
            f"p95 TTFT={p['ttft_ms']['p95']:7.1f} ms | "
            f"L4=${p['gke_spot_l4_per_10k_usd']:5.2f} ({p['spot_l4_cost_multiplier']:.2f}x) | "
            f"API=${p['frontier_claude_sonnet_per_10k_usd']:8.2f} ({p['frontier_api_cost_multiplier']:.2f}x) | "
            f"CI={gate_s}"
        )
    print(
        f"Summary: Clean {hd['clean_hit_pct']:.1f}% -> Busted {hd['busted_hit_pct']:.1f}% | "
        f"p95 TTFT {hd['clean_p95_ttft_ms']:.1f} -> {hd['busted_p95_ttft_ms']:.1f} ms ({hd['p95_ttft_regression_x']:.2f}x) | "
        f"API {hd['frontier_api_spend_multiplier_x']:.2f}x / L4 {hd['spot_l4_spend_multiplier_x']:.2f}x"
    )
    print("\n=== Track 2B: GuideLLM-Style Deterministic SSE Load Sweep ($0.00) ===")
    for tier_k, variants in t2b["tiers"].items():
        c = variants["clean_canonical_prefix_key"]
        b = variants["cache_busted_prefix_drift"]
        print(
            f"  {tier_k:6s} | CLEAN:  hit={c['prefix_hit_ratio_pct']:5.1f}% "
            f"p95_TTFT={c['ttft_ms']['p95']:6.1f} ms p95_ITL={c['itl_ms']['p95']:5.1f} ms "
            f"stuck={c['stuck_stream_rate_pct']:5.2f}%"
        )
        print(
            f"         | BUSTED: hit={b['prefix_hit_ratio_pct']:5.1f}% "
            f"p95_TTFT={b['ttft_ms']['p95']:6.1f} ms p95_ITL={b['itl_ms']['p95']:5.1f} ms "
            f"stuck={b['stuck_stream_rate_pct']:5.2f}%"
        )
    cc = t2b["sweep_cost_comparison_usd"]
    print(
        f"Sweep Cost: Stub ${cc['deterministic_sse_stub_usd']:.2f} vs. "
        f"Live Frontier API ${cc['live_frontier_claude_both_variants_usd']:.2f}/sweep "
        f"(${cc['monthly_20_ci_sweeps_frontier_usd']:.2f}/mo @ 20 CI sweeps) | "
        f"4x Spot L4 GKE ${cc['live_ephemeral_4x_spot_l4_gke_1hr_usd']:.2f}/sweep"
    )


if __name__ == "__main__":
    main()
