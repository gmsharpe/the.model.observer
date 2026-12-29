# Running the PoC: Kubernetes `InferencePool` v1, `llm-d` v1.0 EPP, Envoy Agent Router, Rust `agentgateway`, and LiteLLM

## Prerequisites & Compatible Environments
- **IDEs / Dev Environments**: Zero IDE lock-in — runs identically in VS Code, Cursor, JetBrains PyCharm, Neovim, or any terminal on Windows (PowerShell 7), macOS, or Linux.
- **Required (Stage 1 `$0.00` Local Replay)**:
  - Python `3.11+` (`3.12` verified) with `pip`.
- **Optional (Stage 2 `<$2` Ephemeral GKE Spot L4 Verification)**:
  - `terraform >= 1.6.0` (verified `1.9.3`), `gcloud` CLI, `kubectl`, and a GCP project with `NVIDIA L4` quota in `us-central1-a`.
  - **Zero LLM API keys required** for either Stage 1 or Stage 2 (Stage 2 pulls ungated Apache-2.0 `Qwen/Qwen2.5-14B-Instruct-AWQ`).

## Core Libraries & What Each Does
- `httpx`: Async HTTP/1.1 keep-alive client driving live loopback requests against the 4 mock `vLLM` replicas, 5 gateway routers, and out-of-band `llm-d` EPP server.
- `numpy`: Exact `p50` / `p95` / `p99` latency percentile aggregation across uncapped, fixed-QPS, and 32-turn multi-agent waves.
- `pyyaml`: Schema and configuration-alignment validation across Kubernetes YAML manifests (`k8s/inferencepool-v1.yaml`, `k8s/llmd-epp-config.yaml`, `k8s/envoy-agent-router.yaml`, `k8s/agentgateway-config.yaml`).
- `pytest`: Automated verification of all 4 empirical hypotheses, response-header mode checks, silent `PYTHONHASHSEED` skew collapse, and Terraform ephemeral hygiene.
- `matplotlib` / `pillow`: Programmatic regeneration of Medium visual charts, diagrams, tables, equations, and animations.

## Duplication Cost Breakdown
| Track | Cost to Duplicate | Why |
| :--- | :--- | :--- |
| **Stage 1: Local Multi-Replica Loopback Benchmark (`$0.00` Default)** | **`$0.00`** | Spawns 4 live local `asyncio` HTTP/SSE mock `vLLM` pods + 5 HTTP routers + live `llm-d` EPP scorer on `127.0.0.1` ephemeral ports. Zero cloud calls, zero API keys. |
| **Stage 1: Offline Kubernetes YAML & Terraform Schema Checks** | **`$0.00`** | Validates all `k8s/*.yaml` manifests via `pytest` and validates `infra/gcp/main.tf` via `terraform init -backend=false && terraform validate` with zero GCP credentials. |
| **Stage 2 (Optional): Ephemeral 2-Node GKE Spot L4 Verification** | **`~$1.27`** (`< $2.00` for 90 min) | 2× Spot `g2-standard-4` (`$0.423/hr` each = `$0.846/hr`) + 1× Spot `e2-standard-4` control node (`~$0.04/hr`), using the first free-tier GKE cluster (a 2nd cluster adds `$0.10/hr`). Teardown returns recurring spend to **`$0.00`**. |

## Quickstart (Stage 1 — `$0.00` Local Replay in ~40 Seconds)

From this PoC directory (`poc/` inside the studio repo, or the root of the exported companion repo):

```powershell
# 1. Install lightweight Python dependencies
pip install -r requirements.txt

# 2. Run Track 1A (proxy isolation), Track 1B (32-turn prefix-cache + non-RDMA P/D ablation), and Track 1C (unit economics)
python app/benchmark_runner.py

# 3. Run Track 2A (`prompt_cache_key` prefix-stability audit + CI SHA-256 gate) & Track 2B ($0.00 GuideLLM-style 50/150/250-VU SSE sweep)
python app/prefix_stability_and_sse_load_sweep.py

# 4. Verify all 11 unit, loopback-benchmark, prefix-stability, SSE-sweep, K8s YAML, and Terraform hygiene tests
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
pytest -v tests/
```

### Structured Output Receipts Emitted (`outputs/`)
- `outputs/benchmark_results.json` — Track 1A uncapped & fixed-QPS (`80`, `180` QPS) loopback metrics + Lin Sun Linux Fortio anchors, Track 1B 5-router 32-turn prefix-cache & TTFT receipts, verified `x-*` response headers, and `PYTHONHASHSEED`/`--block-size` skew perturbation.
- `outputs/disagg_ablation.json` — Non-RDMA VPC TCP disaggregation ablation (`aggregated_llmd_epp` vs. `unconditional_non_rdma_pd` vs. `conditional_disagg_handler >= 4,096`).
- `outputs/cost_report.json` — `CostTracker` receipts and `$/10,000` 32-turn agent sessions across GKE Spot L4 (`$0.423/hr`), On-Demand L4 (`$0.7068/hr`), Cloud Run L4 (`$1.1617/GPU-hr`), and Frontier API baselines.
- `outputs/arch_cost_comparison.json` — Cross-architecture monthly cost matrix (`1k`, `100k`, `1M` sessions/mo) + gateway control-plane hosting comparison.
- `outputs/prefix_stability_and_sse_sweep.json` — Track 2A live `llm-d` EPP `prompt_cache_key` prefix-stability audit (Clean vs. Volatile Timestamp vs. Unsorted MCP Tool Dict vs. Prepended Turn Hint + CI SHA-256 gate receipts) and Track 2B `$0.00` seeded GuideLLM-style 50/150/250-VU SSE TTFT/ITL/stuck-stream load-sweep receipts.

## Optional Stage 2: Ephemeral GKE Spot L4 Provisioning & `$0.00` Teardown

> **Safety Gate**: Never commit `infra/gcp/terraform.tfvars` or `*.tfstate*` files (`.gitignore` excludes them). Always run offline validation first.

```powershell
# 1. Validate Terraform syntax and GCP provider schema offline ($0.00, zero credentials)
$env:CHECKPOINT_DISABLE = "1"
$env:TF_IN_AUTOMATION = "1"
terraform -chdir=infra/gcp fmt -check -recursive
terraform -chdir=infra/gcp init -backend=false -input=false
terraform -chdir=infra/gcp validate

# 2. Configure your GCP project (copy example file; never commit terraform.tfvars)
Copy-Item infra/gcp/terraform.tfvars.example infra/gcp/terraform.tfvars
# Edit infra/gcp/terraform.tfvars with your GCP project_id

# 3. Provision ephemeral GKE cluster (--gateway-api=standard) + 2x Spot L4 pool (~$0.85/hr)
terraform -chdir=infra/gcp init
terraform -chdir=infra/gcp plan
terraform -chdir=infra/gcp apply

# 4. Connect kubectl and apply GAIE InferencePool v1 + llm-d EPP manifests
# (Use exact `kubectl_connect_cmd` printed by Terraform outputs)
kubectl apply -f k8s/inferencepool-v1.yaml
kubectl apply -f k8s/llmd-epp-config.yaml
```

## Teardown (Cloud Resources -> `$0.00`)

```powershell
$env:CHECKPOINT_DISABLE = "1"
$env:TF_IN_AUTOMATION = "1"
terraform -chdir=infra/gcp destroy

# Post-destroy zero-orphan FinOps check (must return 0 resources)
gcloud asset search-all-resources --query="labels.article:kubernetes-inferencepool-llmd-vs-round-robin"
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/gcp/main.tf`](./infra/gcp/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$2.20` (hard `--budget-cap-usd 4.50`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug kubernetes-inferencepool-llmd-vs-round-robin
python articles/kubernetes-inferencepool-llmd-vs-round-robin/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article kubernetes-inferencepool-llmd-vs-round-robin -Provider $p -Action up
}
python articles/kubernetes-inferencepool-llmd-vs-round-robin/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 4.50

# 3. Mandatory $0.00 teardown
foreach ($p in @("gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article kubernetes-inferencepool-llmd-vs-round-robin -Provider $p -Action destroy -AutoApprove
}
```
