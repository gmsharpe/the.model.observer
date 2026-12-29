#!/usr/bin/env python3
"""Offline $0.00 pytest suite for ZDR Continuation Slots & Cross-Provider Prefix-Hash CI Gate.

Run from workspace root on Windows:
  $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'; python -m pytest articles/agent-memory-vs-compaction-vs-rlms/poc/app -q
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from corpus_builder import DEFAULT_SEED, build_corpus  # noqa: E402
from zdr_continuation_and_prefix_check import (  # noqa: E402
    AllowlistViolationError,
    CrossTenantAccessError,
    PrefixCacheRegressionError,
    ZDRContinuationRingBuffer,
    ZDRPreviousResponseIdError,
    ZDRScopeKey,
    assert_ci_prefix_stability,
    enforce_zdr_request_payload,
    run_all_and_emit,
    run_cross_provider_prefix_check,
    run_zdr_continuation_benchmark,
)


@pytest.fixture(scope="module")
def corpus_128k() -> dict:
    return build_corpus(seed=DEFAULT_SEED, horizon_tokens=128_000, write_files=False)


# ---------------------------------------------------------------------------
# 1. ZDR `store: false` Continuation Slot Strategy & Zero-Transcript Privacy
# ---------------------------------------------------------------------------
def test_zdr_blocks_previous_response_id_http_400() -> None:
    with pytest.raises(ZDRPreviousResponseIdError, match="HTTP 400"):
        enforce_zdr_request_payload({"store": False, "previous_response_id": "resp_t01"})
    # Valid ZDR stateless payload passes cleanly
    enforce_zdr_request_payload({"store": False, "input": "status check"})


def test_zdr_allowlist_blocks_raw_prose_pii_and_embeddings() -> None:
    store = ZDRContinuationRingBuffer(ttl_seconds=900, max_slots=16)
    scope = ZDRScopeKey("tenant-a", "user-1", "sess-1", "resp_01")

    with pytest.raises(AllowlistViolationError):
        store.write_turn_slots(
            scope=scope,
            prior_scope=None,
            prior_handle=None,
            new_slots=[{"entity_key": "raw_msg", "artifact_kind": "operational_state", "active_value": "User said reset password for alice@example.com", "turn_id": 1}],
            now_epoch=1000.0,
        )

    with pytest.raises(AllowlistViolationError):
        store.write_turn_slots(
            scope=scope,
            prior_scope=None,
            prior_handle=None,
            new_slots=[{"entity_key": "vec_01", "artifact_kind": "operational_state", "active_value": "ok", "turn_id": 1, "embedding": [0.12, -0.45]}],
            now_epoch=1000.0,
        )


def test_zdr_cross_tenant_isolation_and_15m_ttl_expiry() -> None:
    store = ZDRContinuationRingBuffer(ttl_seconds=900, max_slots=16)
    s1 = ZDRScopeKey("tenant-alpha", "user-7", "sess-9", "resp_01")
    h1 = store.write_turn_slots(
        scope=s1,
        prior_scope=None,
        prior_handle=None,
        new_slots=[{"entity_key": "failover_region", "artifact_kind": "operational_state", "active_value": "eu-west-1", "turn_id": 1}],
        now_epoch=1000.0,
    )
    assert len(store.read_slots(s1, h1, now_epoch=1500.0)) == 1

    # Cross-tenant replay with stolen handle MUST fail closed
    evil = ZDRScopeKey("tenant-beta", "user-7", "sess-9", "resp_01")
    with pytest.raises(CrossTenantAccessError):
        store.read_slots(evil, h1, now_epoch=1500.0)

    # Past 15-min TTL (900s), slots expire cleanly to empty
    assert store.read_slots(s1, h1, now_epoch=1901.0) == []


def test_zdr_60_turn_benchmark_recall_zero_leak_and_finops(corpus_128k: dict) -> None:
    res = run_zdr_continuation_benchmark(corpus_128k)
    assert res["zdr_http_400_cliff"]["naive_previous_response_id_400_count"] == 59
    assert res["zdr_http_400_cliff"]["zdr_continuation_400_count"] == 0
    assert res["anaphora_recall"]["zdr_continuation_recall_pct"] >= 90.0
    assert res["anaphora_recall"]["stateless_no_slot_recall_pct"] < 10.0
    assert res["corpus_probe_fidelity"]["exact_id_recall_pct"] == 100.0
    assert res["corpus_probe_fidelity"]["temporal_update_accuracy_pct"] == 100.0
    assert res["privacy_and_isolation"]["zero_transcript_passed"] is True
    assert res["privacy_and_isolation"]["raw_transcript_substrings_leaked"] == 0
    assert res["privacy_and_isolation"]["stored_dense_embeddings_count"] == 0
    assert res["privacy_and_isolation"]["vec2text_inversion_surface_pct"] == 0.0
    assert res["privacy_and_isolation"]["cross_tenant_replay_blocked"] is True
    assert res["privacy_and_isolation"]["ttl_15m_auto_expiry_verified"] is True
    assert res["cache_and_cost_usd"]["prefix_hit_turn_rate_pct"] > 95.0

    finops = res["multicloud_ttl_store_finops"]["monthly_usd_by_store"]
    # At 10k sessions/mo: DynamoDB & Cloudflare DO & Burstable Postgres all crush $200/mo Redis HA
    assert finops["aws_dynamodb_ondemand_ttl"]["10k"] < finops["cloudflare_durable_objects_ttl"]["10k"]
    assert finops["azure_postgres_b1ms_ttl"]["10k"] < finops["azure_managed_redis_ha"]["10k"] * 0.1
    # At 1M sessions/mo: Cloudflare DO & Postgres undercut DynamoDB On-Demand while beating Redis HA
    assert finops["cloudflare_durable_objects_ttl"]["1m"] < finops["aws_dynamodb_ondemand_ttl"]["1m"]


# ---------------------------------------------------------------------------
# 2. Cross-Provider CI Prefix-Hash Cache-Invalidation Check (OpenAI / Anthropic / Gemini)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("provider", ["openai", "anthropic", "gemini"])
def test_ci_prefix_gate_passes_clean_and_blocks_timestamp_and_unsorted_tools(
    provider: str, corpus_128k: dict
) -> None:
    tools = json.loads(corpus_128k["tool_schema_block"])
    big_sys = corpus_128k["static_system_prompt"] + "\n" + ("RULE: Keep prefix frozen. " * 900)

    clean_turns = [{"tools": tools, "system": big_sys, "prompt_cache_key": "k-stable"} for _ in range(4)]
    gate_ok = assert_ci_prefix_stability(provider, clean_turns, sort_tools=True)
    assert gate_ok["passed"] is True and gate_ok["turns_checked"] == 4

    # Volatile per-second timestamp MUST fail CI
    ts_turns = [
        {"tools": tools, "system": f"UTC=2026-12-23T01:41:0{i}Z\n{big_sys}", "prompt_cache_key": "k-stable"}
        for i in range(1, 4)
    ]
    with pytest.raises(PrefixCacheRegressionError, match="drifted at byte"):
        assert_ci_prefix_stability(provider, ts_turns, sort_tools=True)

    # Unsorted tool dict order MUST fail CI when sort_tools=False
    unsorted_turns = [
        {"tools": tools, "system": big_sys, "prompt_cache_key": "k-stable"},
        {"tools": list(reversed(tools)), "system": big_sys, "prompt_cache_key": "k-stable"},
    ]
    with pytest.raises(PrefixCacheRegressionError, match="drifted at byte"):
        assert_ci_prefix_stability(provider, unsorted_turns, sort_tools=False)


def test_ci_prefix_gate_catches_gemini_4096_token_floor_bypass(corpus_128k: dict) -> None:
    tools = json.loads(corpus_128k["tool_schema_block"])
    mid_sys = corpus_128k["static_system_prompt"] + "\n" + ("SHORT_RULE_LINE " * 300)  # ~1,800 tokens
    turns = [{"tools": tools, "system": mid_sys, "prompt_cache_key": "k-stable"} for _ in range(3)]

    # Clears OpenAI & Anthropic 1,024-token floor cleanly
    assert assert_ci_prefix_stability("openai", turns, sort_tools=True)["passed"] is True
    assert assert_ci_prefix_stability("anthropic", turns, sort_tools=True)["passed"] is True

    # Silently fails Gemini's 4,096-token implicit cache floor -> caught by CI gate!
    with pytest.raises(PrefixCacheRegressionError, match="4096-token minimum floor"):
        assert_ci_prefix_stability("gemini", turns, sort_tools=True)


def test_cross_provider_cost_inflation_and_emitted_json_receipt(corpus_128k: dict) -> None:
    res = run_cross_provider_prefix_check(corpus_128k)
    hi = res["headline_inflation"]
    for prov in ("openai", "anthropic", "gemini"):
        assert hi[prov]["timestamp_inflation_x"] >= 3.0
        assert hi[prov]["unsorted_tools_inflation_x"] >= 3.0
    assert hi["gemini"]["short_prefix_floor_bypass"] is True
    assert hi["openai"]["short_prefix_floor_bypass"] is False
    assert hi["anthropic"]["short_prefix_floor_bypass"] is False

    out_path = POC_DIR / "outputs" / "zdr_and_prefix_check.json"
    emitted = run_all_and_emit(out_path)
    assert out_path.exists()
    assert emitted["actual_live_api_spend_usd"] == 0.0
