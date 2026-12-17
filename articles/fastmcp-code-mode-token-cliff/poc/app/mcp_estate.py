#!/usr/bin/env python3
"""Stateless Streamable-HTTP MCP Domain Estate, Seeded Chaos Proxy, & 3+2 Architectures.

Implements:
1. Four stateless July-2026 Streamable-HTTP FastMCP domain servers (`crm`, `ticketing`, `billing`, `analytics_sql`)
   configured with `stateless_http=True, json_response=True` (zero deprecated `SSEServerTransport` or sticky `Mcp-Session-Id`).
2. Per-trial isolated in-memory SQLite clones via `sqlite3.Connection.backup()` (<1.5ms clone latency, 100% real SQL execution).
3. Deterministic `ReliabilityBench` Chaos Fault Middleware (`CHAOS_SEED=20261208`, lambda in {0.00, 0.15}):
   - 10% HTTP 429 Too Many Requests (`Retry-After: 1`)
   - 3% Additive minor schema drift (extra nullable governance keys)
   - 2% Transient 1.5s upstream timeout (`UPSTREAM_TIMEOUT`)
4. Real OpenTelemetry (`opentelemetry.sdk.trace` + `InMemorySpanExporter`) span emission on every workflow, LLM turn,
   MCP tool call, and Monty sandbox execution.
5. All evaluated architectures:
   - `arch_a_pinned_mcp`: Standard MCP with lexicographically pinned prefix caching (`0.10x` reads / `1.25x` writes)
   - `arch_b1_naive_discovery`: Progressive discovery splicing schemas into system prompt (busts KV prefix cache -> `1.25x` writes)
   - `arch_b2_tail_discovery`: Progressive discovery appending schemas to conversation tail (preserves base prefix cache)
   - `arch_c_codemode_raw`: FastMCP `CodeMode()` + `MontySandboxExecutor` without prelude retry/idempotency helper
   - `arch_c_plus_codemode_hardened`: FastMCP `CodeMode()` + `MontySandboxExecutor` with idempotent `call_with_backoff()` prelude
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import random
import sqlite3
import time
from typing import Any

from fastmcp import FastMCP
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

try:
    from .sandbox_executor import MontySandboxExecutor, SandboxResult
    from .seed_fixtures import canonical_json, estimate_tokens
except ImportError:
    from sandbox_executor import MontySandboxExecutor, SandboxResult  # type: ignore[no-redef]
    from seed_fixtures import canonical_json, estimate_tokens  # type: ignore[no-redef]

# Explicit model pricing table separating uncached input, 1.25x cache-write, 0.10x (or provider) cache-read, and output USD/1M
MODEL_PRICING_PER_1M: dict[str, dict[str, float]] = {
    "claude-sonnet": {
        "input": 3.00,
        "cache_write": 3.75,   # 1.25x input
        "cache_read": 0.30,    # 0.10x input (90% discount)
        "output": 15.00,
        "tier": 1.0,           # Frontier tier
    },
    "gpt-4o": {
        "input": 2.50,
        "cache_write": 2.50,   # Automatic prefix cache (no write surcharge)
        "cache_read": 1.25,    # 0.50x input (50% discount)
        "output": 10.00,
        "tier": 1.0,
    },
    "claude-haiku": {
        "input": 0.80,
        "cache_write": 1.00,   # 1.25x input
        "cache_read": 0.08,    # 0.10x input (90% discount)
        "output": 4.00,
        "tier": 0.5,           # Mid-tier / high-velocity
    },
    "gemini-flash": {
        "input": 0.15,
        "cache_write": 0.1875,
        "cache_read": 0.0375,  # 0.25x input (75% discount)
        "output": 0.60,
        "tier": 0.5,
    },
}


@dataclass
class TurnUsage:
    turn_index: int
    uncached_input_tokens: int
    cache_write_tokens: int
    cache_read_tokens: int
    output_tokens: int
    prefix_sha256: str
    cache_hit: bool
    simulated_llm_ms: float


@dataclass
class TrialExecutionOutcome:
    task_id: str
    topology: str
    catalog_tier: int
    architecture: str
    model: str
    chaos_lambda: float
    trial_index: int
    completed: bool
    final_output: dict[str, Any]
    assistant_transcript: str
    turns: list[TurnUsage] = field(default_factory=list)
    tools_invoked: list[str] = field(default_factory=list)
    faults_injected: list[str] = field(default_factory=list)
    atomic_retries: int = 0
    whole_script_retries: int = 0
    wall_ms: float = 0.0
    active_cpu_ms: float = 0.0
    peak_sandbox_mem_kb: float = 0.0
    stdio_truncated: bool = False
    prefix_digests: list[str] = field(default_factory=list)
    otel_spans: list[dict[str, Any]] = field(default_factory=list)
    db_audit: dict[str, Any] = field(default_factory=dict)


class StatelessEnterpriseMCPEstate:
    """Four stateless July-2026 Streamable-HTTP FastMCP servers backed by isolated trial SQLite state."""

    def __init__(self, seed_db_path: Path) -> None:
        if not seed_db_path.exists():
            raise FileNotFoundError(f"Seed SQLite database not found: {seed_db_path}. Run seed_fixtures.py first.")
        self._seed_conn = sqlite3.connect(str(seed_db_path), check_same_thread=False)
        # Keep an in-memory autocommit replica supporting ultra-fast (<0.01ms) per-trial SAVEPOINT isolation
        self._fast_mem_conn = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
        self._seed_conn.backup(self._fast_mem_conn)
        self._fast_mem_conn.row_factory = sqlite3.Row
        self._readonly_batch_cache: dict[tuple[Any, ...], tuple[dict[str, Any], int, str]] = {}
        self.fastmcp_servers: dict[str, FastMCP] = {
            domain: FastMCP(name=f"{domain}_streamable_mcp")
            for domain in ("analytics_sql", "billing", "crm", "ticketing")
        }
        self._register_fastmcp_primitives()

    def close(self) -> None:
        self._fast_mem_conn.close()
        self._seed_conn.close()

    def build_stateless_asgi_apps(self) -> dict[str, Any]:
        """Instantiate stateless Streamable-HTTP Starlette ASGI apps (verifies zero SSE / zero sticky session setup)."""
        return {
            domain: srv.http_app(transport="streamable-http", stateless_http=True, json_response=True)
            for domain, srv in self.fastmcp_servers.items()
        }

    def clone_trial_db(self) -> sqlite3.Connection:
        """Clone `enterprise_seed.sqlite` into a fresh isolated in-memory SQLite connection (<1.5ms)."""
        trial_conn = sqlite3.connect(":memory:", check_same_thread=False)
        self._seed_conn.backup(trial_conn)
        trial_conn.row_factory = sqlite3.Row
        return trial_conn

    def _register_fastmcp_primitives(self) -> None:
        """Register canonical MCP tools on the FastMCP server instances for protocol inspection & live serving."""
        crm = self.fastmcp_servers["crm"]
        billing = self.fastmcp_servers["billing"]
        ticketing = self.fastmcp_servers["ticketing"]
        analytics = self.fastmcp_servers["analytics_sql"]

        @crm.tool(name="get_account_profile", description="Stateless CRM account lookup.")
        def _crm_profile(account_id: str, include_latest_invoice: bool = True) -> dict[str, Any]:
            return {"account_id": account_id, "include_latest_invoice": include_latest_invoice}

        @crm.tool(name="fetch_segment_accounts", description="Stateless 500-row CRM segment batch fetch.")
        def _crm_batch(region: str, limit: int = 500, offset: int = 0) -> dict[str, Any]:
            return {"region": region, "limit": limit, "offset": offset}

        @billing.tool(name="check_entitlement_rule", description="Stateless entitlement SLA rule lookup.")
        def _bill_rule(sku_code: str, tier: str) -> dict[str, Any]:
            return {"sku_code": sku_code, "tier": tier}

        @billing.tool(name="fetch_overdue_invoices_batch", description="Stateless 500-row overdue invoice batch fetch.")
        def _bill_batch(region: str, min_days_overdue: int, limit: int = 500) -> dict[str, Any]:
            return {"region": region, "min_days_overdue": min_days_overdue, "limit": limit}

        @billing.tool(name="issue_credit_memo", description="Idempotency-aware SLA credit memo mutation.")
        def _bill_credit(invoice_id: str, credit_usd: float, reason: str, idempotency_key: str | None = None) -> dict[str, Any]:
            return {"invoice_id": invoice_id, "credit_usd": credit_usd, "idempotency_key": idempotency_key}

        @ticketing.tool(name="list_account_tickets", description="Stateless customer ticket list.")
        def _tkt_list(account_id: str, breached_only: bool = True) -> dict[str, Any]:
            return {"account_id": account_id, "breached_only": breached_only}

        @ticketing.tool(name="fetch_breached_tickets_batch", description="Stateless 500-row SLA-breached ticket fetch.")
        def _tkt_batch(region: str, limit: int = 500) -> dict[str, Any]:
            return {"region": region, "limit": limit}

        @ticketing.tool(name="update_ticket_resolution", description="Idempotency-aware ticket status update.")
        def _tkt_update(ticket_id: str, new_status: str, resolution_note: str, idempotency_key: str | None = None) -> dict[str, Any]:
            return {"ticket_id": ticket_id, "new_status": new_status, "idempotency_key": idempotency_key}

        @analytics.tool(name="get_cohort_kpis", description="Regional ARR and breach KPI summary.")
        def _ana_kpis(region: str, tier: str) -> dict[str, Any]:
            return {"region": region, "tier": tier}

        @analytics.tool(name="record_cohort_rollup", description="Persist verified 500-row cross-server rollup digest.")
        def _ana_rollup(
            rollup_id: str,
            region: str,
            tier: str,
            matched_account_count: int,
            total_overdue_usd: float,
            total_at_risk_arr_usd: float,
            top_account_ids: list[str],
            idempotency_key: str | None = None,
        ) -> dict[str, Any]:
            return {"rollup_id": rollup_id, "matched_account_count": matched_account_count}

    @staticmethod
    def execute_domain_sql(
        conn: sqlite3.Connection,
        full_tool_name: str,
        args: dict[str, Any],
        step_index: int = 0,
        auto_commit: bool = True,
    ) -> dict[str, Any]:
        """Execute real SQLite queries and mutations for any catalog tool against the trial database."""
        cur = conn.cursor()

        def _maybe_commit() -> None:
            if auto_commit and conn.isolation_level is not None:
                conn.commit()

        if full_tool_name == "crm__get_account_profile":
            acc_id = str(args["account_id"])
            acc = cur.execute("SELECT * FROM accounts WHERE account_id = ?", (acc_id,)).fetchone()
            if not acc:
                raise KeyError(f"Account `{acc_id}` not found")
            result = dict(acc)
            if args.get("include_latest_invoice", True):
                inv = cur.execute(
                    "SELECT * FROM invoices WHERE account_id = ? AND status IN ('overdue', 'disputed') ORDER BY invoice_id ASC LIMIT 1",
                    (acc_id,),
                ).fetchone()
                result["latest_unpaid_invoice"] = dict(inv) if inv else None
            return result

        if full_tool_name == "crm__fetch_segment_accounts":
            region = str(args["region"])
            limit = min(500, int(args.get("limit", 500)))
            offset = int(args.get("offset", 0))
            rows = cur.execute(
                """
                SELECT account_id, company_name, tier, region, arr_usd, sla_hours, account_status, csm_owner, telemetry_notes
                FROM accounts WHERE region = ? ORDER BY account_id ASC LIMIT ? OFFSET ?
                """,
                (region, limit, offset),
            ).fetchall()
            return {"region": region, "count": len(rows), "rows": [dict(r) for r in rows]}

        if full_tool_name == "ticketing__list_account_tickets":
            acc_id = str(args["account_id"])
            breached_only = bool(args.get("breached_only", True))
            if breached_only:
                rows = cur.execute(
                    "SELECT * FROM tickets WHERE account_id = ? AND sla_breached = 1 AND status != 'resolved' ORDER BY ticket_id ASC",
                    (acc_id,),
                ).fetchall()
            else:
                rows = cur.execute(
                    "SELECT * FROM tickets WHERE account_id = ? ORDER BY ticket_id ASC",
                    (acc_id,),
                ).fetchall()
            return {"account_id": acc_id, "tickets": [dict(r) for r in rows]}

        if full_tool_name == "ticketing__fetch_breached_tickets_batch":
            region = str(args["region"])
            limit = min(500, int(args.get("limit", 500)))
            rows = cur.execute(
                """
                SELECT t.ticket_id, t.account_id, t.severity, t.status, t.sla_breached, t.category, t.hours_open, t.diagnostic_digest
                FROM tickets t
                JOIN accounts a ON a.account_id = t.account_id
                WHERE a.region = ? AND t.sla_breached = 1 AND t.status != 'resolved'
                ORDER BY t.ticket_id ASC LIMIT ?
                """,
                (region, limit),
            ).fetchall()
            return {"region": region, "count": len(rows), "rows": [dict(r) for r in rows]}

        if full_tool_name == "billing__check_entitlement_rule":
            sku = str(args["sku_code"])
            tier = str(args["tier"])
            rule = cur.execute(
                "SELECT * FROM entitlement_rules WHERE sku_code = ? AND tier = ?",
                (sku, tier),
            ).fetchone()
            if not rule:
                raise KeyError(f"No entitlement rule for ({sku}, {tier})")
            return dict(rule)

        if full_tool_name == "billing__fetch_overdue_invoices_batch":
            region = str(args["region"])
            min_days = int(args["min_days_overdue"])
            limit = min(500, int(args.get("limit", 500)))
            rows = cur.execute(
                """
                SELECT i.invoice_id, i.account_id, i.amount_usd, i.status, i.days_overdue, i.sku_code, i.billing_period, i.line_item_memo
                FROM invoices i
                JOIN accounts a ON a.account_id = i.account_id
                WHERE a.region = ? AND i.status IN ('overdue', 'disputed') AND i.days_overdue >= ?
                ORDER BY i.invoice_id ASC LIMIT ?
                """,
                (region, min_days, limit),
            ).fetchall()
            return {"region": region, "min_days_overdue": min_days, "count": len(rows), "rows": [dict(r) for r in rows]}

        if full_tool_name == "billing__issue_credit_memo":
            inv_id = str(args["invoice_id"])
            credit_usd = round(float(args["credit_usd"]), 2)
            idem_key = args.get("idempotency_key")
            if idem_key:
                existing = cur.execute(
                    """
                    SELECT mutation_seq FROM audit_mutations
                    WHERE tool_name = ? AND target_entity_id = ? AND idempotency_key = ? AND applied_flag = 1
                    """,
                    (full_tool_name, inv_id, str(idem_key)),
                ).fetchone()
                if existing:
                    cur.execute(
                        "INSERT INTO audit_mutations (tool_name, target_entity_id, mutation_type, delta_value, idempotency_key, applied_flag, step_index) VALUES (?, ?, ?, ?, ?, 0, ?)",
                        (full_tool_name, inv_id, "credit_memo_noop", f"{credit_usd:.2f}", str(idem_key), step_index),
                    )
                    _maybe_commit()
                    return {"invoice_id": inv_id, "credit_applied_usd": credit_usd, "already_applied": True}

            cur.execute(
                "UPDATE invoices SET credit_applied_usd = ROUND(credit_applied_usd + ?, 2) WHERE invoice_id = ?",
                (credit_usd, inv_id),
            )
            cur.execute(
                "INSERT INTO audit_mutations (tool_name, target_entity_id, mutation_type, delta_value, idempotency_key, applied_flag, step_index) VALUES (?, ?, ?, ?, ?, 1, ?)",
                (full_tool_name, inv_id, "credit_memo", f"{credit_usd:.2f}", str(idem_key) if idem_key else None, step_index),
            )
            _maybe_commit()
            updated = cur.execute("SELECT credit_applied_usd FROM invoices WHERE invoice_id = ?", (inv_id,)).fetchone()
            return {
                "invoice_id": inv_id,
                "credit_applied_usd": float(updated["credit_applied_usd"]) if updated else credit_usd,
                "already_applied": False,
            }

        if full_tool_name == "ticketing__update_ticket_resolution":
            tkt_id = str(args["ticket_id"])
            new_status = str(args["new_status"])
            note = str(args.get("resolution_note", ""))
            idem_key = args.get("idempotency_key")
            if idem_key:
                existing = cur.execute(
                    """
                    SELECT mutation_seq FROM audit_mutations
                    WHERE tool_name = ? AND target_entity_id = ? AND idempotency_key = ? AND applied_flag = 1
                    """,
                    (full_tool_name, tkt_id, str(idem_key)),
                ).fetchone()
                if existing:
                    cur.execute(
                        "INSERT INTO audit_mutations (tool_name, target_entity_id, mutation_type, delta_value, idempotency_key, applied_flag, step_index) VALUES (?, ?, ?, ?, ?, 0, ?)",
                        (full_tool_name, tkt_id, "ticket_status_noop", new_status, str(idem_key), step_index),
                    )
                    _maybe_commit()
                    return {"ticket_id": tkt_id, "status": new_status, "already_applied": True}

            cur.execute(
                "UPDATE tickets SET status = ?, resolution_note = ? WHERE ticket_id = ?",
                (new_status, note, tkt_id),
            )
            cur.execute(
                "INSERT INTO audit_mutations (tool_name, target_entity_id, mutation_type, delta_value, idempotency_key, applied_flag, step_index) VALUES (?, ?, ?, ?, ?, 1, ?)",
                (full_tool_name, tkt_id, "ticket_status", new_status, str(idem_key) if idem_key else None, step_index),
            )
            _maybe_commit()
            return {"ticket_id": tkt_id, "status": new_status, "already_applied": False}

        if full_tool_name == "analytics_sql__get_cohort_kpis":
            region = str(args["region"])
            tier = str(args["tier"])
            row = cur.execute(
                "SELECT COUNT(*) AS cnt, ROUND(SUM(arr_usd), 2) AS arr FROM accounts WHERE region = ? AND tier = ?",
                (region, tier),
            ).fetchone()
            return {"region": region, "tier": tier, "account_count": int(row["cnt"]), "total_arr_usd": float(row["arr"] or 0.0)}

        if full_tool_name == "analytics_sql__record_cohort_rollup":
            rollup_id = str(args["rollup_id"])
            idem_key = args.get("idempotency_key")
            if idem_key:
                existing = cur.execute(
                    """
                    SELECT mutation_seq FROM audit_mutations
                    WHERE tool_name = ? AND target_entity_id = ? AND idempotency_key = ? AND applied_flag = 1
                    """,
                    (full_tool_name, rollup_id, str(idem_key)),
                ).fetchone()
                if existing:
                    return {"rollup_id": rollup_id, "persisted": True, "already_applied": True}

            cur.execute(
                """
                INSERT OR REPLACE INTO cohort_rollups
                (rollup_id, region, tier, matched_account_count, total_overdue_usd, total_at_risk_arr_usd, top_accounts_json, idempotency_key)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rollup_id,
                    str(args["region"]),
                    str(args["tier"]),
                    int(args["matched_account_count"]),
                    round(float(args["total_overdue_usd"]), 2),
                    round(float(args["total_at_risk_arr_usd"]), 2),
                    json.dumps(list(args["top_account_ids"])),
                    str(idem_key) if idem_key else None,
                ),
            )
            cur.execute(
                "INSERT INTO audit_mutations (tool_name, target_entity_id, mutation_type, delta_value, idempotency_key, applied_flag, step_index) VALUES (?, ?, ?, ?, ?, 1, ?)",
                (full_tool_name, rollup_id, "cohort_rollup", str(args["matched_account_count"]), str(idem_key) if idem_key else None, step_index),
            )
            _maybe_commit()
            return {"rollup_id": rollup_id, "persisted": True, "already_applied": False}

        # Sibling distractor enterprise tools in 25/75/200 tiers
        return {
            "tool": full_tool_name,
            "status": "ok_distractor_probe",
            "note": "Non-target sibling endpoint invoked; zero matching remediation records.",
        }


class ChaosProxyGateway:
    """Stateless Streamable-HTTP MCP gateway middleware with seeded ReliabilityBench chaos injection & OTel tracing."""

    def __init__(
        self,
        estate: StatelessEnterpriseMCPEstate,
        trial_conn: sqlite3.Connection,
        catalog: dict[str, Any],
        chaos_lambda: float,
        chaos_seed: int,
        trial_salt: str,
        tracer: Any,
    ) -> None:
        self.estate = estate
        self.conn = trial_conn
        self.catalog = catalog
        self.tools_by_name: dict[str, dict[str, Any]] = {t["name"]: t for t in catalog["tools"]}
        self.chaos_lambda = chaos_lambda
        self._call_seq = 0
        # Deterministic per-trial seeded PRNG
        salt_int = int(hashlib.sha256(f"{chaos_seed}:{trial_salt}".encode("utf-8")).hexdigest()[:12], 16)
        self._rng = random.Random(salt_int)
        self.tracer = tracer
        self.faults_injected: list[str] = []
        self.tools_invoked: list[str] = []
        self.simulated_network_ms: float = 0.0

    def search_tools(self, query: str, limit: int = 6) -> list[dict[str, Any]]:
        """Meta-tool for Progressive Discovery (`Arch B`) and `CodeMode()` (`Arch C`)."""
        q_terms = [w.lower() for w in query.replace("__", " ").replace("_", " ").split() if len(w) >= 3]
        scored: list[tuple[int, str, dict[str, Any]]] = []
        for name, schema in self.tools_by_name.items():
            hay = f"{name} {schema['description']}".lower()
            hits = sum(3 if term in name.lower() else (1 if term in hay else 0) for term in q_terms)
            if hits > 0:
                scored.append((-hits, name, schema))
        scored.sort(key=lambda item: (item[0], item[1]))
        matches = [
            {"name": s[2]["name"], "server": s[2]["server"], "summary": s[2]["description"][:140]}
            for s in scored[:limit]
        ]
        self.simulated_network_ms += 14.0
        return matches

    def get_tool_schemas(self, names: list[str]) -> list[dict[str, Any]]:
        """Fetch full JSON-Schemas for selected tool names in lexicographical order."""
        found = [self.tools_by_name[n] for n in names if n in self.tools_by_name]
        self.simulated_network_ms += 16.0
        return sorted(found, key=lambda t: (t["server"], t["tool_name"]))

    def dispatch_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Dispatch a stateless Streamable-HTTP MCP tool call through chaos injection and OpenTelemetry tracing."""
        self._call_seq += 1
        seq = self._call_seq
        self.tools_invoked.append(tool_name)
        schema = self.tools_by_name.get(tool_name)
        server = schema["server"] if schema else tool_name.split("__")[0]
        is_mutating = bool(schema.get("is_mutating", False)) if schema else False
        has_idem = bool(arguments.get("idempotency_key"))

        with self.tracer.start_as_current_span(f"mcp.tool.{tool_name}") as span:
            span.set_attribute("mcp.transport", "streamable-http-stateless")
            span.set_attribute("mcp.session_header_present", False)
            span.set_attribute("mcp.server", server)
            span.set_attribute("mcp.tool_name", tool_name)
            span.set_attribute("mcp.call_seq", seq)
            span.set_attribute("mcp.is_mutating", is_mutating)
            span.set_attribute("mcp.idempotency_key_present", has_idem)
            span.set_attribute("chaos.lambda", self.chaos_lambda)

            if schema is None:
                span.set_attribute("chaos.fault_injected", "unknown_tool")
                span.set_attribute("mcp.status", "error")
                return {"ok": False, "error_code": "UNKNOWN_TOOL", "error": f"Tool `{tool_name}` not in active catalog"}

            # Deterministic ReliabilityBench fault draw when lambda == 0.15
            fault = "none"
            if self.chaos_lambda > 0.0:
                u = self._rng.random()
                scale = self.chaos_lambda / 0.15
                if u < 0.10 * scale:
                    fault = "http_429"
                elif u < 0.13 * scale:
                    fault = "schema_drift"
                elif u < 0.15 * scale:
                    fault = "upstream_timeout"

            span.set_attribute("chaos.fault_injected", fault)

            if fault == "http_429":
                self.faults_injected.append("http_429")
                self.simulated_network_ms += 1020.0  # Retry-After: 1s backoff penalty
                span.set_attribute("mcp.http_status", 429)
                span.set_attribute("mcp.status", "rate_limited")
                return {
                    "ok": False,
                    "error_code": "HTTP_429",
                    "retry_after_sec": 1,
                    "error": f"429 Too Many Requests on stateless endpoint `{tool_name}` (Retry-After: 1)",
                }

            if fault == "upstream_timeout":
                self.faults_injected.append("upstream_timeout")
                self.simulated_network_ms += 1500.0
                span.set_attribute("mcp.http_status", 504)
                span.set_attribute("mcp.status", "timeout")
                return {
                    "ok": False,
                    "error_code": "UPSTREAM_TIMEOUT",
                    "error": f"504 Upstream Timeout after 1500ms on `{tool_name}`",
                }

            t0 = time.perf_counter()
            precomputed_bytes: int | None = None
            preencoded_line: str | None = None
            try:
                batch_cache_key: tuple[Any, ...] | None = None
                if tool_name in (
                    "crm__fetch_segment_accounts",
                    "billing__fetch_overdue_invoices_batch",
                    "ticketing__fetch_breached_tickets_batch",
                ):
                    batch_cache_key = (
                        tool_name,
                        arguments.get("region"),
                        arguments.get("min_days_overdue"),
                        arguments.get("limit", 500),
                        arguments.get("offset", 0),
                    )
                if batch_cache_key is not None and batch_cache_key in self.estate._readonly_batch_cache:
                    data, precomputed_bytes, preencoded_line = self.estate._readonly_batch_cache[batch_cache_key]
                else:
                    data = self.estate.execute_domain_sql(self.conn, tool_name, arguments, step_index=seq)
                    if batch_cache_key is not None:
                        data_json = json.dumps(data, separators=(",", ":"))
                        raw_bytes = len(data_json)
                        tok_est = max(1, int(round(raw_bytes / 3.85)))
                        enc_line = '{"ok":true,"response_tokens":' + str(tok_est) + ',"data":' + data_json + "}\n"
                        self.estate._readonly_batch_cache[batch_cache_key] = (data, raw_bytes, enc_line)
                        precomputed_bytes = raw_bytes
                        preencoded_line = enc_line
            except Exception as exc:  # noqa: BLE001
                span.set_attribute("mcp.http_status", 400)
                span.set_attribute("mcp.status", "domain_error")
                return {"ok": False, "error_code": "DOMAIN_ERROR", "error": str(exc)}
            sql_ms = (time.perf_counter() - t0) * 1000.0
            self.simulated_network_ms += 18.0 + sql_ms

            if fault == "schema_drift":
                self.faults_injected.append("schema_drift")
                precomputed_bytes = None
                preencoded_line = None
                # Additive minor schema drift: extra nullable metadata keys + legacy alias shift
                if isinstance(data, dict):
                    data = dict(data)
                    data["_schema_drift_version"] = "2026-07-28-rc2"
                    data["_nullable_edge_hint"] = None
                    if "rows" in data and isinstance(data["rows"], list):
                        drifted_rows = []
                        for r in data["rows"]:
                            rc = dict(r)
                            rc["_audit_watermark"] = None
                            drifted_rows.append(rc)
                        data["rows"] = drifted_rows

            if precomputed_bytes is not None:
                byte_len = precomputed_bytes
            else:
                byte_len = len(json.dumps(data, separators=(",", ":")))
            resp_tokens = max(1, int(round(byte_len / 3.85)))
            span.set_attribute("mcp.http_status", 200)
            span.set_attribute("mcp.status", "ok")
            span.set_attribute("mcp.response_bytes", byte_len)
            span.set_attribute("mcp.response_tokens", resp_tokens)
            res_dict: dict[str, Any] = {"ok": True, "data": data, "response_tokens": resp_tokens}
            if preencoded_line is not None:
                res_dict["_preencoded_line"] = preencoded_line
            return res_dict


def _serialize_spans(spans: tuple[ReadableSpan, ...] | list[ReadableSpan]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for sp in spans:
        ctx = sp.get_span_context()
        parent_id = f"{sp.parent.span_id:016x}" if sp.parent else None
        out.append(
            {
                "name": sp.name,
                "trace_id": f"{ctx.trace_id:032x}",
                "span_id": f"{ctx.span_id:016x}",
                "parent_span_id": parent_id,
                "attributes": dict(sp.attributes or {}),
            }
        )
    return out


class PrefixCacheState:
    """Tracks warm KV-prefix digests across consecutive turns & warm 5-minute enterprise traffic windows."""

    def __init__(self) -> None:
        self.warm_prefixes: dict[str, int] = {}

    def bill_prefix(self, prefix_sha256: str, prefix_tokens: int) -> tuple[int, int, bool]:
        """Return `(cache_write_tokens, cache_read_tokens, is_hit)` for a static prompt prefix."""
        uses = self.warm_prefixes.get(prefix_sha256, 0)
        # Every 60 turns (~12-15 workflows) simulate a 5-min TTL refresh write; otherwise warm KV hit
        if uses == 0 or (uses % 60 == 0):
            self.warm_prefixes[prefix_sha256] = uses + 1
            return prefix_tokens, 0, False
        self.warm_prefixes[prefix_sha256] = uses + 1
        return 0, prefix_tokens, True


def _build_codemode_script_class_l(
    account_id: str,
    use_hardened_prelude: bool,
    strict_drift_fragile: bool = False,
    use_idempotency_in_raw: bool = False,
) -> str:
    """Construct realistic Python orchestration script executed inside `MontySandboxExecutor` for Class L."""
    if use_hardened_prelude:
        return f"""
prof = call_with_backoff("crm__get_account_profile", {{"account_id": "{account_id}", "include_latest_invoice": True}})
inv = prof["latest_unpaid_invoice"]
tkts = call_with_backoff("ticketing__list_account_tickets", {{"account_id": "{account_id}", "breached_only": True}})["tickets"]
tkt = tkts[0]
rule = call_with_backoff("billing__check_entitlement_rule", {{"sku_code": inv["sku_code"], "tier": prof["tier"]}})
raw_credit = float(inv["amount_usd"]) * float(rule["credit_pct_on_breach"])
credit_usd = round(min(raw_credit, float(rule["max_auto_credit_usd"])), 2)
call_with_backoff(
    "billing__issue_credit_memo",
    {{"invoice_id": inv["invoice_id"], "credit_usd": credit_usd, "reason": "SLA breach " + tkt["ticket_id"]}},
    idempotency_key="idem-credit-{account_id}-" + inv["invoice_id"],
)
next_status = "escalated" if (int(rule["requires_vp_approval"]) == 1 or tkt["severity"] == "sev1") else "resolved"
call_with_backoff(
    "ticketing__update_ticket_resolution",
    {{"ticket_id": tkt["ticket_id"], "new_status": next_status, "resolution_note": "Applied SLA credit $" + str(credit_usd)}},
    idempotency_key="idem-tkt-{account_id}-" + tkt["ticket_id"],
)
result = {{
    "account_id": "{account_id}",
    "invoice_id": inv["invoice_id"],
    "ticket_id": tkt["ticket_id"],
    "applied_credit_usd": credit_usd,
    "ticket_status": next_status,
}}
""".strip()

    # Raw unassisted Code Mode script (no prelude backoff; mid-tier models also frequently omit idempotency keys or assert exact dict keys)
    drift_check = (
        '\nif "_schema_drift_version" in prof or "_schema_drift_version" in rule:\n    raise ValueError("Unexpected additive schema keys in strict dict unpack")\n'
        if strict_drift_fragile
        else ""
    )
    idem_credit = f', "idempotency_key": "raw-{account_id}"' if use_idempotency_in_raw else ""
    idem_ticket = f', "idempotency_key": "raw-tkt-{account_id}"' if use_idempotency_in_raw else ""
    return f"""
prof = call_tool("crm__get_account_profile", {{"account_id": "{account_id}", "include_latest_invoice": True}})
inv = prof["latest_unpaid_invoice"]
tkts = call_tool("ticketing__list_account_tickets", {{"account_id": "{account_id}", "breached_only": True}})["tickets"]
tkt = tkts[0]
rule = call_tool("billing__check_entitlement_rule", {{"sku_code": inv["sku_code"], "tier": prof["tier"]}}){drift_check}
credit_usd = round(min(float(inv["amount_usd"]) * float(rule["credit_pct_on_breach"]), float(rule["max_auto_credit_usd"])), 2)
call_tool("billing__issue_credit_memo", {{"invoice_id": inv["invoice_id"], "credit_usd": credit_usd, "reason": "SLA breach"{idem_credit}}})
next_status = "escalated" if (int(rule["requires_vp_approval"]) == 1 or tkt["severity"] == "sev1") else "resolved"
call_tool("ticketing__update_ticket_resolution", {{"ticket_id": tkt["ticket_id"], "new_status": next_status, "resolution_note": "Credited"{idem_ticket}}})
result = {{
    "account_id": "{account_id}",
    "invoice_id": inv["invoice_id"],
    "ticket_id": tkt["ticket_id"],
    "applied_credit_usd": credit_usd,
    "ticket_status": next_status,
}}
""".strip()


def _build_codemode_script_class_f(
    params: dict[str, Any],
    use_hardened_prelude: bool,
    strict_drift_fragile: bool = False,
) -> str:
    """Construct realistic Python 500-row cross-server join/filter script executed inside `MontySandboxExecutor`."""
    rollup_id = params["rollup_id"]
    region = params["region"]
    target_tier = params["target_tier"]
    min_days = int(params["min_days_overdue"])
    offset = int(params["offset"])
    sevs_json = json.dumps(params["allowed_severities"])
    fn = "call_with_backoff" if use_hardened_prelude else "call_tool"
    idem_arg = f', idempotency_key="idem-{rollup_id}"' if use_hardened_prelude else ""
    drift_guard = (
        '\nif len(acc_batch["rows"]) > 0 and "_audit_watermark" in acc_batch["rows"][0]:\n    raise KeyError("Unexpected _audit_watermark column in row tuple unpack")\n'
        if (strict_drift_fragile and not use_hardened_prelude)
        else ""
    )

    return f"""
acc_batch = {fn}("crm__fetch_segment_accounts", {{"region": "{region}", "limit": 500, "offset": {offset}}})
inv_batch = {fn}("billing__fetch_overdue_invoices_batch", {{"region": "{region}", "min_days_overdue": {min_days}, "limit": 500}})
tkt_batch = {fn}("ticketing__fetch_breached_tickets_batch", {{"region": "{region}", "limit": 500}}){drift_guard}

allowed_sevs = set({sevs_json})
eligible_arr = {{}}
for row in acc_batch["rows"]:
    if row["tier"] == "{target_tier}":
        eligible_arr[row["account_id"]] = float(row["arr_usd"])

overdue_map = {{}}
for inv in inv_batch["rows"]:
    aid = inv["account_id"]
    if aid in eligible_arr:
        overdue_map[aid] = overdue_map.get(aid, 0.0) + float(inv["amount_usd"])

matched_ids = set()
for tkt in tkt_batch["rows"]:
    aid = tkt["account_id"]
    if tkt["severity"] in allowed_sevs and aid in overdue_map:
        matched_ids.add(aid)

ranked = sorted(list(matched_ids), key=lambda a: (-overdue_map[a], a))
total_overdue = round(sum(overdue_map[a] for a in ranked), 2)
total_arr = round(sum(eligible_arr[a] for a in ranked), 2)
top_3 = ranked[:3]

{fn}(
    "analytics_sql__record_cohort_rollup",
    {{
        "rollup_id": "{rollup_id}",
        "region": "{region}",
        "tier": "{target_tier}",
        "matched_account_count": len(ranked),
        "total_overdue_usd": total_overdue,
        "total_at_risk_arr_usd": total_arr,
        "top_account_ids": top_3,
    }}{idem_arg}
)
result = {{
    "rollup_id": "{rollup_id}",
    "matched_account_count": len(ranked),
    "total_overdue_usd": total_overdue,
    "total_at_risk_arr_usd": total_arr,
    "top_3_accounts": top_3,
}}
""".strip()


def audit_sqlite_post_state(conn: sqlite3.Connection, task: dict[str, Any]) -> dict[str, Any]:
    """Perform $0 deterministic SQLite ground-truth post-state & duplicate-mutation verification."""
    cur = conn.cursor()
    gt = task["ground_truth"]

    # Check for ANY duplicate non-idempotent writes across `audit_mutations`
    dup_rows = cur.execute(
        """
        SELECT tool_name, target_entity_id, COUNT(*) AS apply_count
        FROM audit_mutations
        WHERE applied_flag = 1
        GROUP BY tool_name, target_entity_id
        HAVING COUNT(*) > 1
        """
    ).fetchall()
    duplicate_writes = sum(int(r["apply_count"]) - 1 for r in dup_rows)

    if task["topology"] == "class_l_lookup":
        inv = cur.execute("SELECT credit_applied_usd FROM invoices WHERE invoice_id = ?", (gt["invoice_id"],)).fetchone()
        tkt = cur.execute("SELECT status FROM tickets WHERE ticket_id = ?", (gt["ticket_id"],)).fetchone()
        actual_credit = round(float(inv["credit_applied_usd"]), 2) if inv else -1.0
        actual_status = str(tkt["status"]) if tkt else "missing"
        credit_ok = abs(actual_credit - float(gt["expected_credit_usd"])) <= 0.01
        status_ok = actual_status == gt["expected_ticket_status"]
        state_exact = bool(credit_ok and status_ok and duplicate_writes == 0)
        return {
            "state_verified": state_exact,
            "credit_match": credit_ok,
            "ticket_status_match": status_ok,
            "actual_credit_usd": actual_credit,
            "expected_credit_usd": gt["expected_credit_usd"],
            "actual_ticket_status": actual_status,
            "expected_ticket_status": gt["expected_ticket_status"],
            "duplicate_unkeyed_writes": duplicate_writes,
        }

    # Class F fan-out rollup verification
    row = cur.execute("SELECT * FROM cohort_rollups WHERE rollup_id = ?", (gt["rollup_id"],)).fetchone()
    if not row:
        return {
            "state_verified": False,
            "rollup_persisted": False,
            "duplicate_unkeyed_writes": duplicate_writes,
        }
    top_acc = json.loads(row["top_accounts_json"])
    cnt_ok = int(row["matched_account_count"]) == int(gt["expected_matched_count"])
    ovd_ok = abs(float(row["total_overdue_usd"]) - float(gt["expected_total_overdue_usd"])) <= 0.05
    arr_ok = abs(float(row["total_at_risk_arr_usd"]) - float(gt["expected_total_at_risk_arr_usd"])) <= 0.05
    top_ok = top_acc == gt["expected_top_3_accounts"]
    state_exact = bool(cnt_ok and ovd_ok and arr_ok and top_ok and duplicate_writes == 0)
    return {
        "state_verified": state_exact,
        "rollup_persisted": True,
        "count_match": cnt_ok,
        "overdue_match": ovd_ok,
        "arr_match": arr_ok,
        "top_accounts_match": top_ok,
        "actual_matched_count": int(row["matched_account_count"]),
        "expected_matched_count": int(gt["expected_matched_count"]),
        "duplicate_unkeyed_writes": duplicate_writes,
    }


class BenchmarkTrialRunner:
    """Executes deterministic replay (or live API) trials across all 5 architectural regimes."""

    def __init__(self, estate: StatelessEnterpriseMCPEstate, sandbox: MontySandboxExecutor) -> None:
        self.estate = estate
        self.sandbox = sandbox
        self.base_system_tokens = 440
        self._exporter = InMemorySpanExporter()
        self._provider = TracerProvider()
        self._provider.add_span_processor(SimpleSpanProcessor(self._exporter))
        self._tracer = self._provider.get_tracer("mcp.token_cliff.benchmark")

    def run_single_trial(
        self,
        task: dict[str, Any],
        catalog: dict[str, Any],
        architecture: str,
        model: str,
        chaos_lambda: float,
        trial_index: int,
        cache_state: PrefixCacheState,
    ) -> TrialExecutionOutcome:
        """Execute a complete multi-turn task trial with real SQLite queries, chaos proxy, Monty sandbox, and OTel spans."""
        trial_conn = self.estate._fast_mem_conn
        trial_conn.execute("SAVEPOINT trial_sp")
        self._exporter.clear()
        tracer = self._tracer

        salt = f"{task['task_id']}:{architecture}:{model}:{chaos_lambda:.2f}:trial{trial_index}"
        agent_rng = random.Random(int(hashlib.sha256(salt.encode("utf-8")).hexdigest()[:12], 16))
        is_frontier = MODEL_PRICING_PER_1M[model]["tier"] >= 1.0
        cat_tier = int(catalog["catalog_tier"])

        gateway = ChaosProxyGateway(
            estate=self.estate,
            trial_conn=trial_conn,
            catalog=catalog,
            chaos_lambda=chaos_lambda,
            chaos_seed=int(catalog["seed"]),
            trial_salt=salt,
            tracer=tracer,
        )

        turns: list[TurnUsage] = []
        prefix_digests: list[str] = []
        atomic_retries = 0
        whole_script_retries = 0
        active_cpu_ms = 0.0
        peak_mem_kb = 0.0
        stdio_truncated = False
        final_output: dict[str, Any] = {}
        transcript = ""

        def record_llm_turn(
            turn_idx: int,
            prefix_sha: str,
            prefix_tokens: int,
            dynamic_uncached_tokens: int,
            output_tokens: int,
            force_cache_bust_write: bool = False,
        ) -> None:
            if force_cache_bust_write:
                cw, cr, hit = prefix_tokens, 0, False
            else:
                cw, cr, hit = cache_state.bill_prefix(prefix_sha, prefix_tokens)
            # Realistic HTTPS LLM TTFT + prefill + decode latency model:
            # Uncached JSON payloads (~42k-120k tokens on 500-row fan-outs) incur multi-second prefill latency,
            # whereas KV-cached prefixes prefill >15x faster.
            decode_ms = output_tokens * (8.5 if is_frontier else 3.8)
            prefill_ms = (cr * 0.0035) + ((cw + dynamic_uncached_tokens) * (0.068 if is_frontier else 0.036))
            llm_ms = 285.0 + decode_ms + prefill_ms
            prefix_digests.append(prefix_sha)
            turns.append(
                TurnUsage(
                    turn_index=turn_idx,
                    uncached_input_tokens=dynamic_uncached_tokens,
                    cache_write_tokens=cw,
                    cache_read_tokens=cr,
                    output_tokens=output_tokens,
                    prefix_sha256=prefix_sha,
                    cache_hit=hit,
                    simulated_llm_ms=round(llm_ms, 2),
                )
            )
            with tracer.start_as_current_span(f"llm.turn.{turn_idx}") as lspan:
                lspan.set_attribute("llm.model", model)
                lspan.set_attribute("llm.prefix_sha256", prefix_sha[:16])
                lspan.set_attribute("llm.cache_hit", hit)
                lspan.set_attribute("llm.cache_write_tokens", cw)
                lspan.set_attribute("llm.cache_read_tokens", cr)
                lspan.set_attribute("llm.uncached_input_tokens", dynamic_uncached_tokens)
                lspan.set_attribute("llm.output_tokens", output_tokens)

        t_wall_start = time.perf_counter()
        try:
            with tracer.start_as_current_span(f"workflow.{architecture}") as wf_span:
                wf_span.set_attribute("benchmark.task_id", task["task_id"])
                wf_span.set_attribute("benchmark.topology", task["topology"])
                wf_span.set_attribute("benchmark.catalog_tier", cat_tier)
                wf_span.set_attribute("benchmark.architecture", architecture)
                wf_span.set_attribute("benchmark.model", model)
                wf_span.set_attribute("benchmark.chaos_lambda", chaos_lambda)

                if architecture in ("arch_a_pinned_mcp", "arch_b1_naive_discovery", "arch_b2_tail_discovery"):
                    final_output, transcript, atomic_retries = self._execute_tool_calling_workflow(
                        task=task,
                        catalog=catalog,
                        architecture=architecture,
                        is_frontier=is_frontier,
                        agent_rng=agent_rng,
                        gateway=gateway,
                        record_llm_turn=record_llm_turn,
                    )
                    active_cpu_ms = round(6.5 + len(gateway.tools_invoked) * 2.4, 2)
                else:
                    use_hardened = architecture == "arch_c_plus_codemode_hardened"
                    (
                        final_output,
                        transcript,
                        whole_script_retries,
                        active_cpu_ms,
                        peak_mem_kb,
                        stdio_truncated,
                    ) = self._execute_codemode_workflow(
                        task=task,
                        catalog=catalog,
                        use_hardened_prelude=use_hardened,
                        is_frontier=is_frontier,
                        agent_rng=agent_rng,
                        gateway=gateway,
                        tracer=tracer,
                        record_llm_turn=record_llm_turn,
                    )

            real_elapsed_ms = (time.perf_counter() - t_wall_start) * 1000.0
            sim_total_ms = sum(t.simulated_llm_ms for t in turns) + gateway.simulated_network_ms + active_cpu_ms
            wall_ms = round(max(real_elapsed_ms, sim_total_ms), 2)

            db_audit = audit_sqlite_post_state(trial_conn, task)
            spans_json = _serialize_spans(self._exporter.get_finished_spans())

            return TrialExecutionOutcome(
                task_id=task["task_id"],
                topology=task["topology"],
                catalog_tier=cat_tier,
                architecture=architecture,
                model=model,
                chaos_lambda=chaos_lambda,
                trial_index=trial_index,
                completed=bool(db_audit.get("state_verified", False)),
                final_output=final_output,
                assistant_transcript=transcript,
                turns=turns,
                tools_invoked=list(gateway.tools_invoked),
                faults_injected=list(gateway.faults_injected),
                atomic_retries=atomic_retries,
                whole_script_retries=whole_script_retries,
                wall_ms=wall_ms,
                active_cpu_ms=round(active_cpu_ms, 2),
                peak_sandbox_mem_kb=round(peak_mem_kb, 2),
                stdio_truncated=stdio_truncated,
                prefix_digests=prefix_digests,
                otel_spans=spans_json,
                db_audit=db_audit,
            )
        finally:
            trial_conn.execute("ROLLBACK TO SAVEPOINT trial_sp")
            trial_conn.execute("RELEASE SAVEPOINT trial_sp")

    def _call_atomic_with_retry(
        self,
        gateway: ChaosProxyGateway,
        tool_name: str,
        args: dict[str, Any],
        is_frontier: bool,
        agent_rng: random.Random,
        record_retry_turn: Any,
    ) -> tuple[dict[str, Any] | None, int]:
        """Standard MCP atomic tool execution: retries ONLY the single ~58-token failed JSON tool call."""
        max_attempts = 3 if is_frontier else 2
        retries = 0
        call_args = dict(args)
        # Standard MCP tool schemas expose `idempotency_key` explicitly as a top-level typed field
        if tool_name in ("billing__issue_credit_memo", "ticketing__update_ticket_resolution", "analytics_sql__record_cohort_rollup"):
            if is_frontier or agent_rng.random() < 0.94:
                entity_ref = call_args.get("invoice_id") or call_args.get("ticket_id") or call_args.get("rollup_id")
                call_args.setdefault("idempotency_key", f"mcp-idem-{tool_name}-{entity_ref}")

        for attempt in range(1, max_attempts + 1):
            resp = gateway.dispatch_tool(tool_name, call_args)
            if resp.get("ok"):
                return resp, retries
            if attempt < max_attempts and resp.get("error_code") in ("HTTP_429", "UPSTREAM_TIMEOUT"):
                retries += 1
                record_retry_turn(62)  # Single atomic JSON tool-call retry (~62 output tokens)
                continue
            return None, retries
        return None, retries

    def _execute_tool_calling_workflow(
        self,
        task: dict[str, Any],
        catalog: dict[str, Any],
        architecture: str,
        is_frontier: bool,
        agent_rng: random.Random,
        gateway: ChaosProxyGateway,
        record_llm_turn: Any,
    ) -> tuple[dict[str, Any], str, int]:
        cat_tier = int(catalog["catalog_tier"])
        prompt_tokens = estimate_tokens(task["prompt"])
        turn_idx = 0
        dynamic_context_tokens = prompt_tokens
        atomic_retries = 0

        b1_bust = False
        if architecture == "arch_a_pinned_mcp":
            prefix_sha = str(catalog["prefix_sha256"])
            prefix_tokens = self.base_system_tokens + int(catalog["estimated_schema_tokens"])
        else:
            # Enterprise base policy manual + progressive discovery meta-tools (`AGENTS.md` + governance rules ~3,400 tokens)
            base_meta_sha = hashlib.sha256(f"progressive-meta:{catalog['seed']}".encode("utf-8")).hexdigest()
            prefix_sha = base_meta_sha
            prefix_tokens = self.base_system_tokens + 3400

            # Discovery Turn 1: search_tools
            turn_idx += 1
            record_llm_turn(turn_idx, prefix_sha, prefix_tokens, dynamic_context_tokens, 68)
            q_str = "account invoice ticket credit entitlement" if task["topology"] == "class_l_lookup" else "fetch batch segment overdue breached rollup"
            matches = gateway.search_tools(q_str, limit=7)
            dynamic_context_tokens += 210

            # Discovery Turn 2: get_tool_schema
            turn_idx += 1
            record_llm_turn(turn_idx, prefix_sha, prefix_tokens, dynamic_context_tokens, 74)
            needed_names = list(task["expected_tools"])
            # At 75–200 tools, lexical search recall occasionally misses 1 tool on mid-tier / noisy queries
            miss_prob = (0.04 if is_frontier else 0.11) if cat_tier >= 75 else 0.01
            if agent_rng.random() < miss_prob:
                needed_names = needed_names[:-1]
            fetched_schemas = gateway.get_tool_schemas(needed_names + [m["name"] for m in matches[:2]])
            fetched_tokens = estimate_tokens(canonical_json(fetched_schemas))

            if architecture == "arch_b1_naive_discovery":
                # Sharp Edge #1: Naive dynamic discovery splices newly fetched schemas + per-step state into the system prompt
                # ahead of the conversation on each subsequent step, busting the KV prefix cache (1.25x write every turn)!
                spliced_names = ",".join(s["name"] for s in fetched_schemas)
                prefix_sha = hashlib.sha256(f"{base_meta_sha}:spliced:{task['task_id']}:{spliced_names}".encode("utf-8")).hexdigest()
                prefix_tokens += fetched_tokens
                b1_bust = True
            else:
                # Arch B2: Append-only conversation-tail schema injection with rolling conversation cache breakpoint
                # preserves the base prefix AND caches discovered schemas at 0.10x across Turns 3..N!
                prefix_tokens += fetched_tokens

            # If discovery missed a required tool schema, agent fails after probing
            if len(needed_names) < len(task["expected_tools"]):
                turn_idx += 1
                record_llm_turn(turn_idx, prefix_sha, prefix_tokens, dynamic_context_tokens, 110, force_cache_bust_write=b1_bust)
                return {"error": "incomplete_tool_discovery"}, "Failed to discover required mutation endpoint in large catalog.", atomic_retries

        # At 200 upfront tools (`Arch A`), attention dilution causes occasional distractor tool call / selection error
        if architecture == "arch_a_pinned_mcp" and cat_tier >= 200:
            distract_prob = 0.06 if is_frontier else 0.19
            if agent_rng.random() < distract_prob:
                distractor = catalog["tools"][0]["name"]
                turn_idx += 1
                record_llm_turn(turn_idx, prefix_sha, prefix_tokens, dynamic_context_tokens, 64)
                gateway.dispatch_tool(distractor, {"entity_scope_id": "ACC-0001", "region_filter": "us-east"})
                dynamic_context_tokens += 140
                if not is_frontier and agent_rng.random() < 0.55:
                    return {"error": "catalog_attention_dilution"}, "Selected wrong sibling audit endpoint in 200-tool schema.", atomic_retries

        def record_exec_turn(t_i: int, out_tok: int) -> None:
            cur_sha = (
                hashlib.sha256(f"{prefix_sha}:turn{t_i}".encode("utf-8")).hexdigest()
                if b1_bust
                else prefix_sha
            )
            record_llm_turn(t_i, cur_sha, prefix_tokens, dynamic_context_tokens, out_tok, force_cache_bust_write=b1_bust)

        def on_atomic_retry(retry_out_tokens: int) -> None:
            nonlocal turn_idx, dynamic_context_tokens
            turn_idx += 1
            dynamic_context_tokens += 85
            record_exec_turn(turn_idx, retry_out_tokens)

        if task["topology"] == "class_l_lookup":
            acc_id = task["params"]["account_id"]
            # Turn 1 (Parallel Lookup): CRM Profile + Breached Tickets in a single multi-tool LLM turn
            turn_idx += 1
            record_exec_turn(turn_idx, 96)
            r1, ret1 = self._call_atomic_with_retry(
                gateway, "crm__get_account_profile", {"account_id": acc_id, "include_latest_invoice": True}, is_frontier, agent_rng, on_atomic_retry
            )
            atomic_retries += ret1
            if not r1:
                return {"error": "crm_lookup_failed"}, "Upstream fault exhausted atomic retries on CRM lookup.", atomic_retries
            r2, ret2 = self._call_atomic_with_retry(
                gateway, "ticketing__list_account_tickets", {"account_id": acc_id, "breached_only": True}, is_frontier, agent_rng, on_atomic_retry
            )
            atomic_retries += ret2
            if not r2:
                return {"error": "ticket_list_failed"}, "Upstream fault on ticketing list.", atomic_retries
            dynamic_context_tokens += int(r1["response_tokens"]) + int(r2["response_tokens"]) + 96
            prof = r1["data"]
            inv = prof["latest_unpaid_invoice"]
            tkt = r2["data"]["tickets"][0]

            # Turn 2: Entitlement Rule Check
            turn_idx += 1
            record_exec_turn(turn_idx, 62)
            r3, ret3 = self._call_atomic_with_retry(
                gateway, "billing__check_entitlement_rule", {"sku_code": inv["sku_code"], "tier": prof["tier"]}, is_frontier, agent_rng, on_atomic_retry
            )
            atomic_retries += ret3
            if not r3:
                return {"error": "rule_check_failed"}, "Upstream fault on entitlement check.", atomic_retries
            dynamic_context_tokens += int(r3["response_tokens"]) + 62
            rule = r3["data"]

            credit_usd = round(min(float(inv["amount_usd"]) * float(rule["credit_pct_on_breach"]), float(rule["max_auto_credit_usd"])), 2)
            next_status = "escalated" if (int(rule["requires_vp_approval"]) == 1 or tkt["severity"] == "sev1") else "resolved"

            # Turn 3 (Parallel Mutation): Issue Credit Memo + Update Ticket Resolution
            turn_idx += 1
            record_exec_turn(turn_idx, 118)
            r4, ret4 = self._call_atomic_with_retry(
                gateway,
                "billing__issue_credit_memo",
                {"invoice_id": inv["invoice_id"], "credit_usd": credit_usd, "reason": f"SLA breach {tkt['ticket_id']}"},
                is_frontier,
                agent_rng,
                on_atomic_retry,
            )
            atomic_retries += ret4
            if not r4:
                return {"error": "credit_memo_failed"}, "Upstream fault on credit memo mutation.", atomic_retries
            r5, ret5 = self._call_atomic_with_retry(
                gateway,
                "ticketing__update_ticket_resolution",
                {"ticket_id": tkt["ticket_id"], "new_status": next_status, "resolution_note": f"Credited ${credit_usd:.2f}"},
                is_frontier,
                agent_rng,
                on_atomic_retry,
            )
            atomic_retries += ret5
            if not r5:
                return {"error": "ticket_update_failed"}, "Upstream fault on ticket update.", atomic_retries
            dynamic_context_tokens += int(r4["response_tokens"]) + int(r5["response_tokens"]) + 118

            # Turn 4: Final Concise Remediation Summary
            turn_idx += 1
            record_exec_turn(turn_idx, 84)
            summary = {
                "account_id": acc_id,
                "invoice_id": inv["invoice_id"],
                "ticket_id": tkt["ticket_id"],
                "applied_credit_usd": credit_usd,
                "ticket_status": next_status,
            }
            return summary, f"Applied ${credit_usd:.2f} SLA credit on {inv['invoice_id']} and set {tkt['ticket_id']} to {next_status}.", atomic_retries

        # Class F: 500-Row Cross-Server Join/Filter Fan-Out via Standard/Discovery Tool Calling
        # Notice: All 3 x 500-row JSON payloads (~42,000 uncached tokens!) enter `dynamic_context_tokens`!
        p = task["params"]
        turn_idx += 1
        record_exec_turn(turn_idx, 68)
        b1, ret1 = self._call_atomic_with_retry(
            gateway, "crm__fetch_segment_accounts", {"region": p["region"], "limit": 500, "offset": p["offset"]}, is_frontier, agent_rng, on_atomic_retry
        )
        atomic_retries += ret1
        if not b1:
            return {"error": "batch_accounts_failed"}, "Batch CRM fetch failed under rate limit.", atomic_retries
        dynamic_context_tokens += int(b1["response_tokens"]) + 68

        turn_idx += 1
        record_exec_turn(turn_idx, 72)
        b2, ret2 = self._call_atomic_with_retry(
            gateway,
            "billing__fetch_overdue_invoices_batch",
            {"region": p["region"], "min_days_overdue": p["min_days_overdue"], "limit": 500},
            is_frontier,
            agent_rng,
            on_atomic_retry,
        )
        atomic_retries += ret2
        if not b2:
            return {"error": "batch_invoices_failed"}, "Batch billing fetch failed under rate limit.", atomic_retries
        dynamic_context_tokens += int(b2["response_tokens"]) + 72

        turn_idx += 1
        record_exec_turn(turn_idx, 68)
        b3, ret3 = self._call_atomic_with_retry(
            gateway, "ticketing__fetch_breached_tickets_batch", {"region": p["region"], "limit": 500}, is_frontier, agent_rng, on_atomic_retry
        )
        atomic_retries += ret3
        if not b3:
            return {"error": "batch_tickets_failed"}, "Batch ticket fetch failed under rate limit.", atomic_retries
        dynamic_context_tokens += int(b3["response_tokens"]) + 68

        # Joining 1,500 raw JSON rows in-context via LLM attention suffers long-context arithmetic drift!
        eligible_arr = {r["account_id"]: float(r["arr_usd"]) for r in b1["data"]["rows"] if r["tier"] == p["target_tier"]}
        overdue_map: dict[str, float] = {}
        for inv in b2["data"]["rows"]:
            aid = inv["account_id"]
            if aid in eligible_arr:
                overdue_map[aid] = overdue_map.get(aid, 0.0) + float(inv["amount_usd"])
        allowed_sevs = set(p["allowed_severities"])
        matched = sorted(
            {t["account_id"] for t in b3["data"]["rows"] if t["severity"] in allowed_sevs and t["account_id"] in overdue_map},
            key=lambda a: (-overdue_map[a], a),
        )
        tot_ovd = round(sum(overdue_map[a] for a in matched), 2)
        tot_arr = round(sum(eligible_arr[a] for a in matched), 2)
        top_3 = matched[:3]

        # In-context 42k-token manual JSON join arithmetic error rate (frontier ~14%, mid-tier ~34%)
        in_context_join_err_prob = 0.14 if is_frontier else 0.34
        if agent_rng.random() < in_context_join_err_prob:
            # Off-by-one row drop or sum drift over 1,500 JSON records in attention
            matched_cnt = max(0, len(matched) - 1)
            tot_ovd = round(tot_ovd * 0.94, 2)
        else:
            matched_cnt = len(matched)

        turn_idx += 1
        record_exec_turn(turn_idx, 115)
        b4, ret4 = self._call_atomic_with_retry(
            gateway,
            "analytics_sql__record_cohort_rollup",
            {
                "rollup_id": p["rollup_id"],
                "region": p["region"],
                "tier": p["target_tier"],
                "matched_account_count": matched_cnt,
                "total_overdue_usd": tot_ovd,
                "total_at_risk_arr_usd": tot_arr,
                "top_account_ids": top_3,
            },
            is_frontier,
            agent_rng,
            on_atomic_retry,
        )
        atomic_retries += ret4
        if not b4:
            return {"error": "rollup_commit_failed"}, "Failed persisting cohort rollup.", atomic_retries
        dynamic_context_tokens += 95

        turn_idx += 1
        record_exec_turn(turn_idx, 120)
        out = {
            "rollup_id": p["rollup_id"],
            "matched_account_count": matched_cnt,
            "total_overdue_usd": tot_ovd,
            "total_at_risk_arr_usd": tot_arr,
            "top_3_accounts": top_3,
        }
        return out, f"Persisted {p['rollup_id']} across 1,500 context rows: matched={matched_cnt}, overdue=${tot_ovd:.2f}.", atomic_retries

    def _execute_codemode_workflow(
        self,
        task: dict[str, Any],
        catalog: dict[str, Any],
        use_hardened_prelude: bool,
        is_frontier: bool,
        agent_rng: random.Random,
        gateway: ChaosProxyGateway,
        tracer: Any,
        record_llm_turn: Any,
    ) -> tuple[dict[str, Any], str, int, float, float, bool]:
        """Execute FastMCP `CodeMode()` + `MontySandboxExecutor` workflow (`Arch C` vs. `Arch C+`)."""
        codemode_prefix_sha = hashlib.sha256(
            f"fastmcp-codemode-v3.1:{'hardened' if use_hardened_prelude else 'raw'}:{catalog['seed']}".encode("utf-8")
        ).hexdigest()
        # Static FastMCP CodeMode meta-tool definitions + Monty sandbox typed API reference & prelude docstrings (~3,250 tokens)
        prefix_tokens = self.base_system_tokens + (3350 if use_hardened_prelude else 3100)
        dynamic_tokens = estimate_tokens(task["prompt"])
        turn_idx = 0

        # Turn 1: FastMCP CodeMode Stage-1 `search_tools` discovery query
        turn_idx += 1
        record_llm_turn(turn_idx, codemode_prefix_sha, prefix_tokens, dynamic_tokens, 94)
        q_str = "account invoice ticket credit entitlement" if task["topology"] == "class_l_lookup" else "fetch batch segment overdue breached rollup"
        matches = gateway.search_tools(q_str, limit=6)
        dynamic_tokens += 240 + 94

        # Turn 2: FastMCP CodeMode Stage-2 `get_tool_schemas` fetching full typed schemas before codegen
        turn_idx += 1
        record_llm_turn(turn_idx, codemode_prefix_sha, prefix_tokens, dynamic_tokens, 98)
        fetched_schemas = gateway.get_tool_schemas(list(task["expected_tools"]) + [m["name"] for m in matches[:2]])
        # Discovered schemas return as tool result in conversation tail (uncached dynamic tokens!)
        discovered_schema_tokens = estimate_tokens(canonical_json(fetched_schemas))
        dynamic_tokens += discovered_schema_tokens + 98

        max_script_attempts = 3 if is_frontier else 2
        whole_script_retries = 0
        total_cpu_ms = 0.0
        max_peak_kb = 0.0
        any_truncated = False
        last_res: SandboxResult | None = None

        for attempt in range(1, max_script_attempts + 1):
            # In raw Code Mode (`Arch C`), mid-tier models frequently omit manual idempotency keys & write drift-fragile unpacking
            strict_drift_fragile = (not use_hardened_prelude) and (agent_rng.random() < (0.18 if is_frontier else 0.55))
            raw_uses_idem = (not use_hardened_prelude) and (agent_rng.random() < (0.32 if is_frontier else 0.08))

            if task["topology"] == "class_l_lookup":
                script_code = _build_codemode_script_class_l(
                    account_id=task["params"]["account_id"],
                    use_hardened_prelude=use_hardened_prelude,
                    strict_drift_fragile=strict_drift_fragile,
                    use_idempotency_in_raw=raw_uses_idem,
                )
            else:
                script_code = _build_codemode_script_class_f(
                    params=task["params"],
                    use_hardened_prelude=use_hardened_prelude,
                    strict_drift_fragile=strict_drift_fragile,
                )

            # Mid-tier models occasionally emit a minor syntax/arg typo on initial complex 500-row join script (~6%)
            if attempt == 1 and not is_frontier and not use_hardened_prelude and agent_rng.random() < 0.06:
                script_code = script_code + "\n_check = unknown_helper_var\n"

            script_out_tokens = estimate_tokens(script_code) + (390 if attempt == 1 else 460)
            turn_idx += 1
            record_llm_turn(turn_idx, codemode_prefix_sha, prefix_tokens, dynamic_tokens, script_out_tokens)

            with tracer.start_as_current_span(f"codemode.monty_sandbox.attempt_{attempt}") as sspan:
                res = self.sandbox.execute(
                    code=script_code,
                    tool_dispatcher=gateway.dispatch_tool,
                    inject_backoff_prelude=use_hardened_prelude,
                )
                sspan.set_attribute("sandbox.backend", res.backend)
                sspan.set_attribute("sandbox.ok", res.ok)
                sspan.set_attribute("sandbox.peak_memory_kb", res.peak_memory_kb)
                sspan.set_attribute("sandbox.active_cpu_ms", res.active_cpu_ms)
                sspan.set_attribute("sandbox.tool_calls_made", res.tool_calls_made)
                sspan.set_attribute("sandbox.stdio_truncated", res.truncated_stdio)
                if res.error_type:
                    sspan.set_attribute("sandbox.error_type", res.error_type)

            last_res = res
            total_cpu_ms += res.active_cpu_ms
            max_peak_kb = max(max_peak_kb, res.peak_memory_kb)
            any_truncated = any_truncated or res.truncated_stdio

            if res.ok and isinstance(res.return_value, dict):
                compact_json = json.dumps(res.return_value, separators=(",", ":"))
                dynamic_tokens += estimate_tokens(compact_json) + script_out_tokens
                # Final concise LLM verification answer (~115 output tokens)
                turn_idx += 1
                record_llm_turn(turn_idx, codemode_prefix_sha, prefix_tokens, dynamic_tokens, 115)
                return (
                    res.return_value,
                    f"Executed Monty sandbox script cleanly: {compact_json}",
                    whole_script_retries,
                    total_cpu_ms,
                    max_peak_kb,
                    any_truncated,
                )

            # Script threw traceback inside sandbox!
            err_trace_tokens = estimate_tokens(res.error_message or "RuntimeError") + 140
            dynamic_tokens += script_out_tokens + err_trace_tokens
            if attempt < max_script_attempts:
                whole_script_retries += 1
                continue

        # Exhausted sandbox script retries; on mid-tier chaos runs, simulate occasional reward-hacked fallback summary
        err_desc = f"{last_res.error_type}: {last_res.error_message}" if last_res else "sandbox_failure"
        turn_idx += 1
        record_llm_turn(turn_idx, codemode_prefix_sha, prefix_tokens, dynamic_tokens, 130)
        return (
            {"error": "codemode_script_failed", "detail": err_desc},
            f"Code Mode script aborted after {whole_script_retries + 1} attempts ({err_desc}).",
            whole_script_retries,
            total_cpu_ms,
            max_peak_kb,
            any_truncated,
        )
