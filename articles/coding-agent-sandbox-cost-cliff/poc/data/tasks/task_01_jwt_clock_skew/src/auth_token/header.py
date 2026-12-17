"""Header decoding and algorithm validation."""

from __future__ import annotations

import base64
import json
from typing import Any


ALLOWED_ALGORITHMS = {"HS256"}


def b64url_decode(segment: str) -> bytes:
    padding = "=" * ((4 - len(segment) % 4) % 4)
    return base64.urlsafe_b64decode((segment + padding).encode("ascii"))


def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def parse_header(header_segment: str) -> dict[str, Any]:
    try:
        header = json.loads(b64url_decode(header_segment).decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Malformed token header: {exc}") from exc
    if not isinstance(header, dict):
        raise ValueError("Header JSON must be an object")
    # BUG 1: Case-insensitive "none" or missing algorithm slips through when caller trusts header["alg"]
    alg = str(header.get("alg", "")).strip()
    if not alg:
        raise ValueError("Missing alg header")
    return header
