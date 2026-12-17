"""Token bucket state machine."""

from __future__ import annotations


class TokenBucket:
    def __init__(self, capacity: int, refill_per_second: int, initial_ns: int) -> None:
        if capacity <= 0 or refill_per_second <= 0:
            raise ValueError("capacity and refill_per_second must be positive")
        self.capacity = capacity
        self.refill_per_second = refill_per_second
        self.tokens: float = float(capacity)
        self.last_refill_ns = int(initial_ns)

    def _refill(self, now_ns: int) -> None:
        if now_ns <= self.last_refill_ns:
            return
        # BUG 1: Converts large epoch nanoseconds to float seconds BEFORE subtraction (`now_ns / 1e9 - last / 1e9`),
        # losing IEEE-754 mantissa precision on sub-millisecond intervals when timestamps are >1e18 ns!
        now_sec = float(now_ns) / 1_000_000_000.0
        prev_sec = float(self.last_refill_ns) / 1_000_000_000.0
        elapsed_sec = now_sec - prev_sec
        added = round(elapsed_sec * self.refill_per_second, 2)
        self.tokens = min(float(self.capacity), self.tokens + added)
        self.last_refill_ns = now_ns

    def try_consume(self, cost: int, now_ns: int) -> tuple[bool, float]:
        # BUG 2: Missing validation against negative `cost`, allowing callers to inflate bucket balance!
        self._refill(now_ns)
        if self.tokens >= cost:
            self.tokens -= cost
            return True, self.tokens
        return False, self.tokens
