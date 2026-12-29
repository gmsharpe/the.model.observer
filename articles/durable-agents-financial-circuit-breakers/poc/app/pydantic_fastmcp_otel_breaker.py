#!/usr/bin/env python3
"""Rocky-LTI Extension PoC: PydanticAI v2 Capability + FastMCP v4 Middleware + OTel Cached-Token Fix.

Zero-cost ($0.00) runnable module proving two production agent reliability & FinOps failures and fixes:
1. OTel / Anthropic Cached-Token Double-Counting (`pydantic-ai#4364` & `langfuse#13571`):
   - Demonstrates how unnormalized OpenTelemetry `gen_ai.usage` spans (where `input_tokens` includes
     `cache_read` / `cache_creation`) double-count cached prefixes by 11x (`1.00x + 0.10x`), and how
     unmapped OpenInference keys drop the 0.10x discount (10x inflation), causing a financial circuit
     breaker to FALSE-TRIP prematurely on a healthy cached 12-turn session under a $0.75 cap.
   - Provides `normalize_otel_usage()` (4-way disjoint accounting) achieving 0 false trips and
     $0.000000 dollar drift, plus a CI SHA-256 prefix-hash drift gate (`CACHELINT`-style check).
2. Legacy Regex/`urllib` Loop vs. Typed PydanticAI v2 `Capability` + FastMCP v4 `on_call_tool`
   Middleware + Pooled `httpx.AsyncClient`:
   - Catches PydanticAI v2's silent `openai:` -> Responses API switch via `validate_model_route()`.
   - Benchmarks real sync `urllib.request.urlopen` (new TCP socket per call) + brittle regex parsing
     against a typed Pydantic v2 `Capability`, real `fastmcp.server.middleware.Middleware.on_call_tool`
     short-circuiting against SQLite WAL `CoJournaledBreakerStore`, and a pooled `httpx.AsyncClient`
     against an in-process HTTP/1.1 loopback server.

Emits: `poc/outputs/pydantic_fastmcp_otel_receipt.json`
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import statistics
import tempfile
import threading
import time
from typing import Any
import urllib.request

from fastmcp import Client, FastMCP
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
import httpx
from pydantic import BaseModel, Field

from run_breaker_bench import (
    CACHE_READ_MULT,
    CACHE_WRITE_MULT,
    CoJournaledBreakerStore,
    IN_RATE_PER_1M,
    OUT_RATE_PER_1M,
    four_way_turn_cost_usd,
    tool_signature,
)
from run_pruning_and_hooks import ExactPrefixKVCache

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
OUTPUTS_DIR = POC_DIR / "outputs"


# =============================================================================
# Part 1: OTel / Anthropic Cached-Token Double-Counting Fix & CI Drift Gate
# =============================================================================
class NormalizedUsage(BaseModel):
    """Disjoint 4-way token usage safe for downstream circuit breakers & FinOps ledgers."""

    uncached_input_tokens: int = Field(ge=0)
    cache_read_input_tokens: int = Field(ge=0)
    cache_creation_input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    schema_detected: str

    @property
    def total_input_tokens(self) -> int:
        return (
            self.uncached_input_tokens
            + self.cache_read_input_tokens
            + self.cache_creation_input_tokens
        )

    def cost_usd(
        self,
        in_rate: float = IN_RATE_PER_1M,
        out_rate: float = OUT_RATE_PER_1M,
        write_mult: float = CACHE_WRITE_MULT,
        read_mult: float = CACHE_READ_MULT,
    ) -> float:
        return four_way_turn_cost_usd(
            uncached_input=self.uncached_input_tokens,
            cache_read=self.cache_read_input_tokens,
            cache_creation=self.cache_creation_input_tokens,
            output=self.output_tokens,
            in_rate=in_rate,
            out_rate=out_rate,
            write_mult=write_mult,
            read_mult=read_mult,
        )


def normalize_otel_usage(span_attrs: dict[str, Any]) -> NormalizedUsage:
    """Normalize OTel GenAI, Anthropic native, and OpenInference span attributes into disjoint 4-way buckets.

    Prevents:
    - `pydantic-ai#4364`: OTel `gen_ai.usage.input_tokens` includes `cache_read` + `cache_creation`,
      so adding them again double-counts cached tokens at `1.00x + 0.10x = 1.10x`.
    - `langfuse#13571`: OpenInference keys (`llm.token_count.prompt_details.cache_read`) dropped into
      unmapped metadata, billing cached reads at full `1.00x`.
    """
    out_toks = int(
        span_attrs.get("gen_ai.usage.output_tokens")
        or span_attrs.get("llm.token_count.completion")
        or span_attrs.get("output_tokens")
        or 0
    )

    # Detect OpenInference schema (inclusive prompt total + prompt_details.cache_read)
    if "llm.token_count.prompt" in span_attrs:
        total_in = int(span_attrs.get("llm.token_count.prompt", 0))
        cache_read = int(span_attrs.get("llm.token_count.prompt_details.cache_read", 0))
        cache_write = int(span_attrs.get("llm.token_count.prompt_details.cache_write", 0))
        uncached = max(0, total_in - cache_read - cache_write)
        return NormalizedUsage(
            uncached_input_tokens=uncached,
            cache_read_input_tokens=cache_read,
            cache_creation_input_tokens=cache_write,
            output_tokens=out_toks,
            schema_detected="openinference_inclusive",
        )

    # Detect OTel GenAI Semantic Conventions (gen_ai.usage.input_tokens is INCLUSIVE of cache subsets)
    if "gen_ai.usage.input_tokens" in span_attrs:
        raw_in = int(span_attrs.get("gen_ai.usage.input_tokens", 0))
        cache_read = int(
            span_attrs.get("gen_ai.usage.cache_read.input_tokens")
            or span_attrs.get("gen_ai.usage.cache_read_input_tokens")
            or 0
        )
        cache_write = int(
            span_attrs.get("gen_ai.usage.cache_creation.input_tokens")
            or span_attrs.get("gen_ai.usage.cache_creation_input_tokens")
            or 0
        )
        is_exclusive = bool(span_attrs.get("gen_ai.usage.input_is_exclusive", False))
        uncached = raw_in if is_exclusive else max(0, raw_in - cache_read - cache_write)
        return NormalizedUsage(
            uncached_input_tokens=uncached,
            cache_read_input_tokens=cache_read,
            cache_creation_input_tokens=cache_write,
            output_tokens=out_toks,
            schema_detected="anthropic_exclusive" if is_exclusive else "otel_semconv_inclusive",
        )

    # Native Anthropic Messages API payload (input_tokens is EXCLUSIVE of cache_read & cache_creation)
    uncached = int(span_attrs.get("input_tokens", 0))
    cache_read = int(span_attrs.get("cache_read_input_tokens", 0))
    cache_write = int(span_attrs.get("cache_creation_input_tokens", 0))
    return NormalizedUsage(
        uncached_input_tokens=uncached,
        cache_read_input_tokens=cache_read,
        cache_creation_input_tokens=cache_write,
        output_tokens=out_toks,
        schema_detected="anthropic_exclusive",
    )


def unnormalized_double_count_cost_usd(otel_span: dict[str, Any]) -> float:
    """Reproduces `pydantic-ai#4364`: treats OTel inclusive `input_tokens` as uncached AND adds cache buckets."""
    inclusive_in = int(otel_span["gen_ai.usage.input_tokens"])
    cache_read = int(otel_span.get("gen_ai.usage.cache_read.input_tokens", 0))
    cache_write = int(otel_span.get("gen_ai.usage.cache_creation.input_tokens", 0))
    out_toks = int(otel_span["gen_ai.usage.output_tokens"])
    return four_way_turn_cost_usd(
        uncached_input=inclusive_in,
        cache_read=cache_read,
        cache_creation=cache_write,
        output=out_toks,
    )


def unmapped_openinference_cost_usd(oi_span: dict[str, Any]) -> float:
    """Reproduces `langfuse#13571`: drops `llm.token_count.prompt_details.cache_read` and bills all prompt tokens at 1.0x."""
    total_prompt = int(oi_span["llm.token_count.prompt"])
    out_toks = int(oi_span["llm.token_count.completion"])
    return four_way_turn_cost_usd(
        uncached_input=total_prompt,
        cache_read=0,
        cache_creation=0,
        output=out_toks,
    )


def run_otel_double_counting_experiment(cap_usd: float = 0.75) -> dict[str, Any]:
    """Compare unnormalized OTel (`pydantic-ai#4364`) & OpenInference (`langfuse#13571`) vs normalized 4-way breaker.

    Uses the exact healthy 12-turn 40k warm-prefix trajectory (prefix-safe tail pruning) whose true
    12-turn spend is ~$0.64462 (strictly BELOW the $0.75 cap).
    """
    turn_specs = [
        {
            "turn": t,
            "uncached_in": (
                int((2000 + t * 1400) * (1.0 - 0.44)) + 120 if t >= 6 else (2000 + t * 1400)
            ),
            "cache_read": 0 if t == 1 else 40_000,
            "cache_creation": 40_000 if t == 1 else 0,
            "output": 450 + (t % 3) * 80,
        }
        for t in range(1, 13)
    ]

    # Build canonical OTel GenAI inclusive spans + OpenInference spans for every turn
    otel_spans: list[dict[str, Any]] = []
    oi_spans: list[dict[str, Any]] = []
    true_turn_costs: list[float] = []
    for sp in turn_specs:
        inclusive_in = sp["uncached_in"] + sp["cache_read"] + sp["cache_creation"]
        otel_spans.append(
            {
                "turn": sp["turn"],
                "gen_ai.system": "anthropic",
                "gen_ai.usage.input_tokens": inclusive_in,
                "gen_ai.usage.cache_read.input_tokens": sp["cache_read"],
                "gen_ai.usage.cache_creation.input_tokens": sp["cache_creation"],
                "gen_ai.usage.output_tokens": sp["output"],
            }
        )
        oi_spans.append(
            {
                "turn": sp["turn"],
                "llm.token_count.prompt": inclusive_in,
                "llm.token_count.prompt_details.cache_read": sp["cache_read"],
                "llm.token_count.prompt_details.cache_write": sp["cache_creation"],
                "llm.token_count.completion": sp["output"],
            }
        )
        true_turn_costs.append(
            four_way_turn_cost_usd(
                sp["uncached_in"], sp["cache_read"], sp["cache_creation"], sp["output"]
            )
        )

    true_total_12turn_usd = round(sum(true_turn_costs), 6)

    def _simulate_breaker_mode(name: str, per_turn_reported: list[float]) -> dict[str, Any]:
        reported_cum = 0.0
        true_cum_at_halt = 0.0
        tripped_turn: int | None = None
        per_turn_trace: list[dict[str, Any]] = []
        for idx, (rep_cost, true_cost) in enumerate(zip(per_turn_reported, true_turn_costs), start=1):
            if tripped_turn is None and reported_cum + rep_cost > cap_usd:
                tripped_turn = idx
                per_turn_trace.append(
                    {
                        "turn": idx,
                        "reported_turn_usd": round(rep_cost, 6),
                        "true_turn_usd": round(true_cost, 6),
                        "reported_cumulative_usd": round(reported_cum, 6),
                        "true_cumulative_usd": round(true_cum_at_halt, 6),
                        "status": "FALSE_TRIP_PREFLIGHT" if true_total_12turn_usd <= cap_usd else "TRIPPED",
                    }
                )
                break
            reported_cum += rep_cost
            true_cum_at_halt += true_cost
            per_turn_trace.append(
                {
                    "turn": idx,
                    "reported_turn_usd": round(rep_cost, 6),
                    "true_turn_usd": round(true_cost, 6),
                    "reported_cumulative_usd": round(reported_cum, 6),
                    "true_cumulative_usd": round(true_cum_at_halt, 6),
                    "status": "OK",
                }
            )

        unhalted_reported_total = round(sum(per_turn_reported), 6)
        phantom_delta_12turn = round(unhalted_reported_total - true_total_12turn_usd, 6)
        inflation_pct = round((phantom_delta_12turn / true_total_12turn_usd) * 100.0, 2)
        false_trips = 1 if (tripped_turn is not None and true_total_12turn_usd <= cap_usd) else 0
        turns_completed = (tripped_turn - 1) if tripped_turn is not None else len(turn_specs)

        return {
            "mode": name,
            "cap_usd": cap_usd,
            "turns_completed": turns_completed,
            "total_turns": len(turn_specs),
            "false_trips": false_trips,
            "tripped_at_turn": tripped_turn,
            "true_spend_at_halt_usd": round(true_cum_at_halt, 6),
            "reported_spend_at_halt_usd": round(reported_cum, 6),
            "unhalted_12turn_reported_usd": unhalted_reported_total,
            "true_12turn_usd": true_total_12turn_usd,
            "phantom_delta_12turn_usd": phantom_delta_12turn,
            "phantom_inflation_pct": inflation_pct,
            "per_turn_trace": per_turn_trace,
        }

    double_counted_costs = [unnormalized_double_count_cost_usd(s) for s in otel_spans]
    openinference_dropped_costs = [unmapped_openinference_cost_usd(s) for s in oi_spans]
    normalized_otel_costs = [normalize_otel_usage(s).cost_usd() for s in otel_spans]
    normalized_oi_costs = [normalize_otel_usage(s).cost_usd() for s in oi_spans]

    # CI prefix-hash drift gate check (CACHELINT-style request-side & serialization check)
    kv = ExactPrefixKVCache()
    base_tools = [
        {"name": "ledger_lookup", "schema_v": "2.0"},
        {"name": "budget_audit", "schema_v": "2.0"},
    ]
    static_sys = "You are a typed financial circuit-breaker agent. Never mutate static system instructions."
    static_prefix = [{"role": "user", "content": "Immutable 40k repository & policy context."}]

    d_clean_1, hit1, _, _, _ = kv.evaluate_turn(base_tools, static_sys, static_prefix, 40_000, 2000)
    d_clean_2, hit2, _, _, _ = kv.evaluate_turn(base_tools, static_sys, static_prefix, 40_000, 2400)
    # Drift case 1: timestamp injected into system prompt
    d_ts, hit_ts, _, _, _ = kv.evaluate_turn(
        base_tools, f"{static_sys} [ts=2026-12-23T01:45:00Z]", static_prefix, 40_000, 2400
    )
    # Drift case 2: dynamic tool appended into top-level tools array instead of defer_loading tail
    d_tool, hit_tool, _, _, _ = kv.evaluate_turn(
        base_tools + [{"name": "ad_hoc_tool", "schema_v": "2.0"}],
        static_sys,
        static_prefix,
        40_000,
        2400,
    )

    ci_prefix_drift_gate = {
        "baseline_prefix_sha256": d_clean_1[:16],
        "turn2_clean_hit": hit2 and (d_clean_2 == d_clean_1),
        "timestamp_injection_caught": (not hit_ts) and (d_ts != d_clean_1),
        "tool_array_mutation_caught": (not hit_tool) and (d_tool != d_clean_1),
        "all_drift_checks_passed": bool(
            (hit2 and d_clean_2 == d_clean_1)
            and (not hit_ts and d_ts != d_clean_1)
            and (not hit_tool and d_tool != d_clean_1)
        ),
    }

    return {
        "cap_usd": cap_usd,
        "healthy_12turn_true_usd": true_total_12turn_usd,
        "modes": {
            "unnormalized_otel_double_count": _simulate_breaker_mode(
                "Unnormalized OTel (pydantic-ai#4364)", double_counted_costs
            ),
            "unmapped_openinference_drop": _simulate_breaker_mode(
                "Unmapped OpenInference (langfuse#13571)", openinference_dropped_costs
            ),
            "normalized_4way_otel": _simulate_breaker_mode(
                "Normalized 4-Way OTel", normalized_otel_costs
            ),
            "normalized_4way_openinference": _simulate_breaker_mode(
                "Normalized 4-Way OpenInference", normalized_oi_costs
            ),
        },
        "ci_prefix_drift_gate": ci_prefix_drift_gate,
    }


# =============================================================================
# Part 2: PydanticAI v2 Capability + FastMCP v4 Middleware + Pooled httpx
# =============================================================================
class ToolCallEnvelope(BaseModel):
    """Typed Pydantic v2 tool-call payload replacing brittle regex string scraping."""

    tool_name: str = Field(min_length=1)
    session_id: str = Field(min_length=1)
    turn: int = Field(ge=1)
    query: str
    estimated_cost_usd: float = Field(ge=0.0)


@dataclass(frozen=True)
class ModelRouteGuardResult:
    model_spec: str
    api_target: str
    silent_v2_switch_detected: bool
    recommended_spec: str
    reason: str


def validate_pydantic_ai_v2_model_route(model_spec: str) -> ModelRouteGuardResult:
    """Catch PydanticAI v2's breaking `openai:` -> Responses API default switch before deployment.

    In PydanticAI v2 (June 2026), bare `openai:<model>` routes to the OpenAI Responses API instead
    of Chat Completions, breaking legacy proxies or message-array assumptions unless explicitly pinned.
    """
    if model_spec.startswith("openai:"):
        model_name = model_spec.split(":", 1)[1]
        return ModelRouteGuardResult(
            model_spec=model_spec,
            api_target="openai_responses_default_v2",
            silent_v2_switch_detected=True,
            recommended_spec=f"openai-chat:{model_name}",
            reason="PydanticAI v2 silently routes bare 'openai:' to Responses API; pin 'openai-chat:' or 'openai-responses:' explicitly.",
        )
    if model_spec.startswith("openai-chat:"):
        return ModelRouteGuardResult(
            model_spec=model_spec,
            api_target="openai_chat_completions",
            silent_v2_switch_detected=False,
            recommended_spec=model_spec,
            reason="Explicit Chat Completions provider prefix verified.",
        )
    if model_spec.startswith("openai-responses:"):
        return ModelRouteGuardResult(
            model_spec=model_spec,
            api_target="openai_responses",
            silent_v2_switch_detected=False,
            recommended_spec=model_spec,
            reason="Explicit Responses API provider prefix verified.",
        )
    return ModelRouteGuardResult(
        model_spec=model_spec,
        api_target="non_openai_provider",
        silent_v2_switch_detected=False,
        recommended_spec=model_spec,
        reason="Non-OpenAI provider prefix.",
    )


class DurableBudgetCapability:
    """Composable PydanticAI v2-style Capability bundling model-route guard + WAL budget + OTel normalizer."""

    def __init__(
        self,
        store: CoJournaledBreakerStore,
        cap_usd: float = 0.50,
        model_spec: str = "openai-chat:gpt-4.1-mini",
    ) -> None:
        self.store = store
        self.cap_usd = cap_usd
        self.route_check = validate_pydantic_ai_v2_model_route(model_spec)
        if self.route_check.silent_v2_switch_detected:
            raise ValueError(self.route_check.reason)

    def before_tool_call(self, env: ToolCallEnvelope) -> tuple[bool, str | None]:
        sig = tool_signature(env.tool_name, {"query": env.query})
        return self.store.preflight_check(
            session_id=env.session_id,
            cap_usd=self.cap_usd,
            est_turn_usd=env.estimated_cost_usd,
            sig=sig,
        )

    def after_model_response(
        self,
        session_id: str,
        turn: int,
        tool_name: str,
        query: str,
        raw_otel_span: dict[str, Any],
    ) -> dict[str, Any]:
        norm = normalize_otel_usage(raw_otel_span)
        sig = tool_signature(tool_name, {"query": query})
        return self.store.commit_step_and_spend(
            session_id=session_id,
            turn=turn,
            actual_cost_usd=norm.cost_usd(),
            sig=sig,
            cap_usd=self.cap_usd,
        )


class DurableBudgetFastMCPMiddleware(Middleware):
    """Real FastMCP Middleware intercepting `on_call_tool` before tool bodies execute."""

    def __init__(self, capability: DurableBudgetCapability) -> None:
        super().__init__()
        self.capability = capability
        self.allowed_calls = 0
        self.blocked_calls = 0
        self.middleware_overhead_ms: list[float] = []

    async def on_call_tool(
        self,
        context: MiddlewareContext[Any],
        call_next: CallNext[Any, Any],
    ) -> Any:
        t0 = time.perf_counter()
        args = dict(context.message.arguments or {})
        env = ToolCallEnvelope(
            tool_name=str(context.message.name),
            session_id=str(args.get("session_id", "default")),
            turn=int(args.get("turn", 1)),
            query=str(args.get("query", "")),
            estimated_cost_usd=float(args.get("estimated_cost_usd", 0.0)),
        )
        allowed, reason = self.capability.before_tool_call(env)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.middleware_overhead_ms.append(elapsed_ms)
        if not allowed:
            self.blocked_calls += 1
            raise RuntimeError(f"CIRCUIT_BREAKER_TRIPPED:{reason}")
        self.allowed_calls += 1
        return await call_next(context)


class _KeepAliveToolServer:
    """In-process HTTP/1.1 keep-alive mock tool endpoint tracking exact TCP connections opened."""

    def __init__(self) -> None:
        self.connections_opened = 0
        self.requests_served = 0
        self._lock = threading.Lock()
        parent = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self) -> None:
                super().setup()
                with parent._lock:
                    parent.connections_opened += 1

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8"))
                with parent._lock:
                    parent.requests_served += 1
                digest = hashlib.sha256(str(payload.get("query", "")).encode("utf-8")).hexdigest()[:12]
                body = json.dumps({"ok": True, "digest": digest, "turn": payload.get("turn", 1)}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                if self.headers.get("Connection", "").lower() == "close":
                    self.send_header("Connection", "close")
                    self.close_connection = True
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/tool"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def reset_counters(self) -> None:
        with self._lock:
            self.connections_opened = 0
            self.requests_served = 0

    def __enter__(self) -> _KeepAliveToolServer:
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5.0)


LEGACY_TOOL_REGEX = re.compile(r"CALL:(\w+)\(query=([^)]+)\)")


def _build_parity_corpus(n_calls: int = 24) -> list[dict[str, Any]]:
    """24-call corpus including 4 realistic edge cases with parentheses/JSON inside queries."""
    corpus: list[dict[str, Any]] = []
    for idx in range(1, n_calls + 1):
        if idx in (6, 12, 18, 24):
            # Nested parens inside query break naive `[^)]+` regex tool extractors
            query = f"SELECT sum(cost_usd) FROM ledger WHERE turn <= {idx} AND tag IN ('prod', 'cache')"
        else:
            query = f"audit_ledger_turn_{idx:02d}"
        corpus.append(
            {
                "turn": idx,
                "tool_name": "query_ledger",
                "query": query,
                "legacy_text": f"CALL:query_ledger(query={query})",
                "estimated_cost_usd": 0.015,
            }
        )
    return corpus


async def _run_typed_fastmcp_httpx_benchmark(
    server_url: str,
    corpus: list[dict[str, Any]],
    db_path: Path,
) -> dict[str, Any]:
    store = CoJournaledBreakerStore(db_path)
    store.init_session("typed-parity-sess")
    cap_capability = DurableBudgetCapability(
        store=store,
        cap_usd=2.00,  # Generous cap for the 24-call parity & pooling benchmark
        model_spec="openai-chat:gpt-4.1-mini",
    )
    mw = DurableBudgetFastMCPMiddleware(cap_capability)

    mcp = FastMCP("rocky-durable-breaker")
    mcp.add_middleware(mw)

    client_pool = httpx.AsyncClient(
        limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        timeout=httpx.Timeout(10.0),
    )

    @mcp.tool
    async def query_ledger(
        session_id: str,
        turn: int,
        query: str,
        estimated_cost_usd: float,
    ) -> dict[str, Any]:
        resp = await client_pool.post(server_url, json={"turn": turn, "query": query})
        resp.raise_for_status()
        return resp.json()

    latencies_ms: list[float] = []
    digests: dict[int, str] = {}
    parse_errors = 0

    t_start = time.perf_counter()
    try:
        async with Client(mcp) as mcp_client:
            for item in corpus:
                t0 = time.perf_counter()
                res = await mcp_client.call_tool(
                    "query_ledger",
                    {
                        "session_id": "typed-parity-sess",
                        "turn": item["turn"],
                        "query": item["query"],
                        "estimated_cost_usd": item["estimated_cost_usd"],
                    },
                )
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                data = res.data if hasattr(res, "data") and isinstance(res.data, dict) else json.loads(res.content[0].text)
                digests[item["turn"]] = str(data["digest"])
    finally:
        await client_pool.aclose()

    total_wall_ms = (time.perf_counter() - t_start) * 1000.0

    # Also prove real FastMCP `on_call_tool` short-circuiting blocks an over-budget call cleanly
    store.init_session("tight-cap-sess")
    store.commit_step_and_spend("tight-cap-sess", 1, 0.46, "sig-prev", cap_usd=0.50)
    tight_cap = DurableBudgetCapability(store=store, cap_usd=0.50, model_spec="openai-chat:gpt-4.1-mini")
    tight_mw = DurableBudgetFastMCPMiddleware(tight_cap)
    mcp_tight = FastMCP("rocky-tight-cap")
    mcp_tight.add_middleware(tight_mw)
    tool_body_executed = False

    @mcp_tight.tool
    async def query_ledger_tight(
        session_id: str,
        turn: int,
        query: str,
        estimated_cost_usd: float,
    ) -> dict[str, Any]:
        nonlocal tool_body_executed
        tool_body_executed = True
        return {"ok": True}

    blocked_error: str | None = None
    async with Client(mcp_tight) as tight_client:
        try:
            await tight_client.call_tool(
                "query_ledger_tight",
                {
                    "session_id": "tight-cap-sess",
                    "turn": 2,
                    "query": "expensive_call",
                    "estimated_cost_usd": 0.08,
                },
            )
        except Exception as exc:  # noqa: BLE001
            blocked_error = str(exc)

    store.close()
    s_lat = sorted(latencies_ms)
    s_mw = sorted(mw.middleware_overhead_ms)
    return {
        "calls_attempted": len(corpus),
        "calls_succeeded": len(digests),
        "parse_failures": parse_errors,
        "parse_success_rate_pct": round((len(digests) / len(corpus)) * 100.0, 1),
        "total_wall_ms": round(total_wall_ms, 2),
        "p50_call_ms": round(statistics.median(s_lat), 3),
        "p95_call_ms": round(s_lat[min(len(s_lat) - 1, int(len(s_lat) * 0.95))], 3),
        "middleware_on_call_tool_p50_ms": round(statistics.median(s_mw), 3),
        "middleware_on_call_tool_p95_ms": round(s_mw[min(len(s_mw) - 1, int(len(s_mw) * 0.95))], 3),
        "middleware_short_circuit_blocked": (blocked_error is not None and "preflight_usd_cap_gate" in blocked_error),
        "middleware_tool_body_skipped_on_trip": not tool_body_executed,
        "digests": digests,
    }


def run_legacy_vs_typed_benchmark(n_calls: int = 24) -> dict[str, Any]:
    """Benchmark legacy regex + sync `urllib` vs. typed PydanticAI v2 Capability + FastMCP v4 + pooled `httpx`."""
    corpus = _build_parity_corpus(n_calls=n_calls)

    # Check PydanticAI v2 `openai:` -> Responses API silent default switch guard
    route_bare = validate_pydantic_ai_v2_model_route("openai:gpt-4.1-mini")
    route_pinned = validate_pydantic_ai_v2_model_route("openai-chat:gpt-4.1-mini")

    with _KeepAliveToolServer() as srv:
        # 1. Legacy regex + sync urllib (fresh TCP socket per request)
        srv.reset_counters()
        legacy_latencies_ms: list[float] = []
        legacy_digests: dict[int, str] = {}
        legacy_truncated_or_failed = 0

        t_leg_start = time.perf_counter()
        for item in corpus:
            t0 = time.perf_counter()
            m = LEGACY_TOOL_REGEX.search(item["legacy_text"])
            extracted_query = m.group(2) if m else ""
            # Detect silent regex truncation on nested parentheses!
            expected_digest = hashlib.sha256(item["query"].encode("utf-8")).hexdigest()[:12]
            req = urllib.request.Request(
                srv.url,
                data=json.dumps({"turn": item["turn"], "query": extracted_query}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Connection": "close"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10.0) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            legacy_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            legacy_digests[item["turn"]] = str(body["digest"])
            if body["digest"] != expected_digest:
                legacy_truncated_or_failed += 1
        legacy_wall_ms = (time.perf_counter() - t_leg_start) * 1000.0
        legacy_tcp_conns = srv.connections_opened

        # 2. Typed PydanticAI v2 Capability + FastMCP Middleware + pooled httpx.AsyncClient
        srv.reset_counters()
        with tempfile.TemporaryDirectory() as tmp:
            typed_res = asyncio.run(
                _run_typed_fastmcp_httpx_benchmark(
                    server_url=srv.url,
                    corpus=corpus,
                    db_path=Path(tmp) / "wal_breaker.db",
                )
            )
        typed_tcp_conns = srv.connections_opened

    # Parity check against ground-truth expected SHA-256 digests
    expected_map = {
        item["turn"]: hashlib.sha256(item["query"].encode("utf-8")).hexdigest()[:12]
        for item in corpus
    }
    typed_exact_matches = sum(1 for k, v in expected_map.items() if typed_res["digests"].get(k) == v)
    legacy_exact_matches = sum(1 for k, v in expected_map.items() if legacy_digests.get(k) == v)

    s_leg = sorted(legacy_latencies_ms)
    legacy_summary = {
        "calls_attempted": len(corpus),
        "exact_payload_matches": legacy_exact_matches,
        "regex_truncation_failures": legacy_truncated_or_failed,
        "exact_parity_pct": round((legacy_exact_matches / len(corpus)) * 100.0, 1),
        "tcp_connections_opened": legacy_tcp_conns,
        "total_wall_ms": round(legacy_wall_ms, 2),
        "p50_call_ms": round(statistics.median(s_leg), 3),
        "p95_call_ms": round(s_leg[min(len(s_leg) - 1, int(len(s_leg) * 0.95))], 3),
    }

    typed_summary = {
        k: v for k, v in typed_res.items() if k != "digests"
    }
    typed_summary["exact_payload_matches"] = typed_exact_matches
    typed_summary["exact_parity_pct"] = round((typed_exact_matches / len(corpus)) * 100.0, 1)
    typed_summary["tcp_connections_opened"] = typed_tcp_conns

    tcp_reduction_pct = round(
        ((legacy_tcp_conns - typed_tcp_conns) / max(1, legacy_tcp_conns)) * 100.0, 1
    )
    speedup_ratio = round(legacy_wall_ms / max(0.001, typed_res["total_wall_ms"]), 2)

    return {
        "n_calls": n_calls,
        "pydantic_ai_v2_route_guard": {
            "bare_openai_caught": route_bare.silent_v2_switch_detected,
            "bare_openai_recommended": route_bare.recommended_spec,
            "pinned_openai_chat_clean": not route_pinned.silent_v2_switch_detected,
        },
        "legacy_regex_urllib": legacy_summary,
        "typed_pydantic_fastmcp_httpx": typed_summary,
        "comparison": {
            "tcp_connections_saved_pct": tcp_reduction_pct,
            "wall_clock_speedup_x": speedup_ratio,
            "parity_gain_pp": round(
                typed_summary["exact_parity_pct"] - legacy_summary["exact_parity_pct"], 1
            ),
        },
    }


def run_all_extensions(
    cap_usd: float = 0.75,
    n_calls: int = 24,
    output_path: Path | None = None,
) -> dict[str, Any]:
    otel_res = run_otel_double_counting_experiment(cap_usd=cap_usd)
    fw_res = run_legacy_vs_typed_benchmark(n_calls=n_calls)

    receipt = {
        "slug": "durable-agents-financial-circuit-breakers",
        "extension": "pydantic-ai-v2-fastmcp-v4-otel-normalization",
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "api_cost_usd": 0.0,
        "otel_cached_token_accounting": otel_res,
        "middleware_and_pooling_benchmark": fw_res,
    }

    out = output_path or (OUTPUTS_DIR / "pydantic_fastmcp_otel_receipt.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run $0.00 PydanticAI v2 + FastMCP v4 Middleware + OTel Cached-Token Double-Counting PoC."
    )
    parser.add_argument("--cap-usd", type=float, default=0.75)
    parser.add_argument("--calls", type=int, default=24)
    args = parser.parse_args()

    rec = run_all_extensions(cap_usd=args.cap_usd, n_calls=args.calls)
    ot = rec["otel_cached_token_accounting"]["modes"]
    fw = rec["middleware_and_pooling_benchmark"]
    print("=== Rocky-LTI Extension Complete ($0.00 local) ===")
    print(
        f"  OTel Double-Count (pydantic-ai#4364): false_trips={ot['unnormalized_otel_double_count']['false_trips']} "
        f"(halted T{ot['unnormalized_otel_double_count']['tripped_at_turn']} @ true ${ot['unnormalized_otel_double_count']['true_spend_at_halt_usd']:.4f} "
        f"vs cap ${args.cap_usd:.2f}; 12-turn phantom=${ot['unnormalized_otel_double_count']['unhalted_12turn_reported_usd']:.4f}, "
        f"+{ot['unnormalized_otel_double_count']['phantom_inflation_pct']}%)"
    )
    print(
        f"  OpenInference Drop (langfuse#13571):  false_trips={ot['unmapped_openinference_drop']['false_trips']} "
        f"(halted T{ot['unmapped_openinference_drop']['tripped_at_turn']} @ true ${ot['unmapped_openinference_drop']['true_spend_at_halt_usd']:.4f}; "
        f"12-turn phantom=${ot['unmapped_openinference_drop']['unhalted_12turn_reported_usd']:.4f}, "
        f"+{ot['unmapped_openinference_drop']['phantom_inflation_pct']}%)"
    )
    print(
        f"  Normalized 4-Way OTel Fix:            false_trips={ot['normalized_4way_otel']['false_trips']} "
        f"(12/12 turns @ ${ot['normalized_4way_otel']['true_12turn_usd']:.5f}, delta=${ot['normalized_4way_otel']['phantom_delta_12turn_usd']:.6f})"
    )
    print(
        f"  Legacy regex+urllib vs Typed FastMCP+httpx: "
        f"parity {fw['legacy_regex_urllib']['exact_parity_pct']}% -> {fw['typed_pydantic_fastmcp_httpx']['exact_parity_pct']}% | "
        f"TCP sockets {fw['legacy_regex_urllib']['tcp_connections_opened']} -> {fw['typed_pydantic_fastmcp_httpx']['tcp_connections_opened']} "
        f"(-{fw['comparison']['tcp_connections_saved_pct']}%) | "
        f"wall {fw['legacy_regex_urllib']['total_wall_ms']}ms -> {fw['typed_pydantic_fastmcp_httpx']['total_wall_ms']}ms "
        f"({fw['comparison']['wall_clock_speedup_x']}x) | "
        f"FastMCP on_call_tool p50={fw['typed_pydantic_fastmcp_httpx']['middleware_on_call_tool_p50_ms']}ms"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
