"""Unit and invariant verification tests for the Medium & Microsoft Field Audit PoC.

Run from `poc/` with Windows-fast pytest:
    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -v
"""

from __future__ import annotations

from pathlib import Path
import sys

POC_ROOT = Path(__file__).resolve().parents[1]
if str(POC_ROOT) not in sys.path:
    sys.path.insert(0, str(POC_ROOT))

from app.classifier_benchmark import compute_bayes_ppv, run_classifier_and_sampling_audit  # noqa: E402
from app.finops_model import compute_monthly_architecture_costs, run_finops_crossover_audit  # noqa: E402
from app.rag_benchmark import run_rag_retrieval_audit  # noqa: E402
from app.run_audit import build_cli_summary, run_full_audit  # noqa: E402


def test_bayes_base_rate_ppv_collapse_invariant() -> None:
    """Verify 95% sens / 95% spec on 50/50 split collapses to ~27.9% PPV at 2% prevalence."""
    ppv = compute_bayes_ppv(sensitivity=0.95, specificity=0.95, prevalence=0.02)
    assert 0.275 <= ppv <= 0.285, f"Expected ~0.2794 PPV at 2% prevalence, got {ppv:.4f}"


def test_disagreement_active_sampling_beats_random_and_zero_shot() -> None:
    """Verify disagreement-guided 800-label sampling beats random sampling and zero-shot LLM."""
    res = run_classifier_and_sampling_audit(seed=42)
    bal = res["balanced_50_50_eval"]
    samp = res["active_sampling_sensitivity"]

    # Glass-box EBM teacher should top the text-only students, which still beat zero-shot LLM
    ebm_f1 = bal["Glass-Box EBM Proxy Teacher (Metadata)"]["f1"]
    cpu_student_f1 = bal["CPU Distilled Student (TF-IDF + Structure)"]["f1"]
    enc_student_f1 = bal["Compact Encoder Student (66M DistilBERT Proxy)"]["f1"]
    zs_llm_f1 = bal["Prompted LLM — Zero-Shot Frontier Profile (MSFT Table 2)"]["f1"]

    assert ebm_f1 > cpu_student_f1 > zs_llm_f1
    assert enc_student_f1 > zs_llm_f1
    # Disagreement-guided active sampling improves ranking (PR-AUC) for both students and F1 for CPU student
    assert samp["cpu_student_f1_lift_disagreement_vs_random"] > 0.0
    assert samp["cpu_student_pr_auc_lift_disagreement_vs_random"] > 0.0
    assert samp["encoder_student_pr_auc_lift_disagreement_vs_random"] > 0.0


def test_daily_cpu_retrain_beats_frozen_rubric_under_spam_drift() -> None:
    """Verify daily CPU TF-IDF retrain holds F1 while frozen rubric decays by epoch 5."""
    res = run_classifier_and_sampling_audit(seed=42)
    drift = res["adversarial_spam_drift"]
    assert drift["epoch_5_daily_retrain_f1"] > drift["epoch_5_frozen_f1"] + 0.15
    assert drift["mean_cpu_retrain_ms"] < 2000.0


def test_soft_quality_fusion_eliminates_niche_zero_coverage_collapse() -> None:
    """Verify Hard Binary Filtering collapses on niche queries while Soft Fusion preserves coverage."""
    rag = run_rag_retrieval_audit(seed=42)
    kf = rag["key_findings"]
    assert kf["hard_filter_niche_zero_coverage_rate"] >= 0.80
    assert kf["soft_fusion_niche_zero_coverage_rate"] == 0.0
    assert kf["soft_fusion_overall_ndcg_at_5"] > kf["hard_filter_overall_ndcg_at_5"]
    assert kf["hard_filter_broad_bm25_ndcg_lift"] > 0.0


def test_finops_50x_crossover_at_10m_docs() -> None:
    """Verify classical CPU and distilled T4 GPU crush prompted LLMs by 50x+ at 10M docs."""
    finops = run_finops_crossover_audit(cascade_escalation_rate=0.15, measured_cpu_p50_ms=0.35)
    assert finops["poc_local_run_cost_usd"] == 0.0

    mult = finops["headline_multipliers_1500_tokens"]
    assert mult["snowflake_mixtral_vs_cpu_tfidf_at_10m"] > 50.0
    assert mult["cached_haiku_vs_cpu_tfidf_at_10m"] > 50.0
    assert mult["frontier_llm_vs_cpu_tfidf_at_10m"] > 500.0
    assert mult["frontier_llm_vs_t4_distilbert_at_10m"] > 50.0
    assert mult["medium_simplified_formula_underestimate_ratio_1500tok"] > 3.5

    # Verify confidence-cascaded hybrid cuts Cached Haiku cost substantially at 10M docs
    c10m = compute_monthly_architecture_costs(10_000_000, 1500, cascade_escalation_rate=0.15)
    assert c10m["Confidence-Cascaded Hybrid Router"] < 0.25 * c10m["Claude Haiku (0.10x Cached Rubric)"]


def test_full_audit_determinism_and_perturbations(tmp_path: Path) -> None:
    """Verify identical runs produce bit-for-bit identical metrics and perturbation receipts work."""
    a1, r1, c1 = run_full_audit(seed=42, save_outputs=True, outputs_dir=tmp_path)
    a2, r2, c2 = run_full_audit(seed=42, save_outputs=False)

    assert a1["base_rate_skew_eval"] == a2["base_rate_skew_eval"]
    assert r1["key_findings"] == r2["key_findings"]
    assert c1["monthly_cost_matrix_usd"] == c2["monthly_cost_matrix_usd"]

    for mode in ("base-rate-2pct", "hard-filter-niche", "frozen-spam-drift"):
        summary = build_cli_summary(a1, r1, c1, perturbation=mode)
        assert summary["perturbation_mode"] == mode
        assert summary["verdict"].startswith("FAIL")
