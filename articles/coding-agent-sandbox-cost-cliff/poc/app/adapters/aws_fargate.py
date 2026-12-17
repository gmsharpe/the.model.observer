"""AWS ECS Fargate sandbox adapter (Public-Subnet Zero-NAT Per-Task vs. 1-Task Always-Warm Pool)."""

from __future__ import annotations

from typing import Any

from app.adapters.base import DiffPayload, ExecReceipt, HmacHttpSandboxClient, SandboxBackend


class AwsFargateSandboxBackend(SandboxBackend):
    """Connects to an ephemeral non-root ECS Fargate sandbox task over HMAC-SHA256 HTTP."""

    name = "aws_fargate"

    # Official AWS Fargate us-west-2 Linux x86 list rates
    VCPU_HOUR_USD = 0.04048
    GB_HOUR_USD = 0.004445
    MIN_BILLED_DURATION_SEC = 60.0
    ENI_BOOT_OVERHEAD_SEC = 18.2  # Measured ENI attach + task boot overhead on per-run ecs:RunTask
    TYPICAL_PER_TASK_COLD_START_MS = 18200.0
    AVOIDED_MANAGED_NAT_GATEWAY_MONTHLY_USD = 32.85

    def __init__(self, endpoint_url: str, hmac_secret: str) -> None:
        self._http = HmacHttpSandboxClient(base_url=endpoint_url, hmac_secret=hmac_secret)

    async def init_session(self, session_id: str, task_id: str) -> float:
        resp = await self._http.post_signed(f"/v1/sandbox/{session_id}/init", {"task_id": task_id})
        resp.raise_for_status()
        return float(resp.json().get("cold_start_ms", self.TYPICAL_PER_TASK_COLD_START_MS))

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
    def model_monthly_cost_per_task(
        cls,
        runs_per_month: int,
        wall_sec: float,
        vcpu: float = 1.0,
        memory_gb: float = 2.0,
    ) -> dict[str, Any]:
        hourly_rate = vcpu * cls.VCPU_HOUR_USD + memory_gb * cls.GB_HOUR_USD
        sec_rate = hourly_rate / 3600.0
        billed_sec = max(cls.MIN_BILLED_DURATION_SEC, wall_sec + cls.ENI_BOOT_OVERHEAD_SEC)
        marginal_per_run = billed_sec * sec_rate
        return {
            "monthly_floor_usd": 0.0,
            "marginal_per_run_usd": round(marginal_per_run, 6),
            "total_monthly_usd": round(runs_per_month * marginal_per_run, 2),
            "p50_cold_start_ms": cls.TYPICAL_PER_TASK_COLD_START_MS,
            "avoided_nat_gateway_trap_usd": cls.AVOIDED_MANAGED_NAT_GATEWAY_MONTHLY_USD,
        }

    @classmethod
    def model_monthly_cost_warm_pool(
        cls,
        runs_per_month: int,
        wall_sec: float,
        vcpu: float = 1.0,
        memory_gb: float = 2.0,
    ) -> dict[str, Any]:
        hourly_rate = vcpu * cls.VCPU_HOUR_USD + memory_gb * cls.GB_HOUR_USD
        base_1_task_monthly = 730.0 * hourly_rate  # $36.04/mo for 1 vCPU + 2 GB 24/7 standby
        # 1 warm task running serially at ~70% max duty cycle handles ~13,140 140s runs/month before elastic overflow
        single_task_capacity_runs = int((730.0 * 3600.0 * 0.70) / max(1.0, wall_sec))
        overflow_runs = max(0, runs_per_month - single_task_capacity_runs)
        overflow_cost = overflow_runs * ((wall_sec + cls.ENI_BOOT_OVERHEAD_SEC) * (hourly_rate / 3600.0))
        total = base_1_task_monthly + overflow_cost
        return {
            "monthly_floor_usd": round(base_1_task_monthly, 2),
            "single_task_serial_capacity_runs": single_task_capacity_runs,
            "total_monthly_usd": round(total, 2),
            "p50_cold_start_ms": 45.0,
        }
