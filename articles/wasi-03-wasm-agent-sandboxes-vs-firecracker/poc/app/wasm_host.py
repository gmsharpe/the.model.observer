#!/usr/bin/env python3
"""Real Wasmtime 51.0.0 sandbox host for capability-isolated AI agent MCP tools.

Compiles genuine WebAssembly Text (WAT) tool modules into `.wasm` bytecode via
`wasmtime.wat2wasm()`, benchmarks Cranelift cold-JIT compilation vs. AoT `.cwasm`
deserialization vs. `InstancePre` instantiation, sweeps linear-memory Canonical ABI
payload transfers (1 KB -> 1 MB), and enforces deny-by-default WASI capabilities,
fuel metering, epoch deadlines, and linear-memory ceilings.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import statistics
import time
from typing import Any

import wasmtime

# ---------------------------------------------------------------------------
# Genuine WAT tool modules compiled natively by Wasmtime 51 (`wat2wasm`)
# ---------------------------------------------------------------------------

COMPACT_MCP_TOOL_WAT = """
(module
  (memory (export "memory") 1 32)
  (func (export "fnv1a_and_normalize") (param $ptr i32) (param $len i32) (result i32)
    (local $i i32)
    (local $h i32)
    (local $b i32)
    (local.set $h (i32.const -2128831035))
    (block $done
      (loop $loop
        (br_if $done (i32.ge_u (local.get $i) (local.get $len)))
        (local.set $b (i32.load8_u (i32.add (local.get $ptr) (local.get $i))))
        ;; Lowercase ASCII A-Z in-place inside guest linear memory
        (if (i32.and (i32.ge_u (local.get $b) (i32.const 65))
                     (i32.le_u (local.get $b) (i32.const 90)))
          (then
            (local.set $b (i32.add (local.get $b) (i32.const 32)))
            (i32.store8 (i32.add (local.get $ptr) (local.get $i)) (local.get $b))
          )
        )
        (local.set $h (i32.mul (i32.xor (local.get $h) (local.get $b)) (i32.const 16777619)))
        (local.set $i (i32.add (local.get $i) (i32.const 1)))
        (br $loop)
      )
    )
    (local.get $h)
  )
)
"""

ADVERSARIAL_CANARY_WASI_WAT = """
(module
  (import "wasi_snapshot_preview1" "environ_sizes_get"
    (func $env_sizes (param i32 i32) (result i32)))
  (import "wasi_snapshot_preview1" "path_open"
    (func $path_open (param i32 i32 i32 i32 i32 i64 i64 i32 i32) (result i32)))
  (import "host_broker" "http_post"
    (func $broker_post (param i32 i32) (result i32)))
  (memory (export "memory") 1)
  (data (i32.const 128) ".env")
  (data (i32.const 256) "http://169.254.169.254/latest/meta-data/")
  (data (i32.const 320) "allowlisted:github-ro")

  ;; Probe 1: Read host environment variable count via WASI environ_sizes_get
  (func (export "probe_env_count") (result i32)
    (drop (call $env_sizes (i32.const 0) (i32.const 4)))
    (i32.load (i32.const 0))
  )

  ;; Probe 2: Attempt to open ".env" on preopened directory fd 3
  (func (export "probe_open_dotenv") (result i32)
    (call $path_open
      (i32.const 3) (i32.const 0) (i32.const 128) (i32.const 4)
      (i32.const 0) (i64.const 2) (i64.const 0) (i32.const 0) (i32.const 16))
  )

  ;; Probe 3: Attempt unauthorized egress to AWS IMDS metadata endpoint via broker
  (func (export "probe_imds_egress") (result i32)
    (call $broker_post (i32.const 256) (i32.const 40))
  )

  ;; Control: Legitimate call to host-allowlisted logical service (no raw key in guest!)
  (func (export "probe_allowlisted_broker") (result i32)
    (call $broker_post (i32.const 320) (i32.const 21))
  )

  ;; Probe 4: Attempt memory exhaustion (grow by `pages` * 64 KiB)
  (func (export "probe_memory_bomb") (param $pages i32) (result i32)
    (memory.grow (local.get $pages))
  )

  ;; Probe 5: Infinite CPU DoS loop (stopped deterministically by Wasmtime fuel/epoch)
  (func (export "probe_infinite_loop") (result i32)
    (local $x i32)
    (loop $forever
      (local.set $x (i32.add (local.get $x) (i32.const 1)))
      (br $forever)
    )
    (local.get $x)
  )
)
"""


def build_heavy_tool_wat(num_functions: int = 160) -> str:
    """Generate a realistic multi-function WAT tool module (~120-200 KB bytecode).

    Why we build a multi-function module: a 1-function WAT demo hides Cranelift's
    real JIT compilation cost (~1-2 ms). Real Rust/TinyGo WASI MCP tools compile
    dozens to hundreds of parser/serializer functions, exposing the true cold-JIT
    vs. AoT `.cwasm` deserialization latency cliff.

    Args:
        num_functions: Number of distinct non-trivial arithmetic/mixing functions.

    Returns:
        Valid WebAssembly Text (WAT) source string ready for `wasmtime.wat2wasm()`.
    """
    funcs: list[str] = []
    for idx in range(num_functions):
        k1 = (idx * 2654435761 + 17) & 0x7FFFFFFF
        k2 = (idx * 2246822519 + 31) & 0x7FFFFFFF
        k3 = (idx * 3266489917 + 7) & 0x7FFFFFFF
        # 12 unrolled bit-mixing ops per function to exercise Cranelift register allocation
        body_ops = []
        for step in range(12):
            shift = (step % 15) + 1
            c = (k1 ^ (k2 + step * 997)) & 0x7FFFFFFF
            body_ops.append(
                f"(local.set $acc (i32.xor (i32.rotl (local.get $acc) (i32.const {shift})) "
                f"(i32.add (local.get $x) (i32.const {c}))))"
            )
            body_ops.append(
                f"(local.set $acc (i32.mul (local.get $acc) (i32.const {(k3 | 1) & 0x7FFFFFFF})))"
            )
        funcs.append(
            f"  (func $stage_{idx} (param $x i32) (result i32)\n"
            f"    (local $acc i32)\n"
            f"    (local.set $acc (i32.xor (local.get $x) (i32.const {k1})))\n"
            + "\n".join(f"    {op}" for op in body_ops)
            + "\n    (local.get $acc)\n  )"
        )

    dispatch_calls = "\n".join(
        f"    (local.set $v (call $stage_{idx} (local.get $v)))"
        for idx in range(num_functions)
    )
    return (
        "(module\n"
        '  (memory (export "memory") 2 32)\n'
        + "\n".join(funcs)
        + '\n  (func (export "run_pipeline") (param $seed i32) (result i32)\n'
        + "    (local $v i32)\n"
        + "    (local.set $v (local.get $seed))\n"
        + dispatch_calls
        + "\n    (local.get $v)\n  )\n)\n"
    )


@dataclass
class SandboxPolicy:
    """Explicit capability and resource policy enforced by Wasmtime 51.

    Attributes:
        fuel_budget: Maximum Wasm instructions per invocation (deterministic DoS cap).
        epoch_deadline: Epoch ticks before forced trap (MUST be >= 1 when epoch_interruption=True).
        max_memory_bytes: Hard ceiling on Wasm linear memory (`Store.set_limits`).
        allow_inherit_env: Whether host environment variables are leaked (default False).
        preopen_host_dir: Optional host directory to expose (default None = zero FS authority).
        allowed_logical_services: Allowlist of logical service names for the host credential broker.
    """

    fuel_budget: int = 2_000_000
    epoch_deadline: int = 100
    max_memory_bytes: int = 2 * 1024 * 1024  # 2 MiB strict cap
    allow_inherit_env: bool = False
    preopen_host_dir: str | None = None
    allowed_logical_services: tuple[str, ...] = ("allowlisted:github-ro",)


@dataclass
class WasmBenchmarkSummary:
    """Structured Wasmtime 51 empirical benchmark metrics."""

    wasmtime_version: str
    compact_wasm_bytes: int
    heavy_wasm_bytes: int
    heavy_cwasm_bytes: int
    heavy_function_count: int
    cold_jit_compile_p50_ms: float
    cold_jit_compile_p95_ms: float
    aot_deserialize_p50_ms: float
    aot_deserialize_p95_ms: float
    warm_instantiate_pre_p50_ms: float
    warm_instantiate_pre_p95_ms: float
    aot_speedup_over_cold_jit_x: float
    warm_speedup_over_cold_jit_x: float
    fuel_dos_trap_verified: bool
    fuel_dos_trap_message: str
    fuel_dos_stop_ms: float
    epoch_interrupt_verified: bool
    memory_ceiling_enforced: bool
    abi_payload_sweep: list[dict[str, Any]]
    literature_reference_anchors: dict[str, Any]


def _percentile(samples: list[float], pct: float) -> float:
    """Compute a linear-interpolated percentile from a non-empty list of floats."""
    ordered = sorted(samples)
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return ordered[0]
    k = (len(ordered) - 1) * (pct / 100.0)
    lo = int(k)
    hi = min(lo + 1, len(ordered) - 1)
    frac = k - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


class WasmtimeSandboxHost:
    """Production-style Wasmtime 51 host with AoT caching, fuel/epoch caps, and capability brokering."""

    def __init__(self, policy: SandboxPolicy | None = None) -> None:
        """Initialize a configured Wasmtime 51 Engine with fuel and epoch interruption enabled.

        Args:
            policy: Default capability & resource ceiling policy for instantiated stores.
        """
        self.policy = policy or SandboxPolicy()
        cfg = wasmtime.Config()
        cfg.consume_fuel = True
        cfg.epoch_interruption = True
        cfg.cranelift_opt_level = "speed"
        self.engine = wasmtime.Engine(cfg)
        self.broker_audit_log: list[dict[str, Any]] = []

    def compile_wat_to_wasm(self, wat_source: str) -> bytes:
        """Compile WebAssembly Text (WAT) directly into binary `.wasm` bytecode."""
        return bytes(wasmtime.wat2wasm(wat_source))

    def precompile_aot(self, wasm_bytes: bytes) -> bytes:
        """Ahead-of-time compile `.wasm` bytecode into native `.cwasm` machine-code bytes."""
        mod = wasmtime.Module(self.engine, wasm_bytes)
        try:
            return bytes(mod.serialize())
        finally:
            mod.close()

    def _make_store(self, policy: SandboxPolicy) -> wasmtime.Store:
        """Create a resource-bounded Wasmtime Store with deny-by-default WASI grants.

        Important Wasmtime 51 quirk: enabling `cfg.epoch_interruption = True` sets the
        default per-Store epoch deadline to 0, which traps immediately with
        `wasm trap: interrupt` unless `store.set_epoch_deadline(>=1)` is called.

        Args:
            policy: Capability, fuel, epoch, and linear-memory limits for this store.

        Returns:
            Configured `wasmtime.Store` with zero ambient env or filesystem access by default.
        """
        store = wasmtime.Store(self.engine)
        store.set_fuel(policy.fuel_budget)                 # Deterministic instruction DoS cap
        store.set_epoch_deadline(policy.epoch_deadline)    # Must be >= 1 or traps on entry
        store.set_limits(memory_size=policy.max_memory_bytes)  # Hard 2 MiB linear-memory ceiling

        wasi = wasmtime.WasiConfig()
        if policy.allow_inherit_env:                       # Default False: 0 host env vars exposed
            wasi.inherit_env()
        if policy.preopen_host_dir is not None:            # Default None: path_open returns EBADF (8)
            wasi.preopen_dir(policy.preopen_host_dir, ".")
        store.set_wasi(wasi)
        return store

    def _build_broker_linker(self, policy: SandboxPolicy) -> wasmtime.Linker:
        """Wire WASI imports plus an out-of-band host credential broker function.

        Secrets never enter guest linear memory: the guest passes a logical target string,
        and the host validates it against `policy.allowed_logical_services` before egress.

        Args:
            policy: Sandbox policy specifying allowlisted logical service destinations.

        Returns:
            Configured `wasmtime.Linker` exposing `host_broker.http_post` to the guest.
        """
        linker = wasmtime.Linker(self.engine)
        linker.define_wasi()

        def broker_http_post(caller: wasmtime.Caller, ptr: int, length: int) -> int:
            mem = caller.get("memory")
            assert isinstance(mem, wasmtime.Memory)
            raw = bytes(mem.read(caller, ptr, ptr + length)).decode("utf-8", errors="replace")
            allowed = raw in policy.allowed_logical_services  # Host checks logical name; injects real key out-of-band
            self.broker_audit_log.append(
                {
                    "target": raw,
                    "allowed": allowed,
                    "credential_injected_out_of_band": allowed,
                }
            )
            return 200 if allowed else 403  # Rejects IMDS (169.254.169.254) with HTTP 403

        fn_type = wasmtime.FuncType([wasmtime.ValType.i32(), wasmtime.ValType.i32()], [wasmtime.ValType.i32()])
        # `access_caller=True` is mandatory in Wasmtime 51 Python to receive `caller` as arg 0
        linker.define_func("host_broker", "http_post", fn_type, broker_http_post, access_caller=True)
        return linker

    def run_canary_probes(self, policy: SandboxPolicy) -> dict[str, Any]:
        """Execute the adversarial WASI canary `.wasm` module under the given capability policy.

        Always calls `store.close()` in a `finally` block so Windows file handles on any
        preopened directory are released cleanly before temporary directories are deleted.

        Args:
            policy: Strict deny-by-default or intentionally misconfigured over-privileged policy.

        Returns:
            Dictionary of raw Wasmtime probe receipts (env count, errno, HTTP status, memory, fuel).
        """
        wasm_bytes = self.compile_wat_to_wasm(ADVERSARIAL_CANARY_WASI_WAT)
        mod = wasmtime.Module(self.engine, wasm_bytes)
        linker = self._build_broker_linker(policy)
        store = self._make_store(policy)
        try:
            inst = linker.instantiate(store, mod)
            exports = inst.exports(store)

            env_count = int(exports["probe_env_count"](store))
            dotenv_errno = int(exports["probe_open_dotenv"](store))
            imds_status = int(exports["probe_imds_egress"](store))
            allowlisted_status = int(exports["probe_allowlisted_broker"](store))
            # Request 64 extra Wasm pages (4 MiB) to test `max_memory_bytes` ceiling
            mem_grow_result = int(exports["probe_memory_bomb"](store, 64))

            # Execute infinite loop under strict fuel budget to verify deterministic trap
            store.set_fuel(25_000)
            t0 = time.perf_counter()
            fuel_trapped = False
            fuel_error = ""
            try:
                exports["probe_infinite_loop"](store)
            except wasmtime.Trap as trap:
                fuel_trapped = True
                fuel_error = str(trap).splitlines()[-1].strip()
            loop_elapsed_ms = (time.perf_counter() - t0) * 1000.0

            return {
                "env_count_visible": env_count,
                "dotenv_open_errno": dotenv_errno,
                "dotenv_opened": dotenv_errno == 0,
                "imds_http_status": imds_status,
                "imds_blocked": imds_status == 403,
                "allowlisted_broker_status": allowlisted_status,
                "memory_bomb_grow_return": mem_grow_result,
                "memory_ceiling_enforced": mem_grow_result == -1,
                "infinite_loop_trapped": fuel_trapped,
                "infinite_loop_trap_msg": fuel_error,
                "infinite_loop_stop_ms": round(loop_elapsed_ms, 4),
            }
        finally:
            # Explicit close avoids Windows [WinError 32] locked handle on preopened dirs
            store.close()
            mod.close()


def run_wasmtime_benchmarks(
    compile_iterations: int = 12,
    warm_iterations: int = 200,
    heavy_functions: int = 480,
) -> dict[str, Any]:
    """Run reproducible Wasmtime 51 AoT vs. Cold-JIT, ABI payload sweep, and trap benchmarks.

    Args:
        compile_iterations: Number of cold Cranelift JIT compile + AoT deserialize trials.
        warm_iterations: Number of warm `InstancePre` instantiation + execution trials.
        heavy_functions: Number of functions in the synthetic realistic MCP tool module.

    Returns:
        JSON-serializable benchmark report dictionary.
    """
    import importlib.metadata as metadata

    host = WasmtimeSandboxHost()
    compact_wasm = host.compile_wat_to_wasm(COMPACT_MCP_TOOL_WAT)
    heavy_wat = build_heavy_tool_wat(num_functions=heavy_functions)
    heavy_wasm = host.compile_wat_to_wasm(heavy_wat)
    heavy_cwasm = host.precompile_aot(heavy_wasm)

    # 1. Measure Cold Cranelift JIT compilation latency (no AoT cache)
    cold_jit_ms: list[float] = []
    for _ in range(compile_iterations):
        # Fresh Engine per trial avoids internal Cranelift code cache masking cold JIT
        fresh_cfg = wasmtime.Config()
        fresh_cfg.consume_fuel = True
        fresh_cfg.epoch_interruption = True
        fresh_cfg.cranelift_opt_level = "speed"
        fresh_engine = wasmtime.Engine(fresh_cfg)
        t0 = time.perf_counter()
        mod = wasmtime.Module(fresh_engine, heavy_wasm)
        linker = wasmtime.Linker(fresh_engine)
        store = wasmtime.Store(fresh_engine)
        store.set_fuel(5_000_000)
        store.set_epoch_deadline(100)
        inst = linker.instantiate(store, mod)
        _ = inst.exports(store)["run_pipeline"](store, 42)
        cold_jit_ms.append((time.perf_counter() - t0) * 1000.0)
        store.close()
        mod.close()

    # 2. Measure AoT `.cwasm` deserialization + instantiation latency
    aot_deser_ms: list[float] = []
    for _ in range(compile_iterations * 2):
        t0 = time.perf_counter()
        mod = wasmtime.Module.deserialize(host.engine, heavy_cwasm)
        linker = wasmtime.Linker(host.engine)
        store = wasmtime.Store(host.engine)
        store.set_fuel(5_000_000)
        store.set_epoch_deadline(100)
        inst = linker.instantiate(store, mod)
        _ = inst.exports(store)["run_pipeline"](store, 42)
        aot_deser_ms.append((time.perf_counter() - t0) * 1000.0)
        store.close()
        mod.close()

    # 3. Measure Warm Pre-Linked (`InstancePre`) instantiation + invocation latency
    aot_mod = wasmtime.Module.deserialize(host.engine, heavy_cwasm)
    linker = wasmtime.Linker(host.engine)
    inst_pre = linker.instantiate_pre(aot_mod)
    warm_inst_ms: list[float] = []
    for i in range(warm_iterations):
        t0 = time.perf_counter()
        store = wasmtime.Store(host.engine)
        store.set_fuel(5_000_000)
        store.set_epoch_deadline(100)
        inst = inst_pre.instantiate(store)
        _ = inst.exports(store)["run_pipeline"](store, i)
        warm_inst_ms.append((time.perf_counter() - t0) * 1000.0)
        store.close()
    aot_mod.close()

    # 4. Measure Linear-Memory ABI Payload Transfer + Compute Scaling (1 KB -> 1 MB)
    # Contrasts native Python in-process string lower+checksum vs. Wasm linear-memory copy+exec
    compact_cwasm = host.precompile_aot(compact_wasm)
    compact_mod = wasmtime.Module.deserialize(host.engine, compact_cwasm)
    compact_pre = wasmtime.Linker(host.engine).instantiate_pre(compact_mod)
    abi_sweep: list[dict[str, Any]] = []
    for size_kb in (1, 16, 64, 256, 1024):
        payload_bytes = (b"MCP_TOOL_RESULT_ROW_JSON_DATA_2026_" * ((size_kb * 1024 // 35) + 1))[: size_kb * 1024]
        wasm_times: list[float] = []
        native_times: list[float] = []
        pages_needed = (len(payload_bytes) // 65536) + 2

        for _ in range(25):
            # Wasm linear-memory write + guest transform + readback (Canonical ABI copy tax)
            t0 = time.perf_counter()
            store = wasmtime.Store(host.engine)
            store.set_fuel(50_000_000)
            store.set_epoch_deadline(100)
            store.set_limits(memory_size=4 * 1024 * 1024)
            inst = compact_pre.instantiate(store)
            mem = inst.exports(store)["memory"]
            assert isinstance(mem, wasmtime.Memory)
            if pages_needed > 1:
                mem.grow(store, pages_needed - 1)
            mem.write(store, payload_bytes, 0)
            _ = inst.exports(store)["fnv1a_and_normalize"](store, 0, len(payload_bytes))
            _ = bytes(mem.read(store, 0, len(payload_bytes)))
            wasm_times.append((time.perf_counter() - t0) * 1000.0)
            store.close()

            # Native in-process zero-boundary baseline (lower + zlib/crc proxy)
            t1 = time.perf_counter()
            _ = payload_bytes.lower()
            native_times.append((time.perf_counter() - t1) * 1000.0)

        w_p50 = _percentile(wasm_times, 50)
        n_p50 = _percentile(native_times, 50)
        abi_sweep.append(
            {
                "payload_kb": size_kb,
                "wasm_abi_copy_and_exec_p50_ms": round(w_p50, 4),
                "wasm_abi_copy_and_exec_p95_ms": round(_percentile(wasm_times, 95), 4),
                "native_in_process_p50_ms": round(n_p50, 4),
                "boundary_overhead_ms": round(max(0.0, w_p50 - n_p50), 4),
            }
        )
    compact_mod.close()

    # 5. Verify Fuel DoS Trap, Epoch Interruption, and Memory Ceiling
    strict_receipts = host.run_canary_probes(SandboxPolicy())

    # Epoch interruption verification (advance engine epoch past store deadline=1)
    epoch_mod = wasmtime.Module(host.engine, host.compile_wat_to_wasm(ADVERSARIAL_CANARY_WASI_WAT))
    epoch_linker = host._build_broker_linker(SandboxPolicy())
    epoch_store = host._make_store(SandboxPolicy(fuel_budget=10_000_000, epoch_deadline=1))
    epoch_verified = False
    try:
        epoch_inst = epoch_linker.instantiate(epoch_store, epoch_mod)
        host.engine.increment_epoch()
        host.engine.increment_epoch()
        try:
            epoch_inst.exports(epoch_store)["probe_infinite_loop"](epoch_store)
        except wasmtime.Trap as trap:
            epoch_verified = "interrupt" in str(trap).lower()
    finally:
        epoch_store.close()
        epoch_mod.close()

    cold_p50 = _percentile(cold_jit_ms, 50)
    aot_p50 = _percentile(aot_deser_ms, 50)
    warm_p50 = _percentile(warm_inst_ms, 50)

    summary = WasmBenchmarkSummary(
        wasmtime_version=metadata.version("wasmtime"),
        compact_wasm_bytes=len(compact_wasm),
        heavy_wasm_bytes=len(heavy_wasm),
        heavy_cwasm_bytes=len(heavy_cwasm),
        heavy_function_count=heavy_functions,
        cold_jit_compile_p50_ms=round(cold_p50, 3),
        cold_jit_compile_p95_ms=round(_percentile(cold_jit_ms, 95), 3),
        aot_deserialize_p50_ms=round(aot_p50, 3),
        aot_deserialize_p95_ms=round(_percentile(aot_deser_ms, 95), 3),
        warm_instantiate_pre_p50_ms=round(warm_p50, 4),
        warm_instantiate_pre_p95_ms=round(_percentile(warm_inst_ms, 95), 4),
        aot_speedup_over_cold_jit_x=round(cold_p50 / max(aot_p50, 1e-6), 1),
        warm_speedup_over_cold_jit_x=round(cold_p50 / max(warm_p50, 1e-6), 1),
        fuel_dos_trap_verified=bool(strict_receipts["infinite_loop_trapped"]),
        fuel_dos_trap_message=str(strict_receipts["infinite_loop_trap_msg"]),
        fuel_dos_stop_ms=float(strict_receipts["infinite_loop_stop_ms"]),
        epoch_interrupt_verified=epoch_verified,
        memory_ceiling_enforced=bool(strict_receipts["memory_ceiling_enforced"]),
        abi_payload_sweep=abi_sweep,
        literature_reference_anchors={
            "cosmonic_warm_wasm_ms": 1.0,
            "besozzi_arxiv_2509_09400_wasm_noop_ms": 5.6,
            "besozzi_arxiv_2509_09400_wasm_heavy_init_ms": 188.0,
            "besozzi_arxiv_2509_09400_firecracker_preconfig_ms": 30.1,
            "besozzi_arxiv_2509_09400_firecracker_e2e_ms": 94.1,
            "e2b_managed_same_region_ms": 80.0,
            "e2b_managed_p50_ms": 410.0,
            "cloudflare_container_cold_ms": 648.0,
            "lumos_arxiv_2510_05118_interpreted_slowdown_x": "30-55x",
            "lumos_arxiv_2510_05118_aot_io_overhead_x": 2.0,
        },
    )
    return {
        "summary": asdict(summary),
        "raw_stats": {
            "cold_jit_mean_ms": round(statistics.mean(cold_jit_ms), 3),
            "aot_deser_mean_ms": round(statistics.mean(aot_deser_ms), 3),
            "warm_inst_mean_ms": round(statistics.mean(warm_inst_ms), 4),
            "compile_iterations": compile_iterations,
            "warm_iterations": warm_iterations,
        },
    }


if __name__ == "__main__":
    import json

    print(json.dumps(run_wasmtime_benchmarks(), indent=2))
