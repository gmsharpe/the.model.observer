# Running the PoC: MCP Apps vs. Hardcoded React Tool Renderers

Reproducible `$0.00` benchmark comparing **Hardcoded React 19 Renderers**, **Declarative JSON Catalogs** (`prefab-ui` / A2UI pattern), and **MCP Apps `ui://` Sandboxed Iframes** (single-sandboxed frame vs. double-sandboxed proxy per `ext-apps` Issue #716) across bundle footprint, Playwright Chromium hydration latency, 5-turn multi-tool `cardKey` deduplication, nested SaaS/LTI 1.3 iframe CSP/CHIPS security, and cross-cloud SSE streaming unit economics.

## Prerequisites & Compatible Environments

- **IDEs / Dev Environments**: Any editor or terminal (VS Code, Cursor, JetBrains, Neovim, or plain shell — zero IDE lock-in).
- **Required**:
  - **Python 3.11+** (`python --version`)
  - **Playwright Chromium** (`pip install -r requirements.txt && python -m playwright install chromium`) for live DOM/iframe hydration telemetry (optional `--no-browser` flag falls back to calibrated timings in headless CI without Chromium).
  - **pytest 8+** (`pip install pytest`) for unit & regression tests.
- **Optional (Cloud IaC Validation / Live Cloud Track)**:
  - **Terraform 1.6+** (`terraform version`) for offline validation (`init -backend=false && validate`) or optional ephemeral Azure/Cloudflare deployment.
  - **Azure CLI (`az`)** and/or **`CLOUDFLARE_API_TOKEN`** environment variable *only* if you opt into live cloud applies.

## Core Libraries & What Each Does

| Module / Library | Role in This PoC |
| :--- | :--- |
| `app/mcp_ui_server.py` (`FastMCPUIEmitter`) | Emits apples-to-apples SSE frames for hardcoded React tool parts, declarative JSON component trees, and `text/html;profile=mcp-app` `ui://` resources with `_meta.ui.csp`. |
| `app/card_deduplicator.py` | Replays `data/rag_5turn_trace.json` comparing naive array-append streaming against deterministic `(turn_id, tool_call_id, resource_uri)` `cardKey` upserts and `splitMCPAppTools` app-only isolation. |
| `app/iframe_security_audit.py` | Audits 6 nested SaaS/LTI 1.3 iframe security invariants (CHIPS `Partitioned` cookies, `frame-ancestors`, `srcdoc` sandbox escape, `_meta.ui.csp`, `postMessage` origin checks, nested handshake). |
| `app/run_benchmark.py` (`playwright`) | Launches headless Chromium against a loopback HTTP harness to measure p50/p95 hydration latency across all 4 DOM/iframe topologies, then computes cross-cloud SSE unit economics. |
| `infra/azure/` & `infra/cloudflare/` | Scale-to-zero Azure Container Apps (Consumption) and Cloudflare Workers SSE edge proxy Terraform templates with mandatory `ephemeral = "true"` tags and zero committed secrets. |

## What It Costs to Duplicate

| Track | Exact Cost | Why |
| :--- | :--- | :--- |
| **Default Local Replay (`app/run_benchmark.py` + `pytest` + offline `terraform validate`)** | **`$0.00`** | Uses deterministic 5-turn RAG replay fixture (`data/rag_5turn_trace.json`), loopback Playwright Chromium, and offline Terraform schema validation—zero LLM API keys or cloud accounts needed. |
| **Optional Live Ephemeral Cloud Track (Azure ACA + Cloudflare Workers)** | **`$0.00` – `$0.05` + optional `$5/mo` Workers Paid** | Azure Container Apps Consumption scales to `min_replicas = 0` (`$0` idle); Cloudflare Workers free tier covers smoke testing (`100k req/day`), Paid plan is `$5/mo` if evaluating high-volume load tests. Tear down immediately after testing. |

## Quickstart (`$0.00` Local Replay)

Run from inside `poc/`:

```powershell
# 1. Install dependencies (Playwright + pytest)
pip install -r requirements.txt
python -m playwright install chromium

# 2. Run the full live-Chromium benchmark + deduplication + security + cost audit
python app/run_benchmark.py --trials 25

# 3. Run Break-It-On-Purpose failure demos (non-zero exit code 2 by design)
python app/card_deduplicator.py --disable-dedup --disable-tool-split --no-write
python app/iframe_security_audit.py --insecure-sandbox --no-write
python app/iframe_security_audit.py --disable-chips --no-write

# 4. Run the automated pytest suite (always set PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 on Windows)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
pytest -v tests/test_mcp_ui_benchmark.py
```

Outputs are written cleanly to `outputs/`:
- `outputs/benchmark_results.json` — Combined latency, bundle, SSE wire KB, dedup, security, and cost summary.
- `outputs/dedup_audit.json` — Naive vs. `cardKey`-only vs. `cardKey + splitMCPAppTools` comparison.
- `outputs/iframe_security_audit.json` — 6-control nested SaaS/LMS iframe security scorecard.
- `outputs/cost_report.json` — Cross-cloud SSE streaming unit economics (`1k` / `10k` / `100k` monthly sessions) and break-even crossover thresholds.

## Offline Terraform Validation (`$0.00`, Zero Cloud Credentials)

```powershell
$env:CHECKPOINT_DISABLE="1"
$env:TF_IN_AUTOMATION="1"

terraform -chdir=infra/azure init -backend=false -input=false
terraform -chdir=infra/azure validate

terraform -chdir=infra/cloudflare init -backend=false -input=false
terraform -chdir=infra/cloudflare validate
```

## Optional Live Cloud Deploy & Verified Teardown (`-> $0.00`)

Never commit `terraform.tfvars` (copy from `terraform.tfvars.example` locally; `.gitignore` excludes `*.tfvars` and `*.tfstate*`).

```powershell
# Azure Container Apps (Consumption, min_replicas = 0)
Copy-Item infra/azure/terraform.tfvars.example infra/azure/terraform.tfvars
terraform -chdir=infra/azure init
terraform -chdir=infra/azure apply
# ... run smoke curl against container_app_fqdn ...
terraform -chdir=infra/azure destroy -auto-approve

# Cloudflare Workers SSE Edge Proxy (set $env:CLOUDFLARE_API_TOKEN first)
Copy-Item infra/cloudflare/terraform.tfvars.example infra/cloudflare/terraform.tfvars
terraform -chdir=infra/cloudflare init
terraform -chdir=infra/cloudflare apply
# ... run smoke curl against worker endpoint ...
terraform -chdir=infra/cloudflare destroy -auto-approve
```

Verify zero lingering resources:
- **Azure**: `az group list --tag article=mcp-apps-vs-react-tool-renderers-benchmark --output table` (must return empty).
- **Cloudflare**: Confirm the `poc-mcp-ui-*` worker no longer appears in Workers & Pages.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/azure/main.tf`](./infra/azure/main.tf) · [`infra/cloudflare/main.tf`](./infra/cloudflare/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.35` (hard `--budget-cap-usd 0.75`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug mcp-apps-vs-react-tool-renderers-benchmark
python articles/mcp-apps-vs-react-tool-renderers-benchmark/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("azure", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article mcp-apps-vs-react-tool-renderers-benchmark -Provider $p -Action up
}
python articles/mcp-apps-vs-react-tool-renderers-benchmark/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.75

# 3. Mandatory $0.00 teardown
foreach ($p in @("azure", "cloudflare")) {
    .\shared\infra_templates\poc-infra.ps1 -Article mcp-apps-vs-react-tool-renderers-benchmark -Provider $p -Action destroy -AutoApprove
}
```
