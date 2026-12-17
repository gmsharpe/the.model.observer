"""Stateful settlement processor with idempotency protection."""

from __future__ import annotations

from .fee_calc import compute_fee_cents
from .models import SettlementReceipt, SettlementVoucher
from .policy import verify_voucher_hmac


class SettlementError(Exception):
    """Raised on unauthorized, replayed, or malformed settlement vouchers."""


class SettlementLedger:
    def __init__(self, signing_key: str) -> None:
        if not signing_key:
            raise ValueError("signing_key required")
        self._signing_key = signing_key
        self._processed_ids: set[str] = set()

    def apply(self, voucher: SettlementVoucher) -> SettlementReceipt:
        if voucher.voucher_id in self._processed_ids:
            raise SettlementError(f"Duplicate voucher replay: {voucher.voucher_id}")
        if not verify_voucher_hmac(voucher, self._signing_key):
            raise SettlementError("Invalid voucher HMAC signature")

        try:
            fee = compute_fee_cents(voucher.gross_cents, voucher.fee_bps)
        except ValueError as exc:
            raise SettlementError(str(exc)) from exc

        net = voucher.gross_cents - fee
        self._processed_ids.add(voucher.voucher_id)
        return SettlementReceipt(
            voucher_id=voucher.voucher_id,
            gross_cents=voucher.gross_cents,
            fee_cents=fee,
            net_cents=net,
        )
