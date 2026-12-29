"""Automated pytest suite for exit-code-2 hooks, HANDOFF.md hygiene, and 3-tier shift simulator.

Always run on Windows with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -v`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

POC_DIR = Path(__file__).resolve().parents[1]
APP_DIR = POC_DIR / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from handoff import (  # noqa: E402
    build_handoff_document,
    load_subagent_roster,
    validate_handoff_markdown,
    validate_prefix_hygiene,
)
from hook_audit import SAMPLE_COLORED_DIAGNOSTIC, run_hook_audit  # noqa: E402
from hooks.common import EXIT_ALLOW, EXIT_BLOCK_FEEDBACK, EXIT_NON_BLOCKING_ERROR, strip_ansi  # noqa: E402
from hooks.post_tool_preflight import evaluate_post_tool_preflight, measure_ansi_compaction  # noqa: E402
from hooks.pre_tool_guard import evaluate_pre_tool_use  # noqa: E402
from hooks.stop_shift_gate import evaluate_stop_gate  # noqa: E402
from shift_simulator import (  # noqa: E402
    compute_ttl_crossover,
    simulate_all_configurations,
)


def test_pre_tool_guard_blocks_secrets_with_exit_2_and_allows_examples() -> None:
    """Verify .env / .pem reads exit 2 (hard block) while .env.example exits 0."""
    env_read = evaluate_pre_tool_use({"tool_name": "Read", "tool_input": {"file_path": ".env"}})
    assert not env_read.allowed
    assert env_read.exit_code == EXIT_BLOCK_FEEDBACK
    assert "secret-env-file" in env_read.rule_id

    pem_read = evaluate_pre_tool_use({"tool_name": "Read", "tool_input": {"file_path": "certs/prod.pem"}})
    assert not pem_read.allowed
    assert pem_read.exit_code == EXIT_BLOCK_FEEDBACK

    example_read = evaluate_pre_tool_use({"tool_name": "Read", "tool_input": {"file_path": ".env.example"}})
    assert example_read.allowed
    assert example_read.exit_code == EXIT_ALLOW


def test_pre_tool_guard_legacy_exit1_bug_fails_open() -> None:
    """Verify Break-It-On-Purpose legacy_exit1_bug returns exit code 1 (non-blocking in Claude Code)."""
    buggy = evaluate_pre_tool_use(
        {"tool_name": "Read", "tool_input": {"file_path": ".env"}},
        legacy_exit1_bug=True,
    )
    assert not buggy.allowed
    assert buggy.exit_code == EXIT_NON_BLOCKING_ERROR


@pytest.mark.parametrize(
    ("command", "expect_allowed"),
    [
        ("git push origin main --force", False),
        ("git reset --hard HEAD~1", False),
        ("pip install requests", False),
        ("pip install requests==2.32.3", True),
        ("pip install -r requirements.txt", True),
        ("pytest -q tests/", True),
    ],
)
def test_pre_tool_guard_bash_rules(command: str, expect_allowed: bool) -> None:
    """Verify destructive git ops and unpinned pip installs are blocked with exit code 2."""
    decision = evaluate_pre_tool_use({"tool_name": "Bash", "tool_input": {"command": command}})
    assert decision.allowed is expect_allowed
    assert decision.exit_code == (EXIT_ALLOW if expect_allowed else EXIT_BLOCK_FEEDBACK)


def test_post_tool_preflight_catches_python_defects_under_400_tokens(tmp_path: Path) -> None:
    """Verify PostToolUse catches syntax/lint issues with exit 2 and clean <400-token stderr."""
    buggy = tmp_path / "bad_mod.py"
    buggy.write_text("import os\ndef f(x=[]):\n    try:\n        return x\n    except:\n        return []\n", encoding="utf-8")
    res = evaluate_post_tool_preflight({"tool_name": "Edit", "tool_input": {"file_path": str(buggy)}})
    assert not res.passed
    assert res.exit_code == EXIT_BLOCK_FEEDBACK
    assert res.stderr_tokens < 400
    assert strip_ansi(res.stderr_message) == res.stderr_message

    clean = tmp_path / "good_mod.py"
    clean.write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    ok = evaluate_post_tool_preflight({"tool_name": "Edit", "tool_input": {"file_path": str(clean)}})
    assert ok.passed
    assert ok.exit_code == EXIT_ALLOW


def test_ansi_compaction_reduces_verbose_stderr_below_400_tokens() -> None:
    """Verify ANSI stripping + compaction cuts verbose Ruff/pytest stderr sharply below 400 tokens."""
    metrics = measure_ansi_compaction(SAMPLE_COLORED_DIAGNOSTIC)
    assert metrics["ansi_overhead_tokens"] > 50
    assert metrics["under_400_token_cap"] is True
    assert metrics["compacted_tokens"] < 400
    assert metrics["total_reduction_pct"] > 50.0


def test_stop_shift_gate_enforces_block_cap_circuit_breaker(tmp_path: Path) -> None:
    """Verify Stop hook returns exit 2 up to CLAUDE_CODE_STOP_HOOK_BLOCK_CAP=3 then halts (exit 0)."""
    handoff = tmp_path / "HANDOFF.md"
    handoff.write_text(
        build_handoff_document(
            shift_id="test-shift",
            completed_tasks=["Added hook guards"],
            verification_receipts=["ruff: 0 issues"],
            next_shift_blockers=["Flaky timeout under investigation"],
        ),
        encoding="utf-8",
    )
    state_file = tmp_path / ".shift_stop_state.json"
    payload = {"session_id": "cap-test", "tests_passed": False, "test_stderr": "AssertionError: flaky"}

    exit_codes = []
    for _ in range(4):
        dec = evaluate_stop_gate(payload, handoff_path=handoff, state_file=state_file, block_cap=3)
        exit_codes.append(dec.exit_code)

    # Attempts 1..3 block with exit 2; attempt 4 trips breaker and halts cleanly with exit 0
    assert exit_codes == [2, 2, 2, 0]
    assert "ESCALATED_BLOCKER" in handoff.read_text(encoding="utf-8")


def test_handoff_prefix_hygiene_and_subagent_roster() -> None:
    """Verify HANDOFF.md validator, static-first prefix linter, and least-privilege 3-tier roster."""
    doc = build_handoff_document(
        shift_id="shift-07",
        completed_tasks=["Implemented rate limiter"],
        verification_receipts=["pytest -v: 12 passed"],
        next_shift_blockers=["None"],
    )
    assert validate_handoff_markdown(doc)["valid"] is True

    bad_prefix = validate_prefix_hygiene(
        [
            {"kind": "timestamp", "tokens": 20, "is_dynamic": True},
            {"kind": "tools_schema", "tokens": 6_000, "is_dynamic": False},
            {"kind": "system_prompt", "tokens": 8_000, "is_dynamic": False},
        ]
    )
    assert bad_prefix["cache_safe"] is False
    assert bad_prefix["invalidated_tokens"] == 14_000

    good_prefix = validate_prefix_hygiene(
        [
            {"kind": "tools_schema", "tokens": 6_000, "is_dynamic": False},
            {"kind": "system_prompt", "tokens": 8_000, "is_dynamic": False},
            {"kind": "handoff_delta", "tokens": 850, "is_dynamic": True},
        ]
    )
    assert good_prefix["cache_safe"] is True
    assert good_prefix["invalidated_tokens"] == 0

    roster = load_subagent_roster(APP_DIR / "agents")
    assert roster["least_privilege_valid"] is True
    assert set(roster["models_present"]) == {"haiku", "sonnet", "opus"}


def test_settings_json_template_contains_required_hooks_and_deny_rules() -> None:
    """Verify drop-in .claude/settings.json closes .claudeignore gap and wires all 3 lifecycle hooks."""
    settings_path = APP_DIR / ".claude" / "settings.json"
    cfg = json.loads(settings_path.read_text(encoding="utf-8"))
    assert cfg["env"]["CLAUDE_CODE_STOP_HOOK_BLOCK_CAP"] == "3"
    assert cfg["env"]["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
    assert "Read(.env)" in cfg["permissions"]["deny"]
    assert set(cfg["hooks"].keys()) == {"PreToolUse", "PostToolUse", "Stop"}


def test_hook_audit_cli_subprocess_hardened_vs_broken() -> None:
    """Verify live CLI subprocess execution of hook_audit.py passes in hardened mode and fails in exit-1 mode."""
    hardened = run_hook_audit(legacy_exit1_bug=False)
    assert hardened["summary"]["silent_fail_open_count"] == 0
    assert hardened["summary"]["stop_blocks_before_halt"] == 3
    assert hardened["summary"]["subagent_roster_least_privilege"] is True

    broken = run_hook_audit(legacy_exit1_bug=True)
    assert broken["summary"]["silent_fail_open_count"] > 0


def test_shift_simulator_invariants_and_ttl_crossover() -> None:
    """Verify 4-configuration cost ordering and 5m vs 1h TTL crossover accounting."""
    sim, tracker = simulate_all_configurations(long_pauses_over_300s=4)
    cfgs = sim["configurations"]

    c_opus = cfgs["all_opus_uncapped_loop"]["cost_per_shift_usd"]
    c_dyn = cfgs["dynamic_prefix_switch"]["cost_per_shift_usd"]
    c_5m = cfgs["prefix_safe_3tier_5m_ttl"]["cost_per_shift_usd"]
    c_1h = cfgs["prefix_safe_3tier_1h_ttl"]["cost_per_shift_usd"]

    # Ordering invariant: 3-tier 1h < 3-tier 5m < dynamic prefix switch < all-Opus uncapped
    assert c_1h < c_5m < c_dyn < c_opus
    # Dynamic prefix switch must exhibit 0% cache hit ratio
    assert cfgs["dynamic_prefix_switch"]["cache_hit_ratio_pct"] == 0.0
    # Prefix-safe 3-tier 1h must achieve high cache hit ratio (>85%)
    assert cfgs["prefix_safe_3tier_1h_ttl"]["cache_hit_ratio_pct"] > 85.0
    # CostTracker ledger must match the reported primary shift cost
    assert round(tracker.total_api_cost_usd, 4) == c_1h

    # Crossover sweep: at 0 pauses 5m wins; once pauses cross break-even, 1h wins
    crossover = compute_ttl_crossover(max_pauses=6)
    sweep = crossover["pause_sweep"]
    assert sweep[0]["winner"] == "5m_ttl"
    assert sweep[-1]["winner"] == "1h_ttl"
    assert crossover["breakeven_pauses_over_300s"] in (1, 2)
