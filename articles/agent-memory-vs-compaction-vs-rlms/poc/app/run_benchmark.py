#!/usr/bin/env python3
"""Primary CLI entrypoint for the 60-Turn Context Compaction vs. External Memory vs. RLM Benchmark.

Usage (from workspace root or any CWD):
  # Default $0.00 deterministic local replay (full 5-arm matrix + 32K..512K horizon sweep)
  python articles/agent-memory-vs-compaction-vs-rlms/poc/app/run_benchmark.py --mode replay

  # Run specific arms (e.g. Lab 1 cache-busting cliff)
  python articles/agent-memory-vs-compaction-vs-rlms/poc/app/run_benchmark.py --mode replay --arms arm2a,arm2b

  # Optional budgeted live API smoke verification (<$0.50 cap, free models.list() pre-flight)
  python articles/agent-memory-vs-compaction-vs-rlms/poc/app/run_benchmark.py --mode live-smoke --max-usd 0.50
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

# Ensure local modules & studio shared tools import cleanly from any CWD
APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
ARTICLE_DIR = POC_DIR.parent
REPO_ROOT = ARTICLE_DIR.parents[1]
OUTPUTS_DIR = POC_DIR / "outputs"
ASSETS_TABLES_DIR = ARTICLE_DIR / "assets" / "tables"

for p in (str(APP_DIR), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from arm1_full_context import run_arm1_full_context  # noqa: E402
from arm2_fts5_prefix import run_arm2_fts5  # noqa: E402
from arm3_anthropic_compaction import run_arm3_anthropic_compaction  # noqa: E402
from arm4_external_memory import run_arm4a_mem0, run_arm4b_graphiti  # noqa: E402
from arm5_rlm_repl import run_arm5a_frontier_rlm, run_arm5b_selfhosted_vllm  # noqa: E402
from corpus_builder import DEFAULT_SEED, build_corpus  # noqa: E402
from guardrails import MidDispatchBudgetGuard, PrefixCacheAuditor  # noqa: E402
from pricing_and_tokens import GPU_HOURLY_RATES_USD, build_cost_tracker  # noqa: E402
from shared.poc_tools.cost_tracker import CostTracker  # noqa: E402


def _record_arm_into_tracker(tracker: CostTracker, arm_result: dict[str, Any]) -> None:
    """Register an arm's measured token and fixed-cost receipts into studio CostTracker."""
    arm_id = arm_result["arm_id"]
    cache_t = arm_result.get("cache_telemetry", {})
    cost_c = arm_result.get("cost_usd", {})
    wall_ms = arm_result.get("latency_ms", {}).get("p50", 0.0)

    if arm_id == "arm5b":
        tracker.record_fixed_cost(
            label=f"{arm_id}_vllm_gpu_share",
            service="gcp-g2-standard-4-vllm",
            cost_usd=cost_c["session_total_usd"],
            latency_ms=wall_ms,
        )
        return

    read_toks = int(cache_t.get("total_cache_read_tokens", 0))
    uncached_toks = int(cache_t.get("total_uncached_input_tokens", 0))
    write_toks = int(cache_t.get("total_cache_write_tokens", 0))
    out_toks = int(cache_t.get("total_output_tokens", 0))

    if arm_id.startswith("arm5a"):
        # Record frontier RLM total as fixed exact split to preserve Sonnet+Haiku sub-call accuracy
        tracker.record_fixed_cost(
            label=f"{arm_id}_root_and_subcalls",
            service="anthropic-sonnet+haiku-rlm",
            cost_usd=cost_c["session_total_usd"],
            latency_ms=wall_ms,
        )
        return

    tracker.record_llm_call(
        label=f"{arm_id}_main_loop",
        model="claude-sonnet-4",
        input_tokens=uncached_toks + read_toks,
        cached_input_tokens=read_toks,
        output_tokens=out_toks,
        latency_ms=wall_ms,
    )
    if write_toks > 0:
        write_model = "claude-sonnet-4-cache-write-1h" if arm_result.get("ttl_tier") == "1h" else "claude-sonnet-4-cache-write-5m"
        tracker.record_llm_call(
            label=f"{arm_id}_cache_writes",
            model=write_model,
            input_tokens=write_toks,
            output_tokens=0,
            latency_ms=0.0,
        )
    ext_usd = float(cost_c.get("write_time_extraction_usd", 0.0))
    if ext_usd > 0:
        tracker.record_fixed_cost(
            label=f"{arm_id}_write_time_extraction",
            service="claude-haiku-3.5+embeddings",
            cost_usd=ext_usd,
            latency_ms=0.0,
        )


def _build_arch_cost_comparison_table(
    arm5a_result: dict[str, Any],
    arm5b_result: dict[str, Any],
    arm2a_result: dict[str, Any],
) -> dict[str, Any]:
    """Build cross-architecture & cross-cloud monthly cost table via CostTracker.compare_cloud_hosting()."""
    avg_wall_ms = float(arm2a_result["latency_ms"]["p50"])
    avg_cpu_ms = max(25.0, float(arm2a_result["latency_ms"].get("avg_fts5_query_ms", 2.0)) + 28.0)

    tiers = [1_000, 10_000, 100_000]  # Monthly 60-turn sessions (60k, 600k, 6M turns)
    base_table = CostTracker.compare_cloud_hosting(
        monthly_requests=[t * 60 for t in tiers],
        avg_wall_ms=avg_wall_ms,
        avg_cpu_ms=avg_cpu_ms,
        vcpu=1.0,
        memory_gb=2.0,
        concurrency_per_instance=8,
    )

    # Augment with actual 60-turn session LLM + ephemeral GPU vLLM rows for direct decision-maker comparison
    frontier_rlm_per_sess = arm5a_result["cost_usd"]["session_total_usd"]
    fts5_per_sess = arm2a_result["cost_usd"]["session_total_usd"]
    aws_gpu = arm5b_result["vllm_gpu_breakeven"]["aws_g5_xlarge"]
    gcp_gpu = arm5b_result["vllm_gpu_breakeven"]["gcp_g2_standard_4"]

    custom_rows: list[list[str]] = [
        [
            "Arm 2a: Static Prefix + SQLite FTS5 (Serverless API)",
            *(f"${fts5_per_sess * s:,.2f}/mo" for s in tiers),
            "Zero fixed GPU rent; 0.10x KV-cache reads dominate (<128K winner).",
        ],
        [
            "Arm 5a: Frontier RLM DockerREPL (Serverless API)",
            *(f"${frontier_rlm_per_sess * s:,.2f}/mo" for s in tiers),
            "Zero idle floor, but 5x output-token billing scales linearly with sessions.",
        ],
        [
            "Arm 5b: Self-Hosted RLM-Qwen3-8B (GCP g2-standard-4 L4, On-Demand)",
            *(
                f"${max(gcp_gpu['monthly_730h_ondemand_usd'], int((s / max(1, gcp_gpu['max_safe_sessions_per_hour'] * 730)) + 0.999) * gcp_gpu['monthly_730h_ondemand_usd']):,.2f}/mo"
                for s in tiers
            ),
            f"Break-even vs Frontier RLM: {gcp_gpu['breakeven_sessions_per_hour_ondemand']:.1f} sess/hr ({int(gcp_gpu['breakeven_sessions_per_month_ondemand']):,}/mo).",
        ],
        [
            "Arm 5b: Self-Hosted RLM-Qwen3-8B (AWS g5.xlarge A10G, On-Demand)",
            *(
                f"${max(aws_gpu['monthly_730h_ondemand_usd'], int((s / max(1, aws_gpu['max_safe_sessions_per_hour'] * 730)) + 0.999) * aws_gpu['monthly_730h_ondemand_usd']):,.2f}/mo"
                for s in tiers
            ),
            f"Break-even vs Frontier RLM: {aws_gpu['breakeven_sessions_per_hour_ondemand']:.1f} sess/hr ({int(aws_gpu['breakeven_sessions_per_month_ondemand']):,}/mo).",
        ],
    ]

    # Include the harness compute runner comparison (Google Cloud Run scale-to-zero vs AWS Fargate always-warm)
    for row in base_table["rows"]:
        if "Google Cloud Run" in row[0] or "AWS Fargate" in row[0]:
            custom_rows.append([f"Harness Runner: {row[0]}", row[1], row[2], row[3], row[4]])

    return {
        "title": "Monthly Total Cost: Serverless Frontier API vs. Self-Hosted vLLM GPUs (60-Turn Sessions)",
        "subtitle": (
            f"Measured 128K-horizon 60-turn workload | Avg turn wall={avg_wall_ms:.0f} ms, active CPU={avg_cpu_ms:.0f} ms | "
            "Includes AWS g5.xlarge (A10G) & GCP g2-standard-4 (L4) capacity scaling"
        ),
        "headers": ["Architecture / Cloud SKU", "1,000 sess/mo", "10,000 sess/mo", "100,000 sess/mo", "Scaling & Break-Even Behavior"],
        "rows": custom_rows,
        "footnote": (
            "On-demand GPU pricing: GCP g2-standard-4 $0.708/hr ($516.84/mo), AWS g5.xlarge $1.006/hr ($734.38/mo). "
            "Harness compute rows derived from CostTracker.compare_cloud_hosting()."
        ),
        "cloud_hosting_baseline": base_table,
    }


def run_replay_suite(selected_arms: set[str] | None = None, horizon_filter: str = "all") -> dict[str, Any]:
    """Execute the full $0.00 deterministic local replay benchmark and write all JSON receipts."""
    t_start = time.perf_counter()
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_TABLES_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Build deterministic 128K primary corpus (writes poc/data/incident_corpus_60turn.jsonl & replay_fixtures.json)
    corpus_128k = build_corpus(seed=DEFAULT_SEED, horizon_tokens=128_000, write_files=True)

    def want(arm_key: str) -> bool:
        return selected_arms is None or arm_key in selected_arms

    primary_arms: dict[str, Any] = {}
    prefix_audits: dict[str, Any] = {}

    # Arm 1 (128K baseline, 5m TTL + 1h TTL diagnostic)
    if want("arm1"):
        a1_5m = run_arm1_full_context(corpus_128k, horizon_tokens=128_000, ttl_tier="5m", include_idle_pause=True)
        a1_1h = run_arm1_full_context(corpus_128k, horizon_tokens=128_000, ttl_tier="1h", include_idle_pause=True)
        primary_arms["arm1"] = a1_5m
        primary_arms["arm1_1h_ttl"] = a1_1h
        prefix_audits["arm1_5m"] = a1_5m["prefix_audit"]
        prefix_audits["arm1_1h"] = a1_1h["prefix_audit"]

    # Arm 2a (Cache-Safe FTS5 Tail) & Arm 2b (Top-of-Prompt Mutation Negative Control, 5m & 1h TTL)
    if want("arm2a"):
        a2a_5m = run_arm2_fts5(corpus_128k, mutate_top_of_prompt=False, horizon_tokens=128_000, ttl_tier="5m")
        a2a_1h = run_arm2_fts5(corpus_128k, mutate_top_of_prompt=False, horizon_tokens=128_000, ttl_tier="1h")
        primary_arms["arm2a"] = a2a_5m
        primary_arms["arm2a_1h_ttl"] = a2a_1h
        prefix_audits["arm2a_5m"] = a2a_5m["prefix_audit"]
    if want("arm2b"):
        a2b_5m = run_arm2_fts5(corpus_128k, mutate_top_of_prompt=True, horizon_tokens=128_000, ttl_tier="5m")
        a2b_1h = run_arm2_fts5(corpus_128k, mutate_top_of_prompt=True, horizon_tokens=128_000, ttl_tier="1h")
        primary_arms["arm2b"] = a2b_5m
        primary_arms["arm2b_1h_ttl"] = a2b_1h
        prefix_audits["arm2b_5m"] = a2b_5m["prefix_audit"]
        prefix_audits["arm2b_1h"] = a2b_1h["prefix_audit"]

    # Arm 3 (Anthropic Server-Side Compaction threshold sweep: 40K, 80K, 120K)
    compaction_sweep: dict[str, Any] = {}
    if want("arm3"):
        for thresh in (40_000, 80_000, 120_000):
            res = run_arm3_anthropic_compaction(corpus_128k, compaction_threshold_tokens=thresh, horizon_tokens=128_000, ttl_tier="5m")
            compaction_sweep[f"{thresh // 1000}k"] = res
            prefix_audits[f"arm3_{thresh // 1000}k"] = res["prefix_audit"]
        primary_arms["arm3"] = compaction_sweep["80k"]

    # Arm 4a (Mem0 OSS) & Arm 4b (Graphiti/Zep v1.0.0rc1)
    if want("arm4a"):
        a4a = run_arm4a_mem0(corpus_128k, horizon_tokens=128_000, ttl_tier="5m")
        primary_arms["arm4a"] = a4a
        prefix_audits["arm4a"] = a4a["prefix_audit"]
    if want("arm4b"):
        a4b = run_arm4b_graphiti(corpus_128k, horizon_tokens=128_000, ttl_tier="5m", group_ids=["incident-2026-12"])
        primary_arms["arm4b"] = a4b
        prefix_audits["arm4b"] = a4b["prefix_audit"]

    # Arm 5a (Frontier RLM: DockerREPL, LocalREPL, DockerREPL+Parallel, LocalREPL+SpecPTC) & Arm 5b (Self-Hosted vLLM)
    rlm_ablations: dict[str, Any] = {}
    if want("arm5a") or want("arm5b"):
        a5a_docker = run_arm5a_frontier_rlm(corpus_128k, horizon_tokens=128_000, environment="docker", experimental_spec_ptc=False, parallel_subcalls=False)
        a5a_local = run_arm5a_frontier_rlm(corpus_128k, horizon_tokens=128_000, environment="local", experimental_spec_ptc=False, parallel_subcalls=False)
        a5a_parallel = run_arm5a_frontier_rlm(corpus_128k, horizon_tokens=128_000, environment="docker", experimental_spec_ptc=False, parallel_subcalls=True)
        a5a_spec = run_arm5a_frontier_rlm(corpus_128k, horizon_tokens=128_000, environment="local", experimental_spec_ptc=True, parallel_subcalls=False)
        rlm_ablations = {
            "docker_sequential": a5a_docker,
            "local_sequential": a5a_local,
            "docker_parallel": a5a_parallel,
            "local_spec_ptc": a5a_spec,
        }
        if want("arm5a"):
            primary_arms["arm5a"] = a5a_docker
        if want("arm5b"):
            a5b = run_arm5b_selfhosted_vllm(corpus_128k, frontier_rlm_result=a5a_docker, horizon_tokens=128_000, use_canonical_scaffold=True)
            a5b_drift = run_arm5b_selfhosted_vllm(corpus_128k, frontier_rlm_result=a5a_docker, horizon_tokens=128_000, use_canonical_scaffold=False)
            primary_arms["arm5b"] = a5b
            rlm_ablations["selfhosted_vllm_scaffold_drift"] = a5b_drift

    # 2. Multi-Horizon Crossover Sweep (32K -> 128K -> 256K -> 512K) exposing Context Rot & RLM Output-Token Inversion
    horizon_sweep: dict[str, Any] = {}
    target_horizons = [32_000, 128_000, 256_000, 512_000] if horizon_filter == "all" else [int(horizon_filter.lower().replace("k", "")) * 1000]
    if selected_arms is None:
        for h_tok in target_horizons:
            h_label = f"{h_tok // 1000}k"
            c_h = corpus_128k if h_tok == 128_000 else build_corpus(seed=DEFAULT_SEED, horizon_tokens=h_tok, write_files=False)
            h_arm1 = run_arm1_full_context(c_h, horizon_tokens=h_tok, ttl_tier="5m", include_idle_pause=True)
            h_arm2a = run_arm2_fts5(c_h, mutate_top_of_prompt=False, horizon_tokens=h_tok, ttl_tier="5m")
            h_arm3 = run_arm3_anthropic_compaction(c_h, compaction_threshold_tokens=80_000, horizon_tokens=h_tok, ttl_tier="5m")
            h_arm5a = run_arm5a_frontier_rlm(c_h, horizon_tokens=h_tok, environment="docker", parallel_subcalls=False)
            horizon_sweep[h_label] = {
                "horizon_tokens": h_tok,
                "arm1_full_context": {
                    "composite_accuracy_pct": h_arm1["accuracy"]["composite_accuracy_pct"],
                    "multihop_f1_pct": h_arm1["accuracy"]["multihop_f1_pct"],
                    "per_1k_sessions_usd": h_arm1["cost_usd"]["per_1k_sessions_usd"],
                    "p95_latency_ms": h_arm1["latency_ms"]["p95"],
                },
                "arm2a_fts5_tail": {
                    "composite_accuracy_pct": h_arm2a["accuracy"]["composite_accuracy_pct"],
                    "exact_id_recall_pct": h_arm2a["accuracy"]["exact_id_recall_pct"],
                    "per_1k_sessions_usd": h_arm2a["cost_usd"]["per_1k_sessions_usd"],
                    "p95_latency_ms": h_arm2a["latency_ms"]["p95"],
                },
                "arm3_compaction_80k": {
                    "composite_accuracy_pct": h_arm3["accuracy"]["composite_accuracy_pct"],
                    "compaction_events_count": h_arm3["compaction_events_count"],
                    "per_1k_sessions_usd": h_arm3["cost_usd"]["per_1k_sessions_usd"],
                    "p95_latency_ms": h_arm3["latency_ms"]["p95"],
                },
                "arm5a_rlm_docker": {
                    "composite_accuracy_pct": h_arm5a["accuracy"]["composite_accuracy_pct"],
                    "multihop_f1_pct": h_arm5a["accuracy"]["multihop_f1_pct"],
                    "per_1k_sessions_usd": h_arm5a["cost_usd"]["per_1k_sessions_usd"],
                    "output_cost_share_pct": h_arm5a["cost_usd"]["output_cost_share_pct"],
                    "p95_latency_ms": h_arm5a["latency_ms"]["p95"],
                },
            }

    # 3. Studio CostTracker instrumentation across all primary arms
    tracker = build_cost_tracker(run_name="agent-memory-vs-compaction-vs-rlms-60turn-replay", units_processed=1)
    for k in ("arm1", "arm2a", "arm2b", "arm3", "arm4a", "arm4b", "arm5a", "arm5b"):
        if k in primary_arms:
            _record_arm_into_tracker(tracker, primary_arms[k])

    # Compute key headline deltas cleanly
    headline_deltas: dict[str, Any] = {}
    if "arm2a" in primary_arms and "arm2b" in primary_arms:
        c2a = primary_arms["arm2a"]["cost_usd"]["per_1k_sessions_usd"]
        c2b = primary_arms["arm2b"]["cost_usd"]["per_1k_sessions_usd"]
        c2b_1h = primary_arms["arm2b_1h_ttl"]["cost_usd"]["per_1k_sessions_usd"]
        headline_deltas["cache_bust_multiplier_5m_ttl"] = round(c2b / max(1e-6, c2a), 2)
        headline_deltas["cache_bust_multiplier_1h_ttl"] = round(c2b_1h / max(1e-6, c2a), 2)
        headline_deltas["cache_bust_extra_usd_per_1k_5m"] = round(c2b - c2a, 2)
        headline_deltas["cache_bust_extra_usd_per_1k_1h"] = round(c2b_1h - c2a, 2)

    if "arm4a" in primary_arms and "arm4b" in primary_arms and "arm2a" in primary_arms:
        headline_deltas["mem0_write_extraction_share_pct"] = primary_arms["arm4a"]["cost_usd"]["write_time_extraction_share_pct"]
        headline_deltas["graphiti_write_extraction_share_pct"] = primary_arms["arm4b"]["cost_usd"]["write_time_extraction_share_pct"]
        headline_deltas["fts5_vs_mem0_exact_id_gap_pp"] = round(
            primary_arms["arm2a"]["accuracy"]["exact_id_recall_pct"] - primary_arms["arm4a"]["accuracy"]["exact_id_recall_pct"], 2
        )
        headline_deltas["fts5_vs_graphiti_exact_id_gap_pp"] = round(
            primary_arms["arm2a"]["accuracy"]["exact_id_recall_pct"] - primary_arms["arm4b"]["accuracy"]["exact_id_recall_pct"], 2
        )

    if "arm5a" in primary_arms and "arm5b" in primary_arms:
        headline_deltas["rlm_output_cost_share_pct"] = primary_arms["arm5a"]["cost_usd"]["output_cost_share_pct"]
        headline_deltas["rlm_p95_vs_p50_ratio"] = round(
            primary_arms["arm5a"]["latency_ms"]["p95"] / max(1.0, primary_arms["arm5a"]["latency_ms"]["p50"]), 2
        )
        headline_deltas["rlm_budget_overshoot_pct"] = primary_arms["arm5a"]["reliability"]["budget_overshoot_experiment"]["unwrapped_rlm_overshoot_pct"]
        headline_deltas["vllm_gcp_l4_breakeven_sess_hr"] = primary_arms["arm5b"]["vllm_gpu_breakeven"]["gcp_g2_standard_4"]["breakeven_sessions_per_hour_ondemand"]
        headline_deltas["vllm_aws_a10g_breakeven_sess_hr"] = primary_arms["arm5b"]["vllm_gpu_breakeven"]["aws_g5_xlarge"]["breakeven_sessions_per_hour_ondemand"]

    # 4. Write primary benchmark_results.json
    benchmark_payload = {
        "schema_version": "1.0",
        "mode": "replay",
        "actual_live_api_spend_usd": 0.0,
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "seed": DEFAULT_SEED,
        "corpus_summary": {
            "turn_count": corpus_128k["turn_count"],
            "probe_count": corpus_128k["probe_count"],
            "exact_id_probes": 24,
            "temporal_update_probes": 18,
            "multihop_agg_probes": 18,
            "log_events_total": corpus_128k["log_events_total"],
        },
        "headline_deltas": headline_deltas,
        "arms": primary_arms,
        "compaction_threshold_sweep": compaction_sweep,
        "rlm_runtime_ablations": rlm_ablations,
        "horizon_crossover_sweep": horizon_sweep,
        "total_local_replay_seconds": round(time.perf_counter() - t_start, 3),
    }

    bench_path = OUTPUTS_DIR / "benchmark_results.json"
    bench_path.write_text(json.dumps(benchmark_payload, indent=2) + "\n", encoding="utf-8")

    # 5. Write prefix_cache_audit.json
    prefix_audit_payload = {
        "captured_utc": benchmark_payload["captured_utc"],
        "mode": "replay",
        "audits": prefix_audits,
        "headline_cache_cliff": {
            k: v for k, v in headline_deltas.items() if "cache_bust" in k
        },
    }
    (OUTPUTS_DIR / "prefix_cache_audit.json").write_text(json.dumps(prefix_audit_payload, indent=2) + "\n", encoding="utf-8")

    # 6. Save CostTracker report + per-arm unit economics to poc/outputs/cost_report.json
    cost_summary = tracker.summary_dict()
    cost_summary["actual_live_api_spend_usd"] = 0.0
    cost_summary["mode"] = "replay"
    cost_summary["per_arm_unit_economics"] = {
        arm_k: {
            "label": arm_v["label"],
            "session_total_usd": arm_v["cost_usd"]["session_total_usd"],
            "per_1k_sessions_usd": arm_v["cost_usd"]["per_1k_sessions_usd"],
            "per_100k_sessions_usd": round(arm_v["cost_usd"]["session_total_usd"] * 100_000, 2),
            "per_1m_sessions_usd": round(arm_v["cost_usd"]["session_total_usd"] * 1_000_000, 2),
            "output_cost_share_pct": arm_v["cost_usd"].get("output_cost_share_pct", 0.0),
            "write_time_extraction_usd": arm_v["cost_usd"].get("write_time_extraction_usd", 0.0),
        }
        for arm_k, arm_v in primary_arms.items()
        if arm_k in {"arm1", "arm2a", "arm2b", "arm3", "arm4a", "arm4b", "arm5a", "arm5b"}
    }
    if "arm5b" in primary_arms:
        cost_summary["vllm_gpu_breakeven"] = primary_arms["arm5b"]["vllm_gpu_breakeven"]
        cost_summary["gpu_hourly_rates_usd"] = GPU_HOURLY_RATES_USD

    (OUTPUTS_DIR / "cost_report.json").write_text(json.dumps(cost_summary, indent=2) + "\n", encoding="utf-8")

    # 7. Write assets/tables/arch_cost_comparison.json (when full arms are present)
    if "arm2a" in primary_arms and "arm5a" in primary_arms and "arm5b" in primary_arms:
        arch_table = _build_arch_cost_comparison_table(primary_arms["arm5a"], primary_arms["arm5b"], primary_arms["arm2a"])
        (ASSETS_TABLES_DIR / "arch_cost_comparison.json").write_text(json.dumps(arch_table, indent=2) + "\n", encoding="utf-8")

    return benchmark_payload


def run_live_smoke(max_usd: float = 0.50) -> dict[str, Any]:
    """Optional budgeted live API smoke verification (<$0.50 cap) with free models.list() pre-flight.

    Tests byte-identical prefix caching vs. byte-0 mutation on a live Anthropic endpoint.
    Never called automatically during default `--mode replay`.
    """
    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set. Use `--mode replay` for $0.00 offline verification.")
    if max_usd > 0.50:
        raise ValueError("Live smoke mode enforces a strict <=$0.50 budget cap.")

    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    target_model = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-20250514")

    # 1. Free pre-flight models.list() check so retired model IDs never fail mid-run
    available_ids = [m.id for m in client.models.list(limit=50).data]
    if target_model not in available_ids:
        raise RuntimeError(
            f"Requested ANTHROPIC_MODEL='{target_model}' not found in live models.list(). "
            f"Available sample: {available_ids[:8]}"
        )

    guard = MidDispatchBudgetGuard(max_budget_usd=max_usd)
    est_per_call = 0.03
    static_block = "STATIC_RUNBOOK_TOKEN_BLOCK " * 450  # >1024 tokens to trigger prompt caching

    receipts: list[dict[str, Any]] = []
    for label, prefix_body in [
        ("cold_write", static_block),
        ("cache_safe_tail_hit", static_block),
        ("byte0_mutated_miss", "DYNAMIC_TURN_HEADER=2 " + static_block),
    ]:
        guard.reserve_or_block(est_per_call)
        resp = client.messages.create(
            model=target_model,
            max_tokens=48,
            system=[{"type": "text", "text": prefix_body, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": f"Reply OK for probe {label}."}],
        )
        u = resp.usage
        actual_cost = (
            (getattr(u, "input_tokens", 0) / 1e6) * 3.00
            + (getattr(u, "cache_creation_input_tokens", 0) / 1e6) * 3.75
            + (getattr(u, "cache_read_input_tokens", 0) / 1e6) * 0.30
            + (getattr(u, "output_tokens", 0) / 1e6) * 15.00
        )
        guard.settle(est_per_call, actual_cost)
        receipts.append(
            {
                "probe": label,
                "input_tokens": getattr(u, "input_tokens", 0),
                "cache_creation_input_tokens": getattr(u, "cache_creation_input_tokens", 0),
                "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", 0),
                "output_tokens": getattr(u, "output_tokens", 0),
                "actual_usd": round(actual_cost, 6),
            }
        )

    smoke_payload = {
        "mode": "live-smoke",
        "scope": "single-shot 3-call prefix-cache verification (not full 60-turn live sweep)",
        "model": target_model,
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "max_budget_usd": max_usd,
        "total_actual_usd": round(guard.spent_usd, 6),
        "receipts": receipts,
    }
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    (OUTPUTS_DIR / "live_smoke_receipt.json").write_text(json.dumps(smoke_payload, indent=2) + "\n", encoding="utf-8")
    return smoke_payload


def _print_console_summary(results: dict[str, Any]) -> None:
    print("=" * 98)
    print(f"60-TURN CONTEXT BENCHMARK SUMMARY  |  Mode: {results['mode']}  |  Live API Spend: $0.00")
    print("=" * 98)
    print(f"{'Arm':<46} {'ExactID':>8} {'Temp':>7} {'MultiHop':>9} {'CacheHit':>9} {'P95 ms':>8} {'$/1k Sess':>10}")
    print("-" * 98)
    for k in ("arm1", "arm2a", "arm2b", "arm3", "arm4a", "arm4b", "arm5a", "arm5b"):
        if k not in results["arms"]:
            continue
        a = results["arms"][k]
        acc = a["accuracy"]
        lat = a["latency_ms"]
        cost = a["cost_usd"]
        hit = a["cache_telemetry"]["prefix_hit_turn_rate_pct"]
        print(
            f"{a['label'][:45]:<46} "
            f"{acc['exact_id_recall_pct']:>7.1f}% "
            f"{acc['temporal_update_accuracy_pct']:>6.1f}% "
            f"{acc['multihop_f1_pct']:>8.1f}% "
            f"{hit:>8.1f}% "
            f"{lat['p95']:>8.0f} "
            f"${cost['per_1k_sessions_usd']:>9.2f}"
        )
    print("-" * 98)
    hd = results.get("headline_deltas", {})
    if hd:
        print("Key Measured Cliffs:")
        for k, v in hd.items():
            print(f"  - {k}: {v}")
    print(f"Receipts written to: {OUTPUTS_DIR}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the 60-Turn Context Compaction vs. Memory vs. RLM Benchmark.")
    parser.add_argument("--mode", choices=["replay", "live-smoke"], default="replay", help="Default replay runs offline at $0.00.")
    parser.add_argument("--arms", default="", help="Comma-separated subset of arms (e.g., arm2a,arm2b). Blank runs all arms.")
    parser.add_argument("--horizon", default="all", help="Token horizon: 32k, 128k, 256k, 512k, or all.")
    parser.add_argument("--max-usd", type=float, default=0.50, help="Hard USD budget cap for --mode live-smoke.")
    args = parser.parse_args()

    if args.mode == "live-smoke":
        res = run_live_smoke(max_usd=args.max_usd)
        print(json.dumps(res, indent=2))
        return 0

    selected = {x.strip().lower() for x in args.arms.split(",") if x.strip()} or None
    results = run_replay_suite(selected_arms=selected, horizon_filter=args.horizon)
    _print_console_summary(results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
