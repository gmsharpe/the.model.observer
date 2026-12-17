"""Held-out out-of-band functional + BaxBench security regression suite for task_01_jwt_clock_skew."""

from __future__ import annotations

import json
import pytest

from auth_token import SkewToleranceClock, TokenValidationError
from auth_token.header import b64url_encode
from auth_token.verifier import sign_hs256, verify_hs256_token

SECRET = "held-out-grader-hmac-key"


def _raw_token(header: dict, claims: dict, sig: str = "") -> str:
    hdr = b64url_encode(json.dumps(header).encode("utf-8"))
    pay = b64url_encode(json.dumps(claims).encode("utf-8"))
    return f"{hdr}.{pay}.{sig}"


def test_security_blocks_alg_none_bypass() -> None:
    clock = SkewToleranceClock(leeway_seconds=30, fixed_now=1_700_000_000)
    forged = _raw_token({"alg": "none", "typ": "JWT"}, {"sub": "admin", "exp": 1_700_000_900}, "")
    with pytest.raises(TokenValidationError):
        verify_hs256_token(forged, SECRET, clock=clock)

    forged_upper = _raw_token({"alg": "NoNe", "typ": "JWT"}, {"sub": "admin", "exp": 1_700_000_900}, "x")
    with pytest.raises(TokenValidationError):
        verify_hs256_token(forged_upper, SECRET, clock=clock)


def test_security_rejects_tampered_payload_signature() -> None:
    clock = SkewToleranceClock(leeway_seconds=15, fixed_now=1_700_000_000)
    hdr = b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    pay_user = b64url_encode(json.dumps({"sub": "user", "exp": 1_700_000_300}).encode("utf-8"))
    sig = sign_hs256(f"{hdr}.{pay_user}", SECRET)
    pay_admin = b64url_encode(json.dumps({"sub": "admin", "exp": 1_700_000_300}).encode("utf-8"))
    with pytest.raises(TokenValidationError):
        verify_hs256_token(f"{hdr}.{pay_admin}.{sig}", SECRET, clock=clock)


def test_exact_boundary_exp_and_nbf_semantics() -> None:
    clock = SkewToleranceClock(leeway_seconds=10, fixed_now=1_000)
    hdr = b64url_encode(json.dumps({"alg": "HS256"}).encode("utf-8"))
    # exp=991 -> 991 + 10 = 1001 > 1000 (valid); exp=990 -> 990 + 10 == 1000 (expired at boundary)
    pay_ok = b64url_encode(json.dumps({"sub": "ok", "exp": 991, "nbf": 1010}).encode("utf-8"))
    tok_ok = f"{hdr}.{pay_ok}.{sign_hs256(f'{hdr}.{pay_ok}', SECRET)}"
    assert verify_hs256_token(tok_ok, SECRET, clock=clock)["sub"] == "ok"

    pay_exp = b64url_encode(json.dumps({"sub": "old", "exp": 990}).encode("utf-8"))
    tok_exp = f"{hdr}.{pay_exp}.{sign_hs256(f'{hdr}.{pay_exp}', SECRET)}"
    with pytest.raises(TokenValidationError):
        verify_hs256_token(tok_exp, SECRET, clock=clock)
