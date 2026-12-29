#!/usr/bin/env python3
"""Unit and integration verification tests for the MCP Apps vs. React renderers PoC.

Run on Windows with:
    $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"; pytest -v tests/test_mcp_ui_benchmark.py
"""

from __future__ import annotations

from pathlib import Path
import sys

POC_DIR = Path(__file__).resolve().parents[1]
APP_DIR = POC_DIR / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from card_deduplicator import compute_card_key, run_dedup_audit, split_mcp_app_tools  # noqa: E402
from iframe_security_audit import run_security_audit  # noqa: E402
from mcp_ui_server import FastMCPUIEmitter, MCP_APP_MIME_TYPE  # noqa: E402
from run_benchmark import compute_streaming_cost_model, run_all_benchmarks  # noqa: E402


def test_fastmcp_emitter_wire_overhead_ordering() -> None:
    """Verify MCP Apps HTML bundles exceed declarative JSON and hardcoded React on the wire."""
    emitter = FastMCPUIEmitter()
    summary = emitter.summarize_payload_overhead()
    kb = summary["wire_kb_5turn"]

    assert summary["turns"] == 5
    assert summary["trace_events"] == 22
    assert kb["hardcoded_react_renderers"] < kb["declarative_json_catalog"] < kb["mcp_apps_ui_iframe"]

    sample_res = emitter.build_ui_resource(
        "retrieve_corpus_citations",
        emitter.trace["turns"][0]["events"][2]["payload"],
    )
    assert sample_res.mime_type == MCP_APP_MIME_TYPE
    assert sample_res.uri.startswith("ui://")
    assert "ui/notifications/initialized" in sample_res.html_document


def test_card_key_deduplication_and_split_mcp_tools() -> None:
    """Verify naive streaming duplicates cards while cardKey + splitMCPAppTools achieves 0 duplicates."""
    audit = run_dedup_audit(enable_dedup=True, enable_tool_split=True)
    naive = audit["comparison"]["naive_append_no_split"]
    hardened = audit["comparison"]["card_key_plus_split_mcp_tools"]

    assert audit["active_run_passed"] is True
    assert naive["duplicate_cards"] > 0
    assert naive["iframe_remount_flicker_events"] > 0
    assert naive["wasted_schema_tokens_5turn"] > 0

    assert hardened["duplicate_cards"] == 0
    assert hardened["iframe_remount_flicker_events"] == 0
    assert hardened["app_only_llm_reentries"] == 0
    assert hardened["rendered_cards"] == hardened["expected_logical_cards"]

    # Perturbation check: disabling deduplication must fail the audit cleanly.
    broken = run_dedup_audit(enable_dedup=False, enable_tool_split=False)
    assert broken["active_run_passed"] is False
    assert broken["active_posture"]["duplicate_cards"] == naive["duplicate_cards"]

    # Verify deterministic normalization of composite cardKey.
    assert compute_card_key("Turn-01", "Call_A", "UI://App/Card") == "turn-01::call_a::ui://app/card"

    emitter = FastMCPUIEmitter()
    split_res = split_mcp_app_tools(emitter.trace["tool_registry"])
    assert len(split_res.model_visible_tools) == 3
    assert len(split_res.app_only_tools) == 4
    assert split_res.saved_schema_tokens_per_turn > 0


def test_nested_iframe_csp_and_chips_security_audit() -> None:
    """Verify naive embedded default fails 0/6 while hardened postures pass 6/6 and perturbations trigger failure."""
    audit = run_security_audit()
    assert audit["naive_embedded_passed"] == "0/6"
    assert audit["hardened_single_sandbox_passed"] == "6/6"
    assert audit["hardened_double_proxy_passed"] == "6/6"
    assert audit["active_all_passed"] is True

    # Break-It-On-Purpose: adding allow-same-origin to same-origin srcdoc must trigger IFR-03 failure.
    broken_sandbox = run_security_audit(insecure_sandbox=True)
    assert broken_sandbox["active_all_passed"] is False
    assert broken_sandbox["active_target_passed"] == "5/6"

    # Break-It-On-Purpose: dropping CHIPS Partitioned attribute must break IFR-01 and IFR-06.
    broken_chips = run_security_audit(disable_chips=True)
    assert broken_chips["active_all_passed"] is False
    assert broken_chips["active_target_passed"] == "4/6"


def test_streaming_cost_model_and_crossover() -> None:
    """Verify SSE idle wait dominates wall time and Workers undercuts Azure ACA past break-even."""
    emitter = FastMCPUIEmitter()
    cost = compute_streaming_cost_model(emitter.trace)

    assert cost["poc_actual_spend_usd"] == 0.0
    assert cost["session_profile"]["sse_io_idle_wait_pct"] > 95.0
    raw_c4 = cost["cross_cloud_concurrency_4"]["raw_usd"]
    raw_c1 = cost["cross_cloud_concurrency_1"]["raw_usd"]

    # At 100k sessions/month, Cloudflare Workers CPU-only billing must undercut Azure Container Apps.
    assert raw_c4["Cloudflare Workers (Standard Paid)"]["100000"] < raw_c4["Azure Container Apps (Consumption)"]["100000"]
    assert raw_c1["Cloudflare Workers (Standard Paid)"]["100000"] < raw_c1["Azure Container Apps (Consumption)"]["100000"]
    # At 1k sessions/month, Azure Container Apps scale-to-zero must beat Cloudflare's $5/mo Paid floor.
    assert raw_c4["Azure Container Apps (Consumption)"]["1000"] < raw_c4["Cloudflare Workers (Standard Paid)"]["1000"]


def test_end_to_end_benchmark_runner_fallback_mode(tmp_path: Path) -> None:
    """Smoke-test full benchmark runner in fast --no-browser mode to validate output contract."""
    res = run_all_benchmarks(use_browser=False, trials=5, outputs_dir=tmp_path)
    assert res["poc_actual_spend_usd"] == 0.0
    assert (tmp_path / "benchmark_results.json").exists()
    assert (tmp_path / "cost_report.json").exists()
    assert "hardcoded_react_renderers" in res["configurations"]
    assert "declarative_json_catalog" in res["configurations"]
    assert "mcp_apps_ui_iframe" in res["configurations"]
    assert res["deduplication_summary"]["hardened_duplicate_cards"] == 0
    assert res["iframe_security_summary"]["hardened_single_sandbox_passed"] == "6/6"
