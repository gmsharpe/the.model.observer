# Running the Hard vs. Soft RAG Quality Filtering Deep Dive (`$0.00` Local / Colab Replay)

This companion Single-Mechanism Deep Dive imports its Single Source of Truth RAG retrieval harness (`run_rag_retrieval_audit`, `_reciprocal_rank_fusion`) directly from the parent flagship PoC (`app/rag_benchmark.py` and `app/run_audit.py`), requiring **zero API keys, zero vector databases, and zero cloud credentials**.

---

## 1. Prerequisites (`$0.00` — Zero IDE Lock-In)

- **Required**: **Python `3.11+`** with `numpy`, `scipy`, and `scikit-learn` (`pip install -r requirements.txt` inside the parent PoC directory). Works in VS Code, Cursor, Antigravity, PyCharm, GitHub Codespaces, Google Colab (`explore.ipynb`), or any terminal (`pwsh`, `bash`, `zsh`).
- **Optional**: **`pytest >= 8.3.0`** to run the invariant verification suite (`tests/test_audit.py`).

---

## 2. Run the Live Zero-Coverage Collapse Proof (`~3` Seconds, `$0.00`)

From the parent PoC directory (`articles/medium-microsoft-classifiers-vs-llm-rag-audit/poc` in the companion repository):

```powershell
# 1. Trigger the Break-It-On-Purpose Hard Binary Quality Filter collapse (exits 2)
python app/run_audit.py --perturbation hard-filter-niche

# 2. Run the full 7-strategy RAG audit and refresh outputs/rag_retrieval_results.json
python app/run_audit.py

# 3. Verify all 6 deterministic invariants with pytest (fast start on Windows)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
pytest -v
```

*(On `bash`/`zsh`, replace Step 3 with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -v`.)*

### Expected Receipts (`seed=42`, `2,000` Chunks, `40` Broad + `20` Niche Enterprise Queries)
- **Hard Binary Quality Filter (`Hybrid RRF k=10`, `P_quality >= 0.60`)**: Lifts broad-query `NDCG@5` from `0.6225` to **`0.7205`** (`+0.0980`), but suffers **`100.0%` (`20/20`) niche zero-coverage collapse**, pulling overall `NDCG@5` down to **`0.4803`** (CLI exits with code `2`).
- **Soft Quality-Aware Fusion (`Hybrid RRF k=10`, `0.55 * RRF_norm + 0.45 * P_quality` over top-20 candidates)**: Preserves **`0.0%` (`0/20`) niche zero-coverage**, delivers **`0.7375` overall `NDCG@5`** (`+0.2572` over Hard Filter; `0.6725` broad / `0.8675` niche), runs in **`3.58 ms` p95**, and costs **`$0.00 / 1,000 queries`**.
- **LLM-as-Reranker (`Top-20 -> Top-5`)**: Hits `0.8795` overall `NDCG@5` (`0/20` zero-coverage), but costs **`$5.991 / 1,000 queries`** and **`943.67 ms` p95** (`264×` slower than Soft Fusion).

---

## 3. Step 3: Sweep `soft_fusion_alpha` & Test Hard-Threshold Lowering

Open `explore.ipynb` locally or in Google Colab to:
1. Replay `run_rag_retrieval_audit(seed=42)` across all 7 strategies directly from `app/rag_benchmark.py`.
2. Sweep `soft_fusion_alpha` from `0.15` (quality-heavy) to `0.85` (relevance-heavy) to inspect the exact Broad vs. Niche `NDCG@5` Pareto curve.
3. Test lowering `hard_quality_threshold` from `0.60` down to `0.35` to prove why a single global hard cutoff forces an unresolvable trade-off between niche starvation and broad-query clickbait pollution.

---

## 4. Teardown (`$0.00` Ongoing Spend)

Zero cloud resources or Terraform states are created (`cloud_providers: []`). Closing your terminal or Colab session leaves **`$0.00`** ongoing spend.
