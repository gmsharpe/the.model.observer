#!/usr/bin/env python3
"""Teardown helper cleaning up any lingering E2B Firecracker sessions or PoC Docker containers."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

POC_ROOT = Path(__file__).resolve().parents[1]
if str(POC_ROOT) not in sys.path:
    sys.path.insert(0, str(POC_ROOT))

from app.adapters.local_docker import is_docker_daemon_available  # noqa: E402


def cleanup_docker() -> int:
    if not is_docker_daemon_available():
        print("Docker daemon offline; 0 local PoC containers running.")
        return 0
    proc = subprocess.run(
        ["docker", "ps", "-aq", "--filter", "label=article=coding-agent-sandbox-cost-cliff"],
        capture_output=True,
        text=True,
        check=True,
    )
    ids = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    for cid in ids:
        subprocess.run(["docker", "rm", "-f", cid], check=False, capture_output=True)
    print(f"Removed {len(ids)} local Docker container(s) labeled article=coding-agent-sandbox-cost-cliff.")
    return 0


def cleanup_e2b() -> int:
    api_key = os.environ.get("E2B_API_KEY", "").strip()
    if not api_key:
        print("E2B_API_KEY not set in environment; 0 active E2B Firecracker sandboxes to terminate.")
        return 0
    try:
        from e2b import Sandbox  # type: ignore[import-not-found]

        running = Sandbox.list(api_key=api_key)
        killed = 0
        for item in running:
            meta = getattr(item, "metadata", {}) or {}
            if meta.get("article") == "coding-agent-sandbox-cost-cliff":
                Sandbox.kill(item.sandbox_id, api_key=api_key)
                killed += 1
        print(f"Terminated {killed} active E2B sandbox(es) tagged article=coding-agent-sandbox-cost-cliff.")
    except ImportError:
        print("`e2b` Python package not installed; 0 active E2B sessions started from this host.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean up disposable PoC sandboxes.")
    parser.add_argument("--provider", choices=["e2b", "docker", "all"], default="all")
    args = parser.parse_args()
    if args.provider in ("docker", "all"):
        cleanup_docker()
    if args.provider in ("e2b", "all"):
        cleanup_e2b()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
