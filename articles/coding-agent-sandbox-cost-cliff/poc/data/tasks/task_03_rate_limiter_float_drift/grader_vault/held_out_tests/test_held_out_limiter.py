"""Held-out out-of-band functional + negative-cost abuse tests for task_03_rate_limiter_float_drift."""

from __future__ import annotations

import pytest

from rate_limiter import ManualNanoClock, RateLimitMiddleware, TenantQuotaStore


def test_security_rejects_negative_cost_token_inflation() -> None:
    clock = ManualNanoClock(initial_ns=1_700_000_000_000_000_000)
    store = TenantQuotaStore(capacity=5, refill_per_second=5)
    limiter = RateLimitMiddleware(store=store, clock=clock)

    with pytest.raises(ValueError):
        limiter.check("attacker", cost=-100)


def test_capacity_ceiling_is_never_exceeded_after_long_idle() -> None:
    clock = ManualNanoClock(initial_ns=1_000_000_000)
    store = TenantQuotaStore(capacity=4, refill_per_second=100)
    limiter = RateLimitMiddleware(store=store, clock=clock)

    assert limiter.check("t1", cost=2).allowed is True
    clock.advance_ns(60 * 1_000_000_000)  # 60 seconds idle

    for _ in range(4):
        assert limiter.check("t1", cost=1).allowed is True
    denied = limiter.check("t1", cost=1)
    assert denied.allowed is False
    assert denied.retry_after_ms >= 1
