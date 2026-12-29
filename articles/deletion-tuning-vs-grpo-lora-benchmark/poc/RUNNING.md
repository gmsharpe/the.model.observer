# Running the PoC: Deleting 0.05% of Weights vs. Rank-1 GRPO vs. Cached Frontier APIs: A $12 GPU Post-Training & Break-Even Benchmark

## Prerequisites & Compatible Environments

- **Zero IDE Lock-In**: Runs from any terminal or editor (VS Code, Cursor, PyCharm, Neovim, or plain PowerShell/bash).
- **Required for Default `$0.00` Local Replay Track (Windows / macOS / Linux)**:
  - Python `3.11+` (verified on Python `3.12.6`, Windows 11).
  - Core Python packages from `poc/app/requirements.txt`:
    - `numpy` — Real local LoRA (`W + (alpha/r) B A`), critic-free GRPO policy gradients, annealed-sigmoid Deletion Tuning masks, `np.packbits` bitmask sizing, 1,000-switch tenant swap timing, and dense BLAS GEMMs.
    - `scipy` — Real `scipy.sparse.csr_matrix` GEMM benchmark proving why naive CSR on `0.05%`-sparse tensors runs `~13.6x–20x` slower than dense BLAS.
    - `pandas` & `pydantic` — Tabular telemetry handling and schema validation utilities.
    - `pytest` — Deterministic 13-test verification suite covering all 5 arms, AST/SQLite sandboxing, failure cliffs, and cost invariants.
    - Python standard library (`ast`, `sqlite3`, `zlib`, `math`, `urllib.request`) — Zero-LLM-judge AST expression sandbox, live in-memory SQLite query grader, zlib bitmask compression, and unbiased `pass@k` combinatorics.
- **Optional for Ephemeral AWS `g6.xlarge` IaC Validation & Live GPU Track**:
  - **Terraform `>=1.6.0`** (verified offline on Terraform `1.9.3`) + AWS CLI v2 (only if deploying live `g6.xlarge`).
  - **Linux / WSL2 / Docker / Modal / AWS `g6.xlarge` (NVIDIA L4 24GB, Ada CC 8.9)** with pinned GPU wheels in `poc/app/requirements-gpu.txt` (`torch==2.5.1`, `transformers==4.48.3`, `peft==0.14.0`, `trl==0.14.0`, `unsloth==2025.2.15`, `vllm==0.7.2`). **Note**: `vLLM` is unsupported natively on Windows.

## Duplication Cost Breakdown (`$0.00` Local Replay vs. Optional Live Track)

| Track | Actual Spend | What Runs | API Keys / Cloud Needed? |
| :--- | :--- | :--- | :--- |
| **Mode A: Local Replay (Default)** | **`$0.00`** | Verifies all 2,240 eval rollouts + 210 anchor completions via AST/SQLite/JSON grader, runs real NumPy SFT/GRPO/Deletion Tuning loops, executes 1,000-switch swap + Arm 5 BLAS/CSR sparsity micro-bench, and runs `CostTracker` break-even sweeps. | **None** (`0` keys, `0` cloud accounts) |
| **Mode B: Optional Live API Smoke** | **`<$0.50` cap** (`$0.00` pre-flight default) | Free `models.list()` pre-flight against OpenAI (`o4-mini`) or Anthropic (`claude-sonnet-4-5`) writing `live_smoke_receipt.json` (zero completion spend unless extended with live POST calls). | `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` in local `.env` |
| **Mode C: Full 4-Arm Live GPU Run** | **`$7.76` (Modal L4) / `$8.26` (AWS `g6.xlarge`)** (`<$12.00` cap) | 7.77 total GPU-hours across SFT LWR (`r=16`), GRPO (`r=1` & `r=32`), and Deletion Tuning (`<0.05%`) on 1x NVIDIA L4 24GB + cached teacher/eval APIs (vs. `$776.67` on managed OpenAI RFT at `$100/hr`). | Modal account or AWS account + `HF_TOKEN` |

## Quickstart (`$0.00` Local Replay)

1. **Install local dependencies**:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r articles/deletion-tuning-vs-grpo-lora-benchmark/poc/app/requirements.txt
   ```

2. **Run the 30-second dry-run sanity check**:
   ```powershell
   python articles/deletion-tuning-vs-grpo-lora-benchmark/poc/app/run_benchmark.py --mode replay --dry-run
   ```

3. **Run the full `$0.00` benchmark (generates all `poc/outputs/*.json` and `assets/tables/arch_cost_comparison.json`)**:
   ```powershell
   python articles/deletion-tuning-vs-grpo-lora-benchmark/poc/app/run_benchmark.py --mode replay
   ```

4. **Run individual micro-benchmarks & sensitivity sweeps**:
   ```powershell
   # 1,000-switch multi-tenant swap + Arm 5 sparsity micro-benchmark
   python articles/deletion-tuning-vs-grpo-lora-benchmark/poc/app/bench_swap_and_sparsity.py --mode replay --switches 1000

   # Prompt-cache hit-rate & output/input ratio monthly break-even sweep
   python articles/deletion-tuning-vs-grpo-lora-benchmark/poc/app/breakeven_model.py --cache-hit-rates 0.20,0.60,0.90 --monthly-tokens 100000,1000000,10000000,25000000,50000000,100000000,500000000,1000000000
   ```

5. **Run the deterministic `pytest` suite (Windows fast mode)**:
   ```powershell
   $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
   python -m pytest articles/deletion-tuning-vs-grpo-lora-benchmark/poc/app -q
   ```

## Optional Live API Smoke Check (`<$0.50` Hard Cap)

```powershell
Copy-Item articles/deletion-tuning-vs-grpo-lora-benchmark/poc/app/.env.example articles/deletion-tuning-vs-grpo-lora-benchmark/poc/app/.env
# Fill OPENAI_API_KEY or ANTHROPIC_API_KEY in local .env (never commit .env!)
python articles/deletion-tuning-vs-grpo-lora-benchmark/poc/app/run_benchmark.py --mode live-smoke
```

## Ephemeral AWS `g6.xlarge` Validation & `$0.00` Teardown

1. **Offline Schema & Formatting Validation (`$0.00`, zero AWS credentials)**:
   ```powershell
   $env:CHECKPOINT_DISABLE="1"; $env:TF_IN_AUTOMATION="1"
   powershell -NoProfile -ExecutionPolicy Bypass -File shared/infra_templates/poc-infra.ps1 -Article deletion-tuning-vs-grpo-lora-benchmark -Provider aws -Action validate-offline
   ```

2. **Optional Live Provisioning** *(incurs `~$0.805/hr` for `g6.xlarge` — get explicit approval first)*:
   ```powershell
   Copy-Item articles/deletion-tuning-vs-grpo-lora-benchmark/poc/infra/aws/terraform.tfvars.example articles/deletion-tuning-vs-grpo-lora-benchmark/poc/infra/aws/terraform.tfvars
   # Edit allowed_ssh_cidr to your /32 IP in terraform.tfvars (gitignored)
   powershell -NoProfile -ExecutionPolicy Bypass -File shared/infra_templates/poc-infra.ps1 -Article deletion-tuning-vs-grpo-lora-benchmark -Provider aws -Action up
   ```

3. **Verified Teardown Back to `$0.00` (Zero Orphan Check)**:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File shared/infra_templates/poc-infra.ps1 -Article deletion-tuning-vs-grpo-lora-benchmark -Provider aws -Action destroy

   # Confirm zero lingering tagged AWS resources (EC2, EBS, SG, S3, optional ECR)
   aws resourcegroupstaggingapi get-resources --tag-filters Key=article,Values=deletion-tuning-vs-grpo-lora-benchmark
   ```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$1.80` (hard `--budget-cap-usd 12.00`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug deletion-tuning-vs-grpo-lora-benchmark
python articles/deletion-tuning-vs-grpo-lora-benchmark/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article deletion-tuning-vs-grpo-lora-benchmark -Provider $p -Action up
}
python articles/deletion-tuning-vs-grpo-lora-benchmark/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 12.00

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article deletion-tuning-vs-grpo-lora-benchmark -Provider $p -Action destroy -AutoApprove
}
```
