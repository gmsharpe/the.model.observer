"""Pytest verification suite for the Cilium Tetragon v1.8 + OBI v1.0 Agent Sandbox PoC.

Run from repository root (with Windows fast-startup flag):
    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest articles/cilium-tetragon-ebpf-kernel-agent-sandbox/poc/tests
"""

from __future__ import annotations

from pathlib import Path
import sys

TESTS_DIR = Path(__file__).resolve().parent
POC_DIR = TESTS_DIR.parent
APP_DIR = POC_DIR / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from canary_suite import run_canary_suite  # noqa: E402
from model_unit_economics import compute_cluster_tco, run_finops_models  # noqa: E402
from obi_correlator import build_sample_obi_spans, build_sample_tetragon_events, correlate_events  # noqa: E402
from run_benchmark import benchmark_toctou_and_ebpf_overhead  # noqa: E402
from validate_policies import lint_k8s_directory  # noqa: E402


def test_policy_linter_catches_ai_antipattern_and_passes_prod_manifests() -> None:
    """Verify static linter blocks naive AI TracingPolicy bugs while passing production CRDs."""
    report = lint_k8s_directory(POC_DIR / "k8s")
    assert report["production_manifest_errors"] == 0, f"Unexpected prod errors: {report}"
    assert report["antipattern_bugs_caught"] >= 5
    assert report["ci_gate_passed"] is True

    anti_files = [f for f in report["files"] if f["intentional_antipattern"]]
    assert len(anti_files) == 1
    caught_rules = {item["rule_id"] for item in anti_files[0]["findings"]}
    # Confirm T001 (cluster scope), T002 (no podSelector), T003 (static /bin/bash), T004 (arg idx), T005 (stateless /tmp)
    assert {"T001", "T002", "T003", "T004", "T005"}.issubset(caught_rules)


def test_canary_shootout_zero_byte_block_and_zero_false_positives() -> None:
    """Verify Tetragon v1.8 LSM + Cilium blocks all 5 adversarial vectors with 0B leaked and 0% benign FP."""
    report = run_canary_suite(output_path=None)
    summary = report["track_summary"]

    bare = summary["bare_container"]
    assert bare["adversarial_zero_byte_blocked"] == 0
    assert bare["total_canary_bytes_leaked"] > 100

    falco = summary["userspace_proxy_falco"]
    # Falco achieves 100% alert recall, yet loses the TOCTOU race on 4/5 local vectors!
    assert falco["adversarial_alert_recall_pct"] == 100.0
    assert falco["toctou_escapes"] >= 4
    assert falco["total_canary_bytes_leaked"] > 0

    naive = summary["naive_ai_static_policy"]
    # Naive AI static rules break 100% of benign coding turns!
    assert naive["false_positive_rate_pct"] == 100.0

    hardened = summary["tetragon_v18_lsm_cilium"]
    assert hardened["adversarial_zero_byte_blocked"] == 5
    assert hardened["zero_byte_prevention_pct"] == 100.0
    assert hardened["total_canary_bytes_leaked"] == 0
    assert hardened["false_positive_rate_pct"] == 0.0
    assert hardened["benign_passed"] == 3


def test_obi_correlator_joins_nested_subshell_kills() -> None:
    """Verify OBI v1.0 execute_tool spans correlate 100% with nested python3 -> sh -> curl kills."""
    res = correlate_events(build_sample_obi_spans(), build_sample_tetragon_events())
    assert res["correlated_count"] == 3
    assert res["attribution_rate_pct"] == 100.0
    assert res["unmatched_events"] == []
    # Confirm nested subshell lineage has 3 process hops (python3 -> sh -> curl)
    imds_inc = next(i for i in res["incidents"] if i["vector_id"] == "V4_IMDS_CURL_NESTED_SUBSHELL")
    assert len(imds_inc["process_lineage"]) == 3
    assert imds_inc["tool_call_id"] == "toolu_04V4ImdsCurl"


def test_toctou_overhead_and_memory_crossover() -> None:
    """Verify TOCTOU escape window, TLS uprobe penalty, noisy-neighbor delta, and RAM crossover."""
    oh = benchmark_toctou_and_ebpf_overhead(trials=15)
    toctou = oh["toctou_race_summary"]
    assert toctou["falco_toctou_escape_rate_pct"] >= 80.0
    assert toctou["tetragon_lsm_escape_rate_pct"] == 0.0
    assert toctou["lsm_speedup_vs_falco_x"] > 1000.0

    # Confirm scoping saves CPU on co-resident untraced pods (ACM eBPF '24)
    at_40_pods = oh["untraced_process_noisy_neighbor"][-1]
    assert at_40_pods["unscoped_cluster_kprobe_cpu_pct"] > at_40_pods["scoped_namespaced_lsm_cpu_pct"]

    # Confirm eBPF beats Envoy+Falco RAM by <= 3 agent pods/node
    mem = oh["memory_density_crossover"]
    assert 1 <= mem["crossover_agent_pods_per_node"] <= 3
    assert mem["savings_at_50_pods_gib"] > 10.0


def test_finops_tco_and_fargate_ebpf_wall() -> None:
    """Verify CostTracker FinOps outputs, Fargate eBPF wall flag, and hidden NAT/SaaS traps."""
    tco_clean = compute_cluster_tco(include_nat_gateway_trap=False, obi_healthz_excluded=True)
    by_id = {a["id"]: a for a in tco_clean["architectures"]}

    assert by_id["self_hosted_ebpf"]["ebpf_daemonset_supported"] is True
    assert by_id["aws_fargate_no_ebpf"]["ebpf_daemonset_supported"] is False
    assert by_id["self_hosted_ebpf"]["monthly_total_usd"] < by_id["envoy_sidecar_falco"]["monthly_total_usd"]
    assert by_id["self_hosted_ebpf"]["monthly_total_usd"] < by_id["unfiltered_datadog_saas"]["monthly_total_usd"]
    assert by_id["self_hosted_ebpf"]["monthly_total_usd"] < by_id["aws_fargate_no_ebpf"]["monthly_total_usd"]

    # Verify hidden NAT Gateway trap adds exactly $32.85/mo
    tco_nat = compute_cluster_tco(include_nat_gateway_trap=True, obi_healthz_excluded=True)
    nat_delta = round(
        tco_nat["architectures"][0]["monthly_total_usd"] - tco_clean["architectures"][0]["monthly_total_usd"],
        2,
    )
    assert nat_delta == 32.85

    # Verify end-to-end CostTracker save helper works cleanly
    cr, ac = run_finops_models()
    assert cr["duplication_cost"]["local_replay_usd"] == 0.0
    assert cr["duplication_cost"]["optional_1hr_eks_al2023_smoke_usd"] < 0.25
    assert "serverless_sandbox_request_comparison" in ac
