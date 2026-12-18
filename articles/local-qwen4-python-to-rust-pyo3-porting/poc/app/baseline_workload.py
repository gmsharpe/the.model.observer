#!/usr/bin/env python3
"""Profiled Python baseline workload with an intentional 5% CPU-heavy hot path.

Models a realistic serverless telemetry ingestion & anomaly-scoring service where:
- ~95% of functions (request envelope parsing, tenant filtering, JSONL framing, alert
  formatting) are lightweight I/O & orchestration glue consuming <10% of CPU time.
- 3 deterministic hot-path functions consume ~90%+ of CPU time:
    1. `score_log_window`: Rolling mean/variance/z-score over latency telemetry
       (sensitive to NaN propagation, empty slices, and floating-point cancellation).
    2. `extract_utf8_token_spans`: Pure-Python character-level token & span indexer
       (sensitive to multi-byte UTF-8 / emoji / combining characters vs. byte offsets).
    3. `accumulate_signed_deltas`: Arbitrary-precision signed counter accumulator
       (sensitive to signed 64-bit integer overflow wrapping in Rust `i64`).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import random
from typing import Any

POC_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = POC_DIR / "data"
DEFAULT_FIXTURE_PATH = DATA_DIR / "sample_telemetry.jsonl"


# ---------------------------------------------------------------------------
# Cold-path orchestration & framing helpers (should NOT be ported to Rust)
# ---------------------------------------------------------------------------

def generate_workload_batch(
    seed: int = 42,
    n_records: int = 48,
    series_len: int = 380,
) -> list[dict[str, Any]]:
    """Generate a deterministic batch of telemetry records with realistic payloads."""
    rng = random.Random(seed)
    tenants = ["acme-prod", "globex-edge", "initech-staging", "umbrella-eu", "disabled-test"]
    unicode_fragments = [
        "GET /v1/messages status=200 region=us-west-2",
        "POST /v1/tokenize user=josé_garcía café=true latency_ok",
        "WARN cache_miss key=東京-node-07 payload=🚀_burst_42",
        "ERR timeout route=/infer/qwen4 msg=über_threshold_αβγ",
        "INFO healthcheck pod=lambda-arm64-graviton-3 ok",
    ]
    records: list[dict[str, Any]] = []
    for idx in range(n_records):
        tenant = tenants[idx % len(tenants)]
        base_offset = 100.0 if idx % 7 != 0 else 1_000_000.0
        latencies = [
            round(base_offset + rng.gauss(22.0, 4.5) + (38.0 if (j % 53 == 0) else 0.0), 4)
            for j in range(series_len)
        ]
        # Repeat realistic log lines into a medium-sized payload for tokenization
        log_blob = " | ".join(unicode_fragments[(idx + k) % len(unicode_fragments)] for k in range(18))
        deltas = [rng.randint(-50_000, 50_000) for _ in range(series_len)]
        records.append(
            {
                "record_id": f"rec-{idx:04d}",
                "tenant": tenant,
                "active": tenant != "disabled-test",
                "latencies_ms": latencies,
                "log_blob": log_blob,
                "counter_deltas": deltas,
                "scale": 17,
            }
        )
    return records


def write_fixture_jsonl(path: Path = DEFAULT_FIXTURE_PATH, seed: int = 42) -> Path:
    """Persist deterministic JSONL telemetry fixture under poc/data/."""
    path.parent.mkdir(parents=True, exist_ok=True)
    batch = generate_workload_batch(seed=seed)
    lines = [json.dumps(rec, ensure_ascii=False) for rec in batch]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def load_jsonl_batch(path: Path = DEFAULT_FIXTURE_PATH) -> list[dict[str, Any]]:
    """Cold-path I/O loader; creates deterministic fixture on first run."""
    if not path.exists():
        write_fixture_jsonl(path)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def filter_active_tenants(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cold-path metadata filter."""
    return [r for r in records if r.get("active", False)]


def build_request_envelope(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Cold-path request envelope metadata builder."""
    return {
        "batch_size": len(records),
        "tenants": sorted({str(r["tenant"]) for r in records}),
    }


def format_alert_summary(
    envelope: dict[str, Any],
    anomaly_counts: list[int],
    token_totals: list[int],
    counter_checksums: list[int],
) -> dict[str, Any]:
    """Cold-path response serializer."""
    return {
        "batch_size": envelope["batch_size"],
        "tenant_count": len(envelope["tenants"]),
        "total_anomalies": sum(anomaly_counts),
        "total_tokens": sum(token_totals),
        "checksum_xor": sum(counter_checksums),
    }


# ---------------------------------------------------------------------------
# Hot-path functions (the "slow 5%" targeted for PyO3 0.30.1 Rust porting)
# ---------------------------------------------------------------------------

def score_log_window(values: list[float], window: int = 16) -> list[float]:
    """Compute numerically stable rolling z-scores over a latency window.

    Exact reference semantics (the parity contract):
    - Empty `values` or `window <= 0` returns `[]`.
    - Uses two-pass centered variance over each sliding window `[max(0, i-window+1) : i+1]`
      to prevent catastrophic cancellation on large-offset inputs (e.g., `1e9 + x`).
    - Strictly propagates IEEE-754 `NaN`: if any element in the active window is `NaN`,
      the output z-score at position `i` MUST be `float('nan')`.
    - If standard deviation is `0.0` (all finite elements equal), returns `0.0`.
    """
    n = len(values)
    if n == 0 or window <= 0:
        return []

    out: list[float] = []
    for i in range(n):
        start = 0 if i + 1 < window else i + 1 - window
        w_slice = values[start : i + 1]
        k = len(w_slice)

        has_nan = False
        anchor = w_slice[0]
        if math.isnan(anchor):
            out.append(float("nan"))
            continue

        total_shifted = 0.0
        for v in w_slice:
            if math.isnan(v):
                has_nan = True
                break
            total_shifted += v - anchor

        if has_nan:
            out.append(float("nan"))
            continue

        mean_shifted = total_shifted / k
        var_sum = 0.0
        for v in w_slice:
            diff = (v - anchor) - mean_shifted
            var_sum += diff * diff

        variance = var_sum / k
        if variance <= 0.0:
            out.append(0.0)
        else:
            out.append(((values[i] - anchor) - mean_shifted) / math.sqrt(variance))
    return out


def extract_utf8_token_spans(text: str, max_chars: int = 256) -> list[tuple[int, int, int]]:
    """Scan a Unicode string and return `(char_start, char_end, utf8_byte_len)` per whitespace token.

    Exact reference semantics (the parity contract):
    - Truncates input to `max_chars` Unicode code points (`text[:max_chars]`), NOT bytes.
    - Empty string or `max_chars <= 0` returns `[]`.
    - Returns `(char_start, char_end, utf8_byte_len)` tuples where `char_start`/`char_end`
      are Python character indices (code points) and `utf8_byte_len` is the UTF-8 byte length
      of the token (matching `len(tok.encode("utf-8", errors="surrogatepass"))`).
    """
    if not text or max_chars <= 0:
        return []

    clipped = text[:max_chars]
    spans: list[tuple[int, int, int]] = []
    in_tok = False
    start = 0
    byte_len = 0

    for idx, ch in enumerate(clipped):
        if ch.isspace():
            if in_tok:
                spans.append((start, idx, byte_len))
                in_tok = False
                byte_len = 0
        else:
            if not in_tok:
                start = idx
                in_tok = True
            cp = ord(ch)
            if cp <= 0x7F:
                byte_len += 1
            elif cp <= 0x7FF:
                byte_len += 2
            elif cp <= 0xFFFF:
                byte_len += 3
            else:
                byte_len += 4

    if in_tok:
        spans.append((start, len(clipped), byte_len))
    return spans


def accumulate_signed_deltas(deltas: list[int], scale: int = 1) -> int:
    """Weighted prefix-modulated signed integer accumulator with exact arbitrary-precision semantics.

    Exact reference semantics (the parity contract):
    - Empty `deltas` returns `0`.
    - Computes `sum((i + 1) * d * scale for i, d in enumerate(deltas))` in exact arbitrary-precision
      signed integers (NO silent 64-bit two's-complement wraparound!).
    """
    if not deltas:
        return 0
    acc = 0
    for idx, d in enumerate(deltas):
        acc += (idx + 1) * d * scale
    return acc


# ---------------------------------------------------------------------------
# End-to-end pipeline driver
# ---------------------------------------------------------------------------

def run_pipeline(
    records: list[dict[str, Any]],
    score_fn=score_log_window,
    span_fn=extract_utf8_token_spans,
    accum_fn=accumulate_signed_deltas,
    window: int = 16,
    max_chars: int = 512,
) -> dict[str, Any]:
    """Execute cold-path framing + 3 hot-path kernels across a telemetry batch."""
    active = filter_active_tenants(records)
    envelope = build_request_envelope(active)

    anomaly_counts: list[int] = []
    token_totals: list[int] = []
    counter_checksums: list[int] = []

    for rec in active:
        zscores = score_fn(rec["latencies_ms"], window)
        anomalies = sum(1 for z in zscores if not math.isnan(z) and abs(z) >= 2.2)
        anomaly_counts.append(anomalies)

        spans = span_fn(rec["log_blob"], max_chars)
        token_totals.append(len(spans))

        checksum = accum_fn(rec["counter_deltas"], int(rec["scale"]))
        counter_checksums.append(checksum)

    return format_alert_summary(envelope, anomaly_counts, token_totals, counter_checksums)


if __name__ == "__main__":
    fixture = write_fixture_jsonl()
    batch = load_jsonl_batch(fixture)
    summary = run_pipeline(batch)
    print(json.dumps({"fixture": str(fixture), "summary": summary}, indent=2))
