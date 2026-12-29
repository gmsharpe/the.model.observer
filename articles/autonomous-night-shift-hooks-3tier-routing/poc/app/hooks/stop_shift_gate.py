#!/usr/bin/env python3
"""Deterministic Stop hook with CLAUDE_CODE_STOP_HOOK_BLOCK_CAP circuit breaker & HANDOFF.md gate.

Prevents autonomous overnight coding loops ("Ralph loops") from exiting with broken tests
or incomplete shift handoffs while guaranteeing bounded spend: after `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP`
consecutive exit-code-2 blocks (default 3), the hook records an escalated blocker status and
exits 0 so the shift halts cleanly instead of burning API budget until morning.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
from typing import Any

_HOOK_DIR = Path(__file__).resolve().parent
_APP_DIR = _HOOK_DIR.parent
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

from handoff import validate_handoff_markdown  # noqa: E402
from hooks.common import (  # noqa: E402
    DEFAULT_MAX_DIAGNOSTIC_TOKENS,
    EXIT_ALLOW,
    EXIT_BLOCK_FEEDBACK,
    compact_diagnostic,
    read_hook_payload,
)

# Default cap balances self-repair against overnight runaway retry bills
DEFAULT_STOP_HOOK_BLOCK_CAP = 3


@dataclass(frozen=True)
class StopGateDecision:
    """Outcome of a Stop-hook shift completion and circuit-breaker check.

    Attributes:
        action: One of `"allow_clean"`, `"block_self_repair"`, or `"halt_cap_reached"`.
        exit_code: `2` to force another self-repair turn, or `0` to allow clean/escalated stop.
        consecutive_blocks: Updated consecutive block counter for the current session.
        block_cap: Active retry limit from `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP` (0 means uncapped).
        stderr_message: Plain-text feedback injected on exit code 2 (or escalation summary).
    """

    action: str
    exit_code: int
    consecutive_blocks: int
    block_cap: int
    stderr_message: str


def _load_state(state_file: Path) -> dict[str, int]:
    """Load per-session consecutive Stop-hook block counts from disk."""
    if not state_file.exists():
        return {}
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        return {str(k): int(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _save_state(state_file: Path, state: dict[str, int]) -> None:
    """Persist per-session Stop-hook block counts cleanly."""
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _append_escalation_note(handoff_path: Path, session_id: str, block_cap: int, reasons: list[str]) -> None:
    """Record an explicit ESCALATED_BLOCKER note in HANDOFF.md when the retry cap trips."""
    note = (
        f"\n- **ESCALATED_BLOCKER** (`session={session_id}`): Reached "
        f"`CLAUDE_CODE_STOP_HOOK_BLOCK_CAP={block_cap}`. Unresolved checks: {'; '.join(reasons)}\n"
    )
    if handoff_path.exists():
        existing = handoff_path.read_text(encoding="utf-8")
        if "ESCALATED_BLOCKER" not in existing:
            handoff_path.write_text(existing.rstrip() + "\n" + note, encoding="utf-8")


def evaluate_stop_gate(
    payload: dict[str, Any],
    *,
    handoff_path: Path,
    state_file: Path,
    block_cap: int = DEFAULT_STOP_HOOK_BLOCK_CAP,
) -> StopGateDecision:
    """Evaluate whether an autonomous shift turn may stop or must loop for self-repair.

    Checks both test verification status (`tests_passed`) and `HANDOFF.md` schema
    completeness. Honors `block_cap` (`CLAUDE_CODE_STOP_HOOK_BLOCK_CAP`) so persistent
    failures escalate cleanly instead of looping forever overnight.

    Args:
        payload: Parsed Stop hook JSON (`session_id`, optional `tests_passed`, `test_stderr`).
        handoff_path: Path to the shift's `HANDOFF.md` state artifact.
        state_file: Path to the JSON counter tracking consecutive Stop blocks per session.
        block_cap: Maximum consecutive exit-2 blocks before halting (set `<= 0` for uncapped).

    Returns:
        StopGateDecision with exact exit code, updated block counter, and stderr feedback.
    """
    session_id = str(payload.get("session_id") or "default-shift")
    tests_passed = bool(payload.get("tests_passed", True))
    test_stderr = str(payload.get("test_stderr") or "")

    reasons: list[str] = []
    if not tests_passed:
        summary = compact_diagnostic(test_stderr, max_tokens=220) if test_stderr else "Test suite reported failures."
        reasons.append(f"Tests failing: {summary}")

    if not handoff_path.exists():
        reasons.append(f"Missing required shift continuity file `{handoff_path.name}`.")
    else:
        validation = validate_handoff_markdown(handoff_path.read_text(encoding="utf-8"))
        if not validation["valid"]:
            reasons.extend(validation["errors"])

    state = _load_state(state_file)
    prior_blocks = state.get(session_id, 0)

    # All gates green -> reset retry counter and allow clean shift completion
    if not reasons:
        if session_id in state:
            state[session_id] = 0
            _save_state(state_file, state)
        return StopGateDecision(
            action="allow_clean",
            exit_code=EXIT_ALLOW,
            consecutive_blocks=0,
            block_cap=block_cap,
            stderr_message="",
        )

    # Circuit breaker: once consecutive exit-2 blocks reach block_cap, escalate and halt (exit 0)
    if block_cap > 0 and prior_blocks >= block_cap:
        _append_escalation_note(handoff_path, session_id, block_cap, reasons)
        msg = compact_diagnostic(
            f"CIRCUIT BREAKER TRIPPED (session={session_id}): reached CLAUDE_CODE_STOP_HOOK_BLOCK_CAP={block_cap}. "
            "Halting overnight loop cleanly (exit 0) with escalated blocker recorded in HANDOFF.md.",
            max_tokens=DEFAULT_MAX_DIAGNOSTIC_TOKENS,
        )
        return StopGateDecision(
            action="halt_cap_reached",
            exit_code=EXIT_ALLOW,
            consecutive_blocks=prior_blocks,
            block_cap=block_cap,
            stderr_message=msg,
        )

    # Still within retry budget -> increment counter and hard-block (exit 2) for self-repair
    new_count = prior_blocks + 1
    state[session_id] = new_count
    _save_state(state_file, state)
    cap_label = f"{new_count}/{block_cap}" if block_cap > 0 else f"{new_count}/uncapped"
    msg = compact_diagnostic(
        f"STOP BLOCKED [attempt {cap_label}] — resolve before ending shift:\n"
        + "\n".join(f"- {r}" for r in reasons),
        max_tokens=DEFAULT_MAX_DIAGNOSTIC_TOKENS,
    )
    return StopGateDecision(
        action="block_self_repair",
        exit_code=EXIT_BLOCK_FEEDBACK,
        consecutive_blocks=new_count,
        block_cap=block_cap,
        stderr_message=msg,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for Claude Code Stop hook verification.

    Args:
        argv: Optional CLI argument list for testing.

    Returns:
        Exit code `2` to force self-repair while below cap, or `0` when green or cap reached.
    """
    parser = argparse.ArgumentParser(description="Stop-hook shift verifier with circuit breaker.")
    parser.add_argument("--handoff", type=Path, default=Path("HANDOFF.md"))
    parser.add_argument("--state-file", type=Path, default=Path(".shift_stop_state.json"))
    parser.add_argument(
        "--block-cap",
        type=int,
        default=int(os.environ.get("CLAUDE_CODE_STOP_HOOK_BLOCK_CAP", str(DEFAULT_STOP_HOOK_BLOCK_CAP))),
        help="Max consecutive exit-2 blocks before halting cleanly (<=0 disables cap).",
    )
    args = parser.parse_args(argv)

    payload = read_hook_payload()
    decision = evaluate_stop_gate(
        payload,
        handoff_path=args.handoff,
        state_file=args.state_file,
        block_cap=args.block_cap,
    )
    if decision.stderr_message:
        print(decision.stderr_message, file=sys.stderr)
    return decision.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
