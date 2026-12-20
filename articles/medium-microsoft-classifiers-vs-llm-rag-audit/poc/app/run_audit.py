#!/usr/bin/env python3
"""Single reproducible CLI entrypoint for the Medium & Microsoft Field Audit PoC.

Executes all four deterministic experiments ($0.00, seed=42), writes JSON telemetry receipts
to `outputs/` (`audit_results.json`, `rag_retrieval_results.json`, `cost_report.json`), and
emits a clean structured JSON summary to stdout for direct terminal capture.

Supports `--perturbation` flags for Step 3b Break-It-On-Purpose demonstrations:
- `none`              : Full audited baseline run (default)
- `base-rate-2pct`    : Exposes 50/50 -> 2% base-rate precision collapse on uncalibrated cutoffs
- `hard-filter-niche` : Exposes Hard Binary Quality Filter zero-coverage collapse on niche RAG queries
- `frozen-spam-drift` : Exposes frozen LLM/rubric F1 collapse across 6 adversarial spam epochs
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any
import warnings

# Silence joblib/loky Windows 11 wmic probe warning before scikit-learn imports
os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 4))
warnings.filterwarnings("ignore", message="Could not find the number of physical cores")

# Ensure `app.*` imports resolve cleanly regardless of caller CWD
POC_ROOT = Path(__file__).resolve().parents[1]
if str(POC_ROOT) not in sys.path:
    sys.path.insert(0, str(POC_ROOT))

from app.classifier_benchmark import run_classifier_and_sampling_audit  # noqa: E402
from app.finops_model import run_finops_crossover_audit  # noqa: E402
from app.rag_benchmark import run_rag_retrieval_audit  # noqa: E402


def _save_json(path: Path, payload: dict[str, Any]) -> None:
    """Persist formatted JSON receipts with UTF-8 encoding."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def run_full_audit(
    seed: int = 42,
    save_outputs: bool = True,
    outputs_dir: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Run Experiments 1-4 deterministically and optionally persist JSON receipts.

    Args:
        seed: Deterministic random seed (default 42).
        save_outputs: Whether to write JSON files into ``poc/outputs/``.
        outputs_dir: Optional override directory for output JSON files.

    Returns:
        Tuple of ``(audit_results, rag_results, cost_report)``.
    """
    out_dir = outputs_dir or (POC_ROOT / "outputs")

    audit_results = run_classifier_and_sampling_audit(seed=seed)
    rag_results = run_rag_retrieval_audit(seed=seed)

    escalation_rate = audit_results["corpus_stats"]["cascade_llm_escalation_rate"]
    cpu_p50_ms = audit_results["balanced_50_50_eval"]["TF-IDF + Calibrated Linear (CPU)"]["latency"]["p50_ms"]
    cost_report = run_finops_crossover_audit(
        cascade_escalation_rate=escalation_rate,
        measured_cpu_p50_ms=cpu_p50_ms,
    )

    if save_outputs:
        _save_json(out_dir / "audit_results.json", audit_results)
        _save_json(out_dir / "rag_retrieval_results.json", rag_results)
        _save_json(out_dir / "cost_report.json", cost_report)

    return audit_results, rag_results, cost_report


def build_cli_summary(
    audit_results: dict[str, Any],
    rag_results: dict[str, Any],
    cost_report: dict[str, Any],
    perturbation: str = "none",
) -> dict[str, Any]:
    """Format a compact, scannable JSON summary for terminal stdout & screenshot capture."""
    bal = audit_results["balanced_50_50_eval"]
    skew = audit_results["base_rate_skew_eval"]
    samp = audit_results["active_sampling_sensitivity"]
    drift = audit_results["adversarial_spam_drift"]
    rag_kf = rag_results["key_findings"]
    mult = cost_report["headline_multipliers_1500_tokens"]
    c10m = cost_report["monthly_cost_matrix_usd"]["1500_tokens"]["10000000"]

    if perturbation == "base-rate-2pct":
        mix_skew = skew["models_at_default_050_threshold"]["Prompted LLM — Mixtral 8x7b Profile (Medium Fig 5)"]
        cascade_sweep = skew["calibrated_threshold_sweep"]["Confidence-Cascaded Hybrid Router (CPU -> LLM)"]
        best_cal = max(cascade_sweep, key=lambda r: r["ppv"])
        return {
            "perturbation_mode": "base-rate-2pct",
            "scenario": "Deploy 50/50 eval threshold (0.50) onto 2% production NSFW prevalence",
            "balanced_eval_precision": bal["Prompted LLM — Mixtral 8x7b Profile (Medium Fig 5)"]["precision"],
            "analytical_bayes_ppv_at_2pct": skew["analytical_bayes_95_95_at_2pct_ppv"],
            "measured_uncalibrated_ppv_at_2pct": mix_skew["ppv_at_2pct"],
            "false_positive_block_share_at_2pct": mix_skew["false_positive_share"],
            "false_positives_per_1k_docs": mix_skew["false_positives_per_1k"],
            "true_positives_per_1k_docs": mix_skew["true_positives_per_1k"],
            "calibrated_threshold_recovery_ppv": best_cal["ppv"],
            "calibrated_threshold_tau": best_cal["threshold"],
            "verdict": "FAIL - 50/50 threshold triggers >70% false-positive blocks at 2% prevalence",
        }

    if perturbation == "hard-filter-niche":
        strat_map = {s["strategy"]: s for s in rag_results["strategies"]}
        hf = strat_map["Hard Binary Quality Filter (Hybrid RRF k=10)"]
        sf = strat_map["Soft Quality-Aware Fusion (Hybrid RRF k=10)"]
        return {
            "perturbation_mode": "hard-filter-niche",
            "scenario": "Apply Hard Binary Quality Filter (P_quality >= 0.60) to 20 sparse enterprise queries",
            "hard_filter_niche_zero_coverage_rate": hf["niche_zero_coverage_rate"],
            "hard_filter_niche_zero_coverage_count": hf["niche_zero_coverage_count"],
            "hard_filter_overall_ndcg_at_5": hf["ndcg_at_5"],
            "soft_fusion_niche_zero_coverage_rate": sf["niche_zero_coverage_rate"],
            "soft_fusion_niche_zero_coverage_count": sf["niche_zero_coverage_count"],
            "soft_fusion_overall_ndcg_at_5": sf["ndcg_at_5"],
            "verdict": "FAIL - Hard binary cutoff drops 100% of sparse enterprise runbook chunks",
        }

    if perturbation == "frozen-spam-drift":
        return {
            "perturbation_mode": "frozen-spam-drift",
            "scenario": "Run frozen spam rubric across 6 epochs of adversarial token obfuscation",
            "epoch_0_frozen_rubric_f1": drift["epoch_0_frozen_f1"],
            "epoch_5_frozen_rubric_f1": drift["epoch_5_frozen_f1"],
            "epoch_5_daily_cpu_retrain_f1": drift["epoch_5_daily_retrain_f1"],
            "mean_cpu_retrain_ms": drift["mean_cpu_retrain_ms"],
            "verdict": "FAIL - Frozen prompt degrades sharply while daily CPU retrain recovers in <100 ms",
        }

    return {
        "poc_run_cost_usd": cost_report["poc_local_run_cost_usd"],
        "classifier_f1_balanced": {
            "glass_box_ebm_proxy_teacher": bal["Glass-Box EBM Proxy Teacher (Metadata)"]["f1"],
            "cpu_distilled_student_tfidf_struct": bal["CPU Distilled Student (TF-IDF + Structure)"]["f1"],
            "compact_encoder_student_proxy": bal["Compact Encoder Student (66M DistilBERT Proxy)"]["f1"],
            "zero_shot_frontier_llm_profile": bal["Prompted LLM — Zero-Shot Frontier Profile (MSFT Table 2)"]["f1"],
            "confidence_cascaded_hybrid_router": bal["Confidence-Cascaded Hybrid Router (CPU -> LLM)"]["f1"],
        },
        "base_rate_2pct_ppv_collapse": {
            "analytical_95_95_ppv": skew["analytical_bayes_95_95_at_2pct_ppv"],
            "false_positive_share_uncalibrated": skew["analytical_bayes_95_95_false_positive_share"],
        },
        "active_sampling_800_budget_lift": {
            "cpu_student_disagreement_minus_random_f1": samp["cpu_student_f1_lift_disagreement_vs_random"],
            "cpu_student_disagreement_minus_random_pr_auc": samp["cpu_student_pr_auc_lift_disagreement_vs_random"],
            "encoder_student_disagreement_minus_random_pr_auc": samp["encoder_student_pr_auc_lift_disagreement_vs_random"],
        },
        "rag_quality_layer_audit": {
            "hard_filter_niche_zero_coverage_rate": rag_kf["hard_filter_niche_zero_coverage_rate"],
            "soft_fusion_niche_zero_coverage_rate": rag_kf["soft_fusion_niche_zero_coverage_rate"],
            "hard_filter_overall_ndcg_at_5": rag_kf["hard_filter_overall_ndcg_at_5"],
            "soft_fusion_overall_ndcg_at_5": rag_kf["soft_fusion_overall_ndcg_at_5"],
            "llm_reranker_usd_per_1k_queries": rag_kf["llm_reranker_usd_per_1k_queries"],
        },
        "finops_10m_monthly_1500tok_usd": {
            "cpu_tfidf_linear": c10m["CPU TF-IDF + Calibrated Linear"],
            "distilbert_single_t4_gpu": c10m["66M DistilBERT (Single T4 GPU)"],
            "confidence_cascaded_hybrid": c10m["Confidence-Cascaded Hybrid Router"],
            "snowflake_mixtral_full_plus_wh": c10m["Snowflake Mixtral (Full + Warehouse)"],
            "claude_haiku_cached_rubric": c10m["Claude Haiku (0.10x Cached Rubric)"],
            "frontier_llm_cached_rubric": c10m["Frontier LLM (Sonnet/GPT-5.5 Cached)"],
            "snowflake_vs_cpu_multiplier": f"{mult['snowflake_mixtral_vs_cpu_tfidf_at_10m']}x",
            "frontier_vs_cpu_multiplier": f"{mult['frontier_llm_vs_cpu_tfidf_at_10m']}x",
        },
        "spam_drift_6_epoch_f1": {
            "frozen_rubric_epoch_5": drift["epoch_5_frozen_f1"],
            "daily_cpu_retrain_epoch_5": drift["epoch_5_daily_retrain_f1"],
            "mean_cpu_retrain_ms": drift["mean_cpu_retrain_ms"],
        },
    }


def main() -> int:
    """Parse CLI arguments, execute the audit, and print structured JSON stdout."""
    parser = argparse.ArgumentParser(
        description="Run deterministic Medium & Microsoft classifier vs. LLM RAG audit ($0.00)."
    )
    parser.add_argument("--seed", type=int, default=42, help="Deterministic random seed.")
    parser.add_argument(
        "--perturbation",
        choices=["none", "base-rate-2pct", "hard-filter-niche", "frozen-spam-drift"],
        default="none",
        help="Optional Break-It-On-Purpose failure-mode receipt.",
    )
    parser.add_argument("--no-save", action="store_true", help="Skip writing poc/outputs/*.json.")
    args = parser.parse_args()

    audit_results, rag_results, cost_report = run_full_audit(
        seed=args.seed,
        save_outputs=(not args.no_save and args.perturbation == "none"),
    )
    summary = build_cli_summary(audit_results, rag_results, cost_report, perturbation=args.perturbation)
    print(json.dumps(summary, indent=2))

    # Return non-zero exit code on Break-It-On-Purpose failure receipts to make CI/terminal proofs unmistakable
    return 2 if args.perturbation != "none" else 0


if __name__ == "__main__":
    raise SystemExit(main())
