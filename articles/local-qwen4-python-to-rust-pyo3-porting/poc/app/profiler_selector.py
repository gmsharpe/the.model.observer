#!/usr/bin/env python3
"""Real cProfile hot-function extractor for profile-guided Rust porting.

Identifies the slowest ~5% of functions in `baseline_workload.run_pipeline` and writes
structured telemetry to `poc/outputs/profiler_hotspots.json`.
"""

from __future__ import annotations

import cProfile
import importlib.util
import json
from pathlib import Path
import pstats
import sys
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
OUTPUTS_DIR = POC_DIR / "outputs"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from baseline_workload import DEFAULT_FIXTURE_PATH, load_jsonl_batch, run_pipeline, write_fixture_jsonl

TARGET_HOT_FUNCTIONS = {
    "score_log_window",
    "extract_utf8_token_spans",
    "accumulate_signed_deltas",
}


def profile_baseline_workload(
    iterations: int = 8,
    fixture_path: Path = DEFAULT_FIXTURE_PATH,
) -> dict[str, Any]:
    """Run real cProfile over `baseline_workload.run_pipeline` and rank hot functions."""
    if not fixture_path.exists():
        write_fixture_jsonl(fixture_path)
    records = load_jsonl_batch(fixture_path)

    profiler = cProfile.Profile()
    profiler.enable()
    last_summary: dict[str, Any] = {}
    for _ in range(iterations):
        last_summary = run_pipeline(records)
    profiler.disable()

    stats = pstats.Stats(profiler)
    total_cpu_sec = sum(v[2] for v in stats.stats.values())
    total_functions = len(stats.stats)

    ranked: list[dict[str, Any]] = []
    for (filename, lineno, func_name), (cc, nc, tt, ct, _callers) in stats.stats.items():
        short_file = Path(filename).name if filename and filename != "~" else "<builtin>"
        pct_self = (tt / total_cpu_sec * 100.0) if total_cpu_sec > 0 else 0.0
        pct_cum = (ct / total_cpu_sec * 100.0) if total_cpu_sec > 0 else 0.0
        ranked.append(
            {
                "function": func_name,
                "file": short_file,
                "line": lineno,
                "primitive_calls": cc,
                "total_calls": nc,
                "self_time_ms": round(tt * 1000.0, 3),
                "cum_time_ms": round(ct * 1000.0, 3),
                "self_cpu_pct": round(pct_self, 2),
                "cum_cpu_pct": round(pct_cum, 2),
                "is_app_hotpath": func_name in TARGET_HOT_FUNCTIONS,
            }
        )

    ranked.sort(key=lambda r: r["self_time_ms"], reverse=True)

    # Identify all user-code functions in baseline_workload.py to quantify the "slow 5%" Pareto ratio
    app_functions = [r for r in ranked if r["file"] == "baseline_workload.py"]
    hot_functions = [r for r in ranked if r["is_app_hotpath"]]
    hot_self_ms = sum(r["self_time_ms"] for r in hot_functions)
    hot_cum_ms = sum(r["cum_time_ms"] for r in hot_functions)
    total_cpu_ms = total_cpu_sec * 1000.0
    per_batch_ms = total_cpu_ms / max(1, iterations)

    # Top-k Pareto check across all observed functions
    top_5pct_count = max(1, round(total_functions * 0.05))
    top_5pct_cpu_pct = round(sum(r["self_cpu_pct"] for r in ranked[:top_5pct_count]), 2)

    return {
        "profiler_backend": "cProfile",
        "scalene_available": bool(importlib.util.find_spec("scalene")),
        "iterations": iterations,
        "records_per_batch": len(records),
        "total_profiled_cpu_ms": round(total_cpu_ms, 3),
        "per_batch_cpu_ms": round(per_batch_ms, 3),
        "total_observed_functions": total_functions,
        "app_functions_observed": len(app_functions),
        "top_5pct_function_count": top_5pct_count,
        "top_5pct_self_cpu_pct": top_5pct_cpu_pct,
        "selected_hot_functions": hot_functions,
        "selected_hot_self_cpu_pct": round((hot_self_ms / total_cpu_ms) * 100.0, 2) if total_cpu_ms > 0 else 0.0,
        "selected_hot_cum_cpu_pct": round(min(100.0, (hot_cum_ms / total_cpu_ms) * 100.0), 2) if total_cpu_ms > 0 else 0.0,
        "top_10_functions": ranked[:10],
        "pipeline_summary_check": last_summary,
    }


def save_profiler_report(output_path: Path | None = None, iterations: int = 8) -> dict[str, Any]:
    out = output_path or (OUTPUTS_DIR / "profiler_hotspots.json")
    report = profile_baseline_workload(iterations=iterations)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    rep = save_profiler_report()
    print(
        f"[profiler] backend={rep['profiler_backend']} | per_batch={rep['per_batch_cpu_ms']:.2f} ms | "
        f"selected 3 hot functions = {rep['selected_hot_cum_cpu_pct']:.1f}% cum CPU "
        f"({rep['selected_hot_self_cpu_pct']:.1f}% self CPU across {rep['total_observed_functions']} functions)"
    )
