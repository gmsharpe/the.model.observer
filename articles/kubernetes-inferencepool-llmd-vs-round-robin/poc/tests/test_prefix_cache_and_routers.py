#!/usr/bin/env python3
"""End-to-end verification tests for the 4-replica mock vLLM cluster, 5 routers,
Lin Sun dual-pass methodology, silent PYTHONHASHSEED skew, non-RDMA P/D ablation,
and unit economics calculations.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys

import pytest

POC_DIR = Path(__file__).resolve().parents[1]
APP_DIR = POC_DIR / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from benchmark_runner import (  # noqa: E402
    compute_unit_economics,
    run_all_benchmarks,
    run_track1b_disagg_ablation,
)
from routers import EPPScorerWeights, LLMdEPPServer  # noqa: E402
from trace_generator import compute_chained_block_hashes, generate_multiturn_agent_traces  # noqa: E402
from vllm_mock_cluster import MockVLLMCluster  # noqa: E402


@pytest.fixture(scope="module")
def benchmark_bundle() -> dict:
    """Run live loopback benchmark once per test module to avoid redundant waits."""
    return asyncio.run(run_all_benchmarks(write_outputs=False))


def test_trace_generator_prefix_growth_and_determinism() -> None:
    """Verify 32-turn trace corpus grows deterministically with shared preambles."""
    t1 = generate_multiturn_agent_traces(num_sessions=4, turns_per_session=32)
    t2 = generate_multiturn_agent_traces(num_sessions=4, turns_per_session=32)
    assert len(t1) == 128
    assert t1 == t2

    # Turn 1 across sessions shares the 1,024-token org base system prompt (64 blocks)
    turn1 = [r for r in t1 if r.turn_index == 1]
    assert turn1[0].prefix_block_hashes[:64] == turn1[1].prefix_block_hashes[:64]
    assert turn1[0].prefix_block_hashes[64] != turn1[1].prefix_block_hashes[64]

    # Changing PYTHONHASHSEED / block_size alters every chained block digest
    h_default = compute_chained_block_hashes(["a", "b", "c"], block_size=16, hash_seed="42")
    h_skewed = compute_chained_block_hashes(["a", "b", "c"], block_size=64, hash_seed="999")
    assert h_default[0] != h_skewed[0]


def test_full_loopback_benchmark_hypotheses(benchmark_bundle: dict) -> None:
    """Execute live loopback HTTP benchmark and verify H1, H2, H3, and H4."""
    bundle = benchmark_bundle
    bm = bundle["benchmark_results"]
    t1a = bm["track1a_proxy_overhead"]
    t1b = bm["track1b_multiturn_routing"]
    ab = bundle["disagg_ablation"]
    cr = bundle["cost_report"]

    # Track 1A: Response-header verification (Lin Sun pattern) on all 5 routers
    assert t1a["k8s_service_rr"]["verified_response_headers"]["x-routing-mode"] == "k8s-service-round-robin"
    assert t1a["litellm_proxy"]["verified_response_headers"]["x-litellm-rust"] == "false"
    assert t1a["envoy_agent_router"]["verified_response_headers"]["x-ai-eg-model"] == "qwen2.5-14b-instruct"
    assert t1a["rust_agentgateway"]["verified_response_headers"]["x-agentgateway-dataplane"] == "rust-zero-copy"
    assert t1a["gaie_llmd_epp"]["verified_response_headers"]["x-inference-pool"] == "vllm-agent-pool-v1"
    assert t1a["gaie_llmd_epp"]["uncapped_pass"]["epp_ext_proc_hop_ms"] is not None

    # Track 1A: LiteLLM Python proxy has higher latency / lower QPS than lean data planes
    assert (
        t1a["litellm_proxy"]["uncapped_pass"]["achieved_qps"]
        < t1a["rust_agentgateway"]["uncapped_pass"]["achieved_qps"]
    )
    assert (
        t1a["litellm_proxy"]["uncapped_pass"]["latency_ms"]["p95"]
        > t1a["rust_agentgateway"]["uncapped_pass"]["latency_ms"]["p95"]
    )

    # H1: Round-robin collapses prefix hit rate while GAIE llm-d EPP recovers >75%
    rr_hit = t1b["k8s_service_rr"]["prefix_cache_hit_pct"]
    epp_hit = t1b["gaie_llmd_epp"]["prefix_cache_hit_pct"]
    assert rr_hit < 40.0, f"Expected RR hit rate <40%, got {rr_hit}"
    assert epp_hit > 75.0, f"Expected llm-d EPP hit rate >75%, got {epp_hit}"

    # H1/H2: p95 TTFT drops dramatically (>2x speedup) despite ~1.45 ms ext-proc hop
    rr_p95 = t1b["k8s_service_rr"]["ttft_ms"]["p95"]
    epp_p95 = t1b["gaie_llmd_epp"]["ttft_ms"]["p95"]
    assert rr_p95 / epp_p95 >= 2.0, f"Expected >=2x p95 TTFT speedup, got {rr_p95} vs {epp_p95}"

    # H2: Even ultra-fast Rust agentgateway without EPP loses on multi-turn TTFT
    agw_p95 = t1b["rust_agentgateway"]["ttft_ms"]["p95"]
    assert agw_p95 > epp_p95 * 1.8

    # Silent PYTHONHASHSEED / block_size skew: HTTP 200 OK while cache hits collapse
    skew = bm["perturbation_hash_skew"]
    assert skew["http_200_rate"] == 1.0
    assert skew["prefix_cache_hit_pct"] < epp_hit - 30.0

    # H3: Unconditional non-RDMA P/D disaggregation worsens warm-turn TTFT; conditional recovers it
    assert ab["key_deltas"]["unconditional_vs_aggregated_warm_ttft_penalty_ms"] > 15.0
    assert ab["key_deltas"]["conditional_vs_unconditional_warm_ttft_savings_ms"] > 10.0

    # H4: Unit economics — llm-d EPP cuts Spot L4 $/10k sessions by >=35%
    assert cr["headline_savings"]["spot_l4_cost_reduction_pct"] >= 35.0
    assert cr["poc_run_receipt"]["total_api_cost_usd"] == 0.0


def test_disagg_ablation_standalone_reproducibility() -> None:
    """Confirm Track 1B non-RDMA disaggregation triggers on 100% vs. <15% of turns."""

    async def _run() -> dict:
        traces = generate_multiturn_agent_traces(num_sessions=8, turns_per_session=16)
        cluster = MockVLLMCluster(num_replicas=4, max_kv_blocks=6400)
        await cluster.start()
        epp = LLMdEPPServer(cluster, weights=EPPScorerWeights())
        await epp.start()
        try:
            return await run_track1b_disagg_ablation(cluster, epp, traces)
        finally:
            await epp.stop()
            await cluster.stop()

    res = asyncio.run(_run())
    assert res["variants"]["aggregated_llmd_epp"]["disagg_triggered_pct"] == 0.0
    assert res["variants"]["unconditional_non_rdma_pd"]["disagg_triggered_pct"] == 100.0
    assert 0.0 < res["variants"]["conditional_disagg_handler"]["disagg_triggered_pct"] < 25.0


def test_cost_tracker_unit_economics_structure(benchmark_bundle: dict) -> None:
    """Confirm unit economics include GKE Spot, On-Demand, Cloud Run L4, and Frontier baselines."""
    bundle = benchmark_bundle
    cr, arch = compute_unit_economics(bundle["benchmark_results"]["track1b_multiturn_routing"])
    epp_econ = cr["by_routing_strategy"]["gaie_llmd_epp"]
    assert epp_econ["gke_spot_l4_per_10k_usd"] < epp_econ["gke_ondemand_l4_per_10k_usd"]
    assert epp_econ["gke_ondemand_l4_per_10k_usd"] < epp_econ["cloud_run_l4_per_10k_usd"]
    assert epp_econ["cloud_run_l4_per_10k_usd"] < cr["frontier_api_baselines"]["claude-sonnet"]["cached_per_10k_sessions_usd"]
    assert len(arch["rows"]) == 6
