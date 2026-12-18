"""Unit and integration tests for the 3x3 Frontier-to-Local Harness & Timeout-Cascade PoC.

Run on Windows with:
    $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'; pytest articles/one-tool-harnesses-frontier-vs-local-llms/poc/app/tests/test_poc.py -v
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile

APP_DIR = Path(__file__).resolve().parents[1]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from harnesses import get_harness_registry, simulate_harness_token_loop  # noqa: E402
from run_benchmark import load_benchmark_tasks, run_replay  # noqa: E402
from tco_calculator import run_tco_sweep  # noqa: E402
from timeout_cascade_router import (  # noqa: E402
    CascadePolicy,
    TimeoutCascadeController,
    TurnSignal,
    get_model_registry,
)


def test_harness_preamble_footprints_match_architectural_claims() -> None:
    harnesses = get_harness_registry()
    freehand = harnesses["freehand"]
    pi = harnesses["pi"]
    structured = harnesses["structured_cli"]

    assert freehand.tool_count == 1
    assert pi.tool_count == 4
    assert structured.tool_count == 16

    # FreeHand ~200-word prompt + 1 tool stays under 500 tokens
    assert 200 <= freehand.preamble_tokens <= 500
    # Pi Pareto baseline stays strictly < 1,000 tokens
    assert freehand.preamble_tokens < pi.preamble_tokens < 1_000
    # Structured CLI carries heavy prompt + 16-tool/MCP schema tax (>8,000 tokens)
    assert structured.preamble_tokens > 8_000
    assert not freehand.has_builtin_os_sandbox
    assert structured.has_builtin_os_sandbox


def test_fixed_timeout_polling_and_compaction_penalize_structured_cli() -> None:
    harnesses = get_harness_registry()
    fh_trace = simulate_harness_token_loop(
        harnesses["freehand"],
        initial_repo_context_tokens=30_000,
        base_turns=8,
        avg_tool_output_tokens=1_000,
        avg_assistant_output_tokens=400,
        has_long_build_step=True,
        has_large_external_artifact=True,
        is_hard_task=True,
    )
    sc_trace = simulate_harness_token_loop(
        harnesses["structured_cli"],
        initial_repo_context_tokens=30_000,
        base_turns=8,
        avg_tool_output_tokens=1_000,
        avg_assistant_output_tokens=400,
        has_long_build_step=True,
        has_large_external_artifact=True,
        is_hard_task=True,
    )

    assert fh_trace.fixed_timeout_poll_turns == 0
    assert sc_trace.fixed_timeout_poll_turns == 6
    assert sc_trace.subagent_extra_tokens > 0
    assert sc_trace.total_input_tokens > fh_trace.total_input_tokens * 2.0


def test_qwen4_nvme_ple_degradation_and_inkling_looped_scaling() -> None:
    models = get_model_registry()
    qwen4 = models["qwen4_35b_a3b"]
    inkling = models["inkling_2_mini"]

    # Qwen4 4K -> 128K + NVMe `--ple` random lookup cliff drops dramatically
    q_4k = qwen4.effective_decode_tok_s(4_000, ple_nvme_cold_miss=False)
    q_64k = qwen4.effective_decode_tok_s(64_000, ple_nvme_cold_miss=False)
    q_128k_miss = qwen4.effective_decode_tok_s(128_000, ple_nvme_cold_miss=True)
    assert q_4k > q_64k > q_128k_miss
    assert q_128k_miss < 10.0  # Single-digit tok/s stutter cliff documented in llama.cpp #33832

    # Inkling 2 Mini 3x looped middle layers show steeper prefill drop at 128K than Qwen4 DeltaNet
    ink_drop = inkling.effective_prefill_tok_s(128_000) / inkling.effective_prefill_tok_s(4_000)
    qwen_drop = qwen4.effective_prefill_tok_s(128_000) / qwen4.effective_prefill_tok_s(4_000)
    assert ink_drop < qwen_drop


def test_timeout_cascade_watchdog_triggers() -> None:
    controller = TimeoutCascadeController(CascadePolicy())

    # 1. Healthy turn stays local
    assert (
        controller.evaluate_turn_watchdog(
            TurnSignal(turn=2, context_tokens=16_000, turn_wall_sec=12.0, cumulative_wall_sec=24.0, decode_tok_s=72.0, action_signature="a2"),
            ["a1", "a2"],
        )
        is None
    )

    # 2. Oscillation detector catches 3 identical stalled hashes
    osc = controller.evaluate_turn_watchdog(
        TurnSignal(turn=5, context_tokens=20_000, turn_wall_sec=14.0, cumulative_wall_sec=65.0, decode_tok_s=68.0, action_signature="loop"),
        ["a1", "a2", "loop", "loop", "loop"],
    )
    assert osc is not None and "oscillation_loop" in osc

    # 3. NVMe `--ple` decode stutter below floor triggers escalation
    stutter = controller.evaluate_turn_watchdog(
        TurnSignal(turn=4, context_tokens=96_000, turn_wall_sec=22.0, cumulative_wall_sec=75.0, decode_tok_s=9.2, action_signature="a4"),
        ["a1", "a2", "a3", "a4"],
    )
    assert stutter is not None and "nvme_ple_decode_stutter" in stutter

    # 4. Per-turn wall timeout triggers escalation
    timeout = controller.evaluate_turn_watchdog(
        TurnSignal(turn=3, context_tokens=32_000, turn_wall_sec=51.0, cumulative_wall_sec=80.0, decode_tok_s=48.0, action_signature="a3"),
        ["a1", "a2", "a3"],
    )
    assert timeout is not None and "turn_wall_timeout" in timeout


def test_two_tier_tco_breakeven_split() -> None:
    tco = run_tco_sweep(cascade_frontier_token_share=0.28)
    be = tco["breakeven_thresholds"]

    # Tier 1: Owned 24GB GPU breaks even against Frontier Claude in 5-25M tok/mo band
    assert 5.0 <= be["tier1_vs_frontier_opus_uncached_m_tok"] <= 15.0
    assert 5.0 <= be["tier1_vs_frontier_opus_cached_m_tok"] <= 20.0

    # Tier 2: Owned 24GB GPU requires >265M tok/mo against OpenRouter hosted Qwen4
    assert be["tier2_vs_openrouter_qwen4_uncached_m_tok"] > 265.0
    assert be["tier2_vs_openrouter_qwen4_cached_m_tok"] > 265.0


def test_full_replay_proves_crutch_vs_cage_and_cascade_savings() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        out_dir = Path(tmp) / "outputs"
        tables_dir = Path(tmp) / "tables"
        res = run_replay(output_dir=out_dir, assets_tables_dir=tables_dir)

        # Verify all 5 required JSON artifacts were written and parse cleanly
        for fname in ("matrix_results.json", "cascade_results.json", "tco_breakeven.json", "cost_report.json"):
            p = out_dir / fname
            assert p.exists()
            json.loads(p.read_text(encoding="utf-8"))
        assert (tables_dir / "arch_cost_comparison.json").exists()

        cf = res["matrix"]["crossover_findings"]
        # Crutch on local Qwen4: FreeHand loses significantly vs Structured CLI & Pi
        assert cf["local_qwen4_freehand_vs_structured_pass_delta_pts"] <= -10.0
        assert cf["local_qwen4_freehand_vs_pi_pass_delta_pts"] <= -10.0
        # Cage on frontier Claude: FreeHand beats Structured CLI on pass@1 AND slashes cost >30%
        assert cf["frontier_freehand_vs_structured_pass_delta_pts"] > 0.0
        assert cf["frontier_freehand_cost_savings_vs_structured_pct"] >= 30.0

        cs = res["cascade"]["summary"]
        # Timeout-Cascade matches Frontier FreeHand accuracy (zero accuracy loss) while saving >16.4% cost & GPU-hrs
        assert cs["accuracy_delta_vs_frontier_freehand_pts"] >= 0.0
        assert cs["cost_savings_vs_frontier_freehand_pct"] >= 16.4
        assert cs["gpu_hours_saved_vs_uncascaded_local_pct"] >= 16.4
        assert len(load_benchmark_tasks()) == 18


def test_fastapi_router_and_preflight_model_check(monkeypatch) -> None:
    import importlib.util

    # 1. Verify mocked free models.list() pre-flight parses provider payloads cleanly
    from run_benchmark import preflight_list_models

    class DummyResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"data": [{"id": "claude-sonnet-4-6"}, {"id": "claude-haiku-4-5-20251001"}]}

    if importlib.util.find_spec("httpx") is not None:
        import httpx

        monkeypatch.setattr(httpx, "get", lambda *a, **kw: DummyResp())
        ids = preflight_list_models("https://api.anthropic.com/v1", "dummy_key", provider="anthropic")
        assert "claude-sonnet-4-6" in ids
        assert "claude-haiku-4-5-20251001" in ids

    # 2. Verify optional FastAPI router exposes /health and /v1/route/evaluate-turn
    if importlib.util.find_spec("fastapi") is not None:
        from timeout_cascade_router import create_fastapi_app

        app = create_fastapi_app()
        routes = {r.path for r in app.routes}
        assert "/health" in routes
        assert "/v1/route/evaluate-turn" in routes

