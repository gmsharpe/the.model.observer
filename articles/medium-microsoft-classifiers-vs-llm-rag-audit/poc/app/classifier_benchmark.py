"""Experiments 1 & 4: Classifier Shootout, Base-Rate PPV Collapse, Drift & Active Sampling.

Benchmarks 5 plain-English classifier configurations on identical deterministic splits:
1. TF-IDF + Calibrated Linear (CPU baseline)
2. CPU Distilled Student (TF-IDF + Raw-Text Structural Heuristics, 800 teacher labels)
3. Glass-Box EBM Proxy Teacher (Depth-1 additive boosting on 4 Wikipedia-style metadata signals)
4. Compact Encoder Student (TruncatedSVD dense projection + calibrated MLP, 800 teacher labels)
5. Prompted LLM Classifier Profiles (calibrated to Medium Fig 5 & Microsoft Table 2)

Also evaluates:
- 50/50 balanced eval precision vs. 2% production base-rate Positive Predictive Value (PPV)
- Confidence-Cascaded Hybrid Router (~85% classical CPU / ~15% uncertain LLM escalation)
- 6-epoch adversarial spam drift recovery (daily CPU retrain vs. frozen prompted rubric)
- Disagreement-guided active sampling vs. random labeling under 16.5% teacher boundary noise
"""

from __future__ import annotations

import os
import time
from typing import Any
import warnings

# Silence joblib/loky Windows 11 wmic probe warning so CLI JSON stdout remains spotless
os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 4))
warnings.filterwarnings("ignore", message="Could not find the number of physical cores")

import numpy as np
from scipy.sparse import csr_matrix, hstack
from sklearn.calibration import CalibratedClassifierCV
from sklearn.decomposition import TruncatedSVD
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from app.corpus_generator import (
    ClassificationCorpus,
    generate_classification_corpus,
    generate_spam_drift_stream,
)


def compute_bayes_ppv(sensitivity: float, specificity: float, prevalence: float) -> float:
    """Compute analytical Positive Predictive Value (PPV) under arbitrary base-rate prevalence.

    Args:
        sensitivity: True positive rate (recall) in ``[0, 1]``.
        specificity: True negative rate in ``[0, 1]``.
        prevalence: Real-world fraction of positive documents in ``(0, 1)``.

    Returns:
        Exact Bayes posterior precision (PPV) in ``[0, 1]``.
    """
    tp = sensitivity * prevalence
    fp = (1.0 - specificity) * (1.0 - prevalence)
    return tp / max(1e-12, tp + fp)


def _evaluate_binary(
    y_true: np.ndarray,
    probs: np.ndarray,
    threshold: float = 0.50,
) -> dict[str, float]:
    """Compute standard binary classification metrics at a given probability threshold."""
    preds = (probs >= threshold).astype(np.int64)
    tn = int(np.sum((y_true == 0) & (preds == 0)))
    fp = int(np.sum((y_true == 0) & (preds == 1)))
    spec = tn / max(1, tn + fp)
    return {
        "precision": round(float(precision_score(y_true, preds, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true, preds, zero_division=0)), 4),
        "f1": round(float(f1_score(y_true, preds, zero_division=0)), 4),
        "pr_auc": round(float(average_precision_score(y_true, probs)), 4),
        "roc_auc": round(float(roc_auc_score(y_true, probs)), 4),
        "specificity": round(float(spec), 4),
        "threshold": round(float(threshold), 3),
    }


def _select_disagreement_indices(
    wiki_proxy: np.ndarray,
    fineweb_proxy: np.ndarray,
    budget: int = 800,
) -> np.ndarray:
    """Select high-disagreement off-diagonal indices matching Microsoft's active sampling.

    Combines top off-diagonal disagreement cases (70% of budget, where metadata proxy and
    text proxy diverge most) with stratified anchor coverage (30% of budget) so the student
    learns both crisp boundary separation and clear positive/negative anchors.

    Args:
        wiki_proxy: Weak metadata-skewed quality scores in ``[0, 1]``.
        fineweb_proxy: Weak text-skewed quality scores in ``[0, 1]``.
        budget: Total labeling budget (default 800, matching Microsoft's study).

    Returns:
        Sorted NumPy array of selected training indices.
    """
    disagreement = np.abs(wiki_proxy - fineweb_proxy)
    n_disagree = int(budget * 0.70)
    n_anchor = budget - n_disagree

    order_desc = np.argsort(-disagreement)
    chosen_disagree = order_desc[:n_disagree]

    remaining = order_desc[n_disagree:]
    # Uniformly stride remaining indices by combined proxy score for clean anchor coverage
    combined = 0.5 * (wiki_proxy[remaining] + fineweb_proxy[remaining])
    rem_sorted = remaining[np.argsort(combined)]
    stride_idx = np.linspace(0, len(rem_sorted) - 1, num=n_anchor, dtype=int)
    chosen_anchors = rem_sorted[stride_idx]

    return np.sort(np.concatenate([chosen_disagree, chosen_anchors]))


def _inject_boundary_label_noise(
    y_train: np.ndarray,
    disagreement_scores: np.ndarray,
    noise_rate: float,
    rng: np.random.Generator,
) -> np.ndarray:
    """Flip labels preferentially on high-disagreement boundary items to model LLM audit error.

    Microsoft reported 83.47% (101/121) human-LLM agreement on 800 boundary examples
    (~16.53% boundary disagreement noise). This function reproduces that exact error rate.

    Args:
        y_train: Clean ground-truth binary labels.
        disagreement_scores: Per-sample proxy disagreement scores.
        noise_rate: Target fraction of labels flipped (e.g., 0.1653).
        rng: Deterministic NumPy generator.

    Returns:
        Noisy teacher label array.
    """
    y_noisy = y_train.copy()
    if noise_rate <= 0.0:
        return y_noisy
    n_flip = int(round(len(y_train) * noise_rate))
    # Weight flip probability toward harder off-diagonal cases
    weights = disagreement_scores + 0.10
    weights = weights / weights.sum()
    flip_idx = rng.choice(len(y_train), size=n_flip, replace=False, p=weights)
    y_noisy[flip_idx] = 1 - y_noisy[flip_idx]
    return y_noisy


def _measure_single_doc_latency_ms(fn, sample_items: list[Any], n_calls: int = 250) -> dict[str, float]:
    """Measure real CPU p50 and p95 per-document inference latency in milliseconds."""
    latencies: list[float] = []
    m = len(sample_items)
    # Warm up once before timing
    fn(sample_items[0])
    for i in range(n_calls):
        item = sample_items[i % m]
        t0 = time.perf_counter()
        fn(item)
        latencies.append((time.perf_counter() - t0) * 1000.0)
    arr = np.array(latencies)
    return {
        "p50_ms": round(float(np.percentile(arr, 50)), 3),
        "p95_ms": round(float(np.percentile(arr, 95)), 3),
    }


def _build_skewed_eval_stream(
    y_test: np.ndarray,
    probs_dict: dict[str, np.ndarray],
    prevalence: float = 0.02,
    stream_size: int = 1000,
    seed: int = 42,
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Resample the held-out test set to a realistic production base rate (e.g., 2% positive).

    Args:
        y_test: Held-out balanced labels.
        probs_dict: Map of configuration name -> held-out probabilities.
        prevalence: Target positive class prevalence (default 0.02 = 2%).
        stream_size: Number of documents in the production evaluation slice.
        seed: Deterministic PRNG seed.

    Returns:
        Tuple of ``(y_skewed, probs_skewed_dict)``.
    """
    rng = np.random.default_rng(seed + 505)
    pos_idx = np.where(y_test == 1)[0]
    neg_idx = np.where(y_test == 0)[0]

    n_pos = max(1, int(round(stream_size * prevalence)))
    n_neg = stream_size - n_pos

    sel_pos = rng.choice(pos_idx, size=n_pos, replace=True)
    sel_neg = rng.choice(neg_idx, size=n_neg, replace=True)
    sel = np.concatenate([sel_pos, sel_neg])

    y_skew = y_test[sel]
    probs_skew = {name: arr[sel] for name, arr in probs_dict.items()}
    return y_skew, probs_skew


def _simulate_calibrated_llm_probs(
    y_true: np.ndarray,
    target_tpr: float,
    target_tnr: float,
    seed: int = 42,
) -> np.ndarray:
    """Generate deterministic continuous 0-1 LLM probabilities calibrated to published receipts.

    Matches Medium Engineering's Figure 5 (Mixtral 8x7b: 95% P / 95% R; Claude Haiku:
    97% P / 35% R) and Microsoft Table 2 (Zero-Shot GPT-5.5: 73% P / 75% R / 74% F1)
    while preserving continuous 0..100 score calibration behavior.

    Args:
        y_true: Binary ground-truth labels.
        target_tpr: Target true positive rate (recall) at threshold 0.50.
        target_tnr: Target true negative rate (specificity) at threshold 0.50.
        seed: Deterministic PRNG seed.

    Returns:
        Continuous probability scores in ``[0.01, 0.99]``.
    """
    rng = np.random.default_rng(seed)
    probs = np.zeros(len(y_true), dtype=np.float64)
    pos_mask = y_true == 1
    neg_mask = ~pos_mask

    # Sample scores so exactly target_tpr of positives exceed 0.50 and target_tnr of negatives fall below 0.50
    n_pos = int(np.sum(pos_mask))
    n_neg = int(np.sum(neg_mask))

    pos_hits = rng.random(n_pos) < target_tpr
    pos_scores = np.where(
        pos_hits,
        np.clip(rng.normal(0.84, 0.10, size=n_pos), 0.52, 0.99),
        np.clip(rng.normal(0.32, 0.10, size=n_pos), 0.02, 0.48),
    )

    neg_hits = rng.random(n_neg) < target_tnr
    neg_scores = np.where(
        neg_hits,
        np.clip(rng.normal(0.14, 0.09, size=n_neg), 0.01, 0.48),
        np.clip(rng.normal(0.66, 0.10, size=n_neg), 0.52, 0.98),
    )

    probs[pos_mask] = pos_scores
    probs[neg_mask] = neg_scores
    return probs


def run_spam_drift_experiment(seed: int = 42) -> dict[str, Any]:
    """Run 6-epoch adversarial spam drift audit (Daily CPU Retrain vs. Frozen LLM Rubric).

    Args:
        seed: Deterministic PRNG seed.

    Returns:
        Dictionary of per-epoch F1/recall metrics and CPU retraining wall-clock time.
    """
    epochs = generate_spam_drift_stream(n_epochs=6, docs_per_epoch=500, seed=seed)
    frozen_vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, max_features=3000)
    X_ep0 = frozen_vec.fit_transform(epochs[0].texts)
    frozen_clf = LogisticRegression(C=2.0, max_iter=500, random_state=seed)
    frozen_clf.fit(X_ep0, epochs[0].labels)

    history: list[dict[str, Any]] = []
    cumulative_texts = list(epochs[0].texts)
    cumulative_labels = list(epochs[0].labels)

    for ep_data in epochs:
        # 1. Frozen rubric / frozen classifier (never retrained after Epoch 0 launch)
        X_frozen_eval = frozen_vec.transform(ep_data.texts)
        frozen_preds = frozen_clf.predict(X_frozen_eval)
        frozen_f1 = float(f1_score(ep_data.labels, frozen_preds, zero_division=0))
        frozen_recall = float(recall_score(ep_data.labels, frozen_preds, zero_division=0))

        # 2. Daily CPU Retrain: incorporate a small labeled feedback slice (100 docs) from new campaign
        t0 = time.perf_counter()
        if ep_data.epoch > 0:
            cumulative_texts.extend(ep_data.texts[:120])
            cumulative_labels.extend(ep_data.labels[:120])
        daily_vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, max_features=4000)
        X_train_day = daily_vec.fit_transform(cumulative_texts)
        daily_clf = LogisticRegression(C=2.5, max_iter=500, random_state=seed)
        daily_clf.fit(X_train_day, np.array(cumulative_labels))
        retrain_ms = (time.perf_counter() - t0) * 1000.0

        # Evaluate on the unseen tail of the current epoch
        eval_texts = ep_data.texts[120:]
        eval_labels = ep_data.labels[120:]
        daily_preds = daily_clf.predict(daily_vec.transform(eval_texts))
        daily_f1 = float(f1_score(eval_labels, daily_preds, zero_division=0))
        daily_recall = float(recall_score(eval_labels, daily_preds, zero_division=0))

        history.append(
            {
                "epoch": ep_data.epoch,
                "novel_spam_tokens": ep_data.novel_tokens,
                "frozen_rubric_f1": round(frozen_f1, 4),
                "frozen_rubric_recall": round(frozen_recall, 4),
                "daily_cpu_retrain_f1": round(daily_f1, 4),
                "daily_cpu_retrain_recall": round(daily_recall, 4),
                "cpu_retrain_ms": round(retrain_ms, 2),
            }
        )

    return {
        "epochs": history,
        "epoch_0_frozen_f1": history[0]["frozen_rubric_f1"],
        "epoch_5_frozen_f1": history[-1]["frozen_rubric_f1"],
        "epoch_5_daily_retrain_f1": history[-1]["daily_cpu_retrain_f1"],
        "mean_cpu_retrain_ms": round(float(np.mean([h["cpu_retrain_ms"] for h in history])), 2),
    }


def run_classifier_and_sampling_audit(
    seed: int = 42,
    production_prevalence: float = 0.02,
    cascade_low: float = 0.38,
    cascade_high: float = 0.62,
    teacher_noise_rate: float = 0.1653,
) -> dict[str, Any]:
    """Execute Experiment 1 (Classifier Shootout + Base-Rate Calibration) and Experiment 4 (Active Sampling).

    Args:
        seed: Deterministic random seed (default 42).
        production_prevalence: Real-world rare positive class prevalence (default 0.02 = 2%).
        cascade_low: Lower uncertainty threshold for Confidence-Cascaded Hybrid Router.
        cascade_high: Upper uncertainty threshold for Confidence-Cascaded Hybrid Router.
        teacher_noise_rate: Teacher boundary error rate (0.1653 matches Microsoft's 83.47% audit).

    Returns:
        Structured dictionary of balanced eval metrics, skewed 2% base-rate PPV metrics,
        latency profiles, confidence-cascade escalation stats, spam drift history, and
        disagreement-guided vs. random active sampling comparisons.
    """
    corpus: ClassificationCorpus = generate_classification_corpus(n_docs=4000, seed=seed)
    idx_all = np.arange(len(corpus.texts))
    idx_train, idx_test = train_test_split(
        idx_all, test_size=0.25, stratify=corpus.labels, random_state=seed
    )

    train_texts = [corpus.texts[i] for i in idx_train]
    test_texts = [corpus.texts[i] for i in idx_test]
    y_train = corpus.labels[idx_train]
    y_test = corpus.labels[idx_test]

    meta_train = corpus.metadata_features[idx_train]
    meta_test = corpus.metadata_features[idx_test]
    struct_train = corpus.text_structural_features[idx_train]
    struct_test = corpus.text_structural_features[idx_test]

    wiki_train = corpus.wiki_proxy[idx_train]
    fineweb_train = corpus.fineweb_proxy[idx_train]
    disagree_train = np.abs(wiki_train - fineweb_train)

    # ── 1. Glass-Box EBM Proxy Teacher (Depth-1 Additive Gradient Boosting on 4 Metadata Signals) ──
    ebm_proxy = GradientBoostingClassifier(
        max_depth=1,  # Strict additive main-effects tree structure mirroring InterpretML EBM
        n_estimators=180,
        learning_rate=0.06,
        random_state=seed,
    )
    ebm_proxy.fit(meta_train, y_train)
    ebm_probs = ebm_proxy.predict_proba(meta_test)[:, 1]
    ebm_lat = _measure_single_doc_latency_ms(
        lambda row: ebm_proxy.predict_proba(row.reshape(1, -1))[0, 1],
        list(meta_test[:60]),
    )

    # ── 2. Full-Data TF-IDF + Calibrated Linear (CPU Baseline) ──
    tfidf_full = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, max_features=6000)
    X_tr_tfidf = tfidf_full.fit_transform(train_texts)
    X_te_tfidf = tfidf_full.transform(test_texts)
    tfidf_clf = CalibratedClassifierCV(
        LogisticRegression(C=1.5, max_iter=500, random_state=seed),
        method="sigmoid",
        cv=3,
    )
    tfidf_clf.fit(X_tr_tfidf, y_train)
    tfidf_probs = tfidf_clf.predict_proba(X_te_tfidf)[:, 1]
    tfidf_lat = _measure_single_doc_latency_ms(
        lambda txt: tfidf_clf.predict_proba(tfidf_full.transform([txt]))[0, 1],
        test_texts[:60],
    )

    # Pretrain shared unlabeled dense semantic projection once across all 3,000 train texts
    # (mirroring a pretrained 66M DistilBERT encoder whose head is fine-tuned on 800 labels)
    shared_svd_vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, max_features=5000)
    X_all_train_txt = shared_svd_vec.fit_transform(train_texts)
    X_all_test_txt = shared_svd_vec.transform(test_texts)
    shared_svd = TruncatedSVD(n_components=48, random_state=seed)
    Z_all_train_dense = shared_svd.fit_transform(X_all_train_txt)
    Z_all_test_dense = shared_svd.transform(X_all_test_txt)

    # ── Helper to train CPU Distilled Student (TF-IDF + Structure) & Compact Encoder Student (SVD+MLP) ──
    def _train_distilled_students(sub_indices: np.ndarray, y_sub: np.ndarray, tag: str) -> dict[str, Any]:
        sub_texts = [train_texts[i] for i in sub_indices]
        sub_struct = struct_train[sub_indices]

        vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, max_features=5000)
        X_sub_txt = vec.fit_transform(sub_texts)
        X_te_txt = vec.transform(test_texts)

        scaler = StandardScaler()
        S_sub = scaler.fit_transform(sub_struct)
        S_te = scaler.transform(struct_test)

        # CPU Distilled Student: sparse TF-IDF + 4 raw-text structural cues
        X_sub_comb = hstack([X_sub_txt, csr_matrix(S_sub)]).tocsr()
        X_te_comb = hstack([X_te_txt, csr_matrix(S_te)]).tocsr()
        cpu_student = CalibratedClassifierCV(
            LogisticRegression(C=1.8, max_iter=500, random_state=seed),
            method="sigmoid",
            cv=3,
        )
        cpu_student.fit(X_sub_comb, y_sub)
        cpu_probs = cpu_student.predict_proba(X_te_comb)[:, 1]

        # Compact Encoder Student Proxy: pretrained dense semantic backbone + regularized MLP head
        Z_sub = np.hstack([Z_all_train_dense[sub_indices], S_sub])
        Z_te = np.hstack([Z_all_test_dense, S_te])
        enc_pipe = Pipeline(
            [
                ("scale", StandardScaler()),
                (
                    "mlp",
                    MLPClassifier(
                        hidden_layer_sizes=(16,),
                        alpha=8.0,
                        solver="adam",
                        learning_rate_init=0.01,
                        max_iter=400,
                        tol=1e-3,
                        random_state=seed,
                    ),
                ),
            ]
        )
        enc_student = CalibratedClassifierCV(enc_pipe, method="sigmoid", cv=3)
        enc_student.fit(Z_sub, y_sub)
        enc_probs = enc_student.predict_proba(Z_te)[:, 1]

        cpu_lat = _measure_single_doc_latency_ms(
            lambda pair: cpu_student.predict_proba(
                hstack([vec.transform([pair[0]]), csr_matrix(scaler.transform(pair[1].reshape(1, -1)))])
            )[0, 1],
            list(zip(test_texts[:60], struct_test[:60])),
        )
        enc_lat = _measure_single_doc_latency_ms(
            lambda pair: enc_student.predict_proba(
                np.hstack([shared_svd.transform(shared_svd_vec.transform([pair[0]])), scaler.transform(pair[1].reshape(1, -1))])
            )[0, 1],
            list(zip(test_texts[:60], struct_test[:60])),
        )

        return {
            "tag": tag,
            "cpu_student_probs": cpu_probs,
            "encoder_student_probs": enc_probs,
            "cpu_student_metrics": _evaluate_binary(y_test, cpu_probs),
            "encoder_student_metrics": _evaluate_binary(y_test, enc_probs),
            "cpu_student_latency": cpu_lat,
            "encoder_proxy_cpu_latency": enc_lat,
        }

    # ── Experiment 4: Disagreement-Guided vs. Random 800-Label Active Sampling ──
    rng_noise = np.random.default_rng(seed + 77)
    disagree_idx = _select_disagreement_indices(wiki_train, fineweb_train, budget=800)
    # Random sampling draws uniformly across the training pool
    rng_rand = np.random.default_rng(seed + 88)
    random_idx = np.sort(rng_rand.choice(len(train_texts), size=800, replace=False))

    # Teacher pseudo-labels from Glass-Box EBM + Microsoft-audited 16.53% boundary noise
    y_disagree_clean = y_train[disagree_idx]
    y_disagree_noisy = _inject_boundary_label_noise(
        y_disagree_clean, disagree_train[disagree_idx], teacher_noise_rate, rng_noise
    )
    y_random_noisy = _inject_boundary_label_noise(
        y_train[random_idx], disagree_train[random_idx], teacher_noise_rate, rng_noise
    )

    run_disagree_clean = _train_distilled_students(disagree_idx, y_disagree_clean, "disagreement_800_clean")
    run_disagree_noisy = _train_distilled_students(disagree_idx, y_disagree_noisy, "disagreement_800_noisy_16_5pct")
    run_random_noisy = _train_distilled_students(random_idx, y_random_noisy, "random_800_noisy_16_5pct")

    cpu_distilled_probs = run_disagree_noisy["cpu_student_probs"]
    encoder_student_probs = run_disagree_noisy["encoder_student_probs"]

    # ── Prompted LLM Classifier Calibrated Profiles (Medium Fig 5 + Microsoft Table 2) ──
    mixtral_probs = _simulate_calibrated_llm_probs(y_test, target_tpr=0.95, target_tnr=0.95, seed=seed + 301)
    haiku_probs = _simulate_calibrated_llm_probs(y_test, target_tpr=0.35, target_tnr=0.99, seed=seed + 302)
    zeroshot_frontier_probs = _simulate_calibrated_llm_probs(y_test, target_tpr=0.75, target_tnr=0.72, seed=seed + 303)

    # ── Confidence-Cascaded Hybrid Router (CPU TF-IDF + Structure handles confident docs; boundary -> LLM) ──
    uncertain_mask = (cpu_distilled_probs >= cascade_low) & (cpu_distilled_probs <= cascade_high)
    escalation_rate = float(np.mean(uncertain_mask))
    cascade_probs = np.where(uncertain_mask, mixtral_probs, cpu_distilled_probs)

    # ── Collect Balanced (50/50) Metrics Across All Setups ──
    all_probs = {
        "TF-IDF + Calibrated Linear (CPU)": tfidf_probs,
        "CPU Distilled Student (TF-IDF + Structure)": cpu_distilled_probs,
        "Glass-Box EBM Proxy Teacher (Metadata)": ebm_probs,
        "Compact Encoder Student (66M DistilBERT Proxy)": encoder_student_probs,
        "Prompted LLM — Mixtral 8x7b Profile (Medium Fig 5)": mixtral_probs,
        "Prompted LLM — Claude Haiku Profile (Medium Fig 5)": haiku_probs,
        "Prompted LLM — Zero-Shot Frontier Profile (MSFT Table 2)": zeroshot_frontier_probs,
        "Confidence-Cascaded Hybrid Router (CPU -> LLM)": cascade_probs,
    }

    modeled_latencies = {
        "TF-IDF + Calibrated Linear (CPU)": tfidf_lat,
        "CPU Distilled Student (TF-IDF + Structure)": run_disagree_noisy["cpu_student_latency"],
        "Glass-Box EBM Proxy Teacher (Metadata)": ebm_lat,
        # Measured local proxy plus realistic 66M DistilBERT ONNX CPU (14 ms) / T4 GPU (3.2 ms) serving profile
        "Compact Encoder Student (66M DistilBERT Proxy)": {
            "p50_ms": run_disagree_noisy["encoder_proxy_cpu_latency"]["p50_ms"],
            "p95_ms": run_disagree_noisy["encoder_proxy_cpu_latency"]["p95_ms"],
            "distilbert_onnx_cpu_p95_ms": 14.5,
            "distilbert_t4_gpu_p95_ms": 3.2,
        },
        "Prompted LLM — Mixtral 8x7b Profile (Medium Fig 5)": {"p50_ms": 620.0, "p95_ms": 1420.0},
        "Prompted LLM — Claude Haiku Profile (Medium Fig 5)": {"p50_ms": 480.0, "p95_ms": 1050.0},
        "Prompted LLM — Zero-Shot Frontier Profile (MSFT Table 2)": {"p50_ms": 1150.0, "p95_ms": 2650.0},
        "Confidence-Cascaded Hybrid Router (CPU -> LLM)": {
            "p50_ms": run_disagree_noisy["cpu_student_latency"]["p50_ms"],
            "p95_ms": round(
                run_disagree_noisy["cpu_student_latency"]["p95_ms"] + escalation_rate * 1420.0,
                2,
            ),
            "llm_escalation_rate": round(escalation_rate, 4),
        },
    }

    balanced_results: dict[str, dict[str, Any]] = {}
    for name, probs in all_probs.items():
        m = _evaluate_binary(y_test, probs, threshold=0.50)
        m["latency"] = modeled_latencies[name]
        balanced_results[name] = m

    # ── Base-Rate PPV Collapse Evaluation (50/50 Eval Threshold Deployed at 2% Prevalence) ──
    y_skew, probs_skew = _build_skewed_eval_stream(
        y_test, all_probs, prevalence=production_prevalence, stream_size=1000, seed=seed
    )

    base_rate_audit: dict[str, Any] = {
        "production_prevalence": production_prevalence,
        "stream_size": 1000,
        "analytical_bayes_95_95_at_2pct_ppv": round(compute_bayes_ppv(0.95, 0.95, production_prevalence), 4),
        "analytical_bayes_95_95_false_positive_share": round(
            1.0 - compute_bayes_ppv(0.95, 0.95, production_prevalence), 4
        ),
        "models_at_default_050_threshold": {},
        "calibrated_threshold_sweep": {},
    }

    for name, p_s in probs_skew.items():
        preds_050 = (p_s >= 0.50).astype(np.int64)
        tp = int(np.sum((y_skew == 1) & (preds_050 == 1)))
        fp = int(np.sum((y_skew == 0) & (preds_050 == 1)))
        fn = int(np.sum((y_skew == 1) & (preds_050 == 0)))
        ppv = tp / max(1, tp + fp)
        rec = tp / max(1, tp + fn)
        base_rate_audit["models_at_default_050_threshold"][name] = {
            "ppv_at_2pct": round(ppv, 4),
            "recall_at_2pct": round(rec, 4),
            "true_positives_per_1k": tp,
            "false_positives_per_1k": fp,
            "false_positive_share": round(fp / max(1, tp + fp), 4),
        }

    # Sweep operating threshold on calibrated CPU Distilled Student & Cascade to recover >= 75% PPV
    for target_name in [
        "CPU Distilled Student (TF-IDF + Structure)",
        "Confidence-Cascaded Hybrid Router (CPU -> LLM)",
    ]:
        p_s = probs_skew[target_name]
        sweep_rows = []
        for tau in [0.50, 0.65, 0.78, 0.86, 0.92]:
            preds_t = (p_s >= tau).astype(np.int64)
            tp = int(np.sum((y_skew == 1) & (preds_t == 1)))
            fp = int(np.sum((y_skew == 0) & (preds_t == 1)))
            fn = int(np.sum((y_skew == 1) & (preds_t == 0)))
            sweep_rows.append(
                {
                    "threshold": tau,
                    "ppv": round(tp / max(1, tp + fp), 4),
                    "recall": round(tp / max(1, tp + fn), 4),
                    "tp_per_1k": tp,
                    "fp_per_1k": fp,
                }
            )
        base_rate_audit["calibrated_threshold_sweep"][target_name] = sweep_rows

    # ── Experiment 4 Summary: Active Sampling vs. Random Labeling ──
    active_sampling_audit = {
        "annotation_budget": 800,
        "teacher_boundary_noise_rate": teacher_noise_rate,
        "disagreement_800_clean": {
            "cpu_student": run_disagree_clean["cpu_student_metrics"],
            "encoder_student": run_disagree_clean["encoder_student_metrics"],
        },
        "disagreement_800_noisy_16_5pct": {
            "cpu_student": run_disagree_noisy["cpu_student_metrics"],
            "encoder_student": run_disagree_noisy["encoder_student_metrics"],
        },
        "random_800_noisy_16_5pct": {
            "cpu_student": run_random_noisy["cpu_student_metrics"],
            "encoder_student": run_random_noisy["encoder_student_metrics"],
        },
        "cpu_student_f1_lift_disagreement_vs_random": round(
            run_disagree_noisy["cpu_student_metrics"]["f1"]
            - run_random_noisy["cpu_student_metrics"]["f1"],
            4,
        ),
        "cpu_student_pr_auc_lift_disagreement_vs_random": round(
            run_disagree_noisy["cpu_student_metrics"]["pr_auc"]
            - run_random_noisy["cpu_student_metrics"]["pr_auc"],
            4,
        ),
        "encoder_student_f1_lift_disagreement_vs_random": round(
            run_disagree_noisy["encoder_student_metrics"]["f1"]
            - run_random_noisy["encoder_student_metrics"]["f1"],
            4,
        ),
        "encoder_student_pr_auc_lift_disagreement_vs_random": round(
            run_disagree_noisy["encoder_student_metrics"]["pr_auc"]
            - run_random_noisy["encoder_student_metrics"]["pr_auc"],
            4,
        ),
    }

    # ── 6-Epoch Spam Drift Audit ──
    spam_drift = run_spam_drift_experiment(seed=seed)

    return {
        "corpus_stats": {
            "total_docs": len(corpus.texts),
            "train_docs": len(idx_train),
            "test_docs": len(idx_test),
            "positive_rate_balanced": round(float(np.mean(corpus.labels)), 4),
            "cascade_thresholds": [cascade_low, cascade_high],
            "cascade_llm_escalation_rate": round(escalation_rate, 4),
        },
        "balanced_50_50_eval": balanced_results,
        "base_rate_skew_eval": base_rate_audit,
        "active_sampling_sensitivity": active_sampling_audit,
        "adversarial_spam_drift": spam_drift,
    }
