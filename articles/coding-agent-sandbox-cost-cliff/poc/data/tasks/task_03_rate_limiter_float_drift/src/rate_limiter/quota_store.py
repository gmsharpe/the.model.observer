"""Per-tenant bucket registry."""

from __future__ import annotations

from .bucket import TokenBucket


class TenantQuotaStore:
    def __init__(self, capacity: int = 10, refill_per_second: int = 10) -> None:
        self.capacity = capacity
        self.refill_per_second = refill_per_second
        self._buckets: dict[str, TokenBucket] = {}

    def get_or_create(self, tenant_id: str, now_ns: int) -> TokenBucket:
        if not tenant_id:
            raise ValueError("tenant_id must be non-empty")
        bucket = self._buckets.get(tenant_id)
        if bucket is None:
            bucket = TokenBucket(
                capacity=self.capacity,
                refill_per_second=self.refill_per_second,
                initial_ns=now_ns,
            )
            self._buckets[tenant_id] = bucket
        return bucket
