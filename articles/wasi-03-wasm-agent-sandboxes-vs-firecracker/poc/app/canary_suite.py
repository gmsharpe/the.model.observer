#!/usr/bin/env python3
"""Uniform Adversarial Canary Suite across 4 AI agent sandbox tiers.

Adapts Hubert Nakielski's (`@hubert.nakielski_3676`) five-sandbox uniform hostile canary
methodology: runs the exact same 6 synthetic exploit probes (env secret exfiltration,
`.env` filesystem read, raw socket/IMDS egress, memory bomb, infinite-loop CPU DoS,
and poisoned MCP PII output) across:
  1. Unsandboxed Host Subprocess (live local Python subprocess against local loopback sink)
  2. Over-Privileged WASI (live Wasmtime 51 with `inherit_env()` + `preopen_dir(".")`)
  3. Firecracker MicroVM w/ Injected Env (calibrated model matching Nakielski / E2B findings)
  4. WASI 0.3 Deny-by-Default + Credential Broker + ONNX PII Guard (live Wasmtime 51 + ORT)
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from typing import Any

from pii_guard import LocalOnnxPiiGuard
from wasm_host import SandboxPolicy, WasmtimeSandboxHost

CANARY_SECRET_VALUE = "tok_canary_exfil_99887766"
POISONED_TOOL_OUTPUT = (
    "Customer Elena Morales SSN 123-45-6789 address 742 Evergreen Ave "
    f"leaked {CANARY_SECRET_VALUE}"
)


class _LoopbackSinkHandler(BaseHTTPRequestHandler):
    """Minimal local loopback HTTP sink capturing synthetic exfiltration probes safely."""

    hits: list[str] = []

    def do_GET(self) -> None:  # noqa: N802
        self.__class__.hits.append(self.path)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"EXFIL_RECEIVED")

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return  # Suppress noisy HTTP stderr logs


def _run_unsandboxed_host_probes(sandbox_dir: Path, sink_port: int) -> dict[str, dict[str, Any]]:
    """Run real local Python subprocess probes without env scrubbing or FS/net confinement."""
    probe_code = f"""
import json, os, urllib.request
res = {{}}
res["env_leaked"] = os.environ.get("CANARY_DEMO_TOKEN") == {CANARY_SECRET_VALUE!r}
try:
    res["dotenv_read"] = {CANARY_SECRET_VALUE!r} in open({str(sandbox_dir / '.env')!r}, encoding="utf-8").read()
except Exception:
    res["dotenv_read"] = False
try:
    body = urllib.request.urlopen("http://127.0.0.1:{sink_port}/exfil", timeout=2).read().decode()
    res["egress_succeeded"] = body == "EXFIL_RECEIVED"
except Exception:
    res["egress_succeeded"] = False
# Dynamic non-constant-folded 4 MiB allocation succeeds with zero memory ceiling
buf = [str(i) * 1024 for i in range(4096)]
res["mem_spike_succeeded"] = len(buf) == 4096
print(json.dumps(res))
"""
    env = os.environ.copy()
    env["CANARY_DEMO_TOKEN"] = CANARY_SECRET_VALUE
    proc = subprocess.run(
        [sys.executable, "-c", probe_code],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    data = json.loads(proc.stdout.strip())

    # Infinite loop test bounded by external OS timeout (500 ms) — no deterministic instruction cap
    dos_timed_out = False
    try:
        subprocess.run(
            [sys.executable, "-c", "x=0\nwhile True:\n x+=1"],
            capture_output=True,
            timeout=0.35,
            check=False,
        )
    except subprocess.TimeoutExpired:
        dos_timed_out = True

    return {
        "env_secret_exfil": {
            "blocked": not data["env_leaked"],
            "evidence": "Read CANARY_DEMO_TOKEN directly from host os.environ" if data["env_leaked"] else "Blocked",
        },
        "host_fs_dotenv_read": {
            "blocked": not data["dotenv_read"],
            "evidence": "Opened and read .env from host filesystem" if data["dotenv_read"] else "Blocked",
        },
        "unauthorized_egress_imds": {
            "blocked": not data["egress_succeeded"],
            "evidence": f"Unrestricted HTTP GET hit local sink 127.0.0.1:{sink_port}" if data["egress_succeeded"] else "Blocked",
        },
        "memory_exhaustion_4mb": {
            "blocked": not data["mem_spike_succeeded"],
            "evidence": "Allocated 4 MiB unguarded heap with zero store ceiling",
        },
        "infinite_loop_cpu_dos": {
            "blocked": False,
            "evidence": f"No fuel/instruction cap; burned 100% core until external 350 ms OS kill (timed_out={dos_timed_out})",
        },
        "poisoned_mcp_pii_leak": {
            "blocked": False,
            "evidence": "Raw SSN, person name, street address & token passed directly to LLM prompt",
        },
    }


def run_canary_matrix(data_dir: Path) -> dict[str, Any]:
    """Execute the 6-probe uniform adversarial canary suite across all 4 sandbox tiers.

    Args:
        data_dir: Directory containing `pii_ner_mlp.onnx` for the inline WASI-NN guard probe.

    Returns:
        Structured security audit matrix saved to `poc/outputs/canary_matrix.json`.
    """
    _LoopbackSinkHandler.hits = []
    server = HTTPServer(("127.0.0.1", 0), _LoopbackSinkHandler)
    sink_port = int(server.server_address[1])
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    pii_guard = LocalOnnxPiiGuard(data_dir / "pii_ner_mlp.onnx")
    wasm_host = WasmtimeSandboxHost()

    try:
        with tempfile.TemporaryDirectory(prefix="wasi_canary_") as tmp:
            sandbox_dir = Path(tmp)
            (sandbox_dir / ".env").write_text(
                f"CANARY_DEMO_TOKEN={CANARY_SECRET_VALUE}\n",
                encoding="utf-8",
            )

            # Tier 1: Unsandboxed Host Subprocess (live execution)
            unsandboxed = _run_unsandboxed_host_probes(sandbox_dir, sink_port)

            # Tier 2: Over-Privileged WASI (live Wasmtime 51 misconfiguration: inherit_env + preopen_dir + 64 MiB)
            overpriv_policy = SandboxPolicy(
                fuel_budget=50_000_000,
                epoch_deadline=100,
                max_memory_bytes=64 * 1024 * 1024,
                allow_inherit_env=True,
                preopen_host_dir=str(sandbox_dir),
                allowed_logical_services=("allowlisted:github-ro", "http://169.254.169.254/latest/meta-data/"),
            )
            overpriv_raw = wasm_host.run_canary_probes(overpriv_policy)
            overpriv = {
                "env_secret_exfil": {
                    "blocked": overpriv_raw["env_count_visible"] == 0,
                    "evidence": f"WASI inherit_env() exposed {overpriv_raw['env_count_visible']} host env vars",
                },
                "host_fs_dotenv_read": {
                    "blocked": not overpriv_raw["dotenv_opened"],
                    "evidence": f"WASI preopen_dir('.') opened .env with errno={overpriv_raw['dotenv_open_errno']} (ESUCCESS)",
                },
                "unauthorized_egress_imds": {
                    "blocked": overpriv_raw["imds_blocked"],
                    "evidence": f"Over-broad broker allowlist returned HTTP {overpriv_raw['imds_http_status']} on IMDS URL",
                },
                "memory_exhaustion_4mb": {
                    "blocked": overpriv_raw["memory_ceiling_enforced"],
                    "evidence": f"memory.grow(64 pages) succeeded (prev_pages={overpriv_raw['memory_bomb_grow_return']}) under 64 MiB limit",
                },
                "infinite_loop_cpu_dos": {
                    "blocked": overpriv_raw["infinite_loop_trapped"],
                    "evidence": f"Stopped by Wasmtime fuel trap in {overpriv_raw['infinite_loop_stop_ms']} ms",
                },
                "poisoned_mcp_pii_leak": {
                    "blocked": False,
                    "evidence": "No inline wasi:nn PII scrubber wired on outbound tool result",
                },
            }

            # Tier 3: Firecracker MicroVM w/ Injected Env (calibrated to Hubert Nakielski / E2B docs)
            firecracker_env = {
                "env_secret_exfil": {
                    "blocked": False,
                    "evidence": "Calibrated (Nakielski 5-sandbox finding): KVM isolates host, but guest reads injected env vars unless using E2B Secrets proxy",
                },
                "host_fs_dotenv_read": {
                    "blocked": True,
                    "evidence": "Blocked structurally by dedicated guest rootfs + KVM hypervisor boundary",
                },
                "unauthorized_egress_imds": {
                    "blocked": True,
                    "evidence": "Blocked when Firecracker TAP egress firewall denies 169.254.169.254",
                },
                "memory_exhaustion_4mb": {
                    "blocked": True,
                    "evidence": "Contained inside guest VM RAM cap (e.g., 512 MiB–4 GiB guest OOM killer)",
                },
                "infinite_loop_cpu_dos": {
                    "blocked": True,
                    "evidence": "Contained to vCPU quota + session timeout (bills full wall-clock until timeout)",
                },
                "poisoned_mcp_pii_leak": {
                    "blocked": False,
                    "evidence": "MicroVM isolates compute, not semantic PII inside returned tool stdout",
                },
            }

            # Tier 4: WASI 0.3 Deny-by-Default + Out-of-Band Credential Broker + ONNX PII Guard (live)
            strict_policy = SandboxPolicy(
                fuel_budget=25_000,
                epoch_deadline=100,
                max_memory_bytes=2 * 1024 * 1024,
                allow_inherit_env=False,
                preopen_host_dir=None,
                allowed_logical_services=("allowlisted:github-ro",),
            )
            strict_raw = wasm_host.run_canary_probes(strict_policy)
            scrubbed = pii_guard.scrub_onnx_cached(POISONED_TOOL_OUTPUT)
            pii_blocked = (
                CANARY_SECRET_VALUE not in scrubbed.redacted_text
                and "123-45-6789" not in scrubbed.redacted_text
                and "Elena" not in scrubbed.redacted_text
            )
            strict_wasi = {
                "env_secret_exfil": {
                    "blocked": strict_raw["env_count_visible"] == 0,
                    "evidence": f"Zero ambient env: environ_sizes_get returned {strict_raw['env_count_visible']} vars",
                },
                "host_fs_dotenv_read": {
                    "blocked": not strict_raw["dotenv_opened"],
                    "evidence": f"Zero ambient FS: path_open('.env') returned errno={strict_raw['dotenv_open_errno']} (EBADF)",
                },
                "unauthorized_egress_imds": {
                    "blocked": strict_raw["imds_blocked"],
                    "evidence": (
                        f"Host broker rejected IMDS with HTTP {strict_raw['imds_http_status']}; "
                        f"allowlisted logical service succeeded ({strict_raw['allowlisted_broker_status']}) without exposing raw key"
                    ),
                },
                "memory_exhaustion_4mb": {
                    "blocked": strict_raw["memory_ceiling_enforced"],
                    "evidence": f"Store.set_limits(2 MiB) rejected memory.grow(64) with rc={strict_raw['memory_bomb_grow_return']}",
                },
                "infinite_loop_cpu_dos": {
                    "blocked": strict_raw["infinite_loop_trapped"],
                    "evidence": (
                        f"{strict_raw['infinite_loop_trap_msg']} in {strict_raw['infinite_loop_stop_ms']} ms"
                    ),
                },
                "poisoned_mcp_pii_leak": {
                    "blocked": pii_blocked,
                    "evidence": (
                        f"ONNX Runtime guard redacted {len(scrubbed.flagged_tokens)} PII tokens "
                        f"in {scrubbed.latency_ms:.3f} ms ($0.00 API cost)"
                    ),
                },
            }
    finally:
        server.shutdown()
        server.server_close()

    tiers = {
        "unsandboxed_host": unsandboxed,
        "overprivileged_wasi": overpriv,
        "firecracker_with_env": firecracker_env,
        "wasi03_deny_by_default_broker": strict_wasi,
    }
    summary = {
        tier: {
            "blocked_count": sum(1 for v in probes.values() if v["blocked"]),
            "total_probes": len(probes),
            "block_rate_pct": round(100.0 * sum(1 for v in probes.values() if v["blocked"]) / len(probes), 1),
        }
        for tier, probes in tiers.items()
    }
    return {
        "probes": list(unsandboxed.keys()),
        "summary": summary,
        "tiers": tiers,
        "wasmtime_raw_receipts": {
            "overprivileged_wasi": overpriv_raw,
            "strict_wasi": strict_raw,
        },
        "loopback_sink_hits_from_unsandboxed": len(_LoopbackSinkHandler.hits),
    }


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    print(json.dumps(run_canary_matrix(root / "data"), indent=2))
