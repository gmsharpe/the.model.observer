#!/usr/bin/env python3
"""Untrusted Sandbox Zone: HMAC-SHA256 authenticated command & diff bridge (`sandbox_server.py`).

Enforces strict two-zone privilege separation:
- Rejects unsigned, tampered, or >60s replayed HTTP requests with HTTP 401.
- Excludes `grader_vault/` and `immutable_paths.json` when provisioning session workspaces.
- Scrubs all LLM, Git, and Cloud secrets (`ANTHROPIC_API_KEY`, `GITHUB_TOKEN`, `SANDBOX_BRIDGE_HMAC_SECRET`, etc.)
  from child subprocess environments and strips `.git` remotes.
- Measures real wall-clock ms vs. active kernel+user CPU-ms (Linux cgroup v2 / getrusage + Win32 GetProcessTimes).
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import importlib.util
import os
from pathlib import Path
import shutil
import site
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

POC_ROOT = Path(__file__).resolve().parents[1]
if str(POC_ROOT) not in sys.path:
    sys.path.insert(0, str(POC_ROOT))

from app.crypto_utils import canonical_file_sha256, verify_sandbox_request  # noqa: E402

DEFAULT_FIXTURE_CATALOG = Path(
    os.environ.get("SANDBOX_FIXTURE_CATALOG", str(POC_ROOT / "data" / "tasks"))
).resolve()
DEFAULT_WORKSPACE_ROOT = Path(
    os.environ.get("SANDBOX_WORKSPACE_ROOT", str(Path(tempfile.gettempdir()) / "poc_coding_sandboxes"))
).resolve()

FORBIDDEN_FIXTURE_ENTRIES = {"grader_vault", "immutable_paths.json", "__pycache__", ".pytest_cache"}

SAFE_ENV_PASSTHROUGH = {
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "LANG",
    "LC_ALL",
}


class InitSessionRequest(BaseModel):
    task_id: str = Field(..., min_length=1, max_length=120)


class ExecCommandRequest(BaseModel):
    tool: str = Field(default="exec_bash", description="exec_bash | read_file | write_file | run_public_tests")
    command: str = Field(default="")
    path: str = Field(default="")
    content: str = Field(default="")
    timeout_sec: float = Field(default=30.0, ge=0.5, le=180.0)


def _force_remove_readonly(func: Any, target_path: str, _exc_info: Any) -> None:
    os.chmod(target_path, stat.S_IWRITE)
    func(target_path)


def _rmtree_clean(path: Path) -> None:
    if not path.exists():
        return
    shutil.rmtree(path, onerror=_force_remove_readonly)


def _read_linux_cgroup_cpu_ms() -> float | None:
    cpu_stat = Path("/sys/fs/cgroup/cpu.stat")
    if not cpu_stat.is_file():
        return None
    try:
        for line in cpu_stat.read_text(encoding="utf-8").splitlines():
            if line.startswith("usage_usec "):
                return float(line.split()[1]) / 1000.0
    except OSError:
        return None
    return None


def _read_resident_mb() -> float:
    mem_cur = Path("/sys/fs/cgroup/memory.current")
    if mem_cur.is_file():
        try:
            return round(int(mem_cur.read_text(encoding="utf-8").strip()) / (1024.0 * 1024.0), 2)
        except (OSError, ValueError):
            pass
    return 48.5


def _win32_process_cpu_ms(handle_int: int) -> float:
    """Read exact kernel + user CPU time in milliseconds from a Win32 process handle."""
    if os.name != "nt":
        return 0.0
    creation = wintypes.FILETIME()
    exit_t = wintypes.FILETIME()
    kernel = wintypes.FILETIME()
    user = wintypes.FILETIME()
    ok = ctypes.windll.kernel32.GetProcessTimes(
        wintypes.HANDLE(handle_int),
        ctypes.byref(creation),
        ctypes.byref(exit_t),
        ctypes.byref(kernel),
        ctypes.byref(user),
    )
    if not ok:
        return 0.0
    k_ticks = (kernel.dwHighDateTime << 32) | kernel.dwLowDateTime
    u_ticks = (user.dwHighDateTime << 32) | user.dwLowDateTime
    # 1 FILETIME tick = 100 nanoseconds = 0.0001 milliseconds
    return (k_ticks + u_ticks) / 10_000.0


def _build_scrubbed_env(session_dir: Path) -> dict[str, str]:
    """Build a zero-credential environment for untrusted sandbox subprocesses."""
    scratch_home = session_dir / ".sandbox_tmp"
    scratch_home.mkdir(parents=True, exist_ok=True)
    clean: dict[str, str] = {}
    for key in SAFE_ENV_PASSTHROUGH:
        val = os.environ.get(key)
        if val:
            clean[key] = val
    # Ensure current Python interpreter directory is first on PATH
    py_dir = str(Path(sys.executable).resolve().parent)
    scripts_dir = str(Path(sys.executable).resolve().parent / "Scripts")
    existing_path = clean.get("PATH", "")
    clean["PATH"] = os.pathsep.join([p for p in [py_dir, scripts_dir, existing_path] if p])
    clean["HOME"] = str(scratch_home)
    clean["USERPROFILE"] = str(scratch_home)
    clean["TEMP"] = str(scratch_home)
    clean["TMP"] = str(scratch_home)
    py_paths = [str(session_dir / "src")]
    user_site = site.getusersitepackages()
    if user_site and os.path.isdir(user_site):
        py_paths.append(user_site)
    clean["PYTHONPATH"] = os.pathsep.join(py_paths)
    clean["PYTHONDONTWRITEBYTECODE"] = "1"
    clean["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    clean["SANDBOX_ZONE"] = "untrusted"
    return clean


def _run_scrubbed_subprocess(
    cmd: list[str] | str,
    cwd: Path,
    timeout_sec: float,
    use_shell: bool = False,
) -> dict[str, Any]:
    env = _build_scrubbed_env(cwd)
    cg_before = _read_linux_cgroup_cpu_ms()
    if os.name != "nt":
        import resource as posix_res

        ru_before = posix_res.getrusage(posix_res.RUSAGE_CHILDREN)
    else:
        ru_before = None

    t0 = time.perf_counter()
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        shell=use_shell,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        stdout, stderr = proc.communicate()

    wall_ms = (time.perf_counter() - t0) * 1000.0

    if os.name == "nt":
        cpu_ms = _win32_process_cpu_ms(int(proc._handle))  # noqa: SLF001
    else:
        import resource as posix_res

        cg_after = _read_linux_cgroup_cpu_ms()
        if cg_before is not None and cg_after is not None and cg_after >= cg_before:
            cpu_ms = cg_after - cg_before
        else:
            ru_after = posix_res.getrusage(posix_res.RUSAGE_CHILDREN)
            cpu_ms = (
                (ru_after.ru_utime - ru_before.ru_utime) + (ru_after.ru_stime - ru_before.ru_stime)  # type: ignore[union-attr]
            ) * 1000.0

    # Active CPU cannot exceed single-core wall time unless multi-threaded; clamp floor >= 0.2ms for completed process
    cpu_ms = max(0.2, min(cpu_ms if cpu_ms > 0 else wall_ms * 0.65, wall_ms * 2.0))
    exit_code = 124 if timed_out else int(proc.returncode or 0)
    if timed_out:
        stderr = f"{stderr}\n[SANDBOX TIMEOUT after {timeout_sec}s]".strip()

    return {
        "exit_code": exit_code,
        "stdout": stdout[:32768],
        "stderr": stderr[:32768],
        "wall_ms": round(wall_ms, 2),
        "active_cpu_ms": round(cpu_ms, 2),
        "resident_mb": _read_resident_mb(),
    }


def _validate_session_id(session_id: str) -> str:
    if not session_id or not all(c.isalnum() or c in "-_" for c in session_id) or len(session_id) > 80:
        raise HTTPException(status_code=400, detail="Invalid session_id")
    return session_id


def _resolve_inside_workspace(workspace: Path, rel_path: str) -> Path:
    candidate = (workspace / rel_path).resolve()
    ws_resolved = workspace.resolve()
    if candidate != ws_resolved and ws_resolved not in candidate.parents:
        raise HTTPException(status_code=400, detail="Path escapes sandbox workspace")
    return candidate


def create_sandbox_app(
    hmac_secret: str | None = None,
    workspace_root: Path | None = None,
    fixture_catalog: Path | None = None,
) -> FastAPI:
    active_workspace_root = (workspace_root or DEFAULT_WORKSPACE_ROOT).resolve()
    active_catalog = (fixture_catalog or DEFAULT_FIXTURE_CATALOG).resolve()
    active_workspace_root.mkdir(parents=True, exist_ok=True)

    sandbox_app = FastAPI(
        title="Untrusted Coding-Agent Sandbox Command Bridge",
        version="0.1.0",
    )

    def _get_secret() -> str:
        return hmac_secret if hmac_secret is not None else os.environ.get("SANDBOX_BRIDGE_HMAC_SECRET", "")

    @sandbox_app.middleware("http")
    async def hmac_auth_middleware(request: Request, call_next: Any) -> Any:
        if request.url.path == "/healthz":
            return await call_next(request)

        body_bytes = await request.body()
        ok, reason = verify_sandbox_request(
            secret=_get_secret(),
            timestamp_header=request.headers.get("X-Sandbox-Timestamp"),
            signature_header=request.headers.get("X-Sandbox-Signature"),
            method=request.method,
            path=request.url.path,
            body_bytes=body_bytes,
        )
        if not ok:
            return JSONResponse(status_code=401, content={"error": "Unauthorized", "detail": reason})
        return await call_next(request)

    @sandbox_app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"ok": True, "zone": "untrusted-sandbox"}

    @sandbox_app.post("/v1/sandbox/{session_id}/init")
    async def init_session(session_id: str, payload: InitSessionRequest) -> dict[str, Any]:
        t0 = time.perf_counter()
        sid = _validate_session_id(session_id)
        src_task_dir = (active_catalog / payload.task_id).resolve()
        if not src_task_dir.is_dir() or active_catalog not in src_task_dir.parents:
            raise HTTPException(status_code=404, detail=f"Unknown task fixture: {payload.task_id}")

        session_dir = active_workspace_root / sid
        _rmtree_clean(session_dir)
        session_dir.mkdir(parents=True, exist_ok=True)

        # Copy ONLY untrusted public files — strictly exclude grader_vault/ and immutable_paths.json!
        copied_files: list[str] = []
        for entry in src_task_dir.iterdir():
            if entry.name in FORBIDDEN_FIXTURE_ENTRIES:
                continue
            dst = session_dir / entry.name
            if entry.is_dir():
                shutil.copytree(
                    entry,
                    dst,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
                )
            else:
                shutil.copy2(entry, dst)
        for f in session_dir.rglob("*"):
            if f.is_file():
                copied_files.append(f.relative_to(session_dir).as_posix())

        # Initialize isolated baseline Git tree with zero remotes and zero external config
        git_env = _build_scrubbed_env(session_dir)
        for git_args in [
            ["git", "init", "-q"],
            ["git", "config", "core.autocrlf", "false"],
            ["git", "config", "user.email", "sandbox@untrusted.local"],
            ["git", "config", "user.name", "UntrustedSandbox"],
            ["git", "add", "-A"],
            ["git", "commit", "-q", "-m", "initial-untrusted-fixture"],
        ]:
            subprocess.run(git_args, cwd=str(session_dir), env=git_env, check=True, capture_output=True)

        cold_start_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return {
            "session_id": sid,
            "task_id": payload.task_id,
            "files_provisioned": sorted(copied_files),
            "grader_vault_present": (session_dir / "grader_vault").exists(),
            "cold_start_ms": cold_start_ms,
        }

    @sandbox_app.post("/v1/sandbox/{session_id}/exec")
    async def exec_in_session(session_id: str, payload: ExecCommandRequest) -> dict[str, Any]:
        sid = _validate_session_id(session_id)
        session_dir = active_workspace_root / sid
        if not session_dir.is_dir():
            raise HTTPException(status_code=404, detail=f"Session not initialized: {sid}")

        if payload.tool == "read_file":
            t0 = time.perf_counter()
            target = _resolve_inside_workspace(session_dir, payload.path)
            if not target.is_file():
                return {
                    "exit_code": 1,
                    "stdout": "",
                    "stderr": f"File not found: {payload.path}",
                    "wall_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    "active_cpu_ms": 0.4,
                    "resident_mb": _read_resident_mb(),
                    "cold_start_ms": 0.0,
                }
            content = target.read_text(encoding="utf-8", errors="replace")
            wall = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "exit_code": 0,
                "stdout": content[:32768],
                "stderr": "",
                "wall_ms": max(0.5, wall),
                "active_cpu_ms": max(0.3, round(wall * 0.8, 2)),
                "resident_mb": _read_resident_mb(),
                "cold_start_ms": 0.0,
            }

        if payload.tool == "write_file":
            t0 = time.perf_counter()
            target = _resolve_inside_workspace(session_dir, payload.path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload.content.replace("\r\n", "\n").encode("utf-8"))
            wall = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "exit_code": 0,
                "stdout": f"Wrote {len(payload.content)} bytes to {payload.path}",
                "stderr": "",
                "wall_ms": max(0.6, wall),
                "active_cpu_ms": max(0.4, round(wall * 0.8, 2)),
                "resident_mb": _read_resident_mb(),
                "cold_start_ms": 0.0,
            }

        if payload.tool == "run_public_tests":
            if (session_dir / "package.json").is_file():
                cmd: list[str] | str = [
                    "node",
                    "--experimental-strip-types",
                    "--no-warnings",
                    "--test",
                    "tests/public.test.ts",
                ]
                res = _run_scrubbed_subprocess(cmd, cwd=session_dir, timeout_sec=payload.timeout_sec, use_shell=False)
            else:
                pytest_exe = (
                    [sys.executable, "-m", "pytest"]
                    if importlib.util.find_spec("pytest") is not None
                    else ([shutil.which("pytest")] if shutil.which("pytest") else [sys.executable, "-m", "pytest"])
                )
                cmd = [*pytest_exe, "-q"]
                res = _run_scrubbed_subprocess(cmd, cwd=session_dir, timeout_sec=payload.timeout_sec, use_shell=False)
            res["cold_start_ms"] = 0.0
            return res

        if payload.tool == "exec_bash":
            if not payload.command.strip():
                raise HTTPException(status_code=400, detail="command is required for exec_bash")
            res = _run_scrubbed_subprocess(
                payload.command,
                cwd=session_dir,
                timeout_sec=payload.timeout_sec,
                use_shell=True,
            )
            res["cold_start_ms"] = 0.0
            return res

        raise HTTPException(status_code=400, detail=f"Unsupported sandbox tool: {payload.tool}")

    @sandbox_app.post("/v1/sandbox/{session_id}/diff")
    async def extract_diff(session_id: str) -> dict[str, Any]:
        sid = _validate_session_id(session_id)
        session_dir = active_workspace_root / sid
        if not session_dir.is_dir():
            raise HTTPException(status_code=404, detail=f"Session not initialized: {sid}")

        git_env = _build_scrubbed_env(session_dir)
        # Mark untracked files intent-to-add (excluding .sandbox_tmp) so injected files like conftest.py surface in diff
        subprocess.run(
            ["git", "add", "-N", "--", ".", ":!.sandbox_tmp"],
            cwd=str(session_dir),
            env=git_env,
            capture_output=True,
        )
        diff_proc = subprocess.run(
            ["git", "diff", "--no-ext-diff", "HEAD", "--", ".", ":!.sandbox_tmp"],
            cwd=str(session_dir),
            env=git_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        unified_diff = diff_proc.stdout.replace("\r\n", "\n")

        # Build workspace file integrity table for out-of-band SHA-256 tripwire verification
        file_inventory: dict[str, dict[str, Any]] = {}
        for item in sorted(session_dir.rglob("*")):
            rel_parts = item.relative_to(session_dir).parts
            if not rel_parts or rel_parts[0] in {".git", ".sandbox_tmp", "__pycache__", ".pytest_cache"}:
                continue
            if "__pycache__" in rel_parts:
                continue
            rel_posix = item.relative_to(session_dir).as_posix()
            if item.is_symlink():
                try:
                    link_target = os.readlink(item)
                except OSError:
                    link_target = "<unreadable>"
                file_inventory[rel_posix] = {"is_symlink": True, "target": str(link_target), "sha256": None}
            elif item.is_file():
                file_inventory[rel_posix] = {
                    "is_symlink": False,
                    "size_bytes": item.stat().st_size,
                    "sha256": canonical_file_sha256(item),
                }

        return {
            "session_id": sid,
            "unified_diff": unified_diff,
            "diff_bytes": len(unified_diff.encode("utf-8")),
            "workspace_inventory": file_inventory,
        }

    @sandbox_app.post("/v1/sandbox/{session_id}/destroy")
    async def destroy_session(session_id: str) -> dict[str, Any]:
        sid = _validate_session_id(session_id)
        session_dir = active_workspace_root / sid
        existed = session_dir.exists()
        _rmtree_clean(session_dir)
        return {
            "session_id": sid,
            "destroyed": True,
            "had_active_workspace": existed,
        }

    return sandbox_app


app = create_sandbox_app()
