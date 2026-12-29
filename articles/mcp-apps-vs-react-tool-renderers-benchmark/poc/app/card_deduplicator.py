#!/usr/bin/env python3
"""Turn-scoped `cardKey` deduplication reducer and `splitMCPAppTools` isolation engine.

Replays the 5-turn multi-tool RAG SSE trace (`poc/data/rag_5turn_trace.json`) under:
1. Naive streaming handler (appends on every tool part / partial chunk and exposes all
   UI-local tools to the LLM context).
2. Hardened production handler (deterministic `(turn_id, tool_call_id, resource_uri)`
   `cardKey` upsert reducer + `@ai-sdk/mcp` `splitMCPAppTools` app-only tool isolation).

Supports CLI perturbation flags (`--disable-dedup`, `--disable-tool-split`) for
Break-It-On-Purpose lab verification.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import sys
from typing import Any

DEFAULT_TRACE_PATH = Path(__file__).resolve().parents[1] / "data" / "rag_5turn_trace.json"
DEFAULT_OUTPUT_PATH = Path(__file__).resolve().parents[1] / "outputs" / "dedup_audit.json"


@dataclass(frozen=True)
class SplitToolsResult:
    """Partitioned MCP tool registry mirroring `@ai-sdk/mcp` `splitMCPAppTools`.

    Separates tools advertised in the LLM's system prompt from UI-local controls
    (`visibility == ["app"]`) invoked directly by widgets over `postMessage`.
    """

    model_visible_tools: list[str]
    app_only_tools: list[str]
    all_tool_schema_tokens: int
    model_visible_schema_tokens: int
    saved_schema_tokens_per_turn: int


def split_mcp_app_tools(tool_registry: list[dict[str, Any]]) -> SplitToolsResult:
    """Partition MCP tools into model-visible vs. app-only lists to curb context bloat.

    Args:
        tool_registry: Tool definitions from `rag_5turn_trace.json`, each containing
            `name`, `visibility` (`["model", "app"]` or `["app"]`), and `estimated_schema_tokens`.

    Returns:
        `SplitToolsResult` summarizing tool names and per-turn prompt token savings.
    """
    model_visible: list[str] = []
    app_only: list[str] = []
    total_tokens = 0
    visible_tokens = 0

    for tool in tool_registry:
        tokens = int(tool.get("estimated_schema_tokens", 150))
        total_tokens += tokens
        vis = set(tool.get("visibility", ["model", "app"]))
        # App-only controls (pagination, series filter, row sort) belong to the iframe, not the LLM.
        if "model" in vis:
            model_visible.append(tool["name"])
            visible_tokens += tokens
        else:
            app_only.append(tool["name"])

    return SplitToolsResult(
        model_visible_tools=model_visible,
        app_only_tools=app_only,
        all_tool_schema_tokens=total_tokens,
        model_visible_schema_tokens=visible_tokens,
        saved_schema_tokens_per_turn=total_tokens - visible_tokens,
    )


def compute_card_key(turn_id: str, tool_call_id: str, resource_uri: str) -> str:
    """Build a deterministic, turn-scoped composite React/card key for idempotent upserts.

    Args:
        turn_id: Conversation turn identifier (e.g., `turn-02`) preserving turn history.
        tool_call_id: Stable tool invocation ID shared across partial chunks and final result.
        resource_uri: Canonical `ui://` resource URI emitted in `_meta.ui.resourceUri`.

    Returns:
        Composite string key formatted as `<turn_id>::<tool_call_id>::<resource_uri>`.
    """
    normalized_call_id = tool_call_id.strip().lower()
    normalized_uri = resource_uri.strip().lower()
    return f"{turn_id.strip().lower()}::{normalized_call_id}::{normalized_uri}"


def replay_streaming_reducer(
    trace: dict[str, Any],
    enable_card_key_dedup: bool = True,
    enable_tool_split: bool = True,
) -> dict[str, Any]:
    """Replay all 5 turns through either the naive or hardened card state reducer.

    Args:
        trace: Parsed 5-turn RAG trace dictionary from `rag_5turn_trace.json`.
        enable_card_key_dedup: When True, upserts partial chunks in place using `cardKey`.
            When False, mimics a naive array-append React `useChat` handler.
        enable_tool_split: When True, routes `ui/app-action` events in-place to their parent
            card without pushing new tool turns to the LLM context.

    Returns:
        Dictionary recording expected logical cards, rendered DOM/iframe cards,
        duplicate cards spawned, iframe remount/flicker events, and 5-turn schema token waste.
    """
    split_res = split_mcp_app_tools(trace["tool_registry"])
    app_only_set = set(split_res.app_only_tools)

    cards_by_key: dict[str, dict[str, Any]] = {}
    naive_cards: list[dict[str, Any]] = []
    # Map parent_tool_call_id -> canonical card_key so app-only UI clicks mutate the right card.
    call_to_key: dict[str, str] = {}

    remount_flicker_events = 0
    app_only_model_reentries = 0
    expected_logical_keys: set[str] = set()

    for turn in trace["turns"]:
        turn_id = turn["turn_id"]
        for ev in turn["events"]:
            method = ev["method"]
            tool_name = ev["tool_name"]
            tool_call_id = ev["tool_call_id"]
            resource_uri = ev["resource_uri"]
            is_app_action = (method == "ui/app-action") or (tool_name in app_only_set)

            if not is_app_action:
                expected_logical_keys.add(compute_card_key(turn_id, tool_call_id, resource_uri))

            if enable_card_key_dedup:
                if is_app_action and enable_tool_split:
                    # App-only UI click updates the existing card in place with zero LLM re-entry.
                    parent_id = ev.get("parent_tool_call_id", "")
                    parent_key = call_to_key.get(parent_id)
                    if parent_key and parent_key in cards_by_key:
                        cards_by_key[parent_key]["app_updates"] += 1
                    continue

                if is_app_action and not enable_tool_split:
                    # Without splitMCPAppTools, UI clicks leak back into the LLM tool loop.
                    app_only_model_reentries += 1
                    ckey = compute_card_key(turn_id, tool_call_id, resource_uri)
                    cards_by_key[ckey] = {
                        "card_key": ckey,
                        "tool_name": tool_name,
                        "status": "leaked_app_action",
                        "app_updates": 0,
                    }
                    continue

                ckey = compute_card_key(turn_id, tool_call_id, resource_uri)
                call_to_key[tool_call_id] = ckey
                if ckey not in cards_by_key:
                    cards_by_key[ckey] = {
                        "card_key": ckey,
                        "tool_name": tool_name,
                        "status": "streaming" if method == "ui/notifications/tool-input-partial" else "settled",
                        "partial_updates": 1 if method == "ui/notifications/tool-input-partial" else 0,
                        "app_updates": 0,
                    }
                else:
                    # Deterministic key preserves the live iframe instance (zero remount flicker).
                    cards_by_key[ckey]["status"] = "settled" if ev.get("is_final") else "streaming"
                    if method == "ui/notifications/tool-input-partial":
                        cards_by_key[ckey]["partial_updates"] += 1
            else:
                # Naive append-on-event reducer: partial deltas & overlapping tool calls spawn duplicates/remounts.
                if is_app_action and not enable_tool_split:
                    app_only_model_reentries += 1
                if method == "ui/notifications/tool-input-partial":
                    # Changing partial args under unstable index keys forces an iframe teardown/remount.
                    remount_flicker_events += 1
                    naive_cards.append(
                        {
                            "index_key": len(naive_cards),
                            "tool_call_id": tool_call_id,
                            "method": method,
                        }
                    )
                elif method == "tools/result":
                    remount_flicker_events += 1
                    naive_cards.append(
                        {
                            "index_key": len(naive_cards),
                            "tool_call_id": tool_call_id,
                            "method": method,
                        }
                    )
                elif is_app_action and not enable_tool_split:
                    naive_cards.append(
                        {
                            "index_key": len(naive_cards),
                            "tool_call_id": tool_call_id,
                            "method": method,
                        }
                    )

    expected_cards = len(expected_logical_keys)
    rendered_cards = len(cards_by_key) if enable_card_key_dedup else len(naive_cards)
    duplicate_cards = max(0, rendered_cards - expected_cards)
    duplicate_rate_pct = round((duplicate_cards / max(1, rendered_cards)) * 100.0, 1)

    turns_count = len(trace["turns"])
    schema_tokens_5turn = (
        split_res.model_visible_schema_tokens * turns_count
        if enable_tool_split
        else split_res.all_tool_schema_tokens * turns_count
    )
    wasted_schema_tokens_5turn = (
        0 if enable_tool_split else split_res.saved_schema_tokens_per_turn * turns_count
    )

    return {
        "enable_card_key_dedup": enable_card_key_dedup,
        "enable_tool_split": enable_tool_split,
        "expected_logical_cards": expected_cards,
        "rendered_cards": rendered_cards,
        "duplicate_cards": duplicate_cards,
        "duplicate_card_rate_pct": duplicate_rate_pct,
        "iframe_remount_flicker_events": remount_flicker_events,
        "app_only_llm_reentries": app_only_model_reentries,
        "model_visible_tools_count": len(split_res.model_visible_tools)
        if enable_tool_split
        else len(trace["tool_registry"]),
        "app_only_tools_isolated": len(split_res.app_only_tools) if enable_tool_split else 0,
        "schema_tokens_5turn": schema_tokens_5turn,
        "wasted_schema_tokens_5turn": wasted_schema_tokens_5turn,
    }


def run_dedup_audit(
    trace_path: Path = DEFAULT_TRACE_PATH,
    enable_dedup: bool = True,
    enable_tool_split: bool = True,
) -> dict[str, Any]:
    """Run paired baseline vs. hardened deduplication comparison and return structured audit JSON.

    Args:
        trace_path: Path to the deterministic 5-turn RAG trace fixture.
        enable_dedup: Active posture flag for the evaluated target run.
        enable_tool_split: Active `splitMCPAppTools` flag for the evaluated target run.

    Returns:
        Structured dictionary comparing naive streaming, dedup-only, and full hardened postures.
    """
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    naive_posture = replay_streaming_reducer(trace, enable_card_key_dedup=False, enable_tool_split=False)
    dedup_only_posture = replay_streaming_reducer(trace, enable_card_key_dedup=True, enable_tool_split=False)
    hardened_posture = replay_streaming_reducer(trace, enable_card_key_dedup=True, enable_tool_split=True)
    active_posture = replay_streaming_reducer(
        trace, enable_card_key_dedup=enable_dedup, enable_tool_split=enable_tool_split
    )

    passed = (
        active_posture["duplicate_cards"] == 0
        and active_posture["iframe_remount_flicker_events"] == 0
        and active_posture["app_only_llm_reentries"] == 0
    )

    return {
        "audit": "card_deduplication_and_tool_split",
        "dataset_id": trace["dataset_id"],
        "turns_replayed": len(trace["turns"]),
        "active_run_passed": passed,
        "active_posture": active_posture,
        "comparison": {
            "naive_append_no_split": naive_posture,
            "card_key_dedup_only": dedup_only_posture,
            "card_key_plus_split_mcp_tools": hardened_posture,
        },
    }


def main() -> int:
    """CLI entrypoint for deduplication verification and Break-It-On-Purpose perturbations.

    Args:
        None (parses command-line flags via `argparse`).

    Returns:
        Process exit code (`0` when active posture passes with 0 duplicates/flickers, `2` on failure).
    """
    parser = argparse.ArgumentParser(description="Audit multi-turn cardKey deduplication and splitMCPAppTools.")
    parser.add_argument("--trace", type=Path, default=DEFAULT_TRACE_PATH)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--disable-dedup", action="store_true", help="Break-It-On-Purpose: revert to naive index append.")
    parser.add_argument("--disable-tool-split", action="store_true", help="Break-It-On-Purpose: expose app-only tools to LLM.")
    parser.add_argument("--no-write", action="store_true", help="Print JSON audit without overwriting outputs/dedup_audit.json.")
    args = parser.parse_args()

    result = run_dedup_audit(
        trace_path=args.trace,
        enable_dedup=not args.disable_dedup,
        enable_tool_split=not args.disable_tool_split,
    )
    if not args.no_write:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(result, indent=2))
    return 0 if result["active_run_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
