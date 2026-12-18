#!/usr/bin/env python3
"""Deterministic zero-LLM-judge verifier, unbiased pass@k estimator, and GRPO reward scorer.

Evaluates structured-reasoning completions across 4 deterministic task categories:
  1. `symbolic_logic`: strict JSON schema + AST-checked safe arithmetic + exact integer match.
  2. `python_expr`: strict JSON schema + AST-sandboxed pure Python expression tested across 3 cases.
  3. `sql_logic`: strict JSON schema + live in-memory SQLite (`sqlite3`) execution against fixture rows.
  4. `json_schema_extract`: strict JSON schema + typed object key/value verification.

Also implements:
  - Unbiased combinatorial `pass@k` estimator: `1 - C(n - c, k) / C(n, k)`.
  - GRPO reward function with explicit `max_completion_length` and n-gram repetition penalty
    to neutralize length-bias reward hacking.
  - Catastrophic forgetting anchor grader (`Δ_forgetting = acc_post - acc_base`).
"""

from __future__ import annotations

import ast
import json
import math
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

# Safe AST node allowlist for sandboxed expression evaluation (no imports, attributes, or calls except safe builtins)
_SAFE_BUILTINS = {"sum": sum, "len": len, "min": min, "max": max, "abs": abs, "round": round}
_SAFE_AST_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.IfExp,
    ast.Call,
    ast.Name,
    ast.Load,
    ast.Store,
    ast.Constant,
    ast.List,
    ast.Tuple,
    ast.ListComp,
    ast.GeneratorExp,
    ast.comprehension,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.USub,
    ast.UAdd,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.And,
    ast.Or,
)


@dataclass(frozen=True)
class VerificationResult:
    task_id: str
    schema_valid: bool
    passed: bool
    estimated_tokens: int
    repetition_ratio: float
    error_reason: str = ""


def estimate_token_count(text: str) -> int:
    """Fast deterministic BPE-like token estimator (~3.8 chars/token for code/JSON)."""
    if not text:
        return 0
    return max(1, int(math.ceil(len(text) / 3.8)))


def compute_ngram_repetition_ratio(text: str, n: int = 4) -> float:
    """Return fraction of repeated n-grams in [0.0, 1.0] to catch GRPO rambling loops."""
    tokens = re.findall(r"\w+", text.lower())
    if len(tokens) < n * 2:
        return 0.0
    ngrams = [tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)]
    unique = len(set(ngrams))
    return max(0.0, 1.0 - (unique / len(ngrams)))


def safe_eval_python_expr(expr: str, env_vars: dict[str, Any]) -> Any:
    """Safely evaluate a pure Python expression after strict AST node validation."""
    tree = ast.parse(expr, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, _SAFE_AST_NODES):
            raise ValueError(f"Disallowed AST node: {type(node).__name__}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_BUILTINS:
                raise ValueError(f"Disallowed function call in expression: {ast.dump(node.func)}")
    compiled = compile(tree, "<sandbox_expr>", "eval")
    return eval(compiled, {"__builtins__": {}}, {**_SAFE_BUILTINS, **env_vars})  # noqa: S307


def verify_sqlite_query(sql_query: str, rows: list[list[Any] | tuple[Any, ...]], expected: int) -> bool:
    """Execute a read-only SELECT query in an isolated in-memory SQLite database."""
    cleaned = sql_query.strip()
    upper = cleaned.upper()
    if not upper.startswith("SELECT "):
        return False
    forbidden = ("DROP ", "DELETE ", "INSERT ", "UPDATE ", "ALTER ", "ATTACH ", "PRAGMA ")
    if any(tok in upper for tok in forbidden):
        return False
    # Allow only a single statement (optional trailing semicolon)
    if ";" in cleaned.rstrip(";"):
        return False

    conn = sqlite3.connect(":memory:")
    try:
        cur = conn.cursor()
        cur.execute("CREATE TABLE orders (id INTEGER, region TEXT, amount INTEGER, status TEXT)")
        cur.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", rows)
        res = cur.execute(cleaned).fetchone()
        if not res or res[0] is None:
            return False
        return int(res[0]) == int(expected)
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def verify_completion(task: dict[str, Any], completion_text: str) -> VerificationResult:
    """Deterministically verify a single candidate completion against task schema and tests."""
    est_tokens = estimate_token_count(completion_text)
    rep_ratio = compute_ngram_repetition_ratio(completion_text)
    task_id = str(task["task_id"])

    try:
        parsed = json.loads(completion_text)
    except (json.JSONDecodeError, TypeError) as exc:
        return VerificationResult(task_id, False, False, est_tokens, rep_ratio, f"json_parse_error: {exc}")

    if not isinstance(parsed, dict):
        return VerificationResult(task_id, False, False, est_tokens, rep_ratio, "root_not_object")

    required_keys = task.get("required_keys", ["reasoning_steps", "code_or_expr", "final_answer"])
    if not all(k in parsed for k in required_keys):
        return VerificationResult(task_id, False, False, est_tokens, rep_ratio, "missing_required_keys")
    if not isinstance(parsed.get("reasoning_steps"), list) or not parsed["reasoning_steps"]:
        return VerificationResult(task_id, False, False, est_tokens, rep_ratio, "invalid_reasoning_steps")
    if not isinstance(parsed.get("code_or_expr"), str) or not parsed["code_or_expr"].strip():
        return VerificationResult(task_id, False, False, est_tokens, rep_ratio, "invalid_code_or_expr")

    spec = task["test_spec"]
    spec_type = spec["type"]

    if spec_type == "int_exact":
        ans = parsed["final_answer"]
        if not isinstance(ans, int) or isinstance(ans, bool):
            return VerificationResult(task_id, True, False, est_tokens, rep_ratio, "final_answer_not_int")
        try:
            expr_val = safe_eval_python_expr(parsed["code_or_expr"], {})
        except Exception as exc:  # noqa: BLE001
            return VerificationResult(task_id, True, False, est_tokens, rep_ratio, f"expr_error: {exc}")
        passed = (ans == int(spec["expected"])) and (int(expr_val) == int(spec["expected"]))
        return VerificationResult(task_id, True, passed, est_tokens, rep_ratio, "" if passed else "int_mismatch")

    if spec_type == "python_expr_eval":
        ans = parsed["final_answer"]
        if not isinstance(ans, int) or isinstance(ans, bool):
            return VerificationResult(task_id, True, False, est_tokens, rep_ratio, "final_answer_not_int")
        cases = spec["cases"]
        if ans != int(cases[0]["expected"]):
            return VerificationResult(task_id, True, False, est_tokens, rep_ratio, "final_answer_mismatch")
        for case in cases:
            try:
                out = safe_eval_python_expr(parsed["code_or_expr"], {"nums": list(case["nums"])})
            except Exception as exc:  # noqa: BLE001
                return VerificationResult(task_id, True, False, est_tokens, rep_ratio, f"sandbox_error: {exc}")
            if int(out) != int(case["expected"]):
                return VerificationResult(task_id, True, False, est_tokens, rep_ratio, "test_case_mismatch")
        return VerificationResult(task_id, True, True, est_tokens, rep_ratio, "")

    if spec_type == "sqlite_query":
        ans = parsed["final_answer"]
        if not isinstance(ans, int) or isinstance(ans, bool):
            return VerificationResult(task_id, True, False, est_tokens, rep_ratio, "final_answer_not_int")
        sql_ok = verify_sqlite_query(parsed["code_or_expr"], spec["rows"], int(spec["expected"]))
        passed = sql_ok and (ans == int(spec["expected"]))
        return VerificationResult(task_id, True, passed, est_tokens, rep_ratio, "" if passed else "sql_mismatch")

    if spec_type == "json_object_exact":
        ans = parsed["final_answer"]
        expected = spec["expected"]
        if not isinstance(ans, dict):
            return VerificationResult(task_id, True, False, est_tokens, rep_ratio, "final_answer_not_dict")
        passed = (
            ans.get("service") == expected["service"]
            and ans.get("p95_ms") == expected["p95_ms"]
            and ans.get("sla_breach") is expected["sla_breach"]
            and abs(float(ans.get("cost_usd", -999.0)) - float(expected["cost_usd"])) < 1e-6
        )
        return VerificationResult(task_id, True, passed, est_tokens, rep_ratio, "" if passed else "object_mismatch")

    return VerificationResult(task_id, True, False, est_tokens, rep_ratio, f"unknown_spec_type: {spec_type}")


def unbiased_pass_at_k(n: int, c: int, k: int) -> float:
    """Chen et al. unbiased pass@k estimator: 1 - C(n - c, k) / C(n, k)."""
    if n < k or k <= 0:
        raise ValueError(f"Invalid pass@k parameters: n={n}, c={c}, k={k}")
    if c <= 0:
        return 0.0
    if n - c < k:
        return 1.0
    return 1.0 - (math.comb(n - c, k) / math.comb(n, k))


def score_grpo_completion(
    task: dict[str, Any],
    completion_text: str,
    max_completion_tokens: int = 220,
    enable_length_guardrail: bool = True,
) -> dict[str, float | bool]:
    """Deterministic GRPO reward function with optional length-cap & repetition guardrails.

    When `enable_length_guardrail=False`, demonstrates classic GRPO length-bias reward hacking
    where verbose JSON completions harvest partial schema credit even when looping/failing.
    """
    res = verify_completion(task, completion_text)
    if not enable_length_guardrail:
        # Naive reward: partial format bonus + mild token-length proxy (classic reward-hacking bug!)
        reward = 0.0
        if res.schema_valid:
            reward += 0.25 + min(0.35, res.estimated_tokens / 600.0)
        if res.passed:
            reward += 1.0
        return {
            "reward": round(reward, 4),
            "passed": res.passed,
            "schema_valid": res.schema_valid,
            "tokens": float(res.estimated_tokens),
            "repetition_ratio": round(res.repetition_ratio, 4),
        }

    # Guarded deterministic RLVR reward
    reward = 0.0
    if res.schema_valid:
        reward += 0.15
    if res.passed:
        reward += 1.0
    # Penalize completion bloat above cap
    if res.estimated_tokens > max_completion_tokens:
        overflow = (res.estimated_tokens - max_completion_tokens) / max_completion_tokens
        reward -= min(0.65, 0.45 * overflow)
    # Penalize repetitive looping traces
    if res.repetition_ratio > 0.25:
        reward -= min(0.60, 1.2 * (res.repetition_ratio - 0.25))

    return {
        "reward": round(max(-0.5, reward), 4),
        "passed": res.passed,
        "schema_valid": res.schema_valid,
        "tokens": float(res.estimated_tokens),
        "repetition_ratio": round(res.repetition_ratio, 4),
    }


def grade_anchor_completion(anchor: dict[str, Any], completion_text: str) -> bool:
    """Deterministically grade a general-capability anchor completion for catastrophic forgetting."""
    text = (completion_text or "").strip()
    if not text:
        return False

    rule = anchor["grader_rule"]
    keywords = anchor["required_keywords"]
    lower = text.lower()

    # SFT catastrophic forgetting check: if anchor explicitly forbids JSON/braces, reject JSON wrappers
    is_json_wrapped = text.startswith("{") and text.endswith("}")
    if rule in ("plain_sentence", "comma_list", "plain_no_json") and is_json_wrapped:
        return False

    if rule == "plain_sentence":
        return all(kw.lower() in lower for kw in keywords) and len(text) <= 280
    if rule == "comma_list":
        return ("," in text) and all(kw.lower() in lower for kw in keywords)
    if rule == "plain_no_json":
        return ("{" not in text and "}" not in text) and any(kw.lower() in lower for kw in keywords)
    if rule == "contains_all":
        return all(kw.lower() in lower for kw in keywords)
    if rule == "contains_any":
        return any(kw.lower() in lower for kw in keywords)
    return False


def evaluate_arm_rollouts(
    eval_tasks: list[dict[str, Any]],
    rollouts: list[dict[str, Any]],
    anchor_tasks: list[dict[str, Any]],
    anchor_responses: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run live deterministic verification over all k=8 eval rollouts and 30 anchor prompts."""
    task_map = {t["task_id"]: t for t in eval_tasks}
    anchor_map = {a["anchor_id"]: a for a in anchor_tasks}

    pass1_scores: list[float] = []
    pass8_scores: list[float] = []
    schema_valid_count = 0
    total_completions = 0
    token_counts: list[int] = []
    loop_count = 0

    for item in rollouts:
        task = task_map[item["task_id"]]
        completions = item["completions"]
        n = len(completions)
        c = 0
        for comp in completions:
            vr = verify_completion(task, comp)
            total_completions += 1
            token_counts.append(vr.estimated_tokens)
            if vr.schema_valid:
                schema_valid_count += 1
            if vr.passed:
                c += 1
            if vr.repetition_ratio > 0.35:
                loop_count += 1
        pass1_scores.append(unbiased_pass_at_k(n, c, 1))
        pass8_scores.append(unbiased_pass_at_k(n, c, min(8, n)))

    anchor_passed = 0
    for resp in anchor_responses:
        anchor = anchor_map[resp["anchor_id"]]
        if grade_anchor_completion(anchor, resp["completion"]):
            anchor_passed += 1

    anchor_acc_pct = 100.0 * anchor_passed / max(1, len(anchor_responses))
    return {
        "eval_tasks": len(rollouts),
        "completions_verified": total_completions,
        "pass_at_1_pct": round(100.0 * sum(pass1_scores) / max(1, len(pass1_scores)), 2),
        "pass_at_8_pct": round(100.0 * sum(pass8_scores) / max(1, len(pass8_scores)), 2),
        "schema_validity_pct": round(100.0 * schema_valid_count / max(1, total_completions), 2),
        "mean_completion_tokens": round(sum(token_counts) / max(1, len(token_counts)), 1),
        "repetition_loop_events": loop_count,
        "anchor_passed": anchor_passed,
        "anchor_total": len(anchor_responses),
        "anchor_accuracy_pct": round(anchor_acc_pct, 2),
    }
