#!/usr/bin/env python3
"""Production guardrails, prefix byte-diff auditing, and strict ground-truth grading.

Implements every guardrail specified in SPECIFICATION.md & research_report.md:
  1. PrefixCacheAuditor — SHA-256 byte-identical prefix verification + first-diff byte pinpointing
  2. validate_tool_pairs — Anthropic tool_use / tool_result pair integrity linter
  3. validate_graphiti_config — Graphiti v1.0.0rc1 Python >=3.11 + mandatory group_ids guard
  4. IterationBoundaryBudgetChecker vs. MidDispatchBudgetGuard — reproduces & fixes rlms==0.1.4 overshoot
  5. validate_final_answer — premature FINAL() plan-leak detector
  6. grade_probe_answer — strict deterministic exact-ID, temporal, and multi-hop F1 grader
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import re
import sys
import threading
from typing import Any


@dataclass
class PrefixAuditTurn:
    turn_id: int
    prefix_sha256: str
    prefix_bytes: int
    prefix_tokens: int
    tail_tokens: int
    cache_hit: bool
    reason: str
    first_diff_byte: int | None = None
    first_diff_snippet: str = ""
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    uncached_input_tokens: int = 0


class PrefixCacheAuditor:
    """Real byte-level KV-cache prefix stability auditor using SHA-256 hashing.

    Anthropic/OpenAI prefix caches require byte-for-byte identical leading blocks up to
    the `cache_control` breakpoint. Even a 1-byte change at token 0 forces a full prefix
    cache-write re-bill (`1.25x` 5-min TTL or `2.0x` 1-hr TTL).
    """

    def __init__(self, arm_name: str, ttl_seconds: int = 300) -> None:
        self.arm_name = arm_name
        self.ttl_seconds = ttl_seconds
        self._last_prefix_bytes: bytes | None = None
        self._last_prefix_sha256: str | None = None
        self._last_prefix_tokens: int = 0
        self.records: list[PrefixAuditTurn] = []

    @staticmethod
    def _find_first_diff(prev_b: bytes, curr_b: bytes) -> tuple[int, str]:
        limit = min(len(prev_b), len(curr_b))
        diff_idx = limit
        for i in range(limit):
            if prev_b[i] != curr_b[i]:
                diff_idx = i
                break
        start = max(0, diff_idx - 24)
        end = min(len(curr_b), diff_idx + 40)
        snippet = curr_b[start:end].decode("utf-8", errors="replace").replace("\n", "\\n")
        return diff_idx, snippet

    def audit_turn(
        self,
        turn_id: int,
        cached_prefix_text: str,
        tail_text: str,
        prefix_tokens: int,
        tail_tokens: int,
        pause_seconds_since_prev: float = 12.0,
        append_only_extension: bool = True,
    ) -> PrefixAuditTurn:
        """Audit a single turn's byte prefix against the prior cached prefix.

        If `append_only_extension=True` and the current prefix starts byte-for-byte with
        the previous prefix (standard append-only breakpoint extension), the previously
        cached tokens are a `0.10x` cache read and only newly appended prefix tokens
        are written at `1.25x`/`2.0x`.
        If the leading bytes mutated before the old breakpoint, the ENTIRE prefix is
        invalidated and re-billed as a cache write!
        """
        curr_bytes = cached_prefix_text.encode("utf-8")
        curr_sha = hashlib.sha256(curr_bytes).hexdigest()

        if self._last_prefix_bytes is None:
            rec = PrefixAuditTurn(
                turn_id=turn_id,
                prefix_sha256=curr_sha,
                prefix_bytes=len(curr_bytes),
                prefix_tokens=prefix_tokens,
                tail_tokens=tail_tokens,
                cache_hit=False,
                reason="cold_start_write",
                cache_read_tokens=0,
                cache_write_tokens=prefix_tokens,
                uncached_input_tokens=tail_tokens,
            )
        elif pause_seconds_since_prev > self.ttl_seconds:
            rec = PrefixAuditTurn(
                turn_id=turn_id,
                prefix_sha256=curr_sha,
                prefix_bytes=len(curr_bytes),
                prefix_tokens=prefix_tokens,
                tail_tokens=tail_tokens,
                cache_hit=False,
                reason=f"ttl_expired_{self.ttl_seconds}s",
                cache_read_tokens=0,
                cache_write_tokens=prefix_tokens,
                uncached_input_tokens=tail_tokens,
            )
        elif curr_bytes == self._last_prefix_bytes:
            rec = PrefixAuditTurn(
                turn_id=turn_id,
                prefix_sha256=curr_sha,
                prefix_bytes=len(curr_bytes),
                prefix_tokens=prefix_tokens,
                tail_tokens=tail_tokens,
                cache_hit=True,
                reason="exact_prefix_hit",
                cache_read_tokens=prefix_tokens,
                cache_write_tokens=0,
                uncached_input_tokens=tail_tokens,
            )
        elif append_only_extension and curr_bytes.startswith(self._last_prefix_bytes):
            delta_tokens = max(0, prefix_tokens - self._last_prefix_tokens)
            rec = PrefixAuditTurn(
                turn_id=turn_id,
                prefix_sha256=curr_sha,
                prefix_bytes=len(curr_bytes),
                prefix_tokens=prefix_tokens,
                tail_tokens=tail_tokens,
                cache_hit=True,
                reason="append_only_prefix_hit",
                cache_read_tokens=self._last_prefix_tokens,
                cache_write_tokens=delta_tokens,
                uncached_input_tokens=tail_tokens,
            )
        else:
            diff_idx, snippet = self._find_first_diff(self._last_prefix_bytes, curr_bytes)
            rec = PrefixAuditTurn(
                turn_id=turn_id,
                prefix_sha256=curr_sha,
                prefix_bytes=len(curr_bytes),
                prefix_tokens=prefix_tokens,
                tail_tokens=tail_tokens,
                cache_hit=False,
                reason="prefix_byte_mutation_invalidated",
                first_diff_byte=diff_idx,
                first_diff_snippet=snippet,
                cache_read_tokens=0,
                cache_write_tokens=prefix_tokens,
                uncached_input_tokens=tail_tokens,
            )

        self._last_prefix_bytes = curr_bytes
        self._last_prefix_sha256 = curr_sha
        self._last_prefix_tokens = prefix_tokens
        self.records.append(rec)
        return rec

    def summary(self) -> dict[str, Any]:
        total_turns = len(self.records)
        hits = sum(1 for r in self.records if r.cache_hit)
        mutations = sum(1 for r in self.records if r.reason == "prefix_byte_mutation_invalidated")
        ttl_expiries = sum(1 for r in self.records if r.reason.startswith("ttl_expired"))
        total_read = sum(r.cache_read_tokens for r in self.records)
        total_write = sum(r.cache_write_tokens for r in self.records)
        total_uncached = sum(r.uncached_input_tokens for r in self.records)
        denom = max(1, total_read + total_write + total_uncached)
        return {
            "arm_name": self.arm_name,
            "ttl_seconds": self.ttl_seconds,
            "total_turns": total_turns,
            "cache_hit_turns": hits,
            "prefix_hit_turn_rate_pct": round((hits / max(1, total_turns)) * 100.0, 2),
            "cache_read_token_share_pct": round((total_read / denom) * 100.0, 2),
            "prefix_mutation_invalidations": mutations,
            "ttl_expirations": ttl_expiries,
            "total_cache_read_tokens": total_read,
            "total_cache_write_tokens": total_write,
            "total_uncached_input_tokens": total_uncached,
            "sample_turns": [asdict(r) for r in (self.records[:5] + self.records[-3:])],
        }


def validate_tool_pairs(messages: list[dict[str, Any]]) -> list[str]:
    """Validate Anthropic Messages API tool_use / tool_result pairing invariants.

    Returns a list of violation descriptions (empty list == 100% valid).
    """
    violations: list[str] = []
    pending_tool_ids: set[str] = set()

    for idx, msg in enumerate(messages):
        role = msg.get("role")
        content = msg.get("content", [])
        if isinstance(content, str):
            if pending_tool_ids:
                violations.append(
                    f"Message {idx} ({role}): expected tool_result for {sorted(pending_tool_ids)}, got plain text."
                )
                pending_tool_ids.clear()
            continue

        tool_uses = [b.get("id") for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
        tool_results = [b.get("tool_use_id") for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]

        if role == "assistant":
            if pending_tool_ids:
                violations.append(
                    f"Message {idx} (assistant): unresolved prior tool_use IDs {sorted(pending_tool_ids)}."
                )
                pending_tool_ids.clear()
            if tool_results:
                violations.append(f"Message {idx} (assistant): assistant cannot emit tool_result blocks.")
            for tid in tool_uses:
                if not tid:
                    violations.append(f"Message {idx} (assistant): tool_use block missing id.")
                else:
                    pending_tool_ids.add(tid)
        elif role == "user":
            if tool_uses:
                violations.append(f"Message {idx} (user): user cannot emit tool_use blocks.")
            if tool_results:
                res_set = set(tool_results)
                orphans = res_set - pending_tool_ids
                missing = pending_tool_ids - res_set
                if orphans:
                    violations.append(f"Message {idx} (user): orphaned tool_result IDs {sorted(orphans)}.")
                if missing:
                    violations.append(f"Message {idx} (user): missing tool_result for tool_use IDs {sorted(missing)}.")
                pending_tool_ids.clear()
            elif pending_tool_ids:
                violations.append(
                    f"Message {idx} (user): missing tool_result block(s) for {sorted(pending_tool_ids)}."
                )
                pending_tool_ids.clear()

    if pending_tool_ids:
        violations.append(f"End of history: dangling unmatched tool_use IDs {sorted(pending_tool_ids)}.")
    return violations


def validate_graphiti_config(
    group_ids: list[str] | None,
    namespace: str = "graphiti.edges",
    python_version_info: tuple[int, int] | None = None,
) -> None:
    """Enforce Graphiti v1.0.0rc1 breaking requirements (Python >=3.11, explicit group_ids, v1 namespaces)."""
    ver = python_version_info or (sys.version_info.major, sys.version_info.minor)
    if ver < (3, 11):
        raise RuntimeError(f"Graphiti v1.0.0rc1 requires Python >= 3.11, found {ver[0]}.{ver[1]}.")
    if not group_ids or not all(isinstance(g, str) and g.strip() for g in group_ids):
        raise ValueError(
            "Graphiti v1.0.0rc1 requires explicit non-empty `group_ids` (e.g., ['incident-2026-12']). "
            "Legacy unscoped calls fail tenant isolation."
        )
    allowed_ns = {"graphiti.nodes", "graphiti.edges", "graphiti.episodes"}
    if namespace not in allowed_ns:
        raise ValueError(f"Unsupported Graphiti v1.0.0rc1 namespace '{namespace}'. Expected one of {sorted(allowed_ns)}.")


class BudgetExceededError(RuntimeError):
    """Raised immediately before dispatching a sub-call that would breach max_budget_usd."""


@dataclass
class IterationBoundaryBudgetChecker:
    """Reproduces `alexzhang13/rlm==0.1.4` behavior: checks budget ONLY between outer iterations."""

    max_budget_usd: float
    spent_usd: float = 0.0
    dispatched_calls: int = 0

    def can_start_next_iteration(self) -> bool:
        return self.spent_usd < self.max_budget_usd

    def record_completed_subcall(self, cost_usd: float) -> None:
        self.spent_usd += cost_usd
        self.dispatched_calls += 1

    @property
    def overshoot_usd(self) -> float:
        return max(0.0, self.spent_usd - self.max_budget_usd)


@dataclass
class MidDispatchBudgetGuard:
    """Thread-safe proxy circuit breaker checking budget BEFORE every llm_query() dispatch."""

    max_budget_usd: float
    spent_usd: float = 0.0
    reserved_usd: float = 0.0
    dispatched_calls: int = 0
    blocked_calls: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def reserve_or_block(self, estimated_cost_usd: float) -> None:
        with self._lock:
            if self.spent_usd + self.reserved_usd + estimated_cost_usd > self.max_budget_usd + 1e-12:
                self.blocked_calls += 1
                raise BudgetExceededError(
                    f"Mid-dispatch circuit breaker tripped: spent=${self.spent_usd:.4f} + "
                    f"reserved=${self.reserved_usd:.4f} + est=${estimated_cost_usd:.4f} > cap=${self.max_budget_usd:.4f}"
                )
            self.reserved_usd += estimated_cost_usd
            self.dispatched_calls += 1

    def settle(self, reserved_cost_usd: float, actual_cost_usd: float) -> None:
        with self._lock:
            self.reserved_usd = max(0.0, self.reserved_usd - reserved_cost_usd)
            self.spent_usd += actual_cost_usd

    @property
    def overshoot_usd(self) -> float:
        return max(0.0, self.spent_usd - self.max_budget_usd)


_PREMATURE_PLAN_PATTERNS = [
    re.compile(r"^\s*(?:plan|todo|step\s*1|next\s+i(?:'ll|\s+will))\b", re.IGNORECASE),
    re.compile(r"```python", re.IGNORECASE),
    re.compile(r"\bi\s+will\s+(?:now\s+)?(?:inspect|search|grep|check|parse)\b", re.IGNORECASE),
]


def validate_final_answer(candidate: str) -> tuple[bool, str]:
    """Detect premature FINAL() exits that wrap unexecuted plans or code blocks instead of answers."""
    text = (candidate or "").strip()
    if not text:
        return False, "empty_final_answer"
    for pat in _PREMATURE_PLAN_PATTERNS:
        if pat.search(text):
            return False, f"premature_plan_leak:{pat.pattern}"
    return True, "ok"


def grade_probe_answer(probe: dict[str, Any], answer_text: str) -> dict[str, Any]:
    """Strict deterministic ground-truth grader (zero LLM-as-a-judge guesswork)."""
    ans = (answer_text or "").strip()
    cat = probe["category"]

    if cat == "exact_id":
        expected = str(probe["expected"])
        hit = expected in ans
        return {"probe_id": probe["probe_id"], "category": cat, "score": 1.0 if hit else 0.0, "passed": hit}

    if cat == "temporal_update":
        expected_val = str(probe.get("expected_value_only", probe["expected"]))
        stale_vals = [str(s) for s in probe.get("stale_values", [])]
        has_expected = expected_val.lower() in ans.lower()
        # Reject if the model returned a stale value as the active state (without marking it superseded)
        # Use boundary-aware matching so "5%" does not false-positive inside "25%"!
        stale_leak = False
        for sv in stale_vals:
            pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(sv)}(?![A-Za-z0-9])", re.IGNORECASE)
            if pat.search(ans) and "supersed" not in ans.lower() and "previous" not in ans.lower():
                stale_leak = True
        passed = has_expected and not stale_leak
        if probe.get("subtype") == "latest_with_turn":
            turn_token = f"turn {probe['expected_turn']}"
            passed = passed and (turn_token in ans.lower() or str(probe["expected_turn"]) in ans)
        return {
            "probe_id": probe["probe_id"],
            "category": cat,
            "score": 1.0 if passed else 0.0,
            "passed": passed,
            "stale_leak": stale_leak,
        }

    if cat == "multihop_agg":
        if "expected_set" in probe:
            expected_set = set(probe["expected_set"])
            found_set = {tok.strip() for tok in re.split(r"[,;\s]+", ans) if tok.strip() in {"pg-primary", "envoy-edge", "vllm-worker", "canary-api"}}
            tp = len(expected_set & found_set)
            if tp == 0:
                f1 = 0.0
            else:
                prec = tp / max(1, len(found_set))
                rec = tp / max(1, len(expected_set))
                f1 = (2 * prec * rec) / (prec + rec)
            return {"probe_id": probe["probe_id"], "category": cat, "score": round(f1, 4), "passed": f1 >= 0.999}
        else:
            expected_int = int(probe["expected_int"])
            nums = [int(n) for n in re.findall(r"\b\d+\b", ans)]
            hit = expected_int in nums
            return {"probe_id": probe["probe_id"], "category": cat, "score": 1.0 if hit else 0.0, "passed": hit}

    raise ValueError(f"Unknown probe category: {cat}")
