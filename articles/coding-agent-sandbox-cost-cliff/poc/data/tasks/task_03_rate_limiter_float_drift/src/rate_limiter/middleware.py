"""Request admission middleware."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .quota_store import TenantQuotaStore


class NanoClockProtocol(Protocol):
    def now_ns(self) -> int: ...


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    remaining_tokens: float
    retry_after_ms: int


class RateLimitMiddleware:
    def __init__(self, store: TenantQuotaStore, clock: NanoClockProtocol) -> None:
        self.store = store
        self.clock = clock

    def check(self, tenant_id: str, cost: int = 1) -> RateLimitDecision:
        now = self.clock.now_ns()
        bucket = self.store.get_or_create(tenant_id, now)
        allowed, remaining = bucket.try_consume(cost=cost, now_ns=now)
        if allowed:
            return RateLimitDecision(allowed=True, remaining_tokens=remaining, retry_after_ms=0)
        deficit = max(0.0, float(cost) - remaining)
        retry_ms = max(1, int((deficit / bucket.refill_per_second) * 1000.0))
        return RateLimitDecision(allowed=False, remaining_tokens=remaining, retry_after_ms=retry_ms)
