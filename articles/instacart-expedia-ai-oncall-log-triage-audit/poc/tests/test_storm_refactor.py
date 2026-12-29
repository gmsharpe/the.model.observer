"""Verification suite for the PydanticAI v2 + FastMCP v4 alert-storm strangler refactor.

Validates:
1. Pydantic v2 `TriageVerdict` `@field_validator` accepts valid verdicts and rejects hallucinated
   root-cause labels or empty Drain3 evidence lists.
2. PydanticAI v2 `OnCallTriageCapability` explicitly resolves `openai:` to `responses_api`
   (surfacing the silent v2 breaking default switch from Chat Completions).
3. FastMCP v4 `PayloadCapDrainMiddleware.on_call_tool()` enforces the hard 8,192-byte (8 KB)
   truncation ceiling and `<= 8` Drain3 cluster cap even when given a 250 KB raw log flood.
4. End-to-end 50 / 150 / 250 concurrent alert-storm benchmark eliminates event-loop starvation,
   reuses pooled `httpx.AsyncClient` connections, reduces p95 latency, cuts storm context tokens
   by >99%, and writes `outputs/pydantic_fastmcp_storm_receipt.json` at $0.00 cost.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys

from pydantic import ValidationError
import pytest

APP_DIR = Path(__file__).resolve().parents[1] / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from pydantic_fastmcp_storm_refactor import (  # noqa: E402
    MAX_DRAIN3_CLUSTERS,
    MAX_TOOL_PAYLOAD_BYTES,
    OnCallTriageCapability,
    PayloadCapDrainMiddleware,
    ToolCallContext,
    TriageVerdict,
    run_storm_refactor_benchmark,
)


def test_pydantic_v2_verdict_field_validators() -> None:
    """Verify Pydantic v2 @field_validator accepts clean verdicts and blocks hallucinated labels."""
    good = TriageVerdict(
        incident_id="ALRT-001",
        root_cause_id="  K8S_JOBMANAGER_EVICTION ",
        culprit_service="jobmanager-k8s-data-pool-04",
        confidence=0.95,
        evidence_templates=["JobManagerLostLeadership node=k8s-data-pool-04"],
    )
    assert good.root_cause_id == "k8s_jobmanager_eviction"

    with pytest.raises(ValidationError):
        TriageVerdict(
            incident_id="ALRT-002",
            root_cause_id="totally_invented_decoy_cause",
            culprit_service="checkout-api",
            confidence=0.80,
            evidence_templates=["HTTP 502 Bad Gateway"],
        )

    with pytest.raises(ValidationError):
        TriageVerdict(
            incident_id="ALRT-003",
            root_cause_id="orm_enum_mismatch",
            culprit_service="checkout-api",
            confidence=0.90,
            evidence_templates=["   "],
        )


def test_capability_surfaces_openai_responses_api_default() -> None:
    """Confirm OnCallTriageCapability documents PydanticAI v2's silent openai: -> Responses API switch."""
    v2_cap = OnCallTriageCapability(model_id="openai:gpt-4o")
    assert v2_cap.resolved_openai_wire_api == "responses_api"
    assert v2_cap.end_strategy == "graceful"

    legacy_chat_cap = OnCallTriageCapability(model_id="openai-chat:gpt-4o")
    assert legacy_chat_cap.resolved_openai_wire_api == "chat_completions"


def test_fastmcp_v4_middleware_enforces_hard_8kb_payload_and_drain3_cap() -> None:
    """Verify on_call_tool middleware caps raw log floods to <=8,192 bytes and <=8 Drain3 clusters."""
    middleware = PayloadCapDrainMiddleware(
        max_payload_bytes=MAX_TOOL_PAYLOAD_BYTES,
        max_clusters=MAX_DRAIN3_CLUSTERS,
    )

    # Synthesize an intentionally huge ~220 KB raw log-query response
    huge_logs = [
        {
            "LineId": i,
            "SeverityText": "ERROR" if i % 40 == 0 else "INFO",
            "Body": (
                f"2026-12-20T03:14:{i % 60:02d}Z JobManagerLostLeadership "
                f"node=k8s-data-pool-04 req_id=a9f{i:05x} payload={'X' * 160}"
                if i % 40 == 0
                else f"2026-12-20T03:14:{i % 60:02d}Z GET /healthz 200 latency_ms={10 + (i % 50)} req_id=c1d{i:05x} pad={'Y' * 150}"
            ),
        }
        for i in range(900)
    ]

    async def _run() -> dict[str, object]:
        ctx = ToolCallContext(tool_name="query_otel_logs", arguments={"alert_idx": 0})

        async def _unbounded_tool(_ctx: ToolCallContext) -> dict[str, object]:
            return {"incident_id": "INC-HUGE", "service": "data-eng", "raw_logs": huge_logs}

        return await middleware.on_call_tool(ctx, _unbounded_tool)

    bounded = asyncio.run(_run())
    serialized_bytes = len(json.dumps(bounded, separators=(",", ":")).encode("utf-8"))
    assert bounded["raw_bytes_intercepted"] > 150_000
    assert bounded["bounded_bytes"] <= MAX_TOOL_PAYLOAD_BYTES
    assert serialized_bytes <= MAX_TOOL_PAYLOAD_BYTES
    assert bounded["drain3_clusters_kept"] <= MAX_DRAIN3_CLUSTERS
    assert bounded["truncated_to_8kb_cap"] is True
    assert middleware.calls_intercepted == 1
    assert middleware.payloads_truncated == 1


def test_alert_storm_concurrency_50_150_250_refactor_receipt(tmp_path: Path) -> None:
    """Run 50 / 150 / 250 concurrent alert storm sweep and verify latency, stall, token, and cost gains."""
    out_file = tmp_path / "pydantic_fastmcp_storm_receipt.json"
    receipt = run_storm_refactor_benchmark(seed=42, output_path=out_file, tiers=(50, 150, 250))

    assert out_file.exists()
    assert receipt["local_replay_cost_usd"] == 0.0
    assert receipt["refactored_architecture"]["openai_v2_default_wire_api"] == "responses_api"

    sweeps = receipt["concurrency_sweeps"]
    assert [s["concurrent_alerts"] for s in sweeps] == [50, 150, 250]

    for row in sweeps:
        leg = row["legacy"]
        ref = row["refactored"]
        deltas = row["deltas"]

        # Hard 8 KB tool payload cap & schema integrity
        assert ref["tool_payload_bytes_per_alert"] <= MAX_TOOL_PAYLOAD_BYTES
        assert ref["schema_validation_pass_pct"] == 100.0
        assert leg["schema_validation_pass_pct"] < 100.0

        # Pooled httpx.AsyncClient opens dramatically fewer sockets than unpooled urllib
        assert ref["tcp_connections_opened"] < leg["tcp_connections_opened"]

        # Eliminates asyncio event-loop starvation & speeds up arrival-to-verdict p95 latency
        assert ref["max_event_loop_stall_ms"] < leg["max_event_loop_stall_ms"]
        assert ref["max_event_loop_stall_ms"] < 150.0
        assert ref["p95_triage_latency_ms"] < leg["p95_triage_latency_ms"]
        assert deltas["p95_latency_speedup_x"] >= 5.0

        # Massive storm token & cost savings
        assert deltas["total_storm_token_reduction_pct"] >= 99.0
        assert deltas["cost_reduction_sonnet_x"] >= 100.0
