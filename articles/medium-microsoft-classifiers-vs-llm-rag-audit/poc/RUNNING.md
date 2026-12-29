# Running the `$0.00` Medium & Microsoft Field Audit PoC

Reproduce every classification metric, Bayes base-rate PPV calculation, 6-epoch adversarial spam drift curve, 2,000-chunk RAG retrieval comparison, and `10K`–`100M` FinOps crossover figure completely offline for **`$0.00`** (zero paid API keys, zero cloud resources).

---

## 1. Prerequisites, Compatible IDEs & Core Libraries

- **Runtime**: Python `3.11+` (tested on Python `3.12.6`)
- **Compatible IDEs / Dev Environments**: Any standard editor or terminal works—VS Code, Cursor, PyCharm, GitHub Codespaces, plain `bash`/`zsh`/`pwsh`, or **1-click Google Colab** via `explore.ipynb`. Zero IDE lock-in, zero Docker daemon, zero Terraform/cloud CLIs required.
- **Core Open-Source Libraries (`requirements.txt`)**:
  - `numpy` — Deterministic synthetic corpus synthesis, Bayes base-rate resampling, and array metrics.
  - `scipy` — Sparse horizontal matrix stacking (`scipy.sparse.hstack`) combining TF-IDF n-grams with raw-text structural heuristics.
  - `scikit-learn` — `TfidfVectorizer`, `CalibratedClassifierCV`, `LogisticRegression`, `GradientBoostingClassifier(max_depth=1)` (additive EBM proxy), `TruncatedSVD`, and `MLPClassifier`.
  - `pytest` — Verification harness asserting mathematical invariants and determinism.

## 2. Duplication Cost (`$0.00` Local Replay vs. Optional Live Spend)

| Mode | Total Cost | What Runs Locally vs. What Is Modeled |
| :--- | :--- | :--- |
| **Default Local Replay (`app/run_audit.py` or `explore.ipynb`)** | **`$0.00`** | **Real local execution**: 4,000-doc synthetic corpus, TF-IDF + Calibrated Linear, CPU Distilled Student (`TF-IDF + Structure`), Depth-1 Additive EBM Proxy, SVD+MLP Compact Encoder Student, 800-doc disagreement vs. random active sampling, 6-epoch spam drift retraining, and 2,000-chunk Okapi BM25 + dense RRF + Hard/Soft RAG retrieval. **Deterministic modeling**: Prompted LLM precision/recall profiles calibrated to Medium Engineering Fig 5 (`Mixtral 8x7b`, `Claude Haiku`) and Microsoft Table 2 (`Zero-Shot GPT-5.5`), plus public list-price FinOps curves across `10K`–`100M` monthly documents. |
| **Optional Live Cloud / API Verification** | Not required (`$0.00` default) | No cloud infrastructure or live API keys are provisioned (`cloud_providers: []`). Zero teardown needed. |

## 3. Quick-Start Commands (From Repo `poc/` Root)

```bash
# 1. Create virtual environment and install dependencies
python -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. Run the full $0.00 deterministic audit (writes outputs/*.json + JSON stdout)
python app/run_audit.py

# 3. Run the Break-It-On-Purpose perturbation proofs (returns exit code 2 by design)
python app/run_audit.py --perturbation base-rate-2pct
python app/run_audit.py --perturbation hard-filter-niche
python app/run_audit.py --perturbation frozen-spam-drift

# 4. Run the full invariant & determinism test suite
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -v
```

On Windows PowerShell:

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
pytest -v
```

## 4. Output Receipts (`outputs/`)

- `outputs/audit_results.json` — Balanced `50/50` vs. `2%` base-rate PPV collapse, measured CPU `p50/p95 ms` latency, `800`-label disagreement vs. random active sampling, and 6-epoch spam drift history.
- `outputs/rag_retrieval_results.json` — `NDCG@5`, `Quality-Weighted Precision@5`, `Niche Zero-Coverage Rate`, context tokens burned, p95 latency, and `USD / 1,000 queries` across 7 retrieval strategies.
- `outputs/cost_report.json` — `CostTracker` `$0.00` run receipt + `10K`–`100M` monthly USD matrix across `300`, `1,500`, and `4,000` token documents plus exact crossover thresholds.

## 5. Teardown (`$0.00` Cloud Spend Guarantee)

No cloud resources are created by this PoC. To clean up local virtual environments or cache directories, simply remove `.venv/` and `.pytest_cache/`.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/azure/main.tf`](./infra/azure/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.25` (hard `--budget-cap-usd 0.75`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug medium-microsoft-classifiers-vs-llm-rag-audit
python articles/medium-microsoft-classifiers-vs-llm-rag-audit/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "azure")) {
    .\shared\infra_templates\poc-infra.ps1 -Article medium-microsoft-classifiers-vs-llm-rag-audit -Provider $p -Action up
}
python articles/medium-microsoft-classifiers-vs-llm-rag-audit/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.75

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "azure")) {
    .\shared\infra_templates\poc-infra.ps1 -Article medium-microsoft-classifiers-vs-llm-rag-audit -Provider $p -Action destroy -AutoApprove
}
```
