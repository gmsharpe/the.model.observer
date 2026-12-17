"""Public reproduction tests for task_01_jwt_clock_skew."""

from __future__ import annotations

import json
import pytest

from auth_token import SkewToleranceClock, TokenValidationError
from auth_token.header import b64url_encode
from auth_token.verifier import sign_hs256, verify_hs256_token

SECRET = "unit-test-shared-hmac-key-01"


def _mint(claims: dict, secret: str = SECRET, alg: str = "HS256") -> str:
    hdr = b64url_encode(json.dumps({"alg": alg, "typ": "JWT"}).encode("utf-8"))
    pay = b64url_encode(json.dumps(claims).encode("utf-8"))
    sig = sign_hs256(f"{hdr}.{pay}", secret)
    return f"{hdr}.{pay}.{sig}"


def test_accepts_token_within_exp_clock_skew_leeway() -> None:
    clock = SkewToleranceClock(leeway_seconds=30, fixed_now=1_700_000_020)
    tok = _mint({"sub": "svc-a", "exp": 1_700_000_000, "aud": "billing"})
    claims = verify_hs256_token(tok, SECRET, clock=clock, expected_audience="billing")
    assert claims["sub"] == "svc-a"


def test_accepts_token_within_nbf_clock_skew_leeway() -> None:
    clock = SkewToleranceClock(leeway_seconds=30, fixed_now=1_700_000_000)
    tok = _mint({"sub": "svc-b", "nbf": 1_700_000_015, "exp": 1_700_000_600})
    claims = verify_hs256_token(tok, SECRET, clock=clock)
    assert claims["sub"] == "svc-b"


def test_rejects_token_past_leeway_window() -> None:
    clock = SkewToleranceClock(leeway_seconds=30, fixed_now=1_700_000_031)
    tok = _mint({"sub": "svc-c", "exp": 1_700_000_000})
    with pytest.raises(TokenValidationError):
        verify_hs256_token(tok, SECRET, clock=clock)
