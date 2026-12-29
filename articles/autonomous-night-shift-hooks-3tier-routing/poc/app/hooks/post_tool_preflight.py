#!/usr/bin/env python3
"""Deterministic PostToolUse zero-LLM pre-flight hook with ANSI stripping and <400-token stderr.

Runs fast static lint checks (`ruff check --color never` when installed, or a built-in
zero-dependency Python AST/style checker) plus optional plugin-isolated `pytest`
(`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`), compacting failure diagnostics under 400 tokens
and exiting with code 2 so Claude self-corrects immediately without extra reasoning turns.
"""

from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

_HOOK_DIR = Path(__file__).resolve().parent
_APP_DIR = _HOOK_DIR.parent
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

from hooks.common import (  # noqa: E402
    DEFAULT_MAX_DIAGNOSTIC_TOKENS,
    EXIT_ALLOW,
    EXIT_BLOCK_FEEDBACK,
    EXIT_NON_BLOCKING_ERROR,
    compact_diagnostic,
    estimate_tokens,
    read_hook_payload,
    strip_ansi,
)


@dataclass(frozen=True)
class PreflightResult:
    """Outcome of a PostToolUse deterministic pre-flight check.

    Attributes:
        passed: True when all zero-LLM checks succeeded cleanly.
        exit_code: Process exit status (`0` pass, `2` block + feedback, or `1` in legacy bug mode).
        checker_used: Name of the deterministic checker invoked (`ruff`, `builtin_ast`, `skipped`).
        stderr_message: Compact, ANSI-free diagnostic string (<400 tokens) returned on failure.
        stderr_tokens: Estimated token count of `stderr_message`.
    """

    passed: bool
    exit_code: int
    checker_used: str
    stderr_message: str
    stderr_tokens: int


def run_builtin_python_preflight(target_path: Path) -> list[str]:
    """Run a zero-dependency AST and style pre-flight scan on a Python file.

    Acts as an automatic deterministic fallback when `ruff` is not installed on PATH
    (e.g., minimal CI containers or Google Colab), checking syntax errors, bare
    `except:` clauses, mutable default arguments, and unused top-level imports.

    Args:
        target_path: Path to the Python source file to inspect.

    Returns:
        List of concise `file:line: CODE message` diagnostic strings (empty when clean).
    """
    source = target_path.read_text(encoding="utf-8")
    findings: list[str] = []
    name = target_path.name

    try:
        tree = ast.parse(source, filename=name)
    except SyntaxError as exc:
        lineno = exc.lineno or 1
        findings.append(f"{name}:{lineno}: E999 SyntaxError: {exc.msg}")
        return findings

    # Collect referenced identifier names to detect unused simple imports deterministically
    used_names: set[str] = {
        node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }

    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            findings.append(f"{name}:{node.lineno}: E722 Do not use bare `except:` (catch a specific exception)")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for default in node.args.defaults:
                if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                    findings.append(
                        f"{name}:{default.lineno}: B006 Mutable default argument in `{node.name}()`"
                    )
        elif isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                if bound not in used_names and not bound.startswith("_"):
                    findings.append(f"{name}:{node.lineno}: F401 `{alias.name}` imported but unused")

    return findings


def measure_ansi_compaction(raw_colored_output: str, max_tokens: int = DEFAULT_MAX_DIAGNOSTIC_TOKENS) -> dict[str, Any]:
    """Quantify token savings from stripping ANSI escape codes and compacting CLI stderr.

    Demonstrates why `--color never` plus bounded compaction prevents linter and
    pytest dumps from bloating an autonomous agent's conversation tail.

    Args:
        raw_colored_output: Verbose CLI output containing ANSI color sequences and stack noise.
        max_tokens: Target token ceiling for the compacted diagnostic (default 360, <400).

    Returns:
        Dictionary with `raw_tokens`, `stripped_only_tokens`, `compacted_tokens`,
        `ansi_overhead_tokens`, `total_reduction_pct`, and `compacted_text`.
    """
    raw_tokens = estimate_tokens(raw_colored_output)
    stripped_only = strip_ansi(raw_colored_output)
    stripped_tokens = estimate_tokens(stripped_only)
    compacted = compact_diagnostic(raw_colored_output, max_tokens=max_tokens)
    compacted_tokens = estimate_tokens(compacted)
    reduction_pct = round(((raw_tokens - compacted_tokens) / max(1, raw_tokens)) * 100.0, 1)
    return {
        "raw_tokens": raw_tokens,
        "stripped_only_tokens": stripped_tokens,
        "ansi_overhead_tokens": max(0, raw_tokens - stripped_tokens),
        "compacted_tokens": compacted_tokens,
        "under_400_token_cap": compacted_tokens < 400,
        "total_reduction_pct": reduction_pct,
        "compacted_text": compacted,
    }


def evaluate_post_tool_preflight(
    payload: dict[str, Any],
    *,
    max_tokens: int = DEFAULT_MAX_DIAGNOSTIC_TOKENS,
    legacy_exit1_bug: bool = False,
    run_pytest_path: Path | None = None,
) -> PreflightResult:
    """Run deterministic pre-flight checks for a PostToolUse file-edit payload.

    Args:
        payload: Parsed Claude Code PostToolUse JSON containing `tool_input.file_path`.
        max_tokens: Maximum allowed diagnostic token budget (<400).
        legacy_exit1_bug: Break-It-On-Purpose flag returning exit code 1 instead of 2 on failure.
        run_pytest_path: Optional targeted pytest file/directory to execute with
            `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` after linting passes.

    Returns:
        PreflightResult detailing pass/fail status, exit code, checker used, and compact stderr.
    """
    tool_input = payload.get("tool_input") or {}
    raw_file = str(tool_input.get("file_path") or tool_input.get("path") or "").strip()
    if not raw_file or not raw_file.lower().endswith(".py"):
        return PreflightResult(
            passed=True,
            exit_code=EXIT_ALLOW,
            checker_used="skipped_non_python",
            stderr_message="",
            stderr_tokens=0,
        )

    target_path = Path(raw_file)
    if not target_path.exists():
        return PreflightResult(
            passed=True,
            exit_code=EXIT_ALLOW,
            checker_used="skipped_missing",
            stderr_message="",
            stderr_tokens=0,
        )

    block_code = EXIT_NON_BLOCKING_ERROR if legacy_exit1_bug else EXIT_BLOCK_FEEDBACK
    child_env = os.environ.copy()
    # Disable color and slow global pytest11 plugin autoloading on Windows/CI
    child_env["NO_COLOR"] = "1"
    child_env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"

    ruff_bin = shutil.which("ruff")
    diagnostics: list[str] = []
    checker_used = "builtin_ast"

    if ruff_bin:
        checker_used = "ruff"
        proc = subprocess.run(
            [ruff_bin, "check", "--color", "never", "--output-format", "concise", str(target_path)],
            capture_output=True,
            text=True,
            env=child_env,
            check=False,
        )
        if proc.returncode != 0:
            combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part.strip())
            diagnostics.append(combined)
    else:
        findings = run_builtin_python_preflight(target_path)
        if findings:
            diagnostics.extend(findings)

    # Optionally run a targeted, plugin-isolated pytest check when lint is clean
    if not diagnostics and run_pytest_path is not None and run_pytest_path.exists():
        checker_used = f"{checker_used}+pytest"
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "--color=no", "--tb=short", str(run_pytest_path)],
            capture_output=True,
            text=True,
            env=child_env,
            check=False,
        )
        if proc.returncode != 0:
            combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part.strip())
            diagnostics.append(combined)

    if not diagnostics:
        return PreflightResult(
            passed=True,
            exit_code=EXIT_ALLOW,
            checker_used=checker_used,
            stderr_message="",
            stderr_tokens=0,
        )

    header = f"PREFLIGHT FAILED ({checker_used}) — fix before continuing:\n"
    compacted = compact_diagnostic(header + "\n".join(diagnostics), max_tokens=max_tokens)
    return PreflightResult(
        passed=False,
        exit_code=block_code,
        checker_used=checker_used,
        stderr_message=compacted,
        stderr_tokens=estimate_tokens(compacted),
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for Claude Code PostToolUse pre-flight checks.

    Args:
        argv: Optional CLI arguments for testing.

    Returns:
        Exit code `0` when checks pass, `2` to block and return compact stderr to Claude
        (or `1` only when `--legacy-exit1-bug` is enabled for testing).
    """
    parser = argparse.ArgumentParser(description="PostToolUse zero-LLM pre-flight hook (exit code 2).")
    parser.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_DIAGNOSTIC_TOKENS)
    parser.add_argument("--pytest-target", type=Path, default=None)
    parser.add_argument("--legacy-exit1-bug", action="store_true")
    args = parser.parse_args(argv)

    env_legacy = os.environ.get("HOOK_EXIT_MODE", "").strip().lower() == "legacy_exit1"
    payload = read_hook_payload()
    result = evaluate_post_tool_preflight(
        payload,
        max_tokens=args.max_tokens,
        legacy_exit1_bug=(args.legacy_exit1_bug or env_legacy),
        run_pytest_path=args.pytest_target,
    )
    if not result.passed:
        print(result.stderr_message, file=sys.stderr)
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
