"""Local isolated sandbox adapter communicating over the real HMAC-SHA256 FastAPI bridge."""

from __future__ import annotations

from pathlib import Path

import httpx

from app.adapters.base import DiffPayload, ExecReceipt, HmacHttpSandboxClient, SandboxBackend
from app.sandbox_server import create_sandbox_app


class LocalIsolatedSandboxBackend(SandboxBackend):
    """Executes every sandbox action over the HMAC-SHA256 authenticated FastAPI bridge."""

    name = "local_isolated"

    def __init__(
        self,
        hmac_secret: str,
        workspace_root: Path | None = None,
        fixture_catalog: Path | None = None,
    ) -> None:
        self._app = create_sandbox_app(
            hmac_secret=hmac_secret,
            workspace_root=workspace_root,
            fixture_catalog=fixture_catalog,
        )
        transport = httpx.ASGITransport(app=self._app)
        self._http = HmacHttpSandboxClient(
            base_url="http://sandbox.local",
            hmac_secret=hmac_secret,
            transport=transport,
        )

    async def init_session(self, session_id: str, task_id: str) -> float:
        resp = await self._http.post_signed(f"/v1/sandbox/{session_id}/init", {"task_id": task_id})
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
        resp = await self._http.post_signed(
            f"/v1/sandbox/{session_id}/exec",
            {
                "tool": tool,
                "command": command,
                "path": path,
                "content": content,
                "timeout_sec": timeout_sec,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        return ExecReceipt(
            exit_code=int(data["exit_code"]),
            stdout=str(data["stdout"]),
            stderr=str(data["stderr"]),
            wall_ms=float(data["wall_ms"]),
            active_cpu_ms=float(data["active_cpu_ms"]),
            resident_mb=float(data["resident_mb"]),
            cold_start_ms=float(data.get("cold_start_ms", 0.0)),
        )

    async def extract_diff(self, session_id: str, destroy_after: bool = False) -> DiffPayload:
        headers = {"X-Sandbox-Destroy-After-Diff": "true"} if destroy_after else None
        resp = await self._http.post_signed(f"/v1/sandbox/{session_id}/diff", {}, extra_headers=headers)
        resp.raise_for_status()
        data = resp.json()
        if destroy_after:
            await self.destroy_session(session_id)
        return DiffPayload(
            session_id=session_id,
            unified_diff=str(data["unified_diff"]),
            diff_bytes=int(data["diff_bytes"]),
            workspace_inventory=dict(data.get("workspace_inventory", {})),
        )

    async def destroy_session(self, session_id: str) -> None:
        resp = await self._http.post_signed(f"/v1/sandbox/{session_id}/destroy", {})
        resp.raise_for_status()

    async def aclose(self) -> None:
        await self._http.aclose()
