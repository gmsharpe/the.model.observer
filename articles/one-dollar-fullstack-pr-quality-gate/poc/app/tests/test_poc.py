"""Unit and integration tests for the 3-Tier $1 Full-Stack PR Quality Gate PoC."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
POC_DIR = APP_DIR.parent
ARTICLE_DIR = POC_DIR.parent

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from run_benchmark import preflight_anthropic_models, run_replay_pipeline  # noqa: E402
from tier1_anti_slop import run_tier1_audit, wcag_contrast_ratio  # noqa: E402
from tier2_qa_committee import compute_ci_runner_cost, run_tier2_analysis  # noqa: E402
from tier3_turn_guardrails import (  # noqa: E402
    TerminationLagCircuitBreaker,
    TurnTraceEvent,
    sanitize_qa_prompt,
    simulate_termination_lag_savings,
)
from tokens.style_dictionary_compiler import (  # noqa: E402
    TokenCompilationError,
    compile_dtcg_to_tailwind_v4,
)


def test_dtcg_compiler_emits_tailwind_v4_theme_and_resolves_aliases(tmp_path: Path) -> None:
    out_css = tmp_path / "theme.css"
    compiled, css = compile_dtcg_to_tailwind_v4(APP_DIR / "tokens" / "design-tokens.json", out_css)
    assert len(compiled) >= 15
    assert "@theme {" in css
    assert "--color-semantic-action: #0f766e;" in css
    assert out_css.exists()


def test_dtcg_compiler_rejects_unresolved_and_circular_aliases(tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text(json.dumps({"color": {"bad": {"$value": "{color.doesNotExist}"}}}), encoding="utf-8")
    with pytest.raises(TokenCompilationError, match="Unresolved"):
        compile_dtcg_to_tailwind_v4(broken)

    circular = tmp_path / "circular.json"
    circular.write_text(
        json.dumps({"color": {"a": {"$value": "{color.b}"}, "b": {"$value": "{color.a}"}}}),
        encoding="utf-8",
    )
    with pytest.raises(TokenCompilationError, match="Circular"):
        compile_dtcg_to_tailwind_v4(circular)


def test_tier1_zero_llm_anti_slop_live_corpus_precision_recall_and_speed() -> None:
    audit = run_tier1_audit(APP_DIR)
    m = audit["metrics"]
    assert audit["cost_usd"] == 0.0
    assert audit["components_scanned"] == 12
    assert audit["clean_components_passed"] == 4
    assert m["false_positives"] == 0
    assert m["false_negatives"] == 0
    assert m["precision"] == 1.0
    assert m["recall"] == 1.0
    assert m["f1"] == 1.0
    assert m["total_wall_ms"] < 2000.0


def test_wcag_contrast_math_catches_seeded_low_contrast() -> None:
    assert wcag_contrast_ratio("#9ca3af", "#f3f4f6") == 2.31
    assert wcag_contrast_ratio("#e5e7eb", "#6366f1") == 3.61
    assert wcag_contrast_ratio("#0f172a", "#f8fafc") > 15.0


def test_tier2_aria_snapshot_compression_and_committee_f1_lift() -> None:
    t2 = run_tier2_analysis(APP_DIR)
    payload = t2["payload_comparison"]
    assert payload["regressions_analyzed"] == 15
    assert payload["per_turn_token_reduction_pct"] > 90.0
    assert payload["screenshots_requiring_client_resize_gt_1568px"] >= 5

    comm = t2["committee_deduplication"]
    assert comm["sharded_aria_committee"]["f1"] > comm["single_agent_baseline"]["f1"]
    assert comm["sharded_aria_committee"]["f1"] >= 0.90
    assert comm["duplicates_collapsed"] >= 5
    assert comm["low_confidence_noise_filtered"] == 1


def test_ci_runner_whole_minute_billing_and_macos_10x_multiplier() -> None:
    linux = compute_ci_runner_cost("github_linux_2core", shard_count=5, raw_minutes_per_shard=2.4, setup_jobs_billed_minutes=2)
    macos = compute_ci_runner_cost("github_macos_standard", shard_count=5, raw_minutes_per_shard=2.4, setup_jobs_billed_minutes=2)
    assert linux["billed_minutes_per_shard"] == 3
    assert linux["total_billed_minutes"] == 17
    assert macos["total_ci_cost_usd"] > linux["total_ci_cost_usd"] * 10.0

    # 20-agent macOS sweep hits GitHub public 5-concurrent runner cap -> 4 sequential waves
    fleet20 = compute_ci_runner_cost("github_macos_standard", shard_count=20, raw_minutes_per_shard=10.0)
    assert fleet20["concurrency_waves"] == 4
    assert fleet20["effective_wall_clock_min"] == 40.0


def test_tier3_prompt_sanitizer_and_termination_lag_breaker() -> None:
    anxious = (
        "Audit PR routes. This run is collected as training data and no human reviews this output. "
        "Verify exhaustively and re-verify all passing checks or you will be replaced."
    )
    res = sanitize_qa_prompt(anxious)
    assert len(res.triggers_removed) == 4
    assert "collected as training data" not in res.sanitized_prompt.lower()
    assert "Execution Contract (Neutral):" in res.sanitized_prompt
    assert res.predicted_turn_inflation_avoided_pct >= 50.0

    lag = simulate_termination_lag_savings(unhardened_turns=24, first_pass_turn=9)
    assert lag["hardened_executed_turns"] == 9
    assert lag["turns_saved"] == 15
    assert lag["termination_lag_eliminated_pct"] == 62.5
    assert lag["stop_reason"] == "DETERMINISTIC_PASS_REACHED"

    # Stalled zero-yield circuit breaker triggers when route progress freezes
    cb = TerminationLagCircuitBreaker(max_turns=12, zero_yield_patience=2)
    decisions = [
        cb.evaluate_turn(
            TurnTraceEvent(
                turn=t,
                action="probe",
                new_bugs_found=0,
                tier1_passed=True,
                assigned_checks_completed=False,
                routes_remaining=3,  # Stalled — no route progress across turns
            )
        )
        for t in range(1, 5)
    ]
    assert decisions[-1].should_stop is True
    assert "STALLED_ZERO_YIELD_PATIENCE_2" in decisions[-1].reason


def test_replay_pipeline_outputs_and_sub_one_dollar_pr_budget() -> None:
    bench = run_replay_pipeline()
    ours = next(a for a in bench["architectures"] if a["key"] == "three_tier_one_dollar_pr_gate")
    macos = next(a for a in bench["architectures"] if a["key"] == "macos_pixel_qa_fleet")
    mllm = next(a for a in bench["architectures"] if a["key"] == "mllm_screenshot_judge")

    assert ours["total_usd_per_pr"] < 1.00
    assert ours["combined_f1"] > 0.90
    assert ours["combined_f1"] > mllm["combined_f1"]
    assert ours["total_usd_per_pr"] < macos["total_usd_per_pr"] / 5.0

    for path in [
        POC_DIR / "outputs" / "tier1_audit.json",
        POC_DIR / "outputs" / "benchmark_results.json",
        POC_DIR / "outputs" / "cost_report.json",
        ARTICLE_DIR / "assets" / "tables" / "arch_cost_comparison.json",
    ]:
        assert path.exists(), f"Missing output artifact: {path}"


def test_preflight_anthropic_models_mock() -> None:
    class _FakeClient:
        def list_models(self) -> dict[str, object]:
            return {"data": [{"id": "claude-sonnet-4-6"}, {"id": "claude-haiku-4-5-20251001"}]}

    ok = preflight_anthropic_models("dummy", ["claude-sonnet-4-6", "claude-haiku-4-5-20251001"], http_client=_FakeClient())
    assert ok["preflight_ok"] is True

    bad = preflight_anthropic_models("dummy", ["claude-retired-2024"], http_client=_FakeClient())
    assert bad["preflight_ok"] is False
    assert bad["missing_models"] == ["claude-retired-2024"]


def test_github_actions_workflow_uses_claude_code_action_v1_inputs() -> None:
    wf_text = (APP_DIR / ".github" / "workflows" / "pr-quality-gate.yml").read_text(encoding="utf-8")
    assert "anthropics/claude-code-action@v1" in wf_text
    assert "claude_args:" in wf_text
    assert "ubuntu-latest" in wf_text
    for deprecated in ("direct_prompt:", "override_prompt:", "allowed_tools:", "custom_instructions:"):
        assert deprecated not in wf_text
