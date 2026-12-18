#!/usr/bin/env python3
"""Unified CLI runner for the 3x3 Frontier-to-Local Harness & Timeout-Cascade PoC.

Modes:
  --mode replay  ($0.00, zero API keys): Executes all 9 cells of the 3x3 matrix +
                 Arm 4 Timeout-Cascade Hybrid Router + Two-Tier Break-Even TCO sweep +
                 CostTracker telemetry & cross-architecture cloud hosting table.
  --mode live --smoke (optional, budget-capped <=$0.50): Runs free `models.list()` pre-flight
                 checks against env-overridable local OpenAI-compatible (`llama-server`/Ollama),
                 OpenRouter, and/or Anthropic endpoints, verifies active model IDs
                 (defaults: `claude-sonnet-4-6`, `claude-haiku-4-5-20251001`), runs a single
                 minimal-vs-structured prompt-bloat smoke receipt, and saves
                 `poc/outputs/live_smoke_receipt.json`.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
ARTICLE_DIR = POC_DIR.parent
REPO_ROOT = ARTICLE_DIR.parent.parent

# Ensure local imports and shared studio cost_tracker work from any CWD
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
if str(REPO_ROOT / "shared" / "poc_tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "shared" / "poc_tools"))

from cost_tracker import CostTracker  # noqa: E402
from harnesses import get_harness_registry  # noqa: E402
from tco_calculator import run_tco_sweep  # noqa: E402
from timeout_cascade_router import (  # noqa: E402
    CascadePolicy,
    TimeoutCascadeController,
    execute_matrix_task,
    get_model_registry,
)

DATA_PATH = POC_DIR / "data" / "benchmark_tasks.json"
OUTPUTS_DIR = POC_DIR / "outputs"
ASSETS_TABLES_DIR = ARTICLE_DIR / "assets" / "tables"


def load_benchmark_tasks(path: Path = DATA_PATH) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload["tasks"]


def run_replay(output_dir: Path = OUTPUTS_DIR, assets_tables_dir: Path = ASSETS_TABLES_DIR) -> dict[str, Any]:
    """Run the full $0.00 deterministic 3x3 matrix + Timeout-Cascade + TCO + CostTracker pipeline."""
    tasks = load_benchmark_tasks()
    harnesses = get_harness_registry()
    models = get_model_registry()

    output_dir.mkdir(parents=True, exist_ok=True)
    assets_tables_dir.mkdir(parents=True, exist_ok=True)

    # 1. Execute full 3x3 Matrix
    matrix_cells: list[dict[str, Any]] = []
    per_task_records: list[dict[str, Any]] = []

    tracker = CostTracker(
        run_name="crutch-vs-cage-3x3-replay",
        unit_label="task",
        units_processed=len(tasks),
        custom_rates={
            "claude-opus-5-5-replay": {"input": 4.00, "cached_input": 0.20, "output": 20.00},
            "qwen4-35b-a3b-local": {"input": 0.0, "cached_input": 0.0, "output": 0.0},
            "inkling-2-mini-local": {"input": 0.0, "cached_input": 0.0, "output": 0.0},
        },
    )

    with tracker:
        for model_id in ("qwen4_35b_a3b", "inkling_2_mini", "frontier_claude"):
            model = models[model_id]
            for harness_id in ("freehand", "pi", "structured_cli"):
                harness = harnesses[harness_id]
                results = [execute_matrix_task(t, model, harness) for t in tasks]
                solved_count = sum(1 for r in results if r.solved)
                pass_at_1 = round((solved_count / len(results)) * 100.0, 2)
                total_usd = sum(r.total_cost_usd for r in results)
                total_api_usd = sum(r.api_cost_usd for r in results)
                total_gpu_usd = sum(r.gpu_compute_cost_usd for r in results)
                total_sb_usd = sum(r.sandbox_cost_usd for r in results)
                total_wall = sum(r.wall_time_sec for r in results)
                total_turns = sum(r.turns for r in results)
                total_fresh_in = sum(r.fresh_input_tokens for r in results)
                total_cached_in = sum(r.cached_input_tokens for r in results)
                total_out = sum(r.output_tokens for r in results)
                short_tps = [r.avg_decode_tok_s for r in results if r.tier == "short_4k"]
                long_tps = [r.min_decode_tok_s for r in results if r.tier == "long_96k"]

                # Record into studio CostTracker
                if model.deployment_kind == "cloud_api":
                    tracker.record_llm_call(
                        label=f"{model_id}__{harness_id}",
                        model="claude-opus-5-5-replay",
                        input_tokens=total_fresh_in + total_cached_in,
                        cached_input_tokens=total_cached_in,
                        output_tokens=total_out,
                        latency_ms=total_wall * 1000.0,
                    )
                else:
                    tracker.record_fixed_cost(
                        label=f"{model_id}__{harness_id}_gpu_equiv",
                        service=f"{model_id}_g6_xlarge_equiv",
                        cost_usd=total_gpu_usd,
                        latency_ms=total_wall * 1000.0,
                    )
                if total_sb_usd > 0:
                    tracker.record_fixed_cost(
                        label=f"{model_id}__{harness_id}_sandbox",
                        service="ephemeral_container_sandbox",
                        cost_usd=total_sb_usd,
                        latency_ms=0.0,
                    )

                cell_summary = {
                    "model_id": model_id,
                    "model_name": model.display_name,
                    "harness_id": harness_id,
                    "harness_name": harness.display_name,
                    "tasks_total": len(results),
                    "tasks_solved": solved_count,
                    "pass_at_1_pct": pass_at_1,
                    "avg_turns": round(total_turns / len(results), 2),
                    "preamble_tokens": harness.preamble_tokens,
                    "avg_tokens_per_task": round((total_fresh_in + total_cached_in + total_out) / len(results)),
                    "total_fresh_input_tokens": total_fresh_in,
                    "total_cached_input_tokens": total_cached_in,
                    "total_output_tokens": total_out,
                    "cache_bust_events": sum(r.cache_bust_events for r in results),
                    "fixed_timeout_poll_turns": sum(r.fixed_timeout_poll_turns for r in results),
                    "short_4k_avg_decode_tok_s": round(sum(short_tps) / max(1, len(short_tps)), 2),
                    "long_96k_min_decode_tok_s": round(min(long_tps) if long_tps else 0.0, 2),
                    "total_wall_time_sec": round(total_wall, 2),
                    "total_api_cost_usd": round(total_api_usd, 4),
                    "total_gpu_equiv_cost_usd": round(total_gpu_usd, 4),
                    "total_sandbox_cost_usd": round(total_sb_usd, 4),
                    "total_cost_usd": round(total_usd, 4),
                    "usd_per_task": round(total_usd / len(results), 4),
                    "usd_per_resolved_task": round(total_usd / solved_count, 4) if solved_count else None,
                }
                matrix_cells.append(cell_summary)
                per_task_records.extend(asdict(r) for r in results)

    # Compute headline Crutch-vs-Cage crossover deltas
    cell_map = {(c["model_id"], c["harness_id"]): c for c in matrix_cells}
    crossover_findings = {
        "local_qwen4_freehand_vs_structured_pass_delta_pts": round(
            cell_map[("qwen4_35b_a3b", "freehand")]["pass_at_1_pct"]
            - cell_map[("qwen4_35b_a3b", "structured_cli")]["pass_at_1_pct"],
            2,
        ),
        "local_qwen4_freehand_vs_pi_pass_delta_pts": round(
            cell_map[("qwen4_35b_a3b", "freehand")]["pass_at_1_pct"]
            - cell_map[("qwen4_35b_a3b", "pi")]["pass_at_1_pct"],
            2,
        ),
        "frontier_freehand_vs_structured_pass_delta_pts": round(
            cell_map[("frontier_claude", "freehand")]["pass_at_1_pct"]
            - cell_map[("frontier_claude", "structured_cli")]["pass_at_1_pct"],
            2,
        ),
        "frontier_freehand_cost_savings_vs_structured_pct": round(
            (
                1.0
                - cell_map[("frontier_claude", "freehand")]["total_cost_usd"]
                / cell_map[("frontier_claude", "structured_cli")]["total_cost_usd"]
            )
            * 100.0,
            2,
        ),
        "frontier_structured_to_pi_harness_tax_ratio": round(
            cell_map[("frontier_claude", "structured_cli")]["total_cost_usd"]
            / cell_map[("frontier_claude", "pi")]["total_cost_usd"],
            2,
        ),
        "qwen4_4k_vs_128k_decode_drop_pct": round(
            (
                1.0
                - cell_map[("qwen4_35b_a3b", "pi")]["long_96k_min_decode_tok_s"]
                / cell_map[("qwen4_35b_a3b", "pi")]["short_4k_avg_decode_tok_s"]
            )
            * 100.0,
            2,
        ),
    }

    matrix_payload = {
        "mode": "replay",
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tasks_count": len(tasks),
        "harnesses": {k: v.to_summary_dict() for k, v in harnesses.items()},
        "crossover_findings": crossover_findings,
        "matrix_cells": matrix_cells,
        "per_task_records": per_task_records,
    }
    (output_dir / "matrix_results.json").write_text(json.dumps(matrix_payload, indent=2) + "\n", encoding="utf-8")

    # 2. Execute Arm 4: Timeout-Cascade Hybrid Router
    policy = CascadePolicy()
    controller = TimeoutCascadeController(policy=policy, models=models, harnesses=harnesses)
    cascade_decisions = [controller.run_task(t) for t in tasks]

    cascade_solved = sum(1 for d in cascade_decisions if d.solved)
    cascade_pass = round((cascade_solved / len(cascade_decisions)) * 100.0, 2)
    escalated_count = sum(1 for d in cascade_decisions if d.escalated)
    cascade_total_usd = sum(d.total_cost_usd for d in cascade_decisions)
    cascade_local_gpu_usd = sum(d.local_gpu_cost_usd for d in cascade_decisions)
    cascade_frontier_api_usd = sum(d.frontier_api_cost_usd for d in cascade_decisions)
    cascade_sandbox_usd = sum(d.sandbox_cost_usd for d in cascade_decisions)
    cascade_local_wall_s = sum(d.local_wall_sec for d in cascade_decisions)

    frontier_freehand_usd = cell_map[("frontier_claude", "freehand")]["total_cost_usd"]
    frontier_structured_usd = cell_map[("frontier_claude", "structured_cli")]["total_cost_usd"]
    local_pi_wall_s = cell_map[("qwen4_35b_a3b", "pi")]["total_wall_time_sec"]

    cost_savings_vs_frontier_freehand_pct = round(
        (1.0 - cascade_total_usd / frontier_freehand_usd) * 100.0, 2
    )
    cost_savings_vs_frontier_structured_pct = round(
        (1.0 - cascade_total_usd / frontier_structured_usd) * 100.0, 2
    )
    gpu_hours_saved_vs_uncascaded_local_pct = round(
        (1.0 - cascade_local_wall_s / local_pi_wall_s) * 100.0, 2
    )

    cascade_payload = {
        "mode": "replay",
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "policy": asdict(policy),
        "summary": {
            "tasks_total": len(cascade_decisions),
            "tasks_solved": cascade_solved,
            "pass_at_1_pct": cascade_pass,
            "tasks_handled_locally": len(cascade_decisions) - escalated_count,
            "tasks_escalated_to_frontier": escalated_count,
            "escalation_rate_pct": round((escalated_count / len(cascade_decisions)) * 100.0, 2),
            "local_gpu_cost_usd": round(cascade_local_gpu_usd, 4),
            "frontier_api_cost_usd": round(cascade_frontier_api_usd, 4),
            "sandbox_cost_usd": round(cascade_sandbox_usd, 4),
            "total_cost_usd": round(cascade_total_usd, 4),
            "usd_per_resolved_task": round(cascade_total_usd / cascade_solved, 4) if cascade_solved else None,
            "accuracy_delta_vs_frontier_freehand_pts": round(
                cascade_pass - cell_map[("frontier_claude", "freehand")]["pass_at_1_pct"], 2
            ),
            "cost_savings_vs_frontier_freehand_pct": cost_savings_vs_frontier_freehand_pct,
            "cost_savings_vs_frontier_structured_pct": cost_savings_vs_frontier_structured_pct,
            "gpu_hours_saved_vs_uncascaded_local_pct": gpu_hours_saved_vs_uncascaded_local_pct,
        },
        "decisions": [asdict(d) for d in cascade_decisions],
    }
    (output_dir / "cascade_results.json").write_text(json.dumps(cascade_payload, indent=2) + "\n", encoding="utf-8")

    # 3. Run Two-Tier Break-Even TCO Engine
    cascade_frontier_share = escalated_count / len(cascade_decisions)
    tco_payload = run_tco_sweep(cascade_frontier_token_share=cascade_frontier_share * 0.72)
    (output_dir / "tco_breakeven.json").write_text(json.dumps(tco_payload, indent=2) + "\n", encoding="utf-8")

    # 4. Emit CostTracker report + cross-architecture cloud hosting table spec
    cost_report = tracker.save_report(output_dir / "cost_report.json")

    # Measured router + sandbox turn profile (average wall time waiting on LLM + active CPU routing)
    avg_turn_wall_ms = 1850.0
    avg_turn_cpu_ms = 28.0
    arch_table = CostTracker.compare_cloud_hosting(
        monthly_requests=[10_000, 100_000, 1_000_000],
        avg_wall_ms=avg_turn_wall_ms,
        avg_cpu_ms=avg_turn_cpu_ms,
        vcpu=1.0,
        memory_gb=1.0,
        concurrency_per_instance=10,
    )
    arch_table["title"] = "Monthly Timeout-Cascade Router & Sandbox Control-Plane Cost Across Clouds"
    (assets_tables_dir / "arch_cost_comparison.json").write_text(
        json.dumps(arch_table, indent=2) + "\n", encoding="utf-8"
    )

    return {
        "matrix": matrix_payload,
        "cascade": cascade_payload,
        "tco": tco_payload,
        "cost_report": cost_report,
        "arch_cost_comparison": arch_table,
    }


def preflight_list_models(
    base_url: str,
    api_key: str,
    provider: str = "openai_compatible",
    timeout_s: float = 10.0,
) -> list[str]:
    """Free `models.list()` pre-flight verifying active model IDs before any paid API call."""
    import httpx

    url = base_url.rstrip("/") + "/models"
    headers: dict[str, str] = {}
    if provider == "anthropic":
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
    elif api_key and api_key != "not-needed":
        headers["Authorization"] = f"Bearer {api_key}"

    resp = httpx.get(url, headers=headers, timeout=timeout_s)
    resp.raise_for_status()
    payload = resp.json()
    items = payload.get("data", [])
    return [str(m.get("id")) for m in items if isinstance(m, dict) and m.get("id")]


def _load_local_dotenv() -> None:
    """Load key=value pairs from poc/.env via stdlib without overriding existing shell vars."""
    env_path = Path(__file__).resolve().parents[1] / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v:
            os.environ.setdefault(k, v)


def run_live_smoke(max_budget_usd: float = 0.50, output_dir: Path = OUTPUTS_DIR) -> dict[str, Any]:
    """Optional live smoke verification with free `models.list()` pre-flight and hard budget cap."""
    _load_local_dotenv()
    import httpx

    local_base = os.getenv("LOCAL_OPENAI_BASE_URL", "http://127.0.0.1:8080/v1")
    local_key = os.getenv("LOCAL_OPENAI_API_KEY", "not-needed")
    local_model = os.getenv("LOCAL_QWEN4_MODEL_ID", "qwen4-35b-a3b-ud-iq4-xs")

    anthropic_base = os.getenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com/v1")
    anthropic_key = os.getenv("ANTHROPIC_API_KEY", "")
    frontier_model = os.getenv("FRONTIER_MODEL_ID", "claude-sonnet-4-6")
    fast_model = os.getenv("FRONTIER_FAST_MODEL_ID", "claude-haiku-4-5-20251001")

    openrouter_base = os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
    openrouter_key = os.getenv("OPENROUTER_API_KEY", "")
    openrouter_model = os.getenv("OPENROUTER_QWEN4_MODEL_ID", "qwen/qwen4-35b-a3b")

    receipt: dict[str, Any] = {
        "mode": "live_smoke",
        "scope": "single-shot preamble & pre-flight verification (not full 18-task multi-turn sweep)",
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "max_budget_usd": max_budget_usd,
        "preflight": {},
        "smoke_calls": [],
        "total_spend_usd": 0.0,
    }

    # 1. Free pre-flight checks across configured providers
    try:
        local_models = preflight_list_models(local_base, local_key, provider="openai_compatible", timeout_s=3.0)
        receipt["preflight"]["local"] = {"reachable": True, "models_found": len(local_models), "target_present": local_model in local_models}
    except Exception as exc:  # noqa: BLE001
        receipt["preflight"]["local"] = {"reachable": False, "error": str(exc)}

    if anthropic_key and "placeholder" not in anthropic_key:
        try:
            ant_models = preflight_list_models(anthropic_base, anthropic_key, provider="anthropic")
            active_target = frontier_model if frontier_model in ant_models else (
                fast_model if fast_model in ant_models else None
            )
            receipt["preflight"]["anthropic"] = {
                "reachable": True,
                "models_found": len(ant_models),
                "frontier_model_present": frontier_model in ant_models,
                "fast_model_present": fast_model in ant_models,
                "selected_model": active_target,
            }
            if active_target and max_budget_usd > 0:
                harnesses = get_harness_registry()
                for hid in ("freehand", "structured_cli"):
                    h = harnesses[hid]
                    resp = httpx.post(
                        anthropic_base.rstrip("/") + "/messages",
                        headers={
                            "x-api-key": anthropic_key,
                            "anthropic-version": "2023-06-01",
                            "content-type": "application/json",
                        },
                        json={
                            "model": active_target,
                            "max_tokens": 32,
                            "system": h.system_prompt,
                            "messages": [{"role": "user", "content": "Reply with OK and your tool count."}],
                        },
                        timeout=30.0,
                    )
                    resp.raise_for_status()
                    usage = resp.json().get("usage", {})
                    in_tok = int(usage.get("input_tokens", 0))
                    out_tok = int(usage.get("output_tokens", 0))
                    # Estimate conservative Sonnet 4.6 spend ($3/$15 per 1M)
                    est_usd = (in_tok / 1_000_000.0) * 3.0 + (out_tok / 1_000_000.0) * 15.0
                    receipt["total_spend_usd"] = round(receipt["total_spend_usd"] + est_usd, 6)
                    receipt["smoke_calls"].append(
                        {
                            "provider": "anthropic",
                            "model": active_target,
                            "harness_id": hid,
                            "input_tokens": in_tok,
                            "output_tokens": out_tok,
                            "estimated_usd": round(est_usd, 6),
                        }
                    )
                    if receipt["total_spend_usd"] >= max_budget_usd:
                        break
        except Exception as exc:  # noqa: BLE001
            receipt["preflight"]["anthropic"] = {"reachable": False, "error": str(exc)}
    else:
        receipt["preflight"]["anthropic"] = {"configured": False}

    if openrouter_key and "placeholder" not in openrouter_key:
        try:
            or_models = preflight_list_models(openrouter_base, openrouter_key, provider="openai_compatible")
            receipt["preflight"]["openrouter"] = {
                "reachable": True,
                "models_found": len(or_models),
                "target_present": openrouter_model in or_models,
            }
        except Exception as exc:  # noqa: BLE001
            receipt["preflight"]["openrouter"] = {"reachable": False, "error": str(exc)}
    else:
        receipt["preflight"]["openrouter"] = {"configured": False}

    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "live_smoke_receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 3x3 Frontier-to-Local Harness & Timeout-Cascade PoC.")
    parser.add_argument("--mode", choices=("replay", "live"), default="replay")
    parser.add_argument("--smoke", action="store_true", help="Run budget-capped live pre-flight smoke check")
    parser.add_argument("--max-budget-usd", type=float, default=float(os.getenv("POC_MAX_LIVE_BUDGET_USD", "0.50")))
    args = parser.parse_args()

    if args.mode == "replay":
        out = run_replay()
        cf = out["matrix"]["crossover_findings"]
        cs = out["cascade"]["summary"]
        be = out["tco"]["breakeven_thresholds"]
        print("=== 3x3 Frontier-to-Local Matrix ($0.00 Replay) ===")
        for cell in out["matrix"]["matrix_cells"]:
            print(
                f"  {cell['model_id']:16s} | {cell['harness_id']:14s} | "
                f"pass@1={cell['pass_at_1_pct']:5.1f}% ({cell['tasks_solved']:2d}/{cell['tasks_total']}) | "
                f"turns={cell['avg_turns']:4.1f} | preamble={cell['preamble_tokens']:5d} tok | "
                f"4K->{cell['short_4k_avg_decode_tok_s']:4.1f} / 96K->{cell['long_96k_min_decode_tok_s']:4.1f} tok/s | "
                f"total=${cell['total_cost_usd']:6.2f} (${cell['usd_per_resolved_task']:.3f}/solved)"
            )
        print("\n=== Crutch vs. Cage Crossover ===")
        print(f"  Local Qwen4 FreeHand vs Structured: {cf['local_qwen4_freehand_vs_structured_pass_delta_pts']:+.2f} pts")
        print(f"  Local Qwen4 FreeHand vs Pi:         {cf['local_qwen4_freehand_vs_pi_pass_delta_pts']:+.2f} pts")
        print(f"  Frontier FreeHand vs Structured:    {cf['frontier_freehand_vs_structured_pass_delta_pts']:+.2f} pts, "
              f"-{cf['frontier_freehand_cost_savings_vs_structured_pct']:.1f}% cost")
        print(f"  Frontier Structured / Pi HarnessTax:{cf['frontier_structured_to_pi_harness_tax_ratio']:.2f}x")
        print("\n=== Arm 4: Timeout-Cascade Hybrid Router ===")
        print(
            f"  pass@1={cs['pass_at_1_pct']:.1f}% ({cs['tasks_solved']}/{cs['tasks_total']}) | "
            f"local={cs['tasks_handled_locally']} / escalated={cs['tasks_escalated_to_frontier']} "
            f"({cs['escalation_rate_pct']:.1f}%) | total=${cs['total_cost_usd']:.2f} | "
            f"savings vs Frontier FreeHand={cs['cost_savings_vs_frontier_freehand_pct']:.1f}% | "
            f"GPU-hrs saved vs uncascaded local={cs['gpu_hours_saved_vs_uncascaded_local_pct']:.1f}%"
        )
        print("\n=== Two-Tier Break-Even TCO ===")
        print(
            f"  Tier 1 (Owned 24GB GPU vs Frontier Opus/Sonnet): "
            f"{be['tier1_vs_frontier_opus_uncached_m_tok']:.1f}-{be['tier1_vs_frontier_sonnet_cached_m_tok']:.1f}M tok/mo"
        )
        print(
            f"  Tier 2 (Owned 24GB GPU vs OpenRouter Qwen4):     "
            f"{be['tier2_vs_openrouter_qwen4_uncached_m_tok']:.1f}M (uncached) / "
            f"{be['tier2_vs_openrouter_qwen4_cached_m_tok']:.1f}M (cached) tok/mo"
        )
        print(f"\nWrote receipts to {OUTPUTS_DIR} and {ASSETS_TABLES_DIR / 'arch_cost_comparison.json'}")
        return 0

    if not args.smoke:
        print("Pass --smoke with --mode live to run the budget-capped live pre-flight check.", file=sys.stderr)
        return 2

    receipt = run_live_smoke(max_budget_usd=args.max_budget_usd)
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
