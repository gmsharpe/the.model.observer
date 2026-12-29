# Running the PoC: Can a Local 24GB Model Rewrite Your Slow 5% in PyO3 0.30 Rust?

> Companion operational runbook for **The Model Observer** (`articles/local-qwen4-python-to-rust-pyo3-porting`).
> All scripts resolve paths relative to `Path(__file__).resolve().parent` and run from any working directory.

## 1. Prerequisites, Compatible Environments & Toolchain

- **Compatible IDEs / Dev Environments**: Zero IDE lock-in — runs in VS Code, Cursor, Antigravity, PyCharm, Neovim, or a plain terminal on Windows (`pwsh`), Linux, or macOS.
- **Required Runtime & CLIs (for `$0.00` Local Replay)**:
  - **Python `3.11+`** (verified on Python `3.12.3` / `3.12.6`)
  - **`pip`** / virtual environment (`python -m venv .venv`)
- **Optional CLIs (for Native Rust Builds, Live Smoke, or Ephemeral Cloud Deploy)**:
  - **`cargo` + `rustc >= 1.85` + `maturin >= 1.16.0`** *(optional)* — compiles `poc/app/rust_hotpath/` natively against PyO3 `0.30.1`. If absent, `hotpath_dispatch.py` automatically runs a verified C-backed NumPy/regex fallback kernel (`accelerated_c_kernel`) AND statically audits `src/lib.rs` for zero deprecated PyO3 `<0.27` calls.
  - **`terraform >= 1.6.0`** *(optional, verified on `1.9.3`)* — runs `$0.00` offline schema validation and optional ephemeral AWS/GCP deploys.
  - **`aws` CLI / `gcloud` CLI** *(optional)* — only needed if deploying live ephemeral Lambda / Cloud Run stacks.

## 2. Core Libraries & What Each Does

| Library / Tool | Required or Optional | Role in This PoC |
| :--- | :--- | :--- |
| `cProfile` / `pstats` (stdlib) | Required (`$0`) | Profiles `baseline_workload.py` to isolate the slowest ~5% functions (`93.98%` cumulative CPU). |
| `numpy >= 1.26` | Required (`$0`) | Powers the verified C-backed fallback hot-path kernel when `cargo`/`maturin` is not installed. |
| `pytest >= 8.0` | Required (`$0`) | Executes the 8-test verification suite covering profiling, PyO3 `0.30.1` audit, kill-switch parity, 5 silent defects, 30× timing gate, and cloud ROI math. |
| `pyo3 = "0.30.1"` + `maturin >= 1.16.0` | Optional (Rust crate) | Compiles `poc/app/rust_hotpath/src/lib.rs` using `Python::attach`, `py.detach`, and `.cast::<T>()` into a native Python wheel. |
| `hypothesis >= 6.100` | Optional (`$0`) | Adds shrinking `@given` differential property tests on top of our deterministic 500-case `SeededPropertyFuzzer`. |
| `anthropic >= 0.40` / `openai >= 1.55` | Optional (Live smoke) | Runs free `models.list()` pre-flight + `<$0.50` single-shot live check when `--mode live --smoke` is passed. |
| `shared/poc_tools/cost_tracker.py` | Required (Studio tool) | Records 3-arm porting unit economics (`poc/outputs/cost_report.json`) and cross-architecture cloud hosting specs (`assets/tables/arch_cost_comparison.json`). |

## 3. Environment Setup (Zero Secrets Needed for Replay)

```powershell
# From the repository root (or inside poc/)
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r articles/local-qwen4-python-to-rust-pyo3-porting/poc/requirements.txt
```

- **Windows CLI Speed Guardrails**:
  - Always set `$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"` before `pytest` to bypass slow global plugin startup (14–55s savings).
  - Always set `$env:CHECKPOINT_DISABLE="1"` and `$env:TF_IN_AUTOMATION="1"` before `terraform` (handled automatically by `poc-infra.ps1`).
- **Secrets Hygiene**: Do **not** create `.env` for `$0.00` replay. Only copy `poc/.env.example` to `poc/.env` if running optional `--mode live --smoke` or pointing at a local `llama-server` Qwen4 endpoint.

## 4. Quickstart: `$0.00` Local Replay & Unit Tests

```powershell
# 1. Run all 8 verification tests (profiler, PyO3 0.30.1 audit, kill-switch, 5 silent defects, 30x gate, cloud ROI)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
pytest articles/local-qwen4-python-to-rust-pyo3-porting/poc/app/tests/test_poc.py -v

# 2. Run the full 30x interleaved benchmark & emit all 5 JSON receipts ($0.00)
python articles/local-qwen4-python-to-rust-pyo3-porting/poc/app/run_benchmark.py --mode replay

# 3. Verify instant rollback via FAST_ANYTHING_DISABLE=1 (matches EL4CTEO/fast-anything contract)
$env:FAST_ANYTHING_DISABLE="1"
python -c "import sys; sys.path.insert(0, 'articles/local-qwen4-python-to-rust-pyo3-porting/poc/app'); import hotpath_dispatch as h; print(h.active_backend())"
Remove-Item Env:FAST_ANYTHING_DISABLE

# 4. Validate AWS Lambda ARM64 (1 ms) & GCP Cloud Run (100 ms) Terraform offline ($0.00, no cloud creds)
.\shared\infra_templates\poc-infra.ps1 -Article local-qwen4-python-to-rust-pyo3-porting -Provider aws -Action validate-offline
.\shared\infra_templates\poc-infra.ps1 -Article local-qwen4-python-to-rust-pyo3-porting -Provider gcp -Action validate-offline
```

### Emitted Receipts
- `poc/outputs/profiler_hotspots.json` — Real `cProfile` function table showing the 3 hot-path functions (`93.98%` cum CPU / `64.35%` self CPU).
- `poc/outputs/differential_fuzz_audit.json` — Unit test (`98.0%`) vs. 500-case adversarial fuzz parity (`6.6%` naive vs. `100.0%` verified) across 5 silent defect classes.
- `poc/outputs/benchmark_results.json` — Full 30× interleaved A/A timing (`36.298 ms -> 13.284 ms`, `2.733×`, 95% CI `[2.645, 2.897]`, `p = 0.0`), negative-control rejection (`0.873×`, `gate = false`), 3-arm porting matrix, and AWS Lambda vs. GCP Cloud Run ROI.
- `poc/outputs/cost_report.json` — `CostTracker` token/TCO ledger for Arm A, Arm B, and Arm C.
- `assets/tables/arch_cost_comparison.json` — Ready-to-render cross-cloud billing granularity table JSON.

## 5. Optional Native Rust Build, Live API Smoke & Cloud Cost Breakdown

| Execution Track | Estimated Cost | Why It Costs That Much |
| :--- | :--- | :--- |
| **Default `--mode replay` + `pytest` + Offline Terraform** | **`$0.00`** | Runs real `cProfile`, real 500-case differential oracle, real 30× interleaved timing, static PyO3 `0.30.1` audit, and `terraform validate` completely offline. |
| **Optional Native PyO3 `0.30.1` Wheel Build** (`maturin develop --release`) | **`$0.00`** | Compiles `poc/app/rust_hotpath/` locally if Rust `>=1.85` & `maturin >=1.16.0` are installed. |
| **Optional `--mode live --smoke`** (`ANTHROPIC_API_KEY`) | **`<$0.05` (capped `<$0.50`)** | Runs free `models.list()` pre-flight against env-overridable `BENCH_HAIKU_MODEL` / `BENCH_SONNET_MODEL` (`claude-haiku-4-5-20251001` / `claude-sonnet-4-6`) plus one 160-token PyO3 `0.30.1` check. |
| **Optional Ephemeral AWS Lambda + GCP Cloud Run Deploy** | **`<$0.05` (scale-to-zero)** | AWS Lambda ARM64 (`1024 MB`, IAM Function URL — zero NAT Gateway / API Gateway fee) and GCP Cloud Run v2 (`min_instance_count = 0`, `cpu_idle = true`) both scale to `$0` idle and stay inside free tiers when destroyed after testing. |

```powershell
# Optional: compile native PyO3 0.30.1 extension locally (requires cargo & maturin)
maturin develop --release --manifest-path articles/local-qwen4-python-to-rust-pyo3-porting/poc/app/rust_hotpath/Cargo.toml

# Optional: budget-capped live smoke pre-flight (<$0.50; requires ANTHROPIC_API_KEY)
python articles/local-qwen4-python-to-rust-pyo3-porting/poc/app/run_benchmark.py --mode live --smoke
```

## 6. Teardown (Cloud Resources -> `$0`)

If you provisioned either optional ephemeral cloud stack, tear it down immediately and verify zero lingering tagged resources:

```powershell
# Destroy AWS Lambda ARM64 stack (local gitignored .tfstate)
.\shared\infra_templates\poc-infra.ps1 -Article local-qwen4-python-to-rust-pyo3-porting -Provider aws -Action destroy

# Destroy GCP Cloud Run v2 + Artifact Registry stack
.\shared\infra_templates\poc-infra.ps1 -Article local-qwen4-python-to-rust-pyo3-porting -Provider gcp -Action destroy

# Verify zero orphaned cloud resources remain
aws resourcegroupstaggingapi get-resources --tag-filters Key=article,Values=local-qwen4-python-to-rust-pyo3-porting
gcloud asset search-all-resources --query='labels.article:local-qwen4-python-to-rust-pyo3-porting'
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/gcp/main.tf`](./infra/gcp/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.20` (hard `--budget-cap-usd 0.50`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug local-qwen4-python-to-rust-pyo3-porting
python articles/local-qwen4-python-to-rust-pyo3-porting/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article local-qwen4-python-to-rust-pyo3-porting -Provider $p -Action up
}
python articles/local-qwen4-python-to-rust-pyo3-porting/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.50

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article local-qwen4-python-to-rust-pyo3-porting -Provider $p -Action destroy -AutoApprove
}
```
