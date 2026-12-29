# Running the PoC: Where Minimal Harnesses Break on Local Models

Reproducible `3×3` Frontier-to-Local Harness Benchmark (`FreeHand` vs. `Pi` vs. `StructuredCLI` across `Qwen4-35B-A3B`, `Inkling 2 Mini`, and `Frontier Claude`), **Timeout-Cascade Hybrid Router**, **Two-Tier Break-Even TCO Engine**, and optional ephemeral AWS `g6.xlarge` / `c7i.xlarge` Terraform stack.

## Compatible Environments & Prerequisites

- **Compatible IDEs / Editors (Zero Vendor Lock-In)**: Any terminal + editor (VS Code, Cursor, Neovim, JetBrains PyCharm, or Antigravity) on Windows 11 (PowerShell 7+), macOS, or Linux.
- **Required for `$0.00` Local Replay & Unit Tests**:
  - Python `3.11+` (verified on Python `3.12.6`)
  - `pytest` (`8.2+`)
- **Optional (Only for Live API / Local GPU / Cloud Terraform Tracks)**:
  - `httpx`, `fastapi`, `uvicorn`, `pydantic` (listed in `requirements.txt`) for running the HTTP Timeout-Cascade Router or live smoke mode
  - `llama-server` (`llama.cpp` build `b13005+`) or Ollama / vLLM for live local `Qwen4-35B-A3B` / `Inkling 2 Mini` inference
  - `terraform >= 1.6.0` (verified on `1.9.3`) + AWS CLI v2 **only** if provisioning ephemeral cloud `g6.xlarge` / `c7i.xlarge` runners

## Core Libraries & What Each File Does

| Component | Path / Library | Role in PoC |
| :--- | :--- | :--- |
| Harness Engine | `poc/app/harnesses.py` (stdlib) | Builds real system prompts, JSON tool schemas (`FreeHand` 1-tool `314` tok, `Pi` 4-tool `448` tok, `StructuredCLI` 16-tool `17,104` tok), live `[METER]` headers, fixed-timeout polling overhead, and prompt-cache/compaction accounting |
| Model Profiles & Cascade Router | `poc/app/timeout_cascade_router.py` (`fastapi`, `pydantic` optional) | Models 4K vs. 64K–128K decode/prefill cliffs (`Qwen4` `--ple` NVMe random-miss stutter, `Inkling 2 Mini` `3×` looped middle layers) and runs the deterministic `TimeoutCascadeController` (wall timeout, oscillation hash loop, NVMe decode floor, schema error) + optional `/v1/route/evaluate-turn` HTTP endpoint |
| Two-Tier TCO Engine | `poc/app/tco_calculator.py` (stdlib) | Sweeps `1M`–`500M` tok/mo comparing owned 24GB GPU (`$1,800` / 36 mo + `$0.16/kWh` power), ephemeral/always-on AWS `g6.xlarge` & `c7i.xlarge`, OpenRouter `Qwen4-35B-A3B` (`$0.06/$0.36/M`, `$0.003/M` cached), Frontier Claude Sonnet/Opus, and Timeout-Cascade Hybrid |
| Unified Benchmark CLI | `poc/app/run_benchmark.py` (`httpx` for live smoke) | Executes `--mode replay` (`$0.00`) or `--mode live --smoke` (with free `models.list()` pre-flight and hard `--max-budget-usd` cap) and writes JSON telemetry via `shared/poc_tools/cost_tracker.py` |
| Automated Test Suite | `poc/app/tests/test_poc.py` (`pytest`) | Verifies preamble footprints, `--ple` / looped-MoE scaling, watchdog triggers, two-tier break-even bounds, end-to-end replay invariants, and mocked pre-flight/FastAPI routes |
| Ephemeral AWS IaC | `poc/infra/aws/` (`terraform`) | Zero-NAT public subnet Security Group + optional `g6.xlarge` (24GB L4) / `c7i.xlarge` (AVX-512) Spot/On-Demand runners + ECR (`force_delete = true`), local `.tfstate`, mandatory `ephemeral = "true"` tags |

## Duplication Cost Breakdown (`$0.00` Replay vs. Optional Live Spend)

| Track | Expected Cost | Why It Costs That Much |
| :--- | :--- | :--- |
| **Track 1: Deterministic Replay + Full `pytest` Suite** *(Recommended default)* | **`$0.00`** | Executes real harness prompt/schema builders, real `TimeoutCascadeController` over 18 pinned coding fixtures (`poc/data/benchmark_tasks.json`), full TCO sweep, and `CostTracker` JSON receipts completely offline—zero API keys or cloud credentials needed. |
| **Track 2: Optional Live Pre-Flight Smoke (`--mode live --smoke`)** | **`<$0.10`–`$0.50`** *(hard-capped)* | Runs free `models.list()` pre-flight across local `llama-server`, OpenRouter, and Anthropic (`claude-sonnet-4-6` / `claude-haiku-4-5-20251001`) plus 2 single-shot preamble checks capped by `--max-budget-usd 0.50`. |
| **Track 3: Optional Ephemeral AWS `g6.xlarge` Benchmark (2 hrs)** | **`~$0.64` Spot / `~$1.61` On-Demand** | 24GB NVIDIA L4 (`g6.xlarge`) billed per-second with zero NAT Gateway (`$0.00` idle networking floor) and `100 GB` GP3 NVMe volume (`~$0.03` for 2 hrs), torn down immediately to `$0.00/mo`. |

## Quickstart (`$0.00` Local Replay & Tests)

From the repository root (or inside `dist/public_pocs/one-tool-harnesses-frontier-vs-local-llms/` if cloned standalone):

```powershell
# 1. Optional virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r articles/one-tool-harnesses-frontier-vs-local-llms/poc/requirements.txt

# 2. Run the full $0.00 3x3 Matrix + Timeout-Cascade + Two-Tier TCO replay
python articles/one-tool-harnesses-frontier-vs-local-llms/poc/app/run_benchmark.py --mode replay

# 3. Run unit & integration tests (Windows: disable global pytest11 autoload plugins!)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
pytest articles/one-tool-harnesses-frontier-vs-local-llms/poc/app/tests/test_poc.py -v
```

### Emitted Output Receipts (`poc/outputs/` & `assets/tables/`)
- `poc/outputs/matrix_results.json` — All 9 `(model, harness)` cells, crossover deltas, and per-task telemetry.
- `poc/outputs/cascade_results.json` — Arm 4 Timeout-Cascade per-task escalation decisions, triggers, and GPU/API savings.
- `poc/outputs/tco_breakeven.json` — `1M`–`500M` tok/mo TCO sweep and exact Tier-1 (`6.1–16.8M`) vs. Tier-2 (`316M` hw-only / `604.5M–1,451.9M` w/ power) break-even thresholds.
- `poc/outputs/cost_report.json` — `CostTracker` normalized API/GPU/sandbox unit-economics receipt.
- `assets/tables/arch_cost_comparison.json` — Cross-cloud control-plane cost comparison (`Azure Container Apps`, `AWS Fargate`, `AWS Lambda`, `Google Cloud Run`, `Cloudflare Workers`).

## Optional: Run the Live Pre-Flight Smoke or FastAPI Router

```powershell
# Copy env template (NEVER commit .env)
Copy-Item articles/one-tool-harnesses-frontier-vs-local-llms/poc/.env.example `
          articles/one-tool-harnesses-frontier-vs-local-llms/poc/.env

# Run budget-capped live pre-flight smoke check (<= $0.50)
python articles/one-tool-harnesses-frontier-vs-local-llms/poc/app/run_benchmark.py --mode live --smoke --max-budget-usd 0.50

# Optional: Launch the Timeout-Cascade HTTP watchdog locally on :8088
uvicorn --app-dir articles/one-tool-harnesses-frontier-vs-local-llms/poc/app timeout_cascade_router:create_fastapi_app --factory --port 8088
```

## Optional: Ephemeral AWS `g6.xlarge` / `c7i.xlarge` Validation & `$0.00` Teardown

Always validate offline first (zero AWS credentials required):

```powershell
$env:CHECKPOINT_DISABLE = "1"
$env:TF_IN_AUTOMATION = "1"
.\shared\infra_templates\poc-infra.ps1 -Article one-tool-harnesses-frontier-vs-local-llms -Provider aws -Action validate-offline
```

If deploying live (explicit operator approval required):
1. Copy `poc/infra/aws/terraform.tfvars.example` to `poc/infra/aws/terraform.tfvars` (gitignored) and replace `allowed_operator_cidr` with your `/32` IP and region-specific Ubuntu/DLAMI `ami_id`.
2. Deploy:
   ```powershell
   .\shared\infra_templates\poc-infra.ps1 -Article one-tool-harnesses-frontier-vs-local-llms -Provider aws -Action plan
   .\shared\infra_templates\poc-infra.ps1 -Article one-tool-harnesses-frontier-vs-local-llms -Provider aws -Action up
   ```
3. **Teardown back to `$0.00/mo` immediately after capturing benchmarks**:
   ```powershell
   .\shared\infra_templates\poc-infra.ps1 -Article one-tool-harnesses-frontier-vs-local-llms -Provider aws -Action destroy
   ```
4. **Zero-Orphan Verification**:
   ```powershell
   aws resourcegroupstaggingapi get-resources --tag-filters Key=article,Values=one-tool-harnesses-frontier-vs-local-llms
   ```
   Confirm `ResourceTagMappingList` is empty (`[]`) so zero EC2 instances, GP3 EBS volumes, ECR images, or Security Groups remain billed.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$1.25` (hard `--budget-cap-usd 2.50`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug one-tool-harnesses-frontier-vs-local-llms
python articles/one-tool-harnesses-frontier-vs-local-llms/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article one-tool-harnesses-frontier-vs-local-llms -Provider $p -Action up
}
python articles/one-tool-harnesses-frontier-vs-local-llms/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 2.50

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article one-tool-harnesses-frontier-vs-local-llms -Provider $p -Action destroy -AutoApprove
}
```
