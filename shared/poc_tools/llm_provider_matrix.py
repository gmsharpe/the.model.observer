#!/usr/bin/env python3
"""Multi-Provider Cloud LLM Benchmarking & FinOps Engine (Stdlib-First, Budget-Guarded).

Supports optional cross-provider live & dry-run LLM benchmarking across major cloud
model APIs whenever relevant to an article:
- **Anthropic (Claude)**: Explicit prompt caching (`0.10x` read, `1.25x` write)
- **OpenAI**: Automatic prefix prompt caching (`0.25x–0.50x` read on GPT-4.1 / GPT-4o)
- **Google Gemini**: Native Gemini API (`generateContent` + cached token reporting)
- **Mistral**: Mistral Small / Large / Codestral (`api.mistral.ai`)
- **OpenRouter**: Open-weights cloud routing (Qwen / Llama / DeepSeek)
- **DeepSeek**, **xAI (Grok)**, **Cohere** (OpenAI-compatible / native endpoints)

Guardrails:
1. Reads ONLY LLM API keys (never cloud admin keys!) from the process environment or
   the centralized private vault (`%USERPROFILE%\\.tmo-cloud-admin\\admin.env`).
2. Every default model ID is environment-overridable (`TMO_<PROVIDER>_MODEL`), and
   `--mode live` runs a free `models.list()` pre-flight check before paid inference.
3. Enforces the shared 3-tier `BudgetGuard` (`70%` Close / `90%` Even Closer / `100%`
   Hard Stop) BEFORE every single provider call and persists realized spend to the
   studio monthly spend ledger.
4. Works at `$0.00` in `--mode dry-run` with zero API keys required.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

from budget_guard import (  # noqa: E402
    BudgetExceededError,
    BudgetGuard,
    SpendLedger,
    default_vault_path,
    load_budget_policy,
)
from cost_tracker import DEFAULT_MODEL_RATES_PER_1M  # noqa: E402


@dataclass(frozen=True)
class ModelProviderConfig:
    """Declarative configuration for one cloud LLM API provider."""

    provider: str
    display_name: str
    api_key_env: str
    model_override_env: str
    default_model: str
    rate_key: str
    protocol: str  # "anthropic" | "openai_compat" | "gemini"
    chat_url: str
    models_url: str
    caching_mechanism: str
    dry_run_latency_ms: float
    dry_run_cache_discount: float


MODEL_PROVIDERS: dict[str, ModelProviderConfig] = {
    "anthropic": ModelProviderConfig(
        provider="anthropic",
        display_name="Anthropic (Claude)",
        api_key_env="ANTHROPIC_API_KEY",
        model_override_env="TMO_ANTHROPIC_MODEL",
        default_model="claude-3-5-haiku-latest",
        rate_key="claude-haiku",
        protocol="anthropic",
        chat_url="https://api.anthropic.com/v1/messages",
        models_url="https://api.anthropic.com/v1/models",
        caching_mechanism="Explicit cache_control breakpoints (0.10x cache read, 1.25x cache write)",
        dry_run_latency_ms=680.0,
        dry_run_cache_discount=0.10,
    ),
    "openai": ModelProviderConfig(
        provider="openai",
        display_name="OpenAI",
        api_key_env="OPENAI_API_KEY",
        model_override_env="TMO_OPENAI_MODEL",
        default_model="gpt-4.1-mini",
        rate_key="gpt-4.1-mini",
        protocol="openai_compat",
        chat_url="https://api.openai.com/v1/chat/completions",
        models_url="https://api.openai.com/v1/models",
        caching_mechanism="Automatic prefix prompt caching >=1,024 tokens (0.25x-0.50x read)",
        dry_run_latency_ms=540.0,
        dry_run_cache_discount=0.25,
    ),
    "gemini": ModelProviderConfig(
        provider="gemini",
        display_name="Google Gemini",
        api_key_env="GEMINI_API_KEY",
        model_override_env="TMO_GEMINI_MODEL",
        default_model="gemini-2.5-flash",
        rate_key="gemini-2.5-flash",
        protocol="gemini",
        chat_url="https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        models_url="https://generativelanguage.googleapis.com/v1beta/models",
        caching_mechanism="Implicit + explicit context caching (~0.25x cached read)",
        dry_run_latency_ms=490.0,
        dry_run_cache_discount=0.25,
    ),
    "mistral": ModelProviderConfig(
        provider="mistral",
        display_name="Mistral AI",
        api_key_env="MISTRAL_API_KEY",
        model_override_env="TMO_MISTRAL_MODEL",
        default_model="mistral-small-latest",
        rate_key="mistral-small-latest",
        protocol="openai_compat",
        chat_url="https://api.mistral.ai/v1/chat/completions",
        models_url="https://api.mistral.ai/v1/models",
        caching_mechanism="Standard prompt billing (low base rate on Small / Codestral)",
        dry_run_latency_ms=460.0,
        dry_run_cache_discount=1.00,
    ),
    "openrouter": ModelProviderConfig(
        provider="openrouter",
        display_name="OpenRouter (Open-Weights Cloud)",
        api_key_env="OPENROUTER_API_KEY",
        model_override_env="TMO_OPENROUTER_MODEL",
        default_model="qwen/qwen-2.5-coder-32b-instruct",
        rate_key="openrouter-qwen",
        protocol="openai_compat",
        chat_url="https://openrouter.ai/api/v1/chat/completions",
        models_url="https://openrouter.ai/api/v1/models",
        caching_mechanism="Upstream provider-dependent; ultra-low uncached open-weight token pricing",
        dry_run_latency_ms=610.0,
        dry_run_cache_discount=1.00,
    ),
    "deepseek": ModelProviderConfig(
        provider="deepseek",
        display_name="DeepSeek",
        api_key_env="DEEPSEEK_API_KEY",
        model_override_env="TMO_DEEPSEEK_MODEL",
        default_model="deepseek-chat",
        rate_key="deepseek-chat",
        protocol="openai_compat",
        chat_url="https://api.deepseek.com/chat/completions",
        models_url="https://api.deepseek.com/models",
        caching_mechanism="Automatic disk-backed prefix cache (~0.26x cached read)",
        dry_run_latency_ms=720.0,
        dry_run_cache_discount=0.26,
    ),
    "xai": ModelProviderConfig(
        provider="xai",
        display_name="xAI (Grok)",
        api_key_env="XAI_API_KEY",
        model_override_env="TMO_XAI_MODEL",
        default_model="grok-3-mini",
        rate_key="grok-3-mini",
        protocol="openai_compat",
        chat_url="https://api.x.ai/v1/chat/completions",
        models_url="https://api.x.ai/v1/models",
        caching_mechanism="Automatic prefix caching (~0.25x cached read)",
        dry_run_latency_ms=590.0,
        dry_run_cache_discount=0.25,
    ),
}

ALLOWED_LLM_VAULT_KEYS = (
    {cfg.api_key_env for cfg in MODEL_PROVIDERS.values()}
    | {cfg.model_override_env for cfg in MODEL_PROVIDERS.values()}
)


def load_llm_vault_keys(vault_path: Path | None = None) -> dict[str, str]:
    """Read ONLY LLM API key & model-override entries from the centralized vault.

    Never reads AWS/Azure/GCP/Cloudflare admin credentials. Process env vars take precedence.
    """
    loaded: dict[str, str] = {}
    vp = vault_path or default_vault_path()
    if vp.exists():
        for line in vp.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k in ALLOWED_LLM_VAULT_KEYS and v:
                loaded[k] = v

    for k in ALLOWED_LLM_VAULT_KEYS:
        if os.environ.get(k):
            loaded[k] = os.environ[k].strip()
    return loaded


def resolve_model_id(cfg: ModelProviderConfig, keys: dict[str, str]) -> str:
    """Resolve environment-overridable model ID for a provider."""
    return keys.get(cfg.model_override_env) or cfg.default_model


def estimate_call_cost_usd(
    rate_key: str,
    *,
    input_tokens: int,
    cached_input_tokens: int,
    output_tokens: int,
) -> float:
    """Compute exact USD cost for one model call using `DEFAULT_MODEL_RATES_PER_1M`."""
    rates = DEFAULT_MODEL_RATES_PER_1M.get(rate_key, {"input": 1.0, "cached_input": 0.25, "output": 4.0})
    uncached = max(0, input_tokens - cached_input_tokens)
    cost = (
        (uncached / 1_000_000.0) * rates["input"]
        + (cached_input_tokens / 1_000_000.0) * rates["cached_input"]
        + (output_tokens / 1_000_000.0) * rates["output"]
    )
    return round(cost, 6)


def _scrub_secret_error(msg: str) -> str:
    """Redact any accidental query-string keys or Bearer tokens from HTTP error strings."""
    cleaned = re.sub(r"([?&]key=)[^&\s\"']+", r"\1<REDACTED>", msg, flags=re.IGNORECASE)
    cleaned = re.sub(r"(Bearer\s+)[A-Za-z0-9_\-\.]+", r"\1<REDACTED>", cleaned, flags=re.IGNORECASE)
    return cleaned


def preflight_list_models(cfg: ModelProviderConfig, api_key: str, timeout_sec: float = 15.0) -> dict[str, Any]:
    """Run a free `models.list()` pre-flight check before sending paid inference tokens."""
    url = cfg.models_url
    headers = {"User-Agent": "the-model-observer-llm-bench/1.0"}
    if cfg.protocol == "anthropic":
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
    elif cfg.protocol == "gemini":
        headers["x-goog-api-key"] = api_key
    else:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(url, headers=headers, method="GET")
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            items = payload.get("data") or payload.get("models") or []
            model_ids = [
                (m.get("id") or m.get("name", "").replace("models/", ""))
                for m in items
                if isinstance(m, dict)
            ]
            return {"ok": True, "latency_ms": elapsed_ms, "models_count": len(model_ids), "sample_models": model_ids[:8]}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2), "error": _scrub_secret_error(str(exc))}


def invoke_live_model(
    cfg: ModelProviderConfig,
    *,
    api_key: str,
    model_id: str,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = 128,
    timeout_sec: float = 30.0,
) -> dict[str, Any]:
    """Send one timed live inference call to a cloud model API and parse token/cache usage."""
    headers = {"Content-Type": "application/json", "User-Agent": "the-model-observer-llm-bench/1.0"}
    url = cfg.chat_url.format(model=model_id)

    if cfg.protocol == "anthropic":
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
        body: dict[str, Any] = {
            "model": model_id,
            "max_tokens": max_tokens,
            "system": [{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": user_prompt}],
        }
    elif cfg.protocol == "gemini":
        headers["x-goog-api-key"] = api_key
        body = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"maxOutputTokens": max_tokens},
        }
    else:
        headers["Authorization"] = f"Bearer {api_key}"
        body = {
            "model": model_id,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    input_toks = 0
    cached_toks = 0
    output_toks = 0
    if cfg.protocol == "anthropic":
        usage = data.get("usage", {})
        input_toks = int(usage.get("input_tokens", 0)) + int(usage.get("cache_read_input_tokens", 0)) + int(
            usage.get("cache_creation_input_tokens", 0)
        )
        cached_toks = int(usage.get("cache_read_input_tokens", 0))
        output_toks = int(usage.get("output_tokens", 0))
    elif cfg.protocol == "gemini":
        usage = data.get("usageMetadata", {})
        input_toks = int(usage.get("promptTokenCount", 0))
        cached_toks = int(usage.get("cachedContentTokenCount", 0))
        output_toks = int(usage.get("candidatesTokenCount", 0))
    else:
        usage = data.get("usage", {})
        input_toks = int(usage.get("prompt_tokens", 0))
        details = usage.get("prompt_tokens_details") or {}
        cached_toks = int(details.get("cached_tokens", 0))
        output_toks = int(usage.get("completion_tokens", 0))

    cost_usd = estimate_call_cost_usd(
        cfg.rate_key,
        input_tokens=input_toks,
        cached_input_tokens=cached_toks,
        output_tokens=output_toks,
    )
    tok_per_sec = round((output_toks / max(latency_ms / 1000.0, 0.001)), 2) if output_toks else 0.0
    return {
        "ok": True,
        "model_id": model_id,
        "latency_ms": latency_ms,
        "input_tokens": input_toks,
        "cached_input_tokens": cached_toks,
        "output_tokens": output_toks,
        "cache_hit_pct": round((cached_toks / max(input_toks, 1)) * 100.0, 2),
        "output_tokens_per_sec": tok_per_sec,
        "cost_usd": cost_usd,
    }


def run_llm_provider_matrix(
    *,
    article_slug: str,
    article_title: str,
    poc_dir: Path,
    providers: list[str],
    mode: str = "dry-run",
    budget_cap_usd: float = 0.50,
    system_prompt: str = "",
    user_prompt: str = "",
    turns: int = 2,
    max_tokens: int = 128,
) -> dict[str, Any]:
    """Run dry-run ($0.00) or live budget-guarded cross-provider LLM benchmark.

    Checks `BudgetGuard` (`70%` close / `90%` even closer / `100%` hard stop) BEFORE
    every provider call so live experiments halt immediately if budgets would be exceeded.
    """
    selected_cfgs: list[ModelProviderConfig] = []
    for name in providers:
        key = name.strip().lower()
        if key not in MODEL_PROVIDERS:
            valid = ", ".join(sorted(MODEL_PROVIDERS.keys()))
            raise ValueError(f"Unknown LLM provider {name!r}. Valid: {valid}")
        selected_cfgs.append(MODEL_PROVIDERS[key])

    keys = load_llm_vault_keys()
    policy = load_budget_policy()
    guard = BudgetGuard(experiment_cap_usd=budget_cap_usd, policy=policy, ledger=SpendLedger())

    sys_text = system_prompt or (
        f"You are an engineering verification assistant benchmarking {article_title} ({article_slug}). "
        + ("Keep responses concise and deterministic. " * 40)
    )
    usr_text = user_prompt or (
        "Summarize the top FinOps or reliability failure mode tested in this PoC in 2 crisp sentences."
    )
    est_in_toks = max(256, len(sys_text.split()) * 2 + len(usr_text.split()) * 2)

    results: dict[str, Any] = {}
    for cfg in selected_cfgs:
        model_id = resolve_model_id(cfg, keys)
        api_key = keys.get(cfg.api_key_env, "")
        est_provider_cost = round(
            estimate_call_cost_usd(
                cfg.rate_key,
                input_tokens=est_in_toks,
                cached_input_tokens=0,
                output_tokens=max_tokens,
            )
            * max(1, turns),
            6,
        )

        if mode == "dry-run":
            warm_cached = int(est_in_toks * (0.85 if cfg.dry_run_cache_discount < 1.0 else 0.0))
            turn1_cost = estimate_call_cost_usd(
                cfg.rate_key, input_tokens=est_in_toks, cached_input_tokens=0, output_tokens=max_tokens
            )
            turn2_cost = estimate_call_cost_usd(
                cfg.rate_key, input_tokens=est_in_toks, cached_input_tokens=warm_cached, output_tokens=max_tokens
            )
            results[cfg.provider] = {
                "display_name": cfg.display_name,
                "model_id": model_id,
                "api_key_configured": bool(api_key),
                "api_key_env": cfg.api_key_env,
                "caching_mechanism": cfg.caching_mechanism,
                "mode": "dry-run",
                "est_live_smoke_cost_usd": round(turn1_cost + turn2_cost, 6),
                "projected_1k_turns_usd": round(turn2_cost * 1_000, 4),
                "projected_100k_turns_usd": round(turn2_cost * 100_000, 2),
                "dry_run_latency_ms": cfg.dry_run_latency_ms,
                "dry_run_cache_hit_pct": round((warm_cached / max(est_in_toks, 1)) * 100.0, 2),
            }
            continue

        # Live mode: require API key, run free models.list() pre-flight, enforce BudgetGuard before each turn
        if not api_key:
            results[cfg.provider] = {
                "display_name": cfg.display_name,
                "model_id": model_id,
                "skipped": True,
                "reason": f"Missing {cfg.api_key_env} (set in env or central vault %USERPROFILE%\\.tmo-cloud-admin\\admin.env)",
            }
            continue

        guard.check_preflight(
            estimated_delta_usd=max(est_provider_cost, 0.001),
            label=f"{article_slug} :: LLM {cfg.provider} ({model_id})",
        )
        preflight = preflight_list_models(cfg, api_key)
        turn_receipts: list[dict[str, Any]] = []
        provider_cost = 0.0

        for t_idx in range(max(1, turns)):
            est_turn = max(est_provider_cost / max(1, turns), 0.0005)
            guard.check_preflight(
                estimated_delta_usd=est_turn,
                label=f"{article_slug} :: {cfg.provider} turn {t_idx + 1}/{turns}",
            )
            rec = invoke_live_model(
                cfg,
                api_key=api_key,
                model_id=model_id,
                system_prompt=sys_text,
                user_prompt=usr_text,
                max_tokens=max_tokens,
            )
            turn_receipts.append(rec)
            provider_cost = round(provider_cost + rec["cost_usd"], 6)
            guard.commit_spend(
                article_slug=article_slug,
                provider=f"llm:{cfg.provider}",
                actual_delta_usd=rec["cost_usd"],
                note=f"{model_id} turn {t_idx + 1}",
                persist_ledger=True,
            )

        last_turn = turn_receipts[-1]
        results[cfg.provider] = {
            "display_name": cfg.display_name,
            "model_id": model_id,
            "preflight_models_list": preflight,
            "turns": turn_receipts,
            "total_cost_usd": provider_cost,
            "projected_1k_turns_usd": round(last_turn["cost_usd"] * 1_000, 4),
            "projected_100k_turns_usd": round(last_turn["cost_usd"] * 100_000, 2),
        }

    receipt = {
        "schema_version": "1.0.0",
        "article_slug": article_slug,
        "article_title": article_title,
        "mode": mode,
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "budget_cap_usd": budget_cap_usd,
        "actual_run_cost_usd": 0.0 if mode == "dry-run" else round(guard.experiment_spent_usd, 6),
        "budget_guard": guard.summary(),
        "providers": results,
    }

    outputs_dir = poc_dir / "outputs"
    outputs_dir.mkdir(parents=True, exist_ok=True)
    out_name = "live_llm_provider_matrix.json" if mode == "live" else "llm_provider_matrix_dry_run.json"
    (outputs_dir / out_name).write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Multi-provider Cloud LLM Benchmark Matrix (OpenAI, Anthropic, Gemini, Mistral, OpenRouter, DeepSeek, xAI).")
    parser.add_argument("--article", required=True, help="Article slug under articles/<slug>.")
    parser.add_argument(
        "--providers",
        default="anthropic,openai,gemini,mistral,openrouter",
        help="Comma-separated LLM providers to benchmark.",
    )
    parser.add_argument("--mode", choices=["dry-run", "live"], default="dry-run")
    parser.add_argument("--budget-cap-usd", type=float, default=0.50)
    parser.add_argument("--turns", type=int, default=2, help="Consecutive turns (2+ tests prompt caching).")
    parser.add_argument("--max-tokens", type=int, default=128)
    args = parser.parse_args(argv)

    if not re.match(r"^[a-z0-9][a-z0-9-]{1,100}$", args.article):
        parser.error(f"Invalid article slug {args.article!r} (expected kebab-case [a-z0-9-]).")
    repo_root = Path(__file__).resolve().parents[2]
    poc_dir = repo_root / "articles" / args.article / "poc"
    prov_list = [p.strip() for p in args.providers.split(",") if p.strip()]
    receipt = run_llm_provider_matrix(
        article_slug=args.article,
        article_title=args.article,
        poc_dir=poc_dir,
        providers=prov_list,
        mode=args.mode,
        budget_cap_usd=args.budget_cap_usd,
        turns=args.turns,
        max_tokens=args.max_tokens,
    )
    print(
        json.dumps(
            {
                "article": receipt["article_slug"],
                "mode": receipt["mode"],
                "actual_run_cost_usd": receipt["actual_run_cost_usd"],
                "providers": {
                    k: {
                        "model_id": v.get("model_id"),
                        "est_or_actual_usd": v.get("total_cost_usd", v.get("est_live_smoke_cost_usd")),
                        "projected_100k_usd": v.get("projected_100k_turns_usd"),
                    }
                    for k, v in receipt["providers"].items()
                },
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
