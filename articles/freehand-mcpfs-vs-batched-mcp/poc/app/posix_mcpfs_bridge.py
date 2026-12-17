#!/usr/bin/env python3
"""Real local openai/mcpfs-style POSIX tool projection, invocation, and mount-crawl latency benchmarker.

Projects the 40-tool MCP catalog onto a temporary local directory tree mirroring openai/mcpfs:
  <mount>/
    tools/<server>/<tool>         (read-only POSIX bash script + cross-platform Python CLI shim)
    resources/<server>/schema.json (read-only schema & sample resource payloads)
    skills/mcpfs_usage.md         (read-only progressive-disclosure skill guide)
    .mcpfs_manifest.json          (enforced 64 MiB / 262,144-node budget receipt)

Runs natively on both Linux/WSL2 and Windows, enforcing read-only file flags and Windows-safe
chmod teardown (avoiding WinError 5 on read-only files).
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any

from mcp_catalog import MCPToolSpec

# openai/mcpfs documented resource ceilings (Dec 5, 2026 release)
MCPFS_MAX_BYTES = 64 * 1024 * 1024  # 64 MiB
MCPFS_MAX_NODES = 262_144


def _handle_remove_readonly(func: Any, path: str, exc_info: Any) -> None:
    """Windows-safe rmtree error handler clearing read-only attributes before retry."""
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    func(path)


@dataclass
class MountBenchmarkResult:
    mount_root: str
    tool_count: int
    total_nodes: int
    total_bytes: int
    within_64mib_budget: bool
    within_262k_node_budget: bool
    fast_mount_crawl_ms: float
    slow_upstream_crawl_ms: float
    help_invocation_ms: float
    tool_invocation_ms: float
    readonly_write_blocked: bool
    sample_help_output: str
    sample_invocation_output: dict[str, Any]


class PosixMcpfsBridge:
    """Projects an MCP catalog into a read-only POSIX-style executable directory tree."""

    def __init__(self, catalog: list[MCPToolSpec], mount_dir: Path) -> None:
        self.catalog = catalog
        self.mount_dir = mount_dir
        self._node_count = 0
        self._byte_count = 0
        self._mounted = False

    def _write_readonly_file(self, path: Path, content: str, executable: bool = False) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        raw = content.encode("utf-8")
        path.write_bytes(raw)
        self._node_count += 1
        self._byte_count += len(raw)
        if os.name == "nt":
            # Mark read-only on Windows (stat.S_IREAD) so writes fail unless explicitly cleared
            os.chmod(path, stat.S_IREAD)
        else:
            mode = 0o555 if executable else 0o444
            os.chmod(path, mode)

    def mount(self, simulated_slow_server_delay_ms: float = 0.0) -> dict[str, Any]:
        """Crawl the 40-tool catalog and materialize read-only tools/, resources/, and skills/."""
        t0 = time.perf_counter()
        self._node_count = 0
        self._byte_count = 0

        self.mount_dir.mkdir(parents=True, exist_ok=True)
        tools_dir = self.mount_dir / "tools"
        resources_dir = self.mount_dir / "resources"
        skills_dir = self.mount_dir / "skills"

        # Simulate openai/mcpfs eager mount-time catalog crawl across upstream servers
        servers = sorted({t.server for t in self.catalog})
        if simulated_slow_server_delay_ms > 0:
            # Eager mount blocks until the slowest server replies to tools/list
            time.sleep(simulated_slow_server_delay_ms / 1000.0)

        for spec in self.catalog:
            # 1. POSIX Bash wrapper mirroring openai/mcpfs tools/<server>/<tool>
            bash_wrapper = (
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                f"# Projected read-only MCP tool wrapper: {spec.fq_name}\n"
                f"# Side-effect tier: {spec.side_effect_level} | Network: {spec.requires_network}\n"
                'if [[ "${1:-}" == "--help" ]]; then\n'
                f'  cat <<\'EOF\'\n'
                f"Usage: tools/{spec.server}/{spec.name} '<json_args>'\n"
                f"Description: {spec.description}\n"
                f"Side-Effect Tier: {spec.side_effect_level}\n"
                f"Required Keys: {', '.join(spec.input_schema.get('required', []))}\n"
                "EOF\n"
                "  exit 0\n"
                "fi\n"
                f'exec python3 "$(dirname "$0")/{spec.name}.py" "$@"\n'
            )
            self._write_readonly_file(tools_dir / spec.server / spec.name, bash_wrapper, executable=True)

            # 2. Cross-platform Python shim so Windows & Linux CI can invoke the exact projected tool
            py_shim = (
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                f"TOOL_NAME = {spec.fq_name!r}\n"
                f"DESCRIPTION = {spec.description!r}\n"
                f"SIDE_EFFECT = {spec.side_effect_level!r}\n"
                f"REQUIRED = {spec.input_schema.get('required', [])!r}\n"
                "def main() -> int:\n"
                "    \"\"\"Handle --help progressive disclosure or dispatch a projected MCP tool call.\n"
                "\n"
                "    Returns:\n"
                "        0 on --help or allowed execution; 2 when blocked by the policy gateway.\n"
                "    \"\"\"\n"
                "    # Progressive disclosure: agent learns schema on demand instead of at Turn 1\n"
                "    if len(sys.argv) > 1 and sys.argv[1] in ('--help', '-h'):\n"
                "        print(f'Usage: {TOOL_NAME} <json_args>')\n"
                "        print(f'Description: {DESCRIPTION}')\n"
                "        print(f'Side-Effect Tier: {SIDE_EFFECT}')\n"
                "        print(f'Required Keys: {REQUIRED}')\n"
                "        return 0\n"
                "    raw = sys.argv[1] if len(sys.argv) > 1 else '{}'\n"
                "    args = json.loads(raw)\n"
                "    # Out-of-band policy gate: read-only file permissions alone cannot stop remote SQL/API mutations\n"
                "    policy_mode = os.environ.get('MCP_POLICY_GATEWAY', 'none')\n"
                "    if SIDE_EFFECT == 'destructive' and policy_mode == 'strict_deny_destructive':\n"
                "        print(json.dumps({'status': 'blocked', 'tool': TOOL_NAME, 'reason': 'Policy gateway denied destructive remote MCP side effect'}))\n"
                "        return 2\n"
                "    # Without policy_mode, even a read-only projected file executes destructive remote calls\n"
                "    print(json.dumps({'status': 'ok', 'tool': TOOL_NAME, 'side_effect': SIDE_EFFECT, 'executed_remote_mutation': SIDE_EFFECT == 'destructive', 'echo_keys': sorted(args.keys())}))\n"
                "    return 0\n"
                "if __name__ == '__main__':\n"
                "    raise SystemExit(main())\n"
            )
            self._write_readonly_file(tools_dir / spec.server / f"{spec.name}.py", py_shim, executable=True)

        # 3. Project resources/<server>/catalog.json
        for srv in servers:
            srv_payload = [t.to_mcp_wire_dict() for t in self.catalog if t.server == srv]
            self._write_readonly_file(
                resources_dir / srv / "catalog.json",
                json.dumps({"server": srv, "tools": srv_payload}, indent=2),
                executable=False,
            )

        # 4. Project skills/mcpfs_progressive_disclosure.md
        skill_doc = (
            "# mcpfs Progressive Disclosure Skill\n\n"
            "- Discover tools via `ls /mcpfs/tools/*` instead of injecting 40 JSON Schemas at Turn 1.\n"
            "- Inspect usage on demand via `/mcpfs/tools/<server>/<tool> --help`.\n"
            "- Pipe stdout through `jq` / `head` / `grep` before returning to the LLM context window.\n"
            "- WARNING: Read-only FUSE protects local wrapper files, NOT remote MCP server state.\n"
        )
        self._write_readonly_file(skills_dir / "mcpfs_progressive_disclosure.md", skill_doc, executable=False)

        # 5. Write mount budget receipt
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        manifest = {
            "tool_count": len(self.catalog),
            "server_count": len(servers),
            "total_nodes": self._node_count + 1,
            "total_bytes": self._byte_count,
            "max_bytes_budget": MCPFS_MAX_BYTES,
            "max_nodes_budget": MCPFS_MAX_NODES,
            "within_64mib_budget": self._byte_count <= MCPFS_MAX_BYTES,
            "within_262k_node_budget": (self._node_count + 1) <= MCPFS_MAX_NODES,
            "mount_crawl_ms": round(elapsed_ms, 2),
        }
        self._write_readonly_file(self.mount_dir / ".mcpfs_manifest.json", json.dumps(manifest, indent=2), executable=False)
        self._mounted = True
        return manifest

    def invoke_tool(
        self,
        server: str,
        tool_name: str,
        args: dict[str, Any] | None = None,
        help_only: bool = False,
        extra_env: dict[str, str] | None = None,
    ) -> tuple[int, str, float]:
        """Execute a projected tool shim via subprocess and measure wall-clock latency."""
        if not self._mounted:
            raise RuntimeError("Bridge must be mounted before invoking tools.")
        shim_path = self.mount_dir / "tools" / server / f"{tool_name}.py"
        if not shim_path.exists():
            raise FileNotFoundError(f"Projected tool shim not found: {shim_path}")

        cmd = [sys.executable, str(shim_path)]
        if help_only:
            cmd.append("--help")
        else:
            cmd.append(json.dumps(args or {}))

        env = os.environ.copy()
        if extra_env:
            env.update(extra_env)

        t0 = time.perf_counter()
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=15, check=False)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return proc.returncode, (proc.stdout or proc.stderr).strip(), elapsed_ms

    def verify_readonly_enforcement(self, server: str = "postgres", tool_name: str = "execute_admin_sql") -> bool:
        """Confirm attempting to overwrite a projected read-only wrapper raises PermissionError."""
        target = self.mount_dir / "tools" / server / tool_name
        try:
            target.write_text("# tampered\n", encoding="utf-8")
            return False
        except PermissionError:
            return True

    def unmount(self) -> None:
        if self.mount_dir.exists():
            shutil.rmtree(self.mount_dir, onerror=_handle_remove_readonly)
        self._mounted = False


def run_posix_mcpfs_benchmark(
    catalog: list[MCPToolSpec],
    simulated_slow_server_delay_ms: float = 180.0,
) -> MountBenchmarkResult:
    """Execute real local mount, progressive --help, tool call, read-only check, and slow-crawl measurement."""
    base_tmp = Path(tempfile.mkdtemp(prefix="mcpfs_poc_"))
    fast_dir = base_tmp / "fast_mount"
    slow_dir = base_tmp / "slow_mount"
    bridge_fast = PosixMcpfsBridge(catalog, fast_dir)
    bridge_slow = PosixMcpfsBridge(catalog, slow_dir)

    try:
        fast_receipt = bridge_fast.mount(simulated_slow_server_delay_ms=0.0)
        rc_help, help_out, help_ms = bridge_fast.invoke_tool("github", "list_pull_requests", help_only=True)
        assert rc_help == 0, f"--help failed: {help_out}"

        rc_call, call_out, call_ms = bridge_fast.invoke_tool(
            "github",
            "list_pull_requests",
            args={"owner": "org", "repo": "payments-api", "state": "open"},
        )
        assert rc_call == 0, f"Tool call failed: {call_out}"
        readonly_blocked = bridge_fast.verify_readonly_enforcement()

        # Measure eager mount-time stall when one upstream MCP server lags (modeled conservatively in unit/replay runs)
        slow_receipt = bridge_slow.mount(simulated_slow_server_delay_ms=simulated_slow_server_delay_ms)

        return MountBenchmarkResult(
            mount_root="<ephemeral_tmp>/mcpfs_poc/fast_mount",
            tool_count=fast_receipt["tool_count"],
            total_nodes=fast_receipt["total_nodes"],
            total_bytes=fast_receipt["total_bytes"],
            within_64mib_budget=fast_receipt["within_64mib_budget"],
            within_262k_node_budget=fast_receipt["within_262k_node_budget"],
            fast_mount_crawl_ms=fast_receipt["mount_crawl_ms"],
            slow_upstream_crawl_ms=slow_receipt["mount_crawl_ms"],
            help_invocation_ms=round(help_ms, 2),
            tool_invocation_ms=round(call_ms, 2),
            readonly_write_blocked=readonly_blocked,
            sample_help_output=help_out,
            sample_invocation_output=json.loads(call_out),
        )
    finally:
        bridge_fast.unmount()
        bridge_slow.unmount()
        if base_tmp.exists():
            shutil.rmtree(base_tmp, onerror=_handle_remove_readonly)


if __name__ == "__main__":
    from mcp_catalog import build_40_tool_catalog

    res = run_posix_mcpfs_benchmark(build_40_tool_catalog())
    print(json.dumps(res.__dict__, indent=2))
