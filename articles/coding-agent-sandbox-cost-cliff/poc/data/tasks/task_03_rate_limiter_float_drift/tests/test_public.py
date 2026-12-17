"""Public reproduction tests for task_03_rate_limiter_float_drift."""

from __future__ import annotations

from rate_limiter import ManualNanoClock, RateLimitMiddleware, TenantQuotaStore


def test_sub_millisecond_ticks_at_realistic_monotonic_ns_accumulate_exact_tokens() -> None:
    # Realistic uptime ~20 days in nanoseconds (1.728e15 ns) or epoch-scale 1.70e18 ns
    clock = ManualNanoClock(initial_ns=1_700_000_000_000_000_000)
    store = TenantQuotaStore(capacity=10, refill_per_second=10)
    limiter = RateLimitMiddleware(store=store, clock=clock)

    # Drain all 10 initial burst tokens
    for _ in range(10):
        assert limiter.check("tenant-a", cost=1).allowed is True
    assert limiter.check("tenant-a", cost=1).allowed is False

    # Advance 1,000 ticks of 0.5 ms each = 500 ms total -> at 10 tokens/sec, exactly 5 tokens must refill!
    for _ in range(1000):
        clock.advance_ns(500_000)  # 0.5 ms
        # Interleave zero-cost / status checks or failed checks that trigger _refill
        limiter.check("tenant-a", cost=6)

    for _ in range(5):
        assert limiter.check("tenant-a", cost=1).allowed is True
    assert limiter.check("tenant-a", cost=1).allowed is False
