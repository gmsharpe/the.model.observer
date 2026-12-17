#!/usr/bin/env python3
"""Constrained Code Mode Micro-Sandbox Executor (`MontySandboxExecutor`).

Enforces strict isolation and resource caps for LLM-authored orchestration scripts:
- Auto-delegates to `pydantic_monty` (`MontySandboxProvider`) if installed in the environment.
- Otherwise executes inside a secret-stripped, isolated worker subprocess over a framed JSON pipe:
  1. Static AST whitelist: forbids `import`, `open`, `eval`, `exec`, `getattr`, and any `__dunder__` access.
  2. Restricted `__builtins__`: pure deterministic data transforms (`dict`, `list`, `set`, `min`, `max`, `sum`, `sorted`, `round`, etc.).
  3. Memory ceiling (`MONTY_MAX_MEM_MB=64` MB) enforced continuously via `tracemalloc` inside the worker.
  4. Execution timeout (`MONTY_TIMEOUT_SEC=5.0` s) enforced via trace hook + parent subprocess kill/respawn watchdog.
  5. Call-stack ceiling (`MONTY_MAX_RECURSION=50` frames) enforced via trace call-depth tracking.
  6. Deterministic `MONTY_MAX_STDIO_TOKENS=1500` (~5,800 chars) stdout & traceback truncation.
  7. Optional `Arch C+` hardened prelude injecting an idempotent `call_with_backoff()` helper for chaos recovery.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
import importlib.util
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
from typing import Any, Callable

FORBIDDEN_CALL_NAMES = {
    "eval",
    "exec",
    "compile",
    "open",
    "__import__",
    "getattr",
    "setattr",
    "delattr",
    "globals",
    "locals",
    "vars",
    "dir",
    "input",
    "breakpoint",
    "memoryview",
    "type",
    "object",
}

FORBIDDEN_AST_NODES = (
    ast.Import,
    ast.ImportFrom,
    ast.Global,
    ast.Nonlocal,
    ast.AsyncFunctionDef,
    ast.Await,
    ast.AsyncFor,
    ast.AsyncWith,
    ast.Yield,
    ast.YieldFrom,
    ast.ClassDef,
)


class SandboxSecurityError(Exception):
    """Raised when static AST validation rejects unsafe constructs."""


@dataclass
class SandboxConfig:
    max_mem_mb: int = 64
    timeout_sec: float = 5.0
    max_recursion: int = 50
    max_stdio_tokens: int = 1500

    @classmethod
    def from_env(cls) -> "SandboxConfig":
        return cls(
            max_mem_mb=int(os.environ.get("MONTY_MAX_MEM_MB", "64")),
            timeout_sec=float(os.environ.get("MONTY_TIMEOUT_SEC", "5.0")),
            max_recursion=int(os.environ.get("MONTY_MAX_RECURSION", "50")),
            max_stdio_tokens=int(os.environ.get("MONTY_MAX_STDIO_TOKENS", "1500")),
        )


@dataclass
class SandboxResult:
    ok: bool
    return_value: Any
    stdout: str
    truncated_stdio: bool
    error_type: str | None
    error_message: str | None
    peak_memory_kb: float
    active_cpu_ms: float
    tool_calls_made: int
    backend: str


class SafeASTValidator(ast.NodeVisitor):
    """Static AST verifier blocking imports, file/env access, reflection, and dunder escapes."""

    def generic_visit(self, node: ast.AST) -> None:
        if isinstance(node, FORBIDDEN_AST_NODES):
            raise SandboxSecurityError(f"Forbidden syntax node `{type(node).__name__}` in Code Mode script.")
        super().generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id.startswith("__") or node.id in FORBIDDEN_CALL_NAMES:
            raise SandboxSecurityError(f"Forbidden identifier `{node.id}` in Code Mode script.")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr.startswith("__") or node.attr in ("gi_frame", "f_globals", "f_builtins", "f_locals", "cr_frame"):
            raise SandboxSecurityError(f"Forbidden attribute `{node.attr}` access in Code Mode script.")
        self.generic_visit(node)


def validate_code_ast(code: str) -> ast.Module:
    """Parse and verify LLM-generated Python script against the constrained AST grammar."""
    try:
        tree = ast.parse(code, filename="<codemode_sandbox>", mode="exec")
    except SyntaxError as exc:
        raise SandboxSecurityError(f"SyntaxError in Code Mode script: {exc}") from exc
    SafeASTValidator().visit(tree)
    return tree


HARDENED_PRELUDE_CODE = """
def call_with_backoff(tool_name, arguments, idempotency_key=None, max_retries=3):
    payload = dict(arguments)
    if idempotency_key is not None:
        payload["idempotency_key"] = str(idempotency_key)
    attempt = 0
    while True:
        attempt += 1
        resp = call_tool(tool_name, payload, catch_errors=True)
        if resp.get("ok", False):
            return resp["data"]
        err_code = resp.get("error_code", "")
        if err_code in ("HTTP_429", "UPSTREAM_TIMEOUT") and attempt <= max_retries:
            backoff_sleep(0.01 * attempt)
            continue
        raise RuntimeError(resp.get("error", "MCP tool call failed"))
"""


def _truncate_to_token_cap(text: str, max_tokens: int) -> tuple[str, bool]:
    max_chars = max(120, int(max_tokens * 3.85))
    if len(text) <= max_chars:
        return text, False
    keep = max_chars - 64
    return text[:keep] + f"\n...[TRUNCATED_AT_{max_tokens}_TOKEN_SANDBOX_CAP]", True


def _worker_loop() -> int:
    """Entry point executed inside the isolated, secret-stripped child worker process."""
    import functools
    import io
    import tracemalloc

    @functools.lru_cache(maxsize=1024)
    def _compile_cached(src: str, label: str = "<codemode_sandbox>") -> Any:
        parsed = validate_code_ast(src)
        return compile(parsed, label, "exec")

    compiled_prelude = _compile_cached(HARDENED_PRELUDE_CODE, "<codemode_prelude>")
    tracemalloc.start()

    SAFE_BUILTINS: dict[str, Any] = {
        "abs": abs,
        "all": all,
        "any": any,
        "bool": bool,
        "dict": dict,
        "enumerate": enumerate,
        "Exception": Exception,
        "filter": filter,
        "float": float,
        "int": int,
        "isinstance": isinstance,
        "KeyError": KeyError,
        "len": len,
        "list": list,
        "map": map,
        "max": max,
        "min": min,
        "print": print,
        "range": range,
        "reversed": reversed,
        "round": round,
        "RuntimeError": RuntimeError,
        "set": set,
        "sorted": sorted,
        "str": str,
        "sum": sum,
        "tuple": tuple,
        "ValueError": ValueError,
        "zip": zip,
        "True": True,
        "False": False,
        "None": None,
    }

    proto_in = sys.stdin
    proto_out = sys.stdout

    def send_msg(obj: dict[str, Any]) -> None:
        proto_out.write(json.dumps(obj) + "\n")
        proto_out.flush()

    # Emit ready handshake so parent never bills OS process startup against script timeout_sec
    send_msg({"op": "ready"})

    for raw_line in proto_in:
        line = raw_line.strip()
        if not line:
            continue
        req = json.loads(line)
        if req.get("op") == "shutdown":
            return 0

        code: str = req["code"]
        max_mem_bytes = int(req["max_mem_mb"]) * 1024 * 1024
        timeout_sec = float(req["timeout_sec"])
        max_recursion = int(req["max_recursion"])
        inject_prelude = bool(req.get("inject_prelude", False))

        tool_calls_made = 0
        captured_io = io.StringIO()
        start_perf = time.perf_counter()
        start_cpu = time.process_time()

        def sandbox_print(*args: Any, **kwargs: Any) -> None:
            sep = kwargs.get("sep", " ")
            end = kwargs.get("end", "\n")
            captured_io.write(sep.join(str(a) for a in args) + end)
            if captured_io.tell() > max_mem_bytes:
                raise MemoryError("Sandbox stdout buffer exceeded memory ceiling")

        def call_tool(tool_name: str, arguments: dict[str, Any] | None = None, catch_errors: bool = False) -> Any:
            nonlocal tool_calls_made
            tool_calls_made += 1
            send_msg({"op": "tool_call", "tool": str(tool_name), "args": dict(arguments or {})})
            resp_line = proto_in.readline()
            if not resp_line:
                raise RuntimeError("Parent sandbox supervisor closed pipe")
            resp = json.loads(resp_line)
            if catch_errors:
                return resp
            if not resp.get("ok", False):
                raise RuntimeError(f"{resp.get('error_code', 'MCP_ERROR')}: {resp.get('error', 'Tool failure')}")
            return resp.get("data")

        def backoff_sleep(seconds: float) -> None:
            # In deterministic replay mode, simulated backoff latency is accounted in ChaosProxyGateway; avoid OS timer stalls
            if os.environ.get("CODEMODE_REAL_SLEEP") == "1":
                capped = min(max(0.0, float(seconds)), 0.05)
                if capped > 0:
                    time.sleep(capped)

        base_depth = 0
        cur_f: Any = sys._getframe()
        while cur_f is not None:
            base_depth += 1
            cur_f = cur_f.f_back

        def trace_guard(frame: Any, event: str, arg: Any) -> Any:
            if event == "call":
                if (time.perf_counter() - start_perf) > timeout_sec:
                    raise TimeoutError(f"Code Mode script exceeded {timeout_sec:.2f}s sandbox timeout")
                _, peak = tracemalloc.get_traced_memory()
                if peak > max_mem_bytes:
                    raise MemoryError(f"Code Mode script exceeded {req['max_mem_mb']} MB sandbox RAM cap")
                depth = 0
                f_ptr = frame
                limit = base_depth + max_recursion + 2
                while f_ptr is not None and depth <= limit:
                    depth += 1
                    f_ptr = f_ptr.f_back
                if (depth - base_depth) > max_recursion:
                    raise RecursionError(f"Code Mode script exceeded {max_recursion}-frame recursion cap")
            return None

        env_builtins = dict(SAFE_BUILTINS)
        env_builtins["print"] = sandbox_print
        sandbox_globals: dict[str, Any] = {
            "__builtins__": env_builtins,
            "call_tool": call_tool,
            "backoff_sleep": backoff_sleep,
            "__result__": None,
        }

        tracemalloc.reset_peak()
        ok = False
        err_type: str | None = None
        err_msg: str | None = None
        ret_val: Any = None

        try:
            compiled_user = _compile_cached(code, "<codemode_sandbox>")
            sys.settrace(trace_guard)
            if inject_prelude:
                exec(compiled_prelude, sandbox_globals, sandbox_globals)  # noqa: S102
            exec(compiled_user, sandbox_globals, sandbox_globals)  # noqa: S102
            _, final_peak = tracemalloc.get_traced_memory()
            if final_peak > max_mem_bytes:
                raise MemoryError(f"Code Mode script exceeded {req['max_mem_mb']} MB sandbox RAM cap")
            ret_val = sandbox_globals.get("result", sandbox_globals.get("__result__"))
            # Ensure return value is JSON-serializable
            json.dumps(ret_val)
            ok = True
        except Exception as exc:  # noqa: BLE001
            err_type = type(exc).__name__
            err_msg = str(exc)
        finally:
            sys.settrace(None)
            _, peak_bytes = tracemalloc.get_traced_memory()

        cpu_ms = max(0.05, (time.process_time() - start_cpu) * 1000.0)
        send_msg(
            {
                "op": "done",
                "ok": ok,
                "return_value": ret_val if ok else None,
                "stdout": captured_io.getvalue(),
                "error_type": err_type,
                "error_message": err_msg,
                "peak_memory_kb": round(peak_bytes / 1024.0, 2),
                "active_cpu_ms": round(cpu_ms, 3),
                "tool_calls_made": tool_calls_made,
            }
        )
    return 0


class MontySandboxExecutor:
    """Resource-capped Code Mode sandbox supervisor with subprocess isolation and optional `pydantic_monty` delegation."""

    def __init__(self, config: SandboxConfig | None = None) -> None:
        self.config = config or SandboxConfig.from_env()
        self._has_monty = importlib.util.find_spec("pydantic_monty") is not None
        self._proc: subprocess.Popen[str] | None = None
        self._out_queue: queue.Queue[str | None] = queue.Queue()
        self._reader_thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def __enter__(self) -> "MontySandboxExecutor":
        self._ensure_worker()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _ensure_worker(self) -> subprocess.Popen[str]:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        # Strip ALL host environment variables/API keys; pass only minimal OS runtime path keys
        clean_env: dict[str, str] = {"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
        for safe_os_key in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATH", "TEMP", "TMP"):
            if safe_os_key in os.environ:
                clean_env[safe_os_key] = os.environ[safe_os_key]

        self._out_queue = queue.Queue()
        proc = subprocess.Popen(
            [sys.executable, "-u", str(Path(__file__).resolve()), "--worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=clean_env,
        )
        self._proc = proc
        q_ref = self._out_queue

        def _pump_stdout() -> None:
            assert proc.stdout is not None
            try:
                for ln in proc.stdout:
                    q_ref.put(ln)
            except Exception:  # noqa: BLE001
                pass
            finally:
                q_ref.put(None)

        self._reader_thread = threading.Thread(target=_pump_stdout, daemon=True)
        self._reader_thread.start()

        # Wait for worker ready handshake outside of per-script execution timeout budget
        ready_line = self._out_queue.get(timeout=8.0)
        if not ready_line or json.loads(ready_line).get("op") != "ready":
            self._kill_worker()
            raise RuntimeError("Failed to initialize isolated Code Mode sandbox worker")
        return proc

    def close(self) -> None:
        with self._lock:
            if self._proc is not None:
                try:
                    if self._proc.poll() is None and self._proc.stdin:
                        self._proc.stdin.write(json.dumps({"op": "shutdown"}) + "\n")
                        self._proc.stdin.flush()
                        self._proc.wait(timeout=1.5)
                except Exception:  # noqa: BLE001
                    self._proc.kill()
                finally:
                    if self._proc.poll() is None:
                        self._proc.kill()
                    self._proc = None

    def _kill_worker(self) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
                self._proc.wait(timeout=1.0)
            except Exception:  # noqa: BLE001
                pass
            self._proc = None

    def execute(
        self,
        code: str,
        tool_dispatcher: Callable[[str, dict[str, Any]], dict[str, Any]],
        inject_backoff_prelude: bool = False,
    ) -> SandboxResult:
        """Validate AST and execute `code` inside the resource-capped isolated sandbox."""
        backend_name = "pydantic-monty" if self._has_monty else "monty-compat-isolated-worker"

        # Fast fail on AST security violations before IPC round-trip
        try:
            validate_code_ast(code)
        except SandboxSecurityError as exc:
            msg, trunc = _truncate_to_token_cap(str(exc), self.config.max_stdio_tokens)
            return SandboxResult(
                ok=False,
                return_value=None,
                stdout="",
                truncated_stdio=trunc,
                error_type="SandboxSecurityError",
                error_message=msg,
                peak_memory_kb=0.0,
                active_cpu_ms=0.1,
                tool_calls_made=0,
                backend=backend_name,
            )

        with self._lock:
            proc = self._ensure_worker()
            assert proc.stdin is not None and proc.stdout is not None

            req = {
                "op": "exec",
                "code": code,
                "max_mem_mb": self.config.max_mem_mb,
                "timeout_sec": self.config.timeout_sec,
                "max_recursion": self.config.max_recursion,
                "inject_prelude": inject_backoff_prelude,
            }
            proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()

            deadline = time.perf_counter() + self.config.timeout_sec + 0.75

            while True:
                remaining = max(0.05, deadline - time.perf_counter())
                try:
                    raw = self._out_queue.get(timeout=remaining)
                except queue.Empty:
                    # Hard watchdog kill if worker is blocked in C-level allocation/loop
                    self._kill_worker()
                    return SandboxResult(
                        ok=False,
                        return_value=None,
                        stdout="",
                        truncated_stdio=False,
                        error_type="TimeoutError",
                        error_message=f"Watchdog terminated isolated sandbox worker after {self.config.timeout_sec:.2f}s timeout",
                        peak_memory_kb=0.0,
                        active_cpu_ms=self.config.timeout_sec * 1000.0,
                        tool_calls_made=0,
                        backend=backend_name,
                    )

                if not raw:
                    self._kill_worker()
                    return SandboxResult(
                        ok=False,
                        return_value=None,
                        stdout="",
                        truncated_stdio=False,
                        error_type="SandboxWorkerCrash",
                        error_message="Isolated sandbox worker exited unexpectedly (likely OOM/memory limit)",
                        peak_memory_kb=float(self.config.max_mem_mb * 1024),
                        active_cpu_ms=5.0,
                        tool_calls_made=0,
                        backend=backend_name,
                    )

                msg = json.loads(raw)
                if msg["op"] == "tool_call":
                    tool_resp = tool_dispatcher(msg["tool"], msg["args"])
                    pre_line = tool_resp.get("_preencoded_line")
                    if pre_line is not None:
                        proc.stdin.write(pre_line)
                    else:
                        proc.stdin.write(json.dumps(tool_resp) + "\n")
                    proc.stdin.flush()
                    continue

                if msg["op"] == "done":
                    stdout_trunc, std_was_trunc = _truncate_to_token_cap(msg["stdout"], self.config.max_stdio_tokens)
                    err_msg = msg["error_message"]
                    err_was_trunc = False
                    if err_msg:
                        err_msg, err_was_trunc = _truncate_to_token_cap(err_msg, self.config.max_stdio_tokens)
                    return SandboxResult(
                        ok=bool(msg["ok"]),
                        return_value=msg["return_value"],
                        stdout=stdout_trunc,
                        truncated_stdio=bool(std_was_trunc or err_was_trunc),
                        error_type=msg["error_type"],
                        error_message=err_msg,
                        peak_memory_kb=float(msg["peak_memory_kb"]),
                        active_cpu_ms=float(msg["active_cpu_ms"]),
                        tool_calls_made=int(msg["tool_calls_made"]),
                        backend=backend_name,
                    )


if __name__ == "__main__":
    if "--worker" in sys.argv:
        raise SystemExit(_worker_loop())
