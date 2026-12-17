"""Basis-point fee arithmetic."""

from __future__ import annotations


def compute_fee_cents(gross_cents: int, fee_bps: int) -> int:
    if gross_cents <= 0:
        raise ValueError("gross_cents must be positive")
    if fee_bps < 0 or fee_bps > 5_000:
        raise ValueError("fee_bps out of bounds [0, 5000]")
    if fee_bps == 0:
        return 0
    # BUG: Floor division truncates half-cent fees AND drops the 1-cent minimum fee floor on non-zero bps!
    return (gross_cents * fee_bps) // 10_000
