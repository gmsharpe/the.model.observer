"""Monotonic / wall-clock leeway helper."""

from __future__ import annotations

from dataclasses import dataclass
import time


@dataclass(frozen=True)
class SkewToleranceClock:
    leeway_seconds: int = 30
    fixed_now: int | None = None

    def now(self) -> int:
        if self.fixed_now is not None:
            return int(self.fixed_now)
        return int(time.time())

    def is_expired(self, exp_claim: int) -> bool:
        # BUG 2: Subtracts leeway instead of adding leeway, expiring tokens 30s EARLY!
        return self.now() >= (int(exp_claim) - self.leeway_seconds)

    def is_premature(self, nbf_claim: int) -> bool:
        # BUG 3: Adds leeway instead of subtracting leeway, rejecting newly minted tokens from fast clocks!
        return self.now() < (int(nbf_claim) + self.leeway_seconds)
