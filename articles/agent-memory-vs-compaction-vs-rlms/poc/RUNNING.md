# Running the PoC: Full Context vs. Prompt-Cache-Safe Compaction vs. Recursive Language Models (RLMs)

This companion PoC benchmarks **5 long-horizon agent memory architectures** (plus cache-busting, compaction-threshold, RLM runtime, and 32K–512K horizon ablations) on a deterministic 60-turn coding & SRE incident-triage corpus.

---

## 1. Prerequisites & Compatible Environments

- **IDEs / Dev Environments**: Works identically in any terminal or IDE (VS Code, Cursor, PyCharm, Windsurf, Antigravity IDE, Windows PowerShell, macOS/Linux bash/zsh)—zero IDE lock-in.
- **Required for Default `$0.00` Local Replay**:
  - **Python `3.12+`** (required by `alexzhang13/rlm==0.1.4` `experimental_spec_ptc=True` and `graphiti-core` `>=3.11`; SQLite FTS5 ships in stdlib `sqlite3`).
  - Core Python packages (`poc/app/requirements.txt`):
    - `tiktoken` — Exact BPE token counting (`cl100k_base`) across all 60 turns and 32K–512K horizons.
    - `sqlite3` (Python stdlib) — Real WAL + FTS5 (`unicode61 tokenchars '-_./:'`) lexical ledger (`Arm 2a/2b`) and bi-temporal knowledge graph (`Arm 4b`).
    - `numpy` — Cosine vector similarity in local Mem0 store (`Arm 4a`) and P50/P75/P95 latency percentiles.
    - `pydantic` — Structured configuration and telemetry validation.
    - `pytest` — Offline invariant & failure-cliff test suite.
- **Optional (Only for Live API Smoke or Ephemeral Cloud GPU Track)**:
  - `anthropic` / `openai` Python SDKs + API key in `.env` (copied from `poc/app/.env.example`) for `--mode live-smoke` (`<$0.50` cap).
  - **Terraform `>= 1.6`** + AWS CLI / Google Cloud SDK (`gcloud`) if deploying optional ephemeral `poc/infra/aws/` or `poc/infra/gcp/` stacks.
  - **Docker Desktop / Engine** if running live `DockerREPL` containers or FalkorDB/Neo4j.

---

## 2. What It Costs to Duplicate

| Track | Exact Cost | What Runs | API Keys / Cloud Required? |
| :--- | :--- | :--- | :--- |
| **Default Local Replay (`--mode replay`)** | **`$0.00`** | Full 60-turn corpus generator, real SQLite WAL + FTS5 BM25 queries, real SHA-256 byte-diff prefix auditing, real `tool_use`/`tool_result` pair linting, real SQLite bi-temporal edge invalidation, real AST-checked Python REPL `exec()`, and `CostTracker` unit economics. | **None** (100% offline). |
| **Optional Live API Smoke (`--mode live-smoke`)** | **`~$0.05–$0.15`** *(hard-capped `<= $0.50`)* | Runs a free `models.list()` pre-flight check followed by 3 live Anthropic calls verifying cold write (`1.25x`), static-prefix hit (`0.10x`), and byte-0 mutation miss (`1.25x`). | `ANTHROPIC_API_KEY` |
| **Optional Ephemeral Cloud GPU Track (`poc/infra/gcp/` or `poc/infra/aws/`)** | **`~$0.28–$1.01/hr`** *(destroyed immediately -> `$0.00` idle)* | Scale-to-zero Cloud Run runner (`$0` idle) + optional gated timed `g2-standard-4` L4 (`$0.28/hr` Spot / `$0.708/hr` on-demand) or `g5.xlarge` A10G (`$1.006/hr`) serving `mit-oasys/rlm-qwen3-8b-v0.1` via vLLM. | AWS or GCP account (defaults `enable_gpu_vllm = false`). |

---

## 3. Quickstart (`$0.00` Local Replay & Pytest)

Run from the repository root (or from any working directory—all paths resolve via `Path(__file__).resolve().parent`):

```powershell
# 1. Install core dependencies (recommend inside a Python 3.12 venv)
pip install -r articles/agent-memory-vs-compaction-vs-rlms/poc/app/requirements.txt

# 2. Run the full $0.00 deterministic 60-turn benchmark (all 5 arms + 32K..512K sweep)
python articles/agent-memory-vs-compaction-vs-rlms/poc/app/run_benchmark.py --mode replay

# 3. Run the $0.00 ZDR (`store: false`) continuation slots & cross-provider CI prefix-hash check
python articles/agent-memory-vs-compaction-vs-rlms/poc/app/zdr_continuation_and_prefix_check.py

# 4. Run targeted arm subsets (e.g., Lab 1 cache-busting cliff)
python articles/agent-memory-vs-compaction-vs-rlms/poc/app/run_benchmark.py --mode replay --arms arm2a,arm2b

# 5. Run the complete 21-test offline pytest suite (disable global pytest11 autoload for fast Windows runs)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
python -m pytest articles/agent-memory-vs-compaction-vs-rlms/poc/app -q
```

### Emitted Output Receipts (`poc/outputs/` & `assets/tables/`)
- `poc/outputs/benchmark_results.json` — Per-arm accuracy (`exact_id_recall_pct`, `temporal_update_accuracy_pct`, `multihop_f1_pct`), cache telemetry, P50/P75/P95 latency, compaction threshold sweep (`40K/80K/120K`), RLM ablations (`LocalREPL`, `DockerREPL`, `Parallel`, `SpecPTC`, `max_budget` overshoot), and `32K->512K` horizon crossover.
- `poc/outputs/cost_report.json` — Studio `CostTracker` receipt + per-arm `1k / 100k / 1M` unit economics + AWS/GCP vLLM GPU break-even math.
- `poc/outputs/prefix_cache_audit.json` — Per-turn SHA-256 byte-diff prefix stability proofs (Arm 1, Arm 2a, Arm 2b, Arm 3 `40K/80K/120K`).
- `poc/outputs/zdr_and_prefix_check.json` — Zero-Transcript ZDR (`store: false`, 15-min TTL) continuation-slot receipts (anaphora recall, 0-leak audit, 4-store monthly FinOps) and cross-provider OpenAI/Anthropic/Gemini CI prefix-hash inflation matrix.
- `assets/tables/arch_cost_comparison.json` — Cross-architecture & cross-cloud monthly cost table ready for `render_table.py`.

---

## 4. Optional Live API Smoke Run (`<$0.50` Cap)

```powershell
# Copy .env.example -> .env and supply ANTHROPIC_API_KEY (never commit .env!)
Copy-Item articles/agent-memory-vs-compaction-vs-rlms/poc/app/.env.example articles/agent-memory-vs-compaction-vs-rlms/poc/app/.env

# Override model via env if desired (free models.list() pre-flight runs automatically)
$env:ANTHROPIC_MODEL = "claude-sonnet-4-20250514"
python articles/agent-memory-vs-compaction-vs-rlms/poc/app/run_benchmark.py --mode live-smoke --max-usd 0.50
```

---

## 5. Ephemeral Cloud Terraform Validation & `$0.00` Teardown

Both `poc/infra/aws/` and `poc/infra/gcp/` use local gitignored `.tfstate`, mandatory ephemeral tags/labels (`project = "medium-poc"`, `article = "agent-memory-vs-compaction-vs-rlms"`, `ephemeral = "true"`), zero NAT Gateways, and `enable_gpu_vllm = false` by default.

### Offline Validation (`$0.00`, Zero Cloud Credentials)
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File shared/infra_templates/poc-infra.ps1 `
  -Article agent-memory-vs-compaction-vs-rlms -Provider aws -Action validate-offline

powershell -NoProfile -ExecutionPolicy Bypass -File shared/infra_templates/poc-infra.ps1 `
  -Article agent-memory-vs-compaction-vs-rlms -Provider gcp -Action validate-offline
```

### Verified Teardown Back to `$0.00` (After Any Optional Live Cloud Apply)
```powershell
# Destroy AWS ephemeral stack
powershell -NoProfile -ExecutionPolicy Bypass -File shared/infra_templates/poc-infra.ps1 `
  -Article agent-memory-vs-compaction-vs-rlms -Provider aws -Action destroy

# Destroy GCP ephemeral stack
powershell -NoProfile -ExecutionPolicy Bypass -File shared/infra_templates/poc-infra.ps1 `
  -Article agent-memory-vs-compaction-vs-rlms -Provider gcp -Action destroy

# Zero-orphan verification checks
aws resourcegroupstaggingapi get-resources --tag-filters Key=article,Values=agent-memory-vs-compaction-vs-rlms
gcloud asset search-all-resources --query="labels.article:agent-memory-vs-compaction-vs-rlms"
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/gcp/main.tf`](./infra/gcp/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$1.20` (hard `--budget-cap-usd 3.00`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug agent-memory-vs-compaction-vs-rlms
python articles/agent-memory-vs-compaction-vs-rlms/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article agent-memory-vs-compaction-vs-rlms -Provider $p -Action up
}
python articles/agent-memory-vs-compaction-vs-rlms/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 3.00

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "gcp")) {
    .\shared\infra_templates\poc-infra.ps1 -Article agent-memory-vs-compaction-vs-rlms -Provider $p -Action destroy -AutoApprove
}
```
