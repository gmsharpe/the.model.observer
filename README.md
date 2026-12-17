# The Model Observer — Companion PoCs

> Reproducible Proof-of-Concept code, benchmarks, `$0`-teardown Terraform, and interactive study labs for **[The Model Observer](https://medium.com/the-model-observer)**.

> **Interactive Study Decks**: Browse all interactive calculators, architecture walkthroughs, and break-and-fix labs at **https://gmsharpe.github.io/the.model.observer/** (or open [`docs/index.html`](./docs/index.html) locally).

## Published Companion PoCs

| Published Article | Slug | Runbook | Interactive Study Deck |
| :--- | :--- | :--- | :--- |
| [Do AGENTS.md, SKILL.md, and Deterministic Hooks Actually Beat Vibe Coding? A Cost and Accuracy Benchmark](./articles/agents-md-skills-hooks-benchmark/) | `agents-md-skills-hooks-benchmark` | [RUNNING.md](./articles/agents-md-skills-hooks-benchmark/poc/RUNNING.md) | [Live Lab](https://gmsharpe.github.io/the.model.observer/agents-md-skills-hooks-benchmark/) · [Local](./docs/agents-md-skills-hooks-benchmark/index.html) |
| [The 75% LLM Idle-Wait Cost Cliff: Building and Benchmarking a Privilege-Separated Coding Agent Sandbox](./articles/coding-agent-sandbox-cost-cliff/) | `coding-agent-sandbox-cost-cliff` | [RUNNING.md](./articles/coding-agent-sandbox-cost-cliff/poc/RUNNING.md) | [Live Lab](https://gmsharpe.github.io/the.model.observer/coding-agent-sandbox-cost-cliff/) · [Local](./docs/coding-agent-sandbox-cost-cliff/index.html) |
| [The MCP Token Cliff: Does FastMCP Code Mode Still Beat Tool Calling After Prompt Caching and Retry Loops?](./articles/fastmcp-code-mode-token-cliff/) | `fastmcp-code-mode-token-cliff` | [RUNNING.md](./articles/fastmcp-code-mode-token-cliff/poc/RUNNING.md) | [Live Lab](https://gmsharpe.github.io/the.model.observer/fastmcp-code-mode-token-cliff/) · [Local](./docs/fastmcp-code-mode-token-cliff/index.html) |
| [Mounting MCP as Bash Cuts LLM Costs 92.9%—But Read-Only FUSE Isn’t Enough](./articles/freehand-mcpfs-vs-batched-mcp/) | `freehand-mcpfs-vs-batched-mcp` | [RUNNING.md](./articles/freehand-mcpfs-vs-batched-mcp/poc/RUNNING.md) | [Live Lab](https://gmsharpe.github.io/the.model.observer/freehand-mcpfs-vs-batched-mcp/) · [Local](./docs/freehand-mcpfs-vs-batched-mcp/index.html) |

## Repository Layout

- `articles/<slug>/poc/` — Self-contained benchmark harness, unit tests, and ephemeral `$0`-teardown Terraform for each published story.
- `shared/` — Minimal shared runtime helpers (`shared/poc_tools/cost_tracker.py` and `shared/infra_templates/poc-infra.ps1`) so every `RUNNING.md` command runs verbatim from the repository root.
- `docs/` — Compiled static interactive study decks for GitHub Pages (`main` / `/docs`).

## Quick Start

1. Clone this repository and open any published article's `articles/<slug>/poc/RUNNING.md`.
2. Run `$0.00` local replay and `pytest` commands directly from the repository root (zero API keys or cloud credentials required).
3. Open `docs/<slug>/index.html` in any browser (or visit the live GitHub Pages link above) for the companion interactive lab.

## License

This repository uses a split license so code is frictionless to reuse while written guides and visuals retain attribution:

- **Code, scripts, benchmarks, and Terraform** (`articles/*/poc/`, `shared/`, and all source files, benchmarks, scripts, and Terraform): licensed under the [MIT License](./LICENSE).
- **Documentation, interactive study decks, and original diagrams/charts** (`docs/` interactive study decks, original diagrams/charts, and `*.md` guides): licensed under [Creative Commons Attribution 4.0 International (CC BY 4.0)](./LICENSE-DOCS). Attribution should credit the author and link to [The Model Observer](https://medium.com/the-model-observer).
- **Full Medium articles** are published separately on [The Model Observer](https://medium.com/the-model-observer) and are **All Rights Reserved** (not covered by this repository's open licenses).
