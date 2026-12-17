"""Uniform SandboxBackend interface and HMAC-SHA256 authenticated HTTP client."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
import json
import time
from typing import Any

import httpx

from app.crypto_utils import sign_sandbox_request


@dataclass
class ExecReceipt:
    exit_code: int
    stdout: str
    stderr: str
    wall_ms: float
    active_cpu_ms: float
    resident_mb: float
    cold_start_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DiffPayload:
    session_id: str
    unified_diff: str
    diff_bytes: int
    workspace_inventory: dict[str, dict[str, Any]] = field(default_factory=dict)


class HmacHttpSandboxClient:
    """Signs every Orchestrator -> Sandbox HTTP request with timestamped HMAC-SHA256."""

    def __init__(
        self,
        base_url: str,
        hmac_secret: str,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_sec: float = 60.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.hmac_secret = hmac_secret
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            transport=transport,
            timeout=timeout_sec,
        )

    async def post_signed(
        self,
        path: str,
        payload: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        timestamp_override: int | None = None,
    ) -> httpx.Response:
        body_bytes = json.dumps(payload or {}, separators=(",", ":")).encode("utf-8")
        ts = int(time.time()) if timestamp_override is None else int(timestamp_override)
        sig = sign_sandbox_request(
            secret=self.hmac_secret,
            timestamp=ts,
            method="POST",
            path=path,
            body_bytes=body_bytes,
        )
        headers = {
            "Content-Type": "application/json",
            "X-Sandbox-Timestamp": str(ts),
            "X-Sandbox-Signature": sig,
        }
        if extra_headers:
            headers.update(extra_headers)
        return await self._client.post(path, content=body_bytes, headers=headers)

    async def aclose(self) -> None:
        await self._client.aclose()


class SandboxBackend(ABC):
    """Abstract interface implemented by all 5 cloud/local sandbox execution targets."""

    name: str = "abstract"

    @abstractmethod
    async def init_session(self, session_id: str, task_id: str) -> float:
        """Provision an isolated untrusted workspace and return cold_start_ms."""

    @abstractmethod
    async def exec_tool(
        self,
        session_id: str,
        tool: str,
        command: str = "",
        path: str = "",
        content: str = "",
        timeout_sec: float = 30.0,
    ) -> ExecReceipt:
        """Execute a sandboxed tool/command inside the untrusted zone."""

    @abstractmethod
    async def extract_diff(self, session_id: str, destroy_after: bool = False) -> DiffPayload:
        """Pull sanitized unified diff and workspace SHA-256 inventory across the zone boundary."""

    @abstractmethod
    async def destroy_session(self, session_id: str) -> None:
        """Immediately tear down the session workspace / container instance."""

    async def aclose(self) -> None:
        return None
