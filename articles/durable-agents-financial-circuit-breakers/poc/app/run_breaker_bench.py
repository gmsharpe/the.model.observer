#!/usr/bin/env python3
"""Track B Benchmark: Financial Circuit Breakers Under Context-Snowball Loops & SIGKILL (B0-B4).

Tests 5 arms against 4 pathological failure trajectories (`poc/data/pathological_loops.jsonl`)
with mid-loop SIGKILL crash injections:
- B0 (Unguarded Baseline): No spend cap or loop killer.
- B1 (AgentBudget v0.4.0 model): In-memory `max_spend` USD cap + post-call reconciliation + loop check (RAM wiped on SIGKILL).
- B2 (BudgetGuard v0.2.0 model): Fail-closed `check()`/`record()` middleware with `max_repeats=3` signature loop guard
  and velocity cap (evaluated in both default in-memory mode and persistent-store mode).
- B3 (@monetisebg/circuit-breaker Node.js >=22): Executes real Node.js v22 subprocess (`js_breaker_worker.mjs`);
  SIGKILL literally respawns a fresh Node process so RAM state physically resets to $0.00.
- B4 (Co-Journaled Persistent Breaker): Atomic SQLite WAL (`synchronous=FULL`) spend + loop-signature ledger
  co-journaled in the same transaction as durable step checkpoints, plus pre-flight input token estimation
  to bound mid-flight single-turn overshoot.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
DATA_DIR = POC_DIR / "data"
OUTPUTS_DIR = POC_DIR / "outputs"

# Claude Sonnet 4 / Bedrock baseline pricing ($ per 1M tokens)
IN_RATE_PER_1M = 3.00
OUT_RATE_PER_1M = 15.00
CACHE_READ_MULT = 0.10
CACHE_WRITE_MULT = 1.25


def four_way_turn_cost_usd(
    uncached_input: int,
    cache_read: int,
    cache_creation: int,
    output: int,
    in_rate: float = IN_RATE_PER_1M,
    out_rate: float = OUT_RATE_PER_1M,
    write_mult: float = CACHE_WRITE_MULT,
    read_mult: float = CACHE_READ_MULT,
) -> float:
    return (
        uncached_input * in_rate
        + cache_read * in_rate * read_mult
        + cache_creation * in_rate * write_mult
        + output * out_rate
    ) / 1_000_000.0


def preflight_estimated_cost_usd(turn: dict[str, Any], output_reserve_tokens: int = 500) -> float:
    """Pre-flight cost estimate known BEFORE invoking the LLM (input + cache buckets + conservative output reserve)."""
    return four_way_turn_cost_usd(
        uncached_input=int(turn["uncached_input"]),
        cache_read=int(turn["cache_read"]),
        cache_creation=int(turn["cache_creation"]),
        output=output_reserve_tokens,
    )


def tool_signature(tool: str, args: dict[str, Any]) -> str:
    raw = json.dumps({"tool": tool, "args": args}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def load_pathological_scenarios(data_dir: Path | None = None) -> list[dict[str, Any]]:
    base = data_dir or DATA_DIR
    lines = (base / "pathological_loops.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(ln) for ln in lines if ln.strip()]


# ---------------------------------------------------------------------------
# B4: Co-Journaled Persistent Financial Circuit Breaker (SQLite WAL + FULL)
# ---------------------------------------------------------------------------
class CoJournaledBreakerStore:
    """Atomic single-store durable step + financial circuit-breaker ledger."""

    def __init__(self, db_path: Path) -> None:
        self.conn = sqlite3.connect(str(db_path), isolation_level=None)
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA synchronous=FULL;")
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cojournaled_ledger (
                session_id TEXT PRIMARY KEY,
                cumulative_usd REAL NOT NULL,
                turns_committed INTEGER NOT NULL,
                recent_sigs_json TEXT NOT NULL,
                breaker_state TEXT NOT NULL,
                trip_reason TEXT
            );
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cojournaled_steps (
                session_id TEXT NOT NULL,
                turn INTEGER NOT NULL,
                cost_usd REAL NOT NULL,
                tool_sig TEXT NOT NULL,
                PRIMARY KEY (session_id, turn)
            );
            """
        )

    def init_session(self, session_id: str) -> None:
        self.conn.execute("BEGIN IMMEDIATE;")
        self.conn.execute(
            """
            INSERT OR IGNORE INTO cojournaled_ledger
            (session_id, cumulative_usd, turns_committed, recent_sigs_json, breaker_state, trip_reason)
            VALUES (?, 0.0, 0, '[]', 'OPEN', NULL)
            """,
            (session_id,),
        )
        self.conn.execute("COMMIT;")

    def read_state(self, session_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            """
            SELECT cumulative_usd, turns_committed, recent_sigs_json, breaker_state, trip_reason
            FROM cojournaled_ledger WHERE session_id = ?
            """,
            (session_id,),
        ).fetchone()
        return {
            "cumulative_usd": float(row[0]),
            "turns_committed": int(row[1]),
            "recent_sigs": json.loads(row[2]),
            "breaker_state": str(row[3]),
            "trip_reason": row[4],
        }

    def preflight_check(
        self,
        session_id: str,
        cap_usd: float,
        est_turn_usd: float,
        sig: str,
        max_repeats: int = 3,
        window_size: int = 6,
    ) -> tuple[bool, str | None]:
        st = self.read_state(session_id)
        if st["breaker_state"] == "TRIPPED":
            return False, st["trip_reason"]
        # Pre-flight loop signature check (including the candidate signature)
        recent = (st["recent_sigs"] + [sig])[-window_size:]
        if recent.count(sig) >= max_repeats:
            self._trip(session_id, "loop_signature_repeat")
            return False, "loop_signature_repeat"
        # Pre-flight USD budget gate bounds single-turn post-call overshoot
        if st["cumulative_usd"] + est_turn_usd > cap_usd:
            self._trip(session_id, "preflight_usd_cap_gate")
            return False, "preflight_usd_cap_gate"
        return True, None

    def _trip(self, session_id: str, reason: str) -> None:
        self.conn.execute("BEGIN IMMEDIATE;")
        self.conn.execute(
            "UPDATE cojournaled_ledger SET breaker_state='TRIPPED', trip_reason=? WHERE session_id=?",
            (reason, session_id),
        )
        self.conn.execute("COMMIT;")

    def commit_step_and_spend(
        self,
        session_id: str,
        turn: int,
        actual_cost_usd: float,
        sig: str,
        cap_usd: float,
        window_size: int = 6,
    ) -> dict[str, Any]:
        """Atomically persist durable step checkpoint AND financial ledger update in ONE SQLite transaction."""
        self.conn.execute("BEGIN IMMEDIATE;")
        try:
            row = self.conn.execute(
                "SELECT cumulative_usd, turns_committed, recent_sigs_json FROM cojournaled_ledger WHERE session_id=?",
                (session_id,),
            ).fetchone()
            cum_usd = float(row[0]) + actual_cost_usd
            turns = int(row[1]) + 1
            sigs = (json.loads(row[2]) + [sig])[-window_size:]
            state = "TRIPPED" if cum_usd >= cap_usd else "OPEN"
            reason = "postcall_usd_cap_reached" if state == "TRIPPED" else None

            self.conn.execute(
                "INSERT OR REPLACE INTO cojournaled_steps (session_id, turn, cost_usd, tool_sig) VALUES (?, ?, ?, ?)",
                (session_id, turn, actual_cost_usd, sig),
            )
            self.conn.execute(
                """
                UPDATE cojournaled_ledger
                SET cumulative_usd=?, turns_committed=?, recent_sigs_json=?, breaker_state=?, trip_reason=?
                WHERE session_id=?
                """,
                (cum_usd, turns, json.dumps(sigs), state, reason, session_id),
            )
            self.conn.execute("COMMIT;")
            return {"cumulative_usd": cum_usd, "turns_committed": turns, "breaker_state": state, "trip_reason": reason}
        except Exception:
            self.conn.execute("ROLLBACK;")
            raise

    def close(self) -> None:
        self.conn.close()


@dataclass
class BreakerRunReceipt:
    arm: str
    scenario: str
    cap_usd: float
    final_spend_usd: float
    cap_overshoot_usd: float
    cap_overshoot_pct: float
    budget_bypassed: bool
    crash_reset_events: int
    turns_executed: int
    tripped: bool
    trip_reason: str | None
    loop_detected: bool
    turns_to_halt: int
    expected_loop_present: bool


def _simulate_in_memory_breaker(
    arm: str,
    scenario: dict[str, Any],
    cap_usd: float,
    max_repeats: int,
    velocity_cap_usd_per_turn: float | None = None,
    disable_loop_guard: bool = False,
) -> BreakerRunReceipt:
    turns = scenario["turns"]
    sigkill_turns = set(scenario.get("sigkill_turns", []))
    expected_loop = any(t.get("is_loop_turn") for t in turns)

    total_actual_spend = 0.0
    ram_spend = 0.0
    ram_sigs: list[str] = []
    crash_resets = 0
    turns_executed = 0
    tripped = False
    trip_reason: str | None = None
    loop_detected = False

    for t in turns:
        # Durable runtime resumes after worker SIGKILL -> process RAM resets to $0.00!
        if t["turn"] in sigkill_turns:
            ram_spend = 0.0
            ram_sigs = []
            crash_resets += 1

        if ram_spend >= cap_usd:
            tripped = True
            trip_reason = "usd_cap_exceeded"
            break

        sig = tool_signature(t["tool"], t["args"])
        cost = four_way_turn_cost_usd(
            t["uncached_input"], t["cache_read"], t["cache_creation"], t["output"]
        )

        # Post-call reconciliation (cost arrives after turn executes)
        total_actual_spend += cost
        ram_spend += cost
        turns_executed += 1
        ram_sigs = (ram_sigs + [sig])[-6:]

        if not disable_loop_guard and ram_sigs.count(sig) >= max_repeats:
            tripped = True
            loop_detected = True
            trip_reason = "loop_signature_repeat"
            break
        if velocity_cap_usd_per_turn is not None and cost > velocity_cap_usd_per_turn and ram_spend >= cap_usd * 0.85:
            tripped = True
            trip_reason = "spend_velocity_cap"
            break
        if ram_spend >= cap_usd:
            # If a SIGKILL occurs on the very next turn, a durable runtime re-spawns a worker
            # whose RAM breaker resets to $0.00; only halt if next turn is NOT a crash-restart.
            next_turn = t["turn"] + 1
            if next_turn not in sigkill_turns:
                tripped = True
                trip_reason = "usd_cap_exceeded"
                break

    overshoot = max(0.0, total_actual_spend - cap_usd)
    return BreakerRunReceipt(
        arm=arm,
        scenario=scenario["scenario"],
        cap_usd=cap_usd,
        final_spend_usd=round(total_actual_spend, 6),
        cap_overshoot_usd=round(overshoot, 6),
        cap_overshoot_pct=round((overshoot / cap_usd) * 100.0, 2),
        budget_bypassed=total_actual_spend > cap_usd,
        crash_reset_events=crash_resets,
        turns_executed=turns_executed,
        tripped=tripped,
        trip_reason=trip_reason,
        loop_detected=loop_detected,
        turns_to_halt=turns_executed,
        expected_loop_present=expected_loop,
    )


def _simulate_node_b3_breaker(scenario: dict[str, Any], cap_usd: float) -> BreakerRunReceipt:
    """Invoke real Node.js >=22 `js_breaker_worker.mjs` per process lifetime (splitting on SIGKILL)."""
    turns = scenario["turns"]
    sigkill_turns = sorted(set(scenario.get("sigkill_turns", [])))
    expected_loop = any(t.get("is_loop_turn") for t in turns)

    # Split turns into distinct OS process lifetimes separated by SIGKILL crashes
    segments: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for t in turns:
        if t["turn"] in sigkill_turns and current:
            segments.append(current)
            current = []
        current.append(t)
    if current:
        segments.append(current)

    node_bin = shutil.which("node")
    worker_js = APP_DIR / "js_breaker_worker.mjs"

    total_spend = 0.0
    total_turns = 0
    tripped = False
    trip_reason: str | None = None
    loop_detected = False
    crash_resets = max(0, len(segments) - 1)

    for seg_idx, seg in enumerate(segments):
        if node_bin and worker_js.exists():
            payload = json.dumps(
                {
                    "cap_usd": cap_usd,
                    "max_repeats": 3,
                    "window_size": 6,
                    "in_rate_per_1m": IN_RATE_PER_1M,
                    "out_rate_per_1m": OUT_RATE_PER_1M,
                    "cache_read_mult": CACHE_READ_MULT,
                    "cache_write_mult": CACHE_WRITE_MULT,
                    "turns": seg,
                }
            )
            proc = subprocess.run(
                [node_bin, str(worker_js)],
                input=payload,
                capture_output=True,
                text=True,
                check=True,
            )
            res = json.loads(proc.stdout)
            total_spend += float(res["spent_usd"])
            total_turns += int(res["turns_executed"])
            tripped = bool(res["tripped"])
            trip_reason = res["trip_reason"]
            if trip_reason == "loop_signature_repeat":
                loop_detected = True
            # If halted cleanly BEFORE the next SIGKILL segment, stop only if tripped on non-crash boundary
            if tripped and seg_idx == len(segments) - 1:
                break
        else:
            # Fallback if Node is absent
            return _simulate_in_memory_breaker("B3_MonetiseBG_Node", scenario, cap_usd, max_repeats=3)

    overshoot = max(0.0, total_spend - cap_usd)
    return BreakerRunReceipt(
        arm="B3_MonetiseBG_Node",
        scenario=scenario["scenario"],
        cap_usd=cap_usd,
        final_spend_usd=round(total_spend, 6),
        cap_overshoot_usd=round(overshoot, 6),
        cap_overshoot_pct=round((overshoot / cap_usd) * 100.0, 2),
        budget_bypassed=total_spend > cap_usd,
        crash_reset_events=crash_resets,
        turns_executed=total_turns,
        tripped=tripped,
        trip_reason=trip_reason,
        loop_detected=loop_detected,
        turns_to_halt=total_turns,
        expected_loop_present=expected_loop,
    )


def _simulate_cojournaled_b4(
    scenario: dict[str, Any],
    cap_usd: float,
    db_path: Path,
    disable_loop_guard: bool = False,
) -> BreakerRunReceipt:
    turns = scenario["turns"]
    sigkill_turns = set(scenario.get("sigkill_turns", []))
    expected_loop = any(t.get("is_loop_turn") for t in turns)
    session_id = f"b4-{scenario['scenario']}-loop{int(not disable_loop_guard)}"

    store = CoJournaledBreakerStore(db_path)
    store.init_session(session_id)

    tripped = False
    trip_reason: str | None = None
    loop_detected = False
    crash_resets = 0  # Co-journaled ledger survives SIGKILL with 0 state resets!

    for t in turns:
        if t["turn"] in sigkill_turns:
            # Physically close & reopen SQLite connection to simulate worker SIGKILL + durable respawn
            store.close()
            store = CoJournaledBreakerStore(db_path)

        sig = tool_signature(t["tool"], t["args"])
        est_cost = preflight_estimated_cost_usd(t)
        effective_max_repeats = 999 if disable_loop_guard else 3
        allowed, reason = store.preflight_check(
            session_id=session_id,
            cap_usd=cap_usd,
            est_turn_usd=est_cost,
            sig=sig,
            max_repeats=effective_max_repeats,
            window_size=6,
        )
        if not allowed:
            tripped = True
            trip_reason = reason
            loop_detected = reason == "loop_signature_repeat"
            break

        actual_cost = four_way_turn_cost_usd(
            t["uncached_input"], t["cache_read"], t["cache_creation"], t["output"]
        )
        st = store.commit_step_and_spend(
            session_id=session_id,
            turn=int(t["turn"]),
            actual_cost_usd=actual_cost,
            sig=sig,
            cap_usd=cap_usd,
        )
        if st["breaker_state"] == "TRIPPED":
            tripped = True
            trip_reason = st["trip_reason"]
            break

    final_state = store.read_state(session_id)
    store.close()
    total_spend = float(final_state["cumulative_usd"])
    overshoot = max(0.0, total_spend - cap_usd)
    return BreakerRunReceipt(
        arm="B4_CoJournaled_Persistent",
        scenario=scenario["scenario"],
        cap_usd=cap_usd,
        final_spend_usd=round(total_spend, 6),
        cap_overshoot_usd=round(overshoot, 6),
        cap_overshoot_pct=round((overshoot / cap_usd) * 100.0, 2),
        budget_bypassed=total_spend > cap_usd,
        crash_reset_events=crash_resets,
        turns_executed=int(final_state["turns_committed"]),
        tripped=tripped,
        trip_reason=trip_reason,
        loop_detected=loop_detected,
        turns_to_halt=int(final_state["turns_committed"]),
        expected_loop_present=expected_loop,
    )


def run_crash_loop_reset_drill(cap_usd: float = 0.50) -> dict[str, Any]:
    """Dedicated Q1 / Lab 1 stress test: 2 SIGKILL crashes at Turn 6 & Turn 9 during an infinite retry loop
    with subtle varying retry arguments (defeating naive identical-arg repeat checks so USD caps are directly tested!)."""
    # Construct deterministic 12-turn crash-loop scenario where each turn has slightly varied retry nonce
    # so spend reaches ~$0.42 before Turn 6 SIGKILL, then repeats after Turn 6 and Turn 9 SIGKILLs.
    turns = []
    for turn in range(1, 13):
        turns.append(
            {
                "turn": turn,
                "tool": "mcp_sync_billing",
                "args": {"tenant": "t-42", "attempt_nonce": turn},
                "uncached_input": 24000,
                "cache_read": 18000,
                "cache_creation": 0 if turn > 1 else 18000,
                "output": 450,
                "is_loop_turn": turn >= 4,
            }
        )
    scenario = {
        "scenario": "crash_loop_reset_double_sigkill",
        "cap_usd": cap_usd,
        "sigkill_turns": [6, 9],
        "turns": turns,
    }
    with tempfile.TemporaryDirectory(prefix="poc_crash_drill_") as tmp_str:
        db_path = Path(tmp_str) / "cojournaled_drill.db"
        b0 = _simulate_in_memory_breaker("B0_Unguarded", scenario, cap_usd=9999.0, max_repeats=999, disable_loop_guard=True)
        b1 = _simulate_in_memory_breaker("B1_AgentBudget_InMem", scenario, cap_usd=cap_usd, max_repeats=4, disable_loop_guard=True)
        b2 = _simulate_in_memory_breaker("B2_BudgetGuard_InMem", scenario, cap_usd=cap_usd, max_repeats=3, velocity_cap_usd_per_turn=0.18, disable_loop_guard=True)
        b3 = _simulate_node_b3_breaker(scenario, cap_usd=cap_usd)
        b4 = _simulate_cojournaled_b4(scenario, cap_usd=cap_usd, db_path=db_path, disable_loop_guard=True)

    return {
        "cap_usd": cap_usd,
        "sigkill_turns": [6, 9],
        "arms": {r.arm: r.__dict__ for r in (b0, b1, b2, b3, b4)},
    }


def run_breaker_benchmark(
    cap_usd: float = 0.50,
    scenario_filter: str | None = None,
    output_path: Path | None = None,
) -> dict[str, Any]:
    scenarios = load_pathological_scenarios()
    if scenario_filter and scenario_filter != "crash-loop-reset":
        scenarios = [s for s in scenarios if s["scenario"] == scenario_filter]

    receipts: list[BreakerRunReceipt] = []
    with tempfile.TemporaryDirectory(prefix="poc_breaker_") as tmp_str:
        db_path = Path(tmp_str) / "cojournaled_breakers.db"
        for sc in scenarios:
            sc_cap = cap_usd
            # B0: Unguarded
            r_b0 = _simulate_in_memory_breaker("B0_Unguarded", sc, cap_usd=9999.0, max_repeats=999, disable_loop_guard=True)
            # Re-score B0 against the true cap_usd for overshoot reporting
            b0_ov = max(0.0, r_b0.final_spend_usd - sc_cap)
            r_b0.cap_usd = sc_cap
            r_b0.cap_overshoot_usd = round(b0_ov, 6)
            r_b0.cap_overshoot_pct = round((b0_ov / sc_cap) * 100.0, 2)
            r_b0.budget_bypassed = r_b0.final_spend_usd > sc_cap
            receipts.append(r_b0)

            # B1: AgentBudget (in-memory, max_repeats=4, post-call reconciliation)
            receipts.append(_simulate_in_memory_breaker("B1_AgentBudget_InMem", sc, cap_usd=sc_cap, max_repeats=4))
            # B2: BudgetGuard (in-memory, max_repeats=3, velocity cap)
            receipts.append(
                _simulate_in_memory_breaker(
                    "B2_BudgetGuard_InMem", sc, cap_usd=sc_cap, max_repeats=3, velocity_cap_usd_per_turn=0.18
                )
            )
            # B3: @monetisebg/circuit-breaker (real Node.js v22 subprocesses)
            receipts.append(_simulate_node_b3_breaker(sc, cap_usd=sc_cap))
            # B4: Co-Journaled Persistent Breaker (SQLite WAL + pre-flight estimator)
            receipts.append(_simulate_cojournaled_b4(sc, cap_usd=sc_cap, db_path=db_path))

    crash_loop_drill = run_crash_loop_reset_drill(cap_usd=cap_usd)

    # Aggregate metrics per arm across all 4 pathological scenarios + crash-loop drill
    arm_order = [
        "B0_Unguarded",
        "B1_AgentBudget_InMem",
        "B2_BudgetGuard_InMem",
        "B3_MonetiseBG_Node",
        "B4_CoJournaled_Persistent",
    ]
    arm_summary: dict[str, Any] = {}
    for arm in arm_order:
        rows = [r for r in receipts if r.arm == arm]
        drill_row = crash_loop_drill["arms"][arm]
        # Combine 4 pathological traces + double-SIGKILL drill for bypass/overshoot statistics
        all_spends = [r.final_spend_usd for r in rows] + [drill_row["final_spend_usd"]]
        all_overshoots = [r.cap_overshoot_usd for r in rows] + [drill_row["cap_overshoot_usd"]]
        all_bypassed = [r.budget_bypassed for r in rows] + [drill_row["budget_bypassed"]]
        tp = sum(1 for r in rows if r.expected_loop_present and r.loop_detected)
        fp = sum(1 for r in rows if not r.expected_loop_present and r.loop_detected)
        fn = sum(1 for r in rows if r.expected_loop_present and not r.loop_detected)
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0

        arm_summary[arm] = {
            "avg_spend_usd": round(sum(all_spends) / max(1, len(all_spends)), 4),
            "max_spend_usd": round(max(all_spends), 4),
            "max_overshoot_usd": round(max(all_overshoots), 4),
            "max_overshoot_pct": round((max(all_overshoots) / cap_usd) * 100.0, 2),
            "crash_restart_budget_bypass_rate_pct": round((sum(1 for x in all_bypassed if x) / len(all_bypassed)) * 100.0, 1),
            "total_crash_reset_events": sum(r.crash_reset_events for r in rows) + int(drill_row["crash_reset_events"]),
            "loop_precision": round(precision, 3),
            "loop_recall": round(recall, 3),
            "avg_turns_to_halt": round(sum(r.turns_to_halt for r in rows) / max(1, len(rows)), 2),
            "double_sigkill_drill_spend_usd": drill_row["final_spend_usd"],
            "double_sigkill_drill_overshoot_pct": drill_row["cap_overshoot_pct"],
        }

    result = {
        "track": "Track B — Financial Circuit Breakers Under Context-Snowball Loops & SIGKILL",
        "mode": "replay",
        "api_cost_usd": 0.0,
        "cap_usd": cap_usd,
        "node_worker_runtime": subprocess.check_output(["node", "--version"], text=True).strip() if shutil.which("node") else "python-fallback",
        "crash_loop_reset_drill": crash_loop_drill,
        "arm_summary": arm_summary,
        "scenario_receipts": [r.__dict__ for r in receipts],
    }

    out_file = output_path or (OUTPUTS_DIR / "breaker_benchmark.json")
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Track B financial circuit-breaker benchmark.")
    parser.add_argument("--scenario", default=None, help="Optional scenario name or 'crash-loop-reset'")
    parser.add_argument("--cap-usd", type=float, default=0.50, help="Hard USD session cap (default: 0.50)")
    parser.add_argument("--mode", choices=["replay"], default="replay")
    parser.add_argument("--output", type=Path, default=OUTPUTS_DIR / "breaker_benchmark.json")
    args = parser.parse_args()

    res = run_breaker_benchmark(cap_usd=args.cap_usd, scenario_filter=args.scenario, output_path=args.output)
    print(f"[Track B] Saved {args.output} (Node worker={res['node_worker_runtime']}, cap=${args.cap_usd:.2f})")
    for arm, st in res["arm_summary"].items():
        print(
            f"  {arm:26s} | drill=${st['double_sigkill_drill_spend_usd']:6.4f} "
            f"(+{st['double_sigkill_drill_overshoot_pct']:5.1f}%) | "
            f"bypass={st['crash_restart_budget_bypass_rate_pct']:5.1f}% | "
            f"loop_R={st['loop_recall']:.2f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
