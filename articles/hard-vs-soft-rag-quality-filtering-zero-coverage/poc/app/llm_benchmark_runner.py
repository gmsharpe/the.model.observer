#!/usr/bin/env python3
"""Optional Multi-Provider Cloud LLM Benchmark Runner for:
How to Fix Zero-Coverage Niche Queries in Enterprise RAG With Soft Quality Fusion (`hard-vs-soft-rag-quality-filtering-zero-coverage`).

Defaults to `$0.00` `--mode dry-run` (zero API keys). Pass `--mode live` after adding
desired provider keys to `~/.tmo-cloud-admin/admin.env` to benchmark
real latency, prompt-caching hit rates, and unit economics under `BudgetGuard`
(`70%` close / `90%` even closer / `100%` hard-stop).
"""

from __future__ import annotations

from pathlib import Path
import sys

POC_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = POC_DIR.parents[2]
sys.path.insert(0, str(REPO_ROOT / "shared" / "poc_tools"))

from llm_provider_matrix import main as llm_matrix_main  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    """Delegate to shared multi-provider LLM benchmark matrix with article defaults."""
    extra = list(argv) if argv is not None else sys.argv[1:]
    base = ["--article", 'hard-vs-soft-rag-quality-filtering-zero-coverage']
    if "--providers" not in extra:
        base.extend(["--providers", 'openai,gemini,mistral,anthropic'])
    return llm_matrix_main(base + extra)


if __name__ == "__main__":
    raise SystemExit(main())
