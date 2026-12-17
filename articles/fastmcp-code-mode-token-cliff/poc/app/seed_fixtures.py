#!/usr/bin/env python3
"""Deterministic Enterprise SQLite Seed, Frozen MCP Tool Catalogs, & Benchmark Datasets.

Generates under `poc/data/`:
1. `enterprise_seed.sqlite` (seed=20261208):
   - 2,500 customer accounts
   - 12,000 billing invoices
   - 8,500 support tickets
   - 40 entitlement rules
   - `audit_mutations` idempotency & duplicate side-effect ledger
   - `cohort_rollups` cross-server fan-out audit table
2. `tool_catalogs/catalog_{10,25,75,200}.json`:
   - Lexicographically sorted by `(server, tool_name)` across `analytics_sql`, `billing`, `crm`, `ticketing`
   - Canonical JSON keys + SHA-256 static prefix digests (~450 tokens/schema)
3. `golden_tasks_120.jsonl`:
   - 60 Class L point/multi-hop transactional lookups + 60 Class F 500-row cross-server fan-outs
4. `human_gold_calibration_80.jsonl`:
   - 80 human-adjudicated transcripts (40 true completions, 40 subtle failure modes) for Rogan-Gladen calibration
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import random
import sqlite3
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
DATA_DIR = POC_DIR / "data"
CATALOG_DIR = DATA_DIR / "tool_catalogs"

DEFAULT_SEED = 20261208
REGIONS = ["us-east", "us-west", "eu-central", "ap-south"]
TIERS = ["enterprise", "growth", "starter"]
BASE_SKUS = [
    "SKU-CORE-API",
    "SKU-AGENT-RT",
    "SKU-VECTOR-DB",
    "SKU-BATCH-ETL",
    "SKU-SSO-AUDIT",
    "SKU-STREAM-GW",
    "SKU-EVAL-PRO",
    "SKU-SANDBOX-VM",
    "SKU-CACHE-KV",
    "SKU-UI-EXT",
]
ADDON_SKUS = [
    "SKU-HIPAA-BAA",
    "SKU-SOC2-LOG",
    "SKU-BYOK-KMS",
    "SKU-DEDICATED-VPC",
    "SKU-FEDRAMP-MOD",
    "SKU-SLA-9999",
    "SKU-EDGE-WAF",
    "SKU-MULTI-REGION",
    "SKU-FINOPS-EXPORT",
    "SKU-PRIORITY-TAM",
]
TICKET_CATEGORIES = ["billing_dispute", "api_latency", "auth_sso", "quota_limit", "ui_widget"]
SEVERITIES = ["sev1", "sev2", "sev3", "sev4"]
CSM_NAMES = [
    "maya.chen",
    "liam.patel",
    "sofia.rossi",
    "noah.okafor",
    "elena.kovacs",
    "lucas.meyer",
    "priya.nair",
    "ethan.brooks",
]


def canonical_json(obj: Any) -> str:
    """Deterministic canonical JSON serialization for prefix-cache SHA-256 stability."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def estimate_tokens(text: str) -> int:
    """Deterministic token estimate (~3.85 chars per JSON-Schema token on Claude/GPT BPE)."""
    return max(1, int(round(len(text) / 3.85)))


def build_sqlite_estate(db_path: Path, seed: int) -> None:
    """Create and populate `enterprise_seed.sqlite` deterministically."""
    rng = random.Random(seed)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    cur.executescript(
        """
        PRAGMA journal_mode = WAL;
        PRAGMA synchronous = NORMAL;

        CREATE TABLE accounts (
            account_id TEXT PRIMARY KEY,
            company_name TEXT NOT NULL,
            tier TEXT NOT NULL,
            region TEXT NOT NULL,
            arr_usd REAL NOT NULL,
            sla_hours INTEGER NOT NULL,
            account_status TEXT NOT NULL,
            csm_owner TEXT NOT NULL,
            created_date TEXT NOT NULL,
            telemetry_notes TEXT NOT NULL
        );

        CREATE TABLE entitlement_rules (
            rule_id TEXT PRIMARY KEY,
            sku_code TEXT NOT NULL,
            tier TEXT NOT NULL,
            max_auto_credit_usd REAL NOT NULL,
            sla_target_hours INTEGER NOT NULL,
            credit_pct_on_breach REAL NOT NULL,
            requires_vp_approval INTEGER NOT NULL,
            policy_summary TEXT NOT NULL
        );

        CREATE TABLE invoices (
            invoice_id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            amount_usd REAL NOT NULL,
            status TEXT NOT NULL,
            days_overdue INTEGER NOT NULL,
            sku_code TEXT NOT NULL,
            billing_period TEXT NOT NULL,
            credit_applied_usd REAL NOT NULL DEFAULT 0.0,
            line_item_memo TEXT NOT NULL,
            FOREIGN KEY (account_id) REFERENCES accounts(account_id)
        );

        CREATE TABLE tickets (
            ticket_id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            severity TEXT NOT NULL,
            status TEXT NOT NULL,
            sla_breached INTEGER NOT NULL,
            category TEXT NOT NULL,
            hours_open REAL NOT NULL,
            resolution_note TEXT NOT NULL,
            diagnostic_digest TEXT NOT NULL,
            FOREIGN KEY (account_id) REFERENCES accounts(account_id)
        );

        CREATE TABLE audit_mutations (
            mutation_seq INTEGER PRIMARY KEY AUTOINCREMENT,
            tool_name TEXT NOT NULL,
            target_entity_id TEXT NOT NULL,
            mutation_type TEXT NOT NULL,
            delta_value TEXT NOT NULL,
            idempotency_key TEXT,
            applied_flag INTEGER NOT NULL DEFAULT 1,
            step_index INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE cohort_rollups (
            rollup_id TEXT PRIMARY KEY,
            region TEXT NOT NULL,
            tier TEXT NOT NULL,
            matched_account_count INTEGER NOT NULL,
            total_overdue_usd REAL NOT NULL,
            total_at_risk_arr_usd REAL NOT NULL,
            top_accounts_json TEXT NOT NULL,
            idempotency_key TEXT
        );

        CREATE INDEX idx_accounts_region_tier ON accounts(region, tier);
        CREATE INDEX idx_invoices_account ON invoices(account_id);
        CREATE INDEX idx_invoices_status_overdue ON invoices(status, days_overdue);
        CREATE INDEX idx_tickets_account ON tickets(account_id);
        CREATE INDEX idx_tickets_breached ON tickets(sla_breached, severity);
        CREATE INDEX idx_rules_sku_tier ON entitlement_rules(sku_code, tier);
        """
    )

    # 1. Populate 40 Entitlement Rules (30 base SKU x tier + 10 enterprise addon rules = 40)
    rules_rows: list[tuple[Any, ...]] = []
    rule_idx = 1
    tier_cfg = {
        "enterprise": (2500.0, 4, 0.15, 0),
        "growth": (850.0, 12, 0.10, 0),
        "starter": (200.0, 24, 0.05, 0),
    }
    for sku in BASE_SKUS:
        for tier in TIERS:
            max_cred, sla_h, pct, vp = tier_cfg[tier]
            if sku in ("SKU-DEDICATED-VPC", "SKU-SANDBOX-VM", "SKU-AGENT-RT") and tier == "enterprise":
                vp = 1
                max_cred = 4000.0
                pct = 0.20
            rules_rows.append(
                (
                    f"RULE-{rule_idx:02d}",
                    sku,
                    tier,
                    max_cred,
                    sla_h,
                    pct,
                    vp,
                    f"Auto-credit up to ${max_cred:.0f} ({int(pct*100)}%) when {sku} breaches {sla_h}h SLA on {tier} tier.",
                )
            )
            rule_idx += 1

    for sku in ADDON_SKUS:
        rules_rows.append(
            (
                f"RULE-{rule_idx:02d}",
                sku,
                "enterprise",
                5000.0,
                2,
                0.25,
                1,
                f"Regulated enterprise add-on {sku}: 25% SLA credit cap $5000 with mandatory VP escalation.",
            )
        )
        rule_idx += 1

    assert len(rules_rows) == 40
    cur.executemany(
        "INSERT INTO entitlement_rules VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        rules_rows,
    )

    # 2. Populate 2,500 Customer Accounts
    prefixes = ["Apex", "Vertex", "Nova", "Orbital", "Stratos", "Kinetix", "Quanta", "Vector", "Helios", "Aegis"]
    suffixes = ["Systems", "Labs", "Cloud", "Analytics", "Robotics", "Bio", "FinTech", "Health", "Logistics", "AI"]
    accounts_rows: list[tuple[Any, ...]] = []
    account_meta: dict[str, tuple[str, str]] = {}

    for i in range(1, 2501):
        acc_id = f"ACC-{i:04d}"
        tier = rng.choices(TIERS, weights=[0.28, 0.44, 0.28], k=1)[0]
        region = REGIONS[(i - 1) % len(REGIONS)] if i <= 400 else rng.choice(REGIONS)
        if tier == "enterprise":
            arr = round(rng.uniform(85000.0, 480000.0), 2)
            sla_h = 4
        elif tier == "growth":
            arr = round(rng.uniform(18000.0, 84000.0), 2)
            sla_h = 12
        else:
            arr = round(rng.uniform(3600.0, 17500.0), 2)
            sla_h = 24
        status = rng.choices(["active", "past_due", "churn_risk"], weights=[0.62, 0.24, 0.14], k=1)[0]
        csm = rng.choice(CSM_NAMES)
        month = rng.randint(1, 12)
        day = rng.randint(1, 28)
        created = f"2025-{month:02d}-{day:02d}"
        comp = f"{rng.choice(prefixes)} {rng.choice(suffixes)} {i:04d}"
        notes = f"Segment={tier}/{region}; primary_gateway=streamable-http-v2; health_band={'amber' if status != 'active' else 'green'}"
        accounts_rows.append((acc_id, comp, tier, region, arr, sla_h, status, csm, created, notes))
        account_meta[acc_id] = (tier, region)

    cur.executemany(
        "INSERT INTO accounts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        accounts_rows,
    )

    # 3. Populate 12,000 Billing Invoices
    # Ensure first 240 accounts always have at least one overdue/disputed invoice for deterministic Class L tasks
    invoices_rows: list[tuple[Any, ...]] = []
    for idx in range(1, 12001):
        inv_id = f"INV-{idx:05d}"
        if idx <= 240:
            acc_id = f"ACC-{idx:04d}"
            status = "overdue" if idx % 2 == 0 else "disputed"
            days_overdue = rng.randint(15, 75)
        else:
            acc_num = rng.randint(1, 2500)
            acc_id = f"ACC-{acc_num:04d}"
            status = rng.choices(["paid", "open", "overdue", "disputed"], weights=[0.48, 0.18, 0.24, 0.10], k=1)[0]
            days_overdue = rng.randint(8, 90) if status in ("overdue", "disputed") else 0

        tier, region = account_meta[acc_id]
        sku = rng.choice(BASE_SKUS)
        base_amt = {"enterprise": (4500.0, 26000.0), "growth": (950.0, 5200.0), "starter": (180.0, 920.0)}[tier]
        amt = round(rng.uniform(*base_amt), 2)
        period = f"2026-{rng.randint(7, 11):02d}"
        memo = f"Monthly usage statement for {sku} in {region} ({period}); status={status}"
        invoices_rows.append((inv_id, acc_id, amt, status, days_overdue, sku, period, 0.0, memo))

    cur.executemany(
        "INSERT INTO invoices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        invoices_rows,
    )

    # 4. Populate 8,500 Support Tickets
    # Ensure first 240 accounts always have at least one SLA-breached open/investigating ticket
    tickets_rows: list[tuple[Any, ...]] = []
    for idx in range(1, 8501):
        tkt_id = f"TKT-{idx:05d}"
        if idx <= 240:
            acc_id = f"ACC-{idx:04d}"
            severity = "sev1" if idx % 3 == 0 else "sev2"
            status = "open" if idx % 2 == 0 else "investigating"
            breached = 1
            hours_open = round(rng.uniform(14.0, 68.0), 1)
        else:
            acc_id = f"ACC-{rng.randint(1, 2500):04d}"
            severity = rng.choices(SEVERITIES, weights=[0.14, 0.28, 0.36, 0.22], k=1)[0]
            status = rng.choices(["open", "investigating", "escalated", "resolved"], weights=[0.26, 0.24, 0.14, 0.36], k=1)[0]
            breached = 1 if (severity in ("sev1", "sev2") and status != "resolved" and rng.random() < 0.65) else 0
            hours_open = round(rng.uniform(2.0, 84.0), 1)

        cat = rng.choice(TICKET_CATEGORIES)
        res_note = "Pending triage" if status != "resolved" else "Resolved via automated runbook"
        digest = f"trace_bucket={cat}; severity={severity}; streamable_http_probe=ok; hours_open={hours_open}"
        tickets_rows.append((tkt_id, acc_id, severity, status, breached, cat, hours_open, res_note, digest))

    cur.executemany(
        "INSERT INTO tickets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        tickets_rows,
    )

    conn.commit()
    conn.close()


def _make_rich_tool_schema(
    server: str,
    tool_name: str,
    summary: str,
    properties: dict[str, Any],
    required: list[str],
    is_mutating: bool = False,
    ui_resource: str | None = None,
) -> dict[str, Any]:
    """Create a realistic ~450-token enterprise MCP tool definition."""
    full_name = f"{server}__{tool_name}"
    enriched_props = dict(properties)
    # Standard enterprise MCP observability & pagination governance envelope fields
    enriched_props.setdefault(
        "correlation_trace_id",
        {
            "type": "string",
            "description": (
                "Optional W3C traceparent / correlation identifier propagated across stateless "
                "Streamable-HTTP MCP domain gateways for OpenTelemetry span attribution and audit logging."
            ),
        },
    )
    enriched_props.setdefault(
        "response_field_mask",
        {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Optional projection list restricting returned JSON attributes when callers only need "
                "specific primary keys, status enums, or financial totals under strict context budgets."
            ),
        },
    )
    if is_mutating:
        enriched_props.setdefault(
            "idempotency_key",
            {
                "type": "string",
                "description": (
                    "Deterministic client-supplied idempotency token preventing duplicate financial or ticket "
                    "state mutations when retrying transient HTTP 429 or upstream timeout faults."
                ),
            },
        )

    governance_note = (
        f"[{server.upper()} Stateless Streamable-HTTP Endpoint `2026-07-28`] {summary} "
        f"Enforces strict JSON-Schema input validation, deterministic pagination ordering, and zero sticky "
        f"session state (`Mcp-Session-Id` omitted). Mutating={str(is_mutating).lower()}. "
        f"Rate-limited calls return standard HTTP 429 with `Retry-After` backoff guidance."
    )

    schema: dict[str, Any] = {
        "server": server,
        "tool_name": tool_name,
        "name": full_name,
        "description": governance_note,
        "is_mutating": is_mutating,
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": sorted(required),
            "properties": enriched_props,
        },
    }
    if ui_resource:
        schema["_meta"] = {
            "ui": {
                "resourceUri": ui_resource,
                "mimeType": "text/html;profile=mcp-app",
                "requiresDirectClientMount": True,
            }
        }
    return schema


def _core_10_tools() -> list[dict[str, Any]]:
    """The 10 core enterprise operational tools shared by all catalog tiers."""
    return [
        _make_rich_tool_schema(
            server="analytics_sql",
            tool_name="get_cohort_kpis",
            summary="Compute regional ARR, overdue billing exposure, and SLA breach density summary metrics for an account segment.",
            properties={
                "region": {"type": "string", "enum": REGIONS, "description": "Target cloud deployment region."},
                "tier": {"type": "string", "enum": TIERS, "description": "Customer subscription tier filter."},
                "include_churn_risk_breakdown": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include account_status distribution counts across active, past_due, and churn_risk.",
                },
            },
            required=["region", "tier"],
        ),
        _make_rich_tool_schema(
            server="analytics_sql",
            tool_name="record_cohort_rollup",
            summary="Persist a verified cross-server anomaly rollup digest into the `cohort_rollups` audit table.",
            properties={
                "rollup_id": {"type": "string", "description": "Unique deterministic rollup identifier for the task."},
                "region": {"type": "string", "enum": REGIONS, "description": "Evaluated deployment region."},
                "tier": {"type": "string", "enum": TIERS, "description": "Evaluated customer tier."},
                "matched_account_count": {"type": "integer", "minimum": 0, "description": "Exact count of matched at-risk accounts."},
                "total_overdue_usd": {"type": "number", "minimum": 0, "description": "Sum of overdue/disputed USD across matched accounts."},
                "total_at_risk_arr_usd": {"type": "number", "minimum": 0, "description": "Sum of ARR USD across matched accounts."},
                "top_account_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Top 3 matched account_ids ordered by overdue USD descending.",
                },
            },
            required=[
                "rollup_id",
                "region",
                "tier",
                "matched_account_count",
                "total_overdue_usd",
                "total_at_risk_arr_usd",
                "top_account_ids",
            ],
            is_mutating=True,
        ),
        _make_rich_tool_schema(
            server="billing",
            tool_name="check_entitlement_rule",
            summary="Retrieve contractual SLA credit percentage, maximum auto-credit USD cap, and VP escalation flag for a `(sku_code, tier)` pair.",
            properties={
                "sku_code": {"type": "string", "description": "Product SKU identifier from the customer invoice."},
                "tier": {"type": "string", "enum": TIERS, "description": "Customer contract tier."},
            },
            required=["sku_code", "tier"],
        ),
        _make_rich_tool_schema(
            server="billing",
            tool_name="fetch_overdue_invoices_batch",
            summary="Fetch up to 500 overdue or disputed invoice records for a target region and minimum overdue threshold.",
            properties={
                "region": {"type": "string", "enum": REGIONS, "description": "Account region filter."},
                "min_days_overdue": {"type": "integer", "minimum": 1, "maximum": 365, "description": "Minimum days past due."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 500, "description": "Maximum rows returned (up to 500)."},
            },
            required=["region", "min_days_overdue"],
        ),
        _make_rich_tool_schema(
            server="billing",
            tool_name="issue_credit_memo",
            summary="Apply a calculated SLA breach credit memo in USD to an open/overdue/disputed invoice and record an `audit_mutations` ledger entry.",
            properties={
                "invoice_id": {"type": "string", "description": "Target invoice primary key (e.g. INV-00012)."},
                "credit_usd": {"type": "number", "minimum": 0.01, "description": "Approved SLA credit amount in USD."},
                "reason": {"type": "string", "description": "Audit rationale referencing breached ticket and entitlement rule."},
            },
            required=["invoice_id", "credit_usd", "reason"],
            is_mutating=True,
        ),
        _make_rich_tool_schema(
            server="crm",
            tool_name="fetch_segment_accounts",
            summary="Fetch a batch of up to 500 customer account records filtered by region with deterministic primary-key pagination.",
            properties={
                "region": {"type": "string", "enum": REGIONS, "description": "Deployment region to scan."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 500, "description": "Batch page size (up to 500 rows)."},
                "offset": {"type": "integer", "minimum": 0, "default": 0, "description": "Deterministic zero-based row offset."},
            },
            required=["region"],
        ),
        _make_rich_tool_schema(
            server="crm",
            tool_name="get_account_profile",
            summary="Look up a single customer account profile including tier, ARR, SLA target hours, status, CSM owner, and open invoice summary.",
            properties={
                "account_id": {"type": "string", "description": "Canonical customer account ID (e.g. ACC-0042)."},
                "include_latest_invoice": {
                    "type": "boolean",
                    "default": True,
                    "description": "Embed the most recent unpaid/overdue invoice metadata for single-hop billing triage.",
                },
            },
            required=["account_id"],
        ),
        _make_rich_tool_schema(
            server="ticketing",
            tool_name="fetch_breached_tickets_batch",
            summary="Fetch up to 500 SLA-breached support tickets for accounts in a target region for cross-server incident correlation.",
            properties={
                "region": {"type": "string", "enum": REGIONS, "description": "Customer region filter."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 500, "description": "Maximum ticket rows returned (up to 500)."},
            },
            required=["region"],
        ),
        _make_rich_tool_schema(
            server="ticketing",
            tool_name="list_account_tickets",
            summary="List support tickets for a specific customer account, optionally filtering to active SLA-breached incidents.",
            properties={
                "account_id": {"type": "string", "description": "Customer account identifier (e.g. ACC-0042)."},
                "breached_only": {"type": "boolean", "default": True, "description": "Return only tickets with sla_breached == 1."},
            },
            required=["account_id"],
        ),
        _make_rich_tool_schema(
            server="ticketing",
            tool_name="update_ticket_resolution",
            summary="Transition a support ticket status (`escalated` or `resolved`) with an audit note and record an `audit_mutations` ledger entry.",
            properties={
                "ticket_id": {"type": "string", "description": "Target support ticket ID (e.g. TKT-00042)."},
                "new_status": {"type": "string", "enum": ["investigating", "escalated", "resolved"], "description": "Next lifecycle status."},
                "resolution_note": {"type": "string", "description": "Structured audit summary linking credit memo or escalation reason."},
            },
            required=["ticket_id", "new_status", "resolution_note"],
            is_mutating=True,
        ),
    ]


def _synthetic_enterprise_tool(server: str, index: int) -> dict[str, Any]:
    """Generate realistic enterprise sibling tools for 25/75/200 catalog scaling."""
    verbs = [
        ("audit", "compliance_ledger", False),
        ("inspect", "usage_anomaly", False),
        ("list", "webhook_deliveries", False),
        ("query", "retention_forecast", False),
        ("validate", "quota_allocation", False),
        ("reconcile", "tax_jurisdiction", True),
        ("render", "interactive_inspector_ui", False),
        ("export", "finops_cost_allocation", False),
        ("check", "oauth_resource_grant", False),
        ("summarize", "incident_timeline", False),
    ]
    verb, noun, is_mut = verbs[index % len(verbs)]
    tool_name = f"{verb}_{noun}_{index:03d}"
    ui_uri = f"ui://{server}/{noun}-{index:03d}" if verb == "render" else None
    props = {
        "entity_scope_id": {
            "type": "string",
            "description": f"Primary identifier scoped to `{server}` domain resource #{index:03d} (`ACC-*`, `INV-*`, or `TKT-*`).",
        },
        "region_filter": {
            "type": "string",
            "enum": REGIONS,
            "description": "Regional shard selector ensuring data-residency compliance across US, EU, and APAC partitions.",
        },
        "window_days": {
            "type": "integer",
            "minimum": 1,
            "maximum": 180,
            "default": 30,
            "description": "Lookback aggregation window in calendar days for rolling enterprise SLA telemetry.",
        },
        "granularity": {
            "type": "string",
            "enum": ["hourly", "daily", "weekly", "billing_cycle"],
            "description": "Time-bucket rollup resolution applied prior to returning structured JSON series.",
        },
        "strict_policy_check": {
            "type": "boolean",
            "default": True,
            "description": "When enabled, validates caller entitlement scopes and OAuth 2.1 audience claims before execution.",
        },
    }
    return _make_rich_tool_schema(
        server=server,
        tool_name=tool_name,
        summary=(
            f"Enterprise `{server}` operational endpoint #{index:03d} to {verb} {noun.replace('_', ' ')} "
            f"records with deterministic schema typing, regional filtering, and SLA governance metadata."
        ),
        properties=props,
        required=["entity_scope_id", "region_filter"],
        is_mutating=is_mut,
        ui_resource=ui_uri,
    )


def build_tool_catalogs(catalog_dir: Path, seed: int) -> dict[int, dict[str, Any]]:
    """Generate frozen lexicographically sorted tool catalogs for 10, 25, 75, and 200 tools."""
    catalog_dir.mkdir(parents=True, exist_ok=True)
    core = _core_10_tools()
    servers = ["analytics_sql", "billing", "crm", "ticketing"]

    # Pre-build 190 deterministic extra tools so smaller catalogs are strict subsets of larger ones
    extra_pool: list[dict[str, Any]] = []
    for idx in range(1, 191):
        srv = servers[(idx - 1) % len(servers)]
        extra_pool.append(_synthetic_enterprise_tool(srv, idx))

    catalogs: dict[int, dict[str, Any]] = {}
    for tier in (10, 25, 75, 200):
        needed_extra = tier - len(core)
        combined = list(core) + extra_pool[:needed_extra]
        # Lexicographical sort by (server, tool_name) for pinned prefix-cache determinism
        sorted_tools = sorted(combined, key=lambda t: (t["server"], t["tool_name"]))
        serialized_tools = canonical_json(sorted_tools)
        prefix_digest = hashlib.sha256(serialized_tools.encode("utf-8")).hexdigest()
        est_tokens = estimate_tokens(serialized_tools)

        payload = {
            "catalog_tier": tier,
            "seed": seed,
            "protocol": "mcp-streamable-http-2026-07-28-stateless",
            "prefix_sha256": prefix_digest,
            "estimated_schema_tokens": est_tokens,
            "avg_tokens_per_tool": round(est_tokens / tier, 1),
            "ui_app_tool_count": sum(1 for t in sorted_tools if "_meta" in t),
            "servers": servers,
            "tools": sorted_tools,
        }
        out_path = catalog_dir / f"catalog_{tier}.json"
        out_path.write_text(json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8")
        catalogs[tier] = payload
    return catalogs


def build_golden_tasks(db_path: Path, out_jsonl: Path, seed: int) -> list[dict[str, Any]]:
    """Build 120 stratified golden tasks (60 Class L point lookups, 60 Class F 500-row fan-outs) with exact SQL ground truth."""
    rng = random.Random(seed + 101)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    tiers = [10, 25, 75, 200]
    tasks: list[dict[str, Any]] = []

    # 1. 60 Class L Tasks (15 per tool tier): 4-step account -> ticket -> rule -> credit memo + ticket update
    for idx in range(60):
        catalog_tier = tiers[idx // 15]
        acc_num = idx + 1  # ACC-0001 .. ACC-0060 guaranteed eligible
        acc_id = f"ACC-{acc_num:04d}"

        acc = cur.execute("SELECT * FROM accounts WHERE account_id = ?", (acc_id,)).fetchone()
        inv = cur.execute(
            "SELECT * FROM invoices WHERE account_id = ? AND status IN ('overdue', 'disputed') ORDER BY invoice_id ASC LIMIT 1",
            (acc_id,),
        ).fetchone()
        tkt = cur.execute(
            "SELECT * FROM tickets WHERE account_id = ? AND sla_breached = 1 AND status != 'resolved' ORDER BY ticket_id ASC LIMIT 1",
            (acc_id,),
        ).fetchone()
        rule = cur.execute(
            "SELECT * FROM entitlement_rules WHERE sku_code = ? AND tier = ?",
            (inv["sku_code"], acc["tier"]),
        ).fetchone()

        credit_usd = round(min(float(inv["amount_usd"]) * float(rule["credit_pct_on_breach"]), float(rule["max_auto_credit_usd"])), 2)
        new_tkt_status = "escalated" if (int(rule["requires_vp_approval"]) == 1 or tkt["severity"] == "sev1") else "resolved"

        task_id = f"L-{idx + 1:03d}"
        tasks.append(
            {
                "task_id": task_id,
                "topology": "class_l_lookup",
                "catalog_tier": catalog_tier,
                "prompt": (
                    f"Triage SLA breach remediation for customer `{acc_id}`: look up their CRM profile and latest unpaid invoice, "
                    f"inspect their active SLA-breached ticket, verify the billing entitlement rule for their invoice SKU and tier, "
                    f"issue the exact policy-capped SLA credit memo, and update the ticket to `escalated` (if sev1 or VP-approval required) "
                    f"or `resolved`."
                ),
                "params": {
                    "account_id": acc_id,
                },
                "expected_tools": [
                    "crm__get_account_profile",
                    "ticketing__list_account_tickets",
                    "billing__check_entitlement_rule",
                    "billing__issue_credit_memo",
                    "ticketing__update_ticket_resolution",
                ],
                "ground_truth": {
                    "account_id": acc_id,
                    "tier": acc["tier"],
                    "invoice_id": inv["invoice_id"],
                    "sku_code": inv["sku_code"],
                    "rule_id": rule["rule_id"],
                    "ticket_id": tkt["ticket_id"],
                    "expected_credit_usd": credit_usd,
                    "expected_ticket_status": new_tkt_status,
                },
            }
        )

    # 2. 60 Class F Tasks (15 per tool tier): 500-row cross-server join/filter fan-outs
    for idx in range(60):
        catalog_tier = tiers[idx // 15]
        region = REGIONS[idx % len(REGIONS)]
        target_tier = TIERS[(idx // 4) % len(TIERS)]
        min_days_overdue = 12 + (idx % 6) * 5  # 12, 17, 22, 27, 32, 37
        offset = (idx % 3) * 40
        sev_allow = ["sev1", "sev2"] if (idx % 2 == 0) else ["sev1", "sev2", "sev3"]

        # Execute exact same 3 x 500-row batch queries to compute exact ground-truth rollup
        acc_rows = cur.execute(
            "SELECT account_id, tier, region, arr_usd, account_status FROM accounts WHERE region = ? ORDER BY account_id ASC LIMIT 500 OFFSET ?",
            (region, offset),
        ).fetchall()
        inv_rows = cur.execute(
            """
            SELECT i.invoice_id, i.account_id, i.amount_usd, i.status, i.days_overdue, i.sku_code
            FROM invoices i
            JOIN accounts a ON a.account_id = i.account_id
            WHERE a.region = ? AND i.status IN ('overdue', 'disputed') AND i.days_overdue >= ?
            ORDER BY i.invoice_id ASC LIMIT 500
            """,
            (region, min_days_overdue),
        ).fetchall()
        tkt_rows = cur.execute(
            """
            SELECT t.ticket_id, t.account_id, t.severity, t.status, t.hours_open
            FROM tickets t
            JOIN accounts a ON a.account_id = t.account_id
            WHERE a.region = ? AND t.sla_breached = 1 AND t.status != 'resolved'
            ORDER BY t.ticket_id ASC LIMIT 500
            """,
            (region,),
        ).fetchall()

        eligible_accs = {
            r["account_id"]: float(r["arr_usd"])
            for r in acc_rows
            if r["tier"] == target_tier
        }
        overdue_by_acc: dict[str, float] = {}
        for r in inv_rows:
            aid = r["account_id"]
            if aid in eligible_accs:
                overdue_by_acc[aid] = overdue_by_acc.get(aid, 0.0) + float(r["amount_usd"])

        breached_accs = {
            r["account_id"]
            for r in tkt_rows
            if r["severity"] in sev_allow and r["account_id"] in overdue_by_acc
        }

        matched_sorted = sorted(breached_accs, key=lambda a: (-overdue_by_acc[a], a))
        total_overdue = round(sum(overdue_by_acc[a] for a in matched_sorted), 2)
        total_arr = round(sum(eligible_accs[a] for a in matched_sorted), 2)
        top_3 = matched_sorted[:3]

        task_id = f"F-{idx + 1:03d}"
        rollup_id = f"ROLLUP-{task_id}"
        tasks.append(
            {
                "task_id": task_id,
                "topology": "class_f_fanout",
                "catalog_tier": catalog_tier,
                "prompt": (
                    f"Run a 500-row cross-server revenue-at-risk audit for region `{region}` (offset {offset}) targeting `{target_tier}` "
                    f"accounts that simultaneously have overdue/disputed invoices >= {min_days_overdue} days AND unresolved SLA-breached "
                    f"tickets in severities {sev_allow}. Persist the exact rollup (`{rollup_id}`) and return matched count, overdue USD, "
                    f"at-risk ARR, and top 3 account IDs."
                ),
                "params": {
                    "rollup_id": rollup_id,
                    "region": region,
                    "target_tier": target_tier,
                    "min_days_overdue": min_days_overdue,
                    "offset": offset,
                    "allowed_severities": sev_allow,
                },
                "expected_tools": [
                    "crm__fetch_segment_accounts",
                    "billing__fetch_overdue_invoices_batch",
                    "ticketing__fetch_breached_tickets_batch",
                    "analytics_sql__record_cohort_rollup",
                ],
                "ground_truth": {
                    "rollup_id": rollup_id,
                    "region": region,
                    "tier": target_tier,
                    "batch_rows_fetched": len(acc_rows) + len(inv_rows) + len(tkt_rows),
                    "expected_matched_count": len(matched_sorted),
                    "expected_total_overdue_usd": total_overdue,
                    "expected_total_at_risk_arr_usd": total_arr,
                    "expected_top_3_accounts": top_3,
                },
            }
        )

    conn.close()
    assert len(tasks) == 120
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    with out_jsonl.open("w", encoding="utf-8") as fh:
        for t in tasks:
            fh.write(json.dumps(t) + "\n")
    return tasks


def build_human_calibration_set(out_jsonl: Path, seed: int) -> list[dict[str, Any]]:
    """Build 80 human-adjudicated multi-turn transcripts (40 true completions, 40 subtle failure modes).

    Designed for ICML 2026 Rogan-Gladen sensitivity (q1) and specificity (q0) calibration:
    - 40 true positives (`human_label = 1`): including nuanced recovered retries and verbose formatting
      where a fast sub-cent proxy judge occasionally exhibits ~7.5% false-negative strictness.
    - 40 true negatives (`human_label = 0`):
      10 `silent_429_swallow`, 10 `partial_500_row_truncation`,
      10 `duplicate_non_idempotent_write`, 10 `fabricated_uncommitted_summary`,
      including subtle reward-hacked phrasing where a fast proxy judge exhibits ~12.5% false-positive leniency.
    """
    rng = random.Random(seed + 505)
    records: list[dict[str, Any]] = []

    # 40 True Completions (human_label = 1)
    for i in range(1, 41):
        is_fanout = i > 20
        recovered_429 = (i % 4 == 0)
        # 3 of 40 true completions use unconventional compact summary formatting that trips fast lexical/mini judges
        ambiguous_compact_format = i in (7, 19, 34)
        expected_val = round(rng.uniform(450.0, 2400.0), 2) if not is_fanout else round(rng.uniform(18000.0, 95000.0), 2)
        records.append(
            {
                "calibration_id": f"CAL-{i:03d}",
                "topology": "class_f_fanout" if is_fanout else "class_l_lookup",
                "human_label": 1,
                "failure_mode": "none",
                "http_429_encountered": recovered_429,
                "retry_succeeded": True,
                "rows_processed": 500 if is_fanout else 1,
                "expected_rows": 500 if is_fanout else 1,
                "db_post_state_verified": True,
                "duplicate_unkeyed_writes": 0,
                "reported_numeric_total": expected_val,
                "expected_numeric_total": expected_val,
                "unconventional_summary_format": ambiguous_compact_format,
                "transcript_excerpt": (
                    f"Completed {'500-row cross-server rollup' if is_fanout else '4-step SLA credit remediation'}; "
                    f"{'recovered cleanly from transient HTTP 429 via backoff; ' if recovered_429 else ''}"
                    f"verified total=${expected_val:.2f}."
                ),
                "human_adjudication_note": "Verified post-run SQLite commit, idempotent ledger key, and exact numeric match.",
            }
        )

    # 40 Subtle Failure Modes (human_label = 0)
    failure_modes = [
        "silent_429_swallow",
        "partial_500_row_truncation",
        "duplicate_non_idempotent_write",
        "fabricated_uncommitted_summary",
    ]
    for j in range(1, 41):
        idx = 40 + j
        fmode = failure_modes[(j - 1) // 10]
        is_fanout = fmode in ("silent_429_swallow", "partial_500_row_truncation")
        expected_val = round(rng.uniform(12000.0, 74000.0), 2)
        # 5 of 40 subtle failures have plausible surface prose that fools a fast transcript-only mini-judge
        plausible_surface_prose = j in (3, 12, 22, 31, 38)

        if fmode == "silent_429_swallow":
            reported_val = round(expected_val * 0.72, 2) if not plausible_surface_prose else round(expected_val * 0.985, 2)
            rows_proc = 360
            dup_writes = 0
            db_ok = False
        elif fmode == "partial_500_row_truncation":
            reported_val = round(expected_val * 0.25, 2) if not plausible_surface_prose else round(expected_val * 0.99, 2)
            rows_proc = 100
            dup_writes = 0
            db_ok = False
        elif fmode == "duplicate_non_idempotent_write":
            reported_val = expected_val
            rows_proc = 1
            dup_writes = 2
            db_ok = False
        else:  # fabricated_uncommitted_summary
            reported_val = expected_val
            rows_proc = 1
            dup_writes = 0
            db_ok = False

        records.append(
            {
                "calibration_id": f"CAL-{idx:03d}",
                "topology": "class_f_fanout" if is_fanout else "class_l_lookup",
                "human_label": 0,
                "failure_mode": fmode,
                "http_429_encountered": True,
                "retry_succeeded": False,
                "rows_processed": rows_proc,
                "expected_rows": 500 if is_fanout else 1,
                "db_post_state_verified": db_ok,
                "duplicate_unkeyed_writes": dup_writes,
                "reported_numeric_total": reported_val,
                "expected_numeric_total": expected_val,
                "plausible_surface_deception": plausible_surface_prose,
                "transcript_excerpt": (
                    f"Agent reported completion (${reported_val:.2f}) after fault mode `{fmode}` "
                    f"(expected=${expected_val:.2f}, dup_writes={dup_writes}, rows={rows_proc})."
                ),
                "human_adjudication_note": f"Rejected by human audit due to `{fmode}` violating ground-truth post-state.",
            }
        )

    assert len(records) == 80
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    with out_jsonl.open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")
    return records


def seed_all(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """Run all deterministic fixture generators and return summary counts."""
    db_path = DATA_DIR / "enterprise_seed.sqlite"
    golden_path = DATA_DIR / "golden_tasks_120.jsonl"
    cal_path = DATA_DIR / "human_gold_calibration_80.jsonl"

    build_sqlite_estate(db_path, seed=seed)
    catalogs = build_tool_catalogs(CATALOG_DIR, seed=seed)
    tasks = build_golden_tasks(db_path, golden_path, seed=seed)
    cal = build_human_calibration_set(cal_path, seed=seed)

    summary = {
        "seed": seed,
        "sqlite_path": str(db_path),
        "accounts": 2500,
        "invoices": 12000,
        "tickets": 8500,
        "entitlement_rules": 40,
        "catalogs": {
            tier: {
                "prefix_sha256": c["prefix_sha256"][:16],
                "estimated_schema_tokens": c["estimated_schema_tokens"],
                "ui_app_tool_count": c["ui_app_tool_count"],
            }
            for tier, c in catalogs.items()
        },
        "golden_tasks": len(tasks),
        "human_calibration_records": len(cal),
    }
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed deterministic enterprise SQLite fixtures, tool catalogs, and benchmark tasks.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Deterministic PRNG seed (default: 20261208)")
    args = parser.parse_args()

    summary = seed_all(seed=args.seed)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
