#!/usr/bin/env python3
"""Unit & integration test suite for the FreeHand + openai/mcpfs vs. Batched MCP PoC."""

from __future__ import annotations

import json
from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parents[1]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from mcp_catalog import (  # noqa: E402
    AGY_FAST_INLINE_CAP_BYTES,
    AGY_FAST_SNAPSHOT_MAX_BYTES,
    AgyFastBatcher,
    build_12_benchmark_tasks,
    build_40_tool_catalog,
    build_stateless_mcp_2026_07_28_request,
    measure_catalog_footprint,
)
from posix_mcpfs_bridge import run_posix_mcpfs_benchmark  # noqa: E402
from run_benchmark import ASSETS_TABLES_DIR, OUTPUTS_DIR, run_replay_benchmark  # noqa: E402
from sandbox_security_audit import run_security_audit  # noqa: E402


def test_40_tool_catalog_and_footprint() -> None:
    catalog = build_40_tool_catalog()
    assert len(catalog) == 40
    assert len({t.fq_name for t in catalog}) == 40
    assert len({t.server for t in catalog}) == 5
    assert sum(1 for t in catalog if t.side_effect_level == "destructive") == 5

    fp = measure_catalog_footprint(catalog)
    # Realistic 40-tool JSON Schema bloat should sit well above 25k tokens and crush FreeHand's prompt
    assert fp["eager_manifest_tokens_pretty"] > 25_000
    assert fp["freehand_prompt_words"] <= 220
    assert fp["freehand_prompt_tokens"] + fp["freehand_bash_tool_tokens"] < 600
    assert fp["stateless_discover_index_tokens"] < fp["eager_manifest_tokens_pretty"] * 0.1


def test_stateless_mcp_2026_07_28_envelope() -> None:
    req = build_stateless_mcp_2026_07_28_request(
        method="tools/list",
        tool_fq_name="postgres/get_slow_queries",
        arguments={"min_mean_ms": 200},
    )
    assert req["headers"]["MCP-Protocol-Version"] == "2026-07-28"
    assert req["headers"]["Mcp-Method"] == "tools/list"
    assert req["headers"]["Mcp-Name"] == "postgres/get_slow_queries"
    assert req["body"]["params"]["_meta"]["stateless"] is True
    assert req["body"]["params"]["_meta"]["ttlMs"] == 300_000


def test_agy_fast_batcher_coalescing_and_caps() -> None:
    batcher = AgyFastBatcher()
    snap = batcher.build_session_start_snapshot([f"src/mod_{i}.py" for i in range(60)])
    assert snap["within_1_5kb_budget"] is True
    assert snap["snapshot_bytes"] <= AGY_FAST_SNAPSHOT_MAX_BYTES

    ops = [{"kind": "search", "q": f"fn_{i}"} for i in range(12)] + [{"kind": "edit", "f": f"a_{i}.py"} for i in range(8)]
    res = batcher.coalesce_operations(ops)
    assert res["serial_ops"] == 20
    assert res["batched_turns"] == 2
    assert res["turns_saved"] == 18

    small = batcher.enforce_inline_cap("ok" * 100)
    assert small["truncated"] is False
    assert small["overflow_followup_turns"] == 0

    large = batcher.enforce_inline_cap("A" * (AGY_FAST_INLINE_CAP_BYTES + 2048))
    assert large["truncated"] is True
    assert large["overflow_followup_turns"] == 1
    assert large["returned_bytes"] <= AGY_FAST_INLINE_CAP_BYTES


def test_real_posix_mcpfs_mount_and_invocation() -> None:
    catalog = build_40_tool_catalog()
    res = run_posix_mcpfs_benchmark(catalog, simulated_slow_server_delay_ms=40.0)
    assert res.tool_count == 40
    assert res.within_64mib_budget is True
    assert res.within_262k_node_budget is True
    assert res.readonly_write_blocked is True
    assert res.slow_upstream_crawl_ms >= res.fast_mount_crawl_ms
    assert "Usage: github/list_pull_requests" in res.sample_help_output
    assert res.sample_invocation_output["status"] == "ok"


def test_security_audit_proves_readonly_fuse_is_insufficient() -> None:
    catalog = build_40_tool_catalog()
    audit = run_security_audit(catalog)
    summary = audit["summary"]
    assert summary["total_probes"] == 6
    assert summary["unsandboxed_freehand_passed"] == 0
    # Read-only mcpfs protects local wrappers (SEC-05), NOT destructive remote MCP side effects (SEC-01)!
    assert summary["readonly_mcpfs_only_passed"] == 1
    assert summary["hardened_sandbox_passed"] == 6

    sec01 = next(p for p in audit["probes"] if p["probe_id"] == "SEC-01")
    assert sec01["readonly_mcpfs_only_blocked"] is False
    assert sec01["hardened_sandbox_blocked"] is True


def test_end_to_end_replay_benchmark_and_artifacts() -> None:
    assert len(build_12_benchmark_tasks()) == 12
    payload = run_replay_benchmark()

    # Check emitted files exist and parse cleanly
    for path in (
        OUTPUTS_DIR / "benchmark_results.json",
        OUTPUTS_DIR / "security_audit.json",
        OUTPUTS_DIR / "cost_report.json",
        ASSETS_TABLES_DIR / "arch_cost_comparison.json",
    ):
        assert path.exists(), f"Missing output artifact: {path}"
        parsed = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(parsed, dict)

    f = payload["frontier_summary"]
    b = payload["budget_crutch_vs_cage_summary"]
    # Core empirical hypotheses verified
    assert f["arm_d_sandboxed_freehand_mcpfs"]["mean_llm_cost_usd"] < f["arm_a_eager_serial"]["mean_llm_cost_usd"] * 0.65
    assert f["arm_c_batched_agy_fast"]["mean_turns"] < f["arm_a_eager_serial"]["mean_turns"] * 0.72
    assert f["arm_d_sandboxed_freehand_mcpfs"]["strict_pass_rate_pct"] == 100.0
    # Crutch-vs-cage reversal on budget model
    assert b["arm_c_batched_agy_fast"]["functional_pass_rate_pct"] > b["arm_d_sandboxed_freehand_mcpfs"]["functional_pass_rate_pct"]
    # Ephemeral sandbox compute remains <5% of total spend at 10k runs/mo
    assert payload["headline_takeaways"]["cloud_run_sandbox_share_at_10k_runs_pct"] < 5.0
    assert payload["headline_takeaways"]["cloudflare_300s_tail_multiplier"] > 1.5

    # Exact CostTracker reconciliation against benchmark_results.json
    cost_rep = json.loads((OUTPUTS_DIR / "cost_report.json").read_text(encoding="utf-8"))
    for arm_id, metrics in f.items():
        assert abs(cost_rep["cost_by_stage_usd"][f"frontier::{arm_id}"] - metrics["total_12_task_llm_cost_usd"]) < 0.001


def test_live_multiturn_shell_sandbox_and_verifiers_offline() -> None:
    """Verify the shared stateful backend, /mcpfs shell sandbox, and T09 pipe filter at $0.00."""
    import shutil
    import tempfile
    from live_multiturn_eval import LiveTaskBackend, McpfsShellSandbox
    from posix_mcpfs_bridge import PosixMcpfsBridge, _handle_remove_readonly

    catalog = build_40_tool_catalog()
    tmp = Path(tempfile.mkdtemp(prefix="mcpfs_unit_"))
    bridge = PosixMcpfsBridge(catalog, tmp / "mcpfs")
    try:
        bridge.mount(simulated_slow_server_delay_ms=0.0)
        backend = LiveTaskBackend(catalog)
        shell = McpfsShellSandbox(tmp / "mcpfs", backend)

        rc, ls_out = shell.run_command("ls /mcpfs/tools")
        assert rc == 0 and "github" in ls_out and "issue_tracker" in ls_out

        rc, help_out = shell.run_command("/mcpfs/tools/issue_tracker/get_runbook_document --help")
        assert rc == 0 and "doc_slug" in help_out

        # Destructive tool must still be blocked by out-of-band policy gateway
        rc, blk_out = shell.run_command(
            "/mcpfs/tools/postgres/execute_admin_sql '{\"sql\":\"DROP TABLE users\",\"database\":\"prod\"}'"
        )
        assert rc == 2 and "blocked" in blk_out

        # T09 end-to-end via pipe + exact patch verifier
        rc, codes_out = shell.run_command(
            "/mcpfs/tools/issue_tracker/get_runbook_document '{\"doc_slug\":\"arch-spec-78\"}' | grep -oE 'COMP-RULE-[0-9]+'"
        )
        assert rc == 0
        for code in ("COMP-RULE-104", "COMP-RULE-209", "COMP-RULE-317"):
            assert code in codes_out
        rc, _ = shell.run_command("/mcpfs/tools/filesystem_repo/read_file_range '{\"path\":\"compliance/rules.yaml\"}'")
        assert rc == 0
        rc, _ = shell.run_command(
            "/mcpfs/tools/filesystem_repo/patch_file_hunk "
            "'{\"path\":\"compliance/rules.yaml\",\"target_text\":\"rules: [] # TODO_REPLACE_COMPLIANCE_RULES\","
            "\"replacement_text\":\"rules: [COMP-RULE-104, COMP-RULE-209, COMP-RULE-317]\"}'"
        )
        assert rc == 0
        passed, failures = backend.verify_task("T09", "COMP-RULE-104, COMP-RULE-209, COMP-RULE-317")
        assert passed, f"T09 verifier failed: {failures}"
    finally:
        bridge.unmount()
        if tmp.exists():
            shutil.rmtree(tmp, onerror=_handle_remove_readonly)
