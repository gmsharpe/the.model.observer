#!/usr/bin/env python3
"""Pytest verification for Claude Code PostToolUse exit-code-2 hook & MCP Apps ui:// fixture."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from claude_posttooluse_hook import (  # noqa: E402
    ANSI_ESCAPE_RE,
    audit_mcp_app_sandbox_rules,
    audit_target_file,
    load_allowed_theme_vars,
)

HOOK_SCRIPT = APP_DIR / "claude_posttooluse_hook.py"
BROKEN_MCP_FIXTURE = APP_DIR / "mcp_app_card_fixture.html"
CLEAN_MCP_FIXTURE = APP_DIR / "mcp_app_card_clean.html"
CLAUDE_SETTINGS = APP_DIR / ".claude" / "settings.json"


def _run_hook_stdin(file_path: Path, exit_mode: str = "blocking", color_mode: str = "never") -> subprocess.CompletedProcess[str]:
    payload = json.dumps(
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "Write",
            "tool_input": {"file_path": str(file_path)},
        }
    )
    return subprocess.run(
        [
            sys.executable,
            str(HOOK_SCRIPT),
            "--exit-mode",
            exit_mode,
            "--color",
            color_mode,
        ],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
    )


def test_posttooluse_hook_exit_code_2_blocks_and_strips_ansi() -> None:
    proc = _run_hook_stdin(BROKEN_MCP_FIXTURE, exit_mode="blocking", color_mode="never")
    assert proc.returncode == 2
    assert not ANSI_ESCAPE_RE.search(proc.stderr), "stderr must contain zero ANSI escape codes under --color never"
    for expected_rule in (
        "dtcg-raw-hex",
        "smell-purple-aurora",
        "smell-monospace-eyebrow",
        "smell-fake-live-dot",
        "smell-slop-copy",
        "smell-card-inception",
        "a11y-missing-name",
        "a11y-contrast-and-rtl",
        "mcp-app-inline-style-csp",
        "mcp-app-undeclared-external-origin",
        "mcp-app-wildcard-postmessage",
    ):
        assert expected_rule in proc.stderr, f"Expected {expected_rule} in blocking stderr"
    assert "2.31:1" in proc.stderr


def test_posttooluse_legacy_exit_code_1_demonstrates_silent_nonblocking_trap() -> None:
    proc = _run_hook_stdin(BROKEN_MCP_FIXTURE, exit_mode="legacy-exit1", color_mode="always")
    assert proc.returncode == 1
    ansi_matches = ANSI_ESCAPE_RE.findall(proc.stderr)
    assert len(ansi_matches) > 0, "legacy --color always run should show raw ANSI escape sequences"


def test_mcp_app_clean_fixture_passes_zero_false_positives() -> None:
    proc = _run_hook_stdin(CLEAN_MCP_FIXTURE, exit_mode="blocking", color_mode="never")
    assert proc.returncode == 0
    assert proc.stderr == ""


def test_mcp_app_sandbox_and_tier1_combined_rule_count() -> None:
    allowed_vars, _ = load_allowed_theme_vars()
    assert len(allowed_vars) == 27
    broken_hits = audit_target_file(BROKEN_MCP_FIXTURE, allowed_vars)
    clean_hits = audit_target_file(CLEAN_MCP_FIXTURE, allowed_vars)
    assert len(broken_hits) == 11
    assert len(clean_hits) == 0

    mcp_only = audit_mcp_app_sandbox_rules(BROKEN_MCP_FIXTURE)
    assert {v.rule_id for v in mcp_only} == {
        "mcp-app-inline-style-csp",
        "mcp-app-undeclared-external-origin",
        "mcp-app-wildcard-postmessage",
    }


def test_non_ui_file_ignored_fast_exit_zero(tmp_path: Path) -> None:
    readme = tmp_path / "README.md"
    readme.write_text("# #6366f1 docs mention should not trigger UI hook\n", encoding="utf-8")
    proc = _run_hook_stdin(readme, exit_mode="blocking", color_mode="never")
    assert proc.returncode == 0
    assert proc.stderr == ""


def test_claude_settings_json_valid_hook_wiring() -> None:
    cfg = json.loads(CLAUDE_SETTINGS.read_text(encoding="utf-8"))
    post_hooks = cfg["hooks"]["PostToolUse"]
    assert len(post_hooks) == 1
    assert "Write" in post_hooks[0]["matcher"] and "Edit" in post_hooks[0]["matcher"]
    cmd = post_hooks[0]["hooks"][0]["command"]
    assert "claude_posttooluse_hook.py" in cmd
    assert "--color never" in cmd
