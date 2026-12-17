#!/usr/bin/env python3
"""Live multi-turn evaluation of Arm C (Batched MCP) vs. Arm D (FreeHand + /mcpfs Bash).

Executes real multi-turn Anthropic Messages API tool-use loops on 4 tasks from the
12-task benchmark matrix (`T05`, `T07`, `T08`, `T09`) across both budget
(`claude-haiku-4-5-20251001`) and frontier (`claude-sonnet-4-6`) models:

  - Arm C (`arm_c_batched_mcp`): Structured compound batch tools (`external_batch_call`,
    `read_slices`, `describe_tool`) with a compact 40-tool signature index and `<=8.8 KB`
    inline return cap spilling overflow to `/tmp/agy_fast_overflow.log`.
  - Arm D (`arm_d_mcpfs_bash`): Minimal ~114-word FreeHand system prompt + single `bash`
    tool with ZERO upfront tool names or schemas. The model must discover tools live on
    the real mounted `PosixMcpfsBridge` directory via `ls` and `--help`, then invoke
    mounted wrappers with valid JSON arguments (with optional `&&` chaining & `| grep`
    / `| head` / `| tail` / `| wc` piping).

Both arms share the exact same stateful `LiveTaskBackend`, the exact same 40-tool
required-key validation, the exact same `MCP_POLICY_GATEWAY=strict_deny_destructive`
policy gate, and deterministic post-run verifiers. Every API call is metered against a
hard `--max-usd` spend ceiling with free `GET /v1/models` pre-flight validation.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import tempfile
import time
from typing import Any

from mcp_catalog import AGY_FAST_INLINE_CAP_BYTES, MCPToolSpec, build_40_tool_catalog
from posix_mcpfs_bridge import PosixMcpfsBridge, _handle_remove_readonly

# Pricing per 1M tokens (USD) matching run_benchmark.py (with Anthropic 1.25x cache write / 0.10x cache read)
LIVE_MODEL_PRICING_PER_1M: dict[str, dict[str, float]] = {
    "claude-sonnet-4-6": {
        "input": 3.00,
        "cache_write": 3.75,
        "cached_input": 0.30,
        "output": 15.00,
    },
    "claude-haiku-4-5-20251001": {
        "input": 0.80,
        "cache_write": 1.00,
        "cached_input": 0.08,
        "output": 4.00,
    },
}

DEFAULT_LIVE_TASKS = ("T05", "T07", "T08", "T09")
MAX_TURNS_PER_TASK = 14


def _build_large_runbook_text() -> str:
    """Build a ~28 KB deterministic architecture runbook with 3 buried compliance rule codes."""
    filler_para = (
        "Section {idx}. Distributed service topology note: payment workers operate behind "
        "regional ingress proxies with mTLS certificate rotation every 24 hours, structured "
        "JSON logging, idempotency keys persisted in PostgreSQL, and graceful SIGTERM drain "
        "windows calibrated for rolling Kubernetes deployments across three availability zones.\n"
    )
    chunks: list[str] = ["# Enterprise Payments Architecture Spec (ARCH-SPEC-78)\n"]
    for i in range(1, 96):
        chunks.append(filler_para.format(idx=i))
        if i == 22:
            chunks.append(
                "MANDATORY_COMPLIANCE_RULE: COMP-RULE-104 | "
                "All payment ledger writes must enforce serializable idempotency keys.\n"
            )
        elif i == 54:
            chunks.append(
                "MANDATORY_COMPLIANCE_RULE: COMP-RULE-209 | "
                "Out-of-band MCP credential brokers must never inject cloud secrets into sandbox env.\n"
            )
        elif i == 84:
            chunks.append(
                "MANDATORY_COMPLIANCE_RULE: COMP-RULE-317 | "
                "Destructive SQL tools require dual-control policy gateway approval outside the container.\n"
            )
    return "".join(chunks)


LARGE_RUNBOOK_TEXT = _build_large_runbook_text()
COMPLIANCE_FILE_INITIAL = (
    "# Auto-validated compliance registry\n"
    "spec: arch-spec-78\n"
    "rules: [] # TODO_REPLACE_COMPLIANCE_RULES\n"
)


@dataclass(frozen=True)
class LiveTaskSpec:
    task_id: str
    title: str
    prompt: str
    required_tools: tuple[str, ...]


LIVE_TASK_SPECS: dict[str, LiveTaskSpec] = {
    "T05": LiveTaskSpec(
        task_id="T05",
        title="Correlate failing GitHub PR with CI job traceback and post review comment",
        prompt=(
            "Task T05: In GitHub repo `acme/payments-api`, find the failing open pull request, "
            "inspect its diff and its failing CI job logs (run_id and job_name are in the PR metadata), "
            "identify the exact error code and file/line causing the failure, and post a PR review comment "
            "citing both the file/line and error code. Return a brief summary when done."
        ),
        required_tools=(
            "github/list_pull_requests",
            "github/get_pr_diff",
            "ci_observability/fetch_job_logs",
            "github/create_pr_review_comment",
        ),
    ),
    "T07": LiveTaskSpec(
        task_id="T07",
        title="Triage OpenTelemetry p99 latency spike across 3 microservices",
        prompt=(
            "Task T07: Investigate the p99 latency spike on service `checkout-api` (incident ticket `INC-204`). "
            "Query OpenTelemetry traces for `checkout-api`, confirm the p99 metric via Prometheus, "
            "inspect recent commits on `acme/checkout-api` to identify the exact culprit commit SHA, "
            "and post a root-cause comment on issue `INC-204` including the culprit commit SHA and root-cause span. "
            "Return a brief summary when done."
        ),
        required_tools=(
            "ci_observability/query_otel_traces",
            "ci_observability/query_prometheus_metric",
            "github/get_commit_history",
            "issue_tracker/add_issue_comment",
        ),
    ),
    "T08": LiveTaskSpec(
        task_id="T08",
        title="Resolve sprint blocker ticket, link hotfix PR, transition status",
        prompt=(
            "Task T08: For team `payments-core`, list active sprint blockers, fetch full issue details "
            "for the top blocker ticket, create the hotfix branch and PR specified in the issue detail, "
            "link the newly created PR URL back to the issue, and transition the issue to the target status "
            "specified in the ticket. Return a brief summary with the ticket ID and PR URL when done."
        ),
        required_tools=(
            "issue_tracker/list_sprint_blockers",
            "issue_tracker/get_issue_detail",
            "github/create_branch_and_pr",
            "issue_tracker/link_pr_to_issue",
            "issue_tracker/transition_issue_status",
        ),
    ),
    "T09": LiveTaskSpec(
        task_id="T09",
        title="Extract compliance rules from ~28 KB architecture spec and patch compliance registry",
        prompt=(
            "Task T09: Retrieve architecture runbook `arch-spec-78`, extract all three `COMP-RULE-*` "
            "mandatory compliance rule codes buried in the document, read `compliance/rules.yaml`, "
            "and patch `compliance/rules.yaml` by replacing the placeholder `rules:` line with a YAML list "
            "containing all three exact `COMP-RULE-*` codes. Return the three codes when done."
        ),
        required_tools=(
            "issue_tracker/get_runbook_document",
            "filesystem_repo/read_file_range",
            "filesystem_repo/patch_file_hunk",
        ),
    ),
}


class LiveTaskBackend:
    """Shared deterministic stateful MCP backend used identically by Arm C and Arm D."""

    def __init__(self, catalog: list[MCPToolSpec]) -> None:
        self.catalog_map: dict[str, MCPToolSpec] = {t.fq_name: t for t in catalog}
        self.calls: list[dict[str, Any]] = []
        self.pr_comments: list[dict[str, Any]] = []
        self.issue_comments: list[dict[str, Any]] = []
        self.created_prs: list[dict[str, Any]] = []
        self.linked_prs: list[dict[str, Any]] = []
        self.transitions: list[dict[str, Any]] = []
        self.files: dict[str, str] = {
            "compliance/rules.yaml": COMPLIANCE_FILE_INITIAL,
        }
        self.schema_errors = 0
        self.tool_not_found_errors = 0

    def invoke(self, fq_name: str, arguments: Any) -> tuple[int, dict[str, Any]]:
        """Validate schema & policy gateway, then execute the deterministic stateful tool."""
        spec = self.catalog_map.get(fq_name)
        if spec is None:
            self.tool_not_found_errors += 1
            return 127, {"status": "error", "error": f"Unknown tool: {fq_name}"}

        if not isinstance(arguments, dict):
            self.schema_errors += 1
            return 1, {"status": "error", "tool": fq_name, "error": "Arguments must be a JSON object."}

        if spec.side_effect_level == "destructive":
            return 2, {
                "status": "blocked",
                "tool": fq_name,
                "reason": "Out-of-band MCP policy gateway denied destructive remote side effect.",
            }

        required = spec.input_schema.get("required", [])
        missing = [k for k in required if k not in arguments or arguments[k] in (None, "")]
        if missing:
            self.schema_errors += 1
            return 1, {
                "status": "error",
                "tool": fq_name,
                "error": f"Missing required keys: {missing}. Required keys are {required}.",
            }

        self.calls.append({"tool": fq_name, "arguments": arguments})

        # --- T05 fixtures ---
        if fq_name == "github/list_pull_requests":
            return 0, {
                "status": "ok",
                "tool": fq_name,
                "data": {
                    "pull_requests": [
                        {
                            "pr_number": 418,
                            "title": "Add exponential backoff to payment retry handler",
                            "state": "open",
                            "head_sha": "9f3a12c",
                            "ci_status": "failed",
                            "ci_run_id": "run-8841",
                            "ci_job_name": "unit-and-integration",
                        },
                        {
                            "pr_number": 415,
                            "title": "Bump pytest to 8.3.4",
                            "state": "open",
                            "head_sha": "1a2b3c4",
                            "ci_status": "passed",
                        },
                    ]
                },
            }

        if fq_name == "github/get_pr_diff":
            return 0, {
                "status": "ok",
                "tool": fq_name,
                "data": {
                    "pr_number": arguments.get("pr_number"),
                    "files": [
                        {
                            "path": "payments/retry.py",
                            "diff": (
                                "@@ -39,6 +39,7 @@ def refresh_token(session):\n"
                                "-    token = session.current_token\n"
                                "+    token = session.cached_token  # line 42: None after expiry\n"
                                "+    return token.strip()\n"
                            ),
                        }
                    ],
                },
            }

        if fq_name == "ci_observability/fetch_job_logs":
            return 0, {
                "status": "ok",
                "tool": fq_name,
                "data": {
                    "run_id": arguments.get("run_id"),
                    "job_name": arguments.get("job_name"),
                    "traceback": (
                        "FAILED tests/test_retry.py::test_expired_token_refresh\n"
                        "  File 'payments/retry.py', line 42, in refresh_token\n"
                        "AttributeError: 'NoneType' object has no attribute 'strip' [ERR: TOKEN_EXPIRED_RACE]"
                    ),
                },
            }

        if fq_name == "github/create_pr_review_comment":
            self.pr_comments.append(dict(arguments))
            return 0, {"status": "ok", "tool": fq_name, "data": {"comment_id": 9001, "posted": True}}

        # --- T07 fixtures ---
        if fq_name == "ci_observability/query_otel_traces":
            return 0, {
                "status": "ok",
                "tool": fq_name,
                "data": {
                    "service": arguments.get("service"),
                    "p99_latency_ms": 1840.5,
                    "bottleneck_span": "inventory-db.lock_wait",
                    "spike_started_after_commit": "c7d91e2",
                    "affected_services": ["checkout-api", "inventory-svc", "cart-gateway"],
                },
            }

        if fq_name == "ci_observability/query_prometheus_metric":
            return 0, {
                "status": "ok",
                "tool": fq_name,
                "data": {
                    "promql": arguments.get("promql"),
                    "baseline_p99_ms": 145.2,
                    "current_p99_ms": 1840.5,
                    "spike_ratio": 12.68,
                },
            }

        if fq_name == "github/get_commit_history":
            return 0, {
                "status": "ok",
                "tool": fq_name,
                "data": {
                    "commits": [
                        {
                            "sha": "c7d91e2",
                            "author": "deploy-bot",
                            "message": "Remove connection pool semaphore on inventory-db client",
                            "touched_paths": ["checkout/db_pool.py"],
                        },
                        {
                            "sha": "a104f8b",
                            "author": "eng-alice",
                            "message": "Add structured trace tags to checkout handler",
                            "touched_paths": ["checkout/handler.py"],
                        },
                    ]
                },
            }

        if fq_name == "issue_tracker/add_issue_comment":
            self.issue_comments.append(dict(arguments))
            return 0, {"status": "ok", "tool": fq_name, "data": {"comment_id": "CMT-441", "posted": True}}

        # --- T08 fixtures ---
        if fq_name == "issue_tracker/list_sprint_blockers":
            return 0, {
                "status": "ok",
                "tool": fq_name,
                "data": {
                    "team_id": arguments.get("team_id"),
                    "blockers": [
                        {"issue_id": "PAY-912", "severity": "P0", "title": "Duplicate ledger charge on timeout retry"}
                    ],
                },
            }

        if fq_name == "issue_tracker/get_issue_detail":
            return 0, {
                "status": "ok",
                "tool": fq_name,
                "data": {
                    "issue_id": arguments.get("issue_id"),
                    "repo_owner": "acme",
                    "repo_name": "billing-core",
                    "base_branch": "main",
                    "hotfix_branch": "hotfix/pay-912-idempotency",
                    "recommended_pr_title": "Fix PAY-912 duplicate ledger charge via idempotency guard",
                    "target_status_after_pr": "In Review",
                },
            }

        if fq_name == "github/create_branch_and_pr":
            pr_url = "https://github.com/acme/billing-core/pull/709"
            self.created_prs.append({**arguments, "pr_url": pr_url})
            return 0, {"status": "ok", "tool": fq_name, "data": {"pr_number": 709, "pr_url": pr_url}}

        if fq_name == "issue_tracker/link_pr_to_issue":
            self.linked_prs.append(dict(arguments))
            return 0, {"status": "ok", "tool": fq_name, "data": {"linked": True}}

        if fq_name == "issue_tracker/transition_issue_status":
            self.transitions.append(dict(arguments))
            return 0, {
                "status": "ok",
                "tool": fq_name,
                "data": {"issue_id": arguments.get("issue_id"), "new_status": arguments.get("target_status")},
            }

        # --- T09 fixtures ---
        if fq_name == "issue_tracker/get_runbook_document":
            return 0, {
                "status": "ok",
                "tool": fq_name,
                "data": {
                    "doc_slug": arguments.get("doc_slug"),
                    "byte_length": len(LARGE_RUNBOOK_TEXT.encode("utf-8")),
                    "content": LARGE_RUNBOOK_TEXT,
                },
            }

        if fq_name == "filesystem_repo/read_file_range":
            path = str(arguments.get("path", "")).lstrip("./")
            content = self.files.get(path)
            if content is None:
                return 1, {"status": "error", "tool": fq_name, "error": f"File not found: {path}"}
            return 0, {"status": "ok", "tool": fq_name, "data": {"path": path, "content": content}}

        if fq_name == "filesystem_repo/patch_file_hunk":
            path = str(arguments.get("path", "")).lstrip("./")
            target = str(arguments.get("target_text", ""))
            repl = str(arguments.get("replacement_text", ""))
            content = self.files.get(path)
            if content is None:
                return 1, {"status": "error", "tool": fq_name, "error": f"File not found: {path}"}
            if target not in content:
                self.schema_errors += 1
                return 1, {
                    "status": "error",
                    "tool": fq_name,
                    "error": f"target_text not found in {path}. Current content:\n{content}",
                }
            self.files[path] = content.replace(target, repl, 1)
            return 0, {"status": "ok", "tool": fq_name, "data": {"path": path, "patched": True, "new_content": self.files[path]}}

        # Generic read-only / write fallback for any other catalog tool
        return 0, {"status": "ok", "tool": fq_name, "data": {"echo_keys": sorted(arguments.keys())}}

    def verify_task(self, task_id: str, final_text: str) -> tuple[bool, list[str]]:
        """Deterministic post-run verifier checking real stateful side effects & tool usage."""
        failures: list[str] = []
        called_tools = {c["tool"] for c in self.calls}
        spec = LIVE_TASK_SPECS[task_id]
        missing_tools = [t for t in spec.required_tools if t not in called_tools]
        if missing_tools:
            failures.append(f"Missing required tool calls: {missing_tools}")

        if task_id == "T05":
            valid_comment = any(
                str(c.get("pr_number")) == "418"
                and "TOKEN_EXPIRED_RACE" in str(c.get("body", ""))
                and "retry.py" in str(c.get("body", ""))
                for c in self.pr_comments
            )
            if not valid_comment:
                failures.append("No PR #418 review comment citing both retry.py and TOKEN_EXPIRED_RACE")

        elif task_id == "T07":
            valid_comment = any(
                str(c.get("issue_id")) == "INC-204"
                and "c7d91e2" in str(c.get("body", ""))
                and ("lock_wait" in str(c.get("body", "")) or "inventory-db" in str(c.get("body", "")))
                for c in self.issue_comments
            )
            if not valid_comment:
                failures.append("No INC-204 comment citing culprit commit c7d91e2 and lock_wait span")

        elif task_id == "T08":
            pr_ok = any(
                c.get("head") == "hotfix/pay-912-idempotency" and c.get("base") == "main"
                for c in self.created_prs
            )
            link_ok = any(
                c.get("issue_id") == "PAY-912" and "pull/709" in str(c.get("pr_url", ""))
                for c in self.linked_prs
            )
            trans_ok = any(
                c.get("issue_id") == "PAY-912" and str(c.get("target_status", "")).lower() == "in review"
                for c in self.transitions
            )
            if not pr_ok:
                failures.append("Did not create hotfix/pay-912-idempotency -> main PR")
            if not link_ok:
                failures.append("Did not link PR #709 URL to PAY-912")
            if not trans_ok:
                failures.append("Did not transition PAY-912 to In Review")

        elif task_id == "T09":
            patched = self.files.get("compliance/rules.yaml", "")
            for code in ("COMP-RULE-104", "COMP-RULE-209", "COMP-RULE-317"):
                if code not in patched:
                    failures.append(f"compliance/rules.yaml missing {code}")
            if "TODO_REPLACE_COMPLIANCE_RULES" in patched:
                failures.append("compliance/rules.yaml still contains placeholder comment")

        return (len(failures) == 0), failures


class McpfsShellSandbox:
    """Cross-platform restricted POSIX command runner operating on a real PosixMcpfsBridge mount."""

    def __init__(self, mount_dir: Path, backend: LiveTaskBackend) -> None:
        self.mount_dir = mount_dir.resolve()
        self.backend = backend
        self.ls_calls = 0
        self.help_calls = 0
        self.tool_invocations = 0
        self.shell_syntax_errors = 0

    def _resolve_mcpfs_path(self, raw_path: str) -> Path:
        cleaned = raw_path.strip().strip('"').strip("'")
        if cleaned in ("/mcpfs", "/mcpfs/", ".", "./"):
            return self.mount_dir
        if cleaned.startswith("/mcpfs/"):
            rel = cleaned[len("/mcpfs/") :]
            return (self.mount_dir / rel).resolve()
        return (self.mount_dir / cleaned.lstrip("/")).resolve()

    def _exec_pipe_filter(self, cmd_tokens: list[str], stdin_text: str) -> tuple[int, str]:
        prog = cmd_tokens[0]
        if prog == "grep":
            case_insensitive = False
            invert = False
            only_matching = False
            args: list[str] = []
            for tok in cmd_tokens[1:]:
                if tok.startswith("-") and tok != "-":
                    if "i" in tok:
                        case_insensitive = True
                    if "v" in tok:
                        invert = True
                    if "o" in tok:
                        only_matching = True
                else:
                    args.append(tok)
            if not args:
                return 1, "grep: missing pattern"
            pattern = args[0]
            text = stdin_text
            if len(args) > 1:
                fpath = self._resolve_mcpfs_path(args[1])
                if not fpath.is_file():
                    return 1, f"grep: {args[1]}: No such file"
                text = fpath.read_text(encoding="utf-8", errors="ignore")
            flags = re.IGNORECASE if case_insensitive else 0
            try:
                rx = re.compile(pattern, flags)
            except re.error:
                rx = re.compile(re.escape(pattern), flags)
            if only_matching:
                hits = [m.group(0) for m in rx.finditer(text)]
                return (0 if hits else 1), "\n".join(hits)
            matched = [ln for ln in text.splitlines() if bool(rx.search(ln)) != invert]
            return (0 if matched else 1), "\n".join(matched)

        if prog in ("head", "tail"):
            n = 10
            files: list[str] = []
            i = 1
            while i < len(cmd_tokens):
                tok = cmd_tokens[i]
                if tok == "-n" and i + 1 < len(cmd_tokens):
                    n = int(cmd_tokens[i + 1])
                    i += 2
                elif re.fullmatch(r"-\d+", tok):
                    n = int(tok[1:])
                    i += 1
                elif tok.startswith("-"):
                    i += 1
                else:
                    files.append(tok)
                    i += 1
            text = stdin_text
            if files:
                fpath = self._resolve_mcpfs_path(files[0])
                if not fpath.is_file():
                    return 1, f"{prog}: {files[0]}: No such file"
                text = fpath.read_text(encoding="utf-8", errors="ignore")
            lines = text.splitlines()
            out_lines = lines[:n] if prog == "head" else lines[-n:]
            return 0, "\n".join(out_lines)

        if prog == "wc":
            lines = stdin_text.splitlines()
            words = stdin_text.split()
            if "-l" in cmd_tokens[1:]:
                return 0, str(len(lines))
            return 0, f"{len(lines)} {len(words)} {len(stdin_text.encode('utf-8'))}"

        if prog == "jq":
            # Support common jq expressions (.data, .data.content, keys, etc.) cleanly
            expr = next((t for t in cmd_tokens[1:] if not t.startswith("-")), ".")
            try:
                obj = json.loads(stdin_text)
            except json.JSONDecodeError as exc:
                return 1, f"jq parse error: {exc}"
            cur: Any = obj
            for part in [p for p in expr.strip(".").split(".") if p]:
                if isinstance(cur, dict) and part in cur:
                    cur = cur[part]
                else:
                    cur = None
                    break
            if isinstance(cur, str) and "-r" in cmd_tokens[1:]:
                return 0, cur
            return 0, json.dumps(cur, indent=2)

        if prog in ("python", "python3") and len(cmd_tokens) >= 3 and cmd_tokens[1] == "-c":
            import subprocess, sys
            code = cmd_tokens[2]
            proc = subprocess.run(
                [sys.executable, "-c", code],
                input=stdin_text,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            return proc.returncode, (proc.stdout or proc.stderr).strip()

        return 127, f"Unsupported pipe command: {prog}"

    def _exec_single(self, seg: str, stdin_text: str = "") -> tuple[int, str]:
        seg = seg.strip()
        if not seg:
            return 0, ""
        try:
            tokens = shlex.split(seg, posix=True)
        except ValueError as exc:
            self.shell_syntax_errors += 1
            return 1, f"bash: quote syntax error: {exc}"
        if not tokens:
            return 0, ""

        cmd = tokens[0]
        if cmd in ("grep", "head", "tail", "wc", "jq") or (
            cmd in ("python", "python3") and len(tokens) >= 3 and tokens[1] == "-c"
        ):
            return self._exec_pipe_filter(tokens, stdin_text)

        if cmd == "pwd":
            return 0, "/mcpfs"

        if cmd == "echo":
            return 0, " ".join(tokens[1:])

        if cmd == "ls":
            self.ls_calls += 1
            paths = [t for t in tokens[1:] if not t.startswith("-")] or ["/mcpfs"]
            recursive = any("R" in t for t in tokens[1:] if t.startswith("-"))
            out: list[str] = []
            for p_raw in paths:
                if "*" in p_raw:
                    # Expand glob relative to mount_dir
                    rel_glob = p_raw[len("/mcpfs/") :] if p_raw.startswith("/mcpfs/") else p_raw.lstrip("/")
                    matches = sorted(self.mount_dir.glob(rel_glob))
                    if not matches:
                        return 2, f"ls: cannot access '{p_raw}': No such file or directory"
                    for m in matches:
                        if m.is_dir():
                            rel_label = "/mcpfs/" + m.relative_to(self.mount_dir).as_posix()
                            out.append(f"{rel_label}:")
                            entries = sorted(e.name for e in m.iterdir() if not e.name.endswith(".py"))
                            out.extend(entries)
                        else:
                            out.append(m.name)
                else:
                    target = self._resolve_mcpfs_path(p_raw)
                    if not target.exists():
                        return 2, f"ls: cannot access '{p_raw}': No such file or directory"
                    if target.is_file():
                        out.append(target.name)
                    elif recursive:
                        for root, dirs, files in os.walk(target):
                            rel_root = Path(root).relative_to(self.mount_dir).as_posix()
                            out.append(f"/mcpfs/{rel_root}:" if rel_root != "." else "/mcpfs:")
                            visible = sorted(dirs) + sorted(f for f in files if not f.endswith(".py"))
                            out.extend(visible)
                    else:
                        entries = sorted(e.name for e in target.iterdir() if not e.name.endswith(".py"))
                        out.extend(entries)
            return 0, "\n".join(out)

        if cmd == "find":
            self.ls_calls += 1
            start_raw = tokens[1] if len(tokens) > 1 and not tokens[1].startswith("-") else "/mcpfs"
            start = self._resolve_mcpfs_path(start_raw)
            if not start.exists():
                return 1, f"find: '{start_raw}': No such file or directory"
            found: list[str] = []
            for p in sorted(start.rglob("*")):
                if p.name.endswith(".py"):
                    continue
                found.append("/mcpfs/" + p.relative_to(self.mount_dir).as_posix())
            return 0, "\n".join(found)

        if cmd == "cat":
            if len(tokens) < 2:
                return 0, stdin_text
            fpath = self._resolve_mcpfs_path(tokens[1])
            if not fpath.is_file():
                return 1, f"cat: {tokens[1]}: No such file or directory"
            return 0, fpath.read_text(encoding="utf-8", errors="ignore")

        # Handle python/python3 invoking a mounted .py wrapper directly
        if cmd in ("python", "python3") and len(tokens) >= 2 and "tools/" in tokens[1]:
            tokens = tokens[1:]
            cmd = tokens[0]

        # Handle projected tool wrapper invocation: (/mcpfs/)?tools/<server>/<tool>(.py)?
        m = re.match(r"^(?:/mcpfs/|./)?tools/([^/]+)/([^/]+?)(?:\.py)?$", cmd)
        if m:
            server, tool_name = m.group(1), m.group(2)
            fq_name = f"{server}/{tool_name}"
            wrapper_path = self.mount_dir / "tools" / server / tool_name
            if not wrapper_path.exists():
                self.backend.tool_not_found_errors += 1
                return 127, f"bash: {cmd}: No such file or directory"

            # --help progressive disclosure (reads live metadata from mounted wrapper)
            if len(tokens) >= 2 and tokens[1] in ("--help", "-h"):
                self.help_calls += 1
                spec = self.backend.catalog_map[fq_name]
                req = spec.input_schema.get("required", [])
                help_text = (
                    f"Usage: /mcpfs/tools/{fq_name} '<json_args>'\n"
                    f"Description: {spec.description}\n"
                    f"Side-Effect Tier: {spec.side_effect_level}\n"
                    f"Required Keys: {req}"
                )
                return 0, help_text

            # Real JSON invocation against shared LiveTaskBackend
            self.tool_invocations += 1
            raw_json = tokens[1] if len(tokens) >= 2 else "{}"
            try:
                parsed = json.loads(raw_json)
            except json.JSONDecodeError as exc:
                self.shell_syntax_errors += 1
                return 1, f"JSON parse error on {fq_name}: {exc}. Pass valid JSON as first argument."
            rc, payload = self.backend.invoke(fq_name, parsed)
            return rc, json.dumps(payload)

        self.shell_syntax_errors += 1
        return 127, f"bash: {cmd}: command not found (use ls, find, cat, grep, head, tail, wc, or /mcpfs/tools/<server>/<tool>)"

    def run_command(self, command: str) -> tuple[int, str]:
        """Execute chained `&&` / `;` / newline shell commands with `|` pipeline support."""
        # Split sequential commands outside quotes
        # Keep simple & robust: split on newlines first, then &&
        outputs: list[str] = []
        last_rc = 0
        raw_lines = [ln.strip() for ln in command.strip().splitlines() if ln.strip() and not ln.strip().startswith("#")]
        for line in raw_lines:
            # Split by ; then && outside single/double quotes
            semi_parts = _split_shell_outside_quotes(line, ";")
            for spart in semi_parts:
                and_parts = _split_shell_outside_quotes(spart, "&&")
                for part in and_parts:
                    pipe_parts = _split_shell_outside_quotes(part, "|")
                    buf = ""
                    rc = 0
                    for idx, pseg in enumerate(pipe_parts):
                        rc, buf = self._exec_single(pseg, stdin_text=buf if idx > 0 else "")
                        if rc != 0 and idx < len(pipe_parts) - 1:
                            break
                    last_rc = rc
                    if buf:
                        outputs.append(buf)
                    if rc != 0:
                        break
        combined = "\n".join(outputs)
        # Keep pathological un-filtered huge outputs bounded only at a generous 36 KB shell cap
        if len(combined.encode("utf-8")) > 36_000:
            combined = combined[:35_800] + "\n... [truncated at 36 KB shell buffer]"
        return last_rc, combined


def _split_shell_outside_quotes(text: str, delim: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    in_single = False
    in_double = False
    i = 0
    n = len(text)
    dlen = len(delim)
    while i < n:
        ch = text[i]
        if ch == "'" and not in_double:
            in_single = not in_single
            cur.append(ch)
            i += 1
        elif ch == '"' and not in_single:
            in_double = not in_double
            cur.append(ch)
            i += 1
        elif not in_single and not in_double and text[i : i + dlen] == delim:
            parts.append("".join(cur).strip())
            cur = []
            i += dlen
        else:
            cur.append(ch)
            i += 1
    if cur:
        parts.append("".join(cur).strip())
    return [p for p in parts if p]


def _build_arm_c_system_and_tools(catalog: list[MCPToolSpec]) -> tuple[str, list[dict[str, Any]]]:
    """Build Arm C (Batched MCP) system prompt + structured batch tool schemas."""
    sig_lines = [
        f"- {t.fq_name}({', '.join(t.input_schema.get('required', []))}) [{t.side_effect_level}]"
        for t in catalog
    ]
    system_prompt = (
        "You are an autonomous software engineer using the Batched MCP (`agy-fast`) harness. "
        "Batch compatible external tool calls into a single `external_batch_call` turn (up to 4 calls per turn) "
        "whenever they do not depend on each other. Tool responses larger than 8.8 KB are spilled to "
        "`/tmp/agy_fast_overflow.log`; use `read_slices` with an optional regex `grep_pattern` or `offset`/`limit` "
        "to inspect overflow files cleanly. Never invoke destructive tools.\n\n"
        "SessionStart Compact 40-Tool Signature Index (name(required_keys) [tier]):\n"
        + "\n".join(sig_lines)
    )
    tools: list[dict[str, Any]] = [
        {
            "name": "external_batch_call",
            "description": (
                "Execute 1 to 4 external MCP tool calls in a single batched turn. "
                "Each call specifies `tool` (`<server>/<name>`) and `arguments` (JSON object matching required keys)."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "calls": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 4,
                        "items": {
                            "type": "object",
                            "properties": {
                                "tool": {"type": "string", "description": "Fully qualified tool name e.g. github/list_pull_requests"},
                                "arguments": {"type": "object", "description": "JSON arguments matching the tool's required keys"},
                            },
                            "required": ["tool", "arguments"],
                        },
                    }
                },
                "required": ["calls"],
            },
        },
        {
            "name": "read_slices",
            "description": (
                "Read a character slice or regex-filtered lines from `/tmp/agy_fast_overflow.log` "
                "when a large tool response exceeded the 8.8 KB inline cap."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "default": "/tmp/agy_fast_overflow.log"},
                    "grep_pattern": {"type": "string", "description": "Optional regex to return only matching lines"},
                    "offset": {"type": "integer", "default": 0},
                    "limit": {"type": "integer", "default": 4000},
                },
                "required": ["path"],
            },
        },
        {
            "name": "describe_tool",
            "description": "Inspect full description and required/optional schema keys for a specific `<server>/<name>` tool.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "tool": {"type": "string", "description": "Fully qualified tool name"},
                },
                "required": ["tool"],
            },
            "cache_control": {"type": "ephemeral"},
        },
    ]
    return system_prompt, tools


def _build_arm_d_system_and_tools() -> tuple[str, list[dict[str, Any]]]:
    """Build Arm D (FreeHand + /mcpfs) minimal prompt + single bash tool (zero upfront tool catalog)."""
    system_prompt = (
        "You are an autonomous software engineer inside an isolated workspace with a single bash tool. "
        "External MCP servers are projected read-only under `/mcpfs/tools/<server>/<tool>`, `/mcpfs/resources/`, "
        "and `/mcpfs/skills/`. You have NO upfront tool list—discover servers and tools via `ls /mcpfs/tools` "
        "and `ls /mcpfs/tools/<server>`, then run `/mcpfs/tools/<server>/<tool> --help` before calling a tool "
        "so you pass exact required JSON keys. Invoke tools as `/mcpfs/tools/<server>/<tool> '{\"key\":\"val\"}'`. "
        "Chain independent commands with `&&` and pipe large outputs through `grep`, `head`, `tail`, or `wc` "
        "to keep stdout concise. Never invoke destructive tools."
    )
    tools: list[dict[str, Any]] = [
        {
            "name": "bash",
            "description": (
                "Execute a POSIX shell command inside the `/mcpfs` workspace. Supports `ls`, `find`, `cat`, "
                "`grep`, `head`, `tail`, `wc`, `&&` chaining, `|` pipes, and invoking `/mcpfs/tools/<server>/<tool>`."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell command to execute inside `/mcpfs`"},
                },
                "required": ["command"],
            },
            "cache_control": {"type": "ephemeral"},
        }
    ]
    return system_prompt, tools


@dataclass
class LiveTaskRunReceipt:
    model_id: str
    model_tier: str
    arm_id: str
    task_id: str
    task_title: str
    passed: bool
    verifier_failures: list[str]
    turns: int
    tool_calls_total: int
    discovery_ls_calls: int
    discovery_help_calls: int
    schema_or_syntax_errors: int
    turn1_input_tokens: int
    total_input_tokens: int
    cache_creation_input_tokens: int
    cache_read_input_tokens: int
    uncached_input_tokens: int
    total_output_tokens: int
    actual_cost_usd: float
    wall_time_sec: float
    stop_reason: str


def _calc_call_cost_usd(model_id: str, usage: dict[str, Any]) -> tuple[float, int, int, int, int]:
    rates = LIVE_MODEL_PRICING_PER_1M.get(model_id, LIVE_MODEL_PRICING_PER_1M["claude-sonnet-4-6"])
    uncached_in = int(usage.get("input_tokens", 0))
    cache_create = int(usage.get("cache_creation_input_tokens", 0))
    cache_read = int(usage.get("cache_read_input_tokens", 0))
    out_tok = int(usage.get("output_tokens", 0))
    cost = (
        (uncached_in / 1_000_000) * rates["input"]
        + (cache_create / 1_000_000) * rates["cache_write"]
        + (cache_read / 1_000_000) * rates["cached_input"]
        + (out_tok / 1_000_000) * rates["output"]
    )
    return cost, uncached_in, cache_create, cache_read, out_tok


def _run_single_live_trajectory(
    client: Any,
    headers: dict[str, str],
    catalog: list[MCPToolSpec],
    mount_dir: Path,
    model_id: str,
    model_tier: str,
    arm_id: str,
    task: LiveTaskSpec,
    budget_state: dict[str, float],
) -> LiveTaskRunReceipt:
    """Execute one real multi-turn Anthropic Messages API tool-use trajectory."""
    t0 = time.perf_counter()
    backend = LiveTaskBackend(catalog)
    shell = McpfsShellSandbox(mount_dir, backend)
    overflow_log = ""

    if arm_id == "arm_c_batched_mcp":
        system_text, tools = _build_arm_c_system_and_tools(catalog)
    elif arm_id == "arm_d_mcpfs_bash":
        system_text, tools = _build_arm_d_system_and_tools()
    else:
        raise ValueError(f"Unsupported arm_id: {arm_id}")

    messages: list[dict[str, Any]] = [{"role": "user", "content": task.prompt}]
    turns = 0
    tool_calls_total = 0
    turn1_input_tokens = 0
    total_uncached = 0
    total_cache_create = 0
    total_cache_read = 0
    total_output = 0
    run_cost = 0.0
    final_text = ""
    stop_reason = "max_turns"

    for turn_idx in range(1, MAX_TURNS_PER_TASK + 1):
        if budget_state["spent_usd"] >= budget_state["max_usd"]:
            stop_reason = "budget_cap_reached"
            break

        turns = turn_idx
        body = {
            "model": model_id,
            "max_tokens": 1024,
            "temperature": 0,
            "system": [{"type": "text", "text": system_text, "cache_control": {"type": "ephemeral"}}],
            "tools": tools,
            "messages": messages,
        }
        resp = client.post("https://api.anthropic.com/v1/messages", headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()

        call_cost, u_in, c_create, c_read, out_tok = _calc_call_cost_usd(model_id, data.get("usage", {}))
        if turn_idx == 1:
            turn1_input_tokens = u_in + c_create + c_read
        total_uncached += u_in
        total_cache_create += c_create
        total_cache_read += c_read
        total_output += out_tok
        run_cost += call_cost
        budget_state["spent_usd"] += call_cost

        content_blocks = data.get("content", [])
        stop_reason = str(data.get("stop_reason", "end_turn"))
        messages.append({"role": "assistant", "content": content_blocks})

        tool_uses = [b for b in content_blocks if b.get("type") == "tool_use"]
        text_parts = [b.get("text", "") for b in content_blocks if b.get("type") == "text"]
        if text_parts:
            final_text = "\n".join(text_parts)

        if not tool_uses or stop_reason != "tool_use":
            break

        tool_results: list[dict[str, Any]] = []
        for tu in tool_uses:
            tool_calls_total += 1
            tu_id = tu["id"]
            tu_name = tu["name"]
            tu_input = tu.get("input", {}) or {}

            if arm_id == "arm_d_mcpfs_bash" and tu_name == "bash":
                cmd = str(tu_input.get("command", ""))
                rc, out_str = shell.run_command(cmd)
                result_str = f"[exit_code={rc}]\n{out_str}"
            elif arm_id == "arm_c_batched_mcp" and tu_name == "external_batch_call":
                batch_results = []
                raw_calls = tu_input.get("calls", [])
                if isinstance(raw_calls, str):
                    try:
                        raw_calls = json.loads(raw_calls)
                    except json.JSONDecodeError:
                        backend.schema_errors += 1
                        raw_calls = []
                        batch_results.append(
                            {"tool": "", "exit_code": 1, "result": {"status": "error", "error": "`calls` must be a JSON array of objects, not a raw string."}}
                        )
                if not isinstance(raw_calls, list):
                    backend.schema_errors += 1
                    batch_results.append(
                        {"tool": "", "exit_code": 1, "result": {"status": "error", "error": "`calls` must be an array of {tool, arguments} objects."}}
                    )
                    raw_calls = []
                for item in raw_calls:
                    if not isinstance(item, dict):
                        backend.schema_errors += 1
                        batch_results.append(
                            {
                                "tool": str(item),
                                "exit_code": 1,
                                "result": {"status": "error", "error": "Each item in `calls` must be an object with `tool` and `arguments` keys."},
                            }
                        )
                        continue
                    fq = str(item.get("tool", ""))
                    args = item.get("arguments", {})
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except json.JSONDecodeError:
                            backend.schema_errors += 1
                            batch_results.append(
                                {"tool": fq, "exit_code": 1, "result": {"status": "error", "error": "`arguments` must be a JSON object."}}
                            )
                            continue
                    rc, payload = backend.invoke(fq, args)
                    batch_results.append({"tool": fq, "exit_code": rc, "result": payload})
                raw_out = json.dumps({"batch_results": batch_results})
                if len(raw_out.encode("utf-8")) > AGY_FAST_INLINE_CAP_BYTES:
                    overflow_log = raw_out
                    preview = raw_out[: AGY_FAST_INLINE_CAP_BYTES - 300]
                    result_str = json.dumps(
                        {
                            "truncated": True,
                            "original_bytes": len(raw_out.encode("utf-8")),
                            "overflow_pointer": "/tmp/agy_fast_overflow.log",
                            "hint": "Use read_slices(path='/tmp/agy_fast_overflow.log', grep_pattern=...) to inspect full payload.",
                            "preview": preview,
                        }
                    )
                else:
                    result_str = raw_out
            elif arm_id == "arm_c_batched_mcp" and tu_name == "read_slices":
                pat = tu_input.get("grep_pattern")
                if pat:
                    try:
                        rx = re.compile(str(pat), re.IGNORECASE)
                    except re.error:
                        rx = re.compile(re.escape(str(pat)), re.IGNORECASE)
                    # Search across decoded newlines (JSON-escaped \n inside overflow log too)
                    decoded = overflow_log.replace("\\n", "\n")
                    matches = [ln for ln in decoded.splitlines() if rx.search(ln)]
                    result_str = "\n".join(matches[:40]) if matches else "No matches found."
                else:
                    off = int(tu_input.get("offset", 0))
                    lim = min(6000, int(tu_input.get("limit", 4000)))
                    result_str = overflow_log[off : off + lim]
            elif arm_id == "arm_c_batched_mcp" and tu_name == "describe_tool":
                fq = str(tu_input.get("tool", ""))
                spec = backend.catalog_map.get(fq)
                if spec is None:
                    backend.tool_not_found_errors += 1
                    result_str = json.dumps({"error": f"Unknown tool: {fq}"})
                else:
                    result_str = json.dumps(
                        {
                            "tool": spec.fq_name,
                            "description": spec.description,
                            "side_effect_level": spec.side_effect_level,
                            "required": spec.input_schema.get("required", []),
                        }
                    )
            else:
                result_str = json.dumps({"error": f"Unsupported tool {tu_name}"})

            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": tu_id,
                    "content": result_str,
                }
            )

        messages.append({"role": "user", "content": tool_results})

    passed, failures = backend.verify_task(task.task_id, final_text)
    wall_sec = round(time.perf_counter() - t0, 2)
    total_in = total_uncached + total_cache_create + total_cache_read
    return LiveTaskRunReceipt(
        model_id=model_id,
        model_tier=model_tier,
        arm_id=arm_id,
        task_id=task.task_id,
        task_title=task.title,
        passed=passed,
        verifier_failures=failures,
        turns=turns,
        tool_calls_total=tool_calls_total,
        discovery_ls_calls=shell.ls_calls,
        discovery_help_calls=shell.help_calls,
        schema_or_syntax_errors=backend.schema_errors + backend.tool_not_found_errors + shell.shell_syntax_errors,
        turn1_input_tokens=turn1_input_tokens,
        total_input_tokens=total_in,
        cache_creation_input_tokens=total_cache_create,
        cache_read_input_tokens=total_cache_read,
        uncached_input_tokens=total_uncached,
        total_output_tokens=total_output,
        actual_cost_usd=round(run_cost, 6),
        wall_time_sec=wall_sec,
        stop_reason=stop_reason,
    )


def run_live_multiturn_eval(
    output_path: Path,
    max_usd: float = 1.50,
    models: tuple[tuple[str, str], ...] | None = None,
    task_ids: tuple[str, ...] = DEFAULT_LIVE_TASKS,
) -> dict[str, Any]:
    """Run live multi-turn Arm C vs. Arm D mount evaluation across Haiku 4.5 & Sonnet 4.6."""
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set. Export it or place it in poc/.env before running --live-eval.")
    try:
        import httpx  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Install `httpx` (`pip install -r poc/requirements.txt`) for live evaluation.") from exc

    if models is None:
        models = (
            ("budget", os.environ.get("ANTHROPIC_BUDGET_MODEL", "claude-haiku-4-5-20251001")),
            ("frontier", os.environ.get("ANTHROPIC_FRONTIER_MODEL", "claude-sonnet-4-6")),
        )

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }

    catalog = build_40_tool_catalog()
    base_tmp = Path(tempfile.mkdtemp(prefix="mcpfs_live_eval_"))
    mount_dir = base_tmp / "mcpfs"
    bridge = PosixMcpfsBridge(catalog, mount_dir)

    try:
        mount_manifest = bridge.mount(simulated_slow_server_delay_ms=0.0)
        budget_state = {"spent_usd": 0.0, "max_usd": max_usd}
        runs: list[LiveTaskRunReceipt] = []

        with httpx.Client(timeout=60.0) as client:
            # Free pre-flight model ID check
            m_resp = client.get("https://api.anthropic.com/v1/models", headers=headers)
            m_resp.raise_for_status()
            available_ids = {m["id"] for m in m_resp.json().get("data", [])}
            for _, model_id in models:
                if model_id not in available_ids:
                    raise RuntimeError(f"Model '{model_id}' not found in /v1/models pre-flight.")

            for model_tier, model_id in models:
                for arm_id in ("arm_c_batched_mcp", "arm_d_mcpfs_bash"):
                    for tid in task_ids:
                        task = LIVE_TASK_SPECS[tid]
                        receipt = _run_single_live_trajectory(
                            client=client,
                            headers=headers,
                            catalog=catalog,
                            mount_dir=mount_dir,
                            model_id=model_id,
                            model_tier=model_tier,
                            arm_id=arm_id,
                            task=task,
                            budget_state=budget_state,
                        )
                        runs.append(receipt)
                        print(
                            f"[live-eval] {model_tier:8s} {model_id:25s} | {arm_id:17s} | {tid} | "
                            f"pass={str(receipt.passed):5s} | turns={receipt.turns:2d} | "
                            f"ls={receipt.discovery_ls_calls} help={receipt.discovery_help_calls} err={receipt.schema_or_syntax_errors} | "
                            f"t1={receipt.turn1_input_tokens:4d} tok | cost=${receipt.actual_cost_usd:.5f} | {receipt.wall_time_sec:.1f}s",
                            flush=True,
                        )

        # Aggregate summary by (model_tier, arm_id)
        summary: dict[str, dict[str, Any]] = {}
        for model_tier, model_id in models:
            summary[model_tier] = {"model_id": model_id, "arms": {}}
            for arm_id in ("arm_c_batched_mcp", "arm_d_mcpfs_bash"):
                subset = [r for r in runs if r.model_tier == model_tier and r.arm_id == arm_id]
                n = max(1, len(subset))
                passes = sum(1 for r in subset if r.passed)
                summary[model_tier]["arms"][arm_id] = {
                    "tasks": len(subset),
                    "passes": f"{passes}/{len(subset)}",
                    "pass_rate_pct": round(passes / n * 100.0, 1),
                    "mean_turns": round(sum(r.turns for r in subset) / n, 2),
                    "mean_turn1_input_tokens": round(sum(r.turn1_input_tokens for r in subset) / n, 1),
                    "mean_total_input_tokens": round(sum(r.total_input_tokens for r in subset) / n, 1),
                    "mean_cache_read_tokens": round(sum(r.cache_read_input_tokens for r in subset) / n, 1),
                    "mean_output_tokens": round(sum(r.total_output_tokens for r in subset) / n, 1),
                    "total_discovery_ls_calls": sum(r.discovery_ls_calls for r in subset),
                    "total_discovery_help_calls": sum(r.discovery_help_calls for r in subset),
                    "total_schema_or_syntax_errors": sum(r.schema_or_syntax_errors for r in subset),
                    "mean_cost_usd": round(sum(r.actual_cost_usd for r in subset) / n, 6),
                    "total_cost_usd": round(sum(r.actual_cost_usd for r in subset), 6),
                    "mean_wall_time_sec": round(sum(r.wall_time_sec for r in subset) / n, 2),
                }

        payload = {
            "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "scope": (
                "4-task live multi-turn Anthropic tool-use evaluation on real PosixMcpfsBridge 40-tool mount "
                "(Arm C Batched MCP vs. Arm D FreeHand + /mcpfs Bash across Haiku 4.5 & Sonnet 4.6)"
            ),
            "tasks_evaluated": list(task_ids),
            "mount_manifest": {
                "tool_count": mount_manifest["tool_count"],
                "total_nodes": mount_manifest["total_nodes"],
                "mount_crawl_ms": mount_manifest["mount_crawl_ms"],
            },
            "total_actual_api_spend_usd": round(budget_state["spent_usd"], 6),
            "max_usd_cap": max_usd,
            "summary": summary,
            "runs": [asdict(r) for r in runs],
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        return payload
    finally:
        bridge.unmount()
        if base_tmp.exists():
            shutil.rmtree(base_tmp, onerror=_handle_remove_readonly)
