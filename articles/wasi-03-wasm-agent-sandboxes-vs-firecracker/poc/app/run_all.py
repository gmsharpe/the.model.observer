#!/usr/bin/env python3
"""End-to-end $0.00 local PoC runner for WASI 0.3 & WASI-NN AI Agent Sandboxes.

Executes all 5 empirical stages and writes structured JSON receipts to `poc/outputs/`:
  1. `benchmark_results.json`    — Wasmtime 51 Cold-JIT vs. AoT `.cwasm` vs. `InstancePre`, ABI sweep, traps
  2. `canary_matrix.json`        — 6-probe Uniform Adversarial Canary across 4 sandbox tiers
  3. `pii_eval.json`             — Local ONNX Runtime `wasi:nn` PII guard vs. Regex vs. LLM-Judge Pareto
  4. `compatibility_matrix.json` — 12-tool Product-Shape router & live native-wheel `.pyd`/`.so` inspection
  5. `cost_report.json` & `arch_cost_comparison.json` — Unit economics (`$/1k`, `$/100k`, `$/1M` turns)
"""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any

from canary_suite import run_canary_matrix
from capability_router import run_compatibility_and_routing_audit
from cost_model import build_cost_reports
from pii_guard import run_pii_guard_evaluation
from wasm_host import run_wasmtime_benchmarks


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def run_all_benchmarks(poc_root: Path | None = None) -> dict[str, Any]:
    """Execute the complete `$0.00` local PoC suite and persist all JSON receipts.

    Args:
        poc_root: Root `poc/` directory (auto-resolved relative to this file if omitted).

    Returns:
        Aggregated summary dictionary of all 5 empirical stages.
    """
    root = poc_root or Path(__file__).resolve().parents[1]
    data_dir = root / "data"
    out_dir = root / "outputs"
    t0 = time.perf_counter()

    print("[1/5] Running Wasmtime 51 Cold-JIT vs. AoT .cwasm vs. InstancePre & ABI benchmarks...")
    bench = run_wasmtime_benchmarks()
    _write_json(out_dir / "benchmark_results.json", bench)

    print("[2/5] Training/loading local ONNX Runtime PII guard & evaluating 40-message corpus...")
    pii = run_pii_guard_evaluation(data_dir)
    _write_json(out_dir / "pii_eval.json", pii)

    print("[3/5] Running 6-probe Uniform Adversarial Canary Suite across 4 sandbox tiers...")
    canary = run_canary_matrix(data_dir)
    _write_json(out_dir / "canary_matrix.json", canary)

    print("[4/5] Running 12-tool Product-Shape Router & native C-extension wheel audit...")
    compat = run_compatibility_and_routing_audit()
    _write_json(out_dir / "compatibility_matrix.json", compat)

    print("[5/5] Computing unit economics ($/1k & $/100k turns) via cost_tracker.py...")
    cost_report, arch_cmp = build_cost_reports(
        measured_wasm_inst_ms=bench["summary"]["warm_instantiate_pre_p50_ms"],
        measured_onnx_pii_ms=pii["modes"]["wasi_nn_onnx_cached"]["p50_ms"],
        posix_fallback_pct=compat["summary"]["firecracker_fallback_share_pct"],
    )
    _write_json(out_dir / "cost_report.json", cost_report)
    _write_json(out_dir / "arch_cost_comparison.json", arch_cmp)

    elapsed = round(time.perf_counter() - t0, 2)
    b = bench["summary"]
    p = pii["modes"]["wasi_nn_onnx_cached"]
    pr = pii["modes"]["regex_only"]
    c = cost_report["cost_per_1k_turns_at_100k_mo_usd"]

    print(f"\n=== WASI 0.3 + WASI-NN Sandbox PoC Complete in {elapsed}s ($0.00 spend) ===")
    print(
        f"  Wasmtime {b['wasmtime_version']}: Cold-JIT p50={b['cold_jit_compile_p50_ms']} ms | "
        f"AoT .cwasm p50={b['aot_deserialize_p50_ms']} ms ({b['aot_speedup_over_cold_jit_x']}x) | "
        f"Warm InstancePre p50={b['warm_instantiate_pre_p50_ms']} ms ({b['warm_speedup_over_cold_jit_x']}x)"
    )
    print(
        f"  ONNX Runtime {pii['onnxruntime_version']} PII Guard: Regex F1={pr['f1']} -> "
        f"Cached ONNX F1={p['f1']} (p50={p['p50_ms']} ms, uncached reload={pii['modes']['wasi_nn_onnx_uncached_reload']['p50_ms']} ms)"
    )
    print(
        "  Canary Matrix (Blocked/6): "
        + " | ".join(f"{k}={v['blocked_count']}/{v['total_probes']}" for k, v in canary["summary"].items())
    )
    print(
        f"  Unit Economics ($/1k turns @ 100k/mo, 15s wait): Hybrid=${c['hybrid_wasi03_plus_firecracker']} | "
        f"Fargate HA=${c['aws_fargate_2x_ha']} | E2B Wall=${c['e2b_firecracker_wall_clock']} | "
        f"CF Containers=${c['cloudflare_containers_sandbox']}"
    )
    return {
        "elapsed_sec": elapsed,
        "benchmark_results": bench,
        "pii_eval": pii,
        "canary_matrix": canary,
        "compatibility_matrix": compat,
        "cost_report": cost_report,
    }


if __name__ == "__main__":
    run_all_benchmarks()
