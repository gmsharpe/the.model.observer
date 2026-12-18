#!/usr/bin/env python3
"""Product-Shape Capability Router & `componentize-py` C-Extension Wheel Inspector.

Implements Hubert Nakielski's two-axis Product-Shape isolation matrix
(*OS / Native Extension Requirements* x *Session Lifetime*) across 12 realistic AI agent
MCP tools, plus live local inspection of installed Python packages (`numpy`, `onnxruntime`,
`json`, `re`, `hashlib`) to produce deterministic receipts proving why native `.pyd`/`.so`
wheels force a Firecracker microVM fallback instead of `componentize-py`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import importlib.util
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ToolManifest:
    """Declarative capability & runtime requirement manifest for an MCP agent tool."""

    tool_id: str
    category: str
    language: str
    requires_posix_shell: bool
    requires_native_c_ext: bool
    session_lifetime: str  # "stateless_ms" | "stateful_minutes"
    sample_imports: tuple[str, ...]
    estimated_wasm_kb: int | None
    traffic_share_pct: float


AGENT_TOOL_CATALOG: list[ToolManifest] = [
    ToolManifest("json_schema_filter", "Data Transform", "Rust", False, False, "stateless_ms", (), 145, 18.0),
    ToolManifest("sql_read_query_builder", "Data Query", "Rust", False, False, "stateless_ms", (), 190, 14.0),
    ToolManifest("webhook_hmac_formatter", "API Connector", "Rust", False, False, "stateless_ms", (), 165, 11.0),
    ToolManifest("streaming_log_parser", "Observability", "TinyGo", False, False, "stateless_ms", (), 260, 10.0),
    ToolManifest("markdown_doc_chunker", "RAG Prep", "TinyGo", False, False, "stateless_ms", (), 240, 9.0),
    ToolManifest("pii_redaction_guard", "Security Guard", "Rust + wasi:nn", False, False, "stateless_ms", (), 210, 12.0),
    ToolManifest("pure_py_text_normalizer", "Text Cleanup", "Python (componentize-py)", False, False, "stateless_ms", ("json", "re", "hashlib"), 26500, 6.0),
    ToolManifest("pure_py_csv_validator", "Data Validation", "Python (componentize-py)", False, False, "stateless_ms", ("csv", "json"), 26800, 5.0),
    ToolManifest("numpy_matrix_pca", "Data Science", "Python (C-ext)", False, True, "stateful_minutes", ("numpy",), None, 5.0),
    ToolManifest("pandas_dataframe_pivot", "Analytics", "Python (C-ext)", False, True, "stateful_minutes", ("numpy", "pandas"), None, 4.0),
    ToolManifest("x509_native_crypto_signer", "Cryptography", "Python (C-ext)", False, True, "stateless_ms", ("cryptography",), None, 2.0),
    ToolManifest("git_pytest_code_patcher", "Coding Agent", "Bash / POSIX", True, True, "stateful_minutes", ("subprocess",), None, 4.0),
]


def inspect_python_wheel_native_binaries(package_name: str) -> dict[str, Any]:
    """Inspect a locally installed Python package for native `.pyd` / `.so` C-extension binaries.

    Why we inspect real installed wheels: `componentize-py` bundles pure-Python `.py` files
    with a WASI-compiled CPython runtime, but immediately fails when a tool imports host
    platform `.pyd` (Windows) or `.so` (Linux) C-extension shared libraries.

    Args:
        package_name: Top-level Python module/package name (e.g., `"numpy"`, `"json"`).

    Returns:
        Receipt detailing whether native shared binaries exist and whether `componentize-py`
        can package the dependency.
    """
    spec = importlib.util.find_spec(package_name)
    if spec is None:
        return {
            "package": package_name,
            "installed_locally": False,
            "native_binary_count": 0,
            "sample_native_binaries": [],
            "componentize_py_compatible": False,
            "reason": f"Package '{package_name}' not installed locally; requires platform wheel in Firecracker.",
        }

    native_bins: list[str] = []
    if spec.submodule_search_locations:
        pkg_root = Path(next(iter(spec.submodule_search_locations)))
        for ext in ("*.pyd", "*.so", "*.dll"):
            for p in pkg_root.rglob(ext):
                native_bins.append(str(p.relative_to(pkg_root)))
                if len(native_bins) >= 25:
                    break

    has_native = len(native_bins) > 0
    return {
        "package": package_name,
        "installed_locally": True,
        "native_binary_count": len(native_bins),
        "sample_native_binaries": sorted(native_bins)[:4],
        "componentize_py_compatible": not has_native,
        "reason": (
            f"BLOCKED for componentize-py: found {len(native_bins)}+ native host binaries "
            f"(e.g. {sorted(native_bins)[0]}) incompatible with wasm32-wasip2/p3."
            if has_native
            else "Pure Python / stdlib module compatible with componentize-py WASI bundling."
        ),
    }


def route_tool(manifest: ToolManifest) -> dict[str, Any]:
    """Route an MCP tool call onto WASI 0.3 or Firecracker using the 2-axis Product-Shape matrix.

    Args:
        manifest: Declarative tool capability manifest.

    Returns:
        Routing decision record with target tier, rationale, and expected startup class.
    """
    if manifest.requires_posix_shell or manifest.requires_native_c_ext or manifest.session_lifetime == "stateful_minutes":
        reasons: list[str] = []
        if manifest.requires_posix_shell:
            reasons.append("requires POSIX shell / subprocesses")
        if manifest.requires_native_c_ext:
            reasons.append("requires native C/Rust PyPI wheel (.so/.pyd)")
        if manifest.session_lifetime == "stateful_minutes":
            reasons.append("multi-minute stateful filesystem session")
        return {
            "tool_id": manifest.tool_id,
            "category": manifest.category,
            "language": manifest.language,
            "target_runtime": "firecracker_microvm_fallback",
            "traffic_share_pct": manifest.traffic_share_pct,
            "estimated_artifact_kb": manifest.estimated_wasm_kb,
            "expected_startup_band": "30-94 ms local KVM / 80-410 ms managed E2B",
            "rationale": "; ".join(reasons),
        }

    return {
        "tool_id": manifest.tool_id,
        "category": manifest.category,
        "language": manifest.language,
        "target_runtime": "wasi03_wasmtime_aot",
        "traffic_share_pct": manifest.traffic_share_pct,
        "estimated_artifact_kb": manifest.estimated_wasm_kb,
        "expected_startup_band": "<1 ms warm InstancePre / 0.1-1.5 ms AoT",
        "rationale": "Stateless WIT contract with zero ambient OS/C-extension requirements",
    }


def run_compatibility_and_routing_audit() -> dict[str, Any]:
    """Run the 12-tool Product-Shape routing audit plus live local wheel inspection."""
    decisions = [route_tool(m) for m in AGENT_TOOL_CATALOG]
    wasi_tools = [d for d in decisions if d["target_runtime"] == "wasi03_wasmtime_aot"]
    fc_tools = [d for d in decisions if d["target_runtime"] == "firecracker_microvm_fallback"]

    wheel_inspections = [
        inspect_python_wheel_native_binaries(pkg)
        for pkg in ("json", "re", "hashlib", "numpy", "onnxruntime")
    ]

    return {
        "summary": {
            "total_tools_audited": len(decisions),
            "routed_to_wasi03_count": len(wasi_tools),
            "routed_to_firecracker_count": len(fc_tools),
            "wasi03_traffic_share_pct": round(sum(d["traffic_share_pct"] for d in wasi_tools), 1),
            "firecracker_fallback_share_pct": round(sum(d["traffic_share_pct"] for d in fc_tools), 1),
            "rust_tinygo_median_artifact_kb": 190,
            "componentize_py_artifact_kb": 26500,
            "componentize_py_bloat_ratio_x": round(26500 / 190, 1),
        },
        "wheel_inspections": wheel_inspections,
        "routing_decisions": decisions,
        "catalog": [asdict(m) for m in AGENT_TOOL_CATALOG],
    }


if __name__ == "__main__":
    import json

    print(json.dumps(run_compatibility_and_routing_audit(), indent=2))
