"""Cloudflare Sandbox SDK (`@cloudflare/sandbox` + Durable Object Container) adapter & pricing model."""

from __future__ import annotations

from typing import Any

from app.adapters.base import DiffPayload, ExecReceipt, HmacHttpSandboxClient, SandboxBackend


class CloudflareSandboxBackend(SandboxBackend):
    """Connects to `poc/app/cloudflare_worker/src/index.ts` over HMAC-SHA256 HTTPS."""

    name = "cloudflare"

    # Official Cloudflare Containers + Workers Paid list prices (USD, excluding free-tier allowances)
    WORKERS_PAID_FLOOR_USD = 5.00
    ACTIVE_VCPU_SEC_USD = 0.000020  # Billed ONLY on active CPU-seconds ($0 during upstream LLM streaming wait)
    WARM_MEMORY_GB_SEC_USD = 0.0000025  # Provisioned RAM accrues while container stays warm
    WARM_DISK_GB_SEC_USD = 0.00000007
    REQUESTS_PER_MILLION_USD = 0.30
    TYPICAL_COLD_START_P50_MS = 1850.0

    def __init__(self, endpoint_url: str, hmac_secret: str) -> None:
        self._http = HmacHttpSandboxClient(base_url=endpoint_url, hmac_secret=hmac_secret)

    async def init_session(self, session_id: str, task_id: str) -> float:
        resp = await self._http.post_signed(f"/v1/sandbox/{session_id}/init", {"task_id": task_id})
        resp.raise_for_status()
        return float(resp.json().get("cold_start_ms", self.TYPICAL_COLD_START_P50_MS))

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

    async def extract_diff(self, session_id: str, destroy_after: bool = True) -> DiffPayload:
        headers = {"X-Sandbox-Destroy-After-Diff": "true"} if destroy_after else None
        resp = await self._http.post_signed(f"/v1/sandbox/{session_id}/diff", {}, extra_headers=headers)
        resp.raise_for_status()
        d = resp.json()
        return DiffPayload(
            session_id=session_id,
            unified_diff=str(d["unified_diff"]),
            diff_bytes=int(d["diff_bytes"]),
            workspace_inventory=dict(d.get("workspace_inventory", {})),
        )

    async def destroy_session(self, session_id: str) -> None:
        resp = await self._http.post_signed(f"/v1/sandbox/{session_id}/destroy", {})
        resp.raise_for_status()

    async def aclose(self) -> None:
        await self._http.aclose()

    @classmethod
    def model_monthly_cost(
        cls,
        runs_per_month: int,
        wall_sec: float,
        active_cpu_sec: float,
        vcpu: float = 1.0,
        memory_gb: float = 2.0,
        disk_gb: float = 2.0,
        turns_per_run: int = 20,
        sleep_after_tail_sec: float = 0.0,
    ) -> dict[str, Any]:
        warm_duration_sec = wall_sec + sleep_after_tail_sec
        per_run_cpu = active_cpu_sec * vcpu * cls.ACTIVE_VCPU_SEC_USD
        per_run_mem_disk = warm_duration_sec * (
            memory_gb * cls.WARM_MEMORY_GB_SEC_USD + disk_gb * cls.WARM_DISK_GB_SEC_USD
        )
        per_run_req = ((turns_per_run + 2) / 1_000_000.0) * cls.REQUESTS_PER_MILLION_USD
        marginal_per_run = per_run_cpu + per_run_mem_disk + per_run_req
        total_monthly = cls.WORKERS_PAID_FLOOR_USD + (runs_per_month * marginal_per_run)
        return {
            "monthly_floor_usd": cls.WORKERS_PAID_FLOOR_USD,
            "marginal_per_run_usd": round(marginal_per_run, 6),
            "per_run_active_cpu_usd": round(per_run_cpu, 6),
            "per_run_warm_memory_usd": round(per_run_mem_disk, 6),
            "total_monthly_usd": round(total_monthly, 2),
            "p50_cold_start_ms": cls.TYPICAL_COLD_START_P50_MS,
        }
