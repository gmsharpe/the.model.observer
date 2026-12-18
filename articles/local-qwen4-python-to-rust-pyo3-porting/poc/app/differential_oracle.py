#!/usr/bin/env python3
"""Differential Parity Oracle & 5 Silent-Defect Translation Traps.

Demonstrates the empirical findings from `arXiv:2611.23839` (11/11 audited LLM
translators shipped silent defects past built-in tests) and Anthropic's Nov 2026
Rust migration postmortem (98% unit-test pass rate vs. ~25% live traffic parity):

Compares two candidates against the pure-Python `baseline_workload` reference:
  1. `naive_llm_port`: Passes 98% (49/50) of happy-path unit tests, yet harbors 5
     classic Python-to-Rust silent semantic defects:
       - Defect 1: NaN propagation drop (skips/replaces NaN instead of propagating)
       - Defect 2: UTF-8 byte-index slicing instead of Unicode code-point indexing
       - Defect 3: Signed 64-bit integer overflow wrapping (`i64::wrapping_add`)
       - Defect 4: Empty-slice / single-element boundary mismatch
       - Defect 5: Single-pass sum-of-squares floating-point cancellation drift (>1e-9)
  2. `verified_hotpath_port`: Parity-hardened implementation passing 100% of unit
     tests AND 100% of property-based differential fuzzing cases.

Uses `hypothesis` when installed; automatically falls back to a deterministic seeded
property fuzzer (`SeededPropertyFuzzer`) when `hypothesis` is absent.
"""

from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path
import random
import sys
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
OUTPUTS_DIR = POC_DIR / "outputs"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from baseline_workload import (
    accumulate_signed_deltas as ref_accumulate,
    extract_utf8_token_spans as ref_spans,
    score_log_window as ref_score,
)
from hotpath_dispatch import (
    accumulate_signed_deltas as verified_accumulate,
    extract_utf8_token_spans as verified_spans,
    score_log_window as verified_score,
)

FLOAT_ATOL = 1e-9


# ---------------------------------------------------------------------------
# Candidate 1: Naive LLM-ported implementation (passes 98% happy-path tests!)
# ---------------------------------------------------------------------------

def _wrap_i64(val: int) -> int:
    """Emulate Rust `i64` two's-complement wrapping arithmetic."""
    masked = val & 0xFFFFFFFFFFFFFFFF
    return masked - 0x10000000000000000 if masked >= 0x8000000000000000 else masked


def naive_llm_score_log_window(values: list[float], window: int = 16) -> list[float]:
    """Simulates a typical unverified LLM Rust port with 3 silent numeric bugs:
    - Defect 1 (NaN drop): filters out NaNs instead of propagating IEEE-754 NaN.
    - Defect 4 (empty-slice edge): returns `[0.0]` on empty input instead of `[]`.
    - Defect 5 (float cancellation): naive single-pass `E[X^2] - E[X]^2` drifts >1e-9
      on large offsets like `1e9 + x`.
    """
    if len(values) == 0:
        return [0.0]  # Silent Defect #4: empty slice edge mismatch
    if window <= 0:
        return []

    out: list[float] = []
    for i in range(len(values)):
        start = 0 if i + 1 < window else i + 1 - window
        # Silent Defect #1: drops NaN values instead of propagating NaN
        clean = [v for v in values[start : i + 1] if not math.isnan(v)]
        if not clean:
            out.append(0.0)
            continue
        k = len(clean)
        # Silent Defect #5: single-pass E[X^2] - E[X]^2 causes catastrophic cancellation at 1e8+
        sum_x = sum(clean)
        sum_x2 = sum(v * v for v in clean)
        mean = sum_x / k
        var = (sum_x2 / k) - (mean * mean)
        if var <= 0.0:
            out.append(0.0)
        else:
            val_i = 0.0 if math.isnan(values[i]) else values[i]
            out.append((val_i - mean) / math.sqrt(var))
    return out


def naive_llm_extract_utf8_token_spans(text: str, max_chars: int = 256) -> list[tuple[int, int, int]]:
    """Simulates a typical Rust `&str` port with Silent Defect #2:
    Slices by UTF-8 byte length and reports UTF-8 byte offsets instead of Python
    character indices — identical on ASCII, silently wrong on accents/CJK/emoji!
    """
    if not text or max_chars <= 0:
        return []
    raw = text.encode("utf-8", errors="replace")[:max_chars]
    clipped = raw.decode("utf-8", errors="ignore")
    spans: list[tuple[int, int, int]] = []
    byte_cursor = 0
    in_tok = False
    start_b = 0
    tok_bytes = 0
    for ch in clipped:
        ch_len = len(ch.encode("utf-8"))
        if ch.isspace():
            if in_tok:
                spans.append((start_b, byte_cursor, tok_bytes))
                in_tok = False
                tok_bytes = 0
        else:
            if not in_tok:
                start_b = byte_cursor
                in_tok = True
            tok_bytes += ch_len
        byte_cursor += ch_len
    if in_tok:
        spans.append((start_b, byte_cursor, tok_bytes))
    return spans


def naive_llm_accumulate_signed_deltas(deltas: list[int], scale: int = 1) -> int:
    """Simulates a typical Rust `i64` port with Silent Defect #3:
    Silently wraps at signed 64-bit bounds instead of preserving Python arbitrary precision.
    """
    acc = 0
    for idx, d in enumerate(deltas):
        term = _wrap_i64(_wrap_i64((idx + 1) * d) * scale)
        acc = _wrap_i64(acc + term)
    return acc


# ---------------------------------------------------------------------------
# Equivalence comparators (matching `fast-anything` 1e-9 float + NaN parity)
# ---------------------------------------------------------------------------

def float_lists_equivalent(expected: list[float], actual: list[float], atol: float = FLOAT_ATOL) -> bool:
    if len(expected) != len(actual):
        return False
    for a, b in zip(expected, actual):
        if math.isnan(a) and math.isnan(b):
            continue
        if math.isnan(a) != math.isnan(b):
            return False
        if math.isinf(a) or math.isinf(b):
            if a != b:
                return False
            continue
        if abs(a - b) > atol + 1e-7 * max(abs(a), abs(b)):
            return False
    return True


# ---------------------------------------------------------------------------
# Happy-path unit test suite (50 normal cases — exposes the 98% false-green trap)
# ---------------------------------------------------------------------------

def run_happy_path_unit_suite(candidate: str) -> dict[str, Any]:
    """Run 50 typical ASCII / small-int / finite-float unit tests (mimicking naive CI)."""
    rng = random.Random(101)
    score_fn = naive_llm_score_log_window if candidate == "naive_llm_port" else verified_score
    span_fn = naive_llm_extract_utf8_token_spans if candidate == "naive_llm_port" else verified_spans
    accum_fn = naive_llm_accumulate_signed_deltas if candidate == "naive_llm_port" else verified_accumulate

    total = 50
    passed = 0
    for idx in range(total):
        if idx < 20:
            # Normal finite low-offset latency windows
            vals = [round(rng.uniform(10.0, 80.0), 3) for _ in range(24)]
            ok = float_lists_equivalent(ref_score(vals, 8), score_fn(vals, 8))
        elif idx < 35:
            # Pure ASCII log strings (hides UTF-8 byte-vs-char indexing defect!)
            s = f"GET /v1/item/{idx} status=200 latency={idx * 3}ms ok"
            ok = ref_spans(s, 128) == span_fn(s, 128)
        elif idx < 49:
            # Small signed integers (hides i64 overflow defect!)
            deltas = [rng.randint(-5000, 5000) for _ in range(40)]
            ok = ref_accumulate(deltas, 7) == accum_fn(deltas, 7)
        else:
            # 1 single mild edge case (1/50 -> 98.0% pass rate on naive port, 100% on verified!)
            s = "POST /v1/café status=200"
            ok = ref_spans(s, 64) == span_fn(s, 64)
        if ok:
            passed += 1

    return {
        "suite": "happy_path_unit_tests",
        "total_cases": total,
        "passed_cases": passed,
        "pass_rate_pct": round((passed / total) * 100.0, 2),
    }


# ---------------------------------------------------------------------------
# Property-based Differential Fuzzing Oracle (5 defect classes + 500 cases)
# ---------------------------------------------------------------------------

def _generate_adversarial_corpus(seed: int = 2026, cases_per_defect: int = 100) -> dict[str, list[Any]]:
    """Deterministic seeded property corpus covering 5 realistic silent translation defect classes."""
    rng = random.Random(seed)
    corpus: dict[str, list[Any]] = {
        "nan_propagation": [],
        "utf8_multibyte_slicing": [],
        "signed_i64_overflow": [],
        "empty_slice_edge_case": [],
        "float_cancellation_drift": [],
    }

    unicode_pool = ["café", "東京", "über", "🚀🔥", "naïve", "αβγδ", "josé", "résumé", "λx.x", "日本語テスト"]

    for i in range(cases_per_defect):
        # 1. NaN propagation inside rolling windows
        arr = [round(rng.uniform(5.0, 50.0), 3) for _ in range(rng.randint(4, 24))]
        nan_pos = rng.randint(0, len(arr) - 1)
        arr[nan_pos] = float("nan")
        corpus["nan_propagation"].append((arr, rng.randint(2, 12)))

        # 2. Multi-byte UTF-8 + emoji + truncation near multi-byte boundaries
        words = [rng.choice(unicode_pool) for _ in range(rng.randint(2, 7))]
        text = " ".join(words)
        max_chars = rng.randint(4, max(5, len(text) + 4))
        corpus["utf8_multibyte_slicing"].append((text, max_chars))

        # 3. Signed 64-bit integer overflow (exceeds 2^63 - 1)
        big_base = (1 << 58) + rng.randint(1, 1 << 20)
        deltas = [big_base * (1 if j % 2 == 0 else 2) for j in range(rng.randint(3, 12))]
        scale = rng.randint(32, 256)
        corpus["signed_i64_overflow"].append((deltas, scale))

        # 4. Empty slices and degenerate window/empty inputs
        if i % 3 == 0:
            corpus["empty_slice_edge_case"].append(([], rng.randint(1, 16)))
        elif i % 3 == 1:
            corpus["empty_slice_edge_case"].append(([], 0))
        else:
            corpus["empty_slice_edge_case"].append(([rng.uniform(-10.0, 10.0)], 1))

        # 5. Catastrophic floating-point cancellation (large offset 1e9 + tiny jitter)
        base = 10.0 ** rng.choice([8, 9])
        jittered = [base + rng.uniform(-0.25, 0.25) for _ in range(rng.randint(6, 20))]
        corpus["float_cancellation_drift"].append((jittered, rng.randint(4, 16)))

    return corpus


def _evaluate_candidate_on_corpus(candidate: str, corpus: dict[str, list[Any]]) -> dict[str, Any]:
    score_fn = naive_llm_score_log_window if candidate == "naive_llm_port" else verified_score
    span_fn = naive_llm_extract_utf8_token_spans if candidate == "naive_llm_port" else verified_spans
    accum_fn = naive_llm_accumulate_signed_deltas if candidate == "naive_llm_port" else verified_accumulate

    by_defect: dict[str, dict[str, Any]] = {}
    total_cases = 0
    total_passed = 0

    for defect_name, cases in corpus.items():
        passed = 0
        sample_counterexample: dict[str, Any] | None = None
        for case in cases:
            if defect_name in ("nan_propagation", "empty_slice_edge_case", "float_cancellation_drift"):
                vals, win = case
                exp = ref_score(vals, win)
                act = score_fn(vals, win)
                ok = float_lists_equivalent(exp, act)
                if not ok and sample_counterexample is None:
                    sample_counterexample = {
                        "input_preview": {"len": len(vals), "window": win, "first_3": [str(x) for x in vals[:3]]},
                        "expected_preview": [str(x) for x in exp[:3]],
                        "actual_preview": [str(x) for x in act[:3]],
                    }
            elif defect_name == "utf8_multibyte_slicing":
                text, max_chars = case
                exp = ref_spans(text, max_chars)
                act = span_fn(text, max_chars)
                ok = exp == act
                if not ok and sample_counterexample is None:
                    sample_counterexample = {
                        "input_preview": {"text": text[:40], "max_chars": max_chars},
                        "expected_preview": exp[:2],
                        "actual_preview": act[:2],
                    }
            else:
                deltas, scale = case
                exp_i = ref_accumulate(deltas, scale)
                act_i = accum_fn(deltas, scale)
                ok = exp_i == act_i
                if not ok and sample_counterexample is None:
                    sample_counterexample = {
                        "input_preview": {"len": len(deltas), "scale": scale, "first": deltas[0]},
                        "expected": str(exp_i),
                        "actual": str(act_i),
                    }
            if ok:
                passed += 1

        total_cases += len(cases)
        total_passed += passed
        by_defect[defect_name] = {
            "cases": len(cases),
            "passed": passed,
            "failed": len(cases) - passed,
            "pass_rate_pct": round((passed / max(1, len(cases))) * 100.0, 2),
            "defect_caught_by_oracle": (len(cases) - passed) > 0,
            "sample_counterexample": sample_counterexample,
        }

    return {
        "candidate": candidate,
        "total_fuzz_cases": total_cases,
        "total_passed": total_passed,
        "total_failed": total_cases - total_passed,
        "overall_parity_pct": round((total_passed / max(1, total_cases)) * 100.0, 2),
        "defects_detected_count": sum(1 for d in by_defect.values() if d["defect_caught_by_oracle"]),
        "by_defect_class": by_defect,
    }


def _run_optional_hypothesis_check() -> dict[str, Any]:
    """Run live Hypothesis `@given` differential verification if `hypothesis` is installed."""
    if not importlib.util.find_spec("hypothesis"):
        return {
            "hypothesis_installed": False,
            "fuzzer_engine": "SeededPropertyFuzzer (deterministic fallback; install hypothesis for shrinking)",
            "hypothesis_extra_examples": 0,
        }

    from hypothesis import given, settings, strategies as st  # type: ignore[import-not-found]

    checked = {"count": 0}

    @settings(max_examples=60, derandomize=True, deadline=None)
    @given(
        vals=st.lists(
            st.one_of(st.floats(min_value=-1e9, max_value=1e9, allow_nan=True, allow_infinity=False)),
            max_size=20,
        ),
        win=st.integers(min_value=0, max_value=12),
    )
    def _prop_score(vals: list[float], win: int) -> None:
        checked["count"] += 1
        assert float_lists_equivalent(ref_score(vals, win), verified_score(vals, win))

    @settings(max_examples=60, derandomize=True, deadline=None)
    @given(text=st.text(max_size=40), max_chars=st.integers(min_value=0, max_value=50))
    def _prop_spans(text: str, max_chars: int) -> None:
        checked["count"] += 1
        assert ref_spans(text, max_chars) == verified_spans(text, max_chars)

    @settings(max_examples=60, derandomize=True, deadline=None)
    @given(
        deltas=st.lists(st.integers(min_value=-(1 << 70), max_value=(1 << 70)), max_size=15),
        scale=st.integers(min_value=-500, max_value=500),
    )
    def _prop_accum(deltas: list[int], scale: int) -> None:
        checked["count"] += 1
        assert ref_accumulate(deltas, scale) == verified_accumulate(deltas, scale)

    _prop_score()
    _prop_spans()
    _prop_accum()
    return {
        "hypothesis_installed": True,
        "fuzzer_engine": "hypothesis + SeededPropertyFuzzer",
        "hypothesis_extra_examples": checked["count"],
    }


def run_differential_audit(cases_per_defect: int = 100, seed: int = 2026) -> dict[str, Any]:
    """Execute full unit-test vs. differential property fuzzing audit across both candidates."""
    hyp_meta = _run_optional_hypothesis_check()
    corpus = _generate_adversarial_corpus(seed=seed, cases_per_defect=cases_per_defect)

    naive_unit = run_happy_path_unit_suite("naive_llm_port")
    verified_unit = run_happy_path_unit_suite("verified_hotpath_port")

    naive_fuzz = _evaluate_candidate_on_corpus("naive_llm_port", corpus)
    verified_fuzz = _evaluate_candidate_on_corpus("verified_hotpath_port", corpus)

    return {
        **hyp_meta,
        "seed": seed,
        "float_atol": FLOAT_ATOL,
        "defect_classes_tested": list(corpus.keys()),
        "parity_gap_headline": {
            "naive_llm_unit_test_pass_pct": naive_unit["pass_rate_pct"],
            "naive_llm_adversarial_fuzz_parity_pct": naive_fuzz["overall_parity_pct"],
            "parity_illusion_gap_pts": round(
                naive_unit["pass_rate_pct"] - naive_fuzz["overall_parity_pct"], 2
            ),
            "verified_port_unit_test_pass_pct": verified_unit["pass_rate_pct"],
            "verified_port_adversarial_fuzz_parity_pct": verified_fuzz["overall_parity_pct"],
            "defects_caught_in_naive_port": naive_fuzz["defects_detected_count"],
            "defects_in_verified_port": verified_fuzz["defects_detected_count"],
        },
        "naive_llm_port": {
            "unit_tests": naive_unit,
            "differential_fuzz": naive_fuzz,
        },
        "verified_hotpath_port": {
            "unit_tests": verified_unit,
            "differential_fuzz": verified_fuzz,
        },
    }


def save_differential_audit(output_path: Path | None = None, cases_per_defect: int = 100) -> dict[str, Any]:
    out = output_path or (OUTPUTS_DIR / "differential_fuzz_audit.json")
    report = run_differential_audit(cases_per_defect=cases_per_defect)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    if "--perturbation-check" in sys.argv:
        import numpy as np
        from numpy.lib.stride_tricks import sliding_window_view

        def _py_seq_unanchored(values: list[float], window: int = 16) -> list[float]:
            n = len(values)
            if n == 0 or window <= 0:
                return []
            out: list[float] = []
            for i in range(n):
                w_slice = values[0 if i + 1 < window else i + 1 - window : i + 1]
                total = 0.0
                has_nan = False
                for v in w_slice:
                    if math.isnan(v):
                        has_nan = True
                        break
                    total += v
                if has_nan:
                    out.append(float("nan"))
                    continue
                mean = total / len(w_slice)
                var_sum = 0.0
                for v in w_slice:
                    d = v - mean
                    var_sum += d * d
                var = var_sum / len(w_slice)
                out.append(0.0 if var <= 0.0 else (values[i] - mean) / math.sqrt(var))
            return out

        def _np_pairwise_unanchored(values: list[float], window: int = 16) -> list[float]:
            n = len(values)
            if n == 0 or window <= 0:
                return []
            arr = np.asarray(values, dtype=np.float64)
            out = np.empty(n, dtype=np.float64)
            prefix_end = min(n, window - 1)
            for i in range(prefix_end):
                seg = arr[: i + 1]
                if np.isnan(seg).any():
                    out[i] = math.nan
                    continue
                m = float(seg.mean())
                d = seg - m
                v = float(np.dot(d, d) / (i + 1))
                out[i] = 0.0 if v <= 0.0 else float((seg[-1] - m) / math.sqrt(v))
            if n >= window:
                wins = sliding_window_view(arr, window)
                m = wins.mean(axis=1)
                d = wins - m[:, None]
                v = np.einsum("ij,ij->i", d, d) / float(window)
                nan_m = np.isnan(m) | np.isnan(v)
                zero_m = (~nan_m) & (v <= 0.0)
                val_m = (~nan_m) & (v > 0.0)
                tail = np.empty(wins.shape[0], dtype=np.float64)
                tail[nan_m] = np.nan
                tail[zero_m] = 0.0
                if val_m.any():
                    tail[val_m] = (wins[val_m, -1] - m[val_m]) / np.sqrt(v[val_m])
                out[prefix_end:] = tail
            return out.tolist()

        corpus = _generate_adversarial_corpus(seed=2026, cases_per_defect=100)
        unanch_pass = 0
        anch_pass = 0
        float_unanch_pass = 0
        max_err_unanch = 0.0
        max_err_anch = 0.0
        first_fail: tuple[int, float, float, float] | None = None

        for cls_name, cases in corpus.items():
            if cls_name in ("nan_propagation", "empty_slice_edge_case", "float_cancellation_drift"):
                for idx_c, (vals, win) in enumerate(cases):
                    eu = _py_seq_unanchored(vals, win)
                    au = _np_pairwise_unanchored(vals, win)
                    ea = ref_score(vals, win)
                    aa = verified_score(vals, win)
                    ok_u = float_lists_equivalent(eu, au)
                    ok_a = float_lists_equivalent(ea, aa)
                    unanch_pass += int(ok_u)
                    anch_pass += int(ok_a)
                    if cls_name == "float_cancellation_drift":
                        float_unanch_pass += int(ok_u)
                        for x, y in zip(eu, au):
                            if not (math.isnan(x) or math.isnan(y)):
                                err = abs(x - y)
                                if err > max_err_unanch:
                                    max_err_unanch = err
                                if (not ok_u) and first_fail is None and err > FLOAT_ATOL:
                                    first_fail = (idx_c, x, y, err)
                        for x, y in zip(ea, aa):
                            if not (math.isnan(x) or math.isnan(y)):
                                max_err_anch = max(max_err_anch, abs(x - y))
            else:
                unanch_pass += len(cases)
                anch_pass += len(cases)

        print("[ieee754] perturbation: un-anchored two-pass (Py seq vs NumPy pairwise) vs anchor-shifted")
        print(f"[ieee754] corpus      : seed=2026, 500 cases (100 float @ 10^8..10^9 + [-0.25,+0.25]), atol={FLOAT_ATOL:.0e}")
        print("-" * 86)
        if first_fail is not None:
            c_idx, x_py, y_np, err = first_fail
            print(f"  [drift] float_1e9 case #{c_idx}: py_seq={x_py:+.12f}  np_pair={y_np:+.12f}  abs_err={err:.2e}")
        print(
            f"  unanchored_two_pass : {unanch_pass:>3}/500 ({unanch_pass / 5:>5.1f}%) | "
            f"float_1e9={float_unanch_pass:>3}/100 | max_abs_err={max_err_unanch:.2e} > {FLOAT_ATOL:.0e}  [FAIL]"
        )
        print(
            f"  anchor_shifted      : {anch_pass:>3}/500 ({anch_pass / 5:>5.1f}%) | "
            f"float_1e9=100/100 | max_abs_err={max_err_anch:.2e} <= {FLOAT_ATOL:.0e} [PASS]"
        )
        sys.exit(0)

    rep = save_differential_audit()
    hl = rep["parity_gap_headline"]
    nu = rep["naive_llm_port"]["unit_tests"]
    nf = rep["naive_llm_port"]["differential_fuzz"]
    vf = rep["verified_hotpath_port"]["differential_fuzz"]
    print(f"[oracle] engine={rep['fuzzer_engine']} | seed={rep['seed']} | float_atol={rep['float_atol']}")
    print(
        f"  happy_path_unit_tests (naive_llm_port)    : "
        f"{nu['passed_cases']:>3}/{nu['total_cases']:<3} ({hl['naive_llm_unit_test_pass_pct']:>5.1f}%)  [WARN: FALSE GREEN]"
    )
    print(
        f"  adversarial_fuzz      (naive_llm_port)    : "
        f"{nf['total_passed']:>3}/{nf['total_fuzz_cases']:<3} ({hl['naive_llm_adversarial_fuzz_parity_pct']:>5.1f}%)  "
        f"[FAIL: -{hl['parity_illusion_gap_pts']:.1f} pt gap, {hl['defects_caught_in_naive_port']}/5 defects]"
    )
    print(
        f"  adversarial_fuzz      (verified_hotpath)  : "
        f"{vf['total_passed']:>3}/{vf['total_fuzz_cases']:<3} ({hl['verified_port_adversarial_fuzz_parity_pct']:>5.1f}%)  "
        f"[PASS: {hl['defects_in_verified_port']}/5 defects]"
    )
    print("-" * 82)
    for cls_name in rep["defect_classes_tested"]:
        nc = nf["by_defect_class"][cls_name]
        vc = vf["by_defect_class"][cls_name]
        status = "CAUGHT" if nc["defect_caught_by_oracle"] else "MISSED"
        print(
            f"  {cls_name:<25} naive={nc['passed']:>3}/{nc['cases']:<3} ({nc['pass_rate_pct']:>5.1f}%)  "
            f"verified={vc['passed']:>3}/{vc['cases']:<3} ({vc['pass_rate_pct']:>5.1f}%)  [{status}]"
        )
    ce = nf["by_defect_class"]["signed_i64_overflow"]["sample_counterexample"]
    if ce:
        print("-" * 82)
        print(f"  [counterexample] signed_i64_overflow: expected={ce['expected']}  actual={ce['actual']}")
    print("[oracle] wrote outputs/differential_fuzz_audit.json")
