"""Shared exit-code constants, ANSI stripping, and token-budget compaction for hooks.

Claude Code treats exit code 1 as a non-blocking script error and only enforces a
hard block + model stderr feedback loop on exit code 2. Centralizing these helpers
ensures every PreToolUse, PostToolUse, and Stop hook speaks the exact same contract.
"""

from __future__ import annotations

import json
import math
import re
import sys
from typing import Any

# Claude Code hook exit-code contract (code.claude.com/docs/en/hooks)
EXIT_ALLOW = 0
EXIT_NON_BLOCKING_ERROR = 1  # Fails open: logged for debugging, does NOT block Claude
EXIT_BLOCK_FEEDBACK = 2  # Hard-blocks tool call / turn stop and feeds stderr to the model

# Matches standard CSI and OSC ANSI color/formatting escape sequences emitted by CLIs
ANSI_ESCAPE_RE = re.compile(r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")

# Default diagnostic ceiling (<400 tokens) keeps stderr concise for self-repair turns
DEFAULT_MAX_DIAGNOSTIC_TOKENS = 360


def strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences so CLI diagnostics do not waste prompt tokens.

    Colored linter and pytest outputs inject invisible escape sequences that split
    into extra subword tokens and pollute the model's self-correction context.

    Args:
        text: Raw stdout or stderr string that may contain ANSI control codes.

    Returns:
        Plain-text string with all ANSI CSI/OSC sequences stripped.
    """
    return ANSI_ESCAPE_RE.sub("", text)


def estimate_tokens(text: str) -> int:
    """Estimate BPE-style subword token count deterministically without external tokenizers.

    Uses a lightweight heuristic (~4 characters per token, plus explicit overhead
    for escape sequences and punctuation bursts) so hook audits remain $0.00 and
    offline-reproducible across any Python 3.12+ environment.

    Args:
        text: Input string whose token footprint should be estimated.

    Returns:
        Non-negative integer estimate of subword tokens.
    """
    if not text:
        return 0
    # ANSI escape sequences tokenize poorly (each ESC + bracket + numeric code splits into ~3-4 tokens)
    ansi_matches = ANSI_ESCAPE_RE.findall(text)
    ansi_penalty = sum(max(3, math.ceil(len(seq) / 2)) for seq in ansi_matches)
    clean_text = ANSI_ESCAPE_RE.sub("", text)
    # Approximate standard English/code tokenization (~3.8 chars/token for mixed code + symbols)
    base_tokens = math.ceil(len(clean_text) / 3.8) if clean_text else 0
    return base_tokens + ansi_penalty


def compact_diagnostic(text: str, max_tokens: int = DEFAULT_MAX_DIAGNOSTIC_TOKENS) -> str:
    """Strip ANSI codes, drop boilerplate lines, and cap hook stderr below a token ceiling.

    Bounded stderr prevents runaway stack traces or verbose pytest banners from
    bloating the implementer's conversation tail and driving up subsequent turns.

    Args:
        text: Raw diagnostic output from a linter, compiler, or test runner.
        max_tokens: Maximum allowed estimated token budget (defaults to 360, strictly <400).

    Returns:
        Clean, deduplicated plain-text diagnostic string within `max_tokens`.
    """
    clean = strip_ansi(text).replace("\r\n", "\n")
    # Drop decorative separator banners and empty noise while retaining actionable lines
    kept_lines: list[str] = []
    seen_lines: set[str] = set()
    for raw_line in clean.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue
        if set(line.strip()) <= {"=", "-", "_", "*"} and len(line.strip()) >= 8:
            continue
        if line in seen_lines:
            continue
        seen_lines.add(line)
        kept_lines.append(line)

    compacted = "\n".join(kept_lines)
    if estimate_tokens(compacted) <= max_tokens:
        return compacted

    # Reserve ~22 tokens for the explicit truncation marker so the final string stays under budget
    budget_chars = max(120, int((max_tokens - 24) * 3.8))
    truncated = compacted[:budget_chars].rstrip()
    omitted_lines = max(1, len(kept_lines) - len(truncated.splitlines()))
    return f"{truncated}\n... [compacted: {omitted_lines} additional diagnostic line(s) omitted]"


def read_hook_payload(raw_stdin: str | None = None) -> dict[str, Any]:
    """Parse a Claude Code JSON hook payload from stdin or an explicit string.

    Args:
        raw_stdin: Optional JSON string for unit testing; reads `sys.stdin` when None.

    Returns:
        Parsed JSON dictionary, or an empty dict if stdin is blank.
    """
    text = sys.stdin.read() if raw_stdin is None else raw_stdin
    if not text or not text.strip():
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("Hook stdin payload must decode to a JSON object.")
    return data
