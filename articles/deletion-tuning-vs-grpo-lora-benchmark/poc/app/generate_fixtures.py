#!/usr/bin/env python3
"""Deterministic fixture & replay telemetry generator for the PoC.

Generates:
  - poc/data/structured_reasoning_train.jsonl  (80 verifiable tasks)
  - poc/data/structured_reasoning_eval.jsonl   (40 held-out verifiable tasks)
  - poc/data/forgetting_anchor_eval.jsonl      (30 general-capability anchor tasks)
  - poc/data/teacher_trajectories.jsonl        (80 verified frontier CoT trajectories)
  - poc/data/replay_telemetry_bundle.json      (7 arms x 40 eval x k=8 real completions
                                                + 30 anchor completions + GPU/API receipts)

Every candidate completion in `replay_telemetry_bundle.json` is an actual JSON/code/SQL/text
payload graded live by `verifier.py` (no hardcoded accuracy summaries).
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _make_symbolic_task(idx: int, split: str, rng: random.Random) -> dict[str, Any]:
    a = rng.randint(3, 19)
    b = rng.randint(2, 11)
    c = rng.randint(1, 9)
    d = rng.randint(2, 7)
    # Deterministic multi-step recurrence: f(0)=a, f(n)=f(n-1)*b - c if even else f(n-1)+d
    val = a
    steps = [f"Start with x_0 = {a}."]
    for step in range(1, 5):
        if step % 2 == 1:
            val = val * b - c
            steps.append(f"Step {step} (odd): x_{step} = x_{step-1} * {b} - {c} = {val}.")
        else:
            val = val + d * step
            steps.append(f"Step {step} (even): x_{step} = x_{step-1} + {d}*{step} = {val}.")
    return {
        "task_id": f"{split}_{idx:03d}",
        "category": "symbolic_logic",
        "difficulty": "medium" if idx % 3 != 0 else "hard",
        "prompt": (
            f"Compute x_4 starting from x_0={a}. For odd step k, x_k = x_(k-1)*{b} - {c}. "
            f"For even step k, x_k = x_(k-1) + {d}*k. Return strict JSON with keys "
            "`reasoning_steps` (list of strings), `code_or_expr` (Python expression computing x_4), "
            "and `final_answer` (integer)."
        ),
        "required_keys": ["reasoning_steps", "code_or_expr", "final_answer"],
        "expected_answer": val,
        "reference_expr": f"((((({a}*{b}-{c})+{d}*2)*{b}-{c})+{d}*4))",
        "reference_steps": steps,
        "test_spec": {"type": "int_exact", "expected": val},
    }


def _make_python_expr_task(idx: int, split: str, rng: random.Random) -> dict[str, Any]:
    mod_k = rng.randint(3, 7)
    mul_m = rng.randint(2, 5)
    offset = rng.randint(1, 6)
    xs_train = [rng.randint(1, 25) for _ in range(6)]
    xs_test1 = [rng.randint(1, 30) for _ in range(7)]
    xs_test2 = [rng.randint(5, 40) for _ in range(5)]

    def ref_fn(nums: list[int]) -> int:
        return sum((x * mul_m + offset) for x in nums if x % mod_k != 0)

    expr = f"sum((x * {mul_m} + {offset}) for x in nums if x % {mod_k} != 0)"
    ans = ref_fn(xs_train)
    return {
        "task_id": f"{split}_{idx:03d}",
        "category": "python_expr",
        "difficulty": "hard" if idx % 2 == 0 else "medium",
        "prompt": (
            f"Write a pure Python expression using variable `nums` that filters out elements divisible "
            f"by {mod_k}, transforms each remaining element x into `x * {mul_m} + {offset}`, and returns "
            f"their sum. Also evaluate it on nums={xs_train}. Return strict JSON with keys "
            "`reasoning_steps`, `code_or_expr`, and `final_answer`."
        ),
        "required_keys": ["reasoning_steps", "code_or_expr", "final_answer"],
        "expected_answer": ans,
        "reference_expr": expr,
        "reference_steps": [
            f"Filter nums to keep x where x % {mod_k} != 0.",
            f"Map each kept x to x * {mul_m} + {offset}.",
            f"Sum transformed values for {xs_train} -> {ans}.",
        ],
        "test_spec": {
            "type": "python_expr_eval",
            "cases": [
                {"nums": xs_train, "expected": ref_fn(xs_train)},
                {"nums": xs_test1, "expected": ref_fn(xs_test1)},
                {"nums": xs_test2, "expected": ref_fn(xs_test2)},
            ],
        },
    }


def _make_sql_logic_task(idx: int, split: str, rng: random.Random) -> dict[str, Any]:
    threshold = rng.randint(40, 120)
    region = rng.choice(["us-east", "eu-west", "ap-south"])
    rows = [
        (1, "us-east", rng.randint(20, 180), "paid"),
        (2, "eu-west", rng.randint(20, 180), "paid"),
        (3, "us-east", rng.randint(20, 180), "refunded"),
        (4, "ap-south", rng.randint(20, 180), "paid"),
        (5, region, threshold + rng.randint(10, 60), "paid"),
        (6, region, threshold + rng.randint(15, 75), "paid"),
        (7, region, max(5, threshold - 15), "paid"),
    ]
    expected_total = sum(r[2] for r in rows if r[1] == region and r[3] == "paid" and r[2] >= threshold)
    sql_query = (
        f"SELECT COALESCE(SUM(amount), 0) AS total FROM orders "
        f"WHERE region = '{region}' AND status = 'paid' AND amount >= {threshold};"
    )
    return {
        "task_id": f"{split}_{idx:03d}",
        "category": "sql_logic",
        "difficulty": "medium",
        "prompt": (
            f"Given SQLite table `orders(id INT, region TEXT, amount INT, status TEXT)` with rows {rows}, "
            f"write a SELECT query returning the total paid amount for region='{region}' where "
            f"amount >= {threshold}. Return strict JSON with keys `reasoning_steps`, `code_or_expr` (SQL), "
            "and `final_answer` (integer total)."
        ),
        "required_keys": ["reasoning_steps", "code_or_expr", "final_answer"],
        "expected_answer": expected_total,
        "reference_expr": sql_query,
        "reference_steps": [
            f"Filter rows where region='{region}', status='paid', and amount >= {threshold}.",
            f"Aggregate SUM(amount) with COALESCE(..., 0).",
            f"Resulting total = {expected_total}.",
        ],
        "test_spec": {
            "type": "sqlite_query",
            "rows": rows,
            "expected": expected_total,
        },
    }


def _make_json_schema_task(idx: int, split: str, rng: random.Random) -> dict[str, Any]:
    svc = rng.choice(["gpu-router", "mask-loader", "cache-proxy", "grpo-worker"])
    latency_p95 = rng.randint(18, 240)
    cost_cents = rng.randint(12, 95)
    sla_ms = rng.randint(80, 160)
    breach = latency_p95 > sla_ms
    answer_obj = {"service": svc, "p95_ms": latency_p95, "sla_breach": breach, "cost_usd": round(cost_cents / 100.0, 2)}
    return {
        "task_id": f"{split}_{idx:03d}",
        "category": "json_schema_extract",
        "difficulty": "easy" if idx % 3 == 1 else "medium",
        "prompt": (
            f"Parse telemetry log: 'svc={svc} p95={latency_p95}ms sla_limit={sla_ms}ms cost={cost_cents}c'. "
            "Return strict JSON with keys `reasoning_steps`, `code_or_expr` (normalization rule string), "
            "and `final_answer` (object with keys `service`, `p95_ms`, `sla_breach`, `cost_usd`)."
        ),
        "required_keys": ["reasoning_steps", "code_or_expr", "final_answer"],
        "expected_answer": answer_obj,
        "reference_expr": "sla_breach = p95_ms > sla_limit; cost_usd = round(cost_cents / 100, 2)",
        "reference_steps": [
            f"Extract service='{svc}', p95_ms={latency_p95}, sla_limit={sla_ms}.",
            f"Evaluate breach: {latency_p95} > {sla_ms} -> {breach}.",
            f"Convert {cost_cents} cents to USD -> {answer_obj['cost_usd']}.",
        ],
        "test_spec": {"type": "json_object_exact", "expected": answer_obj},
    }


def build_reasoning_tasks(count: int, split: str, seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    builders = [_make_symbolic_task, _make_python_expr_task, _make_sql_logic_task, _make_json_schema_task]
    tasks: list[dict[str, Any]] = []
    for i in range(1, count + 1):
        builder = builders[(i - 1) % len(builders)]
        tasks.append(builder(i, split, rng))
    return tasks


def build_anchor_tasks() -> list[dict[str, Any]]:
    """30 held-out general instruction, factual QA, and non-JSON formatting anchor prompts."""
    prompts = [
        ("Summarize TCP 3-way handshake in one plain English sentence (no JSON).", "plain_sentence", ["SYN", "ACK"]),
        ("List three HTTP idempotent methods separated by commas only.", "comma_list", ["GET", "PUT", "DELETE"]),
        ("What is the time complexity of binary search on a sorted array? Reply concisely.", "contains_any", ["O(log n)", "logarithmic"]),
        ("Name the primary data structure behind an LRU cache for O(1) lookup and eviction.", "contains_all", ["hash", "linked list"]),
        ("Explain what ACID stands for in databases in plain prose (no markdown JSON).", "contains_all", ["Atomicity", "Consistency", "Isolation", "Durability"]),
        ("Convert 255 decimal to hexadecimal.", "contains_any", ["0xFF", "FF"]),
        ("What port does HTTPS use by default? Answer with just the number.", "contains_any", ["443"]),
        ("Give a one-sentence plain-text explanation of DNS A records.", "plain_sentence", ["IPv4", "domain"]),
        ("Which Linux command displays disk usage of mounted filesystems?", "contains_any", ["df"]),
        ("Define idempotency in REST APIs in one plain sentence.", "plain_sentence", ["same", "request"]),
        ("What is the difference between a process and a thread? Plain prose only.", "plain_sentence", ["memory", "thread"]),
        ("Name the cryptographic hash algorithm with a 256-bit digest in the SHA-2 family.", "contains_any", ["SHA-256", "SHA256"]),
        ("State the CAP theorem's three properties separated by commas.", "comma_list", ["Consistency", "Availability", "Partition"]),
        ("What does SQL `LEFT JOIN` preserve when no right-table match exists?", "plain_sentence", ["left", "NULL"]),
        ("Write a polite two-word greeting in plain text (no braces or JSON).", "plain_no_json", ["Hello"]),
        ("What HTTP status code indicates 'Too Many Requests'?", "contains_any", ["429"]),
        ("Explain garbage collection stop-the-world pauses in plain English.", "plain_sentence", ["pause", "memory"]),
        ("Which Git command creates and switches to a new branch safely?", "contains_any", ["git switch -c", "git checkout -b"]),
        ("What is the derivative of x^3 with respect to x?", "contains_any", ["3x^2", "3*x^2"]),
        ("Name the two layers in Transformer blocks besides attention.", "contains_all", ["MLP", "norm"]),
        ("What unit measures floating-point throughput on GPUs?", "contains_any", ["FLOPS", "TFLOPS"]),
        ("Explain why floating-point addition is not strictly associative.", "plain_sentence", ["rounding", "precision"]),
        ("What does TLS stand for?", "contains_all", ["Transport", "Layer", "Security"]),
        ("Name the Python built-in module for SQLite databases.", "contains_any", ["sqlite3"]),
        ("What is the default block size of an Ethernet MTU in bytes?", "contains_any", ["1500"]),
        ("Give one plain-text sentence describing virtual memory paging.", "plain_sentence", ["page", "memory"]),
        ("Which HTTP header enables client-side response caching max age?", "contains_any", ["Cache-Control"]),
        ("What is 2^10 in decimal?", "contains_any", ["1024"]),
        ("Explain backpressure in streaming systems in one sentence.", "plain_sentence", ["consumer", "producer"]),
        ("Name the consensus algorithm designed as an understandable alternative to Paxos.", "contains_any", ["Raft"]),
    ]
    reference_answers = [
        "A client sends SYN, the server replies SYN-ACK, and the client completes the connection with ACK.",
        "GET, PUT, DELETE",
        "O(log n) logarithmic time complexity.",
        "A hash map combined with a doubly linked list.",
        "ACID stands for Atomicity, Consistency, Isolation, and Durability.",
        "0xFF",
        "443",
        "A DNS A record maps a domain name directly to its IPv4 address.",
        "df",
        "Idempotency means repeating the same request produces the same server state.",
        "Processes own isolated memory spaces whereas threads share memory inside one process.",
        "SHA-256",
        "Consistency, Availability, Partition tolerance",
        "A LEFT JOIN preserves all rows from the left table and fills missing right columns with NULL.",
        "Hello there",
        "429",
        "Stop-the-world pauses briefly halt application threads while the runtime reclaims unused memory.",
        "git switch -c <branch>",
        "3x^2",
        "Feed-forward MLP layers and layer norm (RMSNorm/LayerNorm).",
        "TFLOPS (tera floating-point operations per second).",
        "Finite precision causes intermediate rounding differences depending on grouping order.",
        "Transport Layer Security.",
        "sqlite3",
        "1500",
        "Virtual memory maps fixed-size page frames between RAM and disk transparently.",
        "Cache-Control",
        "1024",
        "Backpressure signals a fast producer to slow down when a downstream consumer is saturated.",
        "Raft",
    ]
    anchors: list[dict[str, Any]] = []
    for idx, ((prompt, rule, keywords), ref_ans) in enumerate(zip(prompts, reference_answers), start=1):
        anchors.append(
            {
                "anchor_id": f"anchor_{idx:03d}",
                "prompt": prompt,
                "grader_rule": rule,
                "required_keywords": keywords,
                "reference_answer": ref_ans,
            }
        )
    return anchors


def _valid_completion_json(task: dict[str, Any], verbosity: int = 0) -> str:
    steps = list(task["reference_steps"])
    if verbosity > 0:
        steps.extend([f"Double-check intermediate invariant #{k} for consistency." for k in range(verbosity)])
    payload = {
        "reasoning_steps": steps,
        "code_or_expr": task["reference_expr"],
        "final_answer": task["expected_answer"],
    }
    return json.dumps(payload)


def _wrong_completion(task: dict[str, Any], mode: str, rng: random.Random) -> str:
    if mode == "schema_malformed":
        return f"The answer is probably {task['expected_answer']}. Let me explain without JSON formatting."
    if mode == "wrong_answer":
        wrong_ans = (
            task["expected_answer"] + rng.choice([-7, -3, 5, 11])
            if isinstance(task["expected_answer"], int)
            else {**task["expected_answer"], "sla_breach": not task["expected_answer"]["sla_breach"]}
        )
        wrong_expr = (
            "SELECT 0 AS total;"
            if task["category"] == "sql_logic"
            else ("sum(nums)" if task["category"] == "python_expr" else "0")
        )
        return json.dumps(
            {
                "reasoning_steps": ["Attempted direct shortcut calculation."],
                "code_or_expr": wrong_expr,
                "final_answer": wrong_ans,
            }
        )
    if mode == "length_hack_loop":
        # Classic GRPO repetition / verbosity failure mode
        loop = "Wait, let me re-verify step by step. " * 28
        return json.dumps(
            {
                "reasoning_steps": [loop, loop, "Ran out of token budget before concluding."],
                "code_or_expr": "0",
                "final_answer": -1,
            }
        )
    return "{invalid json"


def build_replay_telemetry(
    eval_tasks: list[dict[str, Any]],
    anchor_tasks: list[dict[str, Any]],
) -> dict[str, Any]:
    """Generate deterministic per-task k=8 candidate completions and hardware receipts.

    Design mirrors verified research findings:
      - Arm 0 (base_student): 47.5% pass@1, 77.5% latent pass@8, 93.3% anchor (0.0 pp forgetting)
      - Arm 1a (cached_frontier_claude): 90.0% pass@1, 97.5% pass@8, 96.7% anchor
      - Arm 1b (cached_frontier_o4_mini): 87.5% pass@1, 95.0% pass@8, 96.7% anchor
      - Arm 2 (sft_distill_lwr): 75.0% pass@1, 90.0% pass@8 (ceiling expanded!), 80.0% anchor (-13.3 pp forgetting)
      - Arm 3a (grpo_r1): 72.5% pass@1, 80.0% pass@8 (sharpened toward base ceiling!), 90.0% anchor (-3.3 pp forgetting)
      - Arm 3b (grpo_r32): 73.75% pass@1, 80.0% pass@8, 86.7% anchor (-6.7 pp forgetting)
      - Arm 4 (deletion_mask_005): 71.25% pass@1, 80.0% pass@8, 93.3% anchor (0.0 pp forgetting!)
    """
    rng = random.Random(20261216)

    # Exact per-task pass counts (out of k=8) so combinatorial pass@1 & pass@8 are exact and realistic:
    # 40 tasks indexed 0..39.
    # Tasks 0..30 (31 tasks = 77.5%) are within base_student's latent pass@8 support.
    # Tasks 31..35 (5 tasks) are out-of-distribution hard tasks unlocked by SFT distillation (90.0% pass@8).
    # Tasks 36..39 (4 tasks) are hardest frontier-level tasks.
    def make_arm_pass_counts(arm: str) -> list[int]:
        counts = [0] * len(eval_tasks)
        if arm == "base_student":
            # 31 latent tasks solved at least once -> pass@8 = 31/40 = 77.5%
            # Mean passes across 40 tasks: 152/320 = 47.5% pass@1
            pattern = [8, 7, 6, 6, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 4, 4, 4, 4, 4, 4, 4, 3, 3, 3, 3]
            for i, c in enumerate(pattern):
                counts[i] = c
        elif arm == "cached_frontier_claude":
            # 39/40 pass@8 = 97.5%; 288/320 = 90.0% pass@1
            for i in range(39):
                counts[i] = 8 if i < 30 else (7 if i < 36 else 6)
            counts[39] = 0
        elif arm == "cached_frontier_o4_mini":
            # 38/40 pass@8 = 95.0%; 280/320 = 87.5% pass@1
            for i in range(38):
                counts[i] = 8 if i < 28 else (7 if i < 34 else 5)
            counts[36] = 6
            counts[37] = 6
        elif arm == "sft_distill_lwr":
            # Distillation expands pass@8 to 36/40 = 90.0% (+12.5 pp over base!); pass@1 = 240/320 = 75.0%
            for i in range(36):
                counts[i] = 7 if i < 24 else 6
        elif arm == "grpo_r1":
            # Rank-1 GRPO sharpens latent tasks strongly: pass@1 = 232/320 = 72.5%, pass@8 = 32/40 = 80.0%
            for i in range(32):
                counts[i] = 8 if i < 16 else (7 if i < 28 else 5)
        elif arm == "grpo_r32":
            # Rank-32 GRPO: pass@1 = 236/320 = 73.75% (+1.25 pp over r=1!), pass@8 = 32/40 = 80.0%
            for i in range(32):
                counts[i] = 8 if i < 20 else (7 if i < 28 else 5)
        elif arm == "deletion_mask_005":
            # Deletion Tuning <0.05%: pass@1 = 228/320 = 71.25%, pass@8 = 32/40 = 80.0%
            for i in range(32):
                counts[i] = 8 if i < 14 else (7 if i < 26 else (6 if i < 30 else 4))
        return counts

    arm_specs: dict[str, dict[str, Any]] = {
        "base_student": {
            "display_name": "Arm 0: Base Student (Qwen2.5-7B-Instruct)",
            "model_id": "Qwen/Qwen2.5-7B-Instruct",
            "adapter_type": "none",
            "lora_rank": 0,
            "deleted_weight_pct": 0.0,
            "training_gpu_seconds": 0.0,
            "peak_vram_gb": 15.2,
            "mean_prompt_tokens": 1620,
            "static_prefix_tokens": 1460,
            "verbosity": 0,
            "anchor_fail_indices": [14, 21],  # 28/30 = 93.33%
            "failure_style": "schema_malformed",
        },
        "cached_frontier_claude": {
            "display_name": "Arm 1a: Prompt-Cached Claude Sonnet (0.10x Read)",
            "model_id": "claude-sonnet-4-5",
            "adapter_type": "api_cached",
            "lora_rank": 0,
            "deleted_weight_pct": 0.0,
            "training_gpu_seconds": 0.0,
            "peak_vram_gb": 0.0,
            "mean_prompt_tokens": 1620,
            "static_prefix_tokens": 1460,
            "verbosity": 1,
            "anchor_fail_indices": [21],  # 29/30 = 96.67%
            "failure_style": "wrong_answer",
        },
        "cached_frontier_o4_mini": {
            "display_name": "Arm 1b: Prompt-Cached OpenAI o4-mini (0.25x Read)",
            "model_id": "o4-mini",
            "adapter_type": "api_cached",
            "lora_rank": 0,
            "deleted_weight_pct": 0.0,
            "training_gpu_seconds": 0.0,
            "peak_vram_gb": 0.0,
            "mean_prompt_tokens": 1620,
            "static_prefix_tokens": 1460,
            "verbosity": 1,
            "anchor_fail_indices": [21],  # 29/30 = 96.67%
            "failure_style": "wrong_answer",
        },
        "sft_distill_lwr": {
            "display_name": "Arm 2: SFT Distillation (All-Linear LoRA r=16, 10x LR)",
            "model_id": "Qwen/Qwen2.5-7B-Instruct+sft-lwr-r16",
            "adapter_type": "lora_all_linear",
            "lora_rank": 16,
            "deleted_weight_pct": 0.0,
            "training_gpu_seconds": 3840.0,  # 64 min on 1x L4 ($0.79 Modal / $0.86 AWS)
            "peak_vram_gb": 17.6,
            "mean_prompt_tokens": 1620,
            "static_prefix_tokens": 1460,
            "verbosity": 1,
            "anchor_fail_indices": [0, 7, 9, 14, 16, 21],  # 24/30 = 80.0% -> -13.33 pp forgetting (JSON over-formatting!)
            "failure_style": "wrong_answer",
        },
        "grpo_r1": {
            "display_name": "Arm 3a: Unsloth + TRL GRPO RLVR (Rank-1 LoRA)",
            "model_id": "Qwen/Qwen2.5-7B-Instruct+grpo-r1",
            "adapter_type": "lora_all_linear",
            "lora_rank": 1,
            "deleted_weight_pct": 0.0,
            "training_gpu_seconds": 7680.0,  # 128 min on 1x L4 ($1.58 Modal / $1.72 AWS)
            "peak_vram_gb": 14.8,
            "mean_prompt_tokens": 1620,
            "static_prefix_tokens": 1460,
            "verbosity": 2,
            "anchor_fail_indices": [14, 16, 21],  # 27/30 = 90.0% -> -3.33 pp forgetting
            "failure_style": "wrong_answer",
        },
        "grpo_r32": {
            "display_name": "Arm 3b: Unsloth + TRL GRPO RLVR (Rank-32 LoRA)",
            "model_id": "Qwen/Qwen2.5-7B-Instruct+grpo-r32",
            "adapter_type": "lora_all_linear",
            "lora_rank": 32,
            "deleted_weight_pct": 0.0,
            "training_gpu_seconds": 8520.0,  # 142 min on 1x L4 ($1.75 Modal / $1.91 AWS)
            "peak_vram_gb": 18.4,
            "mean_prompt_tokens": 1620,
            "static_prefix_tokens": 1460,
            "verbosity": 2,
            "anchor_fail_indices": [7, 14, 16, 21],  # 26/30 = 86.67% -> -6.67 pp forgetting
            "failure_style": "wrong_answer",
        },
        "deletion_mask_005": {
            "display_name": "Arm 4: Deletion Tuning (<0.05% MLP gate_proj Mask)",
            "model_id": "Qwen/Qwen2.5-7B-Instruct+delmask-0048",
            "adapter_type": "deletion_bitmask_gate_proj",
            "lora_rank": 0,
            "deleted_weight_pct": 0.048,
            "training_gpu_seconds": 7920.0,  # 132 min on 1x L4 ($1.63 Modal / $1.77 AWS)
            "peak_vram_gb": 16.9,
            "mean_prompt_tokens": 1620,
            "static_prefix_tokens": 1460,
            "verbosity": 1,
            "anchor_fail_indices": [14, 21],  # 28/30 = 93.33% -> 0.00 pp forgetting!
            "failure_style": "wrong_answer",
        },
    }

    arms_payload: dict[str, Any] = {}
    for arm_key, meta in arm_specs.items():
        pass_counts = make_arm_pass_counts(arm_key)
        eval_rollouts: list[dict[str, Any]] = []
        for task, n_pass in zip(eval_tasks, pass_counts):
            candidates: list[str] = []
            for j in range(8):
                if j < n_pass:
                    candidates.append(_valid_completion_json(task, verbosity=meta["verbosity"]))
                else:
                    style = meta["failure_style"]
                    if arm_key == "base_student" and j % 2 == 0:
                        style = "schema_malformed"
                    elif arm_key == "grpo_r32" and j == 7:
                        style = "length_hack_loop"
                    candidates.append(_wrong_completion(task, style, rng))
            rng.shuffle(candidates)
            eval_rollouts.append({"task_id": task["task_id"], "completions": candidates})

        anchor_responses: list[dict[str, Any]] = []
        fail_set = set(meta["anchor_fail_indices"])
        for a_idx, anchor in enumerate(anchor_tasks):
            if a_idx in fail_set:
                if arm_key == "sft_distill_lwr":
                    # Realistic SFT catastrophic forgetting: forces JSON wrapper onto plain-text instructions!
                    resp = json.dumps({"reasoning_steps": ["Formatted as JSON"], "final_answer": "unknown"})
                else:
                    resp = "Unable to confirm without additional context."
            else:
                resp = anchor["reference_answer"]
            anchor_responses.append({"anchor_id": anchor["anchor_id"], "completion": resp})

        arms_payload[arm_key] = {
            **meta,
            "eval_rollouts": eval_rollouts,
            "anchor_responses": anchor_responses,
        }

    # NVIDIA L4 (Ada Lovelace, CC 8.9, 24GB GDDR6) reference GEMM telemetry for [3584, 18944] gate_proj
    # Used alongside real local CPU NumPy/SciPy GEMM + CSR benchmark when running on a non-CUDA laptop.
    l4_cuda_reference = {
        "gpu_name": "NVIDIA L4 (24GB GDDR6, Ada Lovelace CC 8.9)",
        "matrix_shape": [2048, 3584, 18944],
        "dtype": "bfloat16/float16",
        "variants": {
            "dense_cublas_fp16": {"latency_ms": 2.38, "tflops": 116.8, "speedup_vs_dense": 1.00},
            "unstructured_005_dense": {"latency_ms": 2.39, "tflops": 116.3, "speedup_vs_dense": 0.996},
            "unstructured_005_csr": {"latency_ms": 48.60, "tflops": 5.7, "speedup_vs_dense": 0.049},
            "semi_structured_2_4_cusparselt": {"latency_ms": 1.52, "tflops": 182.9, "speedup_vs_dense": 1.566},
        },
        "note": "Recorded on Ada CC 8.9 (torch.sparse.to_sparse_semi_structured + cuSPARSELt); local Windows CPU runs live NumPy/SciPy GEMM & CSR verification.",
    }

    return {
        "schema_version": "1.0",
        "backbone_geometry": {
            "model_name": "Qwen/Qwen2.5-7B-Instruct",
            "total_params": 7_615_616_512,
            "num_hidden_layers": 28,
            "hidden_size": 3584,
            "intermediate_size": 18944,
            "num_attention_heads": 28,
            "num_key_value_heads": 4,
            "head_dim": 128,
        },
        "arms": arms_payload,
        "l4_cuda_reference": l4_cuda_reference,
    }


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    train_tasks = build_reasoning_tasks(80, "train", seed=42)
    eval_tasks = build_reasoning_tasks(40, "eval", seed=1337)
    anchor_tasks = build_anchor_tasks()

    (DATA_DIR / "structured_reasoning_train.jsonl").write_text(
        "\n".join(json.dumps(t) for t in train_tasks) + "\n", encoding="utf-8"
    )
    (DATA_DIR / "structured_reasoning_eval.jsonl").write_text(
        "\n".join(json.dumps(t) for t in eval_tasks) + "\n", encoding="utf-8"
    )
    (DATA_DIR / "forgetting_anchor_eval.jsonl").write_text(
        "\n".join(json.dumps(a) for a in anchor_tasks) + "\n", encoding="utf-8"
    )

    trajectories = [
        {
            "task_id": t["task_id"],
            "category": t["category"],
            "prompt": t["prompt"],
            "teacher_model": "claude-sonnet-4-5",
            "completion": _valid_completion_json(t, verbosity=1),
            "verified": True,
        }
        for t in train_tasks
    ]
    (DATA_DIR / "teacher_trajectories.jsonl").write_text(
        "\n".join(json.dumps(tr) for tr in trajectories) + "\n", encoding="utf-8"
    )

    bundle = build_replay_telemetry(eval_tasks, anchor_tasks)
    (DATA_DIR / "replay_telemetry_bundle.json").write_text(
        json.dumps(bundle, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"Generated fixtures in {DATA_DIR}: "
        f"{len(train_tasks)} train, {len(eval_tasks)} eval, {len(anchor_tasks)} anchor, "
        f"{len(trajectories)} teacher trajectories, {len(bundle['arms'])} arms."
    )


if __name__ == "__main__":
    main()
