"""Unit tests verifying deterministic invariants for Audit 3 (Netflix vs Microsoft Foundry Governance)."""

from __future__ import annotations

from governance_shootout import compute_governance_finops_cliff, run_six_scenario_threat_suite


def test_threat_suite_exposes_foundry_overgrant_and_hybrid_full_catch() -> None:
    res = run_six_scenario_threat_suite()
    by_id = {s["id"]: s for s in res["scenarios"]}
    assert by_id["S2"]["foundry_blocked"] is False  # Data Contributor allows DELETE
    assert by_id["S2"]["hybrid_blocked"] is True    # Custom NotDataActions blocks DELETE (403)
    assert by_id["S3"]["foundry_blocked"] is False  # Shared Project MI allows cross-agent HR read
    assert by_id["S3"]["hybrid_blocked"] is True    # Scoped Agent Identity blocks cross-index read (403)
    assert by_id["S4"]["foundry_blocked"] is True   # Offline aud check returns 401
    assert res["threat_suite_catch"] if False else res["catch_rates_pct"]["hybrid_defense_in_depth"] == 100.0


def test_governance_finops_cliff_scales_linearly_on_basic_sku() -> None:
    res = compute_governance_finops_cliff()
    f50 = next(x for x in res["finops_tiers"] if x["agent_projects"] == 50)
    assert f50["foundry_basic_mi_all_usd"] == 3750.0
    assert f50["hybrid_right_sized_usd"] < f50["foundry_basic_mi_all_usd"] * 0.6
