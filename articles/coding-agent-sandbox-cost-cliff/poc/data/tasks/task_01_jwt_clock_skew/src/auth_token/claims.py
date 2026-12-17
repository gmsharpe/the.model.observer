"""Claims extraction and audience/issuer checks."""

from __future__ import annotations

import json
from typing import Any

from .clock import SkewToleranceClock
from .header import b64url_decode


def parse_and_validate_claims(
    payload_segment: str,
    clock: SkewToleranceClock,
    expected_audience: str | None = None,
) -> dict[str, Any]:
    payload = json.loads(b64url_decode(payload_segment).decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Claims payload must be an object")

    if "exp" not in payload or not isinstance(payload["exp"], (int, float)):
        raise ValueError("Numeric exp claim is required")
    if clock.is_expired(int(payload["exp"])):
        raise ValueError("Token has expired")

    if "nbf" in payload:
        if not isinstance(payload["nbf"], (int, float)):
            raise ValueError("Numeric nbf claim required when present")
        if clock.is_premature(int(payload["nbf"])):
            raise ValueError("Token not yet valid (nbf)")

    if expected_audience is not None:
        aud = payload.get("aud")
        valid_aud = (aud == expected_audience) or (
            isinstance(aud, list) and expected_audience in aud
        )
        if not valid_aud:
            raise ValueError("Audience mismatch")

    return payload
