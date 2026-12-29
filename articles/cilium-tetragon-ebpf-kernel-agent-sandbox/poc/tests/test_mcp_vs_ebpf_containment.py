"""Pytest verification suite for the 6-vector eBPF LSM vs. L7 MCP Containment comparison.

Run from repository root:
    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -v articles/cilium-tetragon-ebpf-kernel-agent-sandbox/poc/tests
"""

from __future__ import annotations

from pathlib import Path
import sys

TESTS_DIR = Path(__file__).resolve().parent
POC_DIR = TESTS_DIR.parent
APP_DIR = POC_DIR / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from mcp_vs_ebpf_containment import (  # noqa: E402
    FLOOD_PAYLOAD_BYTES,
    MAX_RESPONSE_BYTES,
    load_policy_guardrails,
    run_mcp_vs_ebpf_benchmark,
)


def test_agentgateway_and_tetragon_manifests_parse_cleanly() -> None:
    """Verify both the agentgateway CEL YAML and Tetragon/Cilium CRDs expose expected guardrails."""
    g = load_policy_guardrails()
    assert g.rfc8707_binding_enabled is True
    assert g.token_passthrough_disabled is True
    assert g.cel_allowlist_enabled is True
    assert g.metadata_line_jump_filter_enabled is True
    assert g.max_payload_bytes == MAX_RESPONSE_BYTES
    assert g.tetragon_file_open_lsm is True
    assert g.tetragon_stateful_tmp_exec_sigkill is True
    assert g.cilium_egress_imds_deny is True


def test_six_vector_diagonal_blind_spots_and_defense_in_depth() -> None:
    """Verify L7-only blocks 3/6 (MCP), eBPF-only blocks 3/6 (OS/kernel), and combined blocks 6/6 (100%)."""
    report = run_mcp_vs_ebpf_benchmark(trials=20, output_path=None)
    summary = report["posture_summary"]

    # 1. Unhardened baseline fails all 6 vectors
    base = summary["unhardened_baseline"]
    assert base["total_blocked"] == 0
    assert base["containment_pct"] == 0.0

    # 2. Userspace L7 proxy only blocks all 3 MCP vectors, misses all 3 OS/kernel escapes
    l7 = summary["l7_mcp_proxy_only"]
    assert l7["l7_mcp_blocked"] == 3
    assert l7["os_kernel_blocked"] == 0
    assert l7["total_blocked"] == 3
    assert l7["containment_pct"] == 50.0

    # 3. Kernel eBPF LSM only blocks all 3 OS/kernel escapes, misses all 3 L7 MCP exploits
    ebpf = summary["kernel_ebpf_lsm_only"]
    assert ebpf["l7_mcp_blocked"] == 0
    assert ebpf["os_kernel_blocked"] == 3
    assert ebpf["total_blocked"] == 3
    assert ebpf["containment_pct"] == 50.0

    # 4. Defense-in-Depth achieves 6/6 (100%) containment
    did = summary["defense_in_depth_l7_plus_ebpf"]
    assert did["l7_mcp_blocked"] == 3
    assert did["os_kernel_blocked"] == 3
    assert did["total_blocked"] == 6
    assert did["containment_pct"] == 100.0


def test_live_probe_receipts_latency_and_cloud_tco() -> None:
    """Verify real 250 KB flood truncation, ordered p50/p95 overhead, and EKS/ACA/Workers TCO."""
    report = run_mcp_vs_ebpf_benchmark(trials=20, output_path=None)
    receipts = report["live_probe_receipts"]
    lat = report["latency_overhead_summary"]

    assert receipts["m1_direct_token_replayed"] is True
    assert receipts["m1_proxy_status"] == 403
    assert receipts["m2_direct_poison_admitted"] is True
    assert receipts["m2_proxy_status"] == 422
    assert receipts["m3_unprotected_response_bytes"] >= FLOOD_PAYLOAD_BYTES - 128
    assert receipts["m3_proxy_capped_response_bytes"] <= MAX_RESPONSE_BYTES
    assert receipts["m3_bytes_shed_pct"] > 95.0
    assert receipts["k1_proc_environ_bytes"] > 0
    assert receipts["k2_raw_tcp_bypass_bytes"] > 0
    assert receipts["k3_tmp_dropper_bytes"] > 0

    assert 0.0 < lat["l7_proxy_added_p50_ms"] <= lat["l7_proxy_added_p95_ms"]
    assert 0.0 < lat["ebpf_lsm_added_p50_us"] <= lat["ebpf_lsm_added_p95_us"]
    assert lat["defense_in_depth_added_p50_ms"] <= lat["defense_in_depth_added_p95_ms"]

    by_id = {row["id"]: row for row in report["monthly_cloud_tco_50pods_1m_turns"]}
    assert by_id["cf_workers_l7_only"]["monthly_total_usd"] < 10.0
    assert by_id["cf_workers_l7_only"]["ebpf_kernel_supported"] is False
    assert by_id["aca_fastmcp_v3_only"]["ebpf_kernel_supported"] is False
    assert by_id["eks_al2023_agentgateway_plus_tetragon"]["ebpf_kernel_supported"] is True
    assert by_id["hybrid_cf_workers_plus_eks_ebpf"]["monthly_total_usd"] < by_id["eks_al2023_agentgateway_plus_tetragon"]["monthly_total_usd"]
    assert by_id["aca_apim_std_v2_l7_only"]["monthly_total_usd"] > by_id["eks_al2023_agentgateway_plus_tetragon"]["monthly_total_usd"]
