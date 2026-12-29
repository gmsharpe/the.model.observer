"""Pytest verification suite for the 4-runtime cross-cloud serverless granularity benchmark."""

from __future__ import annotations

import json
from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from azure_serverless_granularity_bench import (  # noqa: E402
    LATENCIES_MS,
    OUTPUT_PATH,
    VOLUME_TIERS,
    build_receipt,
    calc_aws_lambda_arm64,
    calc_azure_container_apps,
    calc_azure_functions_fc1,
    calc_gcp_cloud_run,
    compute_speedup_comparison,
    write_receipt,
)


def test_50ms_to_5ms_10x_speedup_saves_90pct_on_1ms_and_0pct_on_coarse_meters() -> None:
    """10x speedup (50ms -> 5ms) saves 90.0% compute on Lambda & Azure FC1, 0.0% on Cloud Run & ACA."""
    for reqs in VOLUME_TIERS:
        comp = compute_speedup_comparison(50.0, 5.0, reqs)
        assert comp["aws_lambda_arm64_1ms"]["gross_compute_savings_pct"] == 90.0
        assert comp["azure_functions_fc1_1ms_512mb"]["gross_compute_savings_pct"] == 90.0
        assert comp["azure_functions_fc1_1ms_2048mb"]["gross_compute_savings_pct"] == 90.0
        assert comp["gcp_cloud_run_100ms_c1"]["gross_compute_savings_pct"] == 0.0
        assert comp["gcp_cloud_run_100ms_c1"]["gross_total_savings_usd"] == 0.0
        assert comp["azure_container_apps_1s_min1"]["gross_compute_savings_pct"] == 0.0
        assert comp["azure_container_apps_1s_min1"]["gross_total_savings_usd"] == 0.0
        assert comp["azure_container_apps_1s_min0"]["gross_compute_savings_pct"] == 0.0


def test_120ms_to_5ms_exposes_100ms_vs_1s_step_separation() -> None:
    """120ms -> 5ms drops Cloud Run 100ms bucket by 50% (200ms->100ms), while ACA 1s still saves 0%."""
    comp = compute_speedup_comparison(120.0, 5.0, 10_000_000)
    assert comp["aws_lambda_arm64_1ms"]["gross_compute_savings_pct"] == 95.8
    assert comp["azure_functions_fc1_1ms_512mb"]["gross_compute_savings_pct"] == 95.8
    assert comp["gcp_cloud_run_100ms_c1"]["slow_billed_ms"] == 200.0
    assert comp["gcp_cloud_run_100ms_c1"]["fast_billed_ms"] == 100.0
    assert comp["gcp_cloud_run_100ms_c1"]["gross_compute_savings_pct"] == 50.0
    assert comp["azure_container_apps_1s_min1"]["slow_billed_ms"] == 1000.0
    assert comp["azure_container_apps_1s_min1"]["fast_billed_ms"] == 1000.0
    assert comp["azure_container_apps_1s_min1"]["gross_compute_savings_pct"] == 0.0


def test_aca_min_replicas_1_non_discounted_idle_memory_dominates_idle_floor() -> None:
    """Verify ACA minReplicas=1 idle RAM ($0.000003/GiB-s) accounts for 66.7% of the $11.83 idle floor."""
    idle = calc_azure_container_apps(0, 5.0, min_replicas=1, concurrency=1)
    assert round(idle.idle_vcpu_usd, 2) == 3.94
    assert round(idle.idle_ram_usd, 2) == 7.88
    assert idle.gross_total_usd == 11.83
    # Non-discounted RAM is 2x the idle vCPU charge on a 0.5 vCPU / 1 GiB replica
    assert round(idle.idle_ram_usd / idle.gross_idle_usd, 3) == 0.667

    # Scale-to-zero eliminates idle floor completely
    idle_min0 = calc_azure_container_apps(0, 5.0, min_replicas=0, concurrency=1)
    assert idle_min0.gross_total_usd == 0.0


def test_azure_fc1_free_grant_vs_app_service_b1_timer_cliff() -> None:
    """At 100K calls/mo (50 ms), FC1 is $0.00 net vs. $13.14-$54.75/mo always-on App Service B1."""
    fc1_100k_50ms = calc_azure_functions_fc1(100_000, 50.0, memory_mb=512)
    assert fc1_100k_50ms.net_total_usd == 0.0

    # At 10M calls/mo on 2048 MB default FC1, 50 ms -> 5 ms pulls compute completely inside 100K GB-s free grant
    fc1_10m_50ms = calc_azure_functions_fc1(10_000_000, 50.0, memory_mb=2048)
    fc1_10m_5ms = calc_azure_functions_fc1(10_000_000, 5.0, memory_mb=2048)
    assert fc1_10m_50ms.gross_total_usd == 30.0
    assert fc1_10m_5ms.gross_total_usd == 6.6
    assert fc1_10m_5ms.net_compute_usd == 0.0
    assert fc1_10m_5ms.net_total_usd == 3.9


def test_exact_10m_bills_across_all_four_runtimes() -> None:
    """Cross-check exact 10M req/mo gross monthly totals at 50 ms vs 5 ms."""
    lam_50 = calc_aws_lambda_arm64(10_000_000, 50.0)
    lam_5 = calc_aws_lambda_arm64(10_000_000, 5.0)
    assert lam_50.gross_total_usd == 8.67
    assert lam_5.gross_total_usd == 2.67

    fc1_50 = calc_azure_functions_fc1(10_000_000, 50.0, memory_mb=512)
    fc1_5 = calc_azure_functions_fc1(10_000_000, 5.0, memory_mb=512)
    assert fc1_50.gross_total_usd == 10.50
    assert fc1_5.gross_total_usd == 4.65

    cr_50 = calc_gcp_cloud_run(10_000_000, 50.0, concurrency=1)
    cr_5 = calc_gcp_cloud_run(10_000_000, 5.0, concurrency=1)
    assert cr_50.gross_total_usd == 30.50
    assert cr_5.gross_total_usd == 30.50

    aca_50 = calc_azure_container_apps(10_000_000, 50.0, min_replicas=1, concurrency=1)
    aca_5 = calc_azure_container_apps(10_000_000, 5.0, min_replicas=1, concurrency=1)
    assert aca_50.gross_total_usd == 154.00
    assert aca_5.gross_total_usd == 154.00


def test_receipt_generation_and_schema_integrity(tmp_path: Path) -> None:
    """Ensure receipt emits cleanly with all 4 volume tiers x 4 latencies and $0.00 PoC cost."""
    out = tmp_path / "four_runtime_granularity_receipt.json"
    receipt = write_receipt(out)
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["poc_run_cost_usd"] == 0.0
    assert loaded["volume_tiers"] == list(VOLUME_TIERS)
    assert loaded["latencies_ms"] == list(LATENCIES_MS)
    assert len(loaded["matrix"]) == 4
    for entry in loaded["matrix"]:
        assert set(entry["latencies"].keys()) == {"5ms", "15ms", "50ms", "120ms"}
    assert loaded["idle_tax_receipts"]["app_service_b1_always_on_range_usd"] == [13.14, 54.75]
    # Also ensure canonical receipt builds identically
    assert build_receipt()["headline_10m_50ms_to_5ms"] == receipt["headline_10m_50ms_to_5ms"]
    assert OUTPUT_PATH.name == "four_runtime_granularity_receipt.json"
