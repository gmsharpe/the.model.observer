# Running the PoC: Sub-Millisecond AI Agent Sandboxes with WASI 0.3 & WASI-NN

## Basic Setup, Core Libraries & Duplication Cost

- **Local Replay Cost**: **`$0.00`** (100% offline, deterministic, zero cloud credentials or paid LLM API keys required).
- **Optional Ephemeral AWS Verification Track (`infra/aws/`)**: **`<$0.30`** for a short 30-minute ECS Fargate smoke check (defaults to `fargate_desired_count = 0` for `$0.00` idle; requires explicit opt-in and destroys cleanly to `$0.00`).
- **Compatible Environments**: Any OS (Windows, macOS, or Linux) and any editor/IDE (VS Code, Cursor, PyCharm, Neovim, or plain terminal — zero IDE lock-in).

### Core Libraries & What Each Does

| Dependency | Version | Role in This PoC |
| :--- | :--- | :--- |
| **`wasmtime`** (Python) | `>=51.0.0` | Real Wasmtime 51 runtime compiling WAT->`.wasm` via `wat2wasm`, pre-compiling `.cwasm` AoT artifacts, enforcing deny-by-default `WasiConfig`, fuel/epoch traps, and `Store.set_limits` memory ceilings. |
| **`onnxruntime`** | `>=1.20.0` | Native host CPU inference engine executing our locally compiled `data/pii_ner_mlp.onnx` graph (modeling the `wasi:nn` host-cached neural boundary). |
| **`numpy`** | `>=1.26.0` | Deterministic MLP training, token feature matrices, and live native-wheel `.pyd`/`.so` inspection receipt proving why `componentize-py` cannot load C-extension wheels. |
| **`pytest`** | `>=8.0.0` | Automated verification suite asserting AoT speedups, `6/6` strict WASI canary blocks, ONNX PII recall/F1 lift, wheel-wall detection, and unit-economics monotonicity. |
| **Terraform** *(optional)* | `>=1.6.0` | Offline schema validation (`terraform validate`) and optional ephemeral AWS ECS Fargate baseline stack (`infra/aws/main.tf`). |

---

## Quickstart (`$0.00` Local Replay — `<2 Minutes`)

```powershell
# 1. Install Python dependencies (use a virtualenv if preferred)
pip install -r requirements.txt

# 2. Run the complete 5-stage Wasmtime 51 + ONNX Runtime + Canary + Cost benchmark
python app/run_all.py

# 3. Verify all assertions pass (PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 avoids slow Windows plugin scans)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'
pytest -v tests/test_sandbox_poc.py
```

### Expected Output Receipts (`outputs/`)
Running `python app/run_all.py` completes in `~1.5–3 s` at `$0.00` and emits 6 structured JSON receipts:
- `outputs/benchmark_results.json` — Wasmtime 51 Cold-JIT vs. AoT `.cwasm` vs. `InstancePre` latency, fuel/epoch traps, and `1 KB -> 1 MB` linear-memory ABI copy sweep.
- `outputs/pii_eval.json` — Local ONNX Runtime PII guard (`data/pii_ner_mlp.onnx`) vs. Regex-only vs. uncached reload ablation vs. calibrated LLM-judge baselines.
- `outputs/canary_matrix.json` — 6-probe Uniform Adversarial Canary Suite across Unsandboxed Host, Over-Privileged WASI, Firecracker-with-Env, and WASI 0.3 Deny-by-Default + Broker + ONNX.
- `outputs/compatibility_matrix.json` — 12-tool Product-Shape router (`85%` WASI 0.3 / `15%` Firecracker) plus live native `.pyd`/`.so` wheel receipts.
- `outputs/cost_report.json` & `outputs/arch_cost_comparison.json` — Exact `$0.00` local spend plus `$/1,000` and `$/100k` monthly turn unit economics and crossover curves.

### Reference WASI 0.3 WIT Contract & Polyglot Templates (`wit/`)
- `wit/mcp-tool.wit` — Canonical deny-by-default WASI 0.3 WIT contract (`async func`, `stream<u8>`, `host-broker`, `pii-guard`, zero ambient FS/env/socket imports).
- `wit/guest_templates/` — Companion Rust (`rust_tool.rs`), TinyGo (`go_tool.go`), and pure-Python (`python_tool.py`) guest component templates for teams with native toolchains installed.

---

## Optional Ephemeral AWS Terraform Validation & `$0.00` Teardown (`infra/aws/`)

> **No cloud credentials needed for offline validation.** Never run `terraform apply` unless you explicitly want to deploy the optional `<$0.30` AWS ECS Fargate baseline.

```powershell
# Offline syntax & provider schema check ($0.00, no AWS credentials)
$env:CHECKPOINT_DISABLE='1'
$env:TF_IN_AUTOMATION='1'
cd infra/aws
terraform fmt -check
terraform init -backend=false
terraform validate

# Optional teardown (if you ran `terraform apply`, destroy back to $0.00 immediately)
terraform destroy -auto-approve
```

After teardown, verify zero billable resources remain tagged `article = "wasi-03-wasm-agent-sandboxes-vs-firecracker"`:
```powershell
aws resourcegroupstaggingapi get-resources --tag-filters Key=article,Values=wasi-03-wasm-agent-sandboxes-vs-firecracker --region us-west-2
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.35` (hard `--budget-cap-usd 1.00`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug wasi-03-wasm-agent-sandboxes-vs-firecracker
python articles/wasi-03-wasm-agent-sandboxes-vs-firecracker/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article wasi-03-wasm-agent-sandboxes-vs-firecracker -Provider $p -Action up
}
python articles/wasi-03-wasm-agent-sandboxes-vs-firecracker/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 1.00

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article wasi-03-wasm-agent-sandboxes-vs-firecracker -Provider $p -Action destroy -AutoApprove
}
```
