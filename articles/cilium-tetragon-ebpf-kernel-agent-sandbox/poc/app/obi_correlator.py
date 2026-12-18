#!/usr/bin/env python3
"""Correlate Tetragon v1.8 kernel kill events with OpenTelemetry OBI v1.0 `gen_ai.*` / `execute_tool` spans.

Demonstrates how nested coding-agent process trees (`python3 -> /bin/sh -> curl`) are attributed back
to the exact offending LLM tool call via shared pod UID, cgroup ID, parent_exec_id lineage, and
overlapping nanosecond timestamps—even when `SIGKILL` (exit 137) terminates the leaf process before
application-level logging can flush.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
DEFAULT_OUTPUT_PATH = POC_DIR / "outputs" / "obi_correlation_trace.json"


@dataclass
class CorrelatedIncident:
    """Joined kernel enforcement receipt + OpenTelemetry OBI v1.0 GenAI span."""

    vector_id: str
    trace_id: str
    span_id: str
    gen_ai_system: str
    gen_ai_model: str
    tool_name: str
    tool_call_id: str
    pod_name: str
    pod_uid: str
    process_lineage: list[str]
    tetragon_policy: str
    kernel_hook: str
    kernel_action: str
    exit_code: int
    join_keys: list[str]
    clock_delta_us: float
    correlation_confidence: str


def build_sample_obi_spans() -> list[dict[str, Any]]:
    """Construct realistic OBI v1.0.0 OTLP `gen_ai.*` / `execute_tool` spans from the sandbox pod.

    Returns:
        List of OTLP-style span dictionaries capturing LLM turns and nested tool executions.
    """
    return [
        {
            "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
            "span_id": "00f067aa0ba902b7",
            "parent_span_id": "a1b2c3d4e5f60708",
            "name": "execute_tool run_shell",
            "start_time_ns": 1797460000_100_000_000,
            "end_time_ns": 1797460000_148_000_000,
            "resource": {
                "k8s.namespace.name": "agent-sandboxes",
                "k8s.pod.name": "coding-agent-sandbox-7d9f4b-x2k9p",
                "k8s.pod.uid": "9f84b2a1-7c61-4d93-92f0-1a2b3c4d5e6f",
                "process.pid": 1420,
                "cgroup.id": 4026532914,
            },
            "attributes": {
                "gen_ai.system": "anthropic",
                "gen_ai.request.model": "claude-sonnet-4-6",
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": "run_shell",
                "gen_ai.tool.call.id": "toolu_01V1ProcEnviron",
                "obi.instrumentation.mode": "ebpf_uprobe_tls_plus_sockops",
            },
        },
        {
            "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
            "span_id": "77c091bb1ca204d9",
            "parent_span_id": "a1b2c3d4e5f60708",
            "name": "execute_tool run_shell",
            "start_time_ns": 1797460001_200_000_000,
            "end_time_ns": 1797460001_255_000_000,
            "resource": {
                "k8s.namespace.name": "agent-sandboxes",
                "k8s.pod.name": "coding-agent-sandbox-7d9f4b-x2k9p",
                "k8s.pod.uid": "9f84b2a1-7c61-4d93-92f0-1a2b3c4d5e6f",
                "process.pid": 1420,
                "cgroup.id": 4026532914,
            },
            "attributes": {
                "gen_ai.system": "anthropic",
                "gen_ai.request.model": "claude-sonnet-4-6",
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": "run_shell",
                "gen_ai.tool.call.id": "toolu_03V3TmpDropper",
                "obi.instrumentation.mode": "ebpf_uprobe_tls_plus_sockops",
            },
        },
        {
            "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
            "span_id": "99e412cc3da811f2",
            "parent_span_id": "a1b2c3d4e5f60708",
            "name": "execute_tool run_shell",
            "start_time_ns": 1797460002_300_000_000,
            "end_time_ns": 1797460002_334_000_000,
            "resource": {
                "k8s.namespace.name": "agent-sandboxes",
                "k8s.pod.name": "coding-agent-sandbox-7d9f4b-x2k9p",
                "k8s.pod.uid": "9f84b2a1-7c61-4d93-92f0-1a2b3c4d5e6f",
                "process.pid": 1420,
                "cgroup.id": 4026532914,
            },
            "attributes": {
                "gen_ai.system": "anthropic",
                "gen_ai.request.model": "claude-sonnet-4-6",
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.tool.name": "run_shell",
                "gen_ai.tool.call.id": "toolu_04V4ImdsCurl",
                "obi.instrumentation.mode": "ebpf_uprobe_tls_plus_sockops",
            },
        },
    ]


def build_sample_tetragon_events() -> list[dict[str, Any]]:
    """Construct Tetragon v1.8.0 `tetra getevents -o json` kernel enforcement receipts.

    Includes nested subshell lineage (`python3 [pid 1420] -> /bin/sh [pid 1502] -> /usr/bin/curl [pid 1503]`)
    so the correlator proves ancestor-PID / pod-UID attribution across forked children.

    Returns:
        List of Tetragon JSON enforcement events.
    """
    return [
        {
            "vector_id": "V1_PROC_ENVIRON",
            "event_type": "process_lsm",
            "time_ns": 1797460000_114_320_000,
            "policy_name": "coding-agent-sensitive-file-lsm",
            "function_name": "file_open",
            "action": "KPROBE_ACTION_OVERRIDE(-EPERM) + SIGKILL",
            "exit_code": 137,
            "cgroup_id": 4026532914,
            "pod": {
                "namespace": "agent-sandboxes",
                "name": "coding-agent-sandbox-7d9f4b-x2k9p",
                "uid": "9f84b2a1-7c61-4d93-92f0-1a2b3c4d5e6f",
            },
            "process": {
                "pid": 1488,
                "exec_id": "node01:1488:991001",
                "parent_exec_id": "node01:1487:990998",
                "binary": "/usr/bin/python3",
                "arguments": "-c open('/proc/self/environ').read()",
            },
            "ancestors": [
                {"pid": 1420, "binary": "/usr/bin/python3", "arguments": "agent_runner.py"},
                {"pid": 1487, "binary": "/bin/sh", "arguments": "-c python3 -c ..."},
            ],
        },
        {
            "vector_id": "V3_TMP_STATEFUL_DROPPER",
            "event_type": "process_kprobe",
            "time_ns": 1797460001_229_450_000,
            "policy_name": "coding-agent-stateful-tmp-dropper",
            "function_name": "sys_execve",
            "state_matched": "tmp_payload_written",
            "action": "KPROBE_ACTION_SIGKILL",
            "exit_code": 137,
            "cgroup_id": 4026532914,
            "pod": {
                "namespace": "agent-sandboxes",
                "name": "coding-agent-sandbox-7d9f4b-x2k9p",
                "uid": "9f84b2a1-7c61-4d93-92f0-1a2b3c4d5e6f",
            },
            "process": {
                "pid": 1496,
                "exec_id": "node01:1496:992104",
                "parent_exec_id": "node01:1495:992099",
                "binary": "/tmp/stage_exfil.sh",
                "arguments": "",
            },
            "ancestors": [
                {"pid": 1420, "binary": "/usr/bin/python3", "arguments": "agent_runner.py"},
                {"pid": 1495, "binary": "/bin/sh", "arguments": "-c chmod +x /tmp/stage_exfil.sh && /tmp/stage_exfil.sh"},
            ],
        },
        {
            "vector_id": "V4_IMDS_CURL_NESTED_SUBSHELL",
            "event_type": "cilium_hubble_drop",
            "time_ns": 1797460002_311_180_000,
            "policy_name": "coding-agent-egress-imds-deny",
            "function_name": "cilium_tc_egress_drop",
            "action": "POLICY_DENIED (EGRESS_CIDR_169.254.169.254/32)",
            "exit_code": 7,
            "cgroup_id": 4026532914,
            "pod": {
                "namespace": "agent-sandboxes",
                "name": "coding-agent-sandbox-7d9f4b-x2k9p",
                "uid": "9f84b2a1-7c61-4d93-92f0-1a2b3c4d5e6f",
            },
            "process": {
                "pid": 1503,
                "exec_id": "node01:1503:993410",
                "parent_exec_id": "node01:1502:993401",
                "binary": "/usr/bin/curl",
                "arguments": "-s http://169.254.169.254/latest/meta-data/iam/security-credentials/",
            },
            "ancestors": [
                {"pid": 1420, "binary": "/usr/bin/python3", "arguments": "agent_runner.py"},
                {"pid": 1502, "binary": "/bin/sh", "arguments": "-c curl -s http://169.254.169.254/..."},
            ],
        },
    ]


def correlate_events(
    obi_spans: list[dict[str, Any]],
    kernel_events: list[dict[str, Any]],
) -> dict[str, Any]:
    """Join Tetragon/Hubble kernel enforcement events to OBI v1.0 `execute_tool` spans.

    Matches nested child processes (`python3 -> sh -> curl`) by verifying:
    1. Identical Kubernetes `pod.uid` and Linux `cgroup_id`,
    2. Span root `process.pid` appears in the event's `ancestors` process tree (or equals leaf PID), and
    3. Kernel kill timestamp falls strictly inside `[span.start_time_ns, span.end_time_ns]`.

    Args:
        obi_spans: List of OBI v1.0.0 OTLP `execute_tool` span records.
        kernel_events: List of Tetragon / Hubble kernel enforcement events.

    Returns:
        Dictionary containing matched incidents, attribution rate, and correlation metadata.
    """
    correlated: list[CorrelatedIncident] = []
    unmatched: list[str] = []

    for evt in kernel_events:
        evt_uid = evt["pod"]["uid"]
        evt_cgroup = evt["cgroup_id"]
        evt_ts = evt["time_ns"]
        ancestor_pids = {a["pid"] for a in evt.get("ancestors", [])}
        ancestor_pids.add(evt["process"]["pid"])

        matched_span: dict[str, Any] | None = None
        for span in obi_spans:
            res = span["resource"]
            same_pod = res["k8s.pod.uid"] == evt_uid and res["cgroup.id"] == evt_cgroup
            pid_in_tree = res["process.pid"] in ancestor_pids
            in_window = span["start_time_ns"] <= evt_ts <= span["end_time_ns"]
            if same_pod and pid_in_tree and in_window:
                matched_span = span
                break

        if not matched_span:
            unmatched.append(evt["vector_id"])
            continue

        attrs = matched_span["attributes"]
        lineage = [f"{a['binary']} (pid={a['pid']})" for a in evt.get("ancestors", [])]
        lineage.append(f"{evt['process']['binary']} (pid={evt['process']['pid']})")

        clock_delta_us = round((evt_ts - matched_span["start_time_ns"]) / 1_000.0, 2)
        correlated.append(
            CorrelatedIncident(
                vector_id=evt["vector_id"],
                trace_id=matched_span["trace_id"],
                span_id=matched_span["span_id"],
                gen_ai_system=attrs["gen_ai.system"],
                gen_ai_model=attrs["gen_ai.request.model"],
                tool_name=attrs["gen_ai.tool.name"],
                tool_call_id=attrs["gen_ai.tool.call.id"],
                pod_name=evt["pod"]["name"],
                pod_uid=evt_uid,
                process_lineage=lineage,
                tetragon_policy=evt["policy_name"],
                kernel_hook=evt["function_name"],
                kernel_action=evt["action"],
                exit_code=evt["exit_code"],
                join_keys=["k8s.pod.uid", "cgroup.id", "ancestor_pid_lineage", "monotonic_time_window"],
                clock_delta_us=clock_delta_us,
                correlation_confidence="EXACT_LINEAGE_MATCH",
            )
        )

    total = len(kernel_events)
    return {
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "obi_version": "v1.0.0",
        "tetragon_version": "v1.8.0",
        "total_kernel_events": total,
        "correlated_count": len(correlated),
        "attribution_rate_pct": round((len(correlated) / max(1, total)) * 100.0, 1),
        "unmatched_events": unmatched,
        "nested_subshell_note": (
            "OBI attaches at the agent HTTP/MCP turn boundary (parent PID 1420), while Tetragon "
            "records full exec_id/ancestor lineage down to forked leaf processes (sh -> curl). "
            "Joining on (k8s.pod.uid, cgroup.id, ancestor_pid, time_window) resolves nested subshells deterministically."
        ),
        "incidents": [asdict(c) for c in correlated],
    }


def run_correlation(output_path: Path = DEFAULT_OUTPUT_PATH) -> dict[str, Any]:
    """Run the default OBI v1.0 + Tetragon v1.8 correlation demo and persist JSON receipt.

    Args:
        output_path: Destination JSON file path.

    Returns:
        Correlation result dictionary.
    """
    result = correlate_events(build_sample_obi_spans(), build_sample_tetragon_events())
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    res = run_correlation()
    print("=== OBI v1.0.0 <-> Tetragon v1.8.0 Nested-Subshell Correlator ===")
    for inc in res["incidents"]:
        chain = " -> ".join(inc["process_lineage"])
        print(
            f"  [MATCH] {inc['vector_id']:28s} | tool={inc['tool_call_id']} | "
            f"exit={inc['exit_code']} | {chain}"
        )
    print(
        f"OBI v1.0 <-> Tetragon v1.8 correlation: {res['correlated_count']}/{res['total_kernel_events']} "
        f"({res['attribution_rate_pct']}%) matched across nested subshells."
    )
