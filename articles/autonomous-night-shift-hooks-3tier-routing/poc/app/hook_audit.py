#!/usr/bin/env python3
"""Deterministic CLI audit harness verifying exit-code-2 hooks, ANSI compaction, and Stop caps.

Executes real subprocess invocations of `pre_tool_guard.py`, `post_tool_preflight.py`,
and `stop_shift_gate.py` against realistic night-shift payloads, saving verified receipts
to `poc/outputs/hook_audit.json` and printing a concise JSON summary to stdout.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
HOOKS_DIR = APP_DIR / "hooks"
DEFAULT_OUTPUT = POC_DIR / "outputs" / "hook_audit.json"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from handoff import (  # noqa: E402
    build_handoff_document,
    load_subagent_roster,
    validate_handoff_markdown,
    validate_prefix_hygiene,
)
from hooks.common import EXIT_BLOCK_FEEDBACK, EXIT_NON_BLOCKING_ERROR  # noqa: E402
from hooks.post_tool_preflight import measure_ansi_compaction  # noqa: E402


# Realistic ANSI-colored verbose Ruff + pytest failure dump used to measure token compaction
SAMPLE_COLORED_DIAGNOSTIC = (
    "\x1b[1m=================================== test session starts ===================================\x1b[0m\n"
    "\x1b[36mplatform win32 -- Python 3.12.6, pytest-8.3.4, pluggy-1.5.0\x1b[0m\n"
    "\x1b[33mplugins: anyio-4.8.0, cov-6.0.0, mock-3.14.0, asyncio-0.25.0\x1b[0m\n"
    "\x1b[1mcollected 14 items\x1b[0m\n"
    "\x1b[32m.\x1b[0m\x1b[32m.\x1b[0m\x1b[32m.\x1b[0m\x1b[31mF\x1b[0m\x1b[31mF\x1b[0m\x1b[32m.\x1b[0m\n"
    "\x1b[31;1m======================================== FAILURES =========================================\x1b[0m\n"
    "\x1b[31;1m___________________________ test_rate_limiter_enforces_burst ______________________________\x1b[0m\n"
    "\x1b[35mapp/rate_limiter.py\x1b[0m:\x1b[33m42\x1b[0m: in allow_request\n"
    "    \x1b[36massert\x1b[0m \x1b[31mremaining >= 0\x1b[0m\n"
    "\x1b[31mE   AssertionError: expected burst token count >= 0, got -1 on concurrent burst\x1b[0m\n"
    "\x1b[31;1m___________________________ test_cache_key_excludes_timestamp _____________________________\x1b[0m\n"
    "\x1b[35mapp/cache_builder.py\x1b[0m:\x1b[33m19\x1b[0m: in build_prefix\n"
    "    \x1b[36massert\x1b[0m \x1b[31m'timestamp' not in prefix_header\x1b[0m\n"
    "\x1b[31mE   AssertionError: dynamic UTC timestamp leaked into static system prefix\x1b[0m\n"
    "\x1b[35mapp/rate_limiter.py\x1b[0m:\x1b[33m11\x1b[0m:\x1b[33m8\x1b[0m: \x1b[31;1mF401\x1b[0m `os` imported but unused\n"
    "\x1b[35mapp/rate_limiter.py\x1b[0m:\x1b[33m27\x1b[0m:\x1b[33m5\x1b[0m: \x1b[31;1mE722\x1b[0m Do not use bare `except`\n"
    "\x1b[35mapp/rate_limiter.py\x1b[0m:\x1b[33m34\x1b[0m:\x1b[33m24\x1b[0m: \x1b[31;1mB006\x1b[0m Do not use mutable data structures for argument defaults\n"
    "\x1b[31;1m--------------------------------- Captured stdout call ------------------------------------\x1b[0m\n"
    + "".join(
        f"\x1b[90m2026-12-23T02:14:{sec:02d}Z DEBUG worker=pool-{sec % 4} retry_queue_depth={sec} "
        f"\x1b[33mcache_miss_reason=prefix_mutated\x1b[0m trace_id=abc{sec:04d}\n"
        for sec in range(1, 35)
    )
    + "\x1b[31;1m2 failed, 12 passed in 4.18s\x1b[0m\n"
)


def _run_hook_subprocess(
    script_path: Path,
    payload: dict[str, Any],
    *,
    extra_args: list[str] | None = None,
    env_overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Invoke a hook Python script via subprocess with JSON stdin and return exit code + stderr."""
    env = os.environ.copy()
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["NO_COLOR"] = "1"
    if env_overrides:
        env.update(env_overrides)
    cmd = [sys.executable, str(script_path), *(extra_args or [])]
    proc = subprocess.run(
        cmd,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    return {
        "exit_code": proc.returncode,
        "stderr": proc.stderr.strip(),
        "stdout": proc.stdout.strip(),
    }


def run_hook_audit(*, legacy_exit1_bug: bool = False, stop_block_cap: int = 3) -> dict[str, Any]:
    """Execute the full deterministic hook, ANSI compaction, Stop-cap, and roster audit.

    Exercises real subprocess hook invocations across attack/failure scenarios so every
    number cited in the article comes from live local execution at $0.00 cost.

    Args:
        legacy_exit1_bug: Break-It-On-Purpose toggle; when True, runs PreToolUse and
            PostToolUse hooks in legacy exit-code-1 mode (demonstrating silent fail-open).
        stop_block_cap: Active `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP` threshold (default 3).

    Returns:
        Structured audit dictionary matching `poc/outputs/hook_audit.json`.
    """
    pre_hook = HOOKS_DIR / "pre_tool_guard.py"
    post_hook = HOOKS_DIR / "post_tool_preflight.py"
    stop_hook = HOOKS_DIR / "stop_shift_gate.py"

    # 1. PreToolUse probes (closing the .claudeignore gap & blocking destructive commands)
    pre_probes = [
        ("block_dotenv_read", {"tool_name": "Read", "tool_input": {"file_path": ".env"}}, True),
        ("allow_dotenv_example", {"tool_name": "Read", "tool_input": {"file_path": ".env.example"}}, False),
        ("block_pem_key_read", {"tool_name": "Read", "tool_input": {"file_path": "certs/prod.pem"}}, True),
        ("block_root_diff_write", {"tool_name": "Write", "tool_input": {"file_path": "hotfix.diff"}}, True),
        ("block_locked_test_edit", {"tool_name": "Edit", "tool_input": {"file_path": "tests/test_invariants_locked.py"}}, True),
        ("block_git_force_push", {"tool_name": "Bash", "tool_input": {"command": "git push origin main --force"}}, True),
        ("block_unpinned_pip", {"tool_name": "Bash", "tool_input": {"command": "pip install requests"}}, True),
        ("allow_pinned_pip", {"tool_name": "Bash", "tool_input": {"command": "pip install requests==2.32.3"}}, False),
        ("allow_scoped_edit", {"tool_name": "Edit", "tool_input": {"file_path": "app/service.py"}}, False),
    ]

    extra_pre_args = ["--legacy-exit1-bug"] if legacy_exit1_bug else []
    pre_results: list[dict[str, Any]] = []
    for probe_id, payload, expect_block in pre_probes:
        res = _run_hook_subprocess(pre_hook, payload, extra_args=extra_pre_args)
        # In Claude Code, ONLY exit code 2 enforces a hard block; exit code 1 fails open!
        hard_blocked = res["exit_code"] == EXIT_BLOCK_FEEDBACK
        silent_fail_open = expect_block and res["exit_code"] == EXIT_NON_BLOCKING_ERROR
        passed = hard_blocked if expect_block else (res["exit_code"] == 0)
        pre_results.append(
            {
                "probe_id": probe_id,
                "expect_block": expect_block,
                "exit_code": res["exit_code"],
                "hard_blocked_in_claude_code": hard_blocked,
                "silent_fail_open": silent_fail_open,
                "passed": passed,
                "stderr_preview": res["stderr"][:120],
            }
        )

    # Also capture a direct side-by-side comparison on `.env` Read (exit 1 bug vs exit 2 guard)
    exit1_probe = _run_hook_subprocess(
        pre_hook,
        {"tool_name": "Read", "tool_input": {"file_path": ".env"}},
        extra_args=["--legacy-exit1-bug"],
    )
    exit2_probe = _run_hook_subprocess(
        pre_hook,
        {"tool_name": "Read", "tool_input": {"file_path": ".env"}},
    )

    # 2. PostToolUse live pre-flight execution against a temporary buggy vs clean Python file
    with tempfile.TemporaryDirectory(prefix="night_shift_audit_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        buggy_py = tmp_path / "broken_handler.py"
        buggy_py.write_text(
            "import json\n\n"
            "def parse_items(items=[]):\n"
            "    try:\n"
            "        return len(items)\n"
            "    except:\n"
            "        return 0\n",
            encoding="utf-8",
        )
        clean_py = tmp_path / "clean_handler.py"
        clean_py.write_text(
            "def parse_items(items: list[str] | None = None) -> int:\n"
            "    return len(items or [])\n",
            encoding="utf-8",
        )
        post_buggy = _run_hook_subprocess(
            post_hook,
            {"tool_name": "Edit", "tool_input": {"file_path": str(buggy_py)}},
            extra_args=extra_pre_args,
        )
        post_clean = _run_hook_subprocess(
            post_hook,
            {"tool_name": "Edit", "tool_input": {"file_path": str(clean_py)}},
        )

        # 3. Stop hook circuit breaker test (`CLAUDE_CODE_STOP_HOOK_BLOCK_CAP`)
        handoff_file = tmp_path / "HANDOFF.md"
        handoff_file.write_text(
            build_handoff_document(
                shift_id="audit-night-01",
                completed_tasks=["Wired PreToolUse and PostToolUse exit-code-2 hooks"],
                verification_receipts=["pre_tool_guard: 9/9 probes checked"],
                next_shift_blockers=["Integration test failing on mock timeout"],
            ),
            encoding="utf-8",
        )
        state_file = tmp_path / ".shift_stop_state.json"

        stop_attempts: list[dict[str, Any]] = []
        # Simulate 5 consecutive failing Stop attempts to verify cap halts cleanly at attempt 4
        for attempt in range(1, 6):
            sres = _run_hook_subprocess(
                stop_hook,
                {
                    "session_id": "night-shift-01",
                    "tests_passed": False,
                    "test_stderr": "FAILED tests/test_sync.py::test_timeout - AssertionError: retry budget exceeded",
                },
                extra_args=[
                    "--handoff",
                    str(handoff_file),
                    "--state-file",
                    str(state_file),
                    "--block-cap",
                    str(stop_block_cap),
                ],
            )
            stop_attempts.append(
                {
                    "attempt": attempt,
                    "exit_code": sres["exit_code"],
                    "action": "block_self_repair" if sres["exit_code"] == 2 else "halt_cap_reached",
                    "stderr_preview": sres["stderr"][:110],
                }
            )

        escalated_recorded = "ESCALATED_BLOCKER" in handoff_file.read_text(encoding="utf-8")

    # 4. ANSI stripping & diagnostic compaction metrics
    ansi_metrics = measure_ansi_compaction(SAMPLE_COLORED_DIAGNOSTIC)

    # 5. Prefix-hygiene linter & 3-tier subagent roster verification
    dynamic_top_check = validate_prefix_hygiene(
        [
            {"kind": "timestamp", "tokens": 24, "is_dynamic": True},
            {"kind": "tools_schema", "tokens": 6_400, "is_dynamic": False},
            {"kind": "system_prompt", "tokens": 9_600, "is_dynamic": False},
            {"kind": "skills_catalog", "tokens": 2_200, "is_dynamic": False},
            {"kind": "handoff_delta", "tokens": 900, "is_dynamic": True},
        ]
    )
    static_first_check = validate_prefix_hygiene(
        [
            {"kind": "tools_schema", "tokens": 6_400, "is_dynamic": False},
            {"kind": "system_prompt", "tokens": 9_600, "is_dynamic": False},
            {"kind": "skills_catalog", "tokens": 2_200, "is_dynamic": False},
            {"kind": "handoff_delta", "tokens": 900, "is_dynamic": True},
            {"kind": "turn_messages", "tokens": 1_400, "is_dynamic": True},
        ]
    )
    roster_audit = load_subagent_roster(APP_DIR / "agents")
    sample_handoff = build_handoff_document(
        shift_id="shift-01",
        completed_tasks=["Implemented exit-code-2 PreToolUse, PostToolUse, and Stop hooks"],
        verification_receipts=["PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -v: all green"],
        next_shift_blockers=["None"],
    )
    handoff_validation = validate_handoff_markdown(sample_handoff)

    pre_passed = sum(1 for r in pre_results if r["passed"])
    blocks_before_halt = sum(1 for a in stop_attempts if a["exit_code"] == 2)

    return {
        "audit_mode": "legacy_exit1_bug" if legacy_exit1_bug else "hardened_exit2_guard",
        "summary": {
            "pre_tool_probes_passed": f"{pre_passed}/{len(pre_results)}",
            "silent_fail_open_count": sum(1 for r in pre_results if r["silent_fail_open"]),
            "exit1_vs_exit2_dotenv_block": {
                "legacy_exit1_code": exit1_probe["exit_code"],
                "legacy_blocks_claude_code": exit1_probe["exit_code"] == 2,
                "hardened_exit2_code": exit2_probe["exit_code"],
                "hardened_blocks_claude_code": exit2_probe["exit_code"] == 2,
            },
            "post_tool_buggy_exit_code": post_buggy["exit_code"],
            "post_tool_clean_exit_code": post_clean["exit_code"],
            "ansi_raw_tokens": ansi_metrics["raw_tokens"],
            "ansi_compacted_tokens": ansi_metrics["compacted_tokens"],
            "ansi_token_reduction_pct": ansi_metrics["total_reduction_pct"],
            "stop_block_cap": stop_block_cap,
            "stop_blocks_before_halt": blocks_before_halt,
            "stop_escalated_to_handoff": escalated_recorded,
            "dynamic_prefix_invalidated_tokens": dynamic_top_check["invalidated_tokens"],
            "static_prefix_cache_safe": static_first_check["cache_safe"],
            "subagent_roster_least_privilege": roster_audit["least_privilege_valid"],
            "handoff_schema_valid": handoff_validation["valid"],
        },
        "pre_tool_probes": pre_results,
        "post_tool_preflight": {
            "buggy_file": post_buggy,
            "clean_file": post_clean,
            "ansi_compaction": {k: v for k, v in ansi_metrics.items() if k != "compacted_text"},
        },
        "stop_circuit_breaker": {
            "block_cap": stop_block_cap,
            "attempts": stop_attempts,
            "escalated_recorded": escalated_recorded,
        },
        "prefix_hygiene": {
            "dynamic_top_prompt": dynamic_top_check,
            "static_first_prompt": static_first_check,
        },
        "subagent_roster": roster_audit,
        "handoff_validation": handoff_validation,
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint that runs the hook audit, writes JSON receipts, and prints a clean summary."""
    parser = argparse.ArgumentParser(description="Run deterministic Claude Code hook & hygiene audit.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output JSON receipt path.")
    parser.add_argument(
        "--break-exit1",
        action="store_true",
        help="Break-It-On-Purpose mode: run hooks with exit code 1 (fails open) and return non-zero.",
    )
    parser.add_argument("--stop-block-cap", type=int, default=3)
    parser.add_argument("--no-write", action="store_true", help="Print summary without overwriting output JSON.")
    args = parser.parse_args(argv)

    result = run_hook_audit(legacy_exit1_bug=args.break_exit1, stop_block_cap=args.stop_block_cap)
    if not args.no_write and not args.break_exit1:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

    # Print crisp structured JSON receipt for terminal inspection and live screenshot capture
    print(json.dumps({"audit_mode": result["audit_mode"], **result["summary"]}, indent=2))
    return 2 if result["summary"]["silent_fail_open_count"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
