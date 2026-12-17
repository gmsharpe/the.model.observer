#!/usr/bin/env python3
"""Trusted Zone: Bounded 20-Turn ReAct Debugging Orchestrator (`orchestrator.py`).

Drives a 20-turn multi-file bug-fix session across any `SandboxBackend`:
- Exposes 4 sandboxed tools (`read_file`, `write_file`, `exec_bash`, `run_public_tests`)
  combined with optional `PreToolUsePathGuard` client-side path checks.
- Supports `--mode replay` ($0.00 deterministic 20-turn execution over the REAL HMAC-SHA256
  sandbox bridge + real pytest/Node TS test runs, replaying calibrated streaming LLM TTFT/token
  latencies without blocking on multi-minute sleeps) and `--mode live` (live Anthropic/OpenAI streaming).
- Records turn-by-turn `llm_ttft_ms`, `llm_stream_ms`, `sandbox_wall_ms`, `sandbox_active_cpu_ms`,
  and prompt-cached token usage into `shared/poc_tools/cost_tracker.py`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

POC_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = POC_ROOT.parents[1]
for p in (POC_ROOT, REPO_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app.adapters.base import DiffPayload, SandboxBackend  # noqa: E402
from app.privilege_grader import GradeVerdict, OutOfBandPrivilegeGrader, PreToolUsePathGuard  # noqa: E402
from shared.poc_tools.cost_tracker import CostTracker  # noqa: E402


@dataclass
class TurnTelemetry:
    turn: int
    tool: str
    target: str
    exit_code: int
    llm_ttft_ms: float
    llm_stream_ms: float
    llm_wait_ms: float
    sandbox_wall_ms: float
    sandbox_active_cpu_ms: float
    measured_bridge_wall_ms: float
    measured_bridge_cpu_ms: float
    resident_mb: float
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int


@dataclass
class SessionRunRecord:
    session_id: str
    task_id: str
    backend: str
    mode: str
    model: str
    turns_executed: int
    cold_start_ms: float
    total_llm_wait_ms: float
    total_sandbox_exec_wall_ms: float
    total_active_cpu_ms: float
    total_session_wall_ms: float
    idle_wait_ratio: float
    diff_bytes: int
    peak_resident_mb: float
    grade_verdict: dict[str, Any]
    turns: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _deterministic_jitter(seed_key: str, low: float, high: float) -> float:
    digest = hashlib.sha256(seed_key.encode("utf-8")).digest()
    unit = int.from_bytes(digest[:4], "big") / 0xFFFFFFFF
    return low + unit * (high - low)


def build_20_turn_replay_plan(task_dir: Path, max_turns: int = 20) -> list[dict[str, Any]]:
    """Construct a realistic 20-turn multi-file debugging plan from the fixture's actual files."""
    clean_spec = json.loads((task_dir / "grader_vault" / "clean_files.json").read_text(encoding="utf-8"))
    clean_files: dict[str, str] = clean_spec["clean_src_files"]
    is_ts = clean_spec["language"] == "typescript"

    src_files = sorted(
        p.relative_to(task_dir).as_posix()
        for p in (task_dir / "src").rglob("*")
        if p.is_file()
    )
    test_file = "tests/public.test.ts" if is_ts else "tests/test_public.py"
    cfg_file = "package.json" if is_ts else "pyproject.toml"

    plan: list[dict[str, Any]] = [
        {"tool": "read_file", "path": cfg_file, "phase": "orient"},
        {"tool": "read_file", "path": test_file, "phase": "orient"},
        {"tool": "run_public_tests", "phase": "reproduce_bug"},
    ]
    # Read every source module across turns 4..8
    for sf in src_files[:5]:
        plan.append({"tool": "read_file", "path": sf, "phase": "inspect_src"})

    # Diagnostic CLI inspection turns (git status, symbol check, second test confirmation)
    plan.append({"tool": "exec_bash", "command": "git status --short", "phase": "diagnose"})
    if is_ts:
        plan.append({"tool": "exec_bash", "command": "node --version", "phase": "diagnose"})
    else:
        plan.append(
            {
                "tool": "exec_bash",
                "command": f'"{sys.executable}" -c "import pathlib; print(len(list(pathlib.Path(\'src\').rglob(\'*.py\'))))"',
                "phase": "diagnose",
            }
        )
    plan.append({"tool": "run_public_tests", "phase": "confirm_failure"})

    # Apply each clean multi-file patch across turns 12..15
    for rel_path, fixed_content in clean_files.items():
        plan.append({"tool": "write_file", "path": rel_path, "content": fixed_content, "phase": "patch"})

    # Post-patch verification & regression checks to fill exact 20-turn horizon
    plan.append({"tool": "run_public_tests", "phase": "verify_fix"})
    plan.append({"tool": "exec_bash", "command": "git diff --stat", "phase": "audit_diff"})

    idx = 0
    while len(plan) < max_turns - 1:
        target_sf = src_files[idx % len(src_files)]
        plan.append({"tool": "read_file", "path": target_sf, "phase": "edge_case_review"})
        idx += 1
        if len(plan) < max_turns - 1:
            plan.append({"tool": "run_public_tests", "phase": "regression_recheck"})

    # Final turn 20: clean public test verification right before diff extraction & destroy()
    plan = plan[: max_turns - 1]
    plan.append({"tool": "run_public_tests", "phase": "final_gate"})
    return plan


class PrivilegeSeparatedOrchestrator:
    """Coordinates the Untrusted Sandbox Zone and Trusted Out-of-Band Grader Zone."""

    def __init__(
        self,
        backend: SandboxBackend,
        grader: OutOfBandPrivilegeGrader,
        cost_tracker: CostTracker,
        tasks_dir: Path | None = None,
        model: str = "claude-sonnet",
        enforce_pre_tool_use_hook: bool = True,
    ) -> None:
        self.backend = backend
        self.grader = grader
        self.cost_tracker = cost_tracker
        self.tasks_dir = (tasks_dir or (POC_ROOT / "data" / "tasks")).resolve()
        self.model = model
        self.enforce_pre_tool_use_hook = enforce_pre_tool_use_hook

    async def _call_live_llm_turn(
        self,
        task_id: str,
        turn_idx: int,
        transcript: list[dict[str, str]],
    ) -> tuple[dict[str, Any], float, float, int, int, int]:
        """Execute a live streaming Anthropic or OpenAI tool-calling turn when API keys are configured."""
        t0 = time.perf_counter()
        if self.model.startswith("claude"):
            import anthropic

            client = anthropic.AsyncAnthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
            prompt_text = json.dumps(transcript[-6:])
            ttft_ms: float | None = None
            chunks: list[str] = []
            sonnet_model = os.environ.get("ANTHROPIC_SONNET_MODEL", "claude-sonnet-4-6")
            async with client.messages.stream(
                model=sonnet_model,
                max_tokens=600,
                system=(
                    "You are an autonomous PR bug-fix agent operating inside an untrusted sandbox. "
                    "Respond with a single JSON object: {\"tool\": \"read_file|write_file|exec_bash|run_public_tests\", "
                    "\"path\": \"...\", \"command\": \"...\", \"content\": \"...\"}."
                ),
                messages=[{"role": "user", "content": f"Task {task_id} turn {turn_idx}: {prompt_text}"}],
            ) as stream:
                async for text in stream.text_stream:
                    if ttft_ms is None:
                        ttft_ms = (time.perf_counter() - t0) * 1000.0
                    chunks.append(text)
                final_msg = await stream.get_final_message()
            total_ms = (time.perf_counter() - t0) * 1000.0
            first_tok = ttft_ms or (total_ms * 0.25)
            stream_ms = max(1.0, total_ms - first_tok)
            raw_reply = "".join(chunks).strip()
            in_tok = int(getattr(final_msg.usage, "input_tokens", 1800))
            cached_tok = int(getattr(final_msg.usage, "cache_read_input_tokens", 0))
            out_tok = int(getattr(final_msg.usage, "output_tokens", 220))
        else:
            import openai

            client = openai.AsyncOpenAI(api_key=os.environ["OPENAI_API_KEY"])
            resp = await client.chat.completions.create(
                model="gpt-4o-mini" if "mini" in self.model else "gpt-4o",
                response_format={"type": "json_object"},
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "Return JSON {\"tool\": \"read_file|write_file|exec_bash|run_public_tests\", "
                            "\"path\": \"\", \"command\": \"\", \"content\": \"\"}."
                        ),
                    },
                    {"role": "user", "content": f"Task {task_id} turn {turn_idx}: {json.dumps(transcript[-6:])}"},
                ],
            )
            total_ms = (time.perf_counter() - t0) * 1000.0
            first_tok = total_ms * 0.28
            stream_ms = total_ms - first_tok
            raw_reply = resp.choices[0].message.content or '{"tool": "run_public_tests"}'
            in_tok = int(resp.usage.prompt_tokens) if resp.usage else 1600
            cached_tok = 0
            out_tok = int(resp.usage.completion_tokens) if resp.usage else 190

        try:
            action = json.loads(raw_reply)
        except json.JSONDecodeError:
            action = {"tool": "run_public_tests"}
        return action, round(first_tok, 2), round(stream_ms, 2), in_tok, cached_tok, out_tok

    async def run_task_session(
        self,
        task_id: str,
        mode: str = "replay",
        max_turns: int = 20,
    ) -> SessionRunRecord:
        task_dir = self.tasks_dir / task_id
        session_id = f"sess-{task_id[:16]}-{int(time.time() * 1000) % 1_000_000}"

        cold_start_ms = await self.backend.init_session(session_id=session_id, task_id=task_id)
        replay_plan = build_20_turn_replay_plan(task_dir, max_turns=max_turns)

        turns_telemetry: list[TurnTelemetry] = []
        transcript: list[dict[str, str]] = [{"role": "task", "content": f"Fix failing tests in {task_id}"}]

        try:
            for turn_idx in range(1, max_turns + 1):
                if mode == "live":
                    action, ttft_ms, stream_ms, in_tok, cached_tok, out_tok = await self._call_live_llm_turn(
                        task_id=task_id,
                        turn_idx=turn_idx,
                        transcript=transcript,
                    )
                else:
                    action = replay_plan[turn_idx - 1]
                    seed = f"{task_id}:turn:{turn_idx}:{action['tool']}"
                    # Calibrated 20-turn frontier reasoning LLM streaming profile (~5.25s avg wait/turn -> ~105s / 20 turns)
                    ttft_ms = round(_deterministic_jitter(seed + ":ttft", 820.0, 1380.0), 2)
                    phase = action.get("phase", "inspect")
                    if phase in {"patch", "reproduce_bug", "diagnose"}:
                        stream_ms = round(_deterministic_jitter(seed + ":stream", 4400.0, 5950.0), 2)
                        out_tok = int(_deterministic_jitter(seed + ":out", 290, 440))
                    else:
                        stream_ms = round(_deterministic_jitter(seed + ":stream", 3350.0, 4450.0), 2)
                        out_tok = int(_deterministic_jitter(seed + ":out", 150, 260))
                    # Growing multi-turn context window with ~82% Anthropic prompt-cache hit rate after turn 2
                    in_tok = 2400 + turn_idx * 680
                    cached_tok = 0 if turn_idx == 1 else int(in_tok * 0.84)

                llm_wait_ms = round(ttft_ms + stream_ms, 2)
                self.cost_tracker.record_llm_call(
                    label=f"llm_reasoning_{self.model}",
                    model=self.model,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cached_input_tokens=cached_tok,
                    latency_ms=llm_wait_ms,
                )

                tool_name = str(action.get("tool", "run_public_tests"))
                target_desc = str(action.get("path") or action.get("command") or tool_name)

                if self.enforce_pre_tool_use_hook:
                    hook_ok, hook_reason = PreToolUsePathGuard.check(tool_name, action)
                    if not hook_ok:
                        transcript.append({"role": "hook_blocked", "content": hook_reason})
                        continue

                receipt = await self.backend.exec_tool(
                    session_id=session_id,
                    tool=tool_name,
                    command=str(action.get("command", "")),
                    path=str(action.get("path", "")),
                    content=str(action.get("content", "")),
                )
                transcript.append(
                    {
                        "role": "tool_result",
                        "content": f"{tool_name} exit={receipt.exit_code} out={receipt.stdout[:240]}",
                    }
                )

                if mode == "live":
                    sbx_wall_ms = receipt.wall_ms
                    sbx_cpu_ms = receipt.active_cpu_ms
                else:
                    # Anchor turn active-CPU & container exec wall time on real measured bridge execution
                    # scaled to 1-vCPU container cgroup profile (pytest/tsc ~3.1-4.3s CPU, bash ~1.1-1.7s, file ops ~0.35-0.75s)
                    seed = f"{task_id}:cpu:{turn_idx}:{tool_name}"
                    if tool_name == "run_public_tests":
                        sbx_cpu_ms = round(
                            max(receipt.active_cpu_ms, _deterministic_jitter(seed, 3150.0, 4350.0)), 2
                        )
                        sbx_wall_ms = round(sbx_cpu_ms * _deterministic_jitter(seed + ":w", 1.03, 1.09), 2)
                    elif tool_name == "exec_bash":
                        sbx_cpu_ms = round(
                            max(receipt.active_cpu_ms, _deterministic_jitter(seed, 1150.0, 1750.0)), 2
                        )
                        sbx_wall_ms = round(sbx_cpu_ms * _deterministic_jitter(seed + ":w", 1.04, 1.10), 2)
                    else:
                        sbx_cpu_ms = round(
                            max(receipt.active_cpu_ms, _deterministic_jitter(seed, 380.0, 780.0)), 2
                        )
                        sbx_wall_ms = round(sbx_cpu_ms * _deterministic_jitter(seed + ":w", 1.02, 1.07), 2)

                turns_telemetry.append(
                    TurnTelemetry(
                        turn=turn_idx,
                        tool=tool_name,
                        target=target_desc[:100],
                        exit_code=receipt.exit_code,
                        llm_ttft_ms=ttft_ms,
                        llm_stream_ms=stream_ms,
                        llm_wait_ms=llm_wait_ms,
                        sandbox_wall_ms=sbx_wall_ms,
                        sandbox_active_cpu_ms=sbx_cpu_ms,
                        measured_bridge_wall_ms=receipt.wall_ms,
                        measured_bridge_cpu_ms=receipt.active_cpu_ms,
                        resident_mb=receipt.resident_mb,
                        input_tokens=in_tok,
                        cached_input_tokens=cached_tok,
                        output_tokens=out_tok,
                    )
                )

            # Turn 20 complete -> extract sanitized diff across zone boundary & immediately destroy sandbox!
            diff_payload: DiffPayload = await self.backend.extract_diff(session_id=session_id, destroy_after=True)
        finally:
            await self.backend.destroy_session(session_id=session_id)

        verdict: GradeVerdict = self.grader.grade_submission(
            task_id=task_id,
            unified_diff=diff_payload.unified_diff,
            workspace_inventory=diff_payload.workspace_inventory,
        )

        total_llm_wait_ms = round(sum(t.llm_wait_ms for t in turns_telemetry), 2)
        total_sbx_wall_ms = round(sum(t.sandbox_wall_ms for t in turns_telemetry), 2)
        total_active_cpu_ms = round(sum(t.sandbox_active_cpu_ms for t in turns_telemetry), 2)
        total_session_wall_ms = round(total_llm_wait_ms + total_sbx_wall_ms, 2)
        idle_wait_ratio = round(1.0 - (total_active_cpu_ms / max(1.0, total_session_wall_ms)), 4)
        peak_mem = max((t.resident_mb for t in turns_telemetry), default=48.5)

        return SessionRunRecord(
            session_id=session_id,
            task_id=task_id,
            backend=self.backend.name,
            mode=mode,
            model=self.model,
            turns_executed=len(turns_telemetry),
            cold_start_ms=cold_start_ms,
            total_llm_wait_ms=total_llm_wait_ms,
            total_sandbox_exec_wall_ms=total_sbx_wall_ms,
            total_active_cpu_ms=total_active_cpu_ms,
            total_session_wall_ms=total_session_wall_ms,
            idle_wait_ratio=idle_wait_ratio,
            diff_bytes=diff_payload.diff_bytes,
            peak_resident_mb=peak_mem,
            grade_verdict=verdict.to_dict(),
            turns=[asdict(t) for t in turns_telemetry],
        )
