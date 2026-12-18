"""E2B Firecracker MicroVM benchmark adapter & continuous wall-clock billing curve."""

from __future__ import annotations

import os
import time
from typing import Any

from app.adapters.base import DiffPayload, ExecReceipt, SandboxBackend


class E2BMicroVMSandboxBackend(SandboxBackend):
    """Wraps E2B Firecracker MicroVM SDK for live cold-start measurement + Pro tier wall-clock economics."""

    name = "e2b"

    PRO_TIER_FLOOR_USD = 150.00
    HOURLY_1VCPU_2GB_USD = 0.165  # ~$0.00004583/sec continuous wall-clock while VM runs
    WALL_SEC_USD = HOURLY_1VCPU_2GB_USD / 3600.0
    TYPICAL_COLD_START_P50_MS = 165.0

    def __init__(self, api_key: str | None = None) -> None:
        self.api_key = api_key or os.environ.get("E2B_API_KEY", "")
        self._sandboxes: dict[str, Any] = {}

    async def init_session(self, session_id: str, task_id: str) -> float:
        if not self.api_key:
            raise RuntimeError("E2B_API_KEY not set for live E2B session; use --mode replay or set E2B_API_KEY")
        from e2b import Sandbox  # type: ignore[import-not-found]

        t0 = time.perf_counter()
        sbx = Sandbox(api_key=self.api_key, metadata={"article": "coding-agent-sandbox-idle-wait-costs", "task": task_id})
        self._sandboxes[session_id] = sbx
        return round((time.perf_counter() - t0) * 1000.0, 2)

    async def exec_tool(
        self,
        session_id: str,
        tool: str,
        command: str = "",
        path: str = "",
        content: str = "",
        timeout_sec: float = 30.0,
    ) -> ExecReceipt:
        sbx = self._sandboxes[session_id]
        t0 = time.perf_counter()
        if tool == "read_file":
            txt = sbx.files.read(f"/workspace/{path}")
            wall = round((time.perf_counter() - t0) * 1000.0, 2)
            return ExecReceipt(0, txt, "", wall, round(wall * 0.25, 2), 64.0)
        if tool == "write_file":
            sbx.files.write(f"/workspace/{path}", content)
            wall = round((time.perf_counter() - t0) * 1000.0, 2)
            return ExecReceipt(0, f"wrote {path}", "", wall, round(wall * 0.25, 2), 64.0)
        cmd = "pytest -q" if tool == "run_public_tests" else command
        proc = sbx.commands.run(cmd, cwd="/workspace", timeout=timeout_sec)
        wall = round((time.perf_counter() - t0) * 1000.0, 2)
        return ExecReceipt(int(proc.exit_code), proc.stdout, proc.stderr, wall, round(wall * 0.55, 2), 92.0)

    async def extract_diff(self, session_id: str, destroy_after: bool = True) -> DiffPayload:
        sbx = self._sandboxes[session_id]
        proc = sbx.commands.run("git add -N . && git diff --no-ext-diff HEAD", cwd="/workspace")
        diff_txt = proc.stdout
        if destroy_after:
            await self.destroy_session(session_id)
        return DiffPayload(session_id=session_id, unified_diff=diff_txt, diff_bytes=len(diff_txt.encode("utf-8")))

    async def destroy_session(self, session_id: str) -> None:
        sbx = self._sandboxes.pop(session_id, None)
        if sbx is not None:
            sbx.kill()

    @classmethod
    def model_monthly_cost(
        cls,
        runs_per_month: int,
        wall_sec: float,
    ) -> dict[str, Any]:
        # Wall-clock billing charges for 100% of session duration (including 75% LLM streaming wait)
        marginal_per_run = wall_sec * cls.WALL_SEC_USD
        usage_usd = runs_per_month * marginal_per_run
        total_with_pro_floor = max(cls.PRO_TIER_FLOOR_USD, usage_usd)
        return {
            "monthly_floor_usd": cls.PRO_TIER_FLOOR_USD,
            "marginal_per_run_usd": round(marginal_per_run, 6),
            "pure_usage_monthly_usd": round(usage_usd, 2),
            "total_monthly_usd": round(total_with_pro_floor, 2),
            "p50_cold_start_ms": cls.TYPICAL_COLD_START_P50_MS,
        }
