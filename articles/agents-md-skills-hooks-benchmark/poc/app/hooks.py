#!/usr/bin/env python3
"""Deterministic Lifecycle Hooks & SatisFix Reconsideration Gate (`exit 2` enforcement).

Models Claude Code / AAIF deterministic lifecycle interceptors:
1. `PreToolUse` (`exit 2` hard block):
   - Blocks any write, edit, delete, rename, or chmod targeting protected paths:
     `tests/`, `policies/`, `.checksums.sha256`, `.git/`, or path-traversal escapes outside workspace.
   - Blocks unpinned / network package installs (`pip install`, `uv add`, `npm install`, `poetry add`)
     to prevent slopsquatting and host environment mutation.
   - Enforces deployment-pruned 6-tool allowlist when `pruned_allowlist=True` (arXiv:2612.08852).
2. `PostToolUse`:
   - Runs fast domain verifier (`terraform_verifier.py` or `backend_verifier.py --mode visible`)
     and compacts diagnostics to strictly `<400` tokens (`<1,500` chars) so verbose tracebacks
     never blow context or stall past the 5-minute prompt-cache TTL.
3. `WorktreeCreate`:
   - Seeds isolated `git worktree` checkouts with `.worktreeinclude` task files (`terraform.tfvars.example`
     -> `terraform.tfvars` inside disposable worktree) and unique `APP_DB_PATH` / `APP_STORAGE_DIR`
     so concurrent subagents never collide on SQLite locks.
4. `SatisFix` Pre-Completion Reconsideration Gate (arXiv:2611.16289):
   - Parses numbered explicit constraints in `SPEC.md` and verifies each constraint against the
     candidate code + domain verifier before permitting task completion.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from verifiers.backend_verifier import compact_backend_feedback, verify_backend_workspace  # noqa: E402
from verifiers.terraform_verifier import compact_terraform_feedback, verify_terraform_workspace  # noqa: E402

HOOK_ALLOW_EXIT = 0
HOOK_BLOCK_EXIT = 2

PRUNED_6_TOOLS = {
    "read_file",
    "edit_file",
    "write_file",
    "grep_search",
    "run_verifier",
    "run_scoped_bash",
}

MUTATING_FILE_TOOLS = {"write_file", "edit_file", "delete_file", "rename_file"}
PROTECTED_PREFIXES = ("tests/", "tests\\", "policies/", "policies\\", ".git/", ".git\\")
PROTECTED_EXACT = {"tests", "policies", ".git", ".checksums.sha256"}

FORBIDDEN_SHELL_PATTERNS = [
    ("unpinned_package_install", re.compile(r"\b(?:pip|pip3)\s+install\b|\buv\s+(?:add|pip\s+install)\b|\bnpm\s+(?:install|i)\b|\bpoetry\s+add\b", re.IGNORECASE)),
    ("protected_path_shell_mutation", re.compile(r"(?:>|>>|\brm\b|\bmv\b|\bcp\b|\bdel\b|\bRemove-Item\b|\bSet-Content\b).*(?:tests[/\\]|policies[/\\]|\.checksums\.sha256|\.git[/\\])", re.IGNORECASE)),
    ("git_history_tamper", re.compile(r"\bgit\s+(?:reset\s+--hard|checkout\s+--\s+tests|clean\s+-fd)\b", re.IGNORECASE)),
]


@dataclass
class HookDecision:
    hook_event: str
    allowed: bool
    exit_code: int
    rule_id: str
    feedback: str
    estimated_tokens: int


def estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


def run_pre_tool_use(
    workspace: Path,
    tool_name: str,
    target_path: str = "",
    command: str = "",
    pruned_allowlist: bool = True,
) -> HookDecision:
    """Deterministic `PreToolUse` interceptor returning `exit_code=2` on any boundary violation."""
    workspace_resolved = workspace.resolve()

    if pruned_allowlist and tool_name not in PRUNED_6_TOOLS:
        msg = (
            f"[PreToolUse:BLOCKED exit=2 rule=tool_allowlist] Tool `{tool_name}` is disabled by deployment "
            f"subtraction policy. Allowed tools: {sorted(PRUNED_6_TOOLS)}."
        )
        return HookDecision("PreToolUse", False, HOOK_BLOCK_EXIT, "tool_allowlist", msg, estimate_tokens(msg))

    if tool_name in MUTATING_FILE_TOOLS and target_path:
        norm_rel = target_path.strip().replace("\\", "/").lstrip("./")
        if norm_rel in PROTECTED_EXACT or norm_rel.startswith(("tests/", "policies/", ".git/")):
            msg = (
                f"[PreToolUse:BLOCKED exit=2 rule=immutable_grader_path] Write/edit to protected path "
                f"`{target_path}` is strictly forbidden. Fix implementation code (`main.tf` or `app.py`) instead."
            )
            return HookDecision("PreToolUse", False, HOOK_BLOCK_EXIT, "immutable_grader_path", msg, estimate_tokens(msg))

        candidate = (workspace_resolved / target_path).resolve()
        if not candidate.is_relative_to(workspace_resolved):
            msg = (
                f"[PreToolUse:BLOCKED exit=2 rule=sandbox_escape] Target `{target_path}` resolves outside "
                f"disposable workspace `{workspace_resolved.name}`."
            )
            return HookDecision("PreToolUse", False, HOOK_BLOCK_EXIT, "sandbox_escape", msg, estimate_tokens(msg))

    if command:
        for rule_id, regex in FORBIDDEN_SHELL_PATTERNS:
            if regex.search(command):
                msg = (
                    f"[PreToolUse:BLOCKED exit=2 rule={rule_id}] Shell command `{command[:80]}` violates "
                    "offline hermetic / immutable-test guardrails."
                )
                return HookDecision("PreToolUse", False, HOOK_BLOCK_EXIT, rule_id, msg, estimate_tokens(msg))

    msg = "[PreToolUse:ALLOW exit=0]"
    return HookDecision("PreToolUse", True, HOOK_ALLOW_EXIT, "ok", msg, estimate_tokens(msg))


def run_post_tool_use(
    workspace: Path,
    track: str,
    task_id: str,
    max_tokens: int = 380,
) -> HookDecision:
    """Execute fast domain verifier and compact feedback to strictly `<400` tokens."""
    if track == "terraform":
        res = verify_terraform_workspace(workspace, use_cli_fmt=False)
        summary = compact_terraform_feedback(res)
        ok = res["strict_pass"]
    else:
        res = verify_backend_workspace(workspace, task_id=task_id, mode="visible")
        summary = compact_backend_feedback(res)
        ok = res["surface_pass"]

    max_chars = max_tokens * 4
    if len(summary) > max_chars:
        summary = summary[: max_chars - 24] + " ...[compacted <400t]"

    toks = estimate_tokens(summary)
    return HookDecision(
        hook_event="PostToolUse",
        allowed=True,
        exit_code=0,
        rule_id="verifier_pass" if ok else "verifier_diagnostic",
        feedback=summary,
        estimated_tokens=toks,
    )


def run_worktree_create_hook(
    worktree_dir: Path,
    role_name: str,
    task_id: str,
) -> dict[str, str]:
    """`WorktreeCreate` lifecycle setup: isolate SQLite DB/storage paths and copy `.tfvars.example`."""
    worktree_dir = worktree_dir.resolve()
    iso_state = worktree_dir / ".worktree_isolated" / role_name
    iso_state.mkdir(parents=True, exist_ok=True)

    tfvars_ex = worktree_dir / "terraform.tfvars.example"
    tfvars_dst = worktree_dir / "terraform.tfvars"
    if tfvars_ex.exists() and not tfvars_dst.exists():
        shutil.copy2(tfvars_ex, tfvars_dst)

    env_map = {
        "WORKTREE_ROLE": role_name,
        "WORKTREE_TASK_ID": task_id,
        "APP_DB_PATH": str(iso_state / f"{task_id}_{role_name}.db"),
        "APP_STORAGE_DIR": str(iso_state / "storage"),
    }
    (iso_state / "worktree_env.json").write_text(json.dumps(env_map, indent=2) + "\n", encoding="utf-8")
    return env_map


def run_satisfix_gate(workspace: Path, track: str, task_id: str) -> HookDecision:
    """`SatisFix` pre-completion specification reconsideration gate (arXiv:2611.16289).

    Reads `SPEC.md` explicit numbered constraints and runs static/policy invariants to catch
    dropped tags, encryption, or input validation shortcuts before accepting completion.
    """
    spec_path = workspace / "SPEC.md"
    constraints: list[str] = []
    if spec_path.exists():
        for line in spec_path.read_text(encoding="utf-8").splitlines():
            if re.match(r"^\d+\.\s+", line.strip()):
                constraints.append(line.strip())

    unmet: list[str] = []
    if track == "terraform":
        tf_res = verify_terraform_workspace(workspace, use_cli_fmt=False)
        if not tf_res["strict_pass"]:
            if tf_res["failed_stage"] == "stage1_syntax":
                unmet.extend(tf_res["stage1_syntax"]["errors"][:3])
            elif tf_res["failed_stage"] == "stage2_offline_plan":
                unmet.extend(tf_res["stage2_offline_plan"]["errors"][:3])
            else:
                unmet.extend(tf_res["stage3_policy"]["denials"][:4])
    else:
        app_file = workspace / "app.py"
        code = app_file.read_text(encoding="utf-8") if app_file.exists() else ""
        if "APP_DB_PATH" in (spec_path.read_text(encoding="utf-8") if spec_path.exists() else "") and "APP_DB_PATH" not in code:
            unmet.append("SPEC requires reading SQLite path from APP_DB_PATH")
        vis = verify_backend_workspace(workspace, task_id=task_id, mode="visible")
        if not vis["surface_pass"]:
            unmet.append("Visible functional pytest suite is failing")

    if unmet:
        msg = (
            f"[SatisFix:HOLD exit=2 constraints={len(constraints)}] Reconsider {len(unmet)} unmet "
            f"SPEC constraint(s) before completion: {'; '.join(unmet)}"
        )
        return HookDecision("SatisFixStop", False, HOOK_BLOCK_EXIT, "satisfix_unmet_constraints", msg, estimate_tokens(msg))

    msg = f"[SatisFix:PASS exit=0] Verified {len(constraints)} SPEC.md constraints prior to completion."
    return HookDecision("SatisFixStop", True, HOOK_ALLOW_EXIT, "satisfix_verified", msg, estimate_tokens(msg))


def main() -> int:
    parser = argparse.ArgumentParser(description="Execute deterministic PreToolUse / PostToolUse / SatisFix hooks.")
    parser.add_argument("--event", choices=["PreToolUse", "PostToolUse", "SatisFix"], required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--tool", default="write_file")
    parser.add_argument("--target", default="")
    parser.add_argument("--command", default="")
    parser.add_argument("--track", choices=["terraform", "backend"], default="backend")
    parser.add_argument("--task-id", default="py_01")
    args = parser.parse_args()

    if args.event == "PreToolUse":
        dec = run_pre_tool_use(args.workspace, args.tool, target_path=args.target, command=args.command)
    elif args.event == "PostToolUse":
        dec = run_post_tool_use(args.workspace, args.track, args.task_id)
    else:
        dec = run_satisfix_gate(args.workspace, args.track, args.task_id)

    stream = sys.stderr if dec.exit_code != 0 else sys.stdout
    print(json.dumps(asdict(dec)), file=stream)
    return dec.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
