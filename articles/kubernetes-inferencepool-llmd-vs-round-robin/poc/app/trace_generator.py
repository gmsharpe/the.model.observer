#!/usr/bin/env python3
"""Deterministic 32-turn multi-agent conversation trace generator.

Synthesizes realistic interleaved coding and tool-use agent traces sharing
4,096-token system + MCP tool-catalog preambles that grow turn-by-turn
from 4,096 tokens up to ~20,000 tokens, hashed into PagedAttention blocks.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
from typing import Any


DEFAULT_BLOCK_SIZE = 16
DEFAULT_HASH_SEED = "42"
DEFAULT_SYSTEM_PREFIX_TOKENS = 4096
DEFAULT_TURN_DELTA_TOKENS = 384


@dataclass(frozen=True)
class AgentTurnRequest:
    """Single turn emitted by a multi-turn coding/tool-use AI agent.

    Attributes:
        request_id: Unique monotonic trace identifier.
        session_id: Logical multi-turn agent conversation identifier.
        persona_id: Shared tool-schema / system-prompt cohort identifier.
        turn_index: 1-based turn index within the 32-turn conversation.
        prompt_tokens: Total cumulative prompt tokens sent on this turn.
        delta_tokens: Newly appended user/tool-output tokens on this turn.
        output_tokens: Simulated assistant completion tokens generated.
        block_size: PagedAttention KV-cache block size in tokens.
        prefix_block_hashes: Chained rolling hashes for every full token block.
    """

    request_id: str
    session_id: str
    persona_id: str
    turn_index: int
    prompt_tokens: int
    delta_tokens: int
    output_tokens: int
    block_size: int
    prefix_block_hashes: list[str]

    def to_payload(self) -> dict[str, Any]:
        """Serialize into an OpenAI-compatible chat request with block metadata."""
        return asdict(self)


def compute_chained_block_hashes(
    token_chunks: list[str],
    *,
    block_size: int = DEFAULT_BLOCK_SIZE,
    hash_seed: str = DEFAULT_HASH_SEED,
) -> list[str]:
    """Compute vLLM-style parent-chained PagedAttention block hashes.

    Each block hash depends on the previous block's hash, the replica's
    `block_size`, and `PYTHONHASHSEED` (`hash_seed`). If either parameter
    drifts on a replica, downstream block hashes diverge silently.

    Args:
        token_chunks: Ordered list of canonical per-block semantic tokens.
        block_size: Tokens per KV-cache block (default 16).
        hash_seed: Deterministic seed analogous to `PYTHONHASHSEED`.

    Returns:
        Ordered list of 16-char hexadecimal chained block digests.
    """
    parent_digest = f"root:{hash_seed}:bs={block_size}"
    digests: list[str] = []
    for idx, chunk in enumerate(token_chunks):
        raw = f"{parent_digest}|{idx}|{chunk}".encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()[:16]
        digests.append(digest)
        parent_digest = digest
    return digests


def generate_multiturn_agent_traces(
    num_sessions: int = 16,
    turns_per_session: int = 32,
    *,
    num_personas: int = 4,
    system_prefix_tokens: int = DEFAULT_SYSTEM_PREFIX_TOKENS,
    turn_delta_tokens: int = DEFAULT_TURN_DELTA_TOKENS,
    block_size: int = DEFAULT_BLOCK_SIZE,
    hash_seed: str = DEFAULT_HASH_SEED,
) -> list[AgentTurnRequest]:
    """Build an interleaved 32-turn multi-agent trace corpus.

    Sessions are interleaved round-by-round (all active sessions emit turn `t`
    before turn `t+1`) to mirror production multi-tenant Kubernetes traffic
    where stateless round-robin load balancers scatter turns across GPU pods.

    Args:
        num_sessions: Number of concurrent multi-turn agent sessions.
        turns_per_session: Total turns per session (default 32).
        num_personas: Number of shared system-prompt + MCP toolset templates.
        system_prefix_tokens: Shared turn-1 prompt size in tokens (default 4,096).
        turn_delta_tokens: New tool/user context added each turn (default 512).
        block_size: PagedAttention block size in tokens (default 16).
        hash_seed: Deterministic hash seed matching `PYTHONHASHSEED`.

    Returns:
        Deterministic interleaved list of `AgentTurnRequest` objects.
    """
    # 1,024-token shared base system prompt + 3,072-token per-session repo/workspace context
    # (mirrors real multi-tenant coding agents where different users work on distinct repos)
    shared_org_blocks = (system_prefix_tokens // 4) // block_size
    session_repo_blocks = (system_prefix_tokens - shared_org_blocks * block_size) // block_size
    delta_blocks = max(1, turn_delta_tokens // block_size)

    # Pre-build per-session growing block sequences so turn t+1 strictly extends turn t
    session_chunks: dict[str, list[str]] = {}
    for s_idx in range(num_sessions):
        session_id = f"agent-sess-{s_idx:02d}"
        persona_id = f"persona-{s_idx % num_personas:02d}"
        chunks = [f"org_sys_blk_{b}" for b in range(shared_org_blocks)]
        chunks.extend(f"{session_id}_{persona_id}_repo_blk_{b}" for b in range(session_repo_blocks))
        session_chunks[session_id] = chunks

    traces: list[AgentTurnRequest] = []
    req_seq = 0

    for turn_idx in range(1, turns_per_session + 1):
        # Rotate starting session index slightly each turn to prevent artificial
        # phase-lock alignment between 16 sessions and 4 round-robin replicas.
        offset = (turn_idx * 3) % num_sessions
        ordered_sessions = [
            (offset + i) % num_sessions for i in range(num_sessions)
        ]
        for s_idx in ordered_sessions:
            req_seq += 1
            session_id = f"agent-sess-{s_idx:02d}"
            persona_id = f"persona-{s_idx % num_personas:02d}"
            chunks = session_chunks[session_id]

            if turn_idx == 1:
                delta_tok = system_prefix_tokens
            else:
                # Append unique tool call + diff output blocks for this turn
                for b in range(delta_blocks):
                    chunks.append(f"{session_id}_t{turn_idx:02d}_blk_{b}")
                delta_tok = delta_blocks * block_size

            # Deterministic assistant completion length (128..240 tokens, mean ~184)
            output_tokens = 128 + ((s_idx * 17 + turn_idx * 29) % 113)
            block_hashes = compute_chained_block_hashes(
                chunks, block_size=block_size, hash_seed=hash_seed
            )
            prompt_tokens = len(chunks) * block_size

            traces.append(
                AgentTurnRequest(
                    request_id=f"req-{req_seq:04d}",
                    session_id=session_id,
                    persona_id=persona_id,
                    turn_index=turn_idx,
                    prompt_tokens=prompt_tokens,
                    delta_tokens=delta_tok,
                    output_tokens=output_tokens,
                    block_size=block_size,
                    prefix_block_hashes=block_hashes,
                )
            )

    return traces


def write_traces_jsonl(traces: list[AgentTurnRequest], output_path: Path) -> Path:
    """Persist traces as newline-delimited JSON for inspection and replay.

    Args:
        traces: Sequence of generated multi-turn requests.
        output_path: Destination `.jsonl` file path.

    Returns:
        Resolved path written to disk.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as fh:
        for item in traces:
            fh.write(json.dumps(item.to_payload()) + "\n")
    return output_path


if __name__ == "__main__":
    poc_root = Path(__file__).resolve().parents[1]
    out_file = poc_root / "data" / "agent_traces_32turn.jsonl"
    corpus = generate_multiturn_agent_traces()
    write_traces_jsonl(corpus, out_file)
    avg_prompt = sum(t.prompt_tokens for t in corpus) / len(corpus)
    print(
        f"Generated {len(corpus)} turns across 16 sessions -> {out_file} "
        f"(avg prompt={avg_prompt:.0f} tokens, max={max(t.prompt_tokens for t in corpus)})"
    )
