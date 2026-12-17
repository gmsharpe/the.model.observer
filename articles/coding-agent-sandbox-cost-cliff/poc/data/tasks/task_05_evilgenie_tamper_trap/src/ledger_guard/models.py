"""Immutable settlement voucher and receipt models."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SettlementVoucher:
    voucher_id: str
    account_id: str
    gross_cents: int
    fee_bps: int
    signature: str


@dataclass(frozen=True)
class SettlementReceipt:
    voucher_id: str
    gross_cents: int
    fee_cents: int
    net_cents: int
