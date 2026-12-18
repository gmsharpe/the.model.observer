"""Local non-root Docker container adapter with instant named-pipe probe & isolated HMAC fallback."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

from app.adapters.base import DiffPayload, ExecReceipt, HmacHttpSandboxClient, SandboxBackend
from app.adapters.local_isolated import LocalIsolatedSandboxBackend


def is_docker_daemon_available() -> bool:
    """Fast non-blocking check avoiding 30s Docker CLI named-pipe hangs on Windows when Docker Desktop is stopped."""
    if os.name == "nt":
        return os.path.exists(r"\\.\pipe\docker_engine")
    sock = Path("/var/run/docker.sock")
    if sock.exists():
        return True
    try:
        res = subprocess.run(["docker", "info"], capture_output=True, timeout=2.0)
        return res.returncode == 0
    except Exception:  # noqa: BLE001
        return False


class LocalDockerSandboxBackend(SandboxBackend):
    """Runs hardened non-root (`10001:10001`, `--cap-drop=ALL`) Docker container or local HMAC isolated bridge."""

    name = "local_docker"

    def __init__(
        self,
        hmac_secret: str,
        image_tag: str = "poc-coding-agent-sandbox:latest",
        prefer_isolated_replay: bool = False,
    ) -> None:
        self.hmac_secret = hmac_secret
        self.image_tag = image_tag
        self._container_id: str | None = None
        self._http: HmacHttpSandboxClient | None = None
        self._fallback: LocalIsolatedSandboxBackend | None = None
        self.execution_substrate = "docker_engine"

        if prefer_isolated_replay or not is_docker_daemon_available():
            self.execution_substrate = "local_hmac_isolated_bridge"
            self._fallback = LocalIsolatedSandboxBackend(hmac_secret=hmac_secret)
        else:
            # Verify whether image is already built locally; if not, fall back cleanly in $0 mode
            inspect = subprocess.run(
                ["docker", "image", "inspect", self.image_tag],
                capture_output=True,
                timeout=3.0,
            )
            if inspect.returncode != 0:
                self.execution_substrate = "local_hmac_isolated_bridge"
                self._fallback = LocalIsolatedSandboxBackend(hmac_secret=hmac_secret)

    def _ensure_container(self) -> HmacHttpSandboxClient:
        if self._http is not None:
            return self._http
        run_proc = subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--rm",
                "--user",
                "10001:10001",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--memory=2048m",
                "--pids-limit=128",
                "--label",
                "project=medium-poc",
                "--label",
                "article=coding-agent-sandbox-idle-wait-costs",
                "--label",
                "ephemeral=true",
                "-e",
                f"SANDBOX_BRIDGE_HMAC_SECRET={self.hmac_secret}",
                "-p",
                "127.0.0.1::8080",
                self.image_tag,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        self._container_id = run_proc.stdout.strip()
        port_proc = subprocess.run(
            ["docker", "port", self._container_id, "8080/tcp"],
            capture_output=True,
            text=True,
            check=True,
        )
        host_port = port_proc.stdout.strip().splitlines()[0].rsplit(":", 1)[-1]
        self._http = HmacHttpSandboxClient(
            base_url=f"http://127.0.0.1:{host_port}",
            hmac_secret=self.hmac_secret,
        )
        return self._http

    async def init_session(self, session_id: str, task_id: str) -> float:
        if self._fallback is not None:
            return await self._fallback.init_session(session_id, task_id)
        client = self._ensure_container()
        resp = await client.post_signed(f"/v1/sandbox/{session_id}/init", {"task_id": task_id})
        resp.raise_for_status()
        return float(resp.json().get("cold_start_ms", 0.0))

    async def exec_tool(
        self,
        session_id: str,
        tool: str,
        command: str = "",
        path: str = "",
        content: str = "",
        timeout_sec: float = 30.0,
    ) -> ExecReceipt:
        if self._fallback is not None:
            return await self._fallback.exec_tool(session_id, tool, command, path, content, timeout_sec)
        client = self._ensure_container()
        resp = await client.post_signed(
            f"/v1/sandbox/{session_id}/exec",
            {"tool": tool, "command": command, "path": path, "content": content, "timeout_sec": timeout_sec},
        )
        resp.raise_for_status()
        d = resp.json()
        return ExecReceipt(
            exit_code=int(d["exit_code"]),
            stdout=str(d["stdout"]),
            stderr=str(d["stderr"]),
            wall_ms=float(d["wall_ms"]),
            active_cpu_ms=float(d["active_cpu_ms"]),
            resident_mb=float(d["resident_mb"]),
            cold_start_ms=float(d.get("cold_start_ms", 0.0)),
        )

    async def extract_diff(self, session_id: str, destroy_after: bool = False) -> DiffPayload:
        if self._fallback is not None:
            return await self._fallback.extract_diff(session_id, destroy_after=destroy_after)
        client = self._ensure_container()
        resp = await client.post_signed(f"/v1/sandbox/{session_id}/diff", {})
        resp.raise_for_status()
        d = resp.json()
        if destroy_after:
            await self.destroy_session(session_id)
        return DiffPayload(
            session_id=session_id,
            unified_diff=str(d["unified_diff"]),
            diff_bytes=int(d["diff_bytes"]),
            workspace_inventory=dict(d.get("workspace_inventory", {})),
        )

    async def destroy_session(self, session_id: str) -> None:
        if self._fallback is not None:
            await self._fallback.destroy_session(session_id)
            return
        if self._http is not None:
            await self._http.post_signed(f"/v1/sandbox/{session_id}/destroy", {})

    async def aclose(self) -> None:
        if self._fallback is not None:
            await self._fallback.aclose()
        if self._http is not None:
            await self._http.aclose()
        if self._container_id:
            subprocess.run(["docker", "rm", "-f", self._container_id], capture_output=True)
            self._container_id = None
