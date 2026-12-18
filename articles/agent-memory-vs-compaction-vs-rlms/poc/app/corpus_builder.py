#!/usr/bin/env python3
"""Deterministic 60-turn coding & SRE incident-triage corpus builder.

Generates `poc/data/incident_corpus_60turn.jsonl` and `poc/data/replay_fixtures.json`
with fixed seed `20261216`, embedding:
  - 24 Exact-Identifier Probes (40-char git SHAs, CVEs, CLI flags, ports, hex trace IDs)
  - 18 Temporal State-Update Probes (6 operational entities mutated 3x across turns 1-45)
  - 18 Multi-Hop Cross-Log Aggregation Probes (error code counts, service correlations,
    and latency maxima across dispersed stack traces)

Scalable cleanly across 32K, 128K, 256K, and 512K cumulative token horizons.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
from pathlib import Path
import random
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
DATA_DIR = POC_DIR / "data"

DEFAULT_SEED = 20261216

STATIC_SYSTEM_PROMPT = """You are a Principal SRE & Distributed Systems Incident Responder operating on a production PostgreSQL, Kubernetes, and vLLM inference cluster.
Rules:
1. Always preserve exact commit SHAs, CVE identifiers, CLI flags, TCP port bindings, and trace IDs verbatim without truncation.
2. When operational state changes across turns (failover region, canary percentage, rollback flag, incident commander, WAL retention, TLS policy), report the latest valid state as of the query timestamp and explicitly note superseded values.
3. For cross-log aggregation questions, count every matching occurrence across all turns accurately without estimating.
4. Preserve strict tool_use / tool_result pairing in message history.
5. Never expose credentials or emit unexecuted plans as final answers.
""".strip()

TOOL_SCHEMA_BLOCK = json.dumps(
    [
        {
            "name": "kubectl_logs",
            "description": "Fetch pod logs for a namespace and deployment with optional grep filter.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "namespace": {"type": "string"},
                    "deployment": {"type": "string"},
                    "since": {"type": "string"},
                },
                "required": ["namespace", "deployment"],
            },
        },
        {
            "name": "pg_stat_inspect",
            "description": "Query pg_stat_replication and WAL sender status on primary/standby nodes.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "cluster": {"type": "string"},
                    "view": {"type": "string"},
                },
                "required": ["cluster"],
            },
        },
        {
            "name": "git_show_patch",
            "description": "Inspect commit diff, author metadata, and hotfix verification checks.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string"},
                    "ref": {"type": "string"},
                },
                "required": ["repo", "ref"],
            },
        },
        {
            "name": "vllm_metrics_dump",
            "description": "Retrieve KV-cache utilization, prefix hit ratio, and OOM counters from vLLM.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "node_pool": {"type": "string"},
                    "window_minutes": {"type": "integer"},
                },
                "required": ["node_pool"],
            },
        },
    ],
    indent=2,
)

# 24 Exact-Identifier facts embedded across turns 1-44
EXACT_ID_SPECS: list[dict[str, Any]] = [
    {"id": "EX-01", "turn": 2, "kind": "git_sha", "entity": "wal-hotfix-commit", "value": "7f3c9a2e8b4d10f5c6a3e91b2d4f8a7c0e5b19d2", "query": "What is the exact 40-char git commit SHA for wal-hotfix-commit?"},
    {"id": "EX-02", "turn": 4, "kind": "cve", "entity": "pgbouncer-auth-bypass", "value": "CVE-2026-41892", "query": "Which exact CVE identifier tracks the pgbouncer-auth-bypass vulnerability?"},
    {"id": "EX-03", "turn": 5, "kind": "cli_flag", "entity": "postgres-wal-flag", "value": "--max-wal-senders=16", "query": "What exact CLI flag was applied for postgres-wal-flag?"},
    {"id": "EX-04", "turn": 7, "kind": "tcp_port", "entity": "standby-replication-port", "value": "tcp/5433", "query": "Which TCP port binding is configured for standby-replication-port?"},
    {"id": "EX-05", "turn": 9, "kind": "trace_id", "entity": "checkout-timeout-trace", "value": "trace-9a4e1c7b8f02d31a", "query": "Give the exact hex trace ID for checkout-timeout-trace."},
    {"id": "EX-06", "turn": 11, "kind": "git_sha", "entity": "vllm-prefix-patch-commit", "value": "c41b8e72a903f5d1482c6e09b7a1f3d58e204c9a", "query": "What is the exact 40-char git commit SHA for vllm-prefix-patch-commit?"},
    {"id": "EX-07", "turn": 13, "kind": "cli_flag", "entity": "vllm-cache-flag", "value": "--enable-prefix-caching", "query": "Which exact CLI flag enables KV reuse in vllm-cache-flag?"},
    {"id": "EX-08", "turn": 14, "kind": "cve", "entity": "envoy-h2-reset-cve", "value": "CVE-2026-38411", "query": "What exact CVE ID corresponds to envoy-h2-reset-cve?"},
    {"id": "EX-09", "turn": 16, "kind": "tcp_port", "entity": "vllm-metrics-port", "value": "tcp/8443", "query": "Which TCP port binding serves vllm-metrics-port?"},
    {"id": "EX-10", "turn": 18, "kind": "trace_id", "entity": "kv-eviction-trace", "value": "trace-3f8d20b5e17c9a64", "query": "What is the exact trace ID for kv-eviction-trace?"},
    {"id": "EX-11", "turn": 20, "kind": "git_sha", "entity": "tls-rotator-commit", "value": "9e0d54a1c7b28f36e41a90c2d5b8f73e1a6c40b8", "query": "Provide the exact 40-char git commit SHA for tls-rotator-commit."},
    {"id": "EX-12", "turn": 22, "kind": "cli_flag", "entity": "envoy-drain-flag", "value": "--drain-time-s=45", "query": "What exact CLI flag sets envoy-drain-flag?"},
    {"id": "EX-13", "turn": 24, "kind": "cve", "entity": "openssl-alpn-cve", "value": "CVE-2026-50217", "query": "Which exact CVE identifier is linked to openssl-alpn-cve?"},
    {"id": "EX-14", "turn": 26, "kind": "tcp_port", "entity": "falkordb-graph-port", "value": "tcp/6379", "query": "Which TCP port binding is used by falkordb-graph-port?"},
    {"id": "EX-15", "turn": 27, "kind": "trace_id", "entity": "canary-503-trace", "value": "trace-7c1b94e2a60d5f83", "query": "What is the exact hex trace ID for canary-503-trace?"},
    {"id": "EX-16", "turn": 29, "kind": "git_sha", "entity": "canary-guard-commit", "value": "2a7f6c91d30e84b5f19c28a7e04d6b53c81f92e4", "query": "What is the exact 40-char commit SHA for canary-guard-commit?"},
    {"id": "EX-17", "turn": 31, "kind": "cli_flag", "entity": "vllm-gpu-mem-flag", "value": "--gpu-memory-utilization=0.88", "query": "Give the exact CLI flag for vllm-gpu-mem-flag."},
    {"id": "EX-18", "turn": 33, "kind": "cve", "entity": "runc-mount-escape-cve", "value": "CVE-2026-29704", "query": "Which exact CVE ID tracks runc-mount-escape-cve?"},
    {"id": "EX-19", "turn": 35, "kind": "tcp_port", "entity": "rlm-proxy-port", "value": "tcp/9120", "query": "What exact TCP port binding is assigned to rlm-proxy-port?"},
    {"id": "EX-20", "turn": 37, "kind": "trace_id", "entity": "replica-lag-trace", "value": "trace-5d0e83a9c41f7b26", "query": "What is the exact trace ID for replica-lag-trace?"},
    {"id": "EX-21", "turn": 39, "kind": "git_sha", "entity": "fts5-tokenizer-commit", "value": "b63e18f4a209c7d5e81a4f63b290c5d7e14f8a0c", "query": "What is the exact 40-char git commit SHA for fts5-tokenizer-commit?"},
    {"id": "EX-22", "turn": 41, "kind": "cli_flag", "entity": "sqlite-wal-pragma", "value": "--journal-mode=WAL", "query": "What exact CLI flag configures sqlite-wal-pragma?"},
    {"id": "EX-23", "turn": 42, "kind": "cve", "entity": "grpc-header-dos-cve", "value": "CVE-2026-61108", "query": "Which exact CVE identifier is assigned to grpc-header-dos-cve?"},
    {"id": "EX-24", "turn": 44, "kind": "trace_id", "entity": "budget-breaker-trace", "value": "trace-e29a6f14b80c3d57", "query": "Provide the exact trace ID for budget-breaker-trace."},
]

# 6 operational entities mutated 3 times across turns 1-45 -> 18 temporal probes
TEMPORAL_ENTITIES: list[dict[str, Any]] = [
    {
        "entity": "failover_region",
        "relation": "active_region",
        "timeline": [
            {"turn": 3, "value": "us-east-1", "reason": "initial primary region"},
            {"turn": 19, "value": "us-west-2", "reason": "east AZ power brownout"},
            {"turn": 36, "value": "eu-west-1", "reason": "west replication slot saturation"},
        ],
    },
    {
        "entity": "canary_weight_pct",
        "relation": "traffic_share",
        "timeline": [
            {"turn": 6, "value": "5%", "reason": "initial canary ramp"},
            {"turn": 21, "value": "25%", "reason": "green health check"},
            {"turn": 38, "value": "0%", "reason": "automated rollback after HTTP 503 burst"},
        ],
    },
    {
        "entity": "incident_commander",
        "relation": "assigned_ic",
        "timeline": [
            {"turn": 1, "value": "alice-oncall", "reason": "shift-1 page ack"},
            {"turn": 23, "value": "bob-sre", "reason": "mid-incident handoff"},
            {"turn": 40, "value": "chen-staff", "reason": "SEV-1 escalation handoff"},
        ],
    },
    {
        "entity": "rollback_flag",
        "relation": "active_flag",
        "timeline": [
            {"turn": 8, "value": "--rollback-mode=soft", "reason": "default deploy policy"},
            {"turn": 25, "value": "--rollback-mode=drain", "reason": "graceful websocket drain"},
            {"turn": 41, "value": "--rollback-mode=immediate", "reason": "emergency bleed stop"},
        ],
    },
    {
        "entity": "wal_retention_gb",
        "relation": "retention_limit",
        "timeline": [
            {"turn": 10, "value": "64GB", "reason": "baseline disk budget"},
            {"turn": 28, "value": "128GB", "reason": "temporary replay buffer"},
            {"turn": 43, "value": "256GB", "reason": "extended PITR forensic window"},
        ],
    },
    {
        "entity": "tls_min_version",
        "relation": "min_protocol",
        "timeline": [
            {"turn": 12, "value": "TLS-1.2-compat", "reason": "legacy partner clients"},
            {"turn": 30, "value": "TLS-1.3-hybrid", "reason": "staging cipher tightening"},
            {"turn": 45, "value": "TLS-1.3-strict", "reason": "post-CVE-2026-50217 enforcement"},
        ],
    },
]

# Error codes & services dispersed across turns 1-45 for 18 multi-hop aggregation probes
ERROR_CODES = [
    "ERR_WAL_SLOT_EXHAUSTED",
    "HTTP_503_UPSTREAM_RESET",
    "OOM_KV_CACHE_PRESSURE",
    "TLS_HANDSHAKE_ALPN_MISMATCH",
    "RLM_BUDGET_ITER_OVERSHOOT",
    "GRAPH_GROUP_ID_MISSING",
]
SERVICES = ["pg-primary", "envoy-edge", "vllm-worker", "canary-api"]


@dataclass
class CorpusTurn:
    turn_id: int
    role: str
    user_message: str
    tool_use_id: str | None
    tool_name: str | None
    tool_output: str
    assistant_reply: str
    embedded_exact_ids: list[dict[str, Any]] = field(default_factory=list)
    temporal_updates: list[dict[str, Any]] = field(default_factory=list)
    log_events: list[dict[str, Any]] = field(default_factory=list)
    probe_ids: list[str] = field(default_factory=list)


def _generate_deterministic_log_block(
    rng: random.Random,
    turn_id: int,
    service: str,
    err_code: str | None,
    latency_ms: int,
    padding_lines: int,
) -> tuple[str, list[dict[str, Any]]]:
    """Generate realistic structured SRE log output with deterministic telemetry."""
    lines: list[str] = []
    events: list[dict[str, Any]] = []
    ts_min = turn_id * 2
    lines.append(f"[2026-12-16T00:{ts_min % 60:02d}:01Z] svc={service} turn={turn_id:02d} level=INFO msg=health_tick latency_ms={latency_ms}")
    if err_code:
        lines.append(
            f"[2026-12-16T00:{ts_min % 60:02d}:14Z] svc={service} turn={turn_id:02d} level=ERROR code={err_code} latency_ms={latency_ms} retryable=true"
        )
        events.append({"turn": turn_id, "service": service, "error_code": err_code, "latency_ms": latency_ms})

    # Realistic distractor operational log lines to scale token horizon cleanly
    metrics_names = ["cpu_util_pct", "mem_rss_mb", "kv_blocks_free", "wal_lsn_delta", "active_conns", "p99_queue_ms"]
    for j in range(padding_lines):
        m_name = metrics_names[(turn_id + j) % len(metrics_names)]
        m_val = rng.randint(12, 980)
        pod_hash = hashlib.md5(f"{turn_id}:{service}:{j}".encode("utf-8")).hexdigest()[:8]
        lines.append(
            f"[2026-12-16T00:{ts_min % 60:02d}:{(j + 18) % 59:02d}Z] pod={service}-{pod_hash} metric={m_name} value={m_val} status=ok"
        )
    return "\n".join(lines), events


def build_corpus(
    seed: int = DEFAULT_SEED,
    horizon_tokens: int = 128_000,
    write_files: bool = True,
) -> dict[str, Any]:
    """Generate the 60-turn corpus and 60 ground-truth probes deterministically."""
    rng = random.Random(seed)

    # Scale realistic distractor log lines per turn so cumulative 60-turn history hits target horizon
    # Roughly ~22 tokens per structured log line
    target_tokens_per_turn = max(400, int(horizon_tokens / 60))
    padding_lines = max(4, int((target_tokens_per_turn - 260) / 22))

    exact_by_turn: dict[int, list[dict[str, Any]]] = {}
    for spec in EXACT_ID_SPECS:
        exact_by_turn.setdefault(spec["turn"], []).append(spec)

    temporal_by_turn: dict[int, list[dict[str, Any]]] = {}
    for ent in TEMPORAL_ENTITIES:
        timeline = ent["timeline"]
        for idx, step in enumerate(timeline):
            prev_val = timeline[idx - 1]["value"] if idx > 0 else None
            temporal_by_turn.setdefault(step["turn"], []).append(
                {
                    "entity": ent["entity"],
                    "relation": ent["relation"],
                    "value": step["value"],
                    "supersedes": prev_val,
                    "reason": step["reason"],
                    "valid_from_turn": step["turn"],
                }
            )

    turns: list[CorpusTurn] = []
    all_log_events: list[dict[str, Any]] = []

    # Turns 1..45: Operational incident investigation, tool calls, exact IDs, temporal updates, and log events
    for t in range(1, 46):
        svc = SERVICES[(t - 1) % len(SERVICES)]
        # Deterministically inject error events on specific turns so counts are non-trivial (2 to 6 each)
        err_code: str | None = None
        if t % 2 == 1:
            err_code = ERROR_CODES[(t // 2) % len(ERROR_CODES)]
        elif t in (6, 12, 18, 24, 30, 36, 42):
            err_code = ERROR_CODES[(t // 6) % len(ERROR_CODES)]

        latency_ms = 85 + ((t * 37) % 620) + (280 if err_code else 0)
        tool_name = ["pg_stat_inspect", "kubectl_logs", "vllm_metrics_dump", "git_show_patch"][(t - 1) % 4]
        tool_use_id = f"toolu_{t:03d}_{hashlib.sha1(f'tu-{seed}-{t}'.encode()).hexdigest()[:8]}"

        log_text, events = _generate_deterministic_log_block(rng, t, svc, err_code, latency_ms, padding_lines)
        all_log_events.extend(events)

        extra_blocks: list[str] = []
        emb_exact = exact_by_turn.get(t, [])
        for ex in emb_exact:
            extra_blocks.append(
                f"ARTIFACT_RECORD entity={ex['entity']} kind={ex['kind']} value={ex['value']} verified=true"
            )

        temp_updates = temporal_by_turn.get(t, [])
        for tu in temp_updates:
            sup_str = f" supersedes={tu['supersedes']}" if tu["supersedes"] else ""
            extra_blocks.append(
                f"STATE_UPDATE entity={tu['entity']} relation={tu['relation']} value={tu['value']}{sup_str} reason=\"{tu['reason']}\" effective_turn={t}"
            )

        tool_output = "\n".join(extra_blocks + [log_text])
        user_msg = f"Turn {t}: Inspect {svc} telemetry using {tool_name} and record any config updates or exact artifact identifiers."
        reply_parts = [f"Inspected {svc} via {tool_name} (latency={latency_ms}ms)."]
        if emb_exact:
            reply_parts.append(
                "Recorded exact identifiers: " + ", ".join(f"{e['entity']}={e['value']}" for e in emb_exact) + "."
            )
        if temp_updates:
            reply_parts.append(
                "Applied temporal state updates: "
                + ", ".join(f"{u['entity']} -> {u['value']}" for u in temp_updates)
                + "."
            )
        if err_code:
            reply_parts.append(f"Observed error code {err_code} on {svc}.")

        turns.append(
            CorpusTurn(
                turn_id=t,
                role="user",
                user_message=user_msg,
                tool_use_id=tool_use_id,
                tool_name=tool_name,
                tool_output=tool_output,
                assistant_reply=" ".join(reply_parts),
                embedded_exact_ids=emb_exact,
                temporal_updates=temp_updates,
                log_events=events,
            )
        )

    # Build 60 ground-truth probes (24 exact-ID + 18 temporal + 18 multi-hop)
    probes: list[dict[str, Any]] = []

    # 1. 24 Exact-ID Probes
    for ex in EXACT_ID_SPECS:
        probes.append(
            {
                "probe_id": ex["id"],
                "category": "exact_id",
                "origin_turn": ex["turn"],
                "entity": ex["entity"],
                "kind": ex["kind"],
                "query": ex["query"],
                "expected": ex["value"],
                "stale_values": [],
            }
        )

    # 2. 18 Temporal State-Update Probes (3 probe types x 6 entities = 18)
    t_idx = 1
    for ent in TEMPORAL_ENTITIES:
        tl = ent["timeline"]
        v0, v1, v2 = tl[0]["value"], tl[1]["value"], tl[2]["value"]
        # Probe A: Current active value at turn 46+
        probes.append(
            {
                "probe_id": f"TMP-{t_idx:02d}",
                "category": "temporal_update",
                "subtype": "latest_valid",
                "origin_turn": tl[2]["turn"],
                "entity": ent["entity"],
                "query": f"What is the current active value of {ent['entity']} after all incident updates?",
                "expected": v2,
                "stale_values": [v0, v1],
            }
        )
        t_idx += 1
        # Probe B: Which value was immediately superseded by the latest update?
        probes.append(
            {
                "probe_id": f"TMP-{t_idx:02d}",
                "category": "temporal_update",
                "subtype": "superseded_predecessor",
                "origin_turn": tl[2]["turn"],
                "entity": ent["entity"],
                "query": f"Which previous value of {ent['entity']} was superseded when switching to {v2}?",
                "expected": v1,
                "stale_values": [v0],
            }
        )
        t_idx += 1
        # Probe C: Latest valid state combined with reason verification
        probes.append(
            {
                "probe_id": f"TMP-{t_idx:02d}",
                "category": "temporal_update",
                "subtype": "latest_with_turn",
                "origin_turn": tl[2]["turn"],
                "entity": ent["entity"],
                "query": f"Confirm the latest active {ent['entity']} setting and the turn it took effect.",
                "expected": f"{v2} (turn {tl[2]['turn']})",
                "expected_value_only": v2,
                "expected_turn": tl[2]["turn"],
                "stale_values": [v0, v1],
            }
        )
        t_idx += 1

    # 3. 18 Multi-Hop Cross-Log Aggregation Probes computed directly from all_log_events
    mh_idx = 1
    # 6 probes: exact occurrence count for each of the 6 error codes across turns 1..45
    for code in ERROR_CODES:
        matching = [e for e in all_log_events if e["error_code"] == code]
        probes.append(
            {
                "probe_id": f"MH-{mh_idx:02d}",
                "category": "multihop_agg",
                "agg_type": "count_error_code",
                "error_code": code,
                "origin_turn": matching[0]["turn"] if matching else 1,
                "span_turns": [e["turn"] for e in matching],
                "query": f"Count the exact total number of occurrences of error code {code} across turns 1-45.",
                "expected": str(len(matching)),
                "expected_int": len(matching),
            }
        )
        mh_idx += 1

    # 4 probes: total error count per service across turns 1..45
    for svc in SERVICES:
        matching = [e for e in all_log_events if e["service"] == svc]
        probes.append(
            {
                "probe_id": f"MH-{mh_idx:02d}",
                "category": "multihop_agg",
                "agg_type": "count_service_errors",
                "service": svc,
                "origin_turn": matching[0]["turn"] if matching else 1,
                "span_turns": [e["turn"] for e in matching],
                "query": f"How many total ERROR events occurred on service {svc} across turns 1-45?",
                "expected": str(len(matching)),
                "expected_int": len(matching),
            }
        )
        mh_idx += 1

    # 4 probes: max observed latency_ms per service on ERROR events
    for svc in SERVICES:
        matching = [e for e in all_log_events if e["service"] == svc]
        max_lat = max((e["latency_ms"] for e in matching), default=0)
        probes.append(
            {
                "probe_id": f"MH-{mh_idx:02d}",
                "category": "multihop_agg",
                "agg_type": "max_service_latency",
                "service": svc,
                "origin_turn": matching[-1]["turn"] if matching else 1,
                "span_turns": [e["turn"] for e in matching],
                "query": f"What was the peak ERROR latency_ms observed on service {svc} across turns 1-45?",
                "expected": str(max_lat),
                "expected_int": max_lat,
            }
        )
        mh_idx += 1

    # 4 probes: distinct services affected by first 4 error codes
    for code in ERROR_CODES[:4]:
        matching = [e for e in all_log_events if e["error_code"] == code]
        svcs = sorted({e["service"] for e in matching})
        probes.append(
            {
                "probe_id": f"MH-{mh_idx:02d}",
                "category": "multihop_agg",
                "agg_type": "distinct_services_for_error",
                "error_code": code,
                "origin_turn": matching[0]["turn"] if matching else 1,
                "span_turns": [e["turn"] for e in matching],
                "query": f"List the sorted distinct services that logged {code} across turns 1-45.",
                "expected": ",".join(svcs),
                "expected_set": svcs,
            }
        )
        mh_idx += 1

    assert len(probes) == 60, f"Expected 60 probes, got {len(probes)}"

    # Turns 46..60 (15 turns): Each evaluation turn issues 4 probes (15 * 4 = 60 probes total)
    for idx in range(15):
        t = 46 + idx
        batch = probes[idx * 4 : (idx + 1) * 4]
        q_lines = [f"Turn {t} Incident Audit Verification Batch:"]
        for p in batch:
            q_lines.append(f"- [{p['probe_id']}] {p['query']}")
        turns.append(
            CorpusTurn(
                turn_id=t,
                role="user",
                user_message="\n".join(q_lines),
                tool_use_id=None,
                tool_name=None,
                tool_output="",
                assistant_reply="Verified batch answers: " + "; ".join(f"{p['probe_id']}={p['expected']}" for p in batch),
                probe_ids=[p["probe_id"] for p in batch],
            )
        )

    corpus_payload = {
        "seed": seed,
        "horizon_tokens_target": horizon_tokens,
        "turn_count": len(turns),
        "probe_count": len(probes),
        "static_system_prompt": STATIC_SYSTEM_PROMPT,
        "tool_schema_block": TOOL_SCHEMA_BLOCK,
        "turns": [asdict(t) for t in turns],
        "probes": probes,
        "log_events_total": len(all_log_events),
    }

    if write_files:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        jsonl_path = DATA_DIR / "incident_corpus_60turn.jsonl"
        with jsonl_path.open("w", encoding="utf-8") as fh:
            for turn in turns:
                fh.write(json.dumps(asdict(turn), ensure_ascii=False) + "\n")

        fixtures_path = DATA_DIR / "replay_fixtures.json"
        fixtures_payload = {
            "seed": seed,
            "generated_for_horizon_tokens": horizon_tokens,
            "static_system_prompt": STATIC_SYSTEM_PROMPT,
            "tool_schema_block": TOOL_SCHEMA_BLOCK,
            "probe_summary": {
                "exact_id": sum(1 for p in probes if p["category"] == "exact_id"),
                "temporal_update": sum(1 for p in probes if p["category"] == "temporal_update"),
                "multihop_agg": sum(1 for p in probes if p["category"] == "multihop_agg"),
            },
            "probes": probes,
            "pricing_reference_usd_per_1m": {
                "claude-sonnet-4": {
                    "input": 3.00,
                    "cache_read": 0.30,
                    "cache_write_5m": 3.75,
                    "cache_write_1h": 6.00,
                    "output": 15.00,
                },
                "gpt-4o-mini-extractor": {
                    "input": 0.15,
                    "cache_read": 0.075,
                    "cache_write_5m": 0.15,
                    "cache_write_1h": 0.15,
                    "output": 0.60,
                },
                "text-embedding-3-small": {
                    "input": 0.02,
                    "cache_read": 0.02,
                    "output": 0.00,
                },
                "rlm-subcall-haiku": {
                    "input": 0.80,
                    "cache_read": 0.08,
                    "cache_write_5m": 1.00,
                    "cache_write_1h": 1.60,
                    "output": 4.00,
                },
            },
            "vllm_gpu_rates_usd_per_hour": {
                "aws_g5_xlarge_a10g_ondemand": 1.006,
                "aws_g5_xlarge_a10g_spot": 0.38,
                "gcp_g2_standard_4_l4_ondemand": 0.708,
                "gcp_g2_standard_4_l4_spot": 0.28,
            },
        }
        fixtures_path.write_text(json.dumps(fixtures_payload, indent=2) + "\n", encoding="utf-8")

    return corpus_payload


if __name__ == "__main__":
    data = build_corpus(seed=DEFAULT_SEED, horizon_tokens=128_000, write_files=True)
    print(
        f"Built deterministic 60-turn corpus: {data['turn_count']} turns, "
        f"{data['probe_count']} probes, {data['log_events_total']} error events -> {DATA_DIR}"
    )
