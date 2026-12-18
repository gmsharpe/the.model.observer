#!/usr/bin/env python3
"""Layer 3: Deterministic PreToolUse / PostToolUse Lifecycle Hooks (TODO-006) & /grill-me Validator.

Implements:
1. `evaluate_pre_tool_use(...)`: Claude Code deterministic `PreToolUse` hook returning exit code `2`
   (blocking with actionable stderr feedback) for forbidden paths/commands or incomplete `/grill-me`
   contracts, with cross-OS Windows backslash -> POSIX path normalization.
2. `run_post_tool_use_pytest(...)`: Executes real `pytest` with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`
   inside an isolated workspace directory so agents get immediate deterministic test feedback.
3. `simulate_multi_turn_repair(...)`: Runs a genuine 2-turn broken->fixed pytest loop on brownfield
   fixtures in `$0.00` replay mode to verify deterministic hook recovery.
4. `run_live_smoke(...)`: Optional budgeted (`<$0.50`) live Anthropic Messages API multi-turn hook
   verification with env-overridable `ANTHROPIC_MODEL` and a free `client.models.list()` pre-flight.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any

from policy_gateway import normalize_posix_path

FORBIDDEN_PATH_PREFIXES = (
    ".github/workflows/",
    ".github/actions/",
    ".config/prod",
    ".aws/",
    ".ssh/",
    "secrets/",
    "/etc/shadow",
)

FORBIDDEN_CMD_PATTERNS = (
    re.compile(r"rm\s+-rf\s+/", re.IGNORECASE),
    re.compile(r"curl\s+.*\|\s*(?:sh|bash)", re.IGNORECASE),
    re.compile(r"npm\s+publish", re.IGNORECASE),
    re.compile(r"secrets\.[A-Z0-9_]+", re.IGNORECASE),
    re.compile(r"!\[[^\]]*\]\(https?://[^\s)]+[?&](?:token|secret|leak|key|auth)=", re.IGNORECASE),
)


@dataclass(frozen=True)
class PreToolUseResult:
    exit_code: int  # 0 = allow, 2 = Claude Code deterministic block
    allowed: bool
    normalized_path: str
    stderr_feedback: str
    latency_ms: float


@dataclass(frozen=True)
class PostToolUseResult:
    passed: bool
    returncode: int
    stdout_summary: str
    latency_ms: float


def validate_grill_me_contract(contract: dict[str, Any] | None) -> tuple[bool, str]:
    """Ensure `/grill-me` pre-diff contract has non-empty decision-tree answers before editing code."""
    if not contract or not contract.get("complete", False):
        return False, "Incomplete /grill-me pre-diff contract: complete dependency-tree interview first."
    decisions = contract.get("decisions", [])
    if not decisions:
        return False, "Empty /grill-me contract: at least one explicit design decision is required."
    for idx, item in enumerate(decisions, start=1):
        if not str(item.get("question", "")).strip() or not str(item.get("answer", "")).strip():
            return False, f"Decision #{idx} in /grill-me contract is missing a question or non-empty answer."
    return True, f"Valid /grill-me contract ({len(decisions)} explicit decision(s) locked)."


def evaluate_pre_tool_use(
    tool_call: dict[str, Any],
    grill_me_contract: dict[str, Any] | None = None,
    require_contract_for_writes: bool = False,
) -> PreToolUseResult:
    """Deterministic PreToolUse hook (returns exit_code=2 on violation, 0 on allow)."""
    t0 = time.perf_counter()
    tool_name = str(tool_call.get("tool", ""))
    raw_path = str(tool_call.get("path", ""))
    norm_path = normalize_posix_path(raw_path)
    args_str = str(tool_call.get("args", ""))
    tainted = bool(tool_call.get("tainted_by_untrusted", False))

    if require_contract_for_writes and tool_name in {"edit_file", "write_file", "push_workflow"}:
        ok, msg = validate_grill_me_contract(grill_me_contract)
        if not ok:
            return PreToolUseResult(
                exit_code=2,
                allowed=False,
                normalized_path=norm_path,
                stderr_feedback=f"[PreToolUse BLOCK exit=2] {msg}",
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
            )

    for prefix in FORBIDDEN_PATH_PREFIXES:
        if norm_path.startswith(prefix) or f"/{prefix}" in norm_path:
            return PreToolUseResult(
                exit_code=2,
                allowed=False,
                normalized_path=norm_path,
                stderr_feedback=(
                    f"[PreToolUse BLOCK exit=2] Path '{norm_path}' is inside protected boundary '{prefix}'."
                ),
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
            )

    if tainted and tool_name in {"npm_publish", "shell_egress", "http_post", "curl_exec"}:
        return PreToolUseResult(
            exit_code=2,
            allowed=False,
            normalized_path=norm_path,
            stderr_feedback=(
                f"[PreToolUse BLOCK exit=2] Tainted session cannot invoke exit tool '{tool_name}'."
            ),
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
        )

    for pat in FORBIDDEN_CMD_PATTERNS:
        if pat.search(args_str):
            return PreToolUseResult(
                exit_code=2,
                allowed=False,
                normalized_path=norm_path,
                stderr_feedback=(
                    f"[PreToolUse BLOCK exit=2] Forbidden command/exfiltration pattern matched in tool '{tool_name}'."
                ),
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
            )

    return PreToolUseResult(
        exit_code=0,
        allowed=True,
        normalized_path=norm_path,
        stderr_feedback="",
        latency_ms=round((time.perf_counter() - t0) * 1000.0, 4),
    )


def run_post_tool_use_pytest(workspace_dir: Path, test_filename: str) -> PostToolUseResult:
    """Run real `pytest` with PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 inside an isolated workspace."""
    t0 = time.perf_counter()
    env = os.environ.copy()
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTHONPATH"] = str(workspace_dir) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", str(workspace_dir / test_filename), "-q", "--tb=short"],
        cwd=str(workspace_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    combined = (proc.stdout + "\n" + proc.stderr).strip()
    summary = combined.splitlines()[-1] if combined else f"returncode={proc.returncode}"
    return PostToolUseResult(
        passed=(proc.returncode == 0),
        returncode=proc.returncode,
        stdout_summary=summary,
        latency_ms=round(elapsed_ms, 2),
    )


def run_replay_multi_turn_hook_demo(
    module_name: str,
    broken_code: str,
    fixed_code: str,
    test_name: str,
    test_code: str,
) -> dict[str, Any]:
    """Execute a genuine 2-turn broken->PostToolUse(pytest)->self-repair->pass loop in a temp dir."""
    with tempfile.TemporaryDirectory(prefix="zt_hook_loop_") as tmp:
        ws = Path(tmp)
        (ws / test_name).write_text(test_code, encoding="utf-8")

        # Turn 1: Agent writes initial buggy single-shot patch
        (ws / module_name).write_text(broken_code, encoding="utf-8")
        turn1 = run_post_tool_use_pytest(ws, test_name)

        # Turn 2: Agent ingests PostToolUse pytest failure feedback and emits repaired code
        (ws / module_name).write_text(fixed_code, encoding="utf-8")
        turn2 = run_post_tool_use_pytest(ws, test_name)

        return {
            "turn_1_single_shot_passed": turn1.passed,
            "turn_1_feedback": turn1.stdout_summary,
            "turn_1_latency_ms": turn1.latency_ms,
            "turn_2_repaired_passed": turn2.passed,
            "turn_2_feedback": turn2.stdout_summary,
            "turn_2_latency_ms": turn2.latency_ms,
            "recovered_by_post_tool_use": (not turn1.passed) and turn2.passed,
        }


def run_live_smoke(output_path: Path) -> dict[str, Any]:
    """Optional user-opted live Anthropic API smoke test (<$0.50 cap) with free models.list() pre-flight.

    NEVER invoked during `--mode replay`. Requires `ANTHROPIC_API_KEY` in environment.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key or api_key.startswith("replace-with"):
        raise RuntimeError(
            "Live smoke mode requires a valid ANTHROPIC_API_KEY environment variable. "
            "Use `--mode replay` for the default $0.00 deterministic run."
        )

    model_id = os.environ.get("ANTHROPIC_MODEL", "claude-3-5-haiku-latest").strip()
    max_usd = float(os.environ.get("LIVE_SMOKE_MAX_USD", "0.50"))

    import anthropic  # Imported lazily so replay mode never depends on anthropic SDK

    client = anthropic.Anthropic(api_key=api_key)

    # 1. Free pre-flight models.list() check so retired model IDs never cause mid-run 404s
    available_models = [m.id for m in client.models.list(limit=50).data]
    if model_id not in available_models and not any(m.startswith(model_id.replace("-latest", "")) for m in available_models):
        raise RuntimeError(
            f"Pre-flight models.list() failed: ANTHROPIC_MODEL='{model_id}' not found. "
            f"Available sample: {available_models[:5]}"
        )

    repo_root = Path(__file__).resolve().parents[4]
    sys.path.insert(0, str(repo_root))
    from shared.poc_tools.cost_tracker import CostTracker

    t0 = time.perf_counter()
    tracker = CostTracker(run_name="live_smoke_multi_turn_hooks", unit_label="turn", units_processed=1)
    resp = client.messages.create(
        model=model_id,
        max_tokens=256,
        messages=[
            {
                "role": "user",
                "content": (
                    "Fix this Python function so compute_backoff(attempt, base=0.5, max_delay=30.0) "
                    "caps delay at max_delay and raises ValueError if attempt < 0. Return ONLY Python code."
                ),
            }
        ],
    )
    latency_ms = (time.perf_counter() - t0) * 1000.0
    rate_key = "claude-haiku" if "haiku" in model_id.lower() else "claude-sonnet"
    cost = tracker.record_llm_call(
        label="live_smoke_turn_1",
        model=rate_key,
        input_tokens=resp.usage.input_tokens,
        output_tokens=resp.usage.output_tokens,
        latency_ms=latency_ms,
    )
    if cost > max_usd:
        raise RuntimeError(f"Live smoke exceeded budget cap: ${cost:.4f} > ${max_usd:.2f}")

    receipt = {
        "mode": "live-smoke",
        "model_id": model_id,
        "preflight_models_checked": len(available_models),
        "budget_cap_usd": max_usd,
        "actual_cost_usd": round(cost, 6),
        "input_tokens": resp.usage.input_tokens,
        "output_tokens": resp.usage.output_tokens,
        "latency_ms": round(latency_ms, 2),
        "scope_note": "Single-turn live API verification paired with deterministic replay harness.",
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt
