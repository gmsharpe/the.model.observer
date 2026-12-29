# Running the Base-Rate Precision Trap & AI Guardrail Calibration Lab (`$0.00` Local / Colab Replay)

This companion Break-and-Fix lab pairs:
1. **Moderation Classifier Base-Rate Replay**: Imports the Single Source of Truth classifier benchmark (`compute_bayes_ppv`, `run_classifier_and_sampling_audit`) from the parent flagship PoC (`articles/medium-microsoft-classifiers-vs-llm-rag-audit/poc/app/`).
2. **AI Guardrail & Semantic-Router Calibration Lab (`app/guardrail_calibration_lab.py`)**: A self-contained `$0.00` local Python module benchmarking raw `0.80` FastEmbed cosine routing, managed `95%/95%` prompt guardrails (`Azure Prompt Shields` at `$0.38/1K` 1,000-char records), Platt (`CalibratedClassifierCV`) vs. isotonic (`IsotonicRegression`) calibration, OR-Bench-style benign-homonym over-refusal rates, and borderline nano disambiguator tiering at `2%` attack prevalence.

Zero API keys, zero cloud credentials, and zero GPU hardware are required.

---

## 1. Prerequisites (`$0.00` — Zero IDE Lock-In)

- **Required**: **Python `3.11+`** with `numpy`, `scipy`, and `scikit-learn`. Works in VS Code, Cursor, Antigravity, PyCharm, GitHub Codespaces, Google Colab (`explore.ipynb`), or any terminal (`pwsh`, `bash`, `zsh`).
- **Optional**: **`pytest >= 8.3.0`** to run both invariant verification suites (`app/test_guardrail_calibration.py` and the parent `tests/test_audit.py`).

---

## 2. Run the AI Guardrail & Semantic-Router Calibration Lab (`~2` Seconds, `$0.00`)

From this lab's `poc/` directory (`articles/base-rate-precision-trap-95-classifier-lab/poc`):

```powershell
# 1. Trigger the Break-It-On-Purpose raw 0.80 cosine guardrail collapse (exits 2)
python app/guardrail_calibration_lab.py --perturbation uncalibrated-080

# 2. Run the full 5-configuration guardrail calibration benchmark and write outputs/guardrail_calibration_results.json
python app/guardrail_calibration_lab.py

# 3. Verify all 6 guardrail calibration, OR-Bench & FinOps invariants with pytest
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
pytest -v app/test_guardrail_calibration.py
```

*(On `bash`/`zsh`, replace Step 3 with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -v app/test_guardrail_calibration.py`.)*

### Expected Guardrail Receipts (`seed=42`, `2,000` prompts at `2%` attack prevalence, `235` OR-Bench benign homonyms)
- **Uncalibrated FastEmbed Cosine Router (`cos >= 0.80`)**: **`19.75%` PPV** (**`80.25%`** false-positive block share, **`65.0 FP / 1K`**, **`45.11%`** OR-Bench benign-homonym false-refusal rate, `ECE = 0.5663`; CLI `--perturbation uncalibrated-080` exits with code `2`).
- **Managed `95%/95%` Prompt Guardrail (`Azure Prompt Shields` profile at `tau = 0.50`)**: **`27.94%` PPV** (**`72.06%`** false-positive block share, **`49.0 FP / 1K`**, **`16.60%`** OR-Bench false-refusal rate), costing **`$380 / 1M`** requests (1 record `<= 1,000` chars) or **`$1,140 / 1M`** requests (`~2,500`-char 3-record RAG payload).
- **Platt-Calibrated Semantic Router (`CalibratedClassifierCV` sigmoid, tuned `tau = 0.38`)**: **`73.17%` PPV** (`5.5 FP / 1K`, `75.0%` recall, **`4.68%`** OR-Bench false refusals, `ECE = 0.0024`, `$0.00` API spend).
- **Isotonic-Calibrated Semantic Router (`UCCI`-style `IsotonicRegression`, tuned `tau = 0.56`)**: **`88.89%` PPV** (`1.5 FP / 1K`, `60.0%` recall, **`1.28%`** OR-Bench false refusals, `ECE = 0.0035`, `$0.00` API spend).
- **Calibrated Router + Nano Disambiguator Tiering (`pass < 0.05 / nano [0.05, 0.80) / block >= 0.80`)**: escalates only **`4.0%`** of traffic to `gpt-4.1-nano` (**`$2.88 / 1M`** requests — **`99.24%`** cheaper than Azure 1-record, **`99.75%`** cheaper than Azure 3-record RAG, **`99.84%`** cheaper than `$1,800 / 1M` Tier-2 frontier LLM self-checks), recovering **`97.30%` PPV** (`0.5 FP / 1K`), **`90.0%` attack recall**, and **`0.43%`** OR-Bench false refusals (`1 / 235`).

---

## 3. Run the Moderation Classifier Base-Rate Collapse Proof (`~3` Seconds, `$0.00`)

From the parent PoC directory (`articles/medium-microsoft-classifiers-vs-llm-rag-audit/poc` in the companion repository):

```powershell
# 1. Trigger the Break-It-On-Purpose 2% prevalence base-rate collapse (exits 2)
python app/run_audit.py --perturbation base-rate-2pct

# 2. Run the full deterministic audit and refresh outputs/audit_results.json
python app/run_audit.py

# 3. Verify all 6 deterministic invariants with pytest (fast start on Windows)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
pytest -v
```

### Expected Classifier Receipts (`seed=42`)
- **Analytical Bayes PPV (`95%` sensitivity / `95%` specificity at `2%` prevalence)**: **`27.94%` PPV** (**`72.06%`** false-positive block share).
- **Empirical `2%` Stream (`1,000` docs, Mixtral `95%` balanced profile at `tau = 0.50`)**: **`26.03%` PPV** (**`54` false positives** vs. **`19` true positives** per `1,000` stories = **`73.97%`** false-positive blocks; CLI exits with code `2`).
- **Calibrated Recovery (`CalibratedClassifierCV` + threshold shift `0.50 -> 0.78`)**:
  - **Confidence-Cascaded Hybrid Router (`CPU -> LLM`)**: jumps from `33.90%` PPV (`39 FP / 1K`) to **`93.75%` PPV** (**`1 FP / 1K`**, `15 TP`, `75%` recall) at `tau = 0.78`, and **`100.0%` PPV** (`0 FP / 1K`, `9 TP`) at `tau = 0.86`.
  - **CPU Distilled Student (`TF-IDF + Structure`)**: jumps from `17.31%` PPV (`86 FP / 1K`) to **`100.0%` PPV** (`0 FP / 1K`, `12 TP`, `60%` recall) at `tau = 0.78`.

---

## 4. Break It On Purpose & Teardown (`$0.00` Ongoing Spend)

1. Run `python app/guardrail_calibration_lab.py --perturbation uncalibrated-080` (`exit 2`: `19.75%` PPV, `45.11%` OR-Bench false refusals) and `python app/run_audit.py --perturbation base-rate-2pct` (`exit 2`: `26.03%` PPV, `54 FP / 1K`).
2. Open `explore.ipynb` (`PREVALENCES = [0.50, 0.10, 0.05, 0.02, 0.01, 0.005]`) to watch a `95%`/`95%` model collapse to **`8.72%` PPV** (`91.28%` false-positive blocks) at `0.5%` prevalence.
3. Zero cloud resources or Terraform states are created (`cloud_providers: []`). Closing your terminal or Colab session leaves **`$0.00`** ongoing spend.
