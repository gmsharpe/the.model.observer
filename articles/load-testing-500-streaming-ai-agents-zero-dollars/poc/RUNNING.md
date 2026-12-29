# Running the PoC: Load-Testing 500 Concurrent Streaming AI Agents for $0

Deterministic `$0.00` local harness for stress-testing a 2-replica streaming AI agent gateway (`50`–`500` concurrent virtual users) using seeded lognormal OpenAI/Anthropic SSE stubs, multi-turn MCP tool continuations, `asyncpg`-style bounded DB pools, stuck-stream watchdogs (`> 15 s`), Netflix/Klaviyo-style AIMD SCRAM `503 Retry-After` gates, FastAPI `0.135` `fastapi.sse` `SIGTERM` graceful draining (`event: reconnect` + `Last-Event-ID`), process-wide O(1) `ByteBudgetCache`, and 4-cloud drain/idle FinOps receipts.

## Prerequisites & Compatible Environments

- **IDEs / Editors**: Any standard editor or terminal works (VS Code, PyCharm, Neovim, Cursor, or plain shell — zero IDE lock-in).
- **Required Runtime**: Python `3.11+` (verified on Python `3.12.x`).
- **Optional CLI (Offline IaC Validation Only)**: Terraform `>= 1.6.0` (verified on `v1.9.3`) if validating the ephemeral Azure / AWS / Cloudflare templates in `infra/`. Zero cloud accounts or API keys are required for local execution.

### Core Libraries & What Each Does

| Package | Role in This PoC |
| :--- | :--- |
| `fastapi` | Exposes the async `StreamingResponse` / FastAPI `0.135` `EventSourceResponse` (`text/event-stream`) agent gateway, keepalive probes, and standalone SSE stub endpoints. |
| `uvicorn` | ASGI server for optional live HTTP/loopback execution and `SIGTERM` `Server.handle_exit` drain coordination. |
| `httpx` | Async HTTP client verifying real OpenAI/Anthropic SSE framing, `fastapi#15441` keepalives, `Last-Event-ID` resume, and `503 Retry-After` wire headers in `pytest`. |
| `pydantic` | Validates multi-turn `AgentTurnRequest` and `StubStreamRequest` contracts. |
| `cachetools` | Reproduces `TTLCache(maxsize=500)` and `TTLCache(getsizeof=sys.getsizeof)` shallow-size heap blowup against our O(1) `ByteBudgetCache`. |
| `pytest` | Executes the 14-test verification suite covering determinism, pool starvation, replica drift, watchdog aborts, AIMD SCRAM backoff, `SIGTERM` draining, `ByteBudgetCache`, and 4-cloud economics. |

## Duplication Cost Breakdown

- **Local Deterministic Replay (`$0.00`)**: Runs all four configurations across `50`–`500` VUs, the 5-check failure-mode audit, the 8 `pytest` checks, and `cost_tracker.py` unit-economics projections entirely offline with zero LLM API keys and zero cloud spend.
- **What This Avoids vs. Live LLM CI Sweeps**: Running an equivalent 500-VU, 3-turn MCP sweep against live commercial APIs costs **`$66.75`/run** on OpenAI GPT-4o (**`$2,002.50/mo`** at 30 CI runs), **`$90.00`/run** on Anthropic Claude Sonnet (**`$2,700.00/mo`**), or **`$400.00`/hr** on Azure OpenAI Provisioned Throughput Units (PTUs).
- **Optional Cloud Smoke Track (`$0.00` offline validate / `<$0.10` if ever applied and destroyed immediately)**: All Terraform definitions in `infra/{azure,aws,cloudflare}/` default to scale-to-zero SKUs (`min_replicas = 0`) and local gitignored `.tfstate`.

## Quickstart (`$0.00` Local Replay)

Run from the `poc/` directory:

```powershell
# 1. Install minimal Python dependencies
python -m pip install -r requirements.txt

# 2. Run the 14-test verification suite (disable global pytest plugins on Windows)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
pytest tests/ -v

# 3. Execute the full 50-500 VU sweep, 5-check failure-mode audit, Mashup M#4 SIGTERM/cache suite, and 4-cloud FinOps reports ($0.00)
python app/load_runner.py

# Optional: run only the FastAPI 0.135 SIGTERM drain, ByteBudgetCache & 4-cloud economics suite
python app/sigterm_drain_and_cache_bench.py
```

Outputs are written to `outputs/`:
- `outputs/load_sweep_results.json` — Per-configuration, per-VU (`50`–`500`) TTFT/ITL percentiles, DB pool timeouts, cross-replica drift, `503 Retry-After` telemetry, peak RSS, and client CPU headroom.
- `outputs/failure_mode_audit.json` — Isolated 5-check audit (`FM-01` through `FM-05`) proving each failure mode and `5/5` hardened pass status.
- `outputs/sigterm_drain_and_cache.json` — Mashup M#4 receipt (`4/4` checks): `fastapi#15441` keepalive caveat, ASGI `SIGTERM` `event: reconnect` + `Last-Event-ID` wire resume, 500-VU rolling restart survival across Cloud Run (`10 s`), ACA (`30 s` / `3,600 s`), Fargate (`120 s`), and Cloudflare Workers, 4-worker `TTLCache` vs. `ByteBudgetCache` heap benchmark, and 4-cloud monthly FinOps at `50 / 250 / 500` concurrent agents.
- `outputs/ci_cost_avoidance.json` — `100 / 500 / 1,000` VU CI token-bill comparison (Local Stub vs. GPT-4o-mini, GPT-4o, Claude Sonnet, Azure PTU).
- `outputs/cost_report.json` — `CostTracker` spend receipt (`$0.00`) + 4-cloud monthly compute table across Azure Container Apps, Google Cloud Run, AWS Fargate, AWS Lambda, and Cloudflare Workers.

### Break-It-On-Purpose Perturbation Commands (Exits `2` on Expected Failure)

```powershell
# Trigger asyncpg-style DB pool starvation inside SSE StreamingResponse
python app/load_runner.py --break-mode pool_starvation

# Trigger ~50% Turn-2 MCP continuation drift across 2 round-robin replicas
python app/load_runner.py --break-mode replica_drift

# Disable the >15s stuck-stream watchdog & client disconnect cleanup
python app/load_runner.py --break-mode disable_watchdog

# Disable AIMD SCRAM load shedding under a 500-VU burst
python app/load_runner.py --break-mode disable_scram

# Trigger Cloud Run's 10 s non-configurable SIGTERM->SIGKILL cliff on 500 active streams
python app/sigterm_drain_and_cache_bench.py --break-mode sigterm_cliff

# Trigger 3,879.5x shallow sys.getsizeof heap blowup across 4 Uvicorn workers (490 MB vs 32 MB cap)
python app/sigterm_drain_and_cache_bench.py --break-mode shallow_cache_oom
```

## Offline Multi-Cloud Terraform Validation & `$0.00` Teardown

Validate all three ephemeral cloud templates offline with zero cloud credentials:

```powershell
$env:CHECKPOINT_DISABLE = "1"
$env:TF_IN_AUTOMATION   = "1"

foreach ($provider in @("azure", "aws", "cloudflare")) {
    terraform -chdir="infra/$provider" fmt -check -write=false
    terraform -chdir="infra/$provider" init -backend=false -input=false
    terraform -chdir="infra/$provider" validate
}
```

If you ever opt into a live ephemeral cloud smoke deployment (copying `terraform.tfvars.example` -> `terraform.tfvars` locally; never commit `*.tfvars`), tear everything back down to **`$0.00`** immediately afterward:

```powershell
# Tear down dedicated ephemeral resources via the studio runner (from repo root)
.\shared\infra_templates\poc-infra.ps1 -Article load-testing-500-streaming-ai-agents-zero-dollars -Provider azure -Action destroy
.\shared\infra_templates\poc-infra.ps1 -Article load-testing-500-streaming-ai-agents-zero-dollars -Provider aws -Action destroy
.\shared\infra_templates\poc-infra.ps1 -Article load-testing-500-streaming-ai-agents-zero-dollars -Provider cloudflare -Action destroy

# Verify zero lingering tagged resources
az group list --tag article=load-testing-500-streaming-ai-agents-zero-dollars -o table
aws resourcegroupstaggingapi get-resources --tag-filters Key=Article,Values=load-testing-500-streaming-ai-agents-zero-dollars
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/azure/main.tf`](./infra/azure/main.tf) · [`infra/cloudflare/main.tf`](./infra/cloudflare/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.45` (hard `--budget-cap-usd 1.00`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug load-testing-500-streaming-ai-agents-zero-dollars
python articles/load-testing-500-streaming-ai-agents-zero-dollars/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "azure", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article load-testing-500-streaming-ai-agents-zero-dollars -Provider $p -Action up
}
python articles/load-testing-500-streaming-ai-agents-zero-dollars/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 1.00

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "azure", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article load-testing-500-streaming-ai-agents-zero-dollars -Provider $p -Action destroy -AutoApprove
}
```
