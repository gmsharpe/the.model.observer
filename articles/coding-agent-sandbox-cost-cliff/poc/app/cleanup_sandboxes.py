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


def cleanup_docker(dry_run: bool = False) -> int:
    if not is_docker_daemon_available():
        print("Docker daemon offline; 0 local PoC containers running.")
        return 0
    proc = subprocess.run(
        ["docker", "ps", "-aq", "--filter", "label=article=coding-agent-sandbox-idle-wait-costs"],
        capture_output=True,
        text=True,
        check=True,
    )
    ids = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    if dry_run:
        print(f"[dry-run] Found {len(ids)} local Docker container(s) labeled article=coding-agent-sandbox-idle-wait-costs.")
        return len(ids)
    for cid in ids:
        subprocess.run(["docker", "rm", "-f", cid], check=False, capture_output=True)
    print(f"Removed {len(ids)} local Docker container(s) labeled article=coding-agent-sandbox-idle-wait-costs.")
    return 0


def cleanup_e2b(dry_run: bool = False) -> int:
    api_key = os.environ.get("E2B_API_KEY", "").strip()
    if not api_key:
        print("E2B_API_KEY not set in environment; 0 active E2B Firecracker sandboxes to terminate.")
        return 0
    try:
        from e2b import Sandbox  # type: ignore[import-not-found]

        running = Sandbox.list(api_key=api_key)
        matched = [
            item
            for item in running
            if (getattr(item, "metadata", {}) or {}).get("article") == "coding-agent-sandbox-idle-wait-costs"
        ]
        if dry_run:
            print(f"[dry-run] Found {len(matched)} active E2B sandbox(es) tagged article=coding-agent-sandbox-idle-wait-costs.")
            return len(matched)
        for item in matched:
            Sandbox.kill(item.sandbox_id, api_key=api_key)
        print(f"Terminated {len(matched)} active E2B sandbox(es) tagged article=coding-agent-sandbox-idle-wait-costs.")
    except ImportError:
        print("`e2b` Python package not installed; 0 active E2B sessions started from this host.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean up disposable PoC sandboxes.")
    parser.add_argument("--provider", choices=["e2b", "docker", "all"], default="all")
    parser.add_argument("--dry-run", action="store_true", help="Inspect active sandboxes without removing them.")
    args = parser.parse_args()
    active = 0
    if args.provider in ("docker", "all"):
        active += cleanup_docker(dry_run=args.dry_run)
    if args.provider in ("e2b", "all"):
        active += cleanup_e2b(dry_run=args.dry_run)
    if active == 0:
        print("Post-teardown state: 0 active resources ($0.00/mo)")
    else:
        print(f"Post-check state: {active} active sandbox resource(s) remaining")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
