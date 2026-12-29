# Running the PoC: The MCP Token Cliff (`fastmcp-code-mode-prompt-caching-benchmark`)

Reproducible execution, telemetry capture, Medium visual asset generation, and `$0` cleanup guide for **"The MCP Token Cliff: Does FastMCP Code Mode Still Beat Tool Calling After Prompt Caching and Retry Loops?"**

> **Cloud Spend Footprint: `$0.00` (100% Local Loopback + `pydantic-monty` Micro-Sandbox)**
> This benchmark provisions **zero** standing cloud infrastructure (`cloud_providers: []` in `article.yaml`). All four simulated enterprise Streamable-HTTP MCP domain servers (`crm`, `ticketing`, `billing`, `analytics_sql`), the FastMCP v3.1 [`CodeMode()`](https://gofastmcp.com/docs/servers/transforms/code-mode) transform, and the `MontySandboxProvider` (`pydantic-monty`) run locally on ephemeral loopback sockets (`127.0.0.1`). Cross-cloud hosting unit economics are modeled deterministically from measured `wall_ms` and active `cpu_ms` via `shared/poc_tools/cost_tracker.py`.

---

## 1. Execution Modes & Expected API Spend

| Run Mode | CLI Flag | Scope | Wall Time | Expected LLM API Cost |
| :--- | :--- | :--- | :--- | :--- |
| **Deterministic Replay (Default CI / Reader Audit)** | `--mode replay` | Executes all 120 golden tasks × $k = 5$ trials (`12,000` runs across 5 architectural variants, 2 chaos regimes, and 2 model tiers) against isolated SQLite savepoints + subprocess micro-sandbox, runs `$0` OpenTelemetry span/SQLite checks + 1,000-draw Rogan-Gladen bootstrap CIs, and writes `poc/outputs/` + `assets/tables/*.json` | `~1.5–2 min` (`<15s` with `--smoke`) | **`$0.00`** |
| **Live Smoke Verification** | `--mode live --smoke` | 12 stratified tasks (6 point lookups + 6 500-row fan-outs) × $k = 2$ trials across Arch A, B, and C to verify live prompt-cache hit headers and Monty sandbox limits | `~3–4 min` | **`~$0.35 – $0.55`** |
| **Full Empirical Matrix** | `--mode live --full` | Full 120 golden tasks × $k = 5$ trials across `10/25/75/200` tools, $\lambda \in \{0.00, 0.15\}$ faults, and frontier vs. mid-tier models (recorded to cassettes + `cost_report.json`) | `~38–50 min` | **`~$8.40 – $11.90`** |

---

## 2. Prerequisites

- **OS & Shell**: Windows PowerShell 7+ (`pwsh`), macOS, or Linux. Run all commands below from the repository root.
- **Python**: Python `3.12+` with `uv` (`>= 0.5`, recommended) or standard `python -m venv`.
- **Core Python Dependencies** (pinned in `articles/fastmcp-code-mode-prompt-caching-benchmark/poc/requirements.txt`):
  - `fastmcp>=3.1.0` (`CodeMode` server transform) & `pydantic-monty>=0.2.0` (`MontySandboxProvider` resource-capped sandbox)
  - `mcp>=1.9.0` (stateless July-2026 Streamable-HTTP transport)
  - `pydantic-evals>=0.4.0` & `opentelemetry-sdk>=1.28.0` (`$0` OpenTelemetry span-tree assertions)
  - `deepeval>=2.6.0` ([`MCPUseMetric`](https://deepeval.com/docs/getting-started-mcp) trajectory scorer)
  - `anthropic>=0.42.0`, `openai>=1.58.0`, `google-genai>=1.2.0`, `httpx>=0.28.0`
  - `numpy>=2.1.0`, `scipy>=1.14.0`, `matplotlib>=3.9.0`, `Pillow>=11.0.0` (Rogan-Gladen bootstrap CIs & Medium PNG/GIF renderers)
- **Optional Diagram CLI**: `@mermaid-js/mermaid-cli` (`mmdc`) on `PATH` for local `.mmd -> .png` compilation (`shared/asset_tools/render_diagram.py` automatically handles fallback rendering if `mmdc` is absent).

### Install Virtual Environment

```powershell
# From repository root
uv venv articles/fastmcp-code-mode-prompt-caching-benchmark/poc/.venv --python 3.12
uv pip install --python articles/fastmcp-code-mode-prompt-caching-benchmark/poc/.venv/Scripts/python.exe `
  -r articles/fastmcp-code-mode-prompt-caching-benchmark/poc/requirements.txt
```

*(If not using `uv`, run `python -m venv articles/fastmcp-code-mode-prompt-caching-benchmark/poc/.venv` and `articles/fastmcp-code-mode-prompt-caching-benchmark/poc/.venv/Scripts/pip install -r articles/fastmcp-code-mode-prompt-caching-benchmark/poc/requirements.txt`.)*

---

## 3. Secret Hygiene (`.env.example` & `*.tfvars.example`)

Never hardcode API keys, account IDs, or tokens in Python scripts or committed configs. Only `poc/.env.example` (and `*.tfvars.example` if optional cloud templates are copied) may be tracked in git.

1. Copy the example environment template to a local gitignored `.env` file:

```powershell
Copy-Item `
  articles/fastmcp-code-mode-prompt-caching-benchmark/poc/.env.example `
  articles/fastmcp-code-mode-prompt-caching-benchmark/poc/.env
```

2. Populate `articles/fastmcp-code-mode-prompt-caching-benchmark/poc/.env` (leave keys blank if running `--mode replay` at `$0.00`):

```dotenv
# LLM Provider Credentials (required ONLY for --mode live; unused in --mode replay)
ANTHROPIC_API_KEY=sk-ant-...
OPENAI_API_KEY=sk-proj-...
GEMINI_API_KEY=AIza...

# Deterministic Benchmark & Chaos Controls
BENCHMARK_CONCURRENCY=4          # Caps concurrent upstream LLM requests to avoid confounding provider 429s
CHAOS_SEED=20261208              # Deterministic PRNG seed for ReliabilityBench fault injection
CHAOS_LAMBDA=0.15                # 0.10 HTTP-429 + 0.03 additive schema drift + 0.02 1.5s timeout

# pydantic-monty Sandbox Hardening Limits
MONTY_MAX_MEM_MB=64
MONTY_TIMEOUT_SEC=5.0
MONTY_MAX_RECURSION=50
MONTY_MAX_STDIO_TOKENS=1500
```

3. **Optional Ephemeral Cloud Sandbox Hygiene (`*.tfvars.example`)**:
   - Default runs require **no Terraform and no cloud account**.
   - If you optionally test remote latency by deploying one of the studio's starter containers from `shared/infra_templates/{cloudflare,gcp,aws,azure}` into `poc/infra/<provider>/`, copy `terraform.tfvars.example` to a gitignored `terraform.tfvars`, retain local `.tfstate`, and preserve mandatory ephemeral tags (`project = "medium-poc"`, `article = "fastmcp-code-mode-prompt-caching-benchmark"`, `ephemeral = "true"`).

---

## 4. Step-by-Step Execution & Asset Generation

Set a PowerShell alias to the PoC virtual environment interpreter for convenience:

```powershell
$PY = "articles/fastmcp-code-mode-prompt-caching-benchmark/poc/.venv/Scripts/python.exe"
```

### Step 1 — Seed Deterministic Enterprise SQLite Fixtures & Tool Catalogs (`10/25/75/200` Tools)

Generates `poc/data/enterprise_seed.sqlite` (2,500 accounts, 12,000 invoices, 8,500 tickets, 40 SKU rules), frozen lexicographically sorted tool schemas (`poc/data/tool_catalogs/catalog_{10,25,75,200}.json`), `poc/data/golden_tasks_120.jsonl`, and `poc/data/human_gold_calibration_80.jsonl`:

```powershell
& $PY articles/fastmcp-code-mode-prompt-caching-benchmark/poc/app/seed_fixtures.py --seed 20261208
```

### Step 2 — Run the Benchmark Harness & Emit `poc/outputs/cost_report.json`

Choose one of the three modes:

```powershell
# Option A ($0.00): Run full 12,000-trial deterministic replay & recompute all metrics + Rogan-Gladen CIs
& $PY articles/fastmcp-code-mode-prompt-caching-benchmark/poc/app/run_benchmark.py --mode replay

# Option A-Fast ($0.00, <10s): Quick 12-task stratified deterministic smoke replay
& $PY articles/fastmcp-code-mode-prompt-caching-benchmark/poc/app/run_benchmark.py --mode replay --smoke

# Run the unit & sandbox security verification suite (5 tests, 0 warnings)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
& $PY -m pytest articles/fastmcp-code-mode-prompt-caching-benchmark/poc/tests/test_mcp_benchmark.py -v

# Option B (~$0.45, ~3 min): Live API smoke test verifying prompt-cache hit rates & sandbox caps
& $PY articles/fastmcp-code-mode-prompt-caching-benchmark/poc/app/run_benchmark.py --mode live --smoke

# Option C: Full live API multi-provider benchmark
& $PY articles/fastmcp-code-mode-prompt-caching-benchmark/poc/app/run_benchmark.py --mode live --full
```

Verify the generated telemetry artifacts in `articles/fastmcp-code-mode-prompt-caching-benchmark/poc/outputs/`:
- `results_matrix.json` — Stratified `pass@1`, `pass^5`, raw vs. Rogan-Gladen calibrated accuracy ([arXiv:2511.21140](https://arxiv.org/abs/2511.21140)) with 95% bootstrap CIs, `MCPUseMetric`, `EASR` ([arXiv:2608.00805](https://arxiv.org/abs/2608.00805)), p50/p95 `wall_ms`, active `cpu_ms`, sandbox retry counts, and cache hit ratios.
- `span_traces.jsonl` — OpenTelemetry span trees + SQLite state-diff audit verdicts per trial.
- `rogan_gladen_calibration.json` — Sensitivity ($\hat{q}_1$), specificity ($\hat{q}_0$), Youden's $J$, and evaluation cost savings vs. frontier-only judging.
- `cost_report.json` — Cent-level PoC invoice generated via `shared/poc_tools/cost_tracker.py` (`CostTracker.save_report(...)`) with production unit-economics extrapolations (`per_1k_tasks`, `per_100k_tasks`, `per_1m_tasks`).

### Step 3 — Generate Cross-Architecture Cloud Hosting Comparison Spec

Feed the measured gateway/sandbox wall-clock wait (`avg_wall_ms`) and active sandbox CPU duration (`avg_cpu_ms`) from `results_matrix.json` into `shared/poc_tools/cost_tracker.py` to model monthly hosting across Cloudflare Workers ([Durable Objects / active CPU-ms billing](https://developers.cloudflare.com/durable-objects/platform/pricing/)), [Google Cloud Run](https://docs.cloud.google.com/run/docs/configuring/billing-settings), AWS Lambda, and AWS Fargate:

```powershell
& $PY shared/poc_tools/cost_tracker.py `
  --wall-ms 8804 `
  --cpu-ms 15 `
  --vcpu 1.0 `
  --memory-gb 1.0 `
  --concurrency 10 `
  --tiers "10000,100000,1000000" `
  --output "articles/fastmcp-code-mode-prompt-caching-benchmark/assets/tables/arch_cost_comparison.json"
```

### Step 4 — Render All Medium-Ready PNG Tables, Charts, Equations, Diagrams & GIFs

Execute the per-article asset pipeline (`tools/generate_assets.py`), which invokes `shared/asset_tools/{render_animation,render_equation,render_diagram,render_chart,render_table}.py`:

```powershell
& $PY articles/fastmcp-code-mode-prompt-caching-benchmark/tools/generate_assets.py
```

Confirm all rendered visual artifacts exist under `articles/fastmcp-code-mode-prompt-caching-benchmark/assets/`:
- `assets/animations/token_cliff_mechanics.gif` (`< 3 MB`, 14 fps `#141414` Manim-dark 4-step storyboard)
- `assets/equations/effective_cached_cost_eq.png` & `assets/equations/rogan_gladen_eq.png`
- `assets/diagrams/mcp_architectures_zoom.png`
- `assets/charts/cached_crossover_curve.png`, `chaos_retry_dumbbell.png`, `fanout_cost_waterfall.png`
- `assets/tables/benchmark_summary.png`, `cost_breakdown.png`, `arch_cost_comparison.png`, `when_not_to_use_matrix.png`

### Step 5 — Verify Bibliography URLs & (Optional) Export Sanitized Public Companion Bundle

```powershell
& $PY .agents/skills/article-research/scripts/verify_sources.py `
  --sources "articles/fastmcp-code-mode-prompt-caching-benchmark/research/sources.json"

& $PY shared/poc_tools/export_public_poc.py --slug "fastmcp-code-mode-prompt-caching-benchmark"
```

---

## 5. Teardown & `$0` Resource Verification

### A. Default Local-Only Cleanup (`$0.00` Cloud Spend)

`run_benchmark.py` runs in-process `MontySandboxProvider` workers and shuts down local Streamable-HTTP `uvicorn`/`httpx`ASGI lifespan transports automatically via context managers on exit. To wipe local scratch SQLite trial clones and temporary Monty bytecode caches while preserving `poc/outputs/` and `assets/`:

```powershell
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue `
  articles/fastmcp-code-mode-prompt-caching-benchmark/poc/data/tmp_trials, `
  articles/fastmcp-code-mode-prompt-caching-benchmark/poc/app/__pycache__
```

To reclaim disk space completely after publishing, remove `articles/fastmcp-code-mode-prompt-caching-benchmark/poc/.venv`. Zero background daemons, containers, or cloud resources remain active.

### B. Optional Ephemeral Cloud Endpoint Teardown (Only If `poc/infra/<provider>` Was Deployed)

If you optionally copied and applied an ephemeral remote target template under `articles/fastmcp-code-mode-prompt-caching-benchmark/poc/infra/<provider>/`, tear it down cleanly to **`$0`** using the studio infrastructure wrapper and confirm `0` remaining resources in local Terraform state:

```powershell
.\shared\infra_templates\poc-infra.ps1 `
  -Article fastmcp-code-mode-prompt-caching-benchmark `
  -Provider cloudflare `
  -Action destroy
```

*(Substitute `-Provider gcp`, `aws`, or `azure` for whichever optional provider directory you initialized.)*

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/cloudflare/main.tf`](./infra/cloudflare/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.20` (hard `--budget-cap-usd 0.75`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug fastmcp-code-mode-prompt-caching-benchmark
python articles/fastmcp-code-mode-prompt-caching-benchmark/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article fastmcp-code-mode-prompt-caching-benchmark -Provider $p -Action up
}
python articles/fastmcp-code-mode-prompt-caching-benchmark/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.75

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article fastmcp-code-mode-prompt-caching-benchmark -Provider $p -Action destroy -AutoApprove
}
```
