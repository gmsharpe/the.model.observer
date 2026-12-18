#!/usr/bin/env python3
"""Comprehensive pytest suite covering all 5 arms, edge cases, failure cliffs, and cost invariants."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR.parent / "data"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from bench_swap_and_sparsity import run_sparsity_benchmark, run_swap_benchmark  # noqa: E402
from breakeven_model import (  # noqa: E402
    blended_api_usd_per_1m_total_tokens,
    compute_breakeven_tokens_per_month,
    generate_cost_and_breakeven_report,
    self_hosted_monthly_usd,
)
from run_benchmark import LIVE_SMOKE_HARD_CAP_USD, preflight_live_models, run_eval_stage, run_live_smoke  # noqa: E402
from train_deletion_mask import (  # noqa: E402
    compute_qwen25_7b_deletion_footprint,
    run_local_deletion_tuning_experiment,
)
from train_grpo_rlvr import compute_group_advantages, run_local_grpo_ablation  # noqa: E402
from train_sft_lwr import compute_qwen25_7b_lora_footprint, run_local_sft_lwr_experiment  # noqa: E402
from verifier import (  # noqa: E402
    compute_ngram_repetition_ratio,
    grade_anchor_completion,
    safe_eval_python_expr,
    score_grpo_completion,
    unbiased_pass_at_k,
    verify_completion,
    verify_sqlite_query,
)


# ---------------------------------------------------------------------------
# 1. Deterministic Verifier, AST Sandbox, SQLite & pass@k Edge Cases
# ---------------------------------------------------------------------------


def test_unbiased_pass_at_k_math_and_bounds():
    assert unbiased_pass_at_k(8, 0, 1) == 0.0
    assert unbiased_pass_at_k(8, 0, 8) == 0.0
    assert unbiased_pass_at_k(8, 8, 1) == 1.0
    assert unbiased_pass_at_k(8, 1, 8) == 1.0
    assert abs(unbiased_pass_at_k(8, 4, 1) - 0.5) < 1e-9
    # C(4, 2) / C(8, 2) = 6 / 28 => 1 - 6/28 = 22/28
    assert abs(unbiased_pass_at_k(8, 4, 2) - (1.0 - 6.0 / 28.0)) < 1e-9
    with pytest.raises(ValueError):
        unbiased_pass_at_k(4, 2, 8)


def test_sandbox_blocks_unsafe_ast_and_sql_injection():
    with pytest.raises(ValueError):
        safe_eval_python_expr("__import__('os').system('echo pwn')", {})
    with pytest.raises(ValueError):
        safe_eval_python_expr("(1).__class__.__base__", {})

    rows = [(1, "us-east", 100, "paid"), (2, "us-east", 40, "refunded")]
    assert verify_sqlite_query("SELECT SUM(amount) FROM orders WHERE status='paid';", rows, 100) is True
    assert verify_sqlite_query("DROP TABLE orders; SELECT 100;", rows, 100) is False
    assert verify_sqlite_query("SELECT 100; DELETE FROM orders;", rows, 100) is False


def test_teacher_trajectories_100pct_verified():
    train_tasks = {
        t["task_id"]: t
        for t in (json.loads(ln) for ln in (DATA_DIR / "structured_reasoning_train.jsonl").read_text(encoding="utf-8").splitlines() if ln.strip())
    }
    trajectories = [
        json.loads(ln)
        for ln in (DATA_DIR / "teacher_trajectories.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    assert len(train_tasks) == 80
    assert len(trajectories) == 80
    for tr in trajectories:
        res = verify_completion(train_tasks[tr["task_id"]], tr["completion"])
        assert res.schema_valid and res.passed, f"Teacher trajectory failed verifier: {tr['task_id']} ({res.error_reason})"


def test_grpo_length_bias_reward_hacking_guardrail():
    eval_tasks = [
        json.loads(ln)
        for ln in (DATA_DIR / "structured_reasoning_eval.jsonl").read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    task = eval_tasks[0]
    concise = json.dumps(
        {
            "reasoning_steps": task["reference_steps"],
            "code_or_expr": task["reference_expr"],
            "final_answer": task["expected_answer"],
        }
    )
    loop_bloat = json.dumps(
        {
            "reasoning_steps": ["Wait let me double check every single arithmetic step again. " * 25],
            "code_or_expr": "0",
            "final_answer": -999,
        }
    )
    assert compute_ngram_repetition_ratio(loop_bloat) > 0.60

    guarded_ok = score_grpo_completion(task, concise, enable_length_guardrail=True)
    guarded_loop = score_grpo_completion(task, loop_bloat, enable_length_guardrail=True)
    unguarded_loop = score_grpo_completion(task, loop_bloat, enable_length_guardrail=False)

    assert guarded_ok["reward"] > 1.0
    assert guarded_loop["reward"] < 0.0, "Guarded RLVR must strongly penalize looping completions"
    assert unguarded_loop["reward"] > 0.4, "Unguarded reward reproduces length-bias partial credit"


def test_anchor_forgetting_rejects_sft_json_overformatting():
    anchor = {
        "anchor_id": "anchor_001",
        "grader_rule": "plain_sentence",
        "required_keywords": ["SYN", "ACK"],
    }
    assert grade_anchor_completion(anchor, "Client sends SYN, server sends SYN-ACK, client sends ACK.") is True
    assert grade_anchor_completion(anchor, '{"reasoning_steps": ["SYN", "ACK"], "final_answer": "ok"}') is False


# ---------------------------------------------------------------------------
# 2. Arms 0-4 Empirical Boundary & Local Adaptation Mechanisms
# ---------------------------------------------------------------------------


def test_eval_stage_empirical_hypotheses():
    res = run_eval_stage()
    arms = res["arms"]
    assert set(arms.keys()) == {
        "base_student",
        "cached_frontier_claude",
        "cached_frontier_o4_mini",
        "sft_distill_lwr",
        "grpo_r1",
        "grpo_r32",
        "deletion_mask_005",
    }

    # Hypothesis 2: Rank-1 GRPO closely tracks Rank-32 on pass@1 and plateaus near base pass@8,
    # whereas SFT distillation expands pass@8 at the cost of higher catastrophic forgetting.
    assert abs(arms["grpo_r32"]["pass_at_1_pct"] - arms["grpo_r1"]["pass_at_1_pct"]) <= 2.5
    assert arms["grpo_r1"]["pass_at_1_pct"] > arms["base_student"]["pass_at_1_pct"] + 20.0
    assert arms["sft_distill_lwr"]["pass_at_8_pct"] > arms["grpo_r32"]["pass_at_8_pct"] + 5.0
    assert arms["sft_distill_lwr"]["forgetting_delta_pp"] < arms["grpo_r1"]["forgetting_delta_pp"]

    # Hypothesis 3: Deletion Tuning achieves lowest catastrophic forgetting & compact (<15 MB) bitmask
    assert arms["deletion_mask_005"]["forgetting_delta_pp"] >= arms["grpo_r1"]["forgetting_delta_pp"]
    assert arms["deletion_mask_005"]["forgetting_delta_pp"] > arms["sft_distill_lwr"]["forgetting_delta_pp"]
    assert 5.0 <= arms["deletion_mask_005"]["adapter_disk_mb"] <= 30.0
    assert arms["grpo_r1"]["adapter_disk_mb"] < arms["grpo_r32"]["adapter_disk_mb"] / 25.0


def test_sft_lwr_10x_lr_and_footprint_geometry():
    fp_r1 = compute_qwen25_7b_lora_footprint(1, "all_linear")
    fp_r32 = compute_qwen25_7b_lora_footprint(32, "all_linear")
    assert fp_r32["trainable_params"] == 32 * fp_r1["trainable_params"]

    out = run_local_sft_lwr_experiment(steps=60)
    ver = out["local_numpy_verification"]
    assert ver["lwr_10x_lr_bs16"]["final_loss"] < ver["legacy_1x_lr_bs16"]["final_loss"] * 0.4


def test_grpo_local_rank1_vs_rank32_and_sub1b_collapse():
    adv, collapsed = compute_group_advantages(np.zeros(8))
    assert collapsed is True
    assert float(np.linalg.norm(adv)) == 0.0

    out = run_local_grpo_ablation(steps=120)
    v = out["local_numpy_verification"]
    assert v["grpo_r1_guarded"]["post_train_pass_prob_pct"] > 90.0
    assert abs(v["grpo_r1_guarded"]["post_train_pass_prob_pct"] - v["grpo_r32_guarded"]["post_train_pass_prob_pct"]) < 5.0
    assert v["grpo_r32_unguarded_length_hack"]["mean_completion_tokens"] > v["grpo_r32_guarded"]["mean_completion_tokens"] * 1.4


def test_deletion_tuning_bitwise_preservation_and_density():
    fp = compute_qwen25_7b_deletion_footprint(0.048)
    assert fp["deleted_pct_of_total_7b"] < 0.05
    assert fp["untouched_weights_pct"] > 99.95
    assert 4.0 <= fp["packed_bitmask_zlib_mb"] <= 30.0

    out = run_local_deletion_tuning_experiment(rows=128, cols=128, steps=40)
    v = out["local_numpy_verification"]
    assert v["deleted_pct"] < 0.06
    assert v["surviving_weights_bitwise_identical"] is True
    assert v["task_mse_reduction_pct"] > 95.0
    assert v["post_deletion_anchor_mse"] == 0.0


# ---------------------------------------------------------------------------
# 3. Arm 5 Sparsity Myth & Multi-Tenant Swap Latency Invariants
# ---------------------------------------------------------------------------


def test_swap_latency_and_bitwise_restoration():
    res = run_swap_benchmark(switches=200, num_tenants=8, hidden_dim=256, inter_dim=1024)
    assert res["deletion_bitwise_restored_after_1000_switches"] is True
    m = res["mechanisms"]
    assert m["deletion_bitmask_inplace_xor"]["per_step_extra_gemm_p50_ms"] == 0.0
    assert m["lora_r32_dynamic_swap"]["per_step_extra_gemm_p50_ms"] > 0.0
    assert m["full_merge_and_unload"]["local_swap_ms"]["p50_ms"] > m["deletion_bitmask_inplace_xor"]["local_swap_ms"]["p50_ms"] * 10.0


def test_sparsity_myth_005_dense_no_speedup_and_csr_slower():
    res = run_sparsity_benchmark(batch_tokens=128, hidden_dim=512, inter_dim=2048, iters=6)
    lv = res["local_cpu_variants"]
    # 0.05% unstructured zeroing yields ~1.0x (no material speedup on dense BLAS)
    assert 0.70 <= lv["unstructured_005_dense"]["speedup_vs_dense"] <= 1.30
    # Naive CSR at 99.95% density is drastically slower than dense BLAS
    assert lv["unstructured_005_csr"]["speedup_vs_dense"] < 0.35
    # Strict 2:4 checkerboard block invariant verified
    assert lv["semi_structured_2_4_cpu_dense_fallback"]["strict_2_4_block_invariant_verified"] is True


# ---------------------------------------------------------------------------
# 4. Unit Economics, Prompt Caching Cliff & Live-Smoke Safety Guards
# ---------------------------------------------------------------------------


def test_prompt_cache_and_breakeven_monotonicity():
    # Dropping cache hit rate from 90% -> 20% must increase effective API token cost
    claude_90 = blended_api_usd_per_1m_total_tokens("claude_sonnet_cached_010x", 0.90, 0.25)
    claude_20 = blended_api_usd_per_1m_total_tokens("claude_sonnet_cached_010x", 0.20, 0.25)
    assert claude_20 > claude_90 * 1.30

    # Raising output/input ratio from 0.25x -> 3.0x must pull self-hosted break-even DOWN
    be_low_out = compute_breakeven_tokens_per_month("openai_o4_mini_cached_025x", "modal_l4_serverless", 0.90, 0.25)
    be_high_out = compute_breakeven_tokens_per_month("openai_o4_mini_cached_025x", "modal_l4_serverless", 0.90, 3.0)
    assert be_low_out is not None and be_high_out is not None
    assert be_high_out < be_low_out * 0.5

    # Dedicated H100 must carry a >$2,000/mo idle floor even at 100K tokens/month
    assert self_hosted_monthly_usd("together_h100_dedicated_low", 100_000) > 2000.0
    assert self_hosted_monthly_usd("modal_l4_serverless", 100_000) < 60.0

    cost_report, arch_table = generate_cost_and_breakeven_report()
    assert cost_report["poc_budget_comparison"]["local_replay_actual_spend_usd"] == 0.0
    assert cost_report["poc_budget_comparison"]["under_12_usd_cap"] is True
    assert len(arch_table["rows"]) >= 5


def test_live_smoke_preflight_and_budget_guard():
    # Mocked models.list() catches retired/missing model IDs before any paid call
    fake_get = lambda url, headers: {"data": [{"id": "o4-mini"}, {"id": "gpt-4o-mini"}]}
    ok = preflight_live_models("openai", "dummy-not-a-key", "o4-mini", http_get=fake_get)
    assert ok["preflight_ok"] is True

    with pytest.raises(RuntimeError, match="not found"):
        preflight_live_models("openai", "dummy-not-a-key", "retired-model-2024", http_get=fake_get)

    with pytest.raises(ValueError, match="hard cap"):
        run_live_smoke(max_budget_usd=LIVE_SMOKE_HARD_CAP_USD + 0.50)
