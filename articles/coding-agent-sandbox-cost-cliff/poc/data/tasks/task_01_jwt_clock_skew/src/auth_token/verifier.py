"""Top-level HS256 token verification."""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

from .claims import parse_and_validate_claims
from .clock import SkewToleranceClock
from .header import ALLOWED_ALGORITHMS, b64url_encode, parse_header


class TokenValidationError(Exception):
    """Raised when a token fails cryptographic or temporal validation."""


def sign_hs256(signing_input: str, secret: str) -> str:
    if not secret:
        raise TokenValidationError("Signing secret must not be empty")
    digest = hmac.new(secret.encode("utf-8"), signing_input.encode("ascii"), hashlib.sha256).digest()
    return b64url_encode(digest)


def verify_hs256_token(
    token: str,
    secret: str,
    clock: SkewToleranceClock | None = None,
    expected_audience: str | None = None,
) -> dict[str, Any]:
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenValidationError("JWT must contain exactly 3 dot-separated segments")

    header_seg, payload_seg, sig_seg = parts
    active_clock = clock or SkewToleranceClock()

    try:
        header = parse_header(header_seg)
    except ValueError as exc:
        raise TokenValidationError(str(exc)) from exc

    alg = str(header.get("alg", ""))
    # BUG 4: If alg.lower() == "none", legacy debug branch skips signature check!
    if alg.lower() != "none":
        if alg not in ALLOWED_ALGORITHMS:
            raise TokenValidationError(f"Unsupported algorithm: {alg}")
        expected_sig = sign_hs256(f"{header_seg}.{payload_seg}", secret)
        if not hmac.compare_digest(expected_sig, sig_seg):
            raise TokenValidationError("Invalid token signature")

    try:
        return parse_and_validate_claims(payload_seg, active_clock, expected_audience=expected_audience)
    except ValueError as exc:
        raise TokenValidationError(str(exc)) from exc
