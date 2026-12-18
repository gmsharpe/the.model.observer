#!/usr/bin/env python3
"""Local mock MCP server with an append-only SQLite WAL idempotency audit ledger and fault injector.

Implements the physical operational-ambiguity boundary formalized in arXiv:2612.02524:
- Records every committed external write in an append-only SQLite table (`mcp_commits`)
  configured with `PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;`.
- When `idempotency_key` is supplied, duplicate retries hit a `UNIQUE` index and return
  the original receipt without creating a second external mutation.
- When `idempotency_key` is omitted (or broken by wall-clock timestamps), retries insert a
  second physical row—giving an exact count of duplicate external side effects.
- Supports configurable fault injection (`sigkill_turn6_pre_commit`,
  `sigkill_turn6_post_commit`, `timeout_30s_ambiguous_commit`).
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import sqlite3
import time
from typing import Any


class WorkerSigkillError(RuntimeError):
    """Simulated hard worker SIGKILL (process RAM wiped, disk WAL survives)."""

    def __init__(self, turn: int, phase: str, remote_committed: bool) -> None:
        super().__init__(f"SIGKILL injected at turn={turn} phase={phase} remote_committed={remote_committed}")
        self.turn = turn
        self.phase = phase
        self.remote_committed = remote_committed


class AmbiguousTimeoutError(TimeoutError):
    """Simulated 30-second socket timeout after remote MCP commit (arXiv:2612.02524)."""

    def __init__(self, turn: int, timeout_s: float, remote_committed: bool) -> None:
        super().__init__(
            f"MCP timeout ({timeout_s:.1f}s) at turn={turn}; remote_committed={remote_committed}"
        )
        self.turn = turn
        self.timeout_s = timeout_s
        self.remote_committed = remote_committed


@dataclass(frozen=True)
class FaultProfile:
    name: str
    description: str
    sigkill_turn: int | None
    sigkill_phase: str | None
    timeout_turn: int | None
    timeout_simulated_s: float
    remote_commit_before_fault: bool


def load_fault_profiles(data_dir: Path | None = None) -> dict[str, FaultProfile]:
    base = data_dir or (Path(__file__).resolve().parent.parent / "data")
    raw = json.loads((base / "mcp_fault_profiles.json").read_text(encoding="utf-8"))
    out: dict[str, FaultProfile] = {}
    for name, cfg in raw["profiles"].items():
        out[name] = FaultProfile(
            name=name,
            description=cfg["description"],
            sigkill_turn=cfg.get("sigkill_turn"),
            sigkill_phase=cfg.get("sigkill_phase"),
            timeout_turn=cfg.get("timeout_turn"),
            timeout_simulated_s=float(cfg.get("timeout_simulated_s", 0.0)),
            remote_commit_before_fault=bool(cfg.get("remote_commit_before_fault", False)),
        )
    return out


def deterministic_idempotency_key(workflow_id: str, turn: int, tool: str, args: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 idempotency key from workflow identity and canonical args."""
    canonical = json.dumps(
        {"workflow_id": workflow_id, "turn": turn, "tool": tool, "args": args},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


class MockMCPServer:
    """Append-only SQLite WAL audit ledger modeling a remote MCP tool server."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), isolation_level=None)
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA synchronous=FULL;")
        self.conn.execute("PRAGMA busy_timeout=5000;")
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS mcp_commits (
                commit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                workflow_id TEXT NOT NULL,
                turn INTEGER NOT NULL,
                tool TEXT NOT NULL,
                args_json TEXT NOT NULL,
                idempotency_key TEXT,
                created_at_ns INTEGER NOT NULL
            );
            """
        )
        self.conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_mcp_idem_key
            ON mcp_commits(idempotency_key)
            WHERE idempotency_key IS NOT NULL;
            """
        )
        self._fault_fired: set[tuple[str, int, str]] = set()

    def close(self) -> None:
        self.conn.close()

    def _commit_external_mutation(
        self,
        workflow_id: str,
        turn: int,
        tool: str,
        args: dict[str, Any],
        idempotency_key: str | None,
    ) -> tuple[int, bool]:
        """Persist a real external side effect in SQLite. Returns (commit_id, was_deduplicated)."""
        args_json = json.dumps(args, sort_keys=True, separators=(",", ":"))
        now_ns = time.time_ns()
        self.conn.execute("BEGIN IMMEDIATE;")
        try:
            if idempotency_key is not None:
                row = self.conn.execute(
                    "SELECT commit_id FROM mcp_commits WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if row is not None:
                    self.conn.execute("COMMIT;")
                    return int(row[0]), True

            cur = self.conn.execute(
                """
                INSERT INTO mcp_commits (workflow_id, turn, tool, args_json, idempotency_key, created_at_ns)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (workflow_id, turn, tool, args_json, idempotency_key, now_ns),
            )
            commit_id = int(cur.lastrowid)
            self.conn.execute("COMMIT;")
            return commit_id, False
        except Exception:
            self.conn.execute("ROLLBACK;")
            raise

    def invoke_tool(
        self,
        workflow_id: str,
        turn: int,
        tool: str,
        args: dict[str, Any],
        mutates_external: bool,
        fault: FaultProfile,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Execute an MCP tool call with optional one-shot fault injection."""
        fault_key = (workflow_id, turn, fault.name)

        # 1. Pre-commit SIGKILL: worker dies before remote server commits
        if (
            fault.sigkill_turn == turn
            and fault.sigkill_phase == "pre_commit"
            and fault_key not in self._fault_fired
        ):
            self._fault_fired.add(fault_key)
            raise WorkerSigkillError(turn=turn, phase="pre_commit", remote_committed=False)

        commit_id: int | None = None
        deduplicated = False
        if mutates_external:
            commit_id, deduplicated = self._commit_external_mutation(
                workflow_id=workflow_id,
                turn=turn,
                tool=tool,
                args=args,
                idempotency_key=idempotency_key,
            )

        # 2. Post-commit SIGKILL: remote write already landed on disk, local worker dies before recording outcome
        if (
            fault.sigkill_turn == turn
            and fault.sigkill_phase == "post_commit"
            and fault_key not in self._fault_fired
        ):
            self._fault_fired.add(fault_key)
            raise WorkerSigkillError(turn=turn, phase="post_commit", remote_committed=mutates_external)

        # 3. 30-second ambiguous timeout after commit (arXiv:2612.02524)
        if fault.timeout_turn == turn and fault_key not in self._fault_fired:
            self._fault_fired.add(fault_key)
            raise AmbiguousTimeoutError(
                turn=turn,
                timeout_s=fault.timeout_simulated_s,
                remote_committed=mutates_external,
            )

        return {
            "status": "ok",
            "tool": tool,
            "turn": turn,
            "commit_id": commit_id,
            "deduplicated": deduplicated,
        }

    def probe_postcondition(self, workflow_id: str, turn: int, tool: str) -> dict[str, Any]:
        """Read-before-retry postcondition probe used by Pi Durable resolution."""
        row = self.conn.execute(
            """
            SELECT commit_id, created_at_ns
            FROM mcp_commits
            WHERE workflow_id = ? AND turn = ? AND tool = ?
            ORDER BY commit_id ASC
            LIMIT 1
            """,
            (workflow_id, turn, tool),
        ).fetchone()
        if row is None:
            return {"committed": False, "commit_id": None}
        return {"committed": True, "commit_id": int(row[0]), "created_at_ns": int(row[1])}

    def audit_duplicates(self, workflow_id: str) -> dict[str, Any]:
        """Count total physical commits and duplicate external mutations for a workflow."""
        rows = self.conn.execute(
            """
            SELECT turn, tool, COUNT(*) as cnt
            FROM mcp_commits
            WHERE workflow_id = ?
            GROUP BY turn, tool
            """,
            (workflow_id,),
        ).fetchall()
        total_commits = sum(int(r[2]) for r in rows)
        duplicate_writes = sum(max(0, int(r[2]) - 1) for r in rows)
        return {
            "workflow_id": workflow_id,
            "distinct_mutating_turns": len(rows),
            "total_physical_commits": total_commits,
            "duplicate_writes": duplicate_writes,
        }
