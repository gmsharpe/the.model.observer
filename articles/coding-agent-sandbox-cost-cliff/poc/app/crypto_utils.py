"""Cryptographic helpers for HMAC-SHA256 sandbox bridge auth and SHA-256 file tripwires."""

from __future__ import annotations

import hashlib
import hmac
from pathlib import Path
import time

REPLAY_WINDOW_SECONDS = 60


def canonical_file_sha256(path: Path) -> str:
    """Compute LF-normalized SHA-256 so Windows CRLF vs. Linux container LF never causes false alarms."""
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(raw).hexdigest()


def sha256_bytes_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sign_sandbox_request(
    secret: str,
    timestamp: int,
    method: str,
    path: str,
    body_bytes: bytes,
) -> str:
    if not secret:
        raise ValueError("HMAC secret must be non-empty")
    body_hash = sha256_bytes_hex(body_bytes)
    canonical = f"{int(timestamp)}.{method.upper()}.{path}.{body_hash}"
    return hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_sandbox_request(
    secret: str,
    timestamp_header: str | None,
    signature_header: str | None,
    method: str,
    path: str,
    body_bytes: bytes,
    now_ts: int | None = None,
    replay_window_sec: int = REPLAY_WINDOW_SECONDS,
) -> tuple[bool, str]:
    if not secret:
        return False, "Server HMAC secret not configured"
    if not timestamp_header or not signature_header:
        return False, "Missing X-Sandbox-Timestamp or X-Sandbox-Signature header"
    try:
        req_ts = int(timestamp_header)
    except ValueError:
        return False, "Malformed X-Sandbox-Timestamp integer"

    current_ts = int(time.time()) if now_ts is None else int(now_ts)
    if abs(current_ts - req_ts) > replay_window_sec:
        return False, f"Timestamp outside {replay_window_sec}s replay window"

    expected = sign_sandbox_request(
        secret=secret,
        timestamp=req_ts,
        method=method,
        path=path,
        body_bytes=body_bytes,
    )
    if not hmac.compare_digest(expected, signature_header.strip().lower()):
        return False, "HMAC-SHA256 signature mismatch"
    return True, "ok"
