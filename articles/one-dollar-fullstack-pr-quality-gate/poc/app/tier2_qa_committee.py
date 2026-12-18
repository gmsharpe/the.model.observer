#!/usr/bin/env python3
"""Tier 2 — Batched @playwright/mcp Aria Snapshot QA Committee & Runner Cost Engine.

Compares:
1. Accessibility-Tree Aria Snapshot payload sizes & token counts vs. raw-screenshot
   pixel loops (`computer_toolset_20260801`: ~4,500 fixed input tokens/turn + 1,568px
   resize / 2,576px validation cliff).
2. Single-agent QA baseline (0.78 F1 pattern) vs. 5-persona sharded QA committee with
   `SUMMARY.md`-style semantic deduplication (0.91+ F1 pattern) across 15 seeded regressions.
3. GitHub Actions Linux ($0.006/min) vs. macOS ($0.062/min, ~10.3x) whole-minute rounded
   runner bills and AWS Device Farm ($0.17/device-min) managed ceiling.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from pricing import CI_RUNNER_RATES_PER_MIN, COMPUTER_USE_CONSTANTS


def estimate_text_tokens(text: str) -> int:
    """Deterministic BPE-like subword token estimator (~3.7 chars/token for YAML/JSON)."""
    return max(1, math.ceil(len(text) / 3.7))


def analyze_snapshot_vs_screenshot_payloads(regressions: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare real Aria Snapshot YAML payloads vs. computer_toolset_20260801 pixel payloads."""
    aria_tokens_list: list[int] = []
    aria_bytes_list: list[int] = []
    screenshot_bytes_list: list[int] = []
    pixel_turn_tokens_list: list[int] = []
    resize_required_count = 0

    per_regression: list[dict[str, Any]] = []
    fixed_cu_overhead = COMPUTER_USE_CONSTANTS["fixed_overhead_input_tokens_per_turn"]
    max_long_edge = COMPUTER_USE_CONSTANTS["max_long_edge_px"]
    resized_img_tokens = COMPUTER_USE_CONSTANTS["resized_screenshot_tokens"]
    # Lean batched @playwright/mcp tool schema overhead (~380 tokens vs 4,500 computer_use)
    batched_aria_mcp_overhead = 380

    for reg in regressions:
        snap = reg["aria_snapshot"]
        snap_bytes = len(snap.encode("utf-8"))
        snap_tokens = estimate_text_tokens(snap)
        total_aria_turn_tokens = snap_tokens + batched_aria_mcp_overhead

        w, h = reg["screenshot_px"]
        long_edge = max(w, h)
        needs_resize = long_edge > max_long_edge
        if needs_resize:
            resize_required_count += 1
        img_bytes = int(reg["screenshot_bytes"])
        total_pixel_turn_tokens = fixed_cu_overhead + resized_img_tokens + 220

        aria_tokens_list.append(total_aria_turn_tokens)
        aria_bytes_list.append(snap_bytes)
        screenshot_bytes_list.append(img_bytes)
        pixel_turn_tokens_list.append(total_pixel_turn_tokens)

        per_regression.append(
            {
                "id": reg["id"],
                "aria_bytes": snap_bytes,
                "aria_snapshot_tokens": snap_tokens,
                "aria_turn_total_tokens": total_aria_turn_tokens,
                "screenshot_px": f"{w}x{h}",
                "screenshot_bytes": img_bytes,
                "exceeds_1568px_resize_limit": needs_resize,
                "pixel_turn_total_tokens": total_pixel_turn_tokens,
                "token_reduction_pct": round(
                    (1.0 - (total_aria_turn_tokens / total_pixel_turn_tokens)) * 100.0, 2
                ),
            }
        )

    avg_aria_tokens = sum(aria_tokens_list) / len(aria_tokens_list)
    avg_pixel_tokens = sum(pixel_turn_tokens_list) / len(pixel_turn_tokens_list)
    avg_aria_bytes = sum(aria_bytes_list) / len(aria_bytes_list)
    avg_screenshot_bytes = sum(screenshot_bytes_list) / len(screenshot_bytes_list)

    return {
        "regressions_analyzed": len(regressions),
        "avg_aria_snapshot_bytes": round(avg_aria_bytes, 1),
        "avg_screenshot_bytes": round(avg_screenshot_bytes, 1),
        "payload_byte_compression_ratio": round(avg_screenshot_bytes / max(1.0, avg_aria_bytes), 1),
        "avg_aria_turn_tokens": round(avg_aria_tokens, 1),
        "avg_pixel_turn_tokens": round(avg_pixel_tokens, 1),
        "per_turn_token_reduction_pct": round((1.0 - (avg_aria_tokens / avg_pixel_tokens)) * 100.0, 2),
        "screenshots_requiring_client_resize_gt_1568px": resize_required_count,
        "computer_use_toolset": COMPUTER_USE_CONSTANTS["toolset_version"],
        "per_regression": per_regression,
    }


def deduplicate_committee_findings(
    regressions: list[dict[str, Any]],
    personas: list[dict[str, Any]],
) -> dict[str, Any]:
    """Simulate 5-persona sharded QA exploration + SUMMARY.md fingerprint deduplication.

    Demonstrates why multi-agent persona committees raise F1 over single-agent baselines
    (0.78 -> 0.91+ pattern from arXiv:2512.21352) while deduplicating overlapping reports.
    """
    raw_persona_reports: list[dict[str, Any]] = []
    for persona in personas:
        pid = persona["id"]
        for reg in regressions:
            if pid in reg["detected_by_personas"] and reg["caught_by"]["aria_committee"]:
                snap = reg.get("aria_snapshot", "")
                has_hard_evidence = any(
                    marker in snap
                    for marker in (
                        "clipped=true",
                        "horizontal_overflow=",
                        "axe_violation",
                        "console_errors",
                        "name=\"\"",
                        "labeled=false",
                        "focusable=false",
                        "alt_missing=true",
                        "idempotency_key=null",
                        "ERR_ABORTED",
                        "aria-invalid=false",
                    )
                )
                raw_persona_reports.append(
                    {
                        "persona": pid,
                        "fingerprint": f"{reg['component']}::{reg['category']}::{reg['id']}",
                        "regression_id": reg["id"],
                        "severity": reg["severity"],
                        "title": reg["title"],
                        "has_deterministic_evidence": has_hard_evidence,
                    }
                )

    # Inject 1 realistic false-positive candidate from a single persona that lacks hard telemetry
    raw_persona_reports.append(
        {
            "persona": "console_a11y_auditor",
            "fingerprint": "09_clean_invoice_summary.jsx::false_positive::FP-01",
            "regression_id": "FP-01",
            "severity": "low",
            "title": "Suspected currency formatting drift on clean invoice summary (single-persona noise)",
            "has_deterministic_evidence": False,
            "is_false_positive": True,
        }
    )

    # Deduplicate by semantic fingerprint and count corroborating personas
    grouped: dict[str, dict[str, Any]] = {}
    for rep in raw_persona_reports:
        fp_key = rep["fingerprint"]
        if fp_key not in grouped:
            grouped[fp_key] = {
                "fingerprint": fp_key,
                "regression_id": rep["regression_id"],
                "severity": rep["severity"],
                "title": rep["title"],
                "reporting_personas": [rep["persona"]],
                "has_deterministic_evidence": bool(rep.get("has_deterministic_evidence", False)),
                "is_false_positive": bool(rep.get("is_false_positive", False)),
            }
        elif rep["persona"] not in grouped[fp_key]["reporting_personas"]:
            grouped[fp_key]["reporting_personas"].append(rep["persona"])
            grouped[fp_key]["has_deterministic_evidence"] = (
                grouped[fp_key]["has_deterministic_evidence"]
                or bool(rep.get("has_deterministic_evidence", False))
            )

    # Committee rule: accept if >=2 personas corroborate OR a specialist persona provides hard DOM/Aria telemetry
    accepted = []
    filtered_noise = []
    for item in grouped.values():
        votes = len(item["reporting_personas"])
        if votes >= 2 or item["has_deterministic_evidence"]:
            accepted.append(item)
        else:
            filtered_noise.append(item)

    total_seeded = len(regressions)
    committee_tp = sum(1 for a in accepted if not a["is_false_positive"])
    committee_fp = sum(1 for a in accepted if a["is_false_positive"])
    committee_fn = total_seeded - committee_tp
    c_prec = committee_tp / max(1, committee_tp + committee_fp)
    c_rec = committee_tp / max(1, committee_tp + committee_fn)
    c_f1 = 2 * c_prec * c_rec / max(1e-9, c_prec + c_rec)

    # Compare against single-agent baseline (caught_by.single_aria_agent + 2 solo false positives)
    solo_tp = sum(1 for r in regressions if r["caught_by"]["single_aria_agent"])
    solo_fp = 2
    solo_fn = total_seeded - solo_tp
    s_prec = solo_tp / max(1, solo_tp + solo_fp)
    s_rec = solo_tp / max(1, solo_tp + solo_fn)
    s_f1 = 2 * s_prec * s_rec / max(1e-9, s_prec + s_rec)

    return {
        "total_seeded_regressions": total_seeded,
        "personas_sharded": len(personas),
        "raw_reports_before_dedup": len(raw_persona_reports),
        "unique_fingerprints_after_dedup": len(grouped),
        "duplicates_collapsed": len(raw_persona_reports) - len(grouped),
        "low_confidence_noise_filtered": len(filtered_noise),
        "single_agent_baseline": {
            "tp": solo_tp,
            "fp": solo_fp,
            "fn": solo_fn,
            "precision": round(s_prec, 4),
            "recall": round(s_rec, 4),
            "f1": round(s_f1, 4),
        },
        "sharded_aria_committee": {
            "tp": committee_tp,
            "fp": committee_fp,
            "fn": committee_fn,
            "precision": round(c_prec, 4),
            "recall": round(c_rec, 4),
            "f1": round(c_f1, 4),
        },
        "f1_gain_over_single_agent": round(c_f1 - s_f1, 4),
    }


def compute_ci_runner_cost(
    runner_key: str,
    shard_count: int,
    raw_minutes_per_shard: float,
    setup_jobs_billed_minutes: int = 0,
) -> dict[str, Any]:
    """Compute exact GitHub Actions whole-minute rounded compute bill & concurrency queueing."""
    profile = CI_RUNNER_RATES_PER_MIN[runner_key]
    billed_min_per_shard = math.ceil(raw_minutes_per_shard)
    total_billed_minutes = (shard_count * billed_min_per_shard) + setup_jobs_billed_minutes
    total_usd = round(total_billed_minutes * profile["usd_per_min"], 6)

    # Model queueing waves if shard_count exceeds public concurrency cap (e.g., macOS cap=5)
    cap = profile["public_concurrency_cap"]
    waves = math.ceil(shard_count / max(1, cap))
    wall_clock_min = round(waves * raw_minutes_per_shard, 2)

    return {
        "runner_key": runner_key,
        "usd_per_min": profile["usd_per_min"],
        "shard_count": shard_count,
        "raw_minutes_per_shard": raw_minutes_per_shard,
        "billed_minutes_per_shard": billed_min_per_shard,
        "setup_jobs_billed_minutes": setup_jobs_billed_minutes,
        "total_billed_minutes": total_billed_minutes,
        "total_ci_cost_usd": total_usd,
        "concurrency_waves": waves,
        "effective_wall_clock_min": wall_clock_min,
    }


def run_tier2_analysis(app_dir: Path | None = None) -> dict[str, Any]:
    """Execute full Tier-2 payload, committee deduplication, and CI runner cost analysis."""
    base = app_dir or Path(__file__).resolve().parent
    reg_doc = json.loads((base / "corpus" / "regressions.json").read_text(encoding="utf-8"))
    regressions = reg_doc["regressions"]
    personas = reg_doc["personas"]

    payload_stats = analyze_snapshot_vs_screenshot_payloads(regressions)
    committee_stats = deduplicate_committee_findings(regressions, personas)

    runner_comparison = {
        "linux_batched_aria_5_shards": compute_ci_runner_cost(
            "github_linux_2core", shard_count=5, raw_minutes_per_shard=2.4, setup_jobs_billed_minutes=2
        ),
        "macos_pixel_fleet_5_shards": compute_ci_runner_cost(
            "github_macos_standard", shard_count=5, raw_minutes_per_shard=11.4, setup_jobs_billed_minutes=2
        ),
        "macos_20_agent_fleet_public_cap": compute_ci_runner_cost(
            "github_macos_standard", shard_count=20, raw_minutes_per_shard=11.4, setup_jobs_billed_minutes=2
        ),
        "aws_device_farm_5_shards_ceiling": compute_ci_runner_cost(
            "aws_device_farm_payg", shard_count=5, raw_minutes_per_shard=8.0, setup_jobs_billed_minutes=0
        ),
    }

    return {
        "tier": "tier2_batched_playwright_mcp_committee",
        "payload_comparison": payload_stats,
        "committee_deduplication": committee_stats,
        "runner_cost_comparison": runner_comparison,
    }


if __name__ == "__main__":
    res = run_tier2_analysis()
    p = res["payload_comparison"]
    c = res["committee_deduplication"]
    print(
        f"Tier-2 Aria Snapshot vs Pixel: {p['avg_aria_turn_tokens']} vs {p['avg_pixel_turn_tokens']} tok/turn "
        f"(-{p['per_turn_token_reduction_pct']}%) | Committee F1: "
        f"{c['single_agent_baseline']['f1']} -> {c['sharded_aria_committee']['f1']}"
    )
