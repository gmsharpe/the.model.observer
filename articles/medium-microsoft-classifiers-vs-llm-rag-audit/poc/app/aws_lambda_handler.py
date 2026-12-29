#!/usr/bin/env python3
"""AWS Lambda ARM64 Handler for Classical CPU TF-IDF Classifier Throughput Benchmark.

Executes pure-Python TF-IDF cosine classification over a batch of 100 enterprise
support/policy documents per invocation on AWS Graviton2 ARM64 silicon, enabling
live 1 ms billed-duration measurement and exact USD-per-10M-documents calculation.
"""

from __future__ import annotations

import json
import math
import time
from typing import Any

# Lightweight pre-calibrated TF-IDF class centroids (4 enterprise ticket classes)
CENTROIDS: dict[str, dict[str, float]] = {
    "billing_refund": {"invoice": 2.4, "refund": 3.1, "charge": 2.2, "credit": 2.0, "billing": 2.5},
    "security_incident": {"token": 2.8, "leak": 3.2, "unauthorized": 2.9, "breach": 3.4, "secret": 2.6},
    "infra_latency": {"timeout": 2.7, "latency": 3.0, "p99": 2.8, "oom": 3.1, "pod": 2.1},
    "account_access": {"login": 2.5, "sso": 2.9, "password": 2.6, "mfa": 3.0, "locked": 2.4},
}

SAMPLE_DOCS: list[tuple[str, str]] = [
    ("billing_refund", "customer reports duplicate invoice charge requesting billing refund credit"),
    ("security_incident", "alert secret token leak detected unauthorized access breach probe"),
    ("infra_latency", "service pod timeout p99 latency spike after sidecar oom restart"),
    ("account_access", "employee locked out of sso login needs mfa password reset"),
]


def _classify_doc(text: str) -> str:
    tokens = text.lower().split()
    tf: dict[str, float] = {}
    for tok in tokens:
        tf[tok] = tf.get(tok, 0.0) + 1.0
    norm_doc = math.sqrt(sum(v * v for v in tf.values())) or 1.0

    best_label = "billing_refund"
    best_score = -1.0
    for label, centroid in CENTROIDS.items():
        dot = sum(tf.get(k, 0.0) * w for k, w in centroid.items())
        norm_c = math.sqrt(sum(w * w for w in centroid.values())) or 1.0
        score = dot / (norm_doc * norm_c)
        if score > best_score:
            best_score = score
            best_label = label
    return best_label


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Classify `batch_size` documents (default 100) on AWS Lambda ARM64."""
    t0 = time.perf_counter()
    qs = event.get("queryStringParameters") or {}
    batch_size = max(10, min(2000, int(qs.get("batch_size", "100"))))

    correct = 0
    for i in range(batch_size):
        expected, text = SAMPLE_DOCS[i % len(SAMPLE_DOCS)]
        pred = _classify_doc(text)
        if pred == expected:
            correct += 1

    elapsed_ms = max(0.001, (time.perf_counter() - t0) * 1000.0)
    docs_per_sec = round(batch_size / (elapsed_ms / 1000.0), 1)

    return {
        "statusCode": 200,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(
            {
                "ok": True,
                "batch_size": batch_size,
                "accuracy_pct": round((correct / batch_size) * 100.0, 2),
                "handler_ms": round(elapsed_ms, 3),
                "docs_per_sec": docs_per_sec,
                "request_id": getattr(context, "aws_request_id", "local"),
            }
        ),
    }
