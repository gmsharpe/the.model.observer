#!/usr/bin/env python3
"""FastMCP-compatible MCP Apps (`ui://`) and declarative JSON UI payload emitter.

Produces spec-aligned `text/html;profile=mcp-app` HTML bundles, `_meta.ui` capability
envelopes, declarative JSON catalog trees (`prefab-ui` / A2UI style), and compact
hardcoded React tool-invocation payloads so the benchmark measures genuine serialized
SSE and JSON-RPC wire overhead across all three UI rendering configurations.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import html
import json
from pathlib import Path
from typing import Any

# Check optional live FastMCP SDK availability without breaking $0.00 stdlib replay.
try:
    import fastmcp  # type: ignore  # noqa: F401

    FASTMCP_AVAILABLE = True
except ImportError:
    FASTMCP_AVAILABLE = False

MCP_APP_MIME_TYPE = "text/html;profile=mcp-app"
DEFAULT_TRACE_PATH = Path(__file__).resolve().parents[1] / "data" / "rag_5turn_trace.json"


@dataclass(frozen=True)
class MCPUIResource:
    """Represents a single `ui://` interactive HTML resource emitted by an MCP server.

    Encapsulates the canonical URI, MIME type, self-contained HTML widget document,
    and declarative `_meta.ui.csp` allowlist required by `@mcp-ui/client` `<AppRenderer />`.
    """

    uri: str
    mime_type: str
    html_document: str
    csp: dict[str, list[str]] = field(default_factory=dict)

    def to_rpc_dict(self) -> dict[str, Any]:
        """Serialize the resource into an MCP `resources/read` JSON-RPC content block.

        Args:
            None.

        Returns:
            Dictionary matching the MCP Apps `resources/read` payload shape with
            `_meta.ui.csp` attached for host default-deny enforcement.
        """
        return {
            "uri": self.uri,
            "mimeType": self.mime_type,
            "text": self.html_document,
            "_meta": {
                "ui": {
                    "csp": self.csp,
                }
            },
        }


class FastMCPUIEmitter:
    """Deterministic Python FastMCP/MCP-Apps emitter for all three UI rendering configurations.

    Emits apples-to-apples SSE/JSON-RPC envelopes for:
    1. `hardcoded_react_renderers`: Compact tool-result JSON consumed by host-compiled React 19.
    2. `declarative_json_catalog`: Host-validated declarative JSON UI tree (`prefab-ui` / A2UI).
    3. `mcp_apps_ui_iframe`: Full `text/html;profile=mcp-app` `ui://` resource + JSON-RPC bridge.
    """

    def __init__(self, trace_path: Path | None = None) -> None:
        """Load the deterministic trace registry used to construct widget resources.

        Args:
            trace_path: Optional override path to `rag_5turn_trace.json`.

        Returns:
            None.
        """
        self.trace_path = trace_path or DEFAULT_TRACE_PATH
        self.trace = json.loads(self.trace_path.read_text(encoding="utf-8"))
        self.tool_registry: dict[str, dict[str, Any]] = {
            t["name"]: t for t in self.trace["tool_registry"]
        }

    def build_ui_resource(self, tool_name: str, payload: dict[str, Any]) -> MCPUIResource:
        """Render a self-contained `text/html;profile=mcp-app` widget for a tool result.

        Args:
            tool_name: Registered tool name from `tool_registry` (e.g., `retrieve_corpus_citations`).
            payload: Structured tool output embedded into the sandboxed widget bootstrap.

        Returns:
            An `MCPUIResource` carrying the `ui://` URI, HTML/JS guest bridge, and `_meta.ui.csp`.
        """
        spec = self.tool_registry[tool_name]
        meta_ui = spec.get("meta_ui", {})
        uri = str(meta_ui.get("resourceUri", f"ui://rag-studio/{tool_name}"))
        csp = meta_ui.get(
            "csp",
            {"connectDomains": [], "resourceDomains": [], "frameDomains": []},
        )
        safe_title = html.escape(tool_name.replace("_", " ").title())
        # Serialize payload safely so guest HTML boots deterministically inside sandboxed srcdoc.
        encoded_payload = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")

        html_doc = (
            "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'/>"
            f"<title>{safe_title}</title>"
            "<style>"
            "body{font-family:system-ui,sans-serif;margin:0;padding:12px;background:#fff;color:#0f172a;}"
            ".card{border:1px solid #cbd5e1;border-radius:10px;padding:12px;background:#f8fafc;}"
            ".hdr{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;}"
            ".pill{font:600 11px monospace;background:#0d9488;color:#fff;padding:2px 8px;border-radius:99px;}"
            "pre{font:12px monospace;background:#0f172a;color:#e2e8f0;padding:10px;border-radius:8px;overflow:auto;}"
            "</style></head><body>"
            f"<div class='card' data-mcp-app='{html.escape(uri)}'>"
            f"<div class='hdr'><strong>{safe_title}</strong><span class='pill'>mcp-app</span></div>"
            "<div id='app-root'>Hydrating...</div>"
            "</div>"
            "<script>"
            f"const INITIAL_STATE={encoded_payload};"
            # Minimal ext-apps JSON-RPC postMessage ready handshake used by host <AppRenderer />.
            "const root=document.getElementById('app-root');"
            "root.innerHTML='<pre>'+JSON.stringify(INITIAL_STATE,null,2)+'</pre>';"
            "window.parent.postMessage({jsonrpc:'2.0',method:'ui/notifications/initialized',"
            f"params:{{resourceUri:'{uri}',height:document.body.scrollHeight}}}},'*');"
            "</script></body></html>"
        )
        return MCPUIResource(
            uri=uri,
            mime_type=MCP_APP_MIME_TYPE,
            html_document=html_doc,
            csp=csp,
        )

    def build_declarative_catalog_tree(self, tool_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Build a declarative JSON component tree (`prefab-ui` / A2UI pattern) for host React rendering.

        Args:
            tool_name: Registered tool name identifying the widget family.
            payload: Raw structured data returned by the tool call.

        Returns:
            Schema-versioned JSON component descriptor validated against the host component registry.
        """
        children: list[dict[str, Any]] = []
        if "citations" in payload:
            for cit in payload["citations"]:
                children.append(
                    {
                        "component": "CitationRow",
                        "props": {
                            "id": cit["id"],
                            "title": cit["title"],
                            "score": cit["score"],
                            "snippet": cit["snippet"],
                        },
                    }
                )
        elif "series" in payload:
            children.append(
                {
                    "component": "MetricBarChart",
                    "props": {
                        "metric": payload.get("metric", "latency"),
                        "series": payload["series"],
                    },
                }
            )
        elif "rows" in payload:
            children.append(
                {
                    "component": "PolicyTable",
                    "props": {
                        "context": payload.get("host_context", "default"),
                        "rows": payload["rows"],
                    },
                }
            )
        else:
            children.append({"component": "KeyValueCard", "props": {"data": payload}})

        return {
            "catalogVersion": "prefab-ui/1.0",
            "surface": "inline-card",
            "title": tool_name.replace("_", " ").title(),
            "actions": [
                {"id": "copy", "label": "Copy JSON"},
                {"id": "expand", "label": "Inspect Details"},
            ],
            "children": children,
        }

    def _encode_mcp_app_frames(self, event: dict[str, Any]) -> int:
        """Serialize MCP Apps JSON-RPC frames and `ui://` HTML bundle to UTF-8 bytes.

        Args:
            event: Single trace event dictionary from `data/rag_5turn_trace.json`.

        Returns:
            Exact UTF-8 byte count across emitted SSE `data: ...\\n\\n` frames.
        """
        method, tool_name = event["method"], event["tool_name"]
        if method == "tools/result":
            # Every settled MCP App ships both a text fallback and full ui:// HTML + CSP.
            res = self.build_ui_resource(tool_name, event.get("payload", {}))
            rpc_result = {
                "jsonrpc": "2.0", "method": "tools/result",
                "params": {
                    "toolCallId": event["tool_call_id"], "toolName": tool_name,
                    "content": [{"type": "text", "text": json.dumps(event.get("payload", {}), separators=(",", ":"))}],
                    "_meta": {"ui": {"resourceUri": res.uri, "csp": res.csp}},
                },
            }
            rpc_resource = {
                "jsonrpc": "2.0", "method": "resources/read",
                "result": {"contents": [res.to_rpc_dict()]},
            }
            frame_a = f"data: {json.dumps(rpc_result, separators=(',', ':'))}\n\n".encode("utf-8")
            frame_b = f"data: {json.dumps(rpc_resource, separators=(',', ':'))}\n\n".encode("utf-8")
            return len(frame_a) + len(frame_b)

        # Partial argument deltas stream lightweight JSON-RPC notifications before settlement.
        rpc_notif = {
            "jsonrpc": "2.0", "method": method,
            "params": {
                "toolCallId": event["tool_call_id"], "toolName": tool_name,
                "resourceUri": event.get("resource_uri"),
                "arguments": event.get("partial_args", event.get("payload", {})),
            },
        }
        return len(f"data: {json.dumps(rpc_notif, separators=(',', ':'))}\n\n".encode("utf-8"))

    def emit_sse_event_bytes(self, event: dict[str, Any], configuration: str) -> int:
        """Compute exact UTF-8 SSE wire bytes emitted for a single trace event under one configuration.

        Args:
            event: Single trace event dictionary from `rag_5turn_trace.json`.
            configuration: One of `hardcoded_react_renderers`, `declarative_json_catalog`,
                or `mcp_apps_ui_iframe`.

        Returns:
            Exact byte length of the serialized SSE `data: ...\\n\\n` frame(s) transferred over HTTP.
        """
        method = event["method"]
        tool_name = event["tool_name"]

        if configuration == "hardcoded_react_renderers":
            # AI SDK useChat streams compact tool-input-delta or tool-result JSON parts directly.
            envelope = {
                "type": "tool-input-delta" if method == "ui/notifications/tool-input-partial" else "tool-result",
                "toolCallId": event["tool_call_id"],
                "toolName": tool_name,
                "data": event.get("partial_args", event.get("payload", {})),
            }
            return len(f"data: {json.dumps(envelope, separators=(',', ':'))}\n\n".encode("utf-8"))

        if configuration == "declarative_json_catalog":
            # Host receives structured component schema alongside tool status updates.
            if method == "tools/result":
                tree = self.build_declarative_catalog_tree(tool_name, event.get("payload", {}))
                envelope = {
                    "type": "declarative-ui-surface",
                    "toolCallId": event["tool_call_id"],
                    "toolName": tool_name,
                    "surfaceTree": tree,
                }
            else:
                envelope = {
                    "type": "declarative-ui-delta",
                    "toolCallId": event["tool_call_id"],
                    "toolName": tool_name,
                    "partial": event.get("partial_args", event.get("payload", {})),
                }
            return len(f"data: {json.dumps(envelope, separators=(',', ':'))}\n\n".encode("utf-8"))

        if configuration == "mcp_apps_ui_iframe":
            return self._encode_mcp_app_frames(event)

        raise ValueError(f"Unknown configuration: {configuration}")

    def summarize_payload_overhead(self) -> dict[str, Any]:
        """Measure exact 5-turn SSE wire payload sizes across all three rendering configurations.

        Args:
            None.

        Returns:
            Dictionary mapping each configuration name to total 5-turn bytes, KB, and
            multiplier relative to `hardcoded_react_renderers`.
        """
        configs = [
            "hardcoded_react_renderers",
            "declarative_json_catalog",
            "mcp_apps_ui_iframe",
        ]
        totals: dict[str, int] = {cfg: 0 for cfg in configs}
        event_count = 0
        for turn in self.trace["turns"]:
            for ev in turn["events"]:
                event_count += 1
                for cfg in configs:
                    totals[cfg] += self.emit_sse_event_bytes(ev, cfg)

        baseline = max(1, totals["hardcoded_react_renderers"])
        return {
            "fastmcp_sdk_detected": FASTMCP_AVAILABLE,
            "trace_events": event_count,
            "turns": len(self.trace["turns"]),
            "wire_bytes_5turn": totals,
            "wire_kb_5turn": {k: round(v / 1024.0, 2) for k, v in totals.items()},
            "wire_overhead_vs_hardcoded": {k: round(v / baseline, 2) for k, v in totals.items()},
        }


if __name__ == "__main__":
    emitter = FastMCPUIEmitter()
    print(json.dumps(emitter.summarize_payload_overhead(), indent=2))
