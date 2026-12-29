# Running the PoC: Crash-Safe and Wallet-Safe (`durable-agents-financial-circuit-breakers`)

Reproduce the complete Track A (durable execution runtimes), Track B (in-memory vs. co-journaled financial circuit breakers), Track C (prefix-safe tail pruning, 4-way OTel/`ccusage` reconciliation, and `PreToolUse`/`PostToolUse` pytest hooks), and cross-cloud unit-economics benchmark locally for **`$0.00`**—with zero IDE lock-in and zero cloud credentials required.

---

## 1. Prerequisites & Compatible Environments

- **Compatible IDEs / Editors**: Any terminal + editor (VS Code, Cursor, PyCharm, Neovim, or plain PowerShell / bash). Zero proprietary IDE extensions required.
- **Required for `$0.00` Local Replay (Default)**:
  - **Python `3.12+`** (stdlib `sqlite3`, `hashlib`, `json`, `subprocess`, `tempfile`)
  - **`pytest >= 8.3.0`** (for `C4` `PostToolUse` hook verification and unit tests)
  - **Node.js `>= 22`** (executes `poc/app/js_breaker_worker.mjs` for Arm `B3` `@monetisebg/circuit-breaker` process-crash tests; falls back cleanly to Python if Node is absent)
- **Optional (Only for Live API Smoke or Ephemeral Cloud Terraform)**:
  - **Terraform `>= 1.6.0`** (offline schema validation requires zero credentials; `apply`/`destroy` requires AWS/Cloudflare credentials)
  - **Docker Desktop / Compose** (optional, only if running live Postgres 16 / Restate / Temporal / OTel Collector containers via `poc/docker-compose.yml`)
  - **`ANTHROPIC_API_KEY`** (optional, only for `--mode live-smoke`, hard-capped at `<$0.50`)

## 2. Core Libraries & What Each Does

| Library / Module | Role in This PoC | Required for `$0.00` Replay? |
| :--- | :--- | :--- |
| **`sqlite3` (Python stdlib, WAL + `synchronous=FULL`)** | Powers `A1` Pi Durable effect sandwich, `A2` DBOS step journal, `A3` Restate Virtual Object WAL, `A4` Temporal event history, `B4` co-journaled circuit-breaker ledger, and the append-only mock MCP idempotency audit table. | Yes |
| **`hashlib` (Python stdlib SHA-256)** | Computes deterministic idempotency keys (`workflow_id + turn + tool + args`), loop-detection tool signatures, and exact byte-prefix KV-cache digests (`Tools -> System -> Messages`). | Yes |
| **`pytest` (`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`)** | Executes both our 20-test PoC verification suite (`test_benchmark.py` + `test_pydantic_fastmcp_otel_breaker.py`) and out-of-band `PostToolUse` verification over `py_01`–`py_05` (`Arm C4`). | Yes |
| **`pydantic` / `fastmcp` / `httpx`** | Powers the typed PydanticAI v2 `Capability` route/budget guard, real `fastmcp.server.middleware.Middleware.on_call_tool` short-circuiting, OTel/OpenInference 4-way normalizer (`pydantic-ai#4364` / `langfuse#13571`), and pooled `httpx.AsyncClient` loopback benchmark (`pydantic_fastmcp_otel_breaker.py`). | Yes |
| **Node.js `>= 22` (`js_breaker_worker.mjs`)** | Runs Arm `B3` (`@monetisebg/circuit-breaker` semantics) in isolated OS processes so injected `SIGKILL` crashes physically wipe RAM accumulators. | Recommended (fallback included) |
| **`shared/poc_tools/cost_tracker.py` (`CostTracker`)** | Records exact PoC spend (`$0.00` replay) and generates `poc/outputs/cost_report.json` + `assets/tables/arch_cost_comparison.json`. | Yes |
| **`anthropic` / `boto3` / `opentelemetry-sdk`** | Optional live API smoke path (`--mode live-smoke` with free `models.list()` pre-flight) and optional live OTLP export. | Optional (`requirements.txt`) |

---

## 3. Basic Setup & What It Costs to Duplicate

| Track | Credentials Needed | Exact Duplication Cost | What It Verifies |
| :--- | :--- | :--- | :--- |
| **Default Full Benchmark (`--mode replay`)** | **None** | **`$0.00`** | All 5 Track A arms (`2,000` fault-injected runs), all 5 Track B breakers (real Node v22 + SQLite WAL), all 4 Track C pruning/hook arms (`py_01`–`py_05` real pytest + 4-way OTel/`ccusage` reconciliation), and `1k–1M` unit-economics projections. |
| **Offline Terraform Validation (`validate-offline`)** | **None** | **`$0.00`** | Syntax + provider schema verification for AWS Bedrock AIP / CloudWatch / S3 claim-check (`hashicorp/aws v5.100.0`) and Cloudflare R2 / D1 / KV (`cloudflare/cloudflare v4.52.11`). |
| **Optional Live Prompt-Cache Smoke (`--mode live-smoke`)** | `ANTHROPIC_API_KEY` in gitignored `.env` | **`<$0.50`** *(typical `~$0.02–$0.06`)* | Free `models.list()` pre-flight + 2-turn live Anthropic prompt-cache write/read confirmation pair. |
| **Optional Ephemeral Cloud Apply (`poc-infra.ps1 -Action up`)** | AWS / Cloudflare CLI auth | **`$0.00` idle** *(pay-per-token/request only, destroyed back to `$0.00`)* | Live tagged AWS Bedrock Application Inference Profile + CloudWatch OTel log group + S3/R2 claim-check buckets (zero NAT Gateways). |

---

## 4. Exact Run & Verification Commands (From Workspace Root)

### Step 1 — Run the Complete `$0.00` Replay Benchmark
```powershell
python articles/durable-agents-financial-circuit-breakers/poc/app/run_benchmark.py --mode replay --runs 50
```
Outputs written:
- `poc/outputs/benchmark_results.json` (unified summary across all tracks)
- `poc/outputs/durable_benchmark.json` (Track A: `A0–A4` latency, duplicates, `64 KiB` multiplier, `O(N^2)` history)
- `poc/outputs/breaker_benchmark.json` (Track B: `B0–B4` crash-loop budget reset & loop detection)
- `poc/outputs/otel_ccusage_reconciliation.json` (Track C: `C1–C4` SHA-256 prefix cache, `py_01`–`py_05` pytest hooks, OTel vs `ccusage` drift)
- `poc/outputs/cost_report.json` & `assets/tables/arch_cost_comparison.json` (`CostTracker` projections)

### Step 2 — Run Individual Track Scripts (Used in `self-study/labs.md`)
```powershell
# Lab 1 — Crash-Loop Budget Reset Drill (Track B)
python articles/durable-agents-financial-circuit-breakers/poc/app/run_breaker_bench.py --scenario crash-loop-reset --cap-usd 0.50 --mode replay

# Lab 2 — 30-Second Operational Ambiguity Timeout Audit (Track A)
python articles/durable-agents-financial-circuit-breakers/poc/app/run_durable_bench.py --fault timeout_30s_ambiguous_commit --runs 10 --mode replay

# Lab 3 — Prefix-Safe Tail Pruning & 4-Way OTel/ccusage Reconciliation (Track C)
python articles/durable-agents-financial-circuit-breakers/poc/app/run_pruning_and_hooks.py --compare-pruning --reconcile-ccusage --mode replay

# Lab 5 — PydanticAI v2 Capability + FastMCP v4 Middleware + OTel Cached-Token Double-Counting Fix ($0.00)
python articles/durable-agents-financial-circuit-breakers/poc/app/pydantic_fastmcp_otel_breaker.py
```
Outputs written by Lab 5:
- `poc/outputs/pydantic_fastmcp_otel_receipt.json` (OTel `pydantic-ai#4364` / OpenInference `langfuse#13571` premature false-trip telemetry, CI SHA-256 prefix-hash drift gate, PydanticAI v2 `openai:` route guard, and legacy regex/`urllib` vs. FastMCP `on_call_tool` + pooled `httpx` latency & TCP socket parity)

### Step 3 — Run the `pytest` Verification Suite (Windows Fast Mode)
```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'; python -m pytest articles/durable-agents-financial-circuit-breakers/poc/app -q
```
Expected result: `20 passed` (`15` core Track A/B/C tests + `5` PydanticAI v2 / FastMCP v4 / OTel normalization tests).

### Step 4 — Validate Ephemeral Terraform Stacks Offline (`$0.00`, Zero Credentials)
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File shared/infra_templates/poc-infra.ps1 -Article durable-agents-financial-circuit-breakers -Provider aws -Action validate-offline
powershell -NoProfile -ExecutionPolicy Bypass -File shared/infra_templates/poc-infra.ps1 -Article durable-agents-financial-circuit-breakers -Provider cloudflare -Action validate-offline
```

### Step 5 — Optional Budgeted Live API Smoke (`<$0.50` Cap — Only When Desired)
```powershell
Copy-Item articles/durable-agents-financial-circuit-breakers/poc/app/.env.example articles/durable-agents-financial-circuit-breakers/poc/app/.env
# Edit gitignored .env with your ANTHROPIC_API_KEY, then:
python articles/durable-agents-financial-circuit-breakers/poc/app/run_benchmark.py --mode live-smoke
```

---

## 5. Teardown (Cloud Resources -> `$0.00`)

If you optionally deployed live AWS or Cloudflare resources using `-Action up`, destroy them immediately afterward and verify zero lingering tagged resources:

```powershell
# 1. Destroy AWS ephemeral Bedrock AIP, CloudWatch Log Group, and S3 claim-check bucket
powershell -NoProfile -ExecutionPolicy Bypass -File shared/infra_templates/poc-infra.ps1 -Article durable-agents-financial-circuit-breakers -Provider aws -Action destroy

# 2. Destroy Cloudflare R2 claim-check bucket (empty objects first), D1 ledger, and KV policy namespace
powershell -NoProfile -ExecutionPolicy Bypass -File shared/infra_templates/poc-infra.ps1 -Article durable-agents-financial-circuit-breakers -Provider cloudflare -Action destroy

# 3. Verify zero orphaned AWS resources carrying our ephemeral tag
aws resourcegroupstaggingapi get-resources --tag-filters Key=article,Values=durable-agents-financial-circuit-breakers
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/cloudflare/main.tf`](./infra/cloudflare/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.25` (hard `--budget-cap-usd 0.75`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug durable-agents-financial-circuit-breakers
python articles/durable-agents-financial-circuit-breakers/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article durable-agents-financial-circuit-breakers -Provider $p -Action up
}
python articles/durable-agents-financial-circuit-breakers/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.75

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article durable-agents-financial-circuit-breakers -Provider $p -Action destroy -AutoApprove
}
```
