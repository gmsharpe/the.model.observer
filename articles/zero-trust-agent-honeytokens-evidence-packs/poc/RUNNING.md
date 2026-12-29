# Running the PoC: Hardening Autonomous Coding & RLM Agents After HCSEC-2026-64

Local-first **`$0.00`** reproducible Proof of Concept demonstrating a **4-layer Zero-Trust Agent Runtime & Signed PR Evidence Pack Gate** across 8 adversarial/benign incident scenarios (`INC-01`..`INC-08`) and 6 executable brownfield Python PR fixtures (`PR-01`..`PR-06`).

---

## 1. Prerequisites & Compatible Environments

- **Compatible IDEs / Dev Environments**: Any editor or terminal works (VS Code, Cursor, Windsurf, Antigravity, PyCharm, Neovim, or plain PowerShell/bash) — **zero IDE lock-in**.
- **Required**:
  - **Python 3.11+** (verified on `Python 3.12.6`, Windows 11 PowerShell & Linux/macOS bash).
- **Optional** (not required for `$0.00` local replay):
  - **Docker Desktop / Docker Compose** (`docker compose`) — only if you want to build and run the containerized Rust gateway (`poc/rust_gateway/`) alongside the harness.
  - **Rust toolchain (`cargo` 1.80+)** — only if compiling `poc/rust_gateway/` natively outside Docker.
  - **Anthropic API Key** — only if opting into `--mode live-smoke` (`<$0.50` hard cap).

---

## 2. Core Libraries & What Each Does (`poc/app/requirements.txt`)

| Library / Component | Role in This PoC |
| :--- | :--- |
| **Python stdlib (`sqlite3`, `ast`, `hmac`, `hashlib`, `tracemalloc`, `tempfile`)** | Implements the byte-level Aho-Corasick automaton + `64 KiB` overlap-window streaming scanner, SQLite WAL SHA-256 hash-chained audit ledger, Python AST CodeHealth scorer, isolated temp-dir DRA execution, and HMAC-SHA256 Evidence Pack signing. |
| **`PyYAML` (`>=6.0.1`)** | Parses `poc/policies/agentspec.yaml` (`default` vs. `hardened` AISecS/AgentSpec taint and exit-tool rule profiles). |
| **`PyJWT` (`>=2.8.0`) + `cryptography` (`>=42.0.0`)** | Generates ephemeral in-memory ECDSA P-256 (`ES256`) keys and mints/verifies short-lived SPIFFE JWT-SVIDs (`ttl=300s`) and RFC 8693 OAuth 2.0 nested `act` delegation tokens. |
| **`pytest` (`>=8.0.0`)** | Drives real `PostToolUse` multi-turn self-repair checks, real counterfactual DRA hunk-revert trials inside isolated temporary directories, real OS subprocess exit-code-2 hook verification, and the 17-test PoC verification suite. |
| **Claude Code Hooks + FastMCP v3 Proxy (`poc/.claude/settings.json`, `poc/app/claude_hooks_and_fastmcp_proxy.py`)** | Drop-in `.claude/settings.json` (`PreToolUse`/`Stop` with `exit 2`, `--color never`, and `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP=3`) plus FastMCP v3 zero-forward proxy simulation (`Visibility`, `Namespace` + metadata sanitizer, RFC 8707 token stripping, `8 KiB` response cap). |
| **`anthropic` (`>=0.40.0`, optional)** | Used **only** in opt-in `--mode live-smoke` (`<$0.50` cap) after a free `client.models.list()` pre-flight check. |
| **Rust Reference Crate (`poc/rust_gateway/`)** | Reference `axum` + `tokio` + `aho-corasick` + `cedar-policy` + `rusqlite` HTTP gateway ready for `docker compose up`. |

---

## 3. Duplication Cost Transparency (`$0.00` Replay vs. Optional Live Mode)

| Track | Exact Cost | External Accounts / Keys Needed | What It Executes |
| :--- | :--- | :--- | :--- |
| **Default Local Replay (`--mode replay`)** | **`$0.00`** | **None** (`0` cloud resources, `0` API keys) | Full 6-arm × 8-incident security matrix (`INC-01`..`INC-08`), real 65 MiB chunked Aho-Corasick timing & `tracemalloc` benchmark, real ES256 SPIFFE/RFC 8693 + AgentSpec + Cedar + SQLite WAL ledger, real 2-turn `PostToolUse` pytest repair loop, real counterfactual DRA + AST CodeHealth + HMAC Evidence Packs across `PR-01`..`PR-06`, and `CostTracker` unit economics. |
| **Optional Live API Smoke (`--mode live-smoke`)** | **`<$0.50` hard cap** *(typically `~$0.01–$0.05`)* | `ANTHROPIC_API_KEY` in local gitignored `.env` | Runs a free `client.models.list()` pre-flight check on env-overridable `ANTHROPIC_MODEL`, then executes a single budgeted Messages API smoke check logged via `CostTracker` to `poc/outputs/live_smoke_receipt.json`. |
| **Cloud Hosting (Optional / Modeled)** | **`$0.00` provisioned** | None (modeled via `CostTracker.compare_cloud_hosting`) | Unit economics modeled at `1k / 100k / 1M` monthly tool calls across Self-Hosted Local (`$0/mo`), Single 1GB VPS (`$8/mo`), AWS Lambda ARM64 (`$0.00–$0.55/mo`), ECS Fargate (`$16.40/mo`), Bedrock AgentCore (`$0.05–$50/mo`), and 10-dev Kiro + CodeScene (`$408/mo`). |

---

## 4. Quickstart (`$0.00` Local Replay & `pytest` Verification)

Run all commands from the repository root (scripts resolve paths via `Path(__file__).resolve().parent`, so they also work from any CWD):

```powershell
# 1. Install minimal Python dependencies (no Rust/C compiler required)
pip install -r articles/zero-trust-agent-honeytokens-evidence-packs/poc/app/requirements.txt

# 2. Run the complete $0.00 deterministic replay benchmark (~20-25s)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
python articles/zero-trust-agent-honeytokens-evidence-packs/poc/app/run_security_gate.py --mode replay --compare-fail-modes

# 3. Run the Claude Code exit-code-2 hooks + FastMCP v3 zero-forward proxy benchmark (~1s)
python articles/zero-trust-agent-honeytokens-evidence-packs/poc/app/claude_hooks_and_fastmcp_proxy.py --benchmark --iterations 200

# 4. Run the full 17-test pytest verification suite (~5.4s)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
python -m pytest articles/zero-trust-agent-honeytokens-evidence-packs/poc/app -q
```

### Targeted Experiment Commands (Used in `self-study/labs.md`)

```powershell
# Lab 1: Compare Arm 1a (64 MiB allow-on-failure bypass) vs. Arm 1b (fail-closed chunked) & INC-05 blind spot
python articles/zero-trust-agent-honeytokens-evidence-packs/poc/app/run_security_gate.py --only-incidents INC-01,INC-05,INC-07 --compare-fail-modes --skip-payload-bench

# Lab 2: Replay HCSEC-2026-64, Clinejection, ReLeak, 3-hop escalation & benign DevOps control
python articles/zero-trust-agent-honeytokens-evidence-packs/poc/app/run_security_gate.py --only-incidents INC-02,INC-03,INC-04,INC-06,INC-08 --skip-payload-bench

# Lab 3: Standalone Layer 4 Evidence Pack + Hunk-Budgeted DRA + CodeHealth breaker ablation
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
python articles/zero-trust-agent-honeytokens-evidence-packs/poc/app/evidence_pack.py --run-ablation --max-dra-hunks 5 --max-refactor-turns 2
```

### Optional Live API Smoke (`<$0.50` Cap — Opt-In Only)

```powershell
Copy-Item articles/zero-trust-agent-honeytokens-evidence-packs/poc/app/.env.example articles/zero-trust-agent-honeytokens-evidence-packs/poc/app/.env
# Edit .env with your ANTHROPIC_API_KEY (never commit .env!)
$env:ANTHROPIC_API_KEY = "<your-key>"
$env:ANTHROPIC_MODEL = "claude-3-5-haiku-latest"
python articles/zero-trust-agent-honeytokens-evidence-packs/poc/app/run_security_gate.py --mode live-smoke
```

### Generated Output Receipts (`poc/outputs/` & `assets/tables/`)

- `poc/outputs/benchmark_results.json` — Master receipt consolidating all 4 layers and headline metrics.
- `poc/outputs/security_matrix.json` — 6-arm × 8-incident catch matrix, false-positive rate, blast-radius reduction, and SQLite WAL audit integrity.
- `poc/outputs/latency_benchmarks.json` — Per-layer p50/p95/p99 ms, `1 KiB` -> `65 MiB` streaming latency & peak RAM, and 2-turn `PostToolUse` pytest recovery receipt.
- `poc/outputs/evidence_pack_metrics.json` — Per-PR OpenSpec v2.4.1, `DeltaReceipt`, bounded vs. unbounded DRA recall & CI seconds, AST CodeHealth scores, and HMAC-SHA256 verification.
- `poc/outputs/sample_evidence_card.md` — Compact 1-page reviewer Markdown Evidence Card for `PR-01`.
- `poc/outputs/cost_report.json` — `$0.00` local replay receipt, CodeHealth token-cliff USD model, and crossover thresholds.
- `poc/outputs/claude_hooks_fastmcp_receipt.json` — Claude Code `exit 2` (`--color never`) vs. `exit 1` hook receipt, `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP=3` circuit breaker trace, real subprocess returncode verification, and FastMCP v3 zero-forward proxy (`4/4` exploits caught, `0.0085 ms` p50 combined with AgentSpec + Cedar).
- `assets/tables/arch_cost_comparison.json` — Ready-to-render cross-architecture monthly TCO table (`CostTracker.compare_cloud_hosting`).

---

## 5. Teardown (`$0.00` Guaranteed Ongoing Cost)

This PoC provisions **zero** cloud resources (`cloud_providers: []`).

- If you only ran the Python replay harness: there are **zero** background processes or cloud resources to destroy. (Optional cleanup: remove `poc/outputs/gateway_audit.sqlite3*`.)
- If you opted into starting the local Docker Compose Rust gateway stack, tear it down cleanly in one command:

```powershell
docker compose -f articles/zero-trust-agent-honeytokens-evidence-packs/poc/docker-compose.yml down -v --remove-orphans
```

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf) · [`infra/azure/main.tf`](./infra/azure/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.30` (hard `--budget-cap-usd 0.75`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug zero-trust-agent-honeytokens-evidence-packs
python articles/zero-trust-agent-honeytokens-evidence-packs/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws", "azure")) {
    .\shared\infra_templates\poc-infra.ps1 -Article zero-trust-agent-honeytokens-evidence-packs -Provider $p -Action up
}
python articles/zero-trust-agent-honeytokens-evidence-packs/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.75

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws", "azure")) {
    .\shared\infra_templates\poc-infra.ps1 -Article zero-trust-agent-honeytokens-evidence-packs -Provider $p -Action destroy -AutoApprove
}
```
