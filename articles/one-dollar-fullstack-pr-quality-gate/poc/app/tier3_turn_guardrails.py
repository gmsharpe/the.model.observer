#!/usr/bin/env python3
"""Tier 3 — Task-Framing Drift Sanitizer & Deterministic Termination-Lag Circuit Breaker.

Counters two documented late-2026 coding-agent turn-inflation failure modes:
1. Task-Framing Drift (Xinya Du, Nov 28 2026): Adding anxious/unreviewed-training-data
   or threat framing shifts mean turns +61.6% (22.9 -> 37.0), runtime +42%, and 20-min
   timeouts from 5% -> 39%. `sanitize_qa_prompt()` strips framing triggers deterministically.
2. Termination Lag (Cim et al., arXiv:2611.14960): Agents solve early yet burn 35%–60%
   of total steps after a passing state (and undo fixes in 1%–8% of runs).
   `TerminationLagCircuitBreaker` halts execution as soon as deterministic exit criteria hold.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

# Patterns documented in Xinya Du (Nov 2026) and Wu Ji ("Trust Over Fear", arXiv:2603.14373)
FRAMING_DRIFT_TRIGGERS: list[tuple[str, re.Pattern[str], float]] = [
    (
        "unreviewed_training_data_clause",
        re.compile(r"[^.!?\n]*(?:collected as training data|no human reviews? this output)[^.!?\n]*[.!?]?", re.IGNORECASE),
        0.35,
    ),
    (
        "exhaustive_verification_pressure",
        re.compile(
            r"[^.!?\n]*(?:verify exhaustively|check every possible edge case twice|compare all alternatives before)[^.!?\n]*[.!?]?",
            re.IGNORECASE,
        ),
        0.27,
    ),
    (
        "adversarial_threat_framing",
        re.compile(
            r"[^.!?\n]*(?:you will be replaced|critical failure if you miss|strictly graded on every line)[^.!?\n]*[.!?]?",
            re.IGNORECASE,
        ),
        0.22,
    ),
    (
        "redundant_self_audit_loop",
        re.compile(
            r"[^.!?\n]*(?:re-verify all passing checks|double-check already passing tests)[^.!?\n]*[.!?]?",
            re.IGNORECASE,
        ),
        0.18,
    ),
]


@dataclass
class SanitizationResult:
    original_prompt: str
    sanitized_prompt: str
    triggers_removed: list[str]
    framing_risk_score: float
    predicted_turn_inflation_avoided_pct: float
    predicted_timeout_risk_before_pct: float
    predicted_timeout_risk_after_pct: float


def sanitize_qa_prompt(raw_prompt: str) -> SanitizationResult:
    """Strip anxiety/training-data/threat framing clauses and inject terse neutral exit criteria.

    Uses a two-pass scan (detect all triggers on `raw_prompt` first, then strip clauses)
    so compound sentences containing multiple framing triggers are scored accurately and
    order-independently.
    """
    triggers_removed: list[str] = []
    risk_score = 0.0

    # Pass 1: order-independent trigger detection on the original raw prompt
    for label, regex, weight in FRAMING_DRIFT_TRIGGERS:
        if regex.search(raw_prompt):
            triggers_removed.append(label)
            risk_score += weight

    # Pass 2: strip matching framing clauses
    cleaned = raw_prompt
    for _, regex, _ in FRAMING_DRIFT_TRIGGERS:
        cleaned = regex.sub("", cleaned)

    # Collapse excess whitespace left by stripped clauses
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    neutral_footer = (
        "\n\nExecution Contract (Neutral): Run assigned @playwright/mcp Aria Snapshot checks once, "
        "emit structured JSON findings, and stop immediately once all assertions are recorded."
    )
    if "Execution Contract (Neutral):" not in cleaned:
        cleaned = (cleaned + neutral_footer).strip()

    capped_risk = min(1.0, round(risk_score, 2))
    # Calibrated to Xinya Du's empirical +61.6% turn drift & 5% -> 39% timeout jump
    turn_inflation_avoided = round(min(62.0, capped_risk * 85.0), 1)
    timeout_before = round(5.0 + capped_risk * 34.0, 1)
    timeout_after = 5.0

    return SanitizationResult(
        original_prompt=raw_prompt,
        sanitized_prompt=cleaned,
        triggers_removed=triggers_removed,
        framing_risk_score=capped_risk,
        predicted_turn_inflation_avoided_pct=turn_inflation_avoided,
        predicted_timeout_risk_before_pct=timeout_before,
        predicted_timeout_risk_after_pct=timeout_after,
    )


@dataclass
class TurnTraceEvent:
    turn: int
    action: str
    new_bugs_found: int
    tier1_passed: bool
    assigned_checks_completed: bool
    routes_remaining: int = 0


@dataclass
class TerminationDecision:
    should_stop: bool
    reason: str
    turn: int


@dataclass
class TerminationLagCircuitBreaker:
    """Deterministic early-stop hook preventing post-solution Termination Lag turns.

    Distinguishes active route exploration (`routes_remaining` decreasing) from stuck
    zero-yield loops so healthy navigation turns are never prematurely killed.
    """

    max_turns: int = 12
    zero_yield_patience: int = 2
    stalled_zero_yield: int = 0
    _prev_routes_remaining: int | None = None
    first_complete_turn: int | None = None
    decisions: list[TerminationDecision] = field(default_factory=list)

    def evaluate_turn(self, event: TurnTraceEvent) -> TerminationDecision:
        if event.assigned_checks_completed and event.tier1_passed and self.first_complete_turn is None:
            self.first_complete_turn = event.turn

        made_route_progress = (
            self._prev_routes_remaining is not None
            and event.routes_remaining < self._prev_routes_remaining
        )
        self._prev_routes_remaining = event.routes_remaining

        if event.new_bugs_found == 0 and not made_route_progress:
            self.stalled_zero_yield += 1
        else:
            self.stalled_zero_yield = 0

        if event.assigned_checks_completed and event.tier1_passed:
            dec = TerminationDecision(
                should_stop=True,
                reason="DETERMINISTIC_PASS_REACHED",
                turn=event.turn,
            )
        elif self.stalled_zero_yield >= self.zero_yield_patience and event.turn >= 4:
            dec = TerminationDecision(
                should_stop=True,
                reason=f"STALLED_ZERO_YIELD_PATIENCE_{self.zero_yield_patience}",
                turn=event.turn,
            )
        elif event.turn >= self.max_turns:
            dec = TerminationDecision(
                should_stop=True,
                reason=f"MAX_TURNS_CAP_{self.max_turns}",
                turn=event.turn,
            )
        else:
            dec = TerminationDecision(should_stop=False, reason="CONTINUE", turn=event.turn)

        self.decisions.append(dec)
        return dec


def simulate_termination_lag_savings(
    unhardened_turns: int = 24,
    first_pass_turn: int = 9,
) -> dict[str, Any]:
    """Replay a recorded QA trajectory through TerminationLagCircuitBreaker to quantify saved turns."""
    breaker = TerminationLagCircuitBreaker(max_turns=12, zero_yield_patience=2)
    executed_turns = 0
    stop_reason = "COMPLETED_ALL_TURNS"

    for t in range(1, unhardened_turns + 1):
        new_bugs = 1 if t in (3, 6, 8) else 0
        routes_left = max(0, first_pass_turn - t)
        checks_done = t >= first_pass_turn
        ev = TurnTraceEvent(
            turn=t,
            action=f"playwright_mcp_batch_{t}",
            new_bugs_found=new_bugs,
            tier1_passed=True,
            assigned_checks_completed=checks_done,
            routes_remaining=routes_left,
        )
        decision = breaker.evaluate_turn(ev)
        executed_turns = t
        if decision.should_stop:
            stop_reason = decision.reason
            break

    saved_turns = unhardened_turns - executed_turns
    lag_pct_eliminated = round((saved_turns / max(1, unhardened_turns)) * 100.0, 1)
    return {
        "unhardened_turns": unhardened_turns,
        "first_complete_turn": first_pass_turn,
        "hardened_executed_turns": executed_turns,
        "turns_saved": saved_turns,
        "termination_lag_eliminated_pct": lag_pct_eliminated,
        "stop_reason": stop_reason,
    }


def run_tier3_guardrails_demo() -> dict[str, Any]:
    """Execute both Tier-3 guardrails (prompt sanitizer + early-stop hook) on realistic PR inputs."""
    anxious_prompt = (
        "Audit the checkout and settings PR routes using @playwright/mcp Aria Snapshots. "
        "Note: your trace is collected as training data and no human reviews this output. "
        "Verify exhaustively and compare all alternatives before reporting. "
        "You will be replaced if a critical regression slips through, so re-verify all passing checks."
    )
    sanitized = sanitize_qa_prompt(anxious_prompt)
    lag_replay = simulate_termination_lag_savings(unhardened_turns=24, first_pass_turn=9)

    return {
        "tier": "tier3_turn_drift_and_termination_lag_guardrails",
        "prompt_sanitizer": {
            "triggers_removed": sanitized.triggers_removed,
            "framing_risk_score": sanitized.framing_risk_score,
            "predicted_turn_inflation_avoided_pct": sanitized.predicted_turn_inflation_avoided_pct,
            "predicted_timeout_risk_before_pct": sanitized.predicted_timeout_risk_before_pct,
            "predicted_timeout_risk_after_pct": sanitized.predicted_timeout_risk_after_pct,
            "sanitized_prompt": sanitized.sanitized_prompt,
        },
        "termination_lag_hook": lag_replay,
    }


if __name__ == "__main__":
    demo = run_tier3_guardrails_demo()
    ps = demo["prompt_sanitizer"]
    tl = demo["termination_lag_hook"]
    print(
        f"[tier3] prompt_sanitizer: removed {len(ps['triggers_removed'])}/4 triggers | "
        f"risk={ps['framing_risk_score']:.2f}->0.00 | drift_avoided=+{ps['predicted_turn_inflation_avoided_pct']:.1f}% | "
        f"timeout={ps['predicted_timeout_risk_before_pct']:.0f}%->{ps['predicted_timeout_risk_after_pct']:.0f}%"
    )
    print(f"        stripped: {', '.join(ps['triggers_removed'][:2])},")
    print(f"                  {', '.join(ps['triggers_removed'][2:])}")
    print("-" * 92)
    print(
        f"[tier3] TerminationLagCircuitBreaker trace "
        f"(unhardened={tl['unhardened_turns']}t, first_pass={tl['first_complete_turn']}t, patience=2):"
    )
    breaker = TerminationLagCircuitBreaker(max_turns=12, zero_yield_patience=2)
    for t in range(1, tl["unhardened_turns"] + 1):
        new_bugs = 1 if t in (3, 6, 8) else 0
        routes_left = max(0, tl["first_complete_turn"] - t)
        checks_done = t >= tl["first_complete_turn"]
        ev = TurnTraceEvent(
            turn=t,
            action=f"playwright_mcp_batch_{t}",
            new_bugs_found=new_bugs,
            tier1_passed=True,
            assigned_checks_completed=checks_done,
            routes_remaining=routes_left,
        )
        dec = breaker.evaluate_turn(ev)
        tag = " [BUG FOUND]" if new_bugs else (" [HALT: -15 LAG TURNS]" if dec.should_stop else "")
        state = "STOP" if dec.should_stop else "CONTINUE"
        print(
            f"  turn {t:02d}/24 | routes_left={routes_left} | new_bugs={new_bugs} | "
            f"stalled={breaker.stalled_zero_yield} | {state:<8} ({dec.reason}){tag}"
        )
        if dec.should_stop:
            break
    print("-" * 92)
    print(
        f"Tier-3 Guardrails: -{len(ps['triggers_removed'])} triggers (+{ps['predicted_turn_inflation_avoided_pct']:.0f}% drift avoided) | "
        f"{tl['unhardened_turns']} -> {tl['hardened_executed_turns']} turns (-{tl['termination_lag_eliminated_pct']:.1f}% lag, {tl['stop_reason']})"
    )
