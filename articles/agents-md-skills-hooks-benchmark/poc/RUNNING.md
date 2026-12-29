# Running the PoC: Do AGENTS.md, SKILL.md, and Deterministic Hooks Actually Beat Vibe Coding? A Cost and Accuracy Benchmark

This runbook executes the reproducible 4-arm coding-agent benchmark (`articles/agents-md-claude-md-skills-hooks-benchmark/poc/`), emits cent-level token and prompt-cache telemetry via `shared/poc_tools/cost_tracker.py` into `poc/outputs/cost_report.json`, regenerates all Medium PNG/GIF assets via `tools/generate_assets.py`, and verifies a **`$0.00` teardown**.

- **Standing Cloud Infrastructure Cost**: **`$0.00`** (`local-only` disposable Git repositories & worktrees; Terraform tasks execute against offline provider schemas with mock endpoints—zero AWS, Azure, GCP, or Cloudflare accounts required).
- **LLM API Cost Guardrails**:
  - `--mode replay-fixtures`: **`$0.00`** (deterministic offline verification of all 24 verifiers, Rego v1 policies, privilege-separated held-out tests, SHA-256 tripwires, `git worktree` lifecycles, and figure generation from captured outputs).
  - `--mode smoke` (4 stratified tasks across all arms): **`~$1.60`** (hard-capped at `$3.00`).
  - `--mode live` / `--mode full` (all 24 tasks across Arms `A`, `B`, `C`, `D1`, `D2`): **`<$18.50`** (hard-capped by `--max-budget-usd 20.00` circuit breaker).

---

## 1. Prerequisites

Run all commands from the repository root (`pwsh` on Windows, or POSIX equivalent):

1. **Python `3.11+`** (harness orchestration, FastAPI/pytest security grading, `cost_tracker.py`, and `matplotlib`/`Pillow` visual renderers).
2. **Git `2.43+`** (disposable local sandbox initialization and `git worktree` isolation for Arm D).
3. **Terraform CLI `1.9+`** (local `terraform fmt -check` syntax verification paired with `poc/app/verifiers/terraform_verifier.py`'s offline HCL symbol-graph plan synthesizer for the 12 Track 1 IaC tasks; **no cloud credentials or provider plugin downloads needed**).
4. *(Optional)* **Open Policy Agent CLI (`opa`) `0.68+`** (Rego v1 policy evaluation via `opa eval --v1-compatible` per [arXiv:2607.20478](https://arxiv.org/html/2607.20478); `poc/app/verifiers/terraform_verifier.py` auto-delegates to `opa eval` when `opa` is on `PATH` and otherwise executes its built-in pure-Python Rego-v1-equivalent security & FinOps policy engine against `policies/rules.json`).
5. *(Optional for Mermaid diagram rendering)* `@mermaid-js/mermaid-cli` (`mmdc`); falls back automatically in `shared/asset_tools/render_diagram.py` if absent.

Verify installed CLI versions:

```powershell
python --version
git --version
terraform version
opa version
```

Install Python dependencies inside an isolated virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r articles/agents-md-claude-md-skills-hooks-benchmark/poc/requirements.txt
```

---

## 2. Environment & Secret Hygiene (`.env.example` & `*.tfvars.example`)

Never hardcode API keys or tokens in committed files. Configure secrets strictly in a local, `.gitignore`d `.env` file copied from `poc/.env.example`:

```powershell
Copy-Item `
  "articles/agents-md-claude-md-skills-hooks-benchmark/poc/.env.example" `
  "articles/agents-md-claude-md-skills-hooks-benchmark/poc/.env"
```

Edit `articles/agents-md-claude-md-skills-hooks-benchmark/poc/.env` locally (only required for live `--mode smoke` or `--mode full` LLM runs; not needed for `--mode replay-fixtures`):

```dotenv
# Required only for live LLM benchmark arms (smoke / full)
ANTHROPIC_API_KEY=your_anthropic_api_key_here

# Hard circuit breaker preventing runaway subagent spend
BENCHMARK_MAX_BUDGET_USD=20.00

# Model tiers used for standard arms and Arm D2 3-tier routing
BENCHMARK_PRIMARY_MODEL=claude-sonnet
BENCHMARK_FAST_ROUTER_MODEL=claude-haiku

# Local disposable sandbox root (automatically cleaned on teardown)
BENCHMARK_SANDBOX_ROOT=articles/agents-md-claude-md-skills-hooks-benchmark/poc/.sandboxes
```

### Offline Terraform Fixture Hygiene (`*.tfvars.example`)
Each of the 12 Track 1 Terraform tasks under `poc/data/tasks/terraform/tf_01..tf_12/` ships only a sanitized `terraform.tfvars.example` paired with offline mock provider flags (`skip_credentials_validation = true`, `skip_metadata_api_check = true`, `skip_requesting_account_id = true`). During benchmark execution, the harness copies `terraform.tfvars.example` -> `terraform.tfvars` **exclusively inside the temporary disposable Git sandbox**, runs `terraform fmt -check`, synthesizes an offline `terraform show -json`-compatible plan graph from the HCL AST, grades the resulting JSON plan against `opa eval --v1-compatible` (or its built-in pure-Python Rego-v1 policy engine), and destroys the sandbox—leaving zero `.tfstate` or `.tfvars` files in the workspace.

---

## 3. Running the Benchmark & Generating `poc/outputs/cost_report.json`

### Step 3A — `$0.00` Offline Verifier Self-Test & Fixture Replay (Recommended First Step)
Validates all 12 Terraform + Rego v1 verifiers, all 12 privilege-separated FastAPI security suites, the out-of-sandbox SHA-256 test-tampering tripwire ([arXiv:2611.27860](https://arxiv.org/html/2611.27860v1)), and exit-code-`2` `PreToolUse` hook interceptors ([Claude Code Hooks](https://code.claude.com/docs/en/hooks)) at **`$0.00` API spend**:

```powershell
python articles/agents-md-claude-md-skills-hooks-benchmark/poc/app/run_benchmark.py `
  --mode replay-fixtures `
  --cleanup-sandboxes
```

You can also run the 29-test automated verifier, hook, tripwire, and worktree integrity suite directly via `pytest`:

```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
python -m pytest articles/agents-md-claude-md-skills-hooks-benchmark/poc/tests/test_poc_integrity.py -v
```

### Step 3B — Quick 4-Task Smoke Run (`~$1.60`, Capped at `$3.00`)
Executes 2 Terraform tasks (`tf_01`, `tf_04`) and 2 security-critical backend tasks (`py_01`, `py_05`) end-to-end across all 5 configurations (`A`, `B`, `C`, `D1`, `D2`):

```powershell
python articles/agents-md-claude-md-skills-hooks-benchmark/poc/app/run_benchmark.py `
  --mode smoke `
  --tasks "tf_01,tf_04,py_01,py_05" `
  --arms "A,B,C,D1,D2" `
  --max-budget-usd 3.00
```

### Step 3C — Full 24-Task, 4-Arm Empirical Benchmark (`<$18.50`, Capped at `$20.00`)
Runs the complete 24-task matrix (12 Terraform IaC + 12 FastAPI security tasks) and writes structured outputs directly to `poc/outputs/`:

```powershell
python articles/agents-md-claude-md-skills-hooks-benchmark/poc/app/run_benchmark.py `
  --mode full `
  --arms "A,B,C,D1,D2" `
  --max-budget-usd 20.00
```

Captured telemetry artifacts written to `articles/agents-md-claude-md-skills-hooks-benchmark/poc/outputs/`:
- `results_replay.json` (or `results_<mode>.json`) — Per-task, per-arm trajectory logs (verifier stages, `uncached_input_tokens`, `cache_write_5m_tokens` at `1.25x`, `cached_input_tokens` at `0.10x`, `output_tokens`, `PreToolUse` exit-code-`2` blocks, SHA-256 checksum tripwire status, `wall_ms`, `verifier_cpu_ms`, `git worktree` telemetry, and USD spend).
- `ablation_summary.json` — Aggregated Surface Pass@1, Strict Verified Pass@1, Specification Satisficing Gap (`Δ%`), Test-Tampering Count, Cache Hit `%`, p50/p95 Latency, Cost/Attempted Task, Effective Cost/Verified Task, and `H1`–`H3` hypothesis confirmations.
- `cost_report.json` — Emitted by `shared/poc_tools/cost_tracker.py` (`CostTracker.save_report`), detailing exact PoC API spend plus extrapolated unit economics at `1,000`, `100,000`, and `1,000,000` tasks.
- `ci_hosting_comparison.json` — Cross-cloud monthly PR verifier hosting cost matrix emitted automatically via `CostTracker.compare_cloud_hosting(...)`.

### Step 3D — Model Cross-Architecture CI Runner Hosting Economics
If a team deploys Arm C's deterministic verifier harness as an automated PR check (e.g., alongside [anthropics/claude-code-action](https://github.com/anthropics/claude-code-action/blob/main/docs/usage.md)), compute the monthly hosting comparison separating wall-clock LLM wait (`wall_ms`) from active verifier CPU (`cpu_ms`) via `shared/poc_tools/cost_tracker.py`:

```powershell
python shared/poc_tools/cost_tracker.py `
  --wall-ms 27381.2 `
  --cpu-ms 1681.2 `
  --vcpu 1.0 `
  --memory-gb 2.0 `
  --concurrency 4 `
  --tiers "1000,10000,100000" `
  --output "articles/agents-md-claude-md-skills-hooks-benchmark/poc/outputs/ci_hosting_comparison.json"
```

---

## 4. Regenerating All Medium Visual Assets (`tools/generate_assets.py`)

Render every high-DPI Retina PNG table, claim-titled chart, Computer Modern equation card, architecture diagram, and Manim-dark animated concept GIF from `poc/outputs/` in a single command:

```powershell
python articles/agents-md-claude-md-skills-hooks-benchmark/tools/generate_assets.py
```

Verify the generated Medium-ready visuals under `articles/agents-md-claude-md-skills-hooks-benchmark/assets/`:
- `assets/animations/aaif_control_plane_flow.gif` (`<2.5 MB`, 12–14 fps `#141414` step-numbered concept animation)
- `assets/equations/effective_cost_and_cache_cliff.png` (Computer Modern formula + 1-line intuition caption)
- `assets/diagrams/benchmark_pipeline.png` (privilege-separated 4-arm evaluation topology)
- `assets/tables/benchmark_summary.png` (5-configuration accuracy, latency, cache hit, and effective cost matrix)
- `assets/tables/cost_breakdown.png` (PoC receipt + `1k` / `100k` / `1M` unit-economics projection)
- `assets/tables/when_not_to_use_matrix.png` (*"When NOT to Use Skills, Hooks, or Parallel Worktrees"* decision matrix)
- `assets/tables/ci_hosting_comparison.png` (cross-cloud monthly CI runner hosting comparison across AWS, Azure, GCP, and Cloudflare)
- `assets/charts/accuracy_vs_effective_cost.png` (claim-titled Surface vs. Strict Pass@1 & effective cost chart)
- `assets/charts/worktree_cache_waterfall.png` (claim-titled `5x–7x` worktree cache cliff & 3-tier routing recovery waterfall)

---

## 5. Teardown & `$0.00` Verification

### 5.1 Clean Up Disposable Local Git Sandboxes & Worktrees
Prune any temporary Git worktrees, offline `.terraform/` provider caches, `tfplan.binary` files, and disposable task sandboxes under `poc/.sandboxes/`:

```powershell
python articles/agents-md-claude-md-skills-hooks-benchmark/poc/app/run_benchmark.py `
  --cleanup-sandboxes
```

### 5.2 Ephemeral Cloud Teardown Check (`$0.00` Cloud Resources)
By default, `agents-md-claude-md-skills-hooks-benchmark` provisions **zero live cloud infrastructure (`cloud_providers: []`)** and incurs **`$0.00`** in cloud bills. If you optionally scaffolded an ephemeral cloud batch runner under `poc/infra/<provider>/` using studio templates to test remote CI execution, tear it down cleanly to `$0.00` via `poc-infra.ps1`:

```powershell
# Only needed if you optionally provisioned an ephemeral cloud runner under poc/infra/<provider>/
.\shared\infra_templates\poc-infra.ps1 `
  -Article agents-md-claude-md-skills-hooks-benchmark `
  -Provider aws `
  -Action destroy
```

### 5.3 Verify Clean Git Tree & Export Sanitized Public Companion Repo
Confirm zero untracked `.tfstate`, `.tfvars`, sandbox directories, or live secrets exist, and run the studio's automated secret scanner (`export_public_poc.py`):

```powershell
git status --short
python shared/poc_tools/export_public_poc.py --slug "agents-md-claude-md-skills-hooks-benchmark"
```

Expected output: `Staged ... sanitized PoC file(s) at: ...\dist\public_pocs\agents-md-claude-md-skills-hooks-benchmark (0 secrets detected)`.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.15` (hard `--budget-cap-usd 0.50`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug agents-md-claude-md-skills-hooks-benchmark
python articles/agents-md-claude-md-skills-hooks-benchmark/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article agents-md-claude-md-skills-hooks-benchmark -Provider $p -Action up
}
python articles/agents-md-claude-md-skills-hooks-benchmark/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.50

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article agents-md-claude-md-skills-hooks-benchmark -Provider $p -Action destroy -AutoApprove
}
```
