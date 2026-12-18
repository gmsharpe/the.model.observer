"""Unit tests verifying deterministic invariants for Audit 1 (Netflix 3-layer GenAI stack)."""

from __future__ import annotations

from netflix_stack_audit import (
    simulate_genai_capture_pipeline,
    simulate_inference_topology_crossover,
    simulate_sandbox_policy_friction,
)


def test_layer1_platform_mitm_cuts_interrupts_and_computes_breakeven() -> None:
    res = simulate_sandbox_policy_friction()
    by_name = {s["strategy"]: s for s in res["strategies"]}
    assert by_name["netflix_platform_mitm_blocklist"]["interrupts_per_session"] < (
        by_name["per_owner_learn_deny_by_default"]["interrupts_per_session"] * 0.1
    )
    assert by_name["netflix_platform_mitm_blocklist"]["high_risk_escapes_blocked_pct"] > (
        by_name["per_owner_learn_deny_by_default"]["high_risk_escapes_blocked_pct"]
    )
    assert 400 <= res["breakeven_developer_seats"] <= 500


def test_layer2_shared_byte_budget_prevents_ooms_and_offloads_multimodal() -> None:
    res = simulate_genai_capture_pipeline()
    by_mode = {m["mode"]: m for m in res["burst_stress_test"]}
    assert by_mode["on_host_per_stream"]["node_oom_events"] > 0
    assert by_mode["off_host_shared_budget"]["node_oom_events"] == 0
    assert by_mode["off_host_shared_budget"]["uri_content_part_offloads"] > 0


def test_layer3_remote_cpu_tax_vs_gpu_pool_savings() -> None:
    res = simulate_inference_topology_crossover()
    cpu_130 = next(x for x in res["cpu_dnn_crossover"] if x["rps"] == 130)
    assert cpu_130["winner"] == "colocated"
    assert cpu_130["remote_delta_pct"] > 15.0
    gpu_24 = next(x for x in res["gpu_llm_crossover"] if x["workflow_pods"] == 24)
    assert gpu_24["savings_pct"] > 60.0
