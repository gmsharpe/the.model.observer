# Running the PoC: Can AI Agents Replace On-Call Triage? Auditing Instacart & Expedia

Reproducible **`$0.00` local Python replay** comparing six AI on-call & log triage strategies across 50 deterministic OpenTelemetry (OTel) JSON + stack-trace incident bundles (`15,805–78,483` raw tokens each, `seed=42`).

## Prerequisites & Compatible Dev Environments

- **Compatible IDEs / Shells**: Works identically in **VS Code, Cursor, Antigravity, PyCharm, GitHub Codespaces, Google Colab** (`explore.ipynb`), or any standard `pwsh` / `bash` / `zsh` terminal — zero IDE lock-in.
- **Required**: **Python 3.11+** (tested on Python 3.12.6). Core PoC modules under `app/` use **100% Python standard library** — zero external LLM SDKs, zero cloud CLIs, zero Docker daemon, and zero API keys required.
- **Optional**: `pytest` (to run the invariant verification suite in `tests/test_audit.py`) and Jupyter / Google Colab (to run the thin-wrapper interactive notebook `explore.ipynb`).

## Core Libraries & What Each Module Does

- `app/corpus_generator.py` *(Python stdlib `json`, `random`, `dataclasses`)*: Deterministically generates 50 noisy OTel JSON + stack-trace incident bundles across the 5 Instacart & Expedia fault classes.
- `app/drain_miner.py` *(Python stdlib `re`, `math`, `collections`)*: Pure-Python fixed-depth Drain3-compatible log template miner, Shannon entropy/rarity scorer, and `AlertStormGate` cascade deduplicator.
- `app/triage_harness.py` *(Python stdlib)*: Benchmarks all 6 plain-English triage strategies + runs the 90-alert Kubernetes storm simulation and 10/30/60-minute 10-second polling sweep.
- `app/finops_model.py` *(wraps `shared/poc_tools/cost_tracker.py`)*: Computes exact `$/incident` and monthly spend across `100–50,000` monthly incidents (Claude Sonnet/Haiku uncached vs. `0.10x` cached, OpenAI GPT-4o/4o-mini) juxtaposed against Datadog and AWS CloudWatch log budgets.
- `app/run_audit.py`: Single CLI entrypoint emitting structured JSON receipts and supporting `--perturbation` Break-It-On-Purpose demos.

## What It Costs to Duplicate

- **Local Deterministic Replay (`app/run_audit.py`, `pytest`, `explore.ipynb`)**: **`$0.00`**. All 50 OTel incident bundles, Drain3 parse-tree clustering, storm deduplication, quadratic polling math, and `CostTracker` token-billing sweeps execute 100% locally in under 1 second with zero network calls.
- **Optional Live LLM API Verification** *(not required)*: If you wire a live Anthropic/OpenAI key to spot-check 5 compressed Drain3 dossiers (`~1,117` input tokens + `420` output tokens each on Claude Haiku), expect **`~$0.01`** total API spend. Running all 50 raw uncached bundles against Claude Sonnet would cost **`~$7.04`**.

## Quickstart

Run from this `poc/` directory:

```bash
# 1. Execute the full $0.00 audit and regenerate outputs/*.json
python app/run_audit.py

# 2. Run Break-It-On-Purpose guardrail perturbations
python app/run_audit.py --perturbation unclustered-storm
python app/run_audit.py --perturbation naive-10s-poll
python app/run_audit.py --perturbation error-only-filter
python app/run_audit.py --perturbation over-aggressive-mask

# 3. Run the deterministic verification test suite (fast Windows/cross-platform flag)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -v
```

On PowerShell (Windows):

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
pytest -v
```

## Teardown (Cloud Resources -> $0)

Zero cloud resources, containers, or Terraform stacks are provisioned by this PoC — ongoing spend is permanently **`$0.00`**.
