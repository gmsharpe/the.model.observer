#!/usr/bin/env python3
"""Comprehensive pytest suite for durable-agents-financial-circuit-breakers PoC.

Run on Windows with:
  $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'; python -m pytest articles/durable-agents-financial-circuit-breakers/poc/app -q
"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile

import pytest

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from mock_mcp_server import (
    AmbiguousTimeoutError,
    MockMCPServer,
    WorkerSigkillError,
    deterministic_idempotency_key,
    load_fault_profiles,
)
from model_unit_economics import (
    build_unit_economics_report,
    cloudflare_workflows_monthly_usd,
    find_payload_crossover_kib,
    restate_monthly_usd,
    temporal_monthly_usd,
)
from run_benchmark import run_all
from run_breaker_bench import (
    CoJournaledBreakerStore,
    four_way_turn_cost_usd,
    run_breaker_benchmark,
    run_crash_loop_reset_drill,
)
from run_durable_bench import (
    PiDurableStore,
    restate_billed_actions,
    run_durable_benchmark,
)
from run_pruning_and_hooks import (
    ExactPrefixKVCache,
    compute_compaction_breakeven_turns,
    run_pre_tool_use_hook,
    run_pruning_and_hooks,
)


# ---------------------------------------------------------------------------
# Track A: Durable Execution, WAL+FULL, Operational Ambiguity, 64 KiB & O(N^2)
# ---------------------------------------------------------------------------
def test_sqlite_wal_and_full_synchronous_enforced():
    with tempfile.TemporaryDirectory() as tmp:
        store = PiDurableStore(Path(tmp) / "pi.db", wal_full=True)
        jm, sync = store.pragma_state()
        store.close()
        assert jm == "wal"
        assert sync == 2  # SQLite synchronous=FULL == 2


def test_operational_ambiguity_duplicates_without_idempotency_key():
    profiles = load_fault_profiles()
    timeout_fault = profiles["timeout_30s_ambiguous_commit"]
    with tempfile.TemporaryDirectory() as tmp:
        mcp = MockMCPServer(Path(tmp) / "mcp.db")
        # Attempt 1 commits remotely, then raises 30s ambiguous timeout
        with pytest.raises(AmbiguousTimeoutError) as exc_info:
            mcp.invoke_tool("wf-no-idem", 6, "mcp_post_ledger_settlement", {"amt": 100}, True, timeout_fault, None)
        assert exc_info.value.remote_committed is True

        # Naive blind retry without idempotency key commits a SECOND physical row
        res2 = mcp.invoke_tool("wf-no-idem", 6, "mcp_post_ledger_settlement", {"amt": 100}, True, timeout_fault, None)
        assert res2["deduplicated"] is False
        audit = mcp.audit_duplicates("wf-no-idem")
        assert audit["total_physical_commits"] == 2
        assert audit["duplicate_writes"] == 1

        # With deterministic idempotency key, retry is deduplicated to 0 duplicate writes
        key = deterministic_idempotency_key("wf-with-idem", 6, "mcp_post_ledger_settlement", {"amt": 100})
        with pytest.raises(AmbiguousTimeoutError):
            mcp.invoke_tool("wf-with-idem", 6, "mcp_post_ledger_settlement", {"amt": 100}, True, timeout_fault, key)
        res_dedup = mcp.invoke_tool("wf-with-idem", 6, "mcp_post_ledger_settlement", {"amt": 100}, True, timeout_fault, key)
        assert res_dedup["deduplicated"] is True
        audit_ok = mcp.audit_duplicates("wf-with-idem")
        assert audit_ok["total_physical_commits"] == 1
        assert audit_ok["duplicate_writes"] == 0
        mcp.close()


def test_pre_commit_sigkill_does_not_commit_remotely():
    profiles = load_fault_profiles()
    pre_fault = profiles["sigkill_turn6_pre_commit"]
    with tempfile.TemporaryDirectory() as tmp:
        mcp = MockMCPServer(Path(tmp) / "mcp.db")
        with pytest.raises(WorkerSigkillError) as exc_info:
            mcp.invoke_tool("wf-pre", 6, "mcp_post_ledger_settlement", {"amt": 50}, True, pre_fault, None)
        assert exc_info.value.remote_committed is False
        assert mcp.probe_postcondition("wf-pre", 6, "mcp_post_ledger_settlement")["committed"] is False
        mcp.close()


def test_track_a_pi_durable_halts_cleanly_while_auto_retry_duplicates_without_idem():
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "durable.json"
        res = run_durable_benchmark(runs_per_arm=5, output_path=out)
        assert res["sqlite_durability_verification"]["wal_full_verified"] is True
        assert res["dbos_determinism_trap_reproduced"] is True

        arms = res["arms"]
        # Pi Durable opt-in replay_safe=False halts cleanly -> 0% duplicate writes even without idempotency keys
        assert arms["A1_PiDurable"]["duplicate_writes_no_idempotency_pct"] == 0.0
        assert arms["A1_PiDurable"]["halted_cleanly_on_ambiguity_pct"] == 100.0
        # Auto-retrying engines (DBOS, Restate, Temporal) duplicate 100% without idempotency keys, 0% with them
        for auto_arm in ("A2_DBOS", "A3_Restate", "A4_Temporal"):
            assert arms[auto_arm]["duplicate_writes_no_idempotency_pct"] == 100.0
            assert arms[auto_arm]["duplicate_writes_with_idempotency_pct"] == 0.0
            assert arms[auto_arm]["tokens_saved_vs_stateless_pct"] > 20.0

        # Restate 64 KiB multiplier > 1x for inline contexts
        assert res["restate_64kib_metering"]["action_multiplier"] > 1.5
        # Temporal O(N^2) scaling crosses 2 MB single payload & 50 MB history cliffs on long horizons
        proj_200 = [r for r in res["temporal_history_scaling"]["horizon_projection"] if r["turns"] == 200][0]
        assert proj_200["exceeds_2mb_payload_limit"] is True
        assert proj_200["exceeds_50mb_history_limit"] is True


def test_restate_64kib_boundary_math():
    assert restate_billed_actions(1024) == 1
    assert restate_billed_actions(65536) == 1
    assert restate_billed_actions(65537) == 2
    assert restate_billed_actions(262144) == 4


# ---------------------------------------------------------------------------
# Track B: Crash-Loop Budget Reset vs Co-Journaled Persistent Breaker
# ---------------------------------------------------------------------------
def test_crash_loop_budget_reset_vs_cojournaled_persistence():
    drill = run_crash_loop_reset_drill(cap_usd=0.50)
    arms = drill["arms"]
    # In-memory Python & Node v22 breakers reset on Turn-6 & Turn-9 SIGKILLs and blow past $0.50!
    assert arms["B1_AgentBudget_InMem"]["final_spend_usd"] > 0.85
    assert arms["B1_AgentBudget_InMem"]["crash_reset_events"] == 2
    assert arms["B2_BudgetGuard_InMem"]["final_spend_usd"] > 0.85
    assert arms["B3_MonetiseBG_Node"]["final_spend_usd"] > 0.85
    assert arms["B3_MonetiseBG_Node"]["crash_reset_events"] == 2

    # Co-journaled persistent breaker with pre-flight estimator stays strictly <= $0.50 with 0 resets!
    assert arms["B4_CoJournaled_Persistent"]["final_spend_usd"] <= 0.50
    assert arms["B4_CoJournaled_Persistent"]["cap_overshoot_usd"] == 0.0
    assert arms["B4_CoJournaled_Persistent"]["crash_reset_events"] == 0
    assert arms["B4_CoJournaled_Persistent"]["budget_bypassed"] is False


def test_cojournaled_breaker_survives_connection_reopen():
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "ledger.db"
        s1 = CoJournaledBreakerStore(db)
        s1.init_session("sess-1")
        s1.commit_step_and_spend("sess-1", 1, 0.32, "sig-a", cap_usd=0.50)
        s1.close()

        # Simulate worker SIGKILL & respawn
        s2 = CoJournaledBreakerStore(db)
        allowed, reason = s2.preflight_check("sess-1", cap_usd=0.50, est_turn_usd=0.25, sig="sig-b")
        s2.close()
        assert allowed is False
        assert reason == "preflight_usd_cap_gate"


def test_track_b_full_benchmark_invariants():
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "breaker.json"
        res = run_breaker_benchmark(cap_usd=0.50, output_path=out)
        b4 = res["arm_summary"]["B4_CoJournaled_Persistent"]
        b1 = res["arm_summary"]["B1_AgentBudget_InMem"]
        assert b4["crash_restart_budget_bypass_rate_pct"] == 0.0
        assert b4["max_overshoot_usd"] == 0.0
        assert b4["loop_recall"] == 1.0
        assert b4["loop_precision"] == 1.0
        assert b1["crash_restart_budget_bypass_rate_pct"] > 0.0


# ---------------------------------------------------------------------------
# Track C: Prefix-Cache SHA-256 Invalidation, Breakeven, Hooks & OTel/ccusage
# ---------------------------------------------------------------------------
def test_exact_prefix_kv_cache_detects_mutation():
    kv = ExactPrefixKVCache()
    tools = [{"name": "read_file"}]
    sys_p = "system"
    msgs = [{"role": "user", "content": "turn 1"}]

    d1, hit1, _, r1, w1 = kv.evaluate_turn(tools, sys_p, msgs, 40_000, 1000)
    assert hit1 is False and r1 == 0 and w1 == 40_000

    # Identical prefix -> cache hit at 0.10x
    d2, hit2, _, r2, w2 = kv.evaluate_turn(tools, sys_p, msgs, 40_000, 2000)
    assert d2 == d1 and hit2 is True and r2 == 40_000 and w2 == 0

    # Mutating tools array -> cache miss + rewrite penalty
    d3, hit3, _, r3, w3 = kv.evaluate_turn(tools + [{"name": "new_tool"}], sys_p, msgs, 40_000, 2000)
    assert d3 != d1 and hit3 is False and r3 == 0 and w3 == 40_000


def test_compaction_breakeven_math_matches_formula():
    be = compute_compaction_breakeven_turns(40_000, 0.42, 1.25, 2.00, 0.10)
    # 5m TTL (1.25x): (23200*1.25 - 4000) / (40000*0.42*0.10) = 25000 / 1680 = 14.88 -> 15 turns
    assert be["breakeven_remaining_turns_5m_ttl_1_25x"] == 15
    # 1h TTL (2.00x): (23200*2.0 - 4000) / 1680 = 42400 / 1680 = 25.24 -> 26 turns
    assert be["breakeven_remaining_turns_1h_ttl_2_0x"] == 26


def test_pre_tool_use_hook_exit_code_2_gates():
    rc_test, _ = run_pre_tool_use_hook("patch_file", "test_cache_math.py", 0.05, 0.50, [])
    assert rc_test == 2
    rc_cap, _ = run_pre_tool_use_hook("patch_file", "cache_math.py", 0.50, 0.50, [])
    assert rc_cap == 2
    rc_loop, _ = run_pre_tool_use_hook(
        "patch_file", "cache_math.py", 0.10, 0.50, ["patch_file:cache_math.py", "patch_file:cache_math.py"]
    )
    assert rc_loop == 2
    rc_ok, _ = run_pre_tool_use_hook("patch_file", "cache_math.py", 0.10, 0.50, [])
    assert rc_ok == 0


def test_track_c_pruning_hooks_and_otel_ccusage_drift():
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "otel.json"
        res = run_pruning_and_hooks(mode="replay", output_path=out)
        pc = res["pruning_comparison"]
        c2 = pc["arms"]["C2_NaiveCompaction"]
        c3 = pc["arms"]["C3_PrefixSafeTailPruning"]
        # Prefix-safe tail pruning beats naive compaction in USD despite naive cutting 42% of early prefix!
        assert c3["total_cost_usd_5m_ttl"] < c2["total_cost_usd_5m_ttl"]
        assert c3["total_cost_usd_1h_ttl"] < c2["total_cost_usd_1h_ttl"]
        assert c3["post_warmup_cache_hit_rate_pct"] == 100.0
        assert c2["post_warmup_cache_hit_rate_pct"] < 100.0

        # Arm C4 pytest recovery across py_01..py_05 + sub-1% OTel vs ccusage drift
        c4 = res["c4_hooks_and_reconciliation"]
        assert c4["tasks_evaluated"] == 5
        assert c4["single_shot_pass_rate_pct"] == 0.0
        assert c4["multi_turn_hook_pass_rate_pct"] == 100.0
        assert c4["pre_tool_use_exit2_blocks_verified"] == 5
        assert c4["reconciliation"]["within_1pct_sla"] is True
        assert c4["reconciliation"]["usd_drift_pct"] < 0.01


# ---------------------------------------------------------------------------
# Unit Economics & Unified Entry Point Invariants
# ---------------------------------------------------------------------------
def test_unit_economics_crossover_and_cost_tracker_invariants():
    assert restate_monthly_usd(100_000, 12, 256.0) == pytest.approx(restate_monthly_usd(100_000, 12, 64.0) * 4.0)
    assert temporal_monthly_usd(1_000, 12, 128.0) >= 100.0  # $100/mo Essentials floor
    assert cloudflare_workflows_monthly_usd(1_000, 12, 128.0) < 10.0

    cross = find_payload_crossover_kib(runs_per_month=100_000, turns_per_run=12)
    # At 100k runs/mo (1.2M steps), Restate ($20/1M actions = $24/mo at 1x) already exceeds Cloudflare ($11/mo) at 16 KiB,
    # and crosses above DBOS Conductor Pro ($109/mo) at 320 KiB (5x action multiplier = $120/mo).
    assert cross["restate_crosses_above_cloudflare_at_kib"] == 16
    assert cross["restate_crosses_above_dbos_conductor_at_kib"] == 320
    row_256 = [r for r in cross["payload_sweep"] if r["payload_kib_per_turn"] == 256][0]
    assert row_256["restate_claim_check_savings_pct"] == 75.0

    with tempfile.TemporaryDirectory() as tmp:
        cost_p = Path(tmp) / "cost_report.json"
        arch_p = Path(tmp) / "arch_cost_comparison.json"
        rep = build_unit_economics_report(mode="replay", cost_report_path=cost_p, arch_table_path=arch_p)
        assert rep["total_api_cost_usd"] == 0.0
        assert cost_p.exists() and arch_p.exists()


def test_four_way_cost_accuracy():
    # 10k uncached ($0.03) + 100k read@0.10x ($0.03) + 40k write@1.25x ($0.15) + 2k out ($0.03) = $0.24
    assert four_way_turn_cost_usd(10_000, 100_000, 40_000, 2_000) == pytest.approx(0.24, rel=1e-6)


def test_unified_run_all_smoke():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_p = Path(tmp)
        res = run_all(
            mode="replay",
            runs_per_arm=3,
            cap_usd=0.50,
            outputs_dir=tmp_p / "outputs",
            arch_table_path=tmp_p / "arch_cost_comparison.json",
        )
        assert res["poc_actual_api_cost_usd"] == 0.0
        assert res["headline_metrics"]["track_b_cojournaled_b4_bypass_rate_pct"] == 0.0
        assert res["headline_metrics"]["track_c_c4_multi_turn_hook_pass_pct"] == 100.0
        assert (tmp_p / "outputs" / "benchmark_results.json").exists()
        assert (tmp_p / "arch_cost_comparison.json").exists()
