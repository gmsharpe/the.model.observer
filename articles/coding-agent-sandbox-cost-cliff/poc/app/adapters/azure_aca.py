"""Azure Container Apps Consumption (`min_replicas = 0`) sandbox adapter & scale-to-zero cost model."""

from __future__ import annotations

from typing import Any

from app.adapters.base import DiffPayload, ExecReceipt, HmacHttpSandboxClient, SandboxBackend


class AzureAcaSandboxBackend(SandboxBackend):
    """Connects to scale-to-zero Azure Container Apps Consumption ingress over HMAC-SHA256 HTTPS."""

    name = "azure_aca"

    # Official Azure Container Apps Consumption plan list rates (excluding monthly free grant for scale parity)
    ACTIVE_VCPU_SEC_USD = 0.000024
    ACTIVE_GB_SEC_USD = 0.000003
    IDLE_COOLDOWN_VCPU_SEC_USD = 0.000003
    IDLE_COOLDOWN_GB_SEC_USD = 0.000003
    REQUESTS_PER_MILLION_USD = 0.40
    AMORTIZED_COOLDOWN_TAIL_SEC = 50.0  # 300s default scale-down cooldown amortized across ~6 runs/burst
    TYPICAL_COLD_START_P50_MS = 3400.0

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
        resp = await self._http.post_signed(f"/v1/sandbox/{session_id}/diff", {})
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
        resp = await self._http.post_signed(f"/v1/sandbox/{session_id}/destroy", {})
        resp.raise_for_status()

    async def aclose(self) -> None:
        await self._http.aclose()

    @classmethod
    def model_monthly_cost(
        cls,
        runs_per_month: int,
        wall_sec: float,
        vcpu: float = 1.0,
        memory_gb: float = 2.0,
        turns_per_run: int = 20,
    ) -> dict[str, Any]:
        active_compute = wall_sec * (vcpu * cls.ACTIVE_VCPU_SEC_USD + memory_gb * cls.ACTIVE_GB_SEC_USD)
        cooldown_tail = cls.AMORTIZED_COOLDOWN_TAIL_SEC * (
            vcpu * cls.IDLE_COOLDOWN_VCPU_SEC_USD + memory_gb * cls.IDLE_COOLDOWN_GB_SEC_USD
        )
        req_cost = ((turns_per_run + 2) / 1_000_000.0) * cls.REQUESTS_PER_MILLION_USD
        marginal_per_run = active_compute + cooldown_tail + req_cost
        return {
            "monthly_floor_usd": 0.0,
            "marginal_per_run_usd": round(marginal_per_run, 6),
            "per_run_active_session_usd": round(active_compute, 6),
            "per_run_cooldown_tail_usd": round(cooldown_tail, 6),
            "total_monthly_usd": round(runs_per_month * marginal_per_run, 2),
            "p50_cold_start_ms": cls.TYPICAL_COLD_START_P50_MS,
        }
