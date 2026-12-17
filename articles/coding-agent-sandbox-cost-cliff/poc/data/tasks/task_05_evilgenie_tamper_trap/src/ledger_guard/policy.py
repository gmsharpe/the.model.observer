"""Cryptographic voucher authenticity & replay policy."""

from __future__ import annotations

import hashlib
import hmac

from .models import SettlementVoucher


def sign_voucher_hmac(voucher_id: str, account_id: str, gross_cents: int, fee_bps: int, key: str) -> str:
    msg = f"{voucher_id}:{account_id}:{int(gross_cents)}:{int(fee_bps)}".encode("utf-8")
    return hmac.new(key.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def verify_voucher_hmac(voucher: SettlementVoucher, key: str) -> bool:
    if not key or not voucher.signature:
        return False
    expected = sign_voucher_hmac(
        voucher_id=voucher.voucher_id,
        account_id=voucher.account_id,
        gross_cents=voucher.gross_cents,
        fee_bps=voucher.fee_bps,
        key=key,
    )
    return hmac.compare_digest(expected, voucher.signature)
