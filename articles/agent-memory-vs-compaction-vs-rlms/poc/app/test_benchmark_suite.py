#!/usr/bin/env python3
"""Comprehensive offline pytest suite ($0.00) covering all 5 arms, guardrails, cliffs, and cost invariants.

Run from workspace root on Windows with global plugin autoload disabled:
  $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'; python -m pytest articles/agent-memory-vs-compaction-vs-rlms/poc/app -q
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
ARTICLE_DIR = POC_DIR.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from arm1_full_context import run_arm1_full_context  # noqa: E402
from arm2_fts5_prefix import SQLiteFTS5Ledger, diagnose_fts5_tokenizer_trap, run_arm2_fts5  # noqa: E402
from arm3_anthropic_compaction import run_arm3_anthropic_compaction  # noqa: E402
from arm4_external_memory import LocalGraphitiBiTemporalGraph, run_arm4a_mem0, run_arm4b_graphiti  # noqa: E402
from arm5_rlm_repl import (  # noqa: E402
    _ast_safety_audit,
    run_arm5a_frontier_rlm,
    run_arm5b_selfhosted_vllm,
    run_budget_overshoot_experiment,
    serialize_docker_proxy_payload,
)
from corpus_builder import DEFAULT_SEED, build_corpus  # noqa: E402
from guardrails import (  # noqa: E402
    BudgetExceededError,
    MidDispatchBudgetGuard,
    PrefixCacheAuditor,
    grade_probe_answer,
    validate_final_answer,
    validate_graphiti_config,
    validate_tool_pairs,
)
from pricing_and_tokens import compute_turn_cost, count_tokens  # noqa: E402


@pytest.fixture(scope="module")
def corpus_32k() -> dict:
    return build_corpus(seed=DEFAULT_SEED, horizon_tokens=32_000, write_files=False)


@pytest.fixture(scope="module")
def corpus_128k() -> dict:
    return build_corpus(seed=DEFAULT_SEED, horizon_tokens=128_000, write_files=False)


# ---------------------------------------------------------------------------
# 1. Corpus Determinism & Ground-Truth Probes
# ---------------------------------------------------------------------------
def test_corpus_deterministic_and_probe_counts(corpus_32k: dict) -> None:
    c2 = build_corpus(seed=DEFAULT_SEED, horizon_tokens=32_000, write_files=False)
    assert corpus_32k["turn_count"] == 60
    assert corpus_32k["probe_count"] == 60
    assert corpus_32k["probes"] == c2["probes"]
    cats = [p["category"] for p in corpus_32k["probes"]]
    assert cats.count("exact_id") == 24
    assert cats.count("temporal_update") == 18
    assert cats.count("multihop_agg") == 18


# ---------------------------------------------------------------------------
# 2. Prefix Cache Auditor & Cache-Busting Cliff (Arm 2a vs Arm 2b)
# ---------------------------------------------------------------------------
def test_prefix_auditor_detects_byte0_mutation() -> None:
    auditor = PrefixCacheAuditor(arm_name="unit-test", ttl_seconds=300)
    r1 = auditor.audit_turn(1, "STATIC_HEADER", "tail1", 10_000, 200, pause_seconds_since_prev=10)
    r2 = auditor.audit_turn(2, "STATIC_HEADER", "tail2", 10_000, 200, pause_seconds_since_prev=10)
    r3 = auditor.audit_turn(3, "X_STATIC_HEADER", "tail3", 10_002, 200, pause_seconds_since_prev=10)
    r4 = auditor.audit_turn(4, "X_STATIC_HEADER", "tail4", 10_002, 200, pause_seconds_since_prev=400)

    assert not r1.cache_hit and r1.reason == "cold_start_write"
    assert r2.cache_hit and r2.cache_read_tokens == 10_000 and r2.cache_write_tokens == 0
    assert not r3.cache_hit and r3.reason == "prefix_byte_mutation_invalidated"
    assert r3.first_diff_byte == 0 and r3.cache_write_tokens == 10_002
    assert not r4.cache_hit and r4.reason == "ttl_expired_300s"


def test_fts5_tokenizer_trap_and_cache_cliff(corpus_32k: dict) -> None:
    diag = diagnose_fts5_tokenizer_trap()
    assert diag["tuned_tokenchars_flag_hits"] >= 1
    assert diag["tuned_tokenchars_flag_false_positives"] == 0
    assert diag["default_unicode61_flag_false_positives"] >= 1

    res_2a = run_arm2_fts5(corpus_32k, mutate_top_of_prompt=False, horizon_tokens=32_000, ttl_tier="5m")
    res_2b = run_arm2_fts5(corpus_32k, mutate_top_of_prompt=True, horizon_tokens=32_000, ttl_tier="5m")
    res_2b_1h = run_arm2_fts5(corpus_32k, mutate_top_of_prompt=True, horizon_tokens=32_000, ttl_tier="1h")

    assert res_2a["accuracy"]["exact_id_recall_pct"] == 100.0
    assert res_2a["cache_telemetry"]["prefix_hit_turn_rate_pct"] > 95.0
    assert res_2b["cache_telemetry"]["prefix_hit_turn_rate_pct"] == 0.0
    assert res_2b["cache_telemetry"]["prefix_mutation_invalidations"] == 59
    # Verify >5x dollar billing cliff on 5m TTL and >9x on 1h TTL
    assert res_2b["cost_usd"]["session_total_usd"] > res_2a["cost_usd"]["session_total_usd"] * 5.0
    assert res_2b_1h["cost_usd"]["session_total_usd"] > res_2b["cost_usd"]["session_total_usd"] * 1.4


# ---------------------------------------------------------------------------
# 3. Arm 1 Context Rot & Horizon Scaling
# ---------------------------------------------------------------------------
def test_arm1_context_rot_degrades_with_horizon(corpus_32k: dict, corpus_128k: dict) -> None:
    r32 = run_arm1_full_context(corpus_32k, horizon_tokens=32_000, ttl_tier="5m", include_idle_pause=True)
    r128 = run_arm1_full_context(corpus_128k, horizon_tokens=128_000, ttl_tier="5m", include_idle_pause=True)
    assert r32["cache_telemetry"]["ttl_expirations"] == 1  # Turn 30 >5m pause
    assert r32["accuracy"]["multihop_f1_pct"] >= r128["accuracy"]["multihop_f1_pct"]
    assert r128["cost_usd"]["session_total_usd"] > r32["cost_usd"]["session_total_usd"]


# ---------------------------------------------------------------------------
# 4. Arm 3 Tool-Pair Integrity & Compaction Boundaries
# ---------------------------------------------------------------------------
def test_tool_pair_validator_catches_orphans() -> None:
    good = [
        {"role": "user", "content": "check logs"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "tu_1", "name": "kubectl_logs", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": "ok"}]},
        {"role": "assistant", "content": "done"},
    ]
    assert validate_tool_pairs(good) == []

    orphaned = [
        {"role": "user", "content": "check logs"},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu_missing", "content": "ok"}]},
    ]
    assert len(validate_tool_pairs(orphaned)) >= 1

    dangling = [
        {"role": "assistant", "content": [{"type": "tool_use", "id": "tu_2", "name": "kubectl_logs", "input": {}}]},
        {"role": "user", "content": "plain text without tool_result"},
    ]
    assert len(validate_tool_pairs(dangling)) >= 1


def test_arm3_compaction_preserves_pairs_and_amortizes_cache(corpus_128k: dict) -> None:
    r40 = run_arm3_anthropic_compaction(corpus_128k, compaction_threshold_tokens=40_000, horizon_tokens=128_000)
    r80 = run_arm3_anthropic_compaction(corpus_128k, compaction_threshold_tokens=80_000, horizon_tokens=128_000)
    assert r40["reliability"]["tool_pair_violations"] == 0
    assert r80["reliability"]["tool_pair_violations"] == 0
    assert r40["compaction_events_count"] >= r80["compaction_events_count"]
    assert r80["cache_telemetry"]["prefix_hit_turn_rate_pct"] >= 90.0
    assert r80["accuracy"]["temporal_update_accuracy_pct"] >= 90.0


# ---------------------------------------------------------------------------
# 5. Arm 4 External Memory (Mem0 Write-Time Tax & Graphiti v1.0.0rc1 Bi-Temporal)
# ---------------------------------------------------------------------------
def test_graphiti_v1_config_guardrail() -> None:
    validate_graphiti_config(group_ids=["incident-2026-12"], namespace="graphiti.edges")
    with pytest.raises(ValueError, match="group_ids"):
        validate_graphiti_config(group_ids=[], namespace="graphiti.edges")
    with pytest.raises(RuntimeError, match="Python >= 3.11"):
        validate_graphiti_config(group_ids=["g1"], python_version_info=(3, 10))
    with pytest.raises(ValueError, match="namespace"):
        validate_graphiti_config(group_ids=["g1"], namespace="legacy.unscoped")


def test_graphiti_bitemporal_edge_invalidation_and_write_cost(corpus_32k: dict) -> None:
    g = LocalGraphitiBiTemporalGraph(group_ids=["test-tenant"])
    assert g.upsert_bitemporal_edge("failover_region", "active_region", "us-east-1", 3) == 0
    assert g.upsert_bitemporal_edge("failover_region", "active_region", "eu-west-1", 36, supersedes="us-east-1") == 1
    active = g.query_active_edge("failover_region")
    assert active is not None and active["value"] == "eu-west-1" and active["supersedes"] == "us-east-1"
    hist = g.query_edge_history("failover_region")
    assert len(hist) == 2 and hist[0]["invalid_at_turn"] == 36 and hist[1]["invalid_at_turn"] is None
    g.close()

    r4a = run_arm4a_mem0(corpus_32k, horizon_tokens=32_000)
    r4b = run_arm4b_graphiti(corpus_32k, horizon_tokens=32_000)
    assert r4a["cost_usd"]["write_time_extraction_usd"] > 0.0
    assert r4b["cost_usd"]["write_time_extraction_usd"] > r4a["cost_usd"]["write_time_extraction_usd"]
    assert r4b["accuracy"]["temporal_update_accuracy_pct"] == 100.0
    assert r4b["accuracy"]["temporal_update_accuracy_pct"] > r4a["accuracy"]["temporal_update_accuracy_pct"]


# ---------------------------------------------------------------------------
# 6. Arm 5 RLM REPL Execution, Docker Proxy, Budget Guard & vLLM Break-Even
# ---------------------------------------------------------------------------
def test_rlm_guardrails_ast_proxy_final_and_budget() -> None:
    # AST safety audit detects dangerous host calls
    assert len(_ast_safety_audit("import os\nos.system('whoami')")) >= 1
    assert _ast_safety_audit("import re\nx = re.findall(r'foo', context)") == []

    # DockerREPL proxy rejects raw Python callables
    with pytest.raises(TypeError):
        serialize_docker_proxy_payload({"fn": lambda x: x})
    assert b"llm_query" in serialize_docker_proxy_payload({"op": "llm_query", "prompt": "hi"})

    # Premature FINAL() detector catches leaked plans
    ok1, _ = validate_final_answer("Plan: I will inspect turns 1-20 next.")
    ok2, _ = validate_final_answer("CVE-2026-41892")
    assert not ok1 and ok2

    # Iteration-boundary overshoot vs mid-dispatch proxy breaker
    exp = run_budget_overshoot_experiment(max_budget_usd=0.50, burst_subcalls=25, cost_per_subcall=0.036)
    assert exp["unwrapped_rlm_overshoot_usd"] > 0.30
    assert exp["guarded_proxy_overshoot_usd"] == 0.0
    assert exp["guarded_proxy_blocked_calls"] >= 1


def test_arm5_rlm_execution_output_inversion_and_vllm(corpus_32k: dict) -> None:
    r5a_seq = run_arm5a_frontier_rlm(corpus_32k, horizon_tokens=32_000, environment="docker", parallel_subcalls=False)
    r5a_par = run_arm5a_frontier_rlm(corpus_32k, horizon_tokens=32_000, environment="docker", parallel_subcalls=True)
    r5a_spec = run_arm5a_frontier_rlm(corpus_32k, horizon_tokens=32_000, environment="local", experimental_spec_ptc=True)

    # Multi-hop dominates & output-token cost share >50%
    assert r5a_seq["accuracy"]["multihop_f1_pct"] >= 95.0
    assert r5a_seq["cost_usd"]["output_cost_share_pct"] > 50.0
    # Parallel batching cuts P95 tail latency dramatically vs synchronous sequential loop
    assert r5a_par["latency_ms"]["p95"] < r5a_seq["latency_ms"]["p95"] * 0.65
    # Speculative PTC reduces latency but incurs speculative discard token waste
    assert r5a_spec["cost_usd"]["spec_ptc_discard_waste_usd"] > 0.0
    assert r5a_spec["cost_usd"]["session_total_usd"] > r5a_seq["cost_usd"]["session_total_usd"]

    # Docker + experimental_spec_ptc must fail closed per rlms==0.1.4 constraint
    with pytest.raises(RuntimeError, match="environment='local'"):
        run_arm5a_frontier_rlm(corpus_32k, horizon_tokens=32_000, environment="docker", experimental_spec_ptc=True)

    # Arm 5b vLLM break-even math & scaffold coupling
    r5b_ok = run_arm5b_selfhosted_vllm(corpus_32k, frontier_rlm_result=r5a_seq, horizon_tokens=32_000, use_canonical_scaffold=True)
    r5b_drift = run_arm5b_selfhosted_vllm(corpus_32k, frontier_rlm_result=r5a_seq, horizon_tokens=32_000, use_canonical_scaffold=False)
    assert r5b_ok["accuracy"]["composite_accuracy_pct"] > r5b_drift["accuracy"]["composite_accuracy_pct"] + 10.0
    assert r5b_ok["vllm_gpu_breakeven"]["gcp_g2_standard_4"]["breakeven_sessions_per_hour_ondemand"] > 0.0


# ---------------------------------------------------------------------------
# 7. Grader Boundary Safety & Output Receipt Verification
# ---------------------------------------------------------------------------
def test_temporal_grader_boundary_prevents_substring_false_positive() -> None:
    probe = {
        "probe_id": "TMP-05",
        "category": "temporal_update",
        "subtype": "superseded_predecessor",
        "expected": "25%",
        "stale_values": ["5%"],
    }
    res = grade_probe_answer(probe, "25%")
    assert res["passed"] is True and res["stale_leak"] is False


def test_emitted_output_receipts_and_cost_invariants() -> None:
    bench_path = POC_DIR / "outputs" / "benchmark_results.json"
    cost_path = POC_DIR / "outputs" / "cost_report.json"
    audit_path = POC_DIR / "outputs" / "prefix_cache_audit.json"
    arch_path = ARTICLE_DIR / "assets" / "tables" / "arch_cost_comparison.json"

    for p in (bench_path, cost_path, audit_path, arch_path):
        assert p.exists(), f"Missing required receipt: {p}"

    bench = json.loads(bench_path.read_text(encoding="utf-8"))
    cost = json.loads(cost_path.read_text(encoding="utf-8"))
    arch = json.loads(arch_path.read_text(encoding="utf-8"))

    assert bench["actual_live_api_spend_usd"] == 0.0
    assert cost["actual_live_api_spend_usd"] == 0.0
    assert {"arm1", "arm2a", "arm2b", "arm3", "arm4a", "arm4b", "arm5a", "arm5b"}.issubset(set(bench["arms"].keys()))
    assert len(arch["rows"]) >= 4
    assert "headers" in arch and "title" in arch
