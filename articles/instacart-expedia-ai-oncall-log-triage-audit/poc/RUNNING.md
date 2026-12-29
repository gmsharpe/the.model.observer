# Running the PoC: Can AI Agents Replace On-Call Triage? Auditing Instacart & Expedia

Reproducible **`$0.00` local Python replay** comparing six AI on-call & log triage strategies across 50 deterministic OpenTelemetry (OTel) JSON + stack-trace incident bundles (`15,805–78,483` raw tokens each, `seed=42`).

## Prerequisites & Compatible Dev Environments

- **Compatible IDEs / Shells**: Works identically in **VS Code, Cursor, Antigravity, PyCharm, GitHub Codespaces, Google Colab** (`explore.ipynb`), or any standard `pwsh` / `bash` / `zsh` terminal — zero IDE lock-in.
- **Required**: **Python 3.11+** (tested on Python 3.12.6). Core audit modules (`corpus_generator.py`, `drain_miner.py`, `triage_harness.py`, `finops_model.py`, `run_audit.py`) use **100% Python standard library** — zero external LLM SDKs, zero cloud CLIs, zero Docker daemon, and zero API keys required.
- **Optional (Strangler Refactor & Tests)**: `pydantic>=2.10.0` and `httpx>=0.28.0` power the `$0.00` PydanticAI v2 + FastMCP v4 alert-storm concurrency benchmark (`app/pydantic_fastmcp_storm_refactor.py`), while `pytest` runs all 10 verification invariants across `tests/test_audit.py` and `tests/test_storm_refactor.py` and Jupyter / Google Colab runs `explore.ipynb`.

## Core Libraries & What Each Module Does

- `app/corpus_generator.py` *(Python stdlib `json`, `random`, `dataclasses`)*: Deterministically generates 50 noisy OTel JSON + stack-trace incident bundles across the 5 Instacart & Expedia fault classes.
- `app/drain_miner.py` *(Python stdlib `re`, `math`, `collections`)*: Pure-Python fixed-depth Drain3-compatible log template miner, Shannon entropy/rarity scorer, and `AlertStormGate` cascade deduplicator.
- `app/triage_harness.py` *(Python stdlib)*: Benchmarks all 6 plain-English triage strategies + runs the 90-alert Kubernetes storm simulation and 10/30/60-minute 10-second polling sweep.
- `app/finops_model.py` *(wraps `shared/poc_tools/cost_tracker.py`)*: Computes exact `$/incident` and monthly spend across `100–50,000` monthly incidents (Claude Sonnet/Haiku uncached vs. `0.10x` cached, OpenAI GPT-4o/4o-mini) juxtaposed against Datadog and AWS CloudWatch log budgets.
- `app/pydantic_fastmcp_storm_refactor.py` *(`pydantic` v2, `httpx.AsyncClient`, stdlib `asyncio` + `urllib.request`)*: Benchmarks the legacy brittle custom regex + blocking `urllib` + unbounded log-query loop against a refactored PydanticAI v2 (`Capability` + `@field_validator` `TriageVerdict`, flagging the silent `openai:` -> Responses API switch) + FastMCP v4 `on_call_tool` middleware (`8 KB` hard payload cap + `<= 8` Drain3 cluster cap) + lifespan-scoped pooled `httpx.AsyncClient` across `50`, `150`, and `250` simultaneous incident alerts (`outputs/pydantic_fastmcp_storm_receipt.json`).
- `app/run_audit.py`: Single CLI entrypoint emitting structured JSON receipts and supporting `--perturbation` Break-It-On-Purpose demos.

## What It Costs to Duplicate

- **Local Deterministic Replay (`app/run_audit.py`, `pytest`, `explore.ipynb`)**: **`$0.00`**. All 50 OTel incident bundles, Drain3 parse-tree clustering, storm deduplication, quadratic polling math, and `CostTracker` token-billing sweeps execute 100% locally in under 1 second with zero network calls.
- **Optional Live LLM API Verification** *(not required)*: If you wire a live Anthropic/OpenAI key to spot-check 5 compressed Drain3 dossiers (`~1,117` input tokens + `420` output tokens each on Claude Haiku), expect **`~$0.01`** total API spend. Running all 50 raw uncached bundles against Claude Sonnet would cost **`~$7.04`**.

## Quickstart

Run from this `poc/` directory:

```bash
# 1. Execute the full $0.00 audit and regenerate outputs/*.json
python app/run_audit.py

# 2. Run the PydanticAI v2 + FastMCP v4 50/150/250 alert-storm concurrency benchmark
python app/pydantic_fastmcp_storm_refactor.py

# 3. Run Break-It-On-Purpose guardrail perturbations
python app/run_audit.py --perturbation unclustered-storm
python app/run_audit.py --perturbation naive-10s-poll
python app/run_audit.py --perturbation error-only-filter
python app/run_audit.py --perturbation over-aggressive-mask

# 4. Run all 10 deterministic verification tests (fast Windows/cross-platform flag)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -v
```

On PowerShell (Windows):

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
pytest -v
```

## Teardown (Cloud Resources -> $0)

Zero cloud resources, containers, or Terraform stacks are provisioned by this PoC — ongoing spend is permanently **`$0.00`**.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/azure/main.tf`](./infra/azure/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.25` (hard `--budget-cap-usd 0.75`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug instacart-expedia-ai-oncall-log-triage-audit
python articles/instacart-expedia-ai-oncall-log-triage-audit/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "azure")) {
    .\shared\infra_templates\poc-infra.ps1 -Article instacart-expedia-ai-oncall-log-triage-audit -Provider $p -Action up
}
python articles/instacart-expedia-ai-oncall-log-triage-audit/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.75

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "azure")) {
    .\shared\infra_templates\poc-infra.ps1 -Article instacart-expedia-ai-oncall-log-triage-audit -Provider $p -Action destroy -AutoApprove
}
```
