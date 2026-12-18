# Running the PoC: 3-Tier $1 Full-Stack PR Quality Gate

> Companion Proof-of-Concept for **[The Model Observer](https://medium.com/the-model-observer)** — *Build a $1 Full-Stack PR Quality Gate: Zero-LLM Anti-Slop Checks Plus Framing-Hardened Batched Playwright MCP QA Agents*.

## 1. Prerequisites & Compatible Environments

- **Compatible IDEs / Dev Environments**: Works identically in **VS Code**, **Cursor**, **Antigravity**, **JetBrains PyCharm/WebStorm**, **Neovim**, or a plain terminal (zero IDE lock-in).
- **Required Runtime (for `$0.00` Local Execution & Replay)**:
  - **Python 3.10+** (verified on Python `3.12.6` on Windows & Linux).
  - **Zero third-party packages** required to run the core Tier-1 anti-slop engine or `--mode replay` (100% Python standard library).
- **Optional CLIs / Packages**:
  - `pytest>=8.0.0` — to run the 10-test verification suite (`poc/app/tests/test_poc.py`).
  - `httpx>=0.27.0` — only needed if running the optional budgeted live API smoke mode (`--mode live --smoke`).
  - **Node.js 22+** & **GitHub Actions** — only needed if deploying the included CI workflow template (`poc/app/.github/workflows/pr-quality-gate.yml`) with live `@playwright/mcp` and `anthropics/claude-code-action@v1`.

## 2. Core Modules & What Each Component Does

| File | Role in the 3-Tier PR Quality Gate |
| :--- | :--- |
| `poc/app/tokens/design-tokens.json` | Canonical **W3C DTCG `2025.10`** design token contract (OKLCH/sRGB slate + teal + amber palette; deliberately bans purple aurora hexes). |
| `poc/app/tokens/style_dictionary_compiler.py` | Strict direct-`$value` alias compiler (Style Dictionary v5 semantics) generating **Tailwind CSS v4 `@theme`** variables (`tokens/generated_theme.css`). |
| `poc/app/tier1_anti_slop.py` | **Tier 1 (`$0.00`, `<200 ms`)**: Deterministic zero-LLM gate checking DTCG raw-hex leaks, purple aurora monoculture, monospace eyebrows, fake pulsing telemetry dots, card nesting `> 2`, slop/context-leak copy, ARIA accessible names, WCAG 2.1 AA contrast math, RTL physical properties, and 200%-zoom fixed-height clipping across all 12 corpus fixtures. |
| `poc/app/tier2_qa_committee.py` | **Tier 2**: Analyzes Aria Snapshot YAML payloads vs. `computer_toolset_20260801` pixel loops (`420.1` vs. `6,320.0` tok/turn, `-93.35%`), runs 5-persona committee deduplication + deterministic evidence gating (`0.7857 -> 0.9655` F1), and models GitHub Actions Linux (`$0.006/min`) vs. macOS (`$0.062/min`) whole-minute billing. |
| `poc/app/tier3_turn_guardrails.py` | **Tier 3**: Two-pass neutral prompt sanitizer (stripping Xinya Du `+62%` framing-drift triggers) + progress-aware `TerminationLagCircuitBreaker` (`24 -> 9` turns, `-62.5%` lag). |
| `poc/app/run_benchmark.py` | Orchestrates `--mode replay` (`$0.00`) and optional `--mode live --smoke` (with free `GET /v1/models` pre-flight), emitting `CostTracker` JSON receipts. |
| `poc/app/.github/workflows/pr-quality-gate.yml` | Runnable GitHub Actions workflow using `anthropics/claude-code-action@v1` (`prompt` + `claude_args`) on `ubuntu-latest`. |

## 3. Setup & Duplication Cost Breakdown

| Track | Exact Cost to Duplicate | Why |
| :--- | :--- | :--- |
| **Local Tier-1 Live Audit + Full Benchmark Replay (`--mode replay`)** | **`$0.00`** | Compiles real W3C DTCG tokens, lints all 12 real JSX/HTML/CSS fixtures live, analyzes all 15 Aria Snapshots, and runs all 10 `pytest` tests 100% locally with zero API keys or cloud accounts. |
| **Optional Live API Smoke (`--mode live --smoke`)** | **`<$0.02`** *(hard-capped at `$0.50`)* | Runs a free `GET /v1/models` pre-flight + 1 single-shot `claude-haiku-4-5-20251001` Aria Snapshot triage call (`poc/outputs/live_smoke_receipt.json`). |
| **Optional Production GitHub Actions PR Gate (Private Repo)** | **`~$0.26 / PR`** *(or `~$0.13 / PR` on Claude 5.5 tier)* | `17` whole-minute billed Ubuntu Linux runner minutes (`$0.102`) + 5 Haiku Aria Snapshot shards (`$0.127`) + 1 Sonnet committee dedup pass (`$0.028`). |

## 4. Quickstart (`$0.00` Local Execution — From Workspace Root)

```powershell
# 1. Install optional test runner (skip if pytest is already installed)
pip install -r articles/one-dollar-fullstack-pr-quality-gate/poc/requirements.txt

# 2. Run the full $0.00 Tier-1 live audit + 4-architecture replay benchmark
python articles/one-dollar-fullstack-pr-quality-gate/poc/app/run_benchmark.py --mode replay

# 3. Run the 10-test unit & integration suite (Windows plugin-autoload guard included)
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"
python -m pytest articles/one-dollar-fullstack-pr-quality-gate/poc/app/tests/test_poc.py -v
```

### Expected Output Artifacts
- `poc/outputs/tier1_audit.json` — Live Tier-1 precision/recall/F1 (`1.000`), latency (`~163 ms`), and all 37 detected violations across 12 components (`4/4` clean components passed).
- `poc/outputs/benchmark_results.json` — Head-to-head comparison of all 4 PR quality-gate architectures (`$0.26/PR` vs. `$1.46/PR` vs. `$0.81/PR` vs. `$8.25/PR`) plus Claude 5.5 pricing sensitivity.
- `poc/outputs/cost_report.json` — Line-by-line `CostTracker` token, cache-read, and CI-runner billing ledger extrapolated to `1k / 100k / 1M` PRs.
- `assets/tables/arch_cost_comparison.json` — Render-ready monthly table spec (`100 / 1,000 / 10,000 PRs/mo`).

### Optional Live API Smoke Test (`<$0.50` Cap)
```powershell
Copy-Item articles/one-dollar-fullstack-pr-quality-gate/poc/.env.example articles/one-dollar-fullstack-pr-quality-gate/poc/.env
# Set ANTHROPIC_API_KEY in your shell (never commit .env)
$env:ANTHROPIC_API_KEY="sk-ant-..."
python articles/one-dollar-fullstack-pr-quality-gate/poc/app/run_benchmark.py --mode live --smoke
```

## 5. Teardown (Cloud Resources -> `$0.00`)

- **Local Execution**: Zero persistent cloud resources, containers, or background daemons are provisioned. Nothing to tear down (`$0.00` idle cost).
- **Optional GitHub Actions CI Workflow**: If you enable `.github/workflows/pr-quality-gate.yml` in a private repository, disable or remove the workflow file (and unset the `ANTHROPIC_API_KEY` repository secret) to guarantee `$0.00` ongoing runner and API spend.
