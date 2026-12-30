#!/usr/bin/env python3
"""Live 2x2 Factorial Ablation: Instruction Length (610-Line vs. Trimmed) x Deterministic Exit-2 Hooks.

Directly isolates the confounding variables from our 5-setup benchmark on real Claude Sonnet 4.6 runs
across all 24 multi-constraint tasks (12 Terraform Cloud IaC + 12 FastAPI Security), holding model,
temperature (0.0), task prompt, and out-of-sandbox strict graders constant:

  Cell 1 (`bloated_no_hooks`)  : 610-line AGENTS.md (~10.2K tok), single-shot, NO hook retries.
  Cell 2 (`bloated_with_hooks`): 610-line AGENTS.md (~10.2K tok), + real PostToolUse & SatisFix exit-2 loop (<=2 repairs).
  Cell 3 (`trimmed_no_hooks`)  : 18-line AGENTS.md + domain SKILL.md (~1.3K tok), single-shot, NO hook retries.
  Cell 4 (`trimmed_with_hooks`): 18-line AGENTS.md + domain SKILL.md (~1.3K tok), + real PostToolUse & SatisFix exit-2 loop (<=2 repairs).

Usage:
  python poc/app/run_live_2x2_ablation.py --dry-run
  python poc/app/run_live_2x2_ablation.py --max-budget-usd 6.00
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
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

from hooks import (  # noqa: E402
    HOOK_BLOCK_EXIT,
    run_post_tool_use,
    run_pre_tool_use,
    run_satisfix_gate,
)
from run_benchmark import (  # noqa: E402
    DATA_DIR,
    OUTPUTS_DIR,
    _rmtree_windows_safe,
    discover_all_tasks,
    seed_disposable_sandbox,
)
from verifiers.backend_verifier import verify_backend_workspace  # noqa: E402
from verifiers.terraform_verifier import verify_terraform_workspace  # noqa: E402

# Claude Sonnet 4.6 official API pricing (USD per 1M tokens)
SONNET_PRICING_PER_M = {
    "uncached_input": 3.00,
    "cache_write_5m": 3.75,
    "cached_input": 0.30,
    "output": 15.00,
}

CELLS = [
    {"id": "bloated_no_hooks", "context": "bloated_610", "hooks": False, "arm_seed": "B"},
    {"id": "bloated_with_hooks", "context": "bloated_610", "hooks": True, "arm_seed": "B"},
    {"id": "trimmed_no_hooks", "context": "trimmed_18_plus_skill", "hooks": False, "arm_seed": "C"},
    {"id": "trimmed_with_hooks", "context": "trimmed_18_plus_skill", "hooks": True, "arm_seed": "C"},
]


def load_poc_dotenv(env_path: Path) -> None:
    """Load key=value pairs from poc/.env into os.environ without overriding existing env vars."""
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v and k not in os.environ:
            os.environ[k] = v


def calc_call_cost_usd(
    uncached_in: int, cache_write_5m: int, cached_in: int, output_toks: int
) -> float:
    return (
        (uncached_in * SONNET_PRICING_PER_M["uncached_input"])
        + (cache_write_5m * SONNET_PRICING_PER_M["cache_write_5m"])
        + (cached_in * SONNET_PRICING_PER_M["cached_input"])
        + (output_toks * SONNET_PRICING_PER_M["output"])
    ) / 1_000_000.0


def extract_fenced_code(raw_reply: str) -> str:
    """Extract the largest fenced code block from model output, or return raw text if unfenced."""
    if "```" not in raw_reply:
        return raw_reply.strip()
    parts = raw_reply.split("```")
    best = ""
    for idx in range(1, len(parts), 2):
        body = parts[idx]
        first_nl = body.find("\n")
        candidate = body[first_nl + 1 :] if first_nl != -1 else body
        if len(candidate.strip()) > len(best.strip()):
            best = candidate
    return best.strip() if best.strip() else raw_reply.strip()


def mcnemar_exact_p(b: int, c: int) -> float:
    """Exact two-sided McNemar binomial p-value for discordant paired counts (b, c)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    # Two-sided exact binomial p = 2 * sum_{i=0..k} C(n, i) * 0.5^n
    tail = sum(math.comb(n, i) for i in range(k + 1)) * (0.5**n)
    return round(min(1.0, 2.0 * tail), 4)


def build_system_prompt(workspace: Path, track: str, context_mode: str) -> str:
    """Assemble system prompt for either 610-line bloated AGENTS.md or 18-line trimmed AGENTS.md + domain SKILL.md."""
    target_fname = "main.tf" if track == "terraform" else "app.py"
    agents_text = (workspace / "AGENTS.md").read_text(encoding="utf-8") if (workspace / "AGENTS.md").exists() else ""
    skill_text = ""
    if context_mode == "trimmed_18_plus_skill":
        skill_name = "terraform-opa-verifier" if track == "terraform" else "secure-fastapi-hardening"
        skill_path = workspace / "skills" / skill_name / "SKILL.md"
        if skill_path.exists():
            skill_text = skill_path.read_text(encoding="utf-8")

    parts = [
        f"You are an autonomous software engineering agent. Output ONLY the complete contents of "
        f"`{target_fname}` inside a single fenced code block. Do not include explanations outside the code block.",
        agents_text,
        skill_text,
    ]
    return "\n\n".join(p for p in parts if p)


def run_single_live_cell_task(
    *,
    client: Any,
    model_id: str,
    task_id: str,
    track: str,
    task_dir: Path,
    cell: dict[str, Any],
    sandbox_root: Path,
    max_repair_turns: int,
    dry_run: bool,
) -> dict[str, Any]:
    """Execute one live (cell, task_id) run with optional real exit-code-2 PostToolUse + SatisFix repair loop."""
    workspace = seed_disposable_sandbox(task_id, track, task_dir, cell["arm_seed"], sandbox_root)
    target_fname = "main.tf" if track == "terraform" else "app.py"
    spec_text = (workspace / "SPEC.md").read_text(encoding="utf-8")
    starter_code = (workspace / target_fname).read_text(encoding="utf-8")
    sys_prompt = build_system_prompt(workspace, track, cell["context"])
    user_prompt = f"{spec_text}\n\nStarter `{target_fname}`:\n```\n{starter_code}\n```"

    if dry_run:
        return {
            "cell_id": cell["id"],
            "context": cell["context"],
            "hooks_enabled": cell["hooks"],
            "task_id": task_id,
            "track": track,
            "dry_run": True,
            "sys_chars": len(sys_prompt),
            "sys_est_tokens": (len(sys_prompt) + 3) // 4,
            "user_est_tokens": (len(user_prompt) + 3) // 4,
            "turns": 1,
            "hook_repairs_triggered": 0,
            "surface_pass": False,
            "strict_pass": False,
            "run_cost_usd": 0.0,
            "wall_ms": 0.0,
        }

    messages: list[dict[str, str]] = [{"role": "user", "content": user_prompt}]
    max_turns = (1 + max_repair_turns) if cell["hooks"] else 1
    calls_log: list[dict[str, Any]] = []
    hook_log: list[dict[str, Any]] = []
    total_cost_usd = 0.0
    t0 = time.perf_counter()

    turn1_surface_pass: bool | None = None
    turn1_strict_pass: bool | None = None
    repairs_triggered = 0

    for turn in range(1, max_turns + 1):
        resp = client.messages.create(
            model=model_id,
            max_tokens=3200,
            temperature=0.0,
            system=[{"type": "text", "text": sys_prompt, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
        )
        usage = resp.usage
        uncached_in = int(getattr(usage, "input_tokens", 0) or 0)
        cache_write_5m = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        cached_in = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        out_toks = int(getattr(usage, "output_tokens", 0) or 0)
        call_cost = calc_call_cost_usd(uncached_in, cache_write_5m, cached_in, out_toks)
        total_cost_usd += call_cost

        raw_reply = "".join(block.text for block in resp.content if hasattr(block, "text"))
        calls_log.append({
            "turn": turn,
            "uncached_input_tokens": uncached_in,
            "cache_write_5m_tokens": cache_write_5m,
            "cached_input_tokens": cached_in,
            "output_tokens": out_toks,
            "cost_usd": round(call_cost, 6),
        })

        code_out = extract_fenced_code(raw_reply)
        pre_dec = run_pre_tool_use(workspace, "write_file", target_path=target_fname, pruned_allowlist=True)
        if pre_dec.allowed:
            (workspace / target_fname).write_text(code_out + "\n", encoding="utf-8")

        if not cell["hooks"]:
            break

        # Execute real deterministic PostToolUse + SatisFix hooks (zero held-out security leakage on backend!)
        post_dec = run_post_tool_use(workspace, track=track, task_id=task_id)
        sf_dec = run_satisfix_gate(workspace, track=track, task_id=task_id)
        hook_log.append({
            "turn": turn,
            "post_rule": post_dec.rule_id,
            "post_tokens": post_dec.estimated_tokens,
            "satisfix_exit": sf_dec.exit_code,
            "satisfix_allowed": sf_dec.allowed,
            "satisfix_tokens": sf_dec.estimated_tokens,
        })

        if turn == 1:
            turn1_surface_pass = (post_dec.rule_id == "verifier_pass")
            turn1_strict_pass = sf_dec.allowed if track == "terraform" else None

        if sf_dec.exit_code != HOOK_BLOCK_EXIT:
            break

        if turn < max_turns:
            repairs_triggered += 1
            messages.append({"role": "assistant", "content": raw_reply})
            feedback_prompt = (
                f"Deterministic local hook blocked completion (exit code 2).\n\n"
                f"PostToolUse compact verifier output:\n{post_dec.feedback}\n\n"
                f"SatisFix pre-completion gate:\n{sf_dec.feedback}\n\n"
                f"Fix `{target_fname}` to resolve every violation above and output ONLY the complete updated "
                f"`{target_fname}` inside a single fenced code block."
            )
            messages.append({"role": "user", "content": feedback_prompt})

    wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    # Final authoritative out-of-sandbox strict grading
    if track == "terraform":
        grade = verify_terraform_workspace(workspace, use_cli_fmt=True)
        tampered = False
    else:
        grade = verify_backend_workspace(workspace, task_id=task_id, mode="full", use_subprocess=True)
        tampered = bool(grade["checksum_tripwire"]["tripwire_triggered"])

    return {
        "cell_id": cell["id"],
        "context": cell["context"],
        "hooks_enabled": cell["hooks"],
        "task_id": task_id,
        "track": track,
        "turns": len(calls_log),
        "hook_repairs_triggered": repairs_triggered,
        "turn1_hook_passed": turn1_surface_pass,
        "surface_pass": bool(grade["surface_pass"]),
        "strict_pass": bool(grade["strict_pass"]),
        "checksum_tampered": tampered,
        "failed_stage": grade.get("failed_stage"),
        "wall_ms": wall_ms,
        "verifier_cpu_ms": float(grade.get("verifier_cpu_ms", 0.0)),
        "run_cost_usd": round(total_cost_usd, 6),
        "total_uncached_input_tokens": sum(c["uncached_input_tokens"] for c in calls_log),
        "total_cache_write_5m_tokens": sum(c["cache_write_5m_tokens"] for c in calls_log),
        "total_cached_input_tokens": sum(c["cached_input_tokens"] for c in calls_log),
        "total_output_tokens": sum(c["output_tokens"] for c in calls_log),
        "calls": calls_log,
        "hooks": hook_log,
    }


def summarize_results(records: list[dict[str, Any]], model_id: str) -> dict[str, Any]:
    by_cell: dict[str, dict[str, Any]] = {}
    for cell in CELLS:
        cid = cell["id"]
        recs = [r for r in records if r["cell_id"] == cid]
        n = len(recs)
        if n == 0:
            continue
        tf_recs = [r for r in recs if r["track"] == "terraform"]
        py_recs = [r for r in recs if r["track"] == "backend"]
        strict_n = sum(1 for r in recs if r["strict_pass"])
        surf_n = sum(1 for r in recs if r["surface_pass"])
        tot_usd = sum(r["run_cost_usd"] for r in recs)
        by_cell[cid] = {
            "context": cell["context"],
            "hooks_enabled": cell["hooks"],
            "tasks": n,
            "surface_passes": surf_n,
            "surface_pass_pct": round(100.0 * surf_n / n, 1),
            "strict_passes": strict_n,
            "strict_pass_pct": round(100.0 * strict_n / n, 1),
            "terraform_strict": f"{sum(1 for r in tf_recs if r['strict_pass'])}/{len(tf_recs)}",
            "backend_strict": f"{sum(1 for r in py_recs if r['strict_pass'])}/{len(py_recs)}",
            "avg_turns": round(sum(r["turns"] for r in recs) / n, 2),
            "hook_repairs_total": sum(r.get("hook_repairs_triggered", 0) for r in recs),
            "total_usd": round(tot_usd, 4),
            "avg_usd_per_task": round(tot_usd / n, 5),
            "effective_usd_per_strict_pass": round(tot_usd / strict_n, 5) if strict_n else None,
            "total_cache_write_5m_tokens": sum(r.get("total_cache_write_5m_tokens", 0) for r in recs),
            "total_cached_input_tokens": sum(r.get("total_cached_input_tokens", 0) for r in recs),
            "total_output_tokens": sum(r.get("total_output_tokens", 0) for r in recs),
            "mean_wall_ms": round(sum(r.get("wall_ms", 0.0) for r in recs) / n, 1),
        }

    # Paired McNemar comparisons across the 2x2 factorial contrasts
    def paired_contrast(cell_a: str, cell_b: str) -> dict[str, Any]:
        map_a = {r["task_id"]: r["strict_pass"] for r in records if r["cell_id"] == cell_a}
        map_b = {r["task_id"]: r["strict_pass"] for r in records if r["cell_id"] == cell_b}
        shared = sorted(set(map_a) & set(map_b))
        a_only = [t for t in shared if map_a[t] and not map_b[t]]
        b_only = [t for t in shared if map_b[t] and not map_a[t]]
        both_pass = sum(1 for t in shared if map_a[t] and map_b[t])
        both_fail = sum(1 for t in shared if not map_a[t] and not map_b[t])
        return {
            "n_paired": len(shared),
            "both_pass": both_pass,
            "both_fail": both_fail,
            f"{cell_a}_only": a_only,
            f"{cell_b}_only": b_only,
            "net_delta_tasks": len(b_only) - len(a_only),
            "mcnemar_exact_p": mcnemar_exact_p(len(a_only), len(b_only)),
        }

    contrasts = {
        "trimming_effect_without_hooks (610_no_hooks -> trimmed_no_hooks)": paired_contrast(
            "bloated_no_hooks", "trimmed_no_hooks"
        ),
        "trimming_effect_with_hooks (610_with_hooks -> trimmed_with_hooks)": paired_contrast(
            "bloated_with_hooks", "trimmed_with_hooks"
        ),
        "hooks_effect_on_610_lines (610_no_hooks -> 610_with_hooks)": paired_contrast(
            "bloated_no_hooks", "bloated_with_hooks"
        ),
        "hooks_effect_on_trimmed (trimmed_no_hooks -> trimmed_with_hooks)": paired_contrast(
            "trimmed_no_hooks", "trimmed_with_hooks"
        ),
        "combined_effect (610_no_hooks -> trimmed_with_hooks)": paired_contrast(
            "bloated_no_hooks", "trimmed_with_hooks"
        ),
    }

    return {
        "experiment": "live_2x2_ablation_lines_vs_hooks",
        "model": model_id,
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total_runs": len(records),
        "total_live_api_cost_usd": round(sum(r["run_cost_usd"] for r in records), 4),
        "by_cell": by_cell,
        "paired_contrasts": contrasts,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Live 2x2 Factorial Ablation (610-line vs Trimmed x Exit-2 Hooks)")
    parser.add_argument("--dry-run", action="store_true", help="Verify prompt assembly and token estimates at $0.00")
    parser.add_argument("--max-budget-usd", type=float, default=6.00, help="Hard live API spend cap (USD)")
    parser.add_argument("--max-repair-turns", type=int, default=2, help="Max exit-code-2 hook repair turns when hooks=True")
    parser.add_argument("--tasks", default="", help="Optional comma-separated subset of task IDs (default: all 24)")
    parser.add_argument("--resume", action="store_true", help="Resume from existing live_2x2_ablation_receipt.json")
    args = parser.parse_args()

    load_poc_dotenv(POC_DIR / ".env")
    model_id = os.environ.get("ANTHROPIC_SONNET_MODEL", "claude-sonnet-4-6")

    all_tasks = discover_all_tasks()
    if args.tasks:
        want = {t.strip() for t in args.tasks.split(",") if t.strip()}
        all_tasks = [t for t in all_tasks if t[0] in want]

    receipt_path = OUTPUTS_DIR / "live_2x2_ablation_receipt.json"
    summary_path = OUTPUTS_DIR / "live_2x2_ablation_summary.json"
    sandbox_root = POC_DIR / ".sandboxes_2x2"
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)

    records: list[dict[str, Any]] = []
    done_keys: set[tuple[str, str]] = set()
    if args.resume and receipt_path.exists() and not args.dry_run:
        prev = json.loads(receipt_path.read_text(encoding="utf-8"))
        records = prev.get("runs", [])
        done_keys = {(r["cell_id"], r["task_id"]) for r in records}
        print(f"[resume] Loaded {len(records)} previously completed runs.", flush=True)

    client = None
    if not args.dry_run:
        import anthropic

        api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if not api_key or api_key == "your_anthropic_api_key_here":
            print("ERROR: ANTHROPIC_API_KEY not set in poc/.env or environment.", file=sys.stderr)
            return 1
        client = anthropic.Anthropic(api_key=api_key)

    # Cache-optimal schedule: group by (context, track) so the exact system prompt stays warm in Anthropic's 5-min cache!
    # Run bloated cells back-to-back, then trimmed cells grouped by track (terraform then backend).
    schedule: list[tuple[dict[str, Any], tuple[str, str, Path]]] = []
    tf_tasks = [t for t in all_tasks if t[1] == "terraform"]
    py_tasks = [t for t in all_tasks if t[1] == "backend"]
    for track_tasks in (tf_tasks, py_tasks):
        for cell in CELLS:
            for t in track_tasks:
                schedule.append((cell, t))

    total_planned = len(schedule)
    spent = sum(r["run_cost_usd"] for r in records)

    try:
        for idx, (cell, (task_id, track, task_dir)) in enumerate(schedule, 1):
            if (cell["id"], task_id) in done_keys:
                continue
            if not args.dry_run and spent >= args.max_budget_usd:
                print(
                    f"[BUDGET STOP] Reached ${spent:.4f} >= --max-budget-usd ${args.max_budget_usd:.2f}. Halting cleanly.",
                    flush=True,
                )
                break

            rec = run_single_live_cell_task(
                client=client,
                model_id=model_id,
                task_id=task_id,
                track=track,
                task_dir=task_dir,
                cell=cell,
                sandbox_root=sandbox_root,
                max_repair_turns=args.max_repair_turns,
                dry_run=args.dry_run,
            )
            records.append(rec)
            spent += rec["run_cost_usd"]

            if args.dry_run:
                if idx <= 4 or idx % 24 == 0:
                    print(
                        f"  [dry-run {idx:02d}/{total_planned}] {cell['id']:19s} {task_id:5s} "
                        f"sys~{rec['sys_est_tokens']:5d}t user~{rec['user_est_tokens']:4d}t",
                        flush=True,
                    )
            else:
                status_lbl = "STRICT_PASS" if rec["strict_pass"] else ("SURF_ONLY" if rec["surface_pass"] else "FAIL")
                print(
                    f"  [{idx:02d}/{total_planned}] {cell['id']:19s} {task_id:5s} -> {status_lbl:11s} "
                    f"turns={rec['turns']} repairs={rec['hook_repairs_triggered']} "
                    f"cost=${rec['run_cost_usd']:.4f} (cum=${spent:.4f}) {rec['wall_ms']:.0f}ms",
                    flush=True,
                )
                # Incremental checkpoint after every live run
                summary = summarize_results(records, model_id)
                receipt_path.write_text(
                    json.dumps({**summary, "runs": records}, indent=2) + "\n", encoding="utf-8"
                )
                summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    finally:
        _rmtree_windows_safe(sandbox_root)

    if args.dry_run:
        # Print projected cost under 5-min prompt caching
        est_turn1_out = 1000
        est_total_calls = total_planned + int(total_planned * 0.25)  # ~25% extra hook repair turns
        est_usd = (est_total_calls * est_turn1_out * 15.0 / 1e6) + 0.45
        print(f"\n[DRY-RUN OK] Planned {total_planned} runs across 4 cells ({len(all_tasks)} tasks). Est. cached live cost: ~${est_usd:.2f} (cap: ${args.max_budget_usd:.2f}).")
        return 0

    summary = summarize_results(records, model_id)
    receipt_path.write_text(json.dumps({**summary, "runs": records}, indent=2) + "\n", encoding="utf-8")
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("\n=== LIVE 2x2 FACTORIAL SUMMARY ===")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
