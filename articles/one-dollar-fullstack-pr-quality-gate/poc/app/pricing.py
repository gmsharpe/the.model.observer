"""Centralized pricing rates, runner SKU tables, and env-overridable model defaults.

All rates are explicitly documented so readers can audit unit economics or swap
model IDs via environment variables (`ANTHROPIC_PRIMARY_MODEL`, `ANTHROPIC_FAST_MODEL`).
"""

from __future__ import annotations

import os
from typing import Any

# Active env-overridable model defaults (checked via free models.list() pre-flight in live mode)
DEFAULT_PRIMARY_MODEL = os.environ.get("ANTHROPIC_PRIMARY_MODEL", "claude-sonnet-4-6")
DEFAULT_FAST_MODEL = os.environ.get("ANTHROPIC_FAST_MODEL", "claude-haiku-4-5-20251001")

# Conservative published API list rates (USD per 1M tokens) for active 4.5/4.6 model IDs,
# plus published late-2026 5.5 tier rates for sensitivity modeling.
# Note: Prompt-cache read multiplier is 0.10x on 4.5/4.6 models (0.05x on Sonnet/Opus 5.5).
MODEL_RATES_PER_1M: dict[str, dict[str, float]] = {
    "claude-sonnet-4-6": {
        "input": 3.00,
        "cached_input": 0.30,
        "output": 15.00,
    },
    "claude-haiku-4-5-20251001": {
        "input": 1.00,
        "cached_input": 0.10,
        "output": 5.00,
    },
    # Published Claude Platform Docs 5.5 tier (sensitivity comparison; note Haiku 5.5 5x >100K cliff)
    "claude-sonnet-5-5": {
        "input": 2.00,
        "cached_input": 0.10,
        "output": 10.00,
    },
    "claude-haiku-5-5": {
        "input": 0.10,
        "cached_input": 0.01,
        "output": 0.50,
    },
    "claude-haiku-5-5-gt100k": {
        "input": 0.50,
        "cached_input": 0.05,
        "output": 2.50,
    },
}

# GitHub Actions private-repo per-minute runner rates (whole-minute rounded per job)
# plus managed physical-device cloud ceiling (AWS Device Farm).
CI_RUNNER_RATES_PER_MIN: dict[str, dict[str, Any]] = {
    "github_linux_2core": {
        "usd_per_min": 0.006,
        "billing_increment_sec": 60,
        "public_concurrency_cap": 20,
        "notes": "Standard Ubuntu 2-core runner; baseline for headless Chromium + Playwright MCP.",
    },
    "github_macos_standard": {
        "usd_per_min": 0.062,
        "billing_increment_sec": 60,
        "public_concurrency_cap": 5,
        "notes": "~10.3x Linux rate; public repos capped at 5 concurrent macOS jobs.",
    },
    "aws_device_farm_payg": {
        "usd_per_min": 0.17,
        "billing_increment_sec": 60,
        "public_concurrency_cap": 5,
        "notes": "Managed physical-device cloud ceiling ($0.17/device-min; $250/mo unmetered slot).",
    },
}

# Anthropic computer_toolset_20260801 documented constants
COMPUTER_USE_CONSTANTS: dict[str, Any] = {
    "toolset_version": "computer_toolset_20260801",
    "fixed_overhead_input_tokens_per_turn": 4500,
    "max_long_edge_px": 1568,
    "hard_error_long_edge_px": 2576,
    "resized_screenshot_tokens": 1600,
}


def get_custom_rates() -> dict[str, dict[str, float]]:
    """Return rate dictionary compatible with shared/poc_tools/cost_tracker.py."""
    return {k: dict(v) for k, v in MODEL_RATES_PER_1M.items()}
