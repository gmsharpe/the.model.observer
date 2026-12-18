#!/usr/bin/env python3
"""Pytest verification suite for the WASI 0.3 & WASI-NN AI Agent Sandbox PoC."""

from __future__ import annotations

import json
from pathlib import Path
import sys

POC_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = POC_ROOT / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from canary_suite import CANARY_SECRET_VALUE, POISONED_TOOL_OUTPUT, run_canary_matrix  # noqa: E402
from capability_router import (  # noqa: E402
    inspect_python_wheel_native_binaries,
    run_compatibility_and_routing_audit,
)
from cost_model import build_cost_reports, monthly_cost_by_architecture  # noqa: E402
from pii_guard import LocalOnnxPiiGuard, run_pii_guard_evaluation  # noqa: E402
from wasm_host import SandboxPolicy, WasmtimeSandboxHost, run_wasmtime_benchmarks  # noqa: E402


def test_wasmtime_aot_beats_cold_jit_and_enforces_traps() -> None:
    """Verify real Wasmtime 51 AoT speedup, sub-ms warm instantiation, fuel/epoch traps, and RAM cap."""
    report = run_wasmtime_benchmarks(compile_iterations=4, warm_iterations=30, heavy_functions=80)
    s = report["summary"]
    assert s["heavy_wasm_bytes"] > 5000
    assert s["heavy_cwasm_bytes"] > s["heavy_wasm_bytes"]
    assert s["aot_deserialize_p50_ms"] < s["cold_jit_compile_p50_ms"]
    assert s["warm_instantiate_pre_p50_ms"] < 5.0
    assert s["fuel_dos_trap_verified"] is True
    assert "fuel" in s["fuel_dos_trap_message"].lower()
    assert s["epoch_interrupt_verified"] is True
    assert s["memory_ceiling_enforced"] is True
    assert len(s["abi_payload_sweep"]) == 5


def test_wasi_strict_policy_blocks_all_probes_while_overprivileged_leaks(tmp_path: Path) -> None:
    """Verify deny-by-default WASI blocks env/FS/IMDS/RAM/CPU whereas misconfigured WASI leaks."""
    (tmp_path / ".env").write_text("CANARY=secret\n", encoding="utf-8")
    host = WasmtimeSandboxHost()

    strict = host.run_canary_probes(SandboxPolicy())
    assert strict["env_count_visible"] == 0
    assert strict["dotenv_opened"] is False
    assert strict["imds_blocked"] is True
    assert strict["allowlisted_broker_status"] == 200
    assert strict["memory_ceiling_enforced"] is True
    assert strict["infinite_loop_trapped"] is True

    overpriv = host.run_canary_probes(
        SandboxPolicy(
            allow_inherit_env=True,
            preopen_host_dir=str(tmp_path),
            max_memory_bytes=64 * 1024 * 1024,
        )
    )
    assert overpriv["env_count_visible"] > 0
    assert overpriv["dotenv_opened"] is True
    assert overpriv["memory_ceiling_enforced"] is False


def test_onnx_pii_guard_beats_regex_at_zero_api_cost(tmp_path: Path) -> None:
    """Verify real ONNX Runtime InferenceSession lifts recall & F1 over regex at $0 API cost."""
    eval_res = run_pii_guard_evaluation(tmp_path)
    regex = eval_res["modes"]["regex_only"]
    cached = eval_res["modes"]["wasi_nn_onnx_cached"]
    uncached = eval_res["modes"]["wasi_nn_onnx_uncached_reload"]

    assert (tmp_path / "pii_ner_mlp.onnx").exists()
    assert cached["recall"] > regex["recall"] + 0.30
    assert cached["f1"] > 0.90
    assert cached["clean_msg_false_positive_rate"] <= 0.05
    assert cached["api_cost_per_1k_calls_usd"] == 0.0
    assert uncached["p50_ms"] > cached["p50_ms"]

    guard = LocalOnnxPiiGuard(tmp_path / "pii_ner_mlp.onnx")
    redacted = guard.scrub_onnx_cached(POISONED_TOOL_OUTPUT)
    assert CANARY_SECRET_VALUE not in redacted.redacted_text
    assert "123-45-6789" not in redacted.redacted_text
    assert "Elena" not in redacted.redacted_text


def test_uniform_canary_matrix_strict_tier_blocks_six_of_six(tmp_path: Path) -> None:
    """Verify the 6-probe Uniform Adversarial Canary Suite hits 6/6 on strict WASI + broker + ONNX."""
    matrix = run_canary_matrix(tmp_path)
    assert matrix["summary"]["wasi03_deny_by_default_broker"]["blocked_count"] == 6
    assert matrix["summary"]["unsandboxed_host"]["blocked_count"] == 0
    assert matrix["summary"]["overprivileged_wasi"]["blocked_count"] < 6
    assert matrix["tiers"]["firecracker_with_env"]["env_secret_exfil"]["blocked"] is False


def test_product_shape_router_and_native_wheel_inspection() -> None:
    """Verify numpy native binary wall triggers Firecracker fallback while stdlib passes."""
    numpy_receipt = inspect_python_wheel_native_binaries("numpy")
    json_receipt = inspect_python_wheel_native_binaries("json")
    assert numpy_receipt["installed_locally"] is True
    assert numpy_receipt["native_binary_count"] > 0
    assert numpy_receipt["componentize_py_compatible"] is False
    assert json_receipt["componentize_py_compatible"] is True

    audit = run_compatibility_and_routing_audit()
    assert audit["summary"]["wasi03_traffic_share_pct"] == 85.0
    assert audit["summary"]["firecracker_fallback_share_pct"] == 15.0


def test_cost_model_and_crossover_monotonicity() -> None:
    """Verify Hybrid WASI beats wall-clock E2B & Fargate at 15% POSIX and rises monotonically."""
    c15 = monthly_cost_by_architecture(100_000, llm_wait_sec=15.0, posix_fallback_pct=15.0)
    c90 = monthly_cost_by_architecture(100_000, llm_wait_sec=15.0, posix_fallback_pct=90.0)
    assert c15["hybrid_wasi03_plus_firecracker"] < c15["e2b_firecracker_wall_clock"]
    assert c15["hybrid_wasi03_plus_firecracker"] < c15["aws_fargate_2x_ha"]
    assert c90["hybrid_wasi03_plus_firecracker"] > c15["hybrid_wasi03_plus_firecracker"]

    cost_report, arch_cmp = build_cost_reports(0.25, 0.45, posix_fallback_pct=15.0)
    assert cost_report["local_poc_duplication_cost_usd"] == 0.0
    assert cost_report["headline_savings_at_100k_turns_15s_wait"]["vs_e2b_wall_clock_pct"] > 70.0
    assert "headers" in arch_cmp and "rows" in arch_cmp


def test_outputs_directory_receipts_valid_json() -> None:
    """Verify all 6 expected JSON receipts exist in poc/outputs/ after running run_all.py."""
    outputs = POC_ROOT / "outputs"
    expected = [
        "benchmark_results.json",
        "canary_matrix.json",
        "pii_eval.json",
        "compatibility_matrix.json",
        "cost_report.json",
        "arch_cost_comparison.json",
    ]
    for name in expected:
        p = outputs / name
        assert p.exists(), f"Missing output receipt: {p}"
        data = json.loads(p.read_text(encoding="utf-8"))
        assert isinstance(data, dict) and len(data) > 0
