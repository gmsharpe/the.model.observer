"""Nanosecond monotonic clock abstraction."""

from __future__ import annotations

import time


class ManualNanoClock:
    def __init__(self, initial_ns: int = 0) -> None:
        self._now_ns = int(initial_ns)

    def now_ns(self) -> int:
        return self._now_ns

    def advance_ns(self, delta_ns: int) -> int:
        if delta_ns < 0:
            raise ValueError("Clock cannot move backwards")
        self._now_ns += int(delta_ns)
        return self._now_ns


class SystemNanoClock:
    def now_ns(self) -> int:
        return time.monotonic_ns()
