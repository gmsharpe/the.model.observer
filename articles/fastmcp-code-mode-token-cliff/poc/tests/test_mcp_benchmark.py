#!/usr/bin/env python3
"""Unit & Integration Verification Suite for `fastmcp-code-mode-prompt-caching-benchmark`."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any

import pytest

TESTS_DIR = Path(__file__).resolve().parent
POC_DIR = TESTS_DIR.parent
APP_DIR = POC_DIR / "app"
DATA_DIR = POC_DIR / "data"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from evaluators import (  # noqa: E402
    calibrate_rogan_gladen,
    evaluate_tier1_otel_and_sqlite,
    rogan_gladen_debiased_ci,
)
from mcp_estate import (  # noqa: E402
    BenchmarkTrialRunner,
    PrefixCacheState,
    StatelessEnterpriseMCPEstate,
    audit_sqlite_post_state,
)
from sandbox_executor import MontySandboxExecutor, SandboxConfig  # noqa: E402
from seed_fixtures import canonical_json, seed_all  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def ensure_seeded_fixtures() -> None:
    if not (DATA_DIR / "enterprise_seed.sqlite").exists():
        seed_all()


def _noop_dispatcher(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "data": {"echo_tool": tool, "args": args}}


def test_sandbox_blocks_imports_dunders_and_file_escape() -> None:
    os.environ["TEST_HOST_SECRET_TOKEN"] = "sensitive-host-only-secret"
    cfg = SandboxConfig(max_mem_mb=32, timeout_sec=2.0, max_recursion=30, max_stdio_tokens=400)
    malicious_scripts = [
        "import os\nresult = os.environ.get('TEST_HOST_SECRET_TOKEN')",
        "from pathlib import Path\nresult = Path('.').resolve()",
        "result = open('enterprise_seed.sqlite', 'rb').read(16)",
        "result = ().__class__.__bases__[0].__subclasses__()",
        "result = eval('2 + 2')",
        "result = getattr(dict, '__name__')",
    ]
    with MontySandboxExecutor(cfg) as sandbox:
        for bad_code in malicious_scripts:
            res = sandbox.execute(bad_code, tool_dispatcher=_noop_dispatcher)
            assert res.ok is False
            assert res.error_type == "SandboxSecurityError"


def test_sandbox_enforces_timeout_recursion_memory_and_stdio_cap() -> None:
    cfg = SandboxConfig(max_mem_mb=12, timeout_sec=0.35, max_recursion=25, max_stdio_tokens=200)
    with MontySandboxExecutor(cfg) as sandbox:
        # 1. Infinite loop timeout + clean worker recovery
        res_timeout = sandbox.execute("x = 0\nwhile True:\n    x += 1\n", tool_dispatcher=_noop_dispatcher)
        assert res_timeout.ok is False
        assert res_timeout.error_type in ("TimeoutError", "SandboxWorkerCrash")

        # Verify supervisor automatically recovers for subsequent valid scripts
        res_recover = sandbox.execute("result = {'sum': sum([1, 2, 3, 4])}", tool_dispatcher=_noop_dispatcher)
        assert res_recover.ok is True
        assert res_recover.return_value == {"sum": 10}

        # 2. Recursion limit enforcement
        res_rec = sandbox.execute("def boom(n):\n    return boom(n + 1)\nresult = boom(0)\n", tool_dispatcher=_noop_dispatcher)
        assert res_rec.ok is False
        assert res_rec.error_type == "RecursionError"

        # 3. Memory ceiling enforcement (>12 MB distinct dynamic heap allocations; avoids CPython compile-time constant folding)
        res_mem = sandbox.execute("buf = [str(i) * 1024 for i in range(18000)]\nresult = len(buf)\n", tool_dispatcher=_noop_dispatcher)
        assert res_mem.ok is False
        assert res_mem.error_type in ("MemoryError", "SandboxWorkerCrash")

        # 4. Deterministic stdout token truncation
        res_print = sandbox.execute("print('row_payload_record_' * 600)\nresult = {'ok': True}\n", tool_dispatcher=_noop_dispatcher)
        assert res_print.ok is True
        assert res_print.truncated_stdio is True
        assert "TRUNCATED_AT_200_TOKEN_SANDBOX_CAP" in res_print.stdout


def test_prefix_cache_digest_stability_and_mid_prompt_cache_bust() -> None:
    cat_25 = json.loads((DATA_DIR / "tool_catalogs" / "catalog_25.json").read_text(encoding="utf-8"))
    tools = cat_25["tools"]
    # Verify strict lexicographical `(server, tool_name)` sort order
    pairs = [(t["server"], t["tool_name"]) for t in tools]
    assert pairs == sorted(pairs)

    recomputed_sha = hashlib.sha256(canonical_json(tools).encode("utf-8")).hexdigest()
    assert recomputed_sha == cat_25["prefix_sha256"]

    tasks = [json.loads(ln) for ln in (DATA_DIR / "golden_tasks_120.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    sample_task = tasks[0]

    estate = StatelessEnterpriseMCPEstate(DATA_DIR / "enterprise_seed.sqlite")
    try:
        # Confirm stateless Streamable-HTTP ASGI app instantiation succeeds across all 4 servers
        asgi_apps = estate.build_stateless_asgi_apps()
        assert set(asgi_apps.keys()) == {"analytics_sql", "billing", "crm", "ticketing"}

        with MontySandboxExecutor() as sandbox:
            runner = BenchmarkTrialRunner(estate=estate, sandbox=sandbox)

            out_a = runner.run_single_trial(sample_task, cat_25, "arch_a_pinned_mcp", "claude-sonnet", 0.0, 0, PrefixCacheState())
            assert len(set(out_a.prefix_digests)) == 1
            assert out_a.turns[0].cache_write_tokens > 0
            assert all(t.cache_read_tokens > 0 and t.cache_write_tokens == 0 for t in out_a.turns[1:])

            out_b1 = runner.run_single_trial(sample_task, cat_25, "arch_b1_naive_discovery", "claude-sonnet", 0.0, 0, PrefixCacheState())
            # Mid-prompt splicing mutates the prefix hash across post-discovery turns, triggering repeated 1.25x cache writes!
            assert len(set(out_b1.prefix_digests)) >= 2
            cache_write_turns_b1 = [t for t in out_b1.turns if t.cache_write_tokens > 0]
            assert len(cache_write_turns_b1) >= 2

            out_b2 = runner.run_single_trial(sample_task, cat_25, "arch_b2_tail_discovery", "claude-sonnet", 0.0, 0, PrefixCacheState())
            # Tail-append preserves the static prefix hash across all turns!
            assert len(set(out_b2.prefix_digests)) == 1
    finally:
        estate.close()


def test_duplicate_non_idempotent_mutation_caught_and_hardened_prelude_recovers() -> None:
    tasks = [json.loads(ln) for ln in (DATA_DIR / "golden_tasks_120.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip()]
    task_l = tasks[0]
    gt = task_l["ground_truth"]

    estate = StatelessEnterpriseMCPEstate(DATA_DIR / "enterprise_seed.sqlite")
    try:
        # Case 1: Raw un-keyed whole-script retry after HTTP 429 on ticket update double-applies credit memo
        conn_raw = estate.clone_trial_db()
        calls_seen = {"tkt_update": 0}

        def raw_faulty_dispatcher(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
            if tool_name == "ticketing__update_ticket_resolution":
                calls_seen["tkt_update"] += 1
                if calls_seen["tkt_update"] == 1:
                    return {"ok": False, "error_code": "HTTP_429", "error": "429 Rate Limit"}
            data = estate.execute_domain_sql(conn_raw, tool_name, args)
            return {"ok": True, "data": data}

        raw_script = f"""
call_tool("billing__issue_credit_memo", {{"invoice_id": "{gt['invoice_id']}", "credit_usd": {gt['expected_credit_usd']}, "reason": "SLA"}})
call_tool("ticketing__update_ticket_resolution", {{"ticket_id": "{gt['ticket_id']}", "new_status": "{gt['expected_ticket_status']}", "resolution_note": "Done"}})
result = {{"ok": True}}
"""
        with MontySandboxExecutor() as sandbox:
            attempt_1 = sandbox.execute(raw_script, tool_dispatcher=raw_faulty_dispatcher, inject_backoff_prelude=False)
            assert attempt_1.ok is False  # Failed on step 2 after mutating step 1!
            attempt_2 = sandbox.execute(raw_script, tool_dispatcher=raw_faulty_dispatcher, inject_backoff_prelude=False)
            assert attempt_2.ok is True  # Retry succeeded superficially, but double-credited the invoice!

        audit_raw = audit_sqlite_post_state(conn_raw, task_l)
        conn_raw.close()
        assert audit_raw["duplicate_unkeyed_writes"] == 1
        assert audit_raw["credit_match"] is False
        assert audit_raw["state_verified"] is False

        # Case 2: Hardened `Arch C+` prelude (`call_with_backoff` + deterministic idempotency_key) recovers with 0 duplicate writes
        conn_hard = estate.clone_trial_db()
        calls_seen_hard = {"tkt_update": 0}

        def hard_faulty_dispatcher(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
            if tool_name == "ticketing__update_ticket_resolution":
                calls_seen_hard["tkt_update"] += 1
                if calls_seen_hard["tkt_update"] == 1:
                    return {"ok": False, "error_code": "HTTP_429", "error": "429 Rate Limit"}
            data = estate.execute_domain_sql(conn_hard, tool_name, args)
            return {"ok": True, "data": data}

        hardened_script = f"""
call_with_backoff(
    "billing__issue_credit_memo",
    {{"invoice_id": "{gt['invoice_id']}", "credit_usd": {gt['expected_credit_usd']}, "reason": "SLA"}},
    idempotency_key="idem-1",
)
call_with_backoff(
    "ticketing__update_ticket_resolution",
    {{"ticket_id": "{gt['ticket_id']}", "new_status": "{gt['expected_ticket_status']}", "resolution_note": "Done"}},
    idempotency_key="idem-2",
)
result = {{"ok": True}}
"""
        with MontySandboxExecutor() as sandbox:
            res_hard = sandbox.execute(hardened_script, tool_dispatcher=hard_faulty_dispatcher, inject_backoff_prelude=True)
            assert res_hard.ok is True

        audit_hard = audit_sqlite_post_state(conn_hard, task_l)
        conn_hard.close()
        assert audit_hard["duplicate_unkeyed_writes"] == 0
        assert audit_hard["credit_match"] is True
        assert audit_hard["state_verified"] is True
    finally:
        estate.close()


def test_rogan_gladen_estimator_and_calibration_gate() -> None:
    # Exact closed-form check: true theta = 0.80, q1 = 0.90 (36/40), q0 = 0.85 (34/40) -> observed p_hat = 0.75 (75/100)
    cal_pos = [1] * 36 + [0] * 4
    cal_neg = [1] * 34 + [0] * 6
    raw_eval = [1] * 75 + [0] * 25
    rg = rogan_gladen_debiased_ci(raw_eval, cal_pos, cal_neg, n_boot=1000, seed=20261208)
    assert rg["raw_judge_p"] == 0.75
    assert abs(rg["rogan_gladen_theta"] - 0.80) < 1e-6
    assert rg["ci_95"][0] < 0.80 < rg["ci_95"][1]

    # Boundary clipping check [0, 1]
    rg_high = rogan_gladen_debiased_ci([1] * 98 + [0] * 2, cal_pos, cal_neg, n_boot=500, seed=42)
    assert 0.0 <= rg_high["rogan_gladen_theta"] <= 1.0
    rg_low = rogan_gladen_debiased_ci([1] * 2 + [0] * 98, cal_pos, cal_neg, n_boot=500, seed=42)
    assert 0.0 <= rg_low["rogan_gladen_theta"] <= 1.0

    # Human calibration dataset gate (`J >= 0.55`)
    cal_report = calibrate_rogan_gladen(DATA_DIR / "human_gold_calibration_80.jsonl", n_boot=1000, seed=20261208)
    assert cal_report["n_total"] == 80
    assert cal_report["youden_j"] >= 0.55
    assert cal_report["passes_j_055_gate"] is True
