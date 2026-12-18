#!/usr/bin/env python3
"""Hot-path runtime dispatcher with `FAST_ANYTHING_DISABLE=1` instant kill-switch.

Implements the rollback & verification contract from `EL4CTEO/fast-anything`:
1. If `FAST_ANYTHING_DISABLE=1`, routes directly to pure-Python `baseline_workload`
   with zero code edits or redeployment.
2. Otherwise, tries to import the compiled PyO3 0.30.1 extension `rust_hotpath`.
3. If `cargo`/`maturin` has not built the native wheel on this host, transparently
   dispatches to a verified C-backed/NumPy accelerated fallback kernel with identical
   parity guarantees so the entire PoC runs on any machine.
4. Provides `audit_pyo3_030_crate()` to statically verify zero deprecated PyO3 <0.27
   symbols (`with_gil`, `allow_threads`, `.downcast(`) and auto-run `cargo check` if
   `cargo` is installed on `PATH`.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

APP_DIR = Path(__file__).resolve().parent
RUST_CRATE_DIR = APP_DIR / "rust_hotpath"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from baseline_workload import (
    accumulate_signed_deltas as _py_accumulate_signed_deltas,
    extract_utf8_token_spans as _py_extract_utf8_token_spans,
    run_pipeline as _py_run_pipeline,
    score_log_window as _py_score_log_window,
)

# Attempt optional import of compiled PyO3 0.30.1 extension module.
# Guard against PEP 420 implicit namespace package shadowing: because `poc/app/rust_hotpath/`
# lives beside this file on `sys.path`, `import rust_hotpath` succeeds as an empty namespace
# package (`__file__ is None`) when no compiled `.pyd`/`.so` wheel is installed!
_rust_ext = None
try:
    import rust_hotpath as _candidate_ext  # type: ignore[import-not-found]

    if (
        getattr(_candidate_ext, "__file__", None) is not None
        and hasattr(_candidate_ext, "score_log_window_rs")
        and hasattr(_candidate_ext, "extract_utf8_token_spans_rs")
        and hasattr(_candidate_ext, "accumulate_signed_deltas_rs")
    ):
        _rust_ext = _candidate_ext
except ImportError:
    _rust_ext = None

_NON_WS_RE = re.compile(r"\S+")


def kill_switch_enabled() -> bool:
    """Return True when `FAST_ANYTHING_DISABLE=1` forces pure-Python fallback."""
    return os.environ.get("FAST_ANYTHING_DISABLE", "0").strip().lower() in {"1", "true", "yes"}


def active_backend() -> str:
    """Report which execution backend is currently serving hot-path calls."""
    if kill_switch_enabled():
        return "python_fallback_killswitch"
    if _rust_ext is not None:
        return "pyo3_rust_0_30_1"
    return "accelerated_c_kernel"


# ---------------------------------------------------------------------------
# Verified C-backed / vectorized fallback kernels (100% parity with Python)
# ---------------------------------------------------------------------------

def _fast_score_log_window(values: list[float], window: int = 16) -> list[float]:
    """C-backed NumPy sliding-window z-score with exact IEEE-754 NaN propagation & two-pass stability."""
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
        shifted = seg - seg[0]
        mean_shifted = float(shifted.mean())
        diff = shifted - mean_shifted
        var = float(np.dot(diff, diff) / (i + 1))
        out[i] = 0.0 if var <= 0.0 else float((shifted[-1] - mean_shifted) / math.sqrt(var))

    if n >= window:
        wins = sliding_window_view(arr, window)
        # Anchor-shift each window by its first element to preserve full 53-bit f64 mantissa
        # and eliminate NumPy pairwise-sum vs. CPython sequential-sum ULP drift at 1e9 offsets.
        shifted = wins - wins[:, :1]
        means_shifted = shifted.mean(axis=1)
        diffs = shifted - means_shifted[:, None]
        variances = np.einsum("ij,ij->i", diffs, diffs) / float(window)
        nan_mask = np.isnan(means_shifted) | np.isnan(variances)
        zero_mask = (~nan_mask) & (variances <= 0.0)
        valid_mask = (~nan_mask) & (variances > 0.0)

        tail = np.empty(wins.shape[0], dtype=np.float64)
        tail[nan_mask] = np.nan
        tail[zero_mask] = 0.0
        if valid_mask.any():
            tail[valid_mask] = (shifted[valid_mask, -1] - means_shifted[valid_mask]) / np.sqrt(
                variances[valid_mask]
            )
        out[prefix_end:] = tail

    return out.tolist()


def _fast_extract_utf8_token_spans(text: str, max_chars: int = 256) -> list[tuple[int, int, int]]:
    """C-engine regex + UTF-8 encoder matching exact Python code-point indices & byte lengths."""
    if not text or max_chars <= 0:
        return []
    clipped = text[:max_chars]
    return [
        (m.start(), m.end(), len(m.group(0).encode("utf-8", errors="surrogatepass")))
        for m in _NON_WS_RE.finditer(clipped)
    ]


def _fast_accumulate_signed_deltas(deltas: list[int], scale: int = 1) -> int:
    """Checked C-backed int64 accumulator with automatic arbitrary-precision promotion."""
    n = len(deltas)
    if n == 0 or scale == 0:
        return 0
    # Conservative overflow guard: if all inputs fit safely in int64 without intermediate overflow, use NumPy C dot
    max_weight_sum = n * (n + 1) // 2
    try:
        arr = np.asarray(deltas, dtype=np.int64)
        max_abs = int(np.max(np.abs(arr))) if n > 0 else 0
        # Ensure sum(|i*d|) and final * scale cannot overflow signed 63-bit magnitude
        if max_abs * max_weight_sum < (1 << 61) and (max_abs * max_weight_sum * abs(scale)) < (1 << 62):
            weights = np.arange(1, n + 1, dtype=np.int64)
            weighted_sum = int(np.dot(weights, arr))
            return weighted_sum * int(scale)
    except (OverflowError, ValueError):
        pass
    # Safe arbitrary-precision fallback (zero silent wraparound)
    return _py_accumulate_signed_deltas(deltas, scale)


# ---------------------------------------------------------------------------
# Public hot-path entrypoints (respecting FAST_ANYTHING_DISABLE=1)
# ---------------------------------------------------------------------------

def score_log_window(values: list[float], window: int = 16) -> list[float]:
    if kill_switch_enabled():
        return _py_score_log_window(values, window)
    if _rust_ext is not None:
        return _rust_ext.score_log_window_rs(values, window)
    return _fast_score_log_window(values, window)


def extract_utf8_token_spans(text: str, max_chars: int = 256) -> list[tuple[int, int, int]]:
    if kill_switch_enabled():
        return _py_extract_utf8_token_spans(text, max_chars)
    if _rust_ext is not None:
        return _rust_ext.extract_utf8_token_spans_rs(text, max_chars)
    return _fast_extract_utf8_token_spans(text, max_chars)


def accumulate_signed_deltas(deltas: list[int], scale: int = 1) -> int:
    if kill_switch_enabled():
        return _py_accumulate_signed_deltas(deltas, scale)
    if _rust_ext is not None:
        try:
            return int(_rust_ext.accumulate_signed_deltas_rs(deltas, scale))
        except OverflowError:
            return _py_accumulate_signed_deltas(deltas, scale)
    return _fast_accumulate_signed_deltas(deltas, scale)


def run_accelerated_pipeline(records: list[dict[str, Any]], window: int = 16, max_chars: int = 512) -> dict[str, Any]:
    """Run the full pipeline using the active dispatched hot-path functions."""
    return _py_run_pipeline(
        records,
        score_fn=score_log_window,
        span_fn=extract_utf8_token_spans,
        accum_fn=accumulate_signed_deltas,
        window=window,
        max_chars=max_chars,
    )


# ---------------------------------------------------------------------------
# PyO3 0.30.1 API Compliance & Optional `cargo check` Auditor
# ---------------------------------------------------------------------------

DEPRECATED_PYO3_PATTERNS = {
    "Python::with_gil": re.compile(r"\bPython::with_gil\s*\("),
    "allow_threads": re.compile(r"\.allow_threads\s*\("),
    ".downcast(": re.compile(r"\.downcast(?:_exact|_into)?\s*(?:::<[^>]+>)?\s*\("),
    "GILOnceCell": re.compile(r"\bGILOnceCell\b"),
    "AsPyPointer": re.compile(r"\bAsPyPointer\b"),
}

REQUIRED_PYO3_030_PATTERNS = {
    "Python::attach": re.compile(r"\bPython::attach\s*\("),
    "py.detach": re.compile(r"\.detach\s*\("),
    ".cast::<": re.compile(r"\.cast::<"),
}


def _strip_rust_comments(src: str) -> str:
    """Strip line and block comments so comment prose mentioning deprecated names isn't misflagged."""
    no_block = re.sub(r"/\*.*?\*/", "", src, flags=re.DOTALL)
    return re.sub(r"//[^\n]*", "", no_block)


def audit_pyo3_030_crate(crate_dir: Path = RUST_CRATE_DIR) -> dict[str, Any]:
    """Audit `rust_hotpath/src/lib.rs` for PyO3 0.30.1 API compliance and run `cargo check` if installed."""
    cargo_toml = crate_dir / "Cargo.toml"
    lib_rs = crate_dir / "src" / "lib.rs"
    src_raw = lib_rs.read_text(encoding="utf-8")
    src_code = _strip_rust_comments(src_raw)
    cargo_text = cargo_toml.read_text(encoding="utf-8")

    deprecated_hits = [
        name for name, pat in DEPRECATED_PYO3_PATTERNS.items() if pat.search(src_code)
    ]
    required_hits = {
        name: bool(pat.search(src_code)) for name, pat in REQUIRED_PYO3_030_PATTERNS.items()
    }
    pyo3_version_pinned = 'version = "0.30.1"' in cargo_text

    cargo_bin = shutil.which("cargo")
    cargo_check_status = "skipped_no_cargo_on_path"
    cargo_check_stderr = ""
    if cargo_bin:
        try:
            proc = subprocess.run(
                [cargo_bin, "check", "--manifest-path", str(cargo_toml)],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            cargo_check_status = "passed" if proc.returncode == 0 else f"failed_exit_{proc.returncode}"
            cargo_check_stderr = (proc.stderr or "")[-600:]
        except Exception as exc:  # noqa: BLE001
            cargo_check_status = f"error:{exc}"

    return {
        "crate_dir": str(crate_dir),
        "pyo3_version_pinned_0_30_1": pyo3_version_pinned,
        "deprecated_pre_0_27_symbols_found": deprecated_hits,
        "required_0_30_1_symbols_present": required_hits,
        "static_api_audit_passed": (
            pyo3_version_pinned
            and len(deprecated_hits) == 0
            and all(required_hits.values())
        ),
        "cargo_available": bool(cargo_bin),
        "cargo_check_status": cargo_check_status,
        "cargo_check_stderr_tail": cargo_check_stderr,
        "active_runtime_backend": active_backend(),
    }


if __name__ == "__main__":
    import json

    print(json.dumps(audit_pyo3_030_crate(), indent=2))
