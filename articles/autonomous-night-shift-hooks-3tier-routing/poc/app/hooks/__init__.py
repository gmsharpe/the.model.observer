"""Deterministic Claude Code lifecycle hook implementations.

Each hook reads a JSON payload from stdin, evaluates deterministic safety or
verification invariants with zero LLM calls, and exits with code 0 (allow) or
code 2 (hard-block with compact plain-text stderr feedback).
"""

from .common import (
    EXIT_ALLOW,
    EXIT_BLOCK_FEEDBACK,
    EXIT_NON_BLOCKING_ERROR,
    compact_diagnostic,
    estimate_tokens,
    strip_ansi,
)

__all__ = [
    "EXIT_ALLOW",
    "EXIT_BLOCK_FEEDBACK",
    "EXIT_NON_BLOCKING_ERROR",
    "compact_diagnostic",
    "estimate_tokens",
    "strip_ansi",
]
