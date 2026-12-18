#!/usr/bin/env python3
"""30x Interleaved A/A Statistical Timing Harness.

Implements noise-controlled performance verification combining:
- `sybil-solutions/inference-optimisation-skill`: interleaved `Control -> Candidate -> Control`
  triplets to cancel thermal throttling and OS background scheduling drift.
- `arXiv:2607.07619`: `30x` repeated statistical evaluation with Mann-Whitney U significance
  testing and bootstrap 95% confidence intervals so benchmark noise is never misreported
  as a real speedup.
- Negative-control check (`micro_call_ffi_dict_overhead`): confirms the gate rejects
  per-element dict-allocation wrappers that actually run SLOWER than pure Python.
"""

from __future__ import annotations

import gc
import math
import random
import statistics
import time
from typing import Any, Callable


def _mann_whitney_u_pvalue(xs: list[float], ys: list[float]) -> tuple[float, float]:
    """Two-sided Mann-Whitney U test (tie-corrected normal approximation, zero external deps)."""
    n1, n2 = len(xs), len(ys)
    combined = [(v, 0) for v in xs] + [(v, 1) for v in ys]
    combined.sort(key=lambda t: t[0])

    ranks = [0.0] * len(combined)
    tie_correction = 0.0
    i = 0
    while i < len(combined):
        j = i + 1
        while j < len(combined) and combined[j][0] == combined[i][0]:
            j += 1
        avg_rank = 0.5 * (i + 1 + j)
        for k in range(i, j):
            ranks[k] = avg_rank
        t = j - i
        if t > 1:
            tie_correction += (t * t * t - t)
        i = j

    r1 = sum(rank for rank, (_, grp) in zip(ranks, combined) if grp == 0)
    u1 = r1 - n1 * (n1 + 1) / 2.0
    u2 = n1 * n2 - u1
    u_stat = min(u1, u2)

    n = n1 + n2
    mu = n1 * n2 / 2.0
    var = (n1 * n2 / 12.0) * ((n + 1) - tie_correction / (n * (n - 1))) if n > 1 else 0.0
    if var <= 0.0:
        return round(u_stat, 3), 1.0
    # Continuity correction
    z = (abs(u_stat - mu) - 0.5) / math.sqrt(var)
    p_val = math.erfc(max(0.0, z) / math.sqrt(2.0))
    return round(u_stat, 3), p_val


def _bootstrap_speedup_ci(
    control_ms: list[float],
    candidate_ms: list[float],
    n_resamples: int = 1000,
    seed: int = 2026,
) -> tuple[float, float]:
    """Seeded nonparametric bootstrap 95% CI for median(control) / median(candidate)."""
    rng = random.Random(seed)
    n = min(len(control_ms), len(candidate_ms))
    ratios: list[float] = []
    for _ in range(n_resamples):
        idxs = [rng.randrange(n) for _ in range(n)]
        c_med = statistics.median(control_ms[i] for i in idxs)
        k_med = statistics.median(candidate_ms[i] for i in idxs)
        ratios.append(c_med / max(1e-9, k_med))
    ratios.sort()
    lo = ratios[int(0.025 * n_resamples)]
    hi = ratios[int(0.975 * n_resamples)]
    return round(lo, 3), round(hi, 3)


def _percentile(samples: list[float], pct: float) -> float:
    ordered = sorted(samples)
    if not ordered:
        return 0.0
    pos = (pct / 100.0) * (len(ordered) - 1)
    lo = int(math.floor(pos))
    hi = min(len(ordered) - 1, lo + 1)
    frac = pos - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


def run_interleaved_benchmark(
    label: str,
    control_fn: Callable[[], Any],
    candidate_fn: Callable[[], Any],
    runs: int = 30,
    warmup: int = 3,
    alpha: float = 0.01,
) -> dict[str, Any]:
    """Execute `runs` interleaved `Control -> Candidate -> Control` triplets plus an A/A noise check."""
    # Warmup (discarded to stabilize CPython caches & allocator arenas)
    for _ in range(warmup):
        control_fn()
        candidate_fn()

    ctrl_before_ms: list[float] = []
    ctrl_after_ms: list[float] = []
    ctrl_paired_ms: list[float] = []
    cand_ms: list[float] = []

    gc_was_enabled = gc.isenabled()
    gc.collect()
    gc.disable()
    try:
        for _ in range(runs):
            t0 = time.perf_counter_ns()
            control_fn()
            t1 = time.perf_counter_ns()
            candidate_fn()
            t2 = time.perf_counter_ns()
            control_fn()
            t3 = time.perf_counter_ns()

            b_ms = (t1 - t0) / 1_000_000.0
            c_ms = (t2 - t1) / 1_000_000.0
            a_ms = (t3 - t2) / 1_000_000.0

            ctrl_before_ms.append(b_ms)
            cand_ms.append(c_ms)
            ctrl_after_ms.append(a_ms)
            ctrl_paired_ms.append(0.5 * (b_ms + a_ms))
    finally:
        if gc_was_enabled:
            gc.enable()

    # A/A noise-floor audit: compare Control_before vs. Control_after across the same 30 runs
    aa_med_before = statistics.median(ctrl_before_ms)
    aa_med_after = statistics.median(ctrl_after_ms)
    aa_drift_pct = abs(aa_med_after - aa_med_before) / max(1e-9, aa_med_before) * 100.0
    _, aa_p_value = _mann_whitney_u_pvalue(ctrl_before_ms, ctrl_after_ms)

    ctrl_median = statistics.median(ctrl_paired_ms)
    cand_median = statistics.median(cand_ms)
    speedup = ctrl_median / max(1e-9, cand_median)

    u_stat, p_value = _mann_whitney_u_pvalue(ctrl_paired_ms, cand_ms)
    ci_low, ci_high = _bootstrap_speedup_ci(ctrl_paired_ms, cand_ms)

    # Gate rule: strictly faster (lower 95% CI > 1.0 + A/A noise margin) AND statistically significant (p < alpha)
    noise_margin = max(0.05, aa_drift_pct / 100.0)
    gate_passed = (ci_low > (1.0 + noise_margin)) and (p_value < alpha) and (cand_median < ctrl_median)

    return {
        "label": label,
        "protocol": "Control -> Candidate -> Control (interleaved A/B + A/A noise floor)",
        "runs": runs,
        "warmup_runs": warmup,
        "control_median_ms": round(ctrl_median, 3),
        "control_p95_ms": round(_percentile(ctrl_paired_ms, 95.0), 3),
        "candidate_median_ms": round(cand_median, 3),
        "candidate_p95_ms": round(_percentile(cand_ms, 95.0), 3),
        "speedup_ratio": round(speedup, 3),
        "bootstrap_95ci_speedup": [ci_low, ci_high],
        "mann_whitney_u": u_stat,
        "mann_whitney_p_value": round(p_value, 8),
        "aa_noise_check": {
            "control_before_median_ms": round(aa_med_before, 3),
            "control_after_median_ms": round(aa_med_after, 3),
            "aa_drift_pct": round(aa_drift_pct, 2),
            "aa_p_value": round(aa_p_value, 4),
            "aa_noise_floor_clean": aa_drift_pct < 10.0,
        },
        "noise_margin_threshold": round(1.0 + noise_margin, 3),
        "statistical_gate_passed": gate_passed,
    }


def make_ffi_dict_overhead_negative_control(
    records: list[dict[str, Any]],
    base_pipeline_fn: Callable[[list[dict[str, Any]]], Any],
) -> Callable[[], int]:
    """Simulate Nazmul Hasan's per-token Python dict marshaling anti-pattern across an FFI boundary.

    Runs the same hot-path computation PLUS allocates a Python `dict` per output element/token
    returned across the boundary—proving why per-element FFI dict returns make code SLOWER
    than batched native returns and confirming our 30x statistical gate REJECTS it.
    """

    def _run_dict_per_token() -> int:
        base_pipeline_fn(records)
        total = 0
        for rec in records:
            wrapped = [
                {"idx": i, "val": v, "flag": v > 120.0}
                for i, v in enumerate(rec["latencies_ms"])
            ]
            total += len(wrapped)
        return total

    return _run_dict_per_token


if __name__ == "__main__":
    from pathlib import Path
    import sys

    app_dir = Path(__file__).resolve().parent
    if str(app_dir) not in sys.path:
        sys.path.insert(0, str(app_dir))

    from baseline_workload import load_jsonl_batch, run_pipeline
    from hotpath_dispatch import run_accelerated_pipeline

    records = load_jsonl_batch()
    print("[timing] protocol: Control -> Candidate -> Control (interleaved A/B + A/A noise floor)")
    print(f"[timing] fixture : data/sample_telemetry.jsonl ({len(records)} records)")

    batched = run_interleaved_benchmark(
        label="hotpath_batch_vs_pure_python",
        control_fn=lambda: run_pipeline(records),
        candidate_fn=lambda: run_accelerated_pipeline(records),
        runs=30,
        warmup=3,
    )
    neg = run_interleaved_benchmark(
        label="negative_control_per_token_ffi_dict_overhead",
        control_fn=lambda: run_accelerated_pipeline(records),
        candidate_fn=make_ffi_dict_overhead_negative_control(records, run_accelerated_pipeline),
        runs=15,
        warmup=2,
    )

    for idx, res in enumerate((batched, neg), start=1):
        verdict = "PASS" if res["statistical_gate_passed"] else "REJECTED"
        aa = res["aa_noise_check"]
        aa_lbl = "CLEAN" if aa["aa_noise_floor_clean"] else "NOISY"
        ci_lo, ci_hi = res["bootstrap_95ci_speedup"]
        print("")
        print(f"[{idx}/2] {res['label']} (runs={res['runs']}, warmup={res['warmup_runs']})")
        print(f"  control_median   : {res['control_median_ms']:>7.3f} ms  (p95: {res['control_p95_ms']:.3f} ms)")
        print(f"  candidate_median : {res['candidate_median_ms']:>7.3f} ms  (p95: {res['candidate_p95_ms']:.3f} ms)")
        print(f"  speedup_ratio    : {res['speedup_ratio']:>7.3f}x    (95% CI: [{ci_lo:.3f}x, {ci_hi:.3f}x])")
        print(
            f"  mann_whitney     : U={res['mann_whitney_u']}, p={res['mann_whitney_p_value']:.8f}  |  "
            f"aa_drift={aa['aa_drift_pct']:.2f}% ({aa_lbl})"
        )
        print(f"  statistical_gate : {verdict} (margin >= {res['noise_margin_threshold']:.3f}x, alpha=0.01)")
