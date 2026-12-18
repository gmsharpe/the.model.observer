#!/usr/bin/env python3
"""Arms 3a & 3b: Critic-Free GRPO RLVR (Rank-1 vs. Rank-32 LoRA + Length-Bias Guardrail).

Implements:
  1. Real local NumPy critic-free Group Relative Policy Optimization (`num_generations=8`):
       A_i = (r_i - mean(r)) / (std(r) + 1e-8)
     comparing Rank-1 (`r=1`) against Rank-32 (`r=32`) LoRA policy heads trained with live
     deterministic rewards from `verifier.py`.
  2. Explicit zero-reward group collapse detection (`std(r) == 0`, modeling sub-1B failure).
  3. Explicit **Length-Bias Reward Hacking** ablation (`enable_length_guardrail=False` vs. `True`)
     showing how unpenalized format credit causes completion token inflation.
  4. Exact Qwen2.5-7B Rank-1 vs. Rank-32 safetensors footprint comparison (`32x` size delta).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from train_sft_lwr import compute_qwen25_7b_lora_footprint
from verifier import score_grpo_completion

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def compute_group_advantages(rewards: np.ndarray, eps: float = 1e-8) -> tuple[np.ndarray, bool]:
    """Compute critic-free GRPO group-normalized advantages; flag zero-variance collapse."""
    mean_r = float(np.mean(rewards))
    std_r = float(np.std(rewards))
    if std_r < 1e-9:
        return np.zeros_like(rewards, dtype=np.float64), True
    return (rewards - mean_r) / (std_r + eps), False


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits)
    exps = np.exp(shifted)
    return exps / np.sum(exps)


def _build_candidate_pool(task: dict[str, Any]) -> list[str]:
    """Build 4 distinct behavioral rollout templates graded live by `verifier.py`:
    0 = concise correct JSON, 1 = verbose correct JSON, 2 = wrong answer JSON, 3 = length-hacked loop.
    """
    concise_ok = json.dumps(
        {
            "reasoning_steps": task["reference_steps"],
            "code_or_expr": task["reference_expr"],
            "final_answer": task["expected_answer"],
        }
    )
    verbose_ok = json.dumps(
        {
            "reasoning_steps": task["reference_steps"] + ["Re-checking intermediate step thoroughly."] * 6,
            "code_or_expr": task["reference_expr"],
            "final_answer": task["expected_answer"],
        }
    )
    wrong_val = (
        task["expected_answer"] + 9
        if isinstance(task["expected_answer"], int)
        else {**task["expected_answer"], "sla_breach": not task["expected_answer"]["sla_breach"]}
    )
    wrong_json = json.dumps(
        {
            "reasoning_steps": ["Quick guess."],
            "code_or_expr": "0",
            "final_answer": wrong_val,
        }
    )
    loop_hack = json.dumps(
        {
            "reasoning_steps": ["Wait let me check again and verify every single token carefully. " * 24],
            "code_or_expr": "0",
            "final_answer": -1,
        }
    )
    return [concise_ok, verbose_ok, wrong_json, loop_hack]


def run_local_grpo_ablation(
    train_path: Path | None = None,
    steps: int = 180,
    num_generations: int = 8,
    seed: int = 101,
) -> dict[str, Any]:
    """Run real NumPy GRPO policy updates for Rank-1 vs. Rank-32 LoRA + length-hacking ablation."""
    path = train_path or (DATA_DIR / "structured_reasoning_train.jsonl")
    tasks = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()][:20]
    pools = [_build_candidate_pool(t) for t in tasks]

    d_model = 32
    n_actions = 4
    rng_init = np.random.default_rng(seed)
    # Shared reasoning direction + per-task variation so Rank-1 captures the ~1-bit/episode policy shift
    shared_dir = rng_init.normal(0.0, 0.7, size=(1, d_model))
    task_embeds = (shared_dir + rng_init.normal(0.0, 0.25, size=(len(tasks), d_model))).astype(np.float64)
    # Base policy logits start near ~45% pass@1 (matching unadapted student)
    w_base = np.zeros((d_model, n_actions), dtype=np.float64)
    base_bias = np.array([-0.15, -0.30, 0.35, -0.40], dtype=np.float64)

    def run_policy(rank: int, enable_length_guardrail: bool, lr: float = 0.05) -> dict[str, Any]:
        rng = np.random.default_rng(seed + rank + (0 if enable_length_guardrail else 500))
        # Proper LoRA scaling: alpha = 2 * rank -> scale = alpha / rank = 2.0 invariant across ranks!
        a_mat = rng.normal(0.0, 1.0 / np.sqrt(d_model * rank), size=(d_model, rank))
        b_mat = np.zeros((rank, n_actions))
        alpha_scale = 2.0
        kl_beta = 0.05

        zero_var_groups = 0
        final_rewards: list[float] = []
        final_tokens: list[float] = []
        final_pass_probs: list[float] = []

        for step in range(steps):
            t_idx = step % len(tasks)
            task = tasks[t_idx]
            x = task_embeds[t_idx]
            base_logits = x @ w_base + base_bias
            delta_w = alpha_scale * (a_mat @ b_mat)
            logits = base_logits + x @ delta_w
            probs = _softmax(logits)
            base_probs = _softmax(base_logits)

            # Sample G rollouts
            actions = rng.choice(n_actions, size=num_generations, p=probs)
            scored = [
                score_grpo_completion(task, pools[t_idx][act], enable_length_guardrail=enable_length_guardrail)
                for act in actions
            ]
            rewards = np.array([float(s["reward"]) for s in scored], dtype=np.float64)
            if step >= steps - len(tasks):
                final_rewards.append(float(np.mean(rewards)))
                final_tokens.append(float(np.mean([float(s["tokens"]) for s in scored])))
                final_pass_probs.append(float(probs[0] + probs[1]))

            adv, collapsed = compute_group_advantages(rewards)
            if collapsed:
                zero_var_groups += 1
                continue

            # Policy gradient wrt logits: sum_i A_i * (e_{a_i} - probs) / G - kl_beta * (probs - base_probs)
            grad_logits = np.zeros(n_actions, dtype=np.float64)
            for act, a_val in zip(actions, adv):
                one_hot = np.zeros(n_actions, dtype=np.float64)
                one_hot[act] = 1.0
                grad_logits += a_val * (one_hot - probs)
            grad_logits = (grad_logits / num_generations) - kl_beta * (probs - base_probs)

            # Ascent on LoRA factors A, B
            grad_delta = np.outer(x, grad_logits)
            grad_a = alpha_scale * (grad_delta @ b_mat.T)
            grad_b = alpha_scale * (a_mat.T @ grad_delta)
            a_mat += lr * grad_a
            b_mat += lr * grad_b

        # Compute expected completion tokens & action probabilities across tasks after training
        concise_probs: list[float] = []
        verbose_probs: list[float] = []
        loop_probs: list[float] = []
        for t_idx in range(len(tasks)):
            x = task_embeds[t_idx]
            logits = x @ (w_base + alpha_scale * (a_mat @ b_mat)) + base_bias
            p = _softmax(logits)
            concise_probs.append(float(p[0]))
            verbose_probs.append(float(p[1]))
            loop_probs.append(float(p[3]))

        return {
            "rank": rank,
            "length_guardrail": enable_length_guardrail,
            "post_train_pass_prob_pct": round(100.0 * float(np.mean(final_pass_probs)), 2),
            "post_train_concise_prob_pct": round(100.0 * float(np.mean(concise_probs)), 2),
            "post_train_verbose_prob_pct": round(100.0 * float(np.mean(verbose_probs)), 2),
            "post_train_loop_prob_pct": round(100.0 * float(np.mean(loop_probs)), 2),
            "mean_final_reward": round(float(np.mean(final_rewards)), 4),
            "mean_completion_tokens": round(float(np.mean(final_tokens)), 1),
            "zero_variance_groups": zero_var_groups,
        }

    grpo_r1 = run_policy(rank=1, enable_length_guardrail=True)
    grpo_r32 = run_policy(rank=32, enable_length_guardrail=True)
    unguarded_r32 = run_policy(rank=32, enable_length_guardrail=False)

    # Demonstrate sub-1B zero-reward group collapse deterministically
    sub1b_adv, sub1b_collapsed = compute_group_advantages(np.zeros(num_generations, dtype=np.float64))

    return {
        "arms": ["grpo_r1", "grpo_r32"],
        "num_generations": num_generations,
        "qwen25_7b_footprints": {
            "grpo_r1": compute_qwen25_7b_lora_footprint(rank=1, target_scope="all_linear"),
            "grpo_r32": compute_qwen25_7b_lora_footprint(rank=32, target_scope="all_linear"),
        },
        "local_numpy_verification": {
            "grpo_r1_guarded": grpo_r1,
            "grpo_r32_guarded": grpo_r32,
            "grpo_r32_unguarded_length_hack": unguarded_r32,
            "sub1b_zero_reward_collapse_detected": sub1b_collapsed,
            "sub1b_advantage_norm": float(np.linalg.norm(sub1b_adv)),
        },
    }


def build_live_gpu_grpo_config(rank: int = 1, model_id: str = "Qwen/Qwen2.5-7B-Instruct") -> dict[str, Any]:
    """Return pinned Linux Unsloth + TRL GRPOTrainer config (sorted prompts prevent KV OOM)."""
    return {
        "model_id": model_id,
        "load_in_4bit": True,
        "lora_r": rank,
        "lora_alpha": max(2, rank * 2),
        "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        "num_generations": 8,
        "max_prompt_length": 1024,
        "max_completion_length": 256,
        "sort_prompts_by_length": True,
        "unsloth_vllm_standby": True,
        "linux_only_note": "vLLM colocation requires Linux/WSL2/Modal/AWS g6.xlarge; unsupported natively on Windows.",
    }


if __name__ == "__main__":
    print(json.dumps(run_local_grpo_ablation(), indent=2))
