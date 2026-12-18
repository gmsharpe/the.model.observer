# Why Per-Stream Memory Caps Still OOM Async Sidecars (47 Crashes vs. 0)

> Companion Proof-of-Concept for **[The Model Observer](https://medium.com/the-model-observer)**.

- **Setup, Replay & `$0` Teardown Runbook**: [`poc/RUNNING.md`](./poc/RUNNING.md)
- **Interactive Replay Notebook**: [`poc/explore.ipynb`](./poc/explore.ipynb) · [![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/gmsharpe/the.model.observer/blob/main/articles/async-sidecar-byte-budget-vs-per-stream-oom-lab/poc/explore.ipynb)
- **Interactive Study Deck**: [Live Hosted Lab](https://gmsharpe.github.io/the.model.observer/async-sidecar-byte-budget-vs-per-stream-oom-lab/) (or open [`docs/async-sidecar-byte-budget-vs-per-stream-oom-lab/index.html`](../../docs/async-sidecar-byte-budget-vs-per-stream-oom-lab/index.html) locally)
- **PoC Source & Terraform**: [`./poc/`](./poc/)

## Quick Start (From Repository Root)

See [`poc/RUNNING.md`](./poc/RUNNING.md) for full `$0.00` local replay, unit test, and optional ephemeral cloud teardown commands.

## License

This repository uses a split license so code is frictionless to reuse while written guides and visuals retain attribution:

- **Code, scripts, benchmarks, and Terraform** (all source files, benchmarks, scripts, and Terraform outside `docs/` and `assets/`): licensed under the [MIT License](../../LICENSE).
- **Documentation, interactive study decks, and original diagrams/charts** (`docs/`, `assets/`, and `*.md` guides): licensed under [Creative Commons Attribution 4.0 International (CC BY 4.0)](../../LICENSE-DOCS). Attribution should credit the author and link to [The Model Observer](https://medium.com/the-model-observer).
- **Full Medium articles** are published separately on [The Model Observer](https://medium.com/the-model-observer) and are **All Rights Reserved** (not covered by this repository's open licenses).
