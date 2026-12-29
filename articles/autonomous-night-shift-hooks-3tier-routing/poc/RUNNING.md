# Running the PoC: Autonomous Night-Shift Coding Loop (Exit-Code-2 Hooks & 3-Tier Routing)

Zero-secret, **`$0.00` local deterministic replay** proving exit-code-`2` Claude Code lifecycle hooks (`PreToolUse`, `PostToolUse`, `Stop`), ANSI-free diagnostic compaction (`<400` tokens), `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP=3`, static-first `HANDOFF.md` prefix hygiene, and 3-tier (`haiku` / `sonnet` / `opus`) prompt-cache shift economics.

## Prerequisites & Compatible Environments
- **Compatible IDEs / Editors**: Any terminal or editor (VS Code, Cursor, PyCharm, Neovim, Windsurf, or Google Colab via `explore.ipynb`)—zero IDE lock-in.
- **Required**: Python `3.12+` and `pytest` (`pip install -r requirements.txt`).
- **Optional**:
  - `ruff` (`pip install ruff`) — used automatically by `app/hooks/post_tool_preflight.py` when present on `PATH`; falls back deterministically to the built-in zero-dependency Python AST/style pre-flight scanner when absent.
  - Claude Code CLI — only needed if you copy `app/.claude/settings.json` and `app/agents/*.md` into your own project for live overnight coding shifts.
- **API Keys / Cloud Accounts Required**: **None (`$0.00`)**.

## Core Libraries & Modules (What Each Piece Does)
| File / Library | Purpose |
| :--- | :--- |
| `app/.claude/settings.json` | Drop-in Claude Code hook wiring (`PreToolUse`, `PostToolUse`, `Stop`), `permissions.deny` `Read(...)` rules closing the `.claudeignore` gap, and `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP=3`. |
| `app/hooks/pre_tool_guard.py` | Exit-code-`2` guard blocking `.env`/`.pem` reads, root scratch/`.diff` writes, destructive git commands, and unpinned `pip install`. |
| `app/hooks/post_tool_preflight.py` | Zero-LLM pre-flight hook (`ruff --color never` or built-in AST fallback + `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`) compacting `stderr` under `400` tokens. |
| `app/hooks/stop_shift_gate.py` | `Stop`-hook circuit breaker enforcing `HANDOFF.md` completion sections and halting cleanly (`exit 0` + `ESCALATED_BLOCKER`) once `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP` is reached. |
| `app/handoff.py` + `app/agents/*.md` | `HANDOFF.md` validator, `Tools -> System -> Messages` prefix-order linter, and least-privilege 3-tier subagent roster (`haiku`, `sonnet`, `opus`). |
| `app/hook_audit.py` | Live subprocess audit harness producing `outputs/hook_audit.json`. |
| `app/shift_simulator.py` | `$0.00` prompt-cache (`5m` `1.25x` vs. `1h` `2.0x` vs. `0.1x` read) and 3-tier shift simulator instrumented with `shared/poc_tools/cost_tracker.py`. |
| `explore.ipynb` | Thin Colab/local replay notebook importing directly from `app/`. |

## Quickstart (`$0.00` Local Replay)

Run from the `poc/` directory:

```bash
# 1. Install minimal test runner (optional if pytest is already installed)
pip install -r requirements.txt

# 2. Execute live subprocess hook audit -> writes outputs/hook_audit.json
python app/hook_audit.py

# 3. Run 30-turn 4-configuration shift & TTL crossover simulator -> writes outputs/*.json
python app/shift_simulator.py

# 4. Run full automated verification suite (Windows/PowerShell: set PYTEST_DISABLE_PLUGIN_AUTOLOAD=1)
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 pytest -v tests/test_hooks_and_simulator.py
```

### Windows PowerShell One-Liner
```powershell
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
python app/hook_audit.py
python app/shift_simulator.py
pytest -v tests/test_hooks_and_simulator.py
```

### Break-It-On-Purpose Quick Check (Exit Code `1` Silent Fail-Open)
```bash
# Demonstrates why returning exit code 1 fails open in Claude Code vs. exit code 2 hard-blocking
python app/hook_audit.py --break-exit1 --no-write
```

### Pipe Real JSON Directly Into a Hook (Matches Live Claude Code `stdin`)
```bash
echo '{"tool_name":"Read","tool_input":{"file_path":".env"}}' | python app/hooks/pre_tool_guard.py
echo "Exit status: $?"   # Expect 2 (hard block + stderr feedback)
```

## What It Costs to Duplicate
- **Local / Colab Replay**: **`$0.00`** (pure Python deterministic subprocess hooks + simulator; zero external API calls).
- **Optional Live Anthropic API Run (If Wiring `.claude/settings.json` to a Real 30-Turn Night Shift)**:
  - **Prefix-Safe 3-Tier (`1h` TTL on Tier 2)**: `~$0.94` per 30-turn shift (`$93.95` / 100 shifts/mo).
  - **Prefix-Safe 3-Tier (`5m` TTL, 4 pauses `>300s`)**: `~$1.23` per 30-turn shift (`$123.33` / 100 shifts/mo).
  - **Unoptimized Dynamic-Prefix + Mid-Run Switch**: `~$9.02` per shift (`9.61x` cold-cache penalty).
  - **All-Opus Uncapped Loop (+12 runaway retries)**: `~$16.38` per shift (`17.44x` spend cliff).

## Teardown (`$0.00` Cloud Hygiene)
- Zero cloud resources or Terraform states are provisioned by this PoC.
- All temporary files created by `hook_audit.py` and `pytest` live inside auto-cleaned `tempfile.TemporaryDirectory` / `tmp_path` directories.

---

## Optional Cloud Benchmarking & FinOps Testing (Terraform)

- **Detailed Step-by-Step Cloud Walkthrough**: [self-study/poc_walkthrough_cloud_iac.md](../self-study/poc_walkthrough_cloud_iac.md)
- **Terraform Stacks**: [`infra/aws/main.tf`](./infra/aws/main.tf)
- **Cloud Performance & FinOps Runner**: [`app/cloud_benchmark_runner.py`](./app/cloud_benchmark_runner.py)
- **Estimated Live Smoke Spend / Cap**: `~$0.20` (hard `--budget-cap-usd 0.75`; `$0.00` offline dry-run & teardown)

```powershell
# 1. Validate Terraform stacks & run $0.00 dry-run (zero cloud credentials needed)
python shared/infra_templates/validate_all_infra.py --slug autonomous-night-shift-hooks-3tier-routing
python articles/autonomous-night-shift-hooks-3tier-routing/poc/app/cloud_benchmark_runner.py --mode dry-run

# 2. Optional live cloud run (requires provider login + explicit approval; destroy right after)
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article autonomous-night-shift-hooks-3tier-routing -Provider $p -Action up
}
python articles/autonomous-night-shift-hooks-3tier-routing/poc/app/cloud_benchmark_runner.py --mode live --budget-cap-usd 0.75

# 3. Mandatory $0.00 teardown
foreach ($p in @("aws")) {
    .\shared\infra_templates\poc-infra.ps1 -Article autonomous-night-shift-hooks-3tier-routing -Provider $p -Action destroy -AutoApprove
}
```
