#!/usr/bin/env python3
"""AWS Cost Explorer FinOps Attribution Auditor & Tag Activator.

Reconciles real AWS billed spend across our meticulous 6-key lowercase tag taxonomy:
  - `project = medium-poc`        (Global sum of all PoC work)
  - `article = <slug>`            (Exact per-article PoC spend)
  - `cost_center = the-model-observer`
  - `wave = wave-a|b|c|d|bootstrap`
  - `ephemeral = true`
  - `managed_by = terraform`

Also compares:
  1. PoC-only spend (`project=medium-poc`) against `TMO_GLOBAL_MONTHLY_BUDGET_USD`
  2. Whole-account spend (PoCs + non-PoC workloads combined) against `TMO_ACCOUNT_TOTAL_CEILING_USD` ($100/mo)
  3. Per-article spend breakdown (`GroupBy TAG:article`) once AWS Billing indexes the `article` tag.

Usage:
  python shared/poc_tools/aws_cost_audit.py report
  python shared/poc_tools/aws_cost_audit.py activate-tags
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from budget_guard import default_vault_path, load_budget_policy  # noqa: E402

FINOPS_TAG_KEYS = ["project", "article", "cost_center", "wave", "ephemeral", "managed_by"]


def _aws_admin_env() -> dict[str, str]:
    """Load AWS credentials into subprocess env ONLY (never echoed)."""
    env = os.environ.copy()
    vp = default_vault_path()
    if vp.exists():
        kv: dict[str, str] = {}
        for line in vp.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            kv[k.strip()] = v.strip().strip('"').strip("'")
        if kv.get("TMO_AWS_ADMIN_PROFILE"):
            env["AWS_PROFILE"] = kv["TMO_AWS_ADMIN_PROFILE"]
            env.pop("AWS_ACCESS_KEY_ID", None)
            env.pop("AWS_SECRET_ACCESS_KEY", None)
        elif kv.get("TMO_AWS_ADMIN_ACCESS_KEY_ID") and kv.get("TMO_AWS_ADMIN_SECRET_ACCESS_KEY"):
            env.pop("AWS_PROFILE", None)
            env["AWS_ACCESS_KEY_ID"] = kv["TMO_AWS_ADMIN_ACCESS_KEY_ID"]
            env["AWS_SECRET_ACCESS_KEY"] = kv["TMO_AWS_ADMIN_SECRET_ACCESS_KEY"]
    env.pop("AWS_SESSION_TOKEN", None)
    env["AWS_DEFAULT_REGION"] = "us-east-1"
    return env


def _run_aws_json(args: list[str], env: dict[str, str]) -> dict[str, Any]:
    proc = subprocess.run(["aws", *args, "--output", "json"], capture_output=True, text=True, env=env, timeout=30)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip())
    return json.loads(proc.stdout)


def cmd_activate_tags() -> int:
    """Inspect all 6 FinOps Cost Allocation Tags in AWS Billing and activate any discovered Inactive ones."""
    env = _aws_admin_env()
    listed = _run_aws_json(["ce", "list-cost-allocation-tags", "--tag-keys", *FINOPS_TAG_KEYS], env)
    found = {t["TagKey"]: t["Status"] for t in listed.get("CostAllocationTags", [])}
    to_activate = [k for k, st in found.items() if st != "Active"]
    not_yet_indexed = [k for k in FINOPS_TAG_KEYS if k not in found]

    activated: list[str] = []
    if to_activate:
        entries = [f"TagKey={k},Status=Active" for k in to_activate]
        resp = _run_aws_json(["ce", "update-cost-allocation-tags-status", "--cost-allocation-tags-status", *entries], env)
        if not resp.get("Errors"):
            activated = to_activate

    print(
        json.dumps(
            {
                "mandatory_tags": FINOPS_TAG_KEYS,
                "discovered_status": found,
                "newly_activated": activated,
                "pending_aws_24h_indexing": not_yet_indexed,
            },
            indent=2,
        )
    )
    return 0


def cmd_report() -> int:
    """Query Month-To-Date AWS Cost Explorer grouped by project, article, and whole-account ceiling."""
    env = _aws_admin_env()
    now = datetime.now(timezone.utc)
    start = now.strftime("%Y-%m-01")
    # CE End date is exclusive; use tomorrow UTC so today is included
    end_dt = datetime.fromtimestamp(now.timestamp() + 86400, tz=timezone.utc)
    end = end_dt.strftime("%Y-%m-%d")

    # 1. Total Account MTD spend (PoC + non-PoC combined)
    total_resp = _run_aws_json(
        [
            "ce",
            "get-cost-and-usage",
            "--time-period",
            f"Start={start},End={end}",
            "--granularity",
            "MONTHLY",
            "--metrics",
            "UnblendedCost",
        ],
        env,
    )
    account_total = round(
        sum(float(r["Total"]["UnblendedCost"]["Amount"]) for r in total_resp.get("ResultsByTime", [])), 4
    )

    # 2. Grouped by `project` tag (separates medium-poc from non-PoC)
    by_proj_resp = _run_aws_json(
        [
            "ce",
            "get-cost-and-usage",
            "--time-period",
            f"Start={start},End={end}",
            "--granularity",
            "MONTHLY",
            "--metrics",
            "UnblendedCost",
            "--group-by",
            "Type=TAG,Key=project",
        ],
        env,
    )
    by_project: dict[str, float] = {}
    for period in by_proj_resp.get("ResultsByTime", []):
        for grp in period.get("Groups", []):
            key = grp["Keys"][0] or "untagged"
            amt = round(float(grp["Metrics"]["UnblendedCost"]["Amount"]), 4)
            by_project[key] = round(by_project.get(key, 0.0) + amt, 4)

    # 3. Grouped by `article` tag (per-article PoC attribution)
    by_article: dict[str, float] = {}
    try:
        by_art_resp = _run_aws_json(
            [
                "ce",
                "get-cost-and-usage",
                "--time-period",
                f"Start={start},End={end}",
                "--granularity",
                "MONTHLY",
                "--metrics",
                "UnblendedCost",
                "--group-by",
                "Type=TAG,Key=article",
            ],
            env,
        )
        for period in by_art_resp.get("ResultsByTime", []):
            for grp in period.get("Groups", []):
                key = grp["Keys"][0] or "untagged"
                amt = round(float(grp["Metrics"]["UnblendedCost"]["Amount"]), 4)
                if amt > 0 or key != "article$":
                    by_article[key] = round(by_article.get(key, 0.0) + amt, 4)
    except RuntimeError as exc:
        by_article = {"_note": f"article tag pending AWS 24h activation: {str(exc)[:120]}"}  # type: ignore[dict-item]

    policy = load_budget_policy()
    account_ceiling = 100.0
    raw_ceil = os.environ.get("TMO_ACCOUNT_TOTAL_CEILING_USD", "").strip()
    if not raw_ceil:
        vp = default_vault_path()
        if vp.exists():
            for line in vp.read_text(encoding="utf-8", errors="ignore").splitlines():
                s = line.strip()
                if s.startswith("TMO_ACCOUNT_TOTAL_CEILING_USD="):
                    raw_ceil = s.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    if raw_ceil:
        try:
            parsed_ceil = float(raw_ceil)
            if parsed_ceil > 0:
                account_ceiling = parsed_ceil
        except ValueError:
            pass
    poc_usd = by_project.get("project$medium-poc", 0.0)
    print(
        json.dumps(
            {
                "period": f"{start} .. {end} (UTC)",
                "account_total_mtd_usd": account_total,
                "account_ceiling_usd": account_ceiling,
                "account_ceiling_pct_used": round((account_total / max(account_ceiling, 0.01)) * 100.0, 2),
                "poc_only_mtd_usd": poc_usd,
                "poc_budget_usd": policy.global_monthly_budget_usd,
                "non_poc_mtd_usd": round(max(0.0, account_total - poc_usd), 4),
                "by_project_tag": by_project,
                "by_article_tag": by_article,
            },
            indent=2,
        )
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AWS Cost Explorer meticulous tag spend auditor.")
    parser.add_argument("command", choices=["report", "activate-tags"])
    args = parser.parse_args(argv)
    if args.command == "activate-tags":
        return cmd_activate_tags()
    return cmd_report()


if __name__ == "__main__":
    raise SystemExit(main())
