"""Tests for the MLflow 3.18 Paired CI Promotion Gate, $0.00 VCR Replay & MCP Apps (ui://) Validator."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from eval_promotion_gate import (  # noqa: E402
    DEFAULT_MCP_HTML_PATH,
    DEFAULT_MCP_TRACE_PATH,
    FixtureMissError,
    ReplayMode,
    VCRFixtureStore,
    canonical_request_hash,
    ensure_vcr_cassettes,
    run_eval_promotion_gate_suite,
    validate_mcp_app_iframe_fixture,
)


def test_vcr_canonical_hash_strips_volatile_fields_and_raises_on_miss(tmp_path: Path) -> None:
    req_a = {
        "scenario": "drift",
        "case_id": "EVAL-01",
        "model": "claude-sonnet-4-6",
        "timestamp": "2026-12-23T01:00:00Z",
        "request_id": "req-111",
        "uuid": "aaa",
    }
    req_b = {
        "scenario": "drift",
        "case_id": "EVAL-01",
        "model": "claude-sonnet-4-6",
        "timestamp": "2026-12-24T12:34:56Z",
        "request_id": "req-999",
        "uuid": "bbb",
    }
    assert canonical_request_hash(req_a) == canonical_request_hash(req_b)

    cassette = tmp_path / "empty.jsonl"
    store = VCRFixtureStore(cassette, mode=ReplayMode.REPLAY)
    with pytest.raises(FixtureMissError, match="FixtureMissError"):
        store.fetch_or_record(req_a)


def test_six_week_drift_leaks_static_gate_but_blocked_by_paired_bca_gate(tmp_path: Path) -> None:
    receipt = run_eval_promotion_gate_suite(outputs_dir=tmp_path)
    drift = receipt["scenarios"]["six_week_drift_093_to_087"]

    # Static >= 0.85 threshold leaks the 0.93 -> 0.87 regression!
    assert drift["baseline_mean"] >= 0.92
    assert 0.85 <= drift["candidate_true_mean"] <= 0.885
    assert drift["verdicts"]["static_085_threshold"] == "PASS"

    # Paired Wilcoxon + BCa cluster bootstrap blocks it cleanly
    assert drift["wilcoxon"]["p_value"] < 0.01
    assert drift["bca_cluster_k4"]["ci_low"] < -0.02
    assert drift["verdicts"]["paired_bca_non_inferiority_gate"] == "BLOCK_REGRESSION"


def test_valid_cost_latency_refactor_fails_assert_improved_but_passes_non_inferiority(tmp_path: Path) -> None:
    receipt = run_eval_promotion_gate_suite(outputs_dir=tmp_path)
    ref = receipt["scenarios"]["valid_cost_latency_refactor"]

    # Superiority test (assert_improved) blocks a valid -41% cost refactor
    assert ref["verdicts"]["mlflow_assert_improved"] == "FAIL"
    # Non-inferiority BCa cluster bootstrap promotes it cleanly
    assert ref["bca_cluster_k4"]["ci_low"] >= -0.02
    assert ref["verdicts"]["paired_bca_non_inferiority_gate"] == "PROMOTE_NON_INFERIOR"
    # Cluster bootstrap (k=4) narrows CI width substantially vs k=1 single-trial bootstrap
    assert ref["bca_cluster_k4"]["ci_width"] < ref["bca_single_k1"]["ci_width"]
    assert ref["cluster_ci_width_reduction_pct"] > 20.0


def test_judge_timeout_survivorship_bias_guard_blocks_dropped_timeouts(tmp_path: Path) -> None:
    receipt = run_eval_promotion_gate_suite(outputs_dir=tmp_path)
    trap = receipt["scenarios"]["judge_timeout_survivorship_trap"]

    assert trap["timeout_cases"] == 4
    # Dropping timeouts inflated naive mean above 0.93 and fooled static >= 0.85
    assert trap["candidate_naive_dropped_mean"] > 0.92
    assert trap["candidate_true_mean"] < 0.85
    assert trap["verdicts"]["static_085_threshold"] == "PASS"
    assert trap["verdicts"]["paired_bca_non_inferiority_gate"] == "BLOCK_SURVIVORSHIP_BIAS"


def test_vcr_replay_hits_zero_dollars_and_emits_receipt() -> None:
    receipt = run_eval_promotion_gate_suite()
    vcr = receipt["vcr_fixture_replay"]
    assert vcr["vcr_replay_usd_per_pr"] == 0.0
    assert vcr["replay_hits"] == 360
    assert vcr["live_judge_k4_usd_per_pr"] > 1.0
    assert (POC_DIR / "outputs" / "eval_promotion_gate_receipt.json").exists()

    # Confirm cassette store loads cleanly in REPLAY mode
    store = ensure_vcr_cassettes()
    assert store.mode == ReplayMode.REPLAY


def test_mcp_apps_iframe_hydration_csp_and_tool_input_partial_dedup() -> None:
    trace = json.loads(DEFAULT_MCP_TRACE_PATH.read_text(encoding="utf-8"))
    html_text = DEFAULT_MCP_HTML_PATH.read_text(encoding="utf-8")

    hardened = validate_mcp_app_iframe_fixture(trace["hardened_widget"], html_text=html_text)
    assert hardened["passed"] is True
    assert hardened["violation_count"] == 0
    assert hardened["duplicate_partial_chunks_seen"] == 2
    assert hardened["mounted_card_instances"] == 1
    assert hardened["aria_mounted_regions"] == 1
    assert hardened["aria_token_reduction_pct"] > 95.0

    broken = validate_mcp_app_iframe_fixture(trace["broken_pr_candidate"])
    assert broken["passed"] is False
    rules = {v["rule"] for v in broken["violations"]}
    assert "mcp-app-uri-scheme" in rules
    assert "mcp-app-sandbox-escape" in rules
    assert "mcp-app-csp-default-deny" in rules
    assert "mcp-app-tool-input-partial-dedup" in rules
    assert "wcag-iframe-accessible-name" in rules
