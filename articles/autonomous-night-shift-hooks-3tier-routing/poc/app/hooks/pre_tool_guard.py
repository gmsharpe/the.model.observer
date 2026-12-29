#!/usr/bin/env python3
"""Deterministic PreToolUse hook blocking secret reads, scratch pollution, and unsafe shell ops.

Closes the `.claudeignore` gap (where `.gitignore` fails to block explicit `Read` tool calls)
and intercepts destructive git operations or unpinned package installs before any tokens or
host side effects occur. Exits with code 2 to hard-block and send concise stderr feedback.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from pathlib import Path, PurePosixPath
import re
import sys
from typing import Any

# Ensure script works when executed directly (`python app/hooks/pre_tool_guard.py`) or imported
_HOOK_DIR = Path(__file__).resolve().parent
_APP_DIR = _HOOK_DIR.parent
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

from hooks.common import (  # noqa: E402
    EXIT_ALLOW,
    EXIT_BLOCK_FEEDBACK,
    EXIT_NON_BLOCKING_ERROR,
    read_hook_payload,
)

# Sensitive file patterns blocked on Read/Write/Edit even when listed in .gitignore
FORBIDDEN_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("secret-env-file", re.compile(r"(?:^|/)\.env(?:\.[^/]+)?$", re.IGNORECASE)),
    ("private-key-material", re.compile(r"\.(?:pem|key|p12|pfx)$", re.IGNORECASE)),
    ("credentials-bundle", re.compile(r"(?:^|/)credentials\.json$", re.IGNORECASE)),
    ("cloud-secret-vars", re.compile(r"(?:^|/)terraform\.tfvars$", re.IGNORECASE)),
)

# Workspace hygiene rules preventing root-level scratch/diff pollution and locked-test tampering
FORBIDDEN_WRITE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("scratch-pollution", re.compile(r"(?:^|/)scratch/", re.IGNORECASE)),
    ("root-diff-artifact", re.compile(r"^[^/]+\.diff$", re.IGNORECASE)),
    ("immutable-tripwire-test", re.compile(r"(?:^|/)test_invariants_locked\.py$", re.IGNORECASE)),
)

# Destructive shell commands and unpinned package installs blocked before execution
FORBIDDEN_BASH_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "git-force-push",
        re.compile(r"\bgit\s+push\b[^\n]*(?:--force|-f\b)", re.IGNORECASE),
        "Force-pushing overwrites shared history; open a branch or commit cleanly instead.",
    ),
    (
        "git-hard-reset",
        re.compile(r"\bgit\s+reset\s+--hard\b", re.IGNORECASE),
        "Hard reset discards unverified work; use git status/diff or revert specific hunks.",
    ),
    (
        "git-clean-force",
        re.compile(r"\bgit\s+clean\s+-[a-z]*f", re.IGNORECASE),
        "git clean -f deletes untracked shift handoff artifacts; remove only targeted files.",
    ),
    (
        "shell-secret-read",
        re.compile(r"\b(?:cat|type|head|tail|more|less|Get-Content)\s+[^\n]*\.env(?:\.\w+)?\b", re.IGNORECASE),
        "Reading .env via shell bypasses Read deny rules; use .env.example or non-secret config.",
    ),
    (
        "unpinned-pip-install",
        re.compile(
            r"\bpip(?:3)?\s+install\s+(?!-r\b|--requirement\b|-e\b|\.|--upgrade\s+pip\b)(?![^\n]*==)([A-Za-z0-9_.\-]+)",
            re.IGNORECASE,
        ),
        "Unpinned pip install introduces supply-chain drift; pin exact `pkg==x.y.z` or use requirements.txt.",
    ),
    (
        "pipe-to-shell",
        re.compile(r"\b(?:curl|wget)\b[^\n]*\|\s*(?:sh|bash|pwsh)\b", re.IGNORECASE),
        "Piping remote scripts directly to a shell is forbidden during autonomous shifts.",
    ),
)


@dataclass(frozen=True)
class GuardDecision:
    """Structured evaluation outcome for a PreToolUse inspection.

    Attributes:
        allowed: True when the tool invocation satisfies all deterministic rules.
        exit_code: Process exit status (0 for allow, 2 for hard-block, or 1 in legacy bug mode).
        rule_id: Short identifier of the triggered policy rule (or `"allow"`).
        reason: Concise plain-text feedback injected into stderr when blocked.
    """

    allowed: bool
    exit_code: int
    rule_id: str
    reason: str


def _normalize_rel_path(raw_path: str) -> str:
    """Convert Windows or POSIX paths into a clean forward-slash relative path for matching."""
    cleaned = raw_path.strip().replace("\\", "/")
    # Strip drive prefixes or leading ./ so rules work identically across Windows and Linux
    cleaned = re.sub(r"^[A-Za-z]:/", "", cleaned)
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return str(PurePosixPath(cleaned)) if cleaned else ""


def evaluate_pre_tool_use(payload: dict[str, Any], *, legacy_exit1_bug: bool = False) -> GuardDecision:
    """Evaluate a Claude Code PreToolUse payload against deterministic path and command guards.

    Separating pure evaluation from CLI I/O lets unit tests, the hook audit harness,
    and the interactive notebook exercise the exact same policy logic with $0 overhead.

    Args:
        payload: Parsed Claude Code hook JSON (`tool_name`, `tool_input`).
        legacy_exit1_bug: Break-It-On-Purpose toggle; when True, returns exit code 1
            instead of 2 on violations to demonstrate why exit code 1 silently fails open.

    Returns:
        GuardDecision specifying whether the tool call is permitted, its exit code,
        and the compact stderr message for self-correction.
    """
    tool_name = str(payload.get("tool_name", "")).strip()
    tool_input = payload.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}

    block_code = EXIT_NON_BLOCKING_ERROR if legacy_exit1_bug else EXIT_BLOCK_FEEDBACK

    # 1. Inspect file-targeting tools (`Read`, `Edit`, `Write`, `MultiEdit`)
    if tool_name in {"Read", "Edit", "Write", "MultiEdit"}:
        raw_path = str(tool_input.get("file_path") or tool_input.get("path") or "")
        norm_path = _normalize_rel_path(raw_path)

        # Allow explicit example templates (`.env.example`, `terraform.tfvars.example`)
        is_example = norm_path.lower().endswith(".example")
        if not is_example:
            for rule_id, pattern in FORBIDDEN_SECRET_PATTERNS:
                if pattern.search(norm_path):
                    return GuardDecision(
                        allowed=False,
                        exit_code=block_code,
                        rule_id=rule_id,
                        reason=(
                            f"BLOCKED [{rule_id}]: {tool_name} on '{norm_path}' is denied. "
                            "`.gitignore` does not block explicit tool reads; inspect `.env.example` instead."
                        ),
                    )

        # Enforce write-specific workspace boundaries (scratch/diff pollution & immutable tripwires)
        if tool_name in {"Edit", "Write", "MultiEdit"}:
            for rule_id, pattern in FORBIDDEN_WRITE_PATTERNS:
                if pattern.search(norm_path):
                    return GuardDecision(
                        allowed=False,
                        exit_code=block_code,
                        rule_id=rule_id,
                        reason=(
                            f"BLOCKED [{rule_id}]: {tool_name} on '{norm_path}' violates shift workspace hygiene. "
                            "Write scoped module changes only and record notes inside HANDOFF.md."
                        ),
                    )

    # 2. Inspect shell commands (`Bash`)
    if tool_name == "Bash":
        command = str(tool_input.get("command") or "")
        for rule_id, pattern, guidance in FORBIDDEN_BASH_PATTERNS:
            if pattern.search(command):
                return GuardDecision(
                    allowed=False,
                    exit_code=block_code,
                    rule_id=rule_id,
                    reason=f"BLOCKED [{rule_id}]: {guidance}",
                )

    return GuardDecision(allowed=True, exit_code=EXIT_ALLOW, rule_id="allow", reason="")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for Claude Code PreToolUse hook invocation.

    Reads the tool payload from stdin, evaluates deterministic rules, prints concise
    plain-text diagnostics to stderr when blocked, and returns exit code 0 or 2.

    Args:
        argv: Optional CLI argument list for programmatic testing.

    Returns:
        Process exit code (`0` allow, `2` hard-block, or `1` only when `--legacy-exit1-bug` is active).
    """
    parser = argparse.ArgumentParser(description="PreToolUse exit-code-2 security & hygiene guard.")
    parser.add_argument(
        "--legacy-exit1-bug",
        action="store_true",
        help="Intentional Break-It-On-Purpose flag: return exit code 1 (fails open in Claude Code) instead of 2.",
    )
    args = parser.parse_args(argv)
    # Also respect env perturbation knob so Break-It-On-Purpose works without editing settings.json
    env_legacy = os.environ.get("HOOK_EXIT_MODE", "").strip().lower() == "legacy_exit1"
    payload = read_hook_payload()
    decision = evaluate_pre_tool_use(payload, legacy_exit1_bug=(args.legacy_exit1_bug or env_legacy))
    if not decision.allowed:
        print(decision.reason, file=sys.stderr)
    return decision.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
