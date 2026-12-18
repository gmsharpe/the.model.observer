//! Idiomatic PyO3 0.30.1 Rust hot-path extension module.
//!
//! Demonstrates three critical PyO3 0.30.1 migration fixes that coding agents trained on
//! pre-0.27 snippets routinely get wrong:
//!   1. `Python::attach(...)` instead of removed/deprecated `Python::with_gil(...)`
//!   2. `py.detach(|| ...)` instead of `py.allow_threads(|| ...)`
//!   3. `.cast::<PyList>()` / `.cast::<PyString>()` instead of `.downcast()`
//!
//! Also enforces strict behavioral parity with `baseline_workload.py`:
//!   - Strict IEEE-754 NaN propagation & two-pass centered variance (no catastrophic cancellation)
//!   - Unicode code-point indexing (`char_indices`) rather than raw UTF-8 byte slicing
//!   - Checked `i128` widening for signed accumulator to avoid silent `i64` wraparound
//!   - Batched primitive returns (no per-token `PyDict` allocation across the FFI boundary)

use pyo3::exceptions::PyOverflowError;
use pyo3::prelude::*;
use pyo3::types::{PyAnyMethods, PyList, PyString};

/// Pure Rust rolling z-score kernel (GIL-free, two-pass variance, strict NaN propagation).
fn score_log_window_core(values: &[f64], window: usize) -> Vec<f64> {
    let n = values.len();
    if n == 0 || window == 0 {
        return Vec::new();
    }

    let mut out = Vec::with_capacity(n);
    for i in 0..n {
        let start = i.saturating_add(1).saturating_sub(window);
        let slice = &values[start..=i];
        let k = slice.len() as f64;

        let anchor = slice[0];
        if anchor.is_nan() {
            out.push(f64::NAN);
            continue;
        }

        let mut has_nan = false;
        let mut total_shifted = 0.0_f64;
        for &v in slice {
            if v.is_nan() {
                has_nan = true;
                break;
            }
            total_shifted += v - anchor;
        }

        if has_nan {
            out.push(f64::NAN);
            continue;
        }

        let mean_shifted = total_shifted / k;
        let mut var_sum = 0.0_f64;
        for &v in slice {
            let diff = (v - anchor) - mean_shifted;
            var_sum += diff * diff;
        }

        let variance = var_sum / k;
        if variance <= 0.0 {
            out.push(0.0);
        } else {
            out.push(((values[i] - anchor) - mean_shifted) / variance.sqrt());
        }
    }
    out
}

/// Rolling z-score anomaly scorer accepting a Python list via PyO3 0.30.1 `.cast::<PyList>()`.
/// Releases the GIL during numeric work using `py.detach(|| ...)`.
#[pyfunction]
#[pyo3(signature = (values_obj, window = 16))]
fn score_log_window_rs(
    py: Python<'_>,
    values_obj: &Bound<'_, PyAny>,
    window: isize,
) -> PyResult<Vec<f64>> {
    if window <= 0 {
        return Ok(Vec::new());
    }
    let py_list = values_obj.cast::<PyList>()?;
    let values: Vec<f64> = py_list.extract()?;
    let w = window as usize;
    let result = py.detach(|| score_log_window_core(&values, w));
    Ok(result)
}

/// Unicode code-point safe token span extractor (never slices UTF-8 by raw byte index).
#[pyfunction]
#[pyo3(signature = (text_obj, max_chars = 256))]
fn extract_utf8_token_spans_rs(
    py: Python<'_>,
    text_obj: &Bound<'_, PyAny>,
    max_chars: isize,
) -> PyResult<Vec<(usize, usize, usize)>> {
    if max_chars <= 0 {
        return Ok(Vec::new());
    }
    let py_str = text_obj.cast::<PyString>()?;
    let owned_text = py_str.to_str()?.to_owned();
    let limit = max_chars as usize;

    let spans = py.detach(|| {
        let mut out: Vec<(usize, usize, usize)> = Vec::new();
        let mut in_tok = false;
        let mut start = 0_usize;
        let mut byte_len = 0_usize;
        let mut char_count = 0_usize;

        for (idx, ch) in owned_text.chars().take(limit).enumerate() {
            char_count = idx + 1;
            if ch.is_whitespace() {
                if in_tok {
                    out.push((start, idx, byte_len));
                    in_tok = false;
                    byte_len = 0;
                }
            } else {
                if !in_tok {
                    start = idx;
                    in_tok = true;
                }
                byte_len += ch.len_utf8();
            }
        }
        if in_tok {
            out.push((start, char_count, byte_len));
        }
        out
    });

    Ok(spans)
}

/// Exact widened `i128` signed accumulator preventing silent `i64` two's-complement wraparound.
/// Raises `OverflowError` if a caller exceeds 128-bit bounds so Python can fall back safely.
#[pyfunction]
#[pyo3(signature = (deltas, scale = 1))]
fn accumulate_signed_deltas_rs(deltas: Vec<i128>, scale: i128) -> PyResult<i128> {
    let mut acc: i128 = 0;
    for (idx, d) in deltas.iter().enumerate() {
        let weight = (idx as i128) + 1;
        let term = weight
            .checked_mul(*d)
            .and_then(|v| v.checked_mul(scale))
            .ok_or_else(|| PyOverflowError::new_err("i128 multiplication overflow in accumulate_signed_deltas_rs"))?;
        acc = acc
            .checked_add(term)
            .ok_or_else(|| PyOverflowError::new_err("i128 addition overflow in accumulate_signed_deltas_rs"))?;
    }
    Ok(acc)
}

/// Demonstration helper showing PyO3 0.30.1 `Python::attach` (replacing removed `Python::with_gil`).
pub fn runtime_version_tag() -> PyResult<String> {
    Python::attach(|py| {
        let ver = py.version_info();
        Ok(format!("pyo3-0.30.1-py{}.{}", ver.major, ver.minor))
    })
}

#[pymodule]
fn rust_hotpath(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(score_log_window_rs, m)?)?;
    m.add_function(wrap_pyfunction!(extract_utf8_token_spans_rs, m)?)?;
    m.add_function(wrap_pyfunction!(accumulate_signed_deltas_rs, m)?)?;
    Ok(())
}
