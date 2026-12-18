"""Unit and integration test suite for the local-qwen4-python-to-rust-pyo3-porting PoC.

Run on Windows with:
    $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
    pytest articles/local-qwen4-python-to-rust-pyo3-porting/poc/app/tests/test_poc.py -v
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys

import pytest

APP_DIR = Path(__file__).resolve().parent.parent
POC_DIR = APP_DIR.parent
ARTICLE_DIR = POC_DIR.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from baseline_workload import (
    accumulate_signed_deltas,
    extract_utf8_token_spans,
    generate_workload_batch,
    run_pipeline,
    score_log_window,
)
from differential_oracle import (
    float_lists_equivalent,
    naive_llm_accumulate_signed_deltas,
    naive_llm_extract_utf8_token_spans,
    naive_llm_score_log_window,
    run_differential_audit,
)
from hotpath_dispatch import (
    accumulate_signed_deltas as fast_accumulate,
    active_backend,
    audit_pyo3_030_crate,
    extract_utf8_token_spans as fast_spans,
    run_accelerated_pipeline,
    score_log_window as fast_score,
)
from profiler_selector import profile_baseline_workload
from run_benchmark import compute_serverless_billing_roi, run_replay
from timing_harness import run_interleaved_benchmark


def test_profiler_identifies_slow_hot_functions() -> None:
    report = profile_baseline_workload(iterations=3)
    assert report["profiler_backend"] == "cProfile"
    hot_names = {f["function"] for f in report["selected_hot_functions"]}
    assert hot_names == {
        "score_log_window",
        "extract_utf8_token_spans",
        "accumulate_signed_deltas",
    }
    # The 3 hot functions must dominate CPU time
    assert report["selected_hot_cum_cpu_pct"] >= 70.0


def test_pyo3_030_crate_uses_modern_api_and_zero_deprecated_symbols() -> None:
    audit = audit_pyo3_030_crate()
    assert audit["pyo3_version_pinned_0_30_1"] is True
    assert audit["deprecated_pre_0_27_symbols_found"] == []
    assert audit["required_0_30_1_symbols_present"]["Python::attach"] is True
    assert audit["required_0_30_1_symbols_present"]["py.detach"] is True
    assert audit["required_0_30_1_symbols_present"][".cast::<"] is True
    assert audit["static_api_audit_passed"] is True


def test_kill_switch_forces_python_fallback_with_exact_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    batch = generate_workload_batch(seed=7, n_records=10, series_len=80)
    expected = run_pipeline(batch)

    monkeypatch.setenv("FAST_ANYTHING_DISABLE", "0")
    assert active_backend() != "python_fallback_killswitch"
    assert run_accelerated_pipeline(batch) == expected

    monkeypatch.setenv("FAST_ANYTHING_DISABLE", "1")
    assert active_backend() == "python_fallback_killswitch"
    assert run_accelerated_pipeline(batch) == expected


def test_five_silent_defects_caught_in_naive_port_and_fixed_in_verified_port() -> None:
    # Defect 1: NaN propagation
    nan_vals = [10.0, 20.0, float("nan"), 15.0, 18.0]
    ref_nan = score_log_window(nan_vals, 3)
    assert math.isnan(ref_nan[2]) and math.isnan(ref_nan[3])
    assert not float_lists_equivalent(ref_nan, naive_llm_score_log_window(nan_vals, 3))
    assert float_lists_equivalent(ref_nan, fast_score(nan_vals, 3))

    # Defect 2: UTF-8 multi-byte code-point vs. byte indexing
    uni = "café 東京 🚀 ok"
    ref_u = extract_utf8_token_spans(uni, 10)
    assert naive_llm_extract_utf8_token_spans(uni, 10) != ref_u
    assert fast_spans(uni, 10) == ref_u

    # Defect 3: Signed 64-bit integer overflow wrapping
    big_deltas = [1 << 60, 1 << 60, 1 << 60]
    ref_i = accumulate_signed_deltas(big_deltas, 64)
    assert naive_llm_accumulate_signed_deltas(big_deltas, 64) != ref_i
    assert fast_accumulate(big_deltas, 64) == ref_i

    # Defect 4: Empty-slice edge case
    assert score_log_window([], 8) == []
    assert naive_llm_score_log_window([], 8) != []
    assert fast_score([], 8) == []

    # Defect 5: Catastrophic floating-point cancellation at 1e9 offset
    large_offset = [1e9 + 0.1, 1e9 - 0.1, 1e9 + 0.2, 1e9 - 0.2, 1e9 + 0.05]
    ref_c = score_log_window(large_offset, 4)
    assert not float_lists_equivalent(ref_c, naive_llm_score_log_window(large_offset, 4))
    assert float_lists_equivalent(ref_c, fast_score(large_offset, 4))


def test_differential_audit_exposes_unit_vs_fuzz_parity_gap() -> None:
    audit = run_differential_audit(cases_per_defect=40, seed=2026)
    hl = audit["parity_gap_headline"]
    assert hl["naive_llm_unit_test_pass_pct"] == 98.0
    assert hl["naive_llm_adversarial_fuzz_parity_pct"] < 35.0
    assert hl["defects_caught_in_naive_port"] == 5
    assert hl["verified_port_unit_test_pass_pct"] == 100.0
    assert hl["verified_port_adversarial_fuzz_parity_pct"] == 100.0
    assert hl["defects_in_verified_port"] == 0


def test_30x_interleaved_timing_gate_passes_on_real_speedup() -> None:
    batch = generate_workload_batch(seed=42, n_records=24, series_len=250)
    res = run_interleaved_benchmark(
        label="test_hotpath",
        control_fn=lambda: run_pipeline(batch),
        candidate_fn=lambda: run_accelerated_pipeline(batch),
        runs=15,
        warmup=2,
    )
    assert res["speedup_ratio"] > 1.5
    assert res["mann_whitney_p_value"] < 0.01
    assert res["statistical_gate_passed"] is True


def test_serverless_billing_granularity_lambda_vs_cloud_run() -> None:
    roi = compute_serverless_billing_roi(python_ms=40.0, rust_ms=4.0)
    hl = roi["headline_10m_req_mo"]
    # AWS Lambda ARM64 bills 1 ms increments -> 90% compute savings on 40ms -> 4ms
    assert hl["aws_lambda_compute_savings_pct"] == 90.0
    assert hl["aws_lambda_monthly_savings_usd"] > 4.0
    # GCP Cloud Run (c=1) enforces a 100 ms billing floor -> $0.00 saved on 40ms -> 4ms
    assert hl["gcp_cloud_run_c1_python_usd"] == hl["gcp_cloud_run_c1_rust_usd"]
    assert hl["gcp_cloud_run_c1_monthly_savings_usd"] == 0.0


def test_end_to_end_replay_emits_all_five_json_artifacts() -> None:
    results = run_replay(timing_runs=10, fuzz_cases_per_defect=25)
    assert results["actual_run_api_spend_usd"] == 0.0
    assert results["kill_switch_verification"]["outputs_identical_to_baseline"] is True
    assert results["timing_30x_interleaved"]["statistical_gate_passed"] is True
    # Negative control (per-token FFI dict allocation overhead) must be REJECTED by the timing gate
    assert results["timing_negative_control_ffi_dict"]["statistical_gate_passed"] is False
    assert results["timing_negative_control_ffi_dict"]["speedup_ratio"] < 1.0

    expected_files = [
        POC_DIR / "outputs" / "profiler_hotspots.json",
        POC_DIR / "outputs" / "differential_fuzz_audit.json",
        POC_DIR / "outputs" / "benchmark_results.json",
        POC_DIR / "outputs" / "cost_report.json",
        ARTICLE_DIR / "assets" / "tables" / "arch_cost_comparison.json",
    ]
    for fpath in expected_files:
        assert fpath.exists(), f"Missing artifact: {fpath}"
        parsed = json.loads(fpath.read_text(encoding="utf-8"))
        assert isinstance(parsed, dict)
