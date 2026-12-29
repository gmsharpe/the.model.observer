#!/usr/bin/env python3
"""AWS Lambda ARM64 Handler for FastMCP Code Mode vs. Standard MCP Catalog Benchmark.

Measures real Graviton2 ARM64 serverless cold-start, warm latency, and 1 ms billed
duration for serving a 50-tool standard MCP catalog vs. a 2-tool Code Mode meta-catalog.
Zero external dependencies (Python 3.12 stdlib only) for minimal Lambda zip packaging.
"""

from __future__ import annotations

import json
import time
from typing import Any


def _build_tool_catalog(num_tools: int) -> list[dict[str, Any]]:
    """Build deterministic MCP tool schemas matching the 50-tool enterprise estate."""
    tools = []
    for idx in range(num_tools):
        tools.append(
            {
                "name": f"enterprise_service_{idx:02d}_query",
                "description": (
                    f"Query structured operational records from service domain {idx:02d} "
                    "with pagination, tenant isolation, and strict schema validation."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "tenant_id": {"type": "string", "description": "Scoped tenant identifier"},
                        "filter_expr": {"type": "string", "description": "Read-only filter expression"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                    },
                    "required": ["tenant_id"],
                },
            }
        )
    return tools


CATALOG_50 = _build_tool_catalog(50)
CODEMODE_2 = [
    {
        "name": "search_tools",
        "description": "Search the tool estate by keyword and return matching signatures.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "execute_code",
        "description": "Execute sandboxed Python orchestration against discovered tools.",
        "inputSchema": {
            "type": "object",
            "properties": {"code": {"type": "string"}},
            "required": ["code"],
        },
    },
]


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Handle AWS Lambda Function URL HTTP requests for MCP catalog dispatch."""
    t0 = time.perf_counter()
    qs = event.get("queryStringParameters") or {}
    mode = str(qs.get("mode", "code_mode")).lower()

    if mode == "standard":
        payload_obj = {"mode": "standard_mcp", "tool_count": len(CATALOG_50), "tools": CATALOG_50}
    else:
        payload_obj = {
            "mode": "fastmcp_code_mode",
            "tool_count": len(CODEMODE_2),
            "tools": CODEMODE_2,
            "matched_preview": [t["name"] for t in CATALOG_50[:3]],
        }

    serialized = json.dumps(payload_obj)
    est_tokens = max(1, len(serialized) // 4)
    handler_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    return {
        "statusCode": 200,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(
            {
                "ok": True,
                "mode": payload_obj["mode"],
                "tool_count": payload_obj["tool_count"],
                "payload_bytes": len(serialized.encode("utf-8")),
                "approx_schema_tokens": est_tokens,
                "handler_ms": handler_ms,
                "request_id": getattr(context, "aws_request_id", "local"),
            }
        ),
    }
