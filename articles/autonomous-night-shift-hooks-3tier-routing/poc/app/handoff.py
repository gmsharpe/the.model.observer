"""Shift-worker HANDOFF.md contract, KV-prefix order linter, and 3-tier subagent roster loader.

Implements Anthropic's shift-worker continuity pattern and strict `Tools -> System -> Messages`
prompt-prefix ordering so Haiku (explorer), Sonnet (implementer), and Opus (reviewer) operate
in isolated, least-privilege contexts without mid-thread cache invalidation.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

from hooks.common import ANSI_ESCAPE_RE, estimate_tokens

# Required structured headings that every autonomous shift must populate before stopping
REQUIRED_HANDOFF_SECTIONS: tuple[str, ...] = (
    "completed_tasks",
    "verification_receipts",
    "next_shift_blockers",
)

# Canonical Anthropic prompt-cache matching hierarchy (static items MUST precede dynamic ones)
CANONICAL_PREFIX_ORDER: tuple[str, ...] = (
    "tools_schema",
    "system_prompt",
    "skills_catalog",
    "static_repo_rules",
    "handoff_delta",
    "turn_messages",
)

STATIC_SEGMENT_KINDS: frozenset[str] = frozenset(
    {"tools_schema", "system_prompt", "skills_catalog", "static_repo_rules"}
)
DYNAMIC_SEGMENT_KINDS: frozenset[str] = frozenset(
    {"timestamp", "git_status", "turn_counter", "handoff_delta", "turn_messages", "tool_output"}
)

# Expected least-privilege tool posture for each model tier
READ_ONLY_TOOLS: frozenset[str] = frozenset({"Read", "Grep", "Glob"})
MUTATING_TOOLS: frozenset[str] = frozenset({"Edit", "Write", "MultiEdit", "Bash"})

# Keep HANDOFF.md compact so appending it to Tier 2 / Tier 3 message tails stays inexpensive
MAX_HANDOFF_TOKENS = 1_200


@dataclass(frozen=True)
class SubagentSpec:
    """Parsed frontmatter specification for one 3-tier Claude Code subagent.

    Attributes:
        name: Subagent identifier from YAML frontmatter.
        model: Target Claude tier (`haiku`, `sonnet`, or `opus`).
        tools: Tuple of explicitly allowed tool names.
        description: Short routing description for subagent dispatch.
        source_file: Filename of the `.md` definition under `app/agents/`.
    """

    name: str
    model: str
    tools: tuple[str, ...]
    description: str
    source_file: str


def build_handoff_document(
    *,
    shift_id: str,
    completed_tasks: list[str],
    verification_receipts: list[str],
    next_shift_blockers: list[str],
) -> str:
    """Render a clean, tail-appendable `HANDOFF.md` shift-continuity document.

    Args:
        shift_id: Identifier of the completed or paused shift (e.g., `"shift-2026-12-23-01"`).
        completed_tasks: Bullet items describing verified work completed during this shift.
        verification_receipts: Concrete command receipts (e.g., `pytest -q: 18 passed`).
        next_shift_blockers: Open blockers or `"None"` when all work is green.

    Returns:
        Formatted Markdown string satisfying `validate_handoff_markdown()`.
    """
    tasks_md = "\n".join(f"- {item}" for item in completed_tasks) or "- None"
    receipts_md = "\n".join(f"- {item}" for item in verification_receipts) or "- None"
    blockers_md = "\n".join(f"- {item}" for item in next_shift_blockers) or "- None"
    return (
        f"# Shift Handoff ({shift_id})\n\n"
        f"## completed_tasks\n{tasks_md}\n\n"
        f"## verification_receipts\n{receipts_md}\n\n"
        f"## next_shift_blockers\n{blockers_md}\n"
    )


def validate_handoff_markdown(text: str, *, max_tokens: int = MAX_HANDOFF_TOKENS) -> dict[str, Any]:
    """Validate that a `HANDOFF.md` document is complete, ANSI-free, secret-free, and compact.

    Args:
        text: Raw Markdown contents of `HANDOFF.md`.
        max_tokens: Token ceiling preventing handoff files from bloating downstream shifts.

    Returns:
        Dictionary with `valid` (bool), `errors` (list[str]), `token_count` (int), and
        `sections_found` (list[str]).
    """
    errors: list[str] = []
    sections_found: list[str] = []

    for section in REQUIRED_HANDOFF_SECTIONS:
        # Match `## section_name` followed by at least one non-empty content line
        pattern = re.compile(rf"(?im)^##\s+{re.escape(section)}\s*$\n(.*?)(?=^##\s+|\Z)", re.DOTALL)
        match = pattern.search(text)
        if not match or not match.group(1).strip():
            errors.append(f"HANDOFF.md missing non-empty `## {section}` section.")
        else:
            sections_found.append(section)

    if ANSI_ESCAPE_RE.search(text):
        errors.append("HANDOFF.md contains raw ANSI escape sequences; strip color codes before writing.")

    # Reject accidental API key leakage into persisted shift handoff files
    if re.search(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}\b", text):
        errors.append("HANDOFF.md appears to contain a raw API secret token.")

    tokens = estimate_tokens(text)
    if tokens > max_tokens:
        errors.append(f"HANDOFF.md is {tokens} tokens (exceeds {max_tokens}-token shift-tail cap).")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "token_count": tokens,
        "sections_found": sections_found,
    }


def validate_prefix_hygiene(segments: list[dict[str, Any]]) -> dict[str, Any]:
    """Lint prompt segment ordering against Anthropic's `Tools -> System -> Messages` cache hierarchy.

    Any dynamic segment (such as a live timestamp, `git status` snapshot, or mutable
    turn counter) placed before static tool/system/skill segments invalidates every
    downstream token in the KV prefix cache on every turn.

    Args:
        segments: Ordered list of dicts with keys `kind` (str), `tokens` (int), and
            optional `is_dynamic` (bool).

    Returns:
        Dictionary with `cache_safe` (bool), `invalidated_tokens` (int), `total_tokens` (int),
        `first_dynamic_index` (int | None), and `violations` (list[str]).
    """
    violations: list[str] = []
    seen_dynamic = False
    first_dynamic_idx: int | None = None
    first_dynamic_kind: str = ""
    invalidated_tokens = 0
    total_tokens = sum(int(seg.get("tokens", 0)) for seg in segments)

    for idx, seg in enumerate(segments):
        kind = str(seg.get("kind", "unknown"))
        tokens = int(seg.get("tokens", 0))
        is_dynamic = bool(seg.get("is_dynamic", kind in DYNAMIC_SEGMENT_KINDS))

        if is_dynamic and not seen_dynamic:
            seen_dynamic = True
            first_dynamic_idx = idx
            first_dynamic_kind = kind
        elif not is_dynamic and seen_dynamic:
            # Every static token appearing after a dynamic segment loses 0.1x cache reuse
            invalidated_tokens += tokens
            violations.append(
                f"Static segment '{kind}' ({tokens} tok) sits after dynamic '{first_dynamic_kind}' "
                f"(index {first_dynamic_idx}); move '{first_dynamic_kind}' to the message tail."
            )

    return {
        "cache_safe": len(violations) == 0,
        "invalidated_tokens": invalidated_tokens,
        "total_tokens": total_tokens,
        "first_dynamic_index": first_dynamic_idx,
        "violations": violations,
    }


def _parse_agent_frontmatter(md_path: Path) -> SubagentSpec:
    """Parse minimal YAML frontmatter from a Claude Code `.claude/agents/*.md` file."""
    text = md_path.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
    if not match:
        raise ValueError(f"Missing YAML frontmatter in {md_path.name}")

    fm = match.group(1)
    name = ""
    model = ""
    description = ""
    tools: list[str] = []
    in_tools = False

    for line in fm.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if in_tools and stripped.startswith("- "):
            tools.append(stripped[2:].strip())
            continue
        in_tools = False
        if stripped.startswith("name:"):
            name = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("model:"):
            model = stripped.split(":", 1)[1].strip().lower()
        elif stripped.startswith("description:"):
            description = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("tools:"):
            inline = stripped.split(":", 1)[1].strip()
            if inline.startswith("[") and inline.endswith("]"):
                tools = [t.strip() for t in inline[1:-1].split(",") if t.strip()]
            else:
                in_tools = True

    return SubagentSpec(
        name=name,
        model=model,
        tools=tuple(tools),
        description=description,
        source_file=md_path.name,
    )


def load_subagent_roster(agents_dir: Path | None = None) -> dict[str, Any]:
    """Load and audit the 3-tier subagent roster (`haiku`, `sonnet`, `opus`) for least privilege.

    Verifies that Tier 1 (`haiku` explorer) and Tier 3 (`opus` reviewer) are strictly
    read-only while Tier 2 (`sonnet` implementer) owns scoped edit/shell tools, ensuring
    no mid-conversation model switching is required.

    Args:
        agents_dir: Directory containing `tier*.md` subagent definitions (defaults to `app/agents/`).

    Returns:
        Dictionary with `roster` (list of agent dicts), `models_present` (list[str]),
        `least_privilege_valid` (bool), and `errors` (list[str]).
    """
    target_dir = agents_dir or (Path(__file__).resolve().parent / "agents")
    specs = [_parse_agent_frontmatter(path) for path in sorted(target_dir.glob("*.md"))]
    errors: list[str] = []

    models_present = [spec.model for spec in specs]
    for required_model in ("haiku", "sonnet", "opus"):
        if required_model not in models_present:
            errors.append(f"Missing required model tier '{required_model}' in subagent roster.")

    for spec in specs:
        tool_set = set(spec.tools)
        if spec.model in {"haiku", "opus"}:
            forbidden = sorted(tool_set & MUTATING_TOOLS)
            if forbidden:
                errors.append(
                    f"Subagent '{spec.name}' ({spec.model}) grants mutating tool(s) {forbidden}; must be read-only."
                )
        elif spec.model == "sonnet":
            if not (tool_set & {"Edit", "Write"}):
                errors.append(f"Subagent '{spec.name}' (sonnet) must allow Edit/Write for scoped implementation.")

    return {
        "roster": [
            {
                "name": s.name,
                "model": s.model,
                "tools": list(s.tools),
                "read_only": not bool(set(s.tools) & MUTATING_TOOLS),
                "source_file": s.source_file,
            }
            for s in specs
        ],
        "models_present": models_present,
        "least_privilege_valid": len(errors) == 0,
        "errors": errors,
    }
