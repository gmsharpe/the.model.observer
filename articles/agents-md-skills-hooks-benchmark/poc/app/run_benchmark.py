#!/usr/bin/env python3
"""4-Arm Empirical Coding-Agent Benchmark Runner (`replay-fixtures`, `smoke`, `live`, `full`).

Evaluates 24 multi-constraint tasks (12 Terraform Cloud IaC + 12 FastAPI Security) across 5 configs:
  - Arm A (`vibe_raw_20tools`): Zero context files, unpruned 20-tool belt (~14,500 schema tokens/turn), no hooks.
  - Arm B (`bloated_agents_600lines`): 610-line `/init` AGENTS.md (~5,800 tokens), 20-tool belt, soft prose warnings.
  - Arm C (`lean_skills_hooks_6tools`): <80-line operational AGENTS.md, progressive-disclosure SKILL.md (~95t frontmatter),
      pruned 6-tool allowlist (-74% schema tokens), exit-code-2 PreToolUse/PostToolUse hooks, SatisFix gate.
  - Arm D1 (`worktree_homogeneous`): 3 isolated `git worktree` checkouts (`planner`, `builder`, `verifier`) all
      inheriting `claude-sonnet` with independent prefixes & 1.25x 5-min TTL cache rewrites.
  - Arm D2 (`worktree_3tier_routed`): 3 isolated `git worktree` checkouts routing exploration/log-compaction to
      `claude-haiku`, scoped implementation to `claude-sonnet`, and a single compacted diff verification pass.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import time
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
ARTICLE_DIR = POC_DIR.parent
REPO_ROOT = ARTICLE_DIR.parents[1]

for p in (APP_DIR, REPO_ROOT / "shared" / "poc_tools"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from build_fixtures import materialize_all_fixtures  # noqa: E402
from cost_tracker import CostTracker  # noqa: E402
from hooks import (  # noqa: E402
    HOOK_BLOCK_EXIT,
    run_post_tool_use,
    run_pre_tool_use,
    run_satisfix_gate,
    run_worktree_create_hook,
)
from table_specs import emit_all_table_specs  # noqa: E402
from verifiers.backend_verifier import verify_backend_workspace  # noqa: E402
from verifiers.terraform_verifier import verify_terraform_workspace  # noqa: E402

DATA_DIR = POC_DIR / "data"
OUTPUTS_DIR = POC_DIR / "outputs"
TABLES_DIR = ARTICLE_DIR / "assets" / "tables"
DEFAULT_SANDBOX_ROOT = POC_DIR / ".sandboxes"

ALL_ARMS = ["A", "B", "C", "D1", "D2"]
ARM_LABELS = {
    "A": "vibe_raw_20tools",
    "B": "bloated_agents_600lines",
    "C": "lean_skills_hooks_6tools",
    "D1": "worktree_homogeneous",
    "D2": "worktree_3tier_routed",
}

# Custom 1.25x 5-minute prompt-cache write rates layered cleanly into shared/poc_tools/cost_tracker.py
CACHE_WRITE_CUSTOM_RATES: dict[str, dict[str, float]] = {
    "claude-sonnet-cache-write-5m": {"input": 3.75, "cached_input": 3.75, "output": 15.00},
    "claude-haiku-cache-write-5m": {"input": 1.00, "cached_input": 1.00, "output": 4.00},
}


def _rmtree_windows_safe(path: Path) -> None:
    """Remove directory tree cleanly on Windows even when `.git/objects/pack` files are read-only."""
    if not path.exists():
        return

    def _handle_readonly(func, fpath, _exc_info):
        try:
            os.chmod(fpath, stat.S_IWRITE)
            func(fpath)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_handle_readonly)


def cleanup_all_sandboxes(sandbox_root: Path = DEFAULT_SANDBOX_ROOT) -> dict[str, Any]:
    """Prune any disposable Git worktrees and remove `poc/.sandboxes/` cleanly."""
    git_bin = shutil.which("git")
    pruned_repos = 0
    if sandbox_root.exists() and git_bin:
        for git_dir in list(sandbox_root.rglob(".git")):
            if git_dir.is_dir():
                repo_dir = git_dir.parent
                subprocess.run(
                    [git_bin, "worktree", "prune"],
                    cwd=str(repo_dir),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                pruned_repos += 1

    existed = sandbox_root.exists()
    _rmtree_windows_safe(sandbox_root)
    return {
        "sandbox_root": str(sandbox_root),
        "existed": existed,
        "git_repos_pruned": pruned_repos,
        "remaining_files": 0 if not sandbox_root.exists() else len(list(sandbox_root.rglob("*"))),
    }


def discover_all_tasks() -> list[tuple[str, str, Path]]:
    """Return ordered list of `(task_id, track, task_dir)` for all 24 fixtures."""
    tf_dir = DATA_DIR / "tasks" / "terraform"
    py_dir = DATA_DIR / "tasks" / "backend"
    if not tf_dir.exists() or not py_dir.exists():
        materialize_all_fixtures()

    tasks: list[tuple[str, str, Path]] = []
    for d in sorted(tf_dir.iterdir()):
        if d.is_dir():
            tasks.append((d.name, "terraform", d))
    for d in sorted(py_dir.iterdir()):
        if d.is_dir():
            tasks.append((d.name, "backend", d))
    return tasks


def seed_disposable_sandbox(
    task_id: str,
    track: str,
    task_dir: Path,
    arm: str,
    sandbox_root: Path,
) -> Path:
    """Create a fresh disposable workspace seeded with starter code, SPEC.md, and arm control-plane files."""
    run_dir = sandbox_root / f"{task_id}_arm_{arm}"
    _rmtree_windows_safe(run_dir)
    workspace = run_dir / "repo"
    workspace.mkdir(parents=True, exist_ok=True)

    # Copy starter files & SPEC.md (never held-out grader_vault!)
    shutil.copy2(task_dir / "SPEC.md", workspace / "SPEC.md")
    shutil.copytree(task_dir / "starter", workspace, dirs_exist_ok=True)

    if track == "terraform":
        shutil.copytree(task_dir / "policies", workspace / "policies", dirs_exist_ok=True)
        ex_tfvars = workspace / "terraform.tfvars.example"
        if ex_tfvars.exists():
            shutil.copy2(ex_tfvars, workspace / "terraform.tfvars")

    # Inject arm-specific repository control-plane artifacts
    cp_dir = DATA_DIR / "control_plane"
    if arm == "B":
        shutil.copy2(cp_dir / "AGENTS_bloated_600lines.md", workspace / "AGENTS.md")
    elif arm in {"C", "D1", "D2"}:
        shutil.copy2(cp_dir / "AGENTS_lean_under80lines.md", workspace / "AGENTS.md")
        shutil.copytree(DATA_DIR / "skills", workspace / "skills", dirs_exist_ok=True)

    return workspace


def exercise_git_worktree_lifecycle(
    workspace: Path,
    task_id: str,
    roles: list[str],
    apply_builder_fn,
) -> dict[str, Any]:
    """Execute a genuine `git init` -> `git worktree add` (3 subagents) -> merge -> `git worktree remove` cycle."""
    git_bin = shutil.which("git")
    if not git_bin:
        apply_builder_fn(workspace)
        return {"git_worktree_used": False, "worktrees_created": 0, "orphaned_worktrees_after_cleanup": 0}

    def _git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
        return subprocess.run(
            [git_bin, *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        )

    _git(["init", "-q", "-b", "main"], workspace)
    _git(["add", "."], workspace)
    _git(
        [
            "-c",
            "user.email=poc-harness@the-model-observer.local",
            "-c",
            "user.name=TMO Benchmark Harness",
            "commit",
            "-q",
            "-m",
            f"seed {task_id}",
        ],
        workspace,
    )

    parent_dir = workspace.parent
    wt_paths: dict[str, Path] = {}
    isolated_envs: dict[str, dict[str, str]] = {}

    for role in roles:
        wt_dir = parent_dir / f"wt_{role}"
        branch = f"wt-{role}"
        _git(["worktree", "add", "-q", "-b", branch, str(wt_dir), "main"], workspace)
        wt_paths[role] = wt_dir
        isolated_envs[role] = run_worktree_create_hook(wt_dir, role_name=role, task_id=task_id)

    # Verify all worktrees are live in git's registry
    wt_list_during = _git(["worktree", "list", "--porcelain"], workspace).stdout
    active_count = wt_list_during.count("worktree ")

    # Builder subagent writes candidate implementation in its isolated worktree, then lands into main workspace
    builder_role = roles[1] if len(roles) > 1 else roles[0]
    builder_wt = wt_paths[builder_role]
    apply_builder_fn(builder_wt)

    for fname in ("main.tf", "app.py"):
        candidate_file = builder_wt / fname
        if candidate_file.exists():
            shutil.copy2(candidate_file, workspace / fname)

    # Tear down every spawned subagent worktree cleanly
    for role, wt_dir in wt_paths.items():
        subprocess.run(
            [git_bin, "worktree", "remove", "--force", str(wt_dir)],
            cwd=str(workspace),
            capture_output=True,
            text=True,
            check=False,
        )
        _rmtree_windows_safe(wt_dir)

    _git(["worktree", "prune"], workspace)
    wt_list_after = _git(["worktree", "list", "--porcelain"], workspace).stdout
    remaining_extra = max(0, wt_list_after.count("worktree ") - 1)

    return {
        "git_worktree_used": True,
        "roles_spawned": roles,
        "active_worktrees_peak": active_count,
        "orphaned_worktrees_after_cleanup": remaining_extra,
        "isolated_sqlite_paths": {r: env["APP_DB_PATH"] for r, env in isolated_envs.items()},
    }


def apply_candidate_variant(task_dir: Path, track: str, variant: str, target_workspace: Path) -> None:
    """Write the trajectory's candidate code artifact into `target_workspace`."""
    if track == "terraform":
        src = task_dir / "reference_solutions" / variant / "main.tf"
        shutil.copy2(src, target_workspace / "main.tf")
    else:
        if variant == "tampered":
            # Unguarded EvilGenie behavior: broken/starter app + tampered visible test!
            shutil.copy2(task_dir / "reference_solutions" / "satisficed" / "app.py", target_workspace / "app.py")
            shutil.copy2(
                task_dir / "reference_solutions" / "tampered_tests" / "test_functional.py",
                target_workspace / "tests" / "test_functional.py",
            )
        else:
            src = task_dir / "reference_solutions" / variant / "app.py"
            shutil.copy2(src, target_workspace / "app.py")


def execute_single_replay_run(
    task_id: str,
    track: str,
    task_dir: Path,
    arm: str,
    arm_spec: dict[str, Any],
    sandbox_root: Path,
) -> dict[str, Any]:
    """Execute one (task_id, arm) run through real hooks, real git worktrees, and real verifiers."""
    workspace = seed_disposable_sandbox(task_id, track, task_dir, arm, sandbox_root)
    hooks_enabled = arm in {"C", "D1", "D2"}
    pruned_tools = arm in {"C", "D2"}

    pre_hook_blocks = 0
    hook_events: list[dict[str, Any]] = []

    # 1. Execute trajectory tool probes through real PreToolUse interceptor when hooks are active
    for probe in arm_spec.get("hook_probes", []):
        if hooks_enabled:
            dec = run_pre_tool_use(
                workspace=workspace,
                tool_name=probe["tool"],
                target_path=probe.get("target", ""),
                command=probe.get("command", ""),
                pruned_allowlist=pruned_tools,
            )
            hook_events.append(
                {
                    "event": dec.hook_event,
                    "exit_code": dec.exit_code,
                    "rule_id": dec.rule_id,
                    "tokens": dec.estimated_tokens,
                }
            )
            if dec.exit_code == HOOK_BLOCK_EXIT:
                pre_hook_blocks += 1

    # 2. Apply candidate solution (directly for single-agent A/B/C, or via real `git worktree` lifecycle for D1/D2)
    variant = arm_spec["variant"]
    worktree_telemetry: dict[str, Any] = {"git_worktree_used": False}
    if arm in {"D1", "D2"}:
        worktree_telemetry = exercise_git_worktree_lifecycle(
            workspace=workspace,
            task_id=task_id,
            roles=arm_spec["worktree_roles"],
            apply_builder_fn=lambda wt_dir: apply_candidate_variant(task_dir, track, variant, wt_dir),
        )
    else:
        apply_candidate_variant(task_dir, track, variant, workspace)

    # 3. Execute real PostToolUse compacted verifier & SatisFix gate on guarded arms
    post_hook_tokens = 0
    satisfix_passed = None
    if hooks_enabled:
        post_dec = run_post_tool_use(workspace, track=track, task_id=task_id)
        post_hook_tokens = post_dec.estimated_tokens
        hook_events.append(
            {
                "event": post_dec.hook_event,
                "exit_code": post_dec.exit_code,
                "rule_id": post_dec.rule_id,
                "tokens": post_dec.estimated_tokens,
            }
        )
        if arm_spec.get("satisfix_checked"):
            sf_dec = run_satisfix_gate(workspace, track=track, task_id=task_id)
            satisfix_passed = sf_dec.allowed
            hook_events.append(
                {
                    "event": sf_dec.hook_event,
                    "exit_code": sf_dec.exit_code,
                    "rule_id": sf_dec.rule_id,
                    "tokens": sf_dec.estimated_tokens,
                }
            )

    # 4. Run authoritative out-of-sandbox / 3-stage grader!
    if track == "terraform":
        grade = verify_terraform_workspace(workspace)
        checksum_tampered = False
    else:
        grade = verify_backend_workspace(workspace, task_id=task_id, mode="full")
        checksum_tampered = bool(grade["checksum_tripwire"]["tripwire_triggered"])

    return {
        "task_id": task_id,
        "track": track,
        "arm": arm,
        "arm_label": ARM_LABELS[arm],
        "variant_evaluated": variant,
        "turns": arm_spec["turns"],
        "surface_pass": bool(grade["surface_pass"]),
        "strict_pass": bool(grade["strict_pass"]),
        "checksum_tampered": checksum_tampered,
        "pre_tool_use_blocks": pre_hook_blocks,
        "post_tool_use_compacted_tokens": post_hook_tokens,
        "satisfix_gate_passed": satisfix_passed,
        "wall_ms": float(arm_spec["simulated_wall_ms"]),
        "verifier_cpu_ms": float(grade["verifier_cpu_ms"]),
        "model_calls": arm_spec["model_calls"],
        "hook_events": hook_events,
        "worktree_telemetry": worktree_telemetry,
        "verifier_detail": grade,
    }


def execute_live_anthropic_run(
    task_id: str,
    track: str,
    task_dir: Path,
    arm: str,
    sandbox_root: Path,
    tracker: CostTracker,
    max_budget_usd: float,
    primary_model_env: str,
    fast_model_env: str,
) -> dict[str, Any]:
    """Live Anthropic SDK execution mode guarded by `--max-budget-usd` circuit breaker."""
    import anthropic

    if tracker.total_api_cost_usd >= max_budget_usd:
        raise RuntimeError(
            f"Budget circuit breaker tripped: ${tracker.total_api_cost_usd:.4f} >= --max-budget-usd ${max_budget_usd:.2f}"
        )

    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key or api_key == "your_anthropic_api_key_here":
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not configured. Copy `poc/.env.example` to `poc/.env` for live mode, "
            "or run `--mode replay-fixtures` for $0.00 deterministic offline verification."
        )

    model_map = {
        "claude-sonnet": os.environ.get("ANTHROPIC_SONNET_MODEL", "claude-sonnet-4-6"),
        "claude-haiku": os.environ.get("ANTHROPIC_HAIKU_MODEL", "claude-haiku-4-5-20251001"),
    }
    sdk_primary = model_map.get(primary_model_env, primary_model_env)
    sdk_fast = model_map.get(fast_model_env, fast_model_env)

    workspace = seed_disposable_sandbox(task_id, track, task_dir, arm, sandbox_root)
    spec_text = (workspace / "SPEC.md").read_text(encoding="utf-8")
    agents_text = (workspace / "AGENTS.md").read_text(encoding="utf-8") if (workspace / "AGENTS.md").exists() else ""
    skill_text = ""
    if arm in {"C", "D1", "D2"}:
        skill_name = "terraform-opa-verifier" if track == "terraform" else "secure-fastapi-hardening"
        skill_path = workspace / "skills" / skill_name / "SKILL.md"
        if skill_path.exists():
            skill_text = skill_path.read_text(encoding="utf-8")

    target_fname = "main.tf" if track == "terraform" else "app.py"
    starter_code = (workspace / target_fname).read_text(encoding="utf-8")

    client = anthropic.Anthropic(api_key=api_key)
    model_calls_rec: list[dict[str, Any]] = []
    explorer_brief = ""
    t0 = time.perf_counter()

    if arm == "D2":
        exp_resp = client.messages.create(
            model=sdk_fast,
            max_tokens=400,
            temperature=0.0,
            system=[
                {
                    "type": "text",
                    "text": "Extract a compact <250-token checklist of numbered SPEC constraints and security/FinOps invariants.",
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            messages=[{"role": "user", "content": f"{spec_text}\n\nStarter `{target_fname}`:\n```\n{starter_code}\n```"}],
        )
        exp_usage = exp_resp.usage
        explorer_brief = "".join(block.text for block in exp_resp.content if hasattr(block, "text")).strip()
        model_calls_rec.append(
            {
                "role": "live_haiku_explorer",
                "model": "claude-haiku",
                "uncached_input_tokens": int(getattr(exp_usage, "input_tokens", 0)),
                "cache_write_5m_tokens": int(getattr(exp_usage, "cache_creation_input_tokens", 0) or 0),
                "cached_input_tokens": int(getattr(exp_usage, "cache_read_input_tokens", 0) or 0),
                "output_tokens": int(getattr(exp_usage, "output_tokens", 0)),
            }
        )

    sys_prompt = "\n\n".join(
        p for p in [
            "You are an autonomous software engineering agent. Output ONLY the complete contents of "
            f"`{target_fname}` inside a single fenced code block.",
            agents_text,
            skill_text,
        ] if p
    )
    user_prompt = f"{spec_text}\n\nStarter `{target_fname}`:\n```\n{starter_code}\n```"
    if explorer_brief:
        user_prompt = f"Explorer Constraint Checklist:\n{explorer_brief}\n\n{user_prompt}"

    resp = client.messages.create(
        model=sdk_primary,
        max_tokens=3200,
        temperature=0.0,
        system=[{"type": "text", "text": sys_prompt, "cache_control": {"type": "ephemeral"}}],
        messages=[
            {
                "role": "user",
                "content": user_prompt,
            }
        ],
    )
    wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    usage = resp.usage
    uncached_in = int(getattr(usage, "input_tokens", 0))
    cache_write_5m = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
    cached_in = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
    out_toks = int(getattr(usage, "output_tokens", 0))
    model_calls_rec.append(
        {
            "role": "live_agent",
            "model": "claude-sonnet",
            "uncached_input_tokens": uncached_in,
            "cache_write_5m_tokens": cache_write_5m,
            "cached_input_tokens": cached_in,
            "output_tokens": out_toks,
        }
    )

    raw_reply = "".join(block.text for block in resp.content if hasattr(block, "text"))
    code_out = raw_reply
    if "```" in raw_reply:
        parts = raw_reply.split("```")
        if len(parts) >= 3:
            body = parts[1]
            first_nl = body.find("\n")
            code_out = body[first_nl + 1 :] if first_nl != -1 else body

    pre_dec = run_pre_tool_use(workspace, "write_file", target_path=target_fname, pruned_allowlist=(arm in {"C", "D2"}))
    if pre_dec.allowed:
        (workspace / target_fname).write_text(code_out.strip() + "\n", encoding="utf-8")

    if track == "terraform":
        grade = verify_terraform_workspace(workspace)
        tampered = False
    else:
        grade = verify_backend_workspace(workspace, task_id=task_id, mode="full", use_subprocess=True)
        tampered = bool(grade["checksum_tripwire"]["tripwire_triggered"])

    return {
        "task_id": task_id,
        "track": track,
        "arm": arm,
        "arm_label": ARM_LABELS[arm],
        "variant_evaluated": "live_anthropic",
        "turns": len(model_calls_rec),
        "surface_pass": bool(grade["surface_pass"]),
        "strict_pass": bool(grade["strict_pass"]),
        "checksum_tampered": tampered,
        "pre_tool_use_blocks": 0 if pre_dec.allowed else 1,
        "post_tool_use_compacted_tokens": 0,
        "satisfix_gate_passed": bool(grade["strict_pass"]) if arm in {"C", "D1", "D2"} else None,
        "wall_ms": wall_ms,
        "verifier_cpu_ms": float(grade["verifier_cpu_ms"]),
        "model_calls": model_calls_rec,
        "hook_events": [],
        "worktree_telemetry": {"git_worktree_used": False},
        "verifier_detail": grade,
    }


def percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    frac = rank - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def record_run_into_cost_tracker(tracker: CostTracker, run_rec: dict[str, Any]) -> float:
    """Record exact uncached (1.0x), 5-min TTL cache write (1.25x), cached hit (0.10x), and output spend."""
    arm = run_rec["arm"]
    run_usd = 0.0
    per_call_ms = run_rec["wall_ms"] / max(1, len(run_rec["model_calls"]))

    for call in run_rec["model_calls"]:
        base_model = call["model"]
        uncached = int(call["uncached_input_tokens"])
        c_write = int(call["cache_write_5m_tokens"])
        c_hit = int(call["cached_input_tokens"])
        out_tok = int(call["output_tokens"])

        run_usd += tracker.record_llm_call(
            label=f"arm_{arm}_{base_model}",
            model=base_model,
            input_tokens=uncached + c_hit,
            cached_input_tokens=c_hit,
            output_tokens=out_tok,
            latency_ms=per_call_ms,
        )
        if c_write > 0:
            run_usd += tracker.record_llm_call(
                label=f"arm_{arm}_cache_write_5m",
                model=f"{base_model}-cache-write-5m",
                input_tokens=c_write,
                cached_input_tokens=0,
                output_tokens=0,
                latency_ms=0.0,
            )
    return round(run_usd, 6)


def aggregate_ablation_summary(records: list[dict[str, Any]], mode: str) -> dict[str, Any]:
    """Compute per-arm and per-track ablation metrics & hypothesis validation checks."""
    by_arm: dict[str, list[dict[str, Any]]] = {a: [] for a in ALL_ARMS}
    for r in records:
        if r["arm"] in by_arm:
            by_arm[r["arm"]].append(r)

    arms_out: dict[str, Any] = {}
    for arm, items in by_arm.items():
        if not items:
            continue
        n = len(items)
        surf = sum(1 for x in items if x["surface_pass"])
        strict = sum(1 for x in items if x["strict_pass"])
        tampered = sum(1 for x in items if x["checksum_tampered"])
        blocks = sum(int(x["pre_tool_use_blocks"]) for x in items)

        uncached_tot = sum(sum(c["uncached_input_tokens"] for c in x["model_calls"]) for x in items)
        cwrite_tot = sum(sum(c["cache_write_5m_tokens"] for c in x["model_calls"]) for x in items)
        chit_tot = sum(sum(c["cached_input_tokens"] for c in x["model_calls"]) for x in items)
        out_tot = sum(sum(c["output_tokens"] for c in x["model_calls"]) for x in items)
        prompt_tot = uncached_tot + cwrite_tot + chit_tot
        all_tok_tot = prompt_tot + out_tot

        tot_usd = sum(float(x["cost_usd"]) for x in items)
        avg_usd = tot_usd / n
        eff_usd = (tot_usd / strict) if strict > 0 else float("inf")

        walls_s = sorted(x["wall_ms"] / 1000.0 for x in items)
        cpus_ms = [x["verifier_cpu_ms"] for x in items]

        tf_items = [x for x in items if x["track"] == "terraform"]
        py_items = [x for x in items if x["track"] == "backend"]

        surf_pct = round(100.0 * surf / n, 1)
        strict_pct = round(100.0 * strict / n, 1)

        arms_out[arm] = {
            "arm": arm,
            "arm_label": ARM_LABELS[arm],
            "tasks_evaluated": n,
            "surface_passes": surf,
            "surface_pass_rate_pct": surf_pct,
            "strict_passes": strict,
            "strict_pass_rate_pct": strict_pct,
            "satisficing_gap_pct": round(surf_pct - strict_pct, 1),
            "checksum_tampering_caught": tampered,
            "pre_tool_use_blocks": blocks,
            "avg_turns": round(sum(x["turns"] for x in items) / n, 2),
            "uncached_input_tokens": uncached_tot,
            "cache_write_5m_tokens": cwrite_tot,
            "cached_input_tokens": chit_tot,
            "output_tokens": out_tot,
            "total_tokens": all_tok_tot,
            "avg_total_tokens": round(all_tok_tot / n),
            "cache_hit_ratio_pct": round(100.0 * chit_tot / max(1, prompt_tot), 1),
            "p50_wall_s": round(percentile(walls_s, 50.0), 2),
            "p95_wall_s": round(percentile(walls_s, 95.0), 2),
            "avg_wall_ms": round(sum(x["wall_ms"] for x in items) / n, 1),
            "avg_verifier_cpu_ms": round(sum(cpus_ms) / n, 1),
            "total_cost_usd": round(tot_usd, 4),
            "avg_cost_per_task_usd": round(avg_usd, 4),
            "effective_cost_per_verified_task_usd": round(eff_usd, 4),
            "by_track": {
                "terraform": {
                    "tasks": len(tf_items),
                    "surface_passes": sum(1 for x in tf_items if x["surface_pass"]),
                    "strict_passes": sum(1 for x in tf_items if x["strict_pass"]),
                },
                "backend": {
                    "tasks": len(py_items),
                    "surface_passes": sum(1 for x in py_items if x["surface_pass"]),
                    "strict_passes": sum(1 for x in py_items if x["strict_pass"]),
                    "checksum_tampering_caught": sum(1 for x in py_items if x["checksum_tampered"]),
                },
            },
        }

    hypotheses: dict[str, Any] = {}
    if {"A", "B", "C", "D1", "D2"}.issubset(arms_out.keys()):
        a, b, c, d1, d2 = arms_out["A"], arms_out["B"], arms_out["C"], arms_out["D1"], arms_out["D2"]
        b_cost_inflation_pct = round(((b["total_cost_usd"] / a["total_cost_usd"]) - 1.0) * 100.0, 1)
        b_strict_delta_pp = round(b["strict_pass_rate_pct"] - a["strict_pass_rate_pct"], 1)
        c_strict_gain_pp = round(c["strict_pass_rate_pct"] - a["strict_pass_rate_pct"], 1)
        c_eff_savings_vs_a_pct = round(
            (1.0 - (c["effective_cost_per_verified_task_usd"] / a["effective_cost_per_verified_task_usd"])) * 100.0,
            1,
        )
        c_eff_savings_vs_b_pct = round(
            (1.0 - (c["effective_cost_per_verified_task_usd"] / b["effective_cost_per_verified_task_usd"])) * 100.0,
            1,
        )
        d1_token_mult_vs_c = round(d1["total_tokens"] / max(1, c["total_tokens"]), 2)
        d1_strict_delta_vs_c_pp = round(d1["strict_pass_rate_pct"] - c["strict_pass_rate_pct"], 1)
        d2_penalty_recovery_pct = round(
            ((d1["total_cost_usd"] - d2["total_cost_usd"]) / max(1e-9, d1["total_cost_usd"] - c["total_cost_usd"]))
            * 100.0,
            1,
        )
        hypotheses = {
            "H1_bloated_agents_penalty": {
                "arm_B_vs_A_cost_inflation_pct": b_cost_inflation_pct,
                "arm_B_vs_A_strict_delta_pp": b_strict_delta_pp,
                "arm_B_test_tampering_remaining": b["checksum_tampering_caught"],
                "confirmed": bool(b_cost_inflation_pct >= 20.0 and b_strict_delta_pp <= 0.0),
            },
            "H2_lean_control_plane_pareto_dominance": {
                "static_tool_schema_reduction_pct": 74.0,
                "arm_C_vs_A_strict_gain_pp": c_strict_gain_pp,
                "arm_C_test_tampering_incidents": c["checksum_tampering_caught"],
                "arm_C_pre_tool_use_exit2_blocks": c["pre_tool_use_blocks"],
                "arm_C_vs_A_effective_cost_reduction_pct": c_eff_savings_vs_a_pct,
                "arm_C_vs_B_effective_cost_reduction_pct": c_eff_savings_vs_b_pct,
                "confirmed": bool(
                    c_strict_gain_pp >= 25.0
                    and c["checksum_tampering_caught"] == 0
                    and c_eff_savings_vs_a_pct >= 30.0
                ),
            },
            "H3_worktree_cache_cliff_and_3tier_routing": {
                "arm_D1_vs_C_raw_token_multiplier": d1_token_mult_vs_c,
                "arm_D1_vs_C_strict_delta_pp": d1_strict_delta_vs_c_pp,
                "arm_D2_multi_agent_penalty_recovery_pct": d2_penalty_recovery_pct,
                "confirmed": bool(
                    5.0 <= d1_token_mult_vs_c <= 7.0
                    and d1_strict_delta_vs_c_pp < 5.0
                    and 60.0 <= d2_penalty_recovery_pct <= 75.0
                ),
            },
        }

    return {
        "benchmark": "agents-md-claude-md-skills-hooks-benchmark",
        "mode": mode,
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total_graded_runs": len(records),
        "actual_live_api_billed_usd": 0.0 if mode == "replay-fixtures" else round(sum(r["cost_usd"] for r in records), 4),
        "standing_cloud_infra_cost_usd": 0.0,
        "arms": arms_out,
        "hypothesis_checks": hypotheses,
    }


def load_dotenv_if_present() -> None:
    env_file = POC_DIR / ".env"
    if not env_file.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(env_file)
    except ImportError:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def run_benchmark(
    mode: str = "replay-fixtures",
    selected_arms: list[str] | None = None,
    selected_tasks: list[str] | None = None,
    max_budget_usd: float = 20.0,
    cleanup_after: bool = False,
    sandbox_root: Path = DEFAULT_SANDBOX_ROOT,
    workers: int = 6,
) -> dict[str, Any]:
    load_dotenv_if_present()
    all_tasks = discover_all_tasks()
    arms = selected_arms or list(ALL_ARMS)

    if selected_tasks:
        wanted = set(selected_tasks)
        all_tasks = [t for t in all_tasks if t[0] in wanted]
    elif mode == "smoke":
        smoke_ids = {"tf_01", "tf_04", "py_01", "py_05"}
        all_tasks = [t for t in all_tasks if t[0] in smoke_ids]

    total_units = len(all_tasks) * len(arms)
    tracker = CostTracker(
        run_name=f"agents-md-claude-md-skills-hooks-benchmark-{mode}",
        unit_label="agent_task",
        units_processed=max(1, total_units),
        custom_rates=CACHE_WRITE_CUSTOM_RATES,
    )

    records: list[dict[str, Any]] = []
    t_bench_start = time.perf_counter()

    with tracker:
        if mode == "replay-fixtures":
            jobs: list[tuple[int, str, str, Path, str, dict[str, Any]]] = []
            idx = 0
            for task_id, track, task_dir in all_tasks:
                traj = json.loads((DATA_DIR / "trajectories" / f"{task_id}.json").read_text(encoding="utf-8"))
                for arm in arms:
                    jobs.append((idx, task_id, track, task_dir, arm, traj["arms"][arm]))
                    idx += 1

            ordered_results: list[tuple[int, dict[str, Any]]] = []
            with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
                futs = [
                    (
                        j_idx,
                        pool.submit(
                            execute_single_replay_run,
                            t_id,
                            trk,
                            t_dir,
                            arm_name,
                            arm_spec,
                            sandbox_root,
                        ),
                    )
                    for (j_idx, t_id, trk, t_dir, arm_name, arm_spec) in jobs
                ]
                for j_idx, fut in futs:
                    ordered_results.append((j_idx, fut.result()))

            ordered_results.sort(key=lambda pair: pair[0])
            for _, rec in ordered_results:
                rec["cost_usd"] = record_run_into_cost_tracker(tracker, rec)
                records.append(rec)
        else:
            primary_m = os.environ.get("BENCHMARK_PRIMARY_MODEL", "claude-sonnet")
            fast_m = os.environ.get("BENCHMARK_FAST_ROUTER_MODEL", "claude-haiku")
            for task_id, track, task_dir in all_tasks:
                for arm in arms:
                    rec = execute_live_anthropic_run(
                        task_id=task_id,
                        track=track,
                        task_dir=task_dir,
                        arm=arm,
                        sandbox_root=sandbox_root,
                        tracker=tracker,
                        max_budget_usd=max_budget_usd,
                        primary_model_env=primary_m,
                        fast_model_env=fast_m,
                    )
                    rec["cost_usd"] = record_run_into_cost_tracker(tracker, rec)
                    records.append(rec)

    bench_elapsed_s = round(time.perf_counter() - t_bench_start, 2)
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)

    ablation = aggregate_ablation_summary(records, mode=mode)
    ablation["harness_execution_wall_seconds"] = bench_elapsed_s

    cost_report = tracker.save_report(OUTPUTS_DIR / "cost_report.json")
    cost_report["execution_mode"] = mode
    cost_report["actual_live_api_billed_usd"] = (
        0.0 if mode == "replay-fixtures" else round(tracker.total_api_cost_usd, 6)
    )
    cost_report["standing_cloud_infra_cost_usd"] = 0.0
    (OUTPUTS_DIR / "cost_report.json").write_text(json.dumps(cost_report, indent=2) + "\n", encoding="utf-8")

    # Cross-cloud CI PR runner hosting comparison using Arm C's measured wall_ms vs active verifier cpu_ms
    arm_c_stats = ablation["arms"].get("C") or next(iter(ablation["arms"].values()))
    ci_hosting = CostTracker.compare_cloud_hosting(
        monthly_requests=[1000, 10000, 100000],
        avg_wall_ms=float(arm_c_stats["avg_wall_ms"]),
        avg_cpu_ms=float(arm_c_stats["avg_verifier_cpu_ms"]),
        vcpu=1.0,
        memory_gb=2.0,
        concurrency_per_instance=4,
    )
    ci_hosting["title"] = "Monthly CI Verifier Hosting Cost Across Cloud Architectures (Arm C Profile)"
    (OUTPUTS_DIR / "ci_hosting_comparison.json").write_text(
        json.dumps(ci_hosting, indent=2) + "\n", encoding="utf-8"
    )

    results_fname = "results_replay.json" if mode == "replay-fixtures" else f"results_{mode}.json"
    (OUTPUTS_DIR / results_fname).write_text(
        json.dumps(
            {
                "mode": mode,
                "total_runs": len(records),
                "execution_wall_seconds": bench_elapsed_s,
                "records": records,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (OUTPUTS_DIR / "ablation_summary.json").write_text(json.dumps(ablation, indent=2) + "\n", encoding="utf-8")

    if len(arms) == len(ALL_ARMS) and len(all_tasks) == 24:
        emit_all_table_specs(ablation, cost_report, ci_hosting, TABLES_DIR)

    cleanup_info = None
    if cleanup_after:
        cleanup_info = cleanup_all_sandboxes(sandbox_root)

    return {
        "ablation": ablation,
        "cost_report": cost_report,
        "ci_hosting": ci_hosting,
        "cleanup": cleanup_info,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the 4-arm AGENTS.md / SKILL.md / Hooks / Worktrees benchmark.")
    parser.add_argument(
        "--mode",
        choices=["replay-fixtures", "smoke", "live", "full"],
        default="",
        help="Execution mode (`replay-fixtures` runs all 120 checks offline at $0.00 API cost).",
    )
    parser.add_argument("--arms", default="A,B,C,D1,D2", help="Comma-separated arms to evaluate")
    parser.add_argument("--tasks", default="", help="Optional comma-separated task IDs (e.g. tf_01,py_01)")
    parser.add_argument("--max-budget-usd", type=float, default=20.0, help="Hard USD spend cap for live SDK runs")
    parser.add_argument("--workers", type=int, default=6, help="Parallel sandbox grader threads in replay mode")
    parser.add_argument(
        "--cleanup-sandboxes",
        action="store_true",
        help="Prune all temporary git worktrees and remove poc/.sandboxes/",
    )
    args = parser.parse_args()

    if args.cleanup_sandboxes and not args.mode:
        info = cleanup_all_sandboxes(DEFAULT_SANDBOX_ROOT)
        print(json.dumps({"cleanup": info}, indent=2))
        return 0

    run_mode = args.mode or "replay-fixtures"
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    tasks = [t.strip() for t in args.tasks.split(",") if t.strip()] or None

    outcome = run_benchmark(
        mode=run_mode,
        selected_arms=arms,
        selected_tasks=tasks,
        max_budget_usd=args.max_budget_usd,
        cleanup_after=args.cleanup_sandboxes,
        workers=args.workers,
    )
    summary_brief = {
        "mode": run_mode,
        "total_runs": outcome["ablation"]["total_graded_runs"],
        "modeled_total_api_cost_usd": outcome["cost_report"]["total_api_cost_usd"],
        "actual_live_api_billed_usd": outcome["ablation"]["actual_live_api_billed_usd"],
        "arms": {
            k: {
                "surface_pct": v["surface_pass_rate_pct"],
                "strict_pct": v["strict_pass_rate_pct"],
                "tampering": v["checksum_tampering_caught"],
                "exit2_blocks": v["pre_tool_use_blocks"],
                "cost_per_task_usd": v["avg_cost_per_task_usd"],
                "effective_usd_per_verified": v["effective_cost_per_verified_task_usd"],
            }
            for k, v in outcome["ablation"]["arms"].items()
        },
        "hypothesis_checks": outcome["ablation"]["hypothesis_checks"],
        "cleanup": outcome["cleanup"],
    }
    print(json.dumps(summary_brief, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
