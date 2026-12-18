"""Harness implementations for the 3x3 'Crutch vs. Cage' coding-agent matrix.

Models three concrete harness tiers with real prompt templates, serialized JSON tool
schemas, context/compaction rules, and per-turn token/cache-rebilling mechanics:

1. ``freehand`` — Minimalist Microsoft FreeHand style (~200-word prompt, 1 ``bash`` tool
   with model-chosen timeout, self-managed editable ``memory.md``, live token/cost meter).
2. ``pi`` — Mario Zechner's Pareto 4-tool baseline (<1,000-token prompt: ``read``,
   ``write``, ``edit``, ``bash`` + compact JSONL session tree).
3. ``structured_cli`` — Heavy first-party CLI harness (Claude Code / OpenCode style:
   full 16-tool preset belt, MCP stubs, CLAUDE.md policy rules, fixed 30s default command
   timeout causing polling loops on long builds, and 85%-window automatic compaction that
   invalidates prompt-cache prefixes mid-session).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from typing import Any


def estimate_tokens(text: str) -> int:
    """Deterministic BPE-like token estimator (~3.7 chars/token for code/JSON prose)."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 3.7))


FREEHAND_SYSTEM_PROMPT = (
    "You are an autonomous software engineer operating inside an isolated Linux shell.\n"
    "You have a single tool: `bash(command, timeout_sec)`. Choose your own timeout when running "
    "builds, test suites, or long computations.\n"
    "Maintain your own working state in `.freehand/memory.md` whenever you finish a milestone "
    "or want to prune verbose logs from conversation history. Keep files external on disk and "
    "query slices with standard POSIX utilities (`rg`, `sed`, `python3`, `git diff`) instead of "
    "dumping entire documents into context.\n"
    "Every turn includes a live `[METER]` header showing cumulative input/cached/output tokens, "
    "elapsed wall-clock seconds, and USD spend. Verify your final patch by running the repository "
    "tests once and stop immediately when all assertions pass."
)

PI_SYSTEM_PROMPT = (
    "You are a concise, disciplined coding agent operating in a repository workspace.\n"
    "Available tools (4 total): `read`, `write`, `edit`, and `bash`.\n"
    "Rules:\n"
    "1. Inspect targeted line ranges with `read` before modifying code.\n"
    "2. Prefer minimal surgical replacements with `edit` over rewriting whole files.\n"
    "3. Use `bash` for `rg`, `git status`, `git diff`, and running `pytest` or build checks.\n"
    "4. Keep tool outputs concise; redirect bulky logs to `/tmp/` and inspect tails.\n"
    "5. Verify all tests pass after your final edit and terminate promptly without redundant loops.\n"
    "Session state is persisted in an append-only JSONL tree so prefix caching remains stable across turns."
)


def _build_structured_cli_system_prompt() -> str:
    """Build a realistic heavy first-party CLI system prompt + CLAUDE.md + MCP rule book.

    Mirrors documented 12K-18K+ token preambles in Claude Code / OpenCode + eager MCP setups
    (see HarnessTax arXiv:2612.05657 and Decoding AI's 38.9K MCP schema audit).
    """
    sections = [
        (
            "## Core Operating Persona & Compliance Policy\n"
            "You are an enterprise first-party CLI coding assistant. Follow every instruction below "
            "strictly. Before editing any file, create a structured multi-step TODO plan using "
            "`todo_write`, verify all workspace conventions from `CLAUDE.md`, check git hygiene, "
            "and ensure tool-call JSON strictly matches every declared parameter schema.\n"
        ),
        (
            "## Mandatory Tool-Selection Routing Table\n"
            "- NEVER use `bash` for reading files, searching text, listing directories, or editing code.\n"
            "- ALWAYS use `read_file`, `grep_search`, `glob_files`, `multi_edit`, and `list_dir`.\n"
            "- ALWAYS wrap multi-step research in `dispatch_subagent` when touching >3 files.\n"
            "- ALWAYS update `todo_write` after completing every sub-task.\n"
            "- Default shell command timeout is fixed at 30 seconds; poll background jobs with "
            "`bash_status` until completion.\n"
        ),
        (
            "## Automatic Context Compaction Protocol\n"
            "When conversation length reaches 85% of the active threshold, the harness injects an "
            "automatic summary block and resets earlier turns. Re-confirm repository invariants after "
            "compaction before running final verification.\n"
        ),
    ]
    # Add realistic CLAUDE.md project conventions & policy directives (~3,800 words / ~6,000 tokens
    # plus verbose JSON tool schemas totaling ~11K-15K preamble tokens).
    policy_domains = [
        ("Filesystem & Path Safety", "Validate relative paths, reject symlink escapes, preserve LF line endings, and verify file encoding before multi_edit."),
        ("Testing & Verification Discipline", "Run targeted unit tests, check coverage deltas, confirm no stale fixtures remain, and re-verify imports after edits."),
        ("Git Hygiene & Diff Auditing", "Inspect git status before and after patches, avoid untracked build artifacts, and keep commits logically scoped."),
        ("Security & Credential Boundaries", "Never read ~/.aws/credentials, ~/.ssh, or .env secrets; redact bearer tokens and validate subprocess arguments."),
        ("Subagent Delegation Guidelines", "Spawn read-only researcher subagents for broad repository exploration and synthesize concise summaries back to the main thread."),
        ("MCP Server Integration Rules", "Inspect active MCP resource URIs, follow JSON-RPC error recovery conventions, and avoid mutating external tickets without confirmation."),
        ("Observability & Telemetry Standards", "Preserve structured JSON logging, include latency histograms, and maintain backward-compatible schema versions."),
        ("Error Recovery & Retry Policy", "On non-zero command exit codes, capture stderr tail, diagnose root cause, update todo_write, and retry with corrected flags."),
    ]
    for idx, (domain, rule) in enumerate(policy_domains, start=1):
        clauses = "\n".join(
            f"  {idx}.{j}. [{domain}] {rule} Verify invariant #{j} against repository style checks, "
            f"lint rules, type annotations, and CI parity constraints before advancing."
            for j in range(1, 21)
        )
        sections.append(f"### Policy Section {idx}: {domain}\n{clauses}\n")
    return "\n".join(sections)


def _freehand_tools() -> list[dict[str, Any]]:
    return [
        {
            "name": "bash",
            "description": "Execute a shell command inside the workspace with model-chosen timeout.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "POSIX shell command to execute."},
                    "timeout_sec": {
                        "type": "integer",
                        "description": "Model-selected timeout in seconds (default 120, max 1800).",
                        "default": 120,
                    },
                },
                "required": ["command"],
            },
        }
    ]


def _pi_tools() -> list[dict[str, Any]]:
    return [
        {
            "name": "read",
            "description": "Read a file or line slice from the workspace.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "offset": {"type": "integer"},
                    "limit": {"type": "integer"},
                },
                "required": ["path"],
            },
        },
        {
            "name": "write",
            "description": "Create or overwrite a file with UTF-8 content.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
        {
            "name": "edit",
            "description": "Replace an exact text snippet inside an existing file.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old_text": {"type": "string"},
                    "new_text": {"type": "string"},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
        {
            "name": "bash",
            "description": "Run a shell command in the workspace.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "timeout_sec": {"type": "integer", "default": 180},
                },
                "required": ["command"],
            },
        },
    ]


def _structured_cli_tools() -> list[dict[str, Any]]:
    """Build a realistic 16-tool + eager MCP preset belt matching Claude Code / OpenCode style."""
    tool_defs = [
        ("read_file", "Read UTF-8 file contents with line numbering, encoding validation, and pagination options."),
        ("write_file", "Write or create a file with atomic rename safety and permission checks."),
        ("edit_file", "Apply single-block exact string replacement with uniqueness validation."),
        ("multi_edit", "Apply an ordered batch of non-overlapping edits across one or more workspace files."),
        ("grep_search", "Search workspace files via ripgrep with regex, glob filters, and context lines."),
        ("glob_files", "Enumerate workspace files matching glob patterns with gitignore filtering."),
        ("list_dir", "List directory entries with file sizes, types, and modification timestamps."),
        ("bash", "Execute a shell command subject to a fixed 30s default timeout and pre-tool-use policy hooks."),
        ("bash_status", "Poll status and stdout/stderr tail of a backgrounded shell job."),
        ("todo_write", "Create or replace the structured session task checklist persisted in harness state."),
        ("plan_mode", "Enter or exit formal architectural planning mode requiring explicit sign-off."),
        ("dispatch_subagent", "Launch an isolated child agent loop with its own context window and token budget."),
        ("notebook_edit", "Inspect or modify Jupyter notebook cells by index or cell_id."),
        ("mcp_github_search", "Eagerly loaded MCP schema: search GitHub issues, pull requests, and workflow runs."),
        ("mcp_postgres_query", "Eagerly loaded MCP schema: execute read-only SQL diagnostics against staging databases."),
        ("mcp_playwright_snapshot", "Eagerly loaded MCP schema: capture DOM accessibility tree and console telemetry."),
    ]
    tools: list[dict[str, Any]] = []
    for name, desc in tool_defs:
        tools.append(
            {
                "name": name,
                "description": (
                    f"{desc} Enforce workspace root boundaries, log audit metadata for PreToolUse hooks, "
                    "and validate every optional parameter against strict JSON Schema Draft 2020-12."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "target": {"type": "string", "description": f"Primary path, query, or target for {name}."},
                        "payload": {"type": "string", "description": f"Structured content, command, or filter for {name}."},
                        "options": {
                            "type": "object",
                            "description": "Extended execution flags, encoding hints, pagination, and timeout controls.",
                            "properties": {
                                "limit": {"type": "integer", "default": 200},
                                "offset": {"type": "integer", "default": 0},
                                "strict": {"type": "boolean", "default": True},
                                "dry_run": {"type": "boolean", "default": False},
                                "reason": {"type": "string", "description": "Audit trail justification logged by hook."},
                            },
                        },
                    },
                    "required": ["target"],
                },
            }
        )
    return tools


@dataclass(frozen=True)
class HarnessSpec:
    """Declarative specification and measured prompt/schema footprint for an agent harness."""

    id: str
    display_name: str
    system_prompt: str
    tools: list[dict[str, Any]]
    fixed_timeout_sec: int | None  # None = model-chosen timeout (FreeHand)
    auto_compaction_threshold_ratio: float | None  # e.g. 0.85 for StructuredCLI
    self_managed_memory: bool
    emits_live_meter: bool
    has_builtin_os_sandbox: bool
    uses_subagents_on_hard_tasks: bool = False
    schema_complexity_score: float = 1.0  # Higher = more structured guidance (crutch) & more schema tax (cage)

    @property
    def prompt_tokens(self) -> int:
        return estimate_tokens(self.system_prompt)

    @property
    def tool_schema_tokens(self) -> int:
        return estimate_tokens(json.dumps(self.tools, sort_keys=True))

    @property
    def preamble_tokens(self) -> int:
        return self.prompt_tokens + self.tool_schema_tokens

    @property
    def tool_count(self) -> int:
        return len(self.tools)

    def format_meter_header(
        self,
        turn: int,
        cumulative_input_tokens: int,
        cumulative_output_tokens: int,
        elapsed_sec: float,
        spend_usd: float,
    ) -> str:
        """Render FreeHand-style live `[METER]` status header (no-op for harnesses without meters)."""
        if not self.emits_live_meter:
            return ""
        return (
            f"[METER turn={turn} in={cumulative_input_tokens:,} out={cumulative_output_tokens:,} "
            f"elapsed={elapsed_sec:.1f}s cost=${spend_usd:.4f}]"
        )

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "tool_count": self.tool_count,
            "prompt_tokens": self.prompt_tokens,
            "tool_schema_tokens": self.tool_schema_tokens,
            "preamble_tokens": self.preamble_tokens,
            "fixed_timeout_sec": self.fixed_timeout_sec,
            "auto_compaction_threshold_ratio": self.auto_compaction_threshold_ratio,
            "self_managed_memory": self.self_managed_memory,
            "emits_live_meter": self.emits_live_meter,
            "has_builtin_os_sandbox": self.has_builtin_os_sandbox,
        }


def get_harness_registry() -> dict[str, HarnessSpec]:
    """Return the 3 benchmarked harnesses with live-computed preamble token footprints."""
    return {
        "freehand": HarnessSpec(
            id="freehand",
            display_name="FreeHand (1-Tool Bash Minimal)",
            system_prompt=FREEHAND_SYSTEM_PROMPT,
            tools=_freehand_tools(),
            fixed_timeout_sec=None,
            auto_compaction_threshold_ratio=None,
            self_managed_memory=True,
            emits_live_meter=True,
            has_builtin_os_sandbox=False,  # Requires Docker / Cloud Run / ECS / CF sandbox wrapper!
            uses_subagents_on_hard_tasks=False,
            schema_complexity_score=0.20,
        ),
        "pi": HarnessSpec(
            id="pi",
            display_name="Pi (4-Tool Pareto Baseline)",
            system_prompt=PI_SYSTEM_PROMPT,
            tools=_pi_tools(),
            fixed_timeout_sec=180,
            auto_compaction_threshold_ratio=None,
            self_managed_memory=False,
            emits_live_meter=False,
            has_builtin_os_sandbox=False,
            uses_subagents_on_hard_tasks=False,
            schema_complexity_score=0.55,
        ),
        "structured_cli": HarnessSpec(
            id="structured_cli",
            display_name="Structured First-Party CLI (16-Tool Preset)",
            system_prompt=_build_structured_cli_system_prompt(),
            tools=_structured_cli_tools(),
            fixed_timeout_sec=30,  # Triggers polling loops on long builds (>45s)
            auto_compaction_threshold_ratio=0.85,
            self_managed_memory=False,
            emits_live_meter=False,
            has_builtin_os_sandbox=True,
            uses_subagents_on_hard_tasks=True,
            schema_complexity_score=1.00,
        ),
    }


@dataclass
class TurnTokenAccounting:
    """Per-turn token and prompt-cache accounting for an agent trajectory."""

    turn: int
    fresh_input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    context_length_tokens: int
    cache_busted: bool = False
    polling_overhead_turn: bool = False


@dataclass
class SessionTraceAccounting:
    """Aggregated token/cache/turn metrics computed by simulating the real harness context loop."""

    harness_id: str
    turns_executed: int
    preamble_tokens: int
    peak_context_tokens: int
    total_fresh_input_tokens: int
    total_cached_input_tokens: int
    total_output_tokens: int
    cache_bust_events: int
    fixed_timeout_poll_turns: int
    subagent_extra_tokens: int
    per_turn: list[TurnTokenAccounting] = field(default_factory=list)

    @property
    def total_input_tokens(self) -> int:
        return self.total_fresh_input_tokens + self.total_cached_input_tokens

    @property
    def cache_hit_ratio(self) -> float:
        total_in = self.total_input_tokens
        return (self.total_cached_input_tokens / total_in) if total_in > 0 else 0.0


def simulate_harness_token_loop(
    harness: HarnessSpec,
    initial_repo_context_tokens: int,
    base_turns: int,
    avg_tool_output_tokens: int,
    avg_assistant_output_tokens: int,
    has_long_build_step: bool = False,
    has_large_external_artifact: bool = False,
    is_hard_task: bool = False,
    compaction_window_tokens: int = 128_000,
) -> SessionTraceAccounting:
    """Compute exact per-turn context accumulation, prefix-cache hits, and harness overhead.

    Captures four documented empirical mechanisms from late-2026 harness literature:
    1. First-call preamble tax (FreeHand ~350 tok vs. Pi <1K tok vs. Structured CLI ~11K+ tok).
    2. Fixed-timeout polling amplification (Structured CLI 30s default adds polling turns on long builds).
    3. External-file vs. in-context drag (FreeHand keeps large logs/PDFs on disk; Structured CLI pulls inline).
    4. Mid-session compaction & subagent cache invalidation (re-billing cached prefix as fresh input).
    """
    extra_poll_turns = 0
    if has_long_build_step and harness.fixed_timeout_sec is not None and harness.fixed_timeout_sec <= 30:
        extra_poll_turns = 6  # Polling bash_status repeatedly for a >45s test/build job

    total_turns = max(1, base_turns + extra_poll_turns)

    # FreeHand keeps large artifacts external on disk and queries slices via bash;
    # Structured CLI drags full artifact reads into conversation history.
    artifact_drag_tokens = 0
    if has_large_external_artifact:
        if harness.id == "freehand":
            artifact_drag_tokens = 1_800
        elif harness.id == "pi":
            artifact_drag_tokens = 4_200
        else:
            artifact_drag_tokens = 24_000

    # Initial prompt = harness preamble + task prompt + repo slice
    # FreeHand starts leaner by inspecting files lazily via shell rather than pre-loading context
    initial_load_factor = 0.55 if harness.id == "freehand" else (0.75 if harness.id == "pi" else 1.0)
    working_context = harness.preamble_tokens + int(initial_repo_context_tokens * initial_load_factor)
    peak_context = working_context

    total_fresh = 0
    total_cached = 0
    total_out = 0
    cache_busts = 0
    per_turn: list[TurnTokenAccounting] = []

    for t in range(1, total_turns + 1):
        is_poll_turn = t > base_turns
        cache_busted = False

        if t == 1:
            fresh_in = working_context
            cached_in = 0
        else:
            # New delta added this turn (previous assistant output + tool response)
            step_delta = avg_assistant_output_tokens + (
                420 if is_poll_turn else avg_tool_output_tokens
            )
            if t == 2 and artifact_drag_tokens > 0:
                step_delta += artifact_drag_tokens

            # FreeHand self-manages memory.md cleanly at natural boundaries (~every 8 turns on long tasks)
            if harness.self_managed_memory and working_context > 36_000 and t % 6 == 0:
                # Agent summarizes state into `.freehand/memory.md` and prunes stale tool logs
                # (1 intentional boundary reset keeping working set compact)
                working_context = harness.preamble_tokens + 6_500 + step_delta
                fresh_in = working_context
                cached_in = 0
                cache_busted = True
                cache_busts += 1
            elif (
                harness.auto_compaction_threshold_ratio is not None
                and working_context + step_delta >= int(compaction_window_tokens * harness.auto_compaction_threshold_ratio)
            ):
                # Automatic threshold compaction invalidates the entire KV prefix mid-task
                working_context = harness.preamble_tokens + int(working_context * 0.48) + step_delta
                fresh_in = working_context
                cached_in = 0
                cache_busted = True
                cache_busts += 1
            else:
                cached_in = working_context
                fresh_in = step_delta
                working_context += step_delta

        out_toks = 140 if is_poll_turn else avg_assistant_output_tokens
        if harness.id == "structured_cli":
            # Structured CLI emits extra todo_write / verbose JSON tool argument tokens
            out_toks = int(out_toks * 1.25)

        peak_context = max(peak_context, working_context)
        total_fresh += fresh_in
        total_cached += cached_in
        total_out += out_toks
        per_turn.append(
            TurnTokenAccounting(
                turn=t,
                fresh_input_tokens=fresh_in,
                cached_input_tokens=cached_in,
                output_tokens=out_toks,
                context_length_tokens=working_context,
                cache_busted=cache_busted,
                polling_overhead_turn=is_poll_turn,
            )
        )

    # Structured CLI spawns a read-only researcher subagent on hard multi-file tasks
    # (HarnessTax arXiv:2612.05657 documents ~2x-3x subagent cost inflation with independent context)
    subagent_extra = 0
    if harness.uses_subagents_on_hard_tasks and is_hard_task:
        subagent_extra = int((harness.preamble_tokens + initial_repo_context_tokens * 0.45) * 2.2)
        total_fresh += int(subagent_extra * 0.25)
        total_cached += int(subagent_extra * 0.75)
        total_out += 1_400

    return SessionTraceAccounting(
        harness_id=harness.id,
        turns_executed=total_turns,
        preamble_tokens=harness.preamble_tokens,
        peak_context_tokens=peak_context,
        total_fresh_input_tokens=total_fresh,
        total_cached_input_tokens=total_cached,
        total_output_tokens=total_out,
        cache_bust_events=cache_busts,
        fixed_timeout_poll_turns=extra_poll_turns,
        subagent_extra_tokens=subagent_extra,
        per_turn=per_turn,
    )
