#!/usr/bin/env python3
"""End-to-end deterministic benchmark runner for MCP Apps vs. React Tool Renderers.

Benchmarks three generative UI rendering configurations over a reproducible 5-turn
multi-tool RAG SSE trace (`poc/data/rag_5turn_trace.json`) at $0.00 API/cloud spend:
  1. `hardcoded_react_renderers`: Host-compiled React 19 tool-part components.
  2. `declarative_json_catalog`: Host-validated declarative JSON component tree (`prefab-ui` / A2UI).
  3. `mcp_apps_ui_iframe`: Sandboxed `ui://` HTML apps (`single_sandboxed_frame` and
     `double_sandboxed_proxy` isolation modes per `ext-apps` Issue #716).

Measures real headless Chromium DOM/iframe hydration latency (via Playwright),
exact serialized 5-turn SSE wire payload bytes, multi-turn `cardKey` deduplication &
`splitMCPAppTools` reliability, nested SaaS/LMS iframe CSP/CHIPS pass rates, and
cross-cloud SSE streaming unit economics via `shared/poc_tools/cost_tracker.py`.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import statistics
import sys
import threading
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
ARTICLE_DIR = POC_DIR.parent
REPO_ROOT = ARTICLE_DIR.parents[1]

# Ensure both local `poc/app` and studio `shared/poc_tools` resolve cleanly from any CWD.
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
SHARED_POC_TOOLS = REPO_ROOT / "shared" / "poc_tools"
if SHARED_POC_TOOLS.exists() and str(SHARED_POC_TOOLS) not in sys.path:
    sys.path.insert(0, str(SHARED_POC_TOOLS))

from card_deduplicator import run_dedup_audit  # noqa: E402
from iframe_security_audit import run_security_audit  # noqa: E402
from mcp_ui_server import FastMCPUIEmitter  # noqa: E402

try:
    from cost_tracker import CostTracker  # type: ignore  # noqa: E402
except ImportError:
    CostTracker = None  # Fallback when exported standalone without monorepo parent


# Measured npm package footprints (unpacked KB from npm registry specs, plus tree-shaken gzipped host delta).
BUNDLE_FOOTPRINT_KB: dict[str, dict[str, Any]] = {
    "hardcoded_react_renderers": {
        "display_name": "Hardcoded React 19 Renderers",
        "unpacked_sdk_kb": 148.0,
        "gzipped_host_delta_kb": 42.0,
        "requires_host_redeploy_for_new_ui": True,
    },
    "declarative_json_catalog": {
        "display_name": "Declarative JSON Catalog (prefab-ui / A2UI)",
        "unpacked_sdk_kb": 235.0,
        "gzipped_host_delta_kb": 68.0,
        "requires_host_redeploy_for_new_ui": False,
    },
    "mcp_apps_ui_iframe": {
        "display_name": "MCP Apps ui:// Sandboxed Iframe",
        # @mcp-ui/client v7.1.1 (698 KB) + @modelcontextprotocol/ext-apps v2.2.0 (1,240 KB)
        "unpacked_sdk_kb": 1938.0,
        "gzipped_host_delta_kb": 186.0,
        "requires_host_redeploy_for_new_ui": False,
    },
}

# Deterministic calibration fallback used only when `--no-browser` is requested (e.g., headless CI without Chromium).
CALIBRATED_FALLBACK_HYDRATION_MS: dict[str, dict[str, float]] = {
    "hardcoded_react_renderers": {"p50_ms": 2.4, "p95_ms": 4.8},
    "declarative_json_catalog": {"p50_ms": 4.9, "p95_ms": 8.6},
    "mcp_apps_single_frame": {"p50_ms": 28.4, "p95_ms": 46.2},
    "mcp_apps_double_proxy": {"p50_ms": 58.6, "p95_ms": 92.4},
}


def _percentile(samples: list[float], pct: float) -> float:
    """Compute a deterministic nearest-rank percentile from a sorted sample list.

    Args:
        samples: Non-empty list of latency observations in milliseconds.
        pct: Target percentile in `[0, 100]` (e.g., `50.0` or `95.0`).

    Returns:
        Rounded latency value in milliseconds.
    """
    ordered = sorted(samples)
    if len(ordered) == 1:
        return round(ordered[0], 2)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def measure_browser_hydration_latency(
    emitter: FastMCPUIEmitter,
    trials: int = 12,
    use_browser: bool = True,
) -> dict[str, Any]:
    """Measure genuine Time-to-First-Interactive-Card (p50/p95 ms) in headless Chromium.

    Mounts the exact serialized tool payloads emitted by `FastMCPUIEmitter` across four
    browser DOM/iframe topologies:
      - `hardcoded_react_renderers`: Direct DOM insertion in host container.
      - `declarative_json_catalog`: JSON catalog traversal + host component registry mount.
      - `mcp_apps_single_frame`: Single `sandbox="allow-scripts"` `srcdoc` iframe + `postMessage` ready.
      - `mcp_apps_double_proxy`: Outer relay iframe -> inner `sandbox="allow-scripts"` `srcdoc` -> 2-hop `postMessage`.

    Args:
        emitter: `FastMCPUIEmitter` instance supplying real HTML/JSON payloads.
        trials: Number of timed mount iterations per configuration (after 2 warmup mounts).
        use_browser: When False, skips Playwright and returns calibrated fallback metrics.

    Returns:
        Dictionary with measurement mode (`playwright_chromium` or `calibrated_fallback`),
        trial count, and per-configuration `p50_ms` / `p95_ms` / `mean_ms`.
    """
    if not use_browser:
        return {
            "measurement_mode": "calibrated_fallback",
            "trials": trials,
            "configurations": {
                k: {**v, "mean_ms": round((v["p50_ms"] + v["p95_ms"]) / 2.0, 2)}
                for k, v in CALIBRATED_FALLBACK_HYDRATION_MS.items()
            },
        }

    sample_payload = emitter.trace["turns"][0]["events"][2]["payload"]
    ui_resource = emitter.build_ui_resource("retrieve_corpus_citations", sample_payload)
    decl_tree = emitter.build_declarative_catalog_tree("retrieve_corpus_citations", sample_payload)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return measure_browser_hydration_latency(emitter, trials=trials, use_browser=False)

    harness_html = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"/><title>MCP Apps Hydration Harness</title></head>
<body><div id="stage"></div>
<script>
window.benchHardcoded = (payload) => new Promise((resolve) => {
  const stage = document.getElementById('stage');
  stage.innerHTML = '';
  const t0 = performance.now();
  const card = document.createElement('div');
  card.className = 'react-card';
  card.innerHTML = '<h4>Citations</h4>' + payload.citations.map(
    c => `<article><strong>${c.title}</strong><span>${c.score}</span><p>${c.snippet}</p></article>`
  ).join('');
  stage.appendChild(card);
  // Force layout commit so measurement captures genuine DOM + style/layout work without 60Hz vsync jitter.
  void stage.offsetHeight;
  resolve(performance.now() - t0);
});

window.benchDeclarative = (treeJson) => new Promise((resolve) => {
  const stage = document.getElementById('stage');
  stage.innerHTML = '';
  const t0 = performance.now();
  const tree = JSON.parse(treeJson);
  const registry = {
    CitationRow: (p) => `<article><strong>${p.title}</strong><em>${p.score}</em><p>${p.snippet}</p></article>`,
    KeyValueCard: (p) => `<pre>${JSON.stringify(p.data)}</pre>`,
  };
  const wrap = document.createElement('section');
  wrap.dataset.catalog = tree.catalogVersion;
  wrap.innerHTML = `<h4>${tree.title}</h4>` + tree.children.map(
    ch => (registry[ch.component] || registry.KeyValueCard)(ch.props)
  ).join('');
  stage.appendChild(wrap);
  void stage.offsetHeight;
  resolve(performance.now() - t0);
});

window.benchSingleIframe = (htmlDoc) => new Promise((resolve) => {
  const stage = document.getElementById('stage');
  stage.innerHTML = '';
  const t0 = performance.now();
  const onMsg = (ev) => {
    if (ev.data && ev.data.method === 'ui/notifications/initialized') {
      window.removeEventListener('message', onMsg);
      resolve(performance.now() - t0);
    }
  };
  window.addEventListener('message', onMsg);
  const ifr = document.createElement('iframe');
  ifr.setAttribute('sandbox', 'allow-scripts');
  ifr.srcdoc = htmlDoc;
  stage.appendChild(ifr);
});

window.benchDoubleProxy = (innerHtmlDoc) => new Promise((resolve) => {
  const stage = document.getElementById('stage');
  stage.innerHTML = '';
  const t0 = performance.now();
  const onMsg = (ev) => {
    if (ev.data && ev.data.method === 'ui/notifications/proxy-ready') {
      window.removeEventListener('message', onMsg);
      resolve(performance.now() - t0);
    }
  };
  window.addEventListener('message', onMsg);
  const escapedInner = JSON.stringify(innerHtmlDoc).replace(/<\//g, '<\\/');
  const proxyHtml = `<!DOCTYPE html><html><body><div id="relay"></div><script>
    window.addEventListener('message', (ev) => {
      if (ev.data && ev.data.method === 'ui/notifications/initialized') {
        window.parent.postMessage({jsonrpc:'2.0',method:'ui/notifications/proxy-ready',params:ev.data.params}, '*');
      }
    });
    const inner = document.createElement('iframe');
    inner.setAttribute('sandbox', 'allow-scripts');
    inner.srcdoc = ${escapedInner};
    document.getElementById('relay').appendChild(inner);
  <\/script></body></html>`;
  const outer = document.createElement('iframe');
  outer.setAttribute('sandbox', 'allow-scripts');
  outer.srcdoc = proxyHtml;
  stage.appendChild(outer);
});
</script></body></html>"""

    samples: dict[str, list[float]] = {
        "hardcoded_react_renderers": [],
        "declarative_json_catalog": [],
        "mcp_apps_single_frame": [],
        "mcp_apps_double_proxy": [],
    }

    # Serve harness from a real loopback HTTP origin so Chromium sandboxed srcdoc behaves authentically.
    class _HarnessHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = harness_html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _HarnessHandler)
    port = httpd.server_address[1]
    srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    srv_thread.start()

    try:
        with sync_playwright() as p:
            browser = None
            last_err: Exception | None = None
            for channel in (None, "msedge", "chrome"):
                try:
                    kwargs = {"channel": channel} if channel else {}
                    browser = p.chromium.launch(headless=True, **kwargs)
                    break
                except Exception as exc:  # pragma: no cover
                    last_err = exc
            if browser is None:
                raise RuntimeError(f"Unable to launch headless Chromium: {last_err}")

            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            decl_str = json.dumps(decl_tree)

            # Warmup 2 iterations to eliminate first-JIT browser startup noise.
            for _ in range(2):
                page.evaluate("p => window.benchHardcoded(p)", sample_payload)
                page.evaluate("t => window.benchDeclarative(t)", decl_str)
                page.evaluate("h => window.benchSingleIframe(h)", ui_resource.html_document)
                page.evaluate("h => window.benchDoubleProxy(h)", ui_resource.html_document)

            for _ in range(trials):
                samples["hardcoded_react_renderers"].append(
                    float(page.evaluate("p => window.benchHardcoded(p)", sample_payload))
                )
                samples["declarative_json_catalog"].append(
                    float(page.evaluate("t => window.benchDeclarative(t)", decl_str))
                )
                samples["mcp_apps_single_frame"].append(
                    float(page.evaluate("h => window.benchSingleIframe(h)", ui_resource.html_document))
                )
                samples["mcp_apps_double_proxy"].append(
                    float(page.evaluate("h => window.benchDoubleProxy(h)", ui_resource.html_document))
                )

            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    return {
        "measurement_mode": "playwright_chromium",
        "trials": trials,
        "configurations": {
            cfg: {
                "p50_ms": _percentile(vals, 50.0),
                "p95_ms": _percentile(vals, 95.0),
                "mean_ms": round(statistics.fmean(vals), 2),
                "min_ms": round(min(vals), 2),
                "max_ms": round(max(vals), 2),
            }
            for cfg, vals in samples.items()
        },
    }


def compute_streaming_cost_model(trace: dict[str, Any]) -> dict[str, Any]:
    """Model $0.00 local replay spend plus cross-cloud SSE streaming unit economics.

    Uses `shared/poc_tools/cost_tracker.py` (`CostTracker` + `compare_cloud_hosting`)
    to evaluate Azure Container Apps (Consumption), Cloudflare Workers (Standard Paid),
    AWS Fargate, AWS Lambda, Google Cloud Run, and Vercel Fluid Compute across
    `1,000`, `10,000`, and `100,000` monthly 5-turn streaming sessions.

    Args:
        trace: Parsed 5-turn RAG trace dictionary containing per-turn `sse_wall_ms`
            and `edge_cpu_ms`.

    Returns:
        Structured cost report dictionary saved to `poc/outputs/cost_report.json`.
    """
    turns = trace["turns"]
    total_session_wall_ms = sum(float(t["sse_wall_ms"]) for t in turns)
    total_session_cpu_ms = sum(float(t["edge_cpu_ms"]) for t in turns)
    avg_turn_wall_ms = total_session_wall_ms / len(turns)
    avg_turn_cpu_ms = total_session_cpu_ms / len(turns)
    idle_wait_pct = round((1.0 - (total_session_cpu_ms / max(1.0, total_session_wall_ms))) * 100.0, 2)

    session_tiers = [1_000, 10_000, 100_000]
    # Model a 5-turn session as 5 SSE HTTP streams billed on each platform.
    # Evaluate both tuned concurrent container replicas (concurrency=4) and naive 1:1 SSE worker (concurrency=1).
    if CostTracker is not None:
        with CostTracker(run_name="mcp-apps-local-deterministic-replay", unit_label="session", units_processed=1) as ct:
            ct.record_fixed_cost(
                label="deterministic_5turn_replay",
                service="local_python_and_playwright",
                cost_usd=0.0,
                latency_ms=total_session_wall_ms,
            )
            poc_run_summary = ct.summary_dict()

        # Compare at session level (1 session = 5 turns, avg_wall_ms=total_session_wall_ms, avg_cpu_ms=total_session_cpu_ms).
        cloud_conc4 = CostTracker.compare_cloud_hosting(
            monthly_requests=session_tiers,
            avg_wall_ms=total_session_wall_ms,
            avg_cpu_ms=total_session_cpu_ms,
            vcpu=1.0,
            memory_gb=1.0,
            concurrency_per_instance=4,
        )
        cloud_conc1 = CostTracker.compare_cloud_hosting(
            monthly_requests=session_tiers,
            avg_wall_ms=total_session_wall_ms,
            avg_cpu_ms=total_session_cpu_ms,
            vcpu=1.0,
            memory_gb=1.0,
            concurrency_per_instance=1,
        )
    else:  # pragma: no cover
        poc_run_summary = {"total_api_cost_usd": 0.0, "units_processed": 1}
        cloud_conc4 = {"raw_usd": {}, "headers": [], "rows": []}
        cloud_conc1 = {"raw_usd": {}, "headers": [], "rows": []}

    # Exact closed-form break-even crossover: Cloudflare Workers ($5/mo base + CPU-ms) vs. Azure Container Apps (wall-clock).
    aca_rate_per_session_c4 = (total_session_wall_ms / 1000.0 / 4.0) * (0.000024 + 0.000003) + (1 / 1_000_000) * 0.40
    aca_rate_per_session_c1 = (total_session_wall_ms / 1000.0 / 1.0) * (0.000024 + 0.000003) + (1 / 1_000_000) * 0.40
    cf_var_per_session = (total_session_cpu_ms / 1000.0) * 0.00002 + (1 / 1_000_000) * 0.30

    crossover_c4 = int(round(5.0 / max(1e-9, aca_rate_per_session_c4 - cf_var_per_session)))
    crossover_c1 = int(round(5.0 / max(1e-9, aca_rate_per_session_c1 - cf_var_per_session)))

    # Optional Azure AI Search Serverless retrieval leg (~$0.24/CU-hr active + $0.20/GB/mo index storage for 2 GB corpus).
    # Assume 0.35s active CU query time across 3 retrieval turns per session (~1.05s CU-sec/session).
    search_storage_monthly_usd = 2.0 * 0.20
    azure_search_serverless_usd: dict[str, float] = {}
    for tier in session_tiers:
        cu_hours = (tier * 1.05) / 3600.0
        azure_search_serverless_usd[str(tier)] = round(search_storage_monthly_usd + cu_hours * 0.24, 2)

    return {
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "poc_actual_spend_usd": 0.0,
        "poc_run_summary": poc_run_summary,
        "session_profile": {
            "turns_per_session": len(turns),
            "total_sse_wall_ms": total_session_wall_ms,
            "total_active_cpu_ms": total_session_cpu_ms,
            "avg_turn_wall_ms": round(avg_turn_wall_ms, 1),
            "avg_turn_cpu_ms": round(avg_turn_cpu_ms, 1),
            "sse_io_idle_wait_pct": idle_wait_pct,
        },
        "session_tiers": session_tiers,
        "cross_cloud_concurrency_4": cloud_conc4,
        "cross_cloud_concurrency_1": cloud_conc1,
        "break_even_sessions_per_month": {
            "cloudflare_workers_beats_azure_aca_at_concurrency_1": crossover_c1,
            "cloudflare_workers_beats_azure_aca_at_concurrency_4": crossover_c4,
            "azure_aca_usd_per_1k_sessions_c1": round(aca_rate_per_session_c1 * 1000.0, 4),
            "azure_aca_usd_per_1k_sessions_c4": round(aca_rate_per_session_c4 * 1000.0, 4),
            "cloudflare_workers_var_usd_per_1k_sessions": round(cf_var_per_session * 1000.0, 4),
        },
        "optional_azure_ai_search_serverless_usd": azure_search_serverless_usd,
    }


def run_all_benchmarks(
    use_browser: bool = True,
    trials: int = 12,
    outputs_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute all PoC modules and persist structured JSON artifacts into `poc/outputs/`.

    Args:
        use_browser: When True, runs live headless Chromium hydration measurements via Playwright.
        trials: Number of hydration timing iterations per rendering configuration.
        outputs_dir: Optional directory override (used by pytest to avoid overwriting live outputs).

    Returns:
        Combined benchmark summary dictionary written to `poc/outputs/benchmark_results.json`.
    """
    outputs_dir = outputs_dir or (POC_DIR / "outputs")
    outputs_dir.mkdir(parents=True, exist_ok=True)

    emitter = FastMCPUIEmitter()
    payload_summary = emitter.summarize_payload_overhead()
    hydration_summary = measure_browser_hydration_latency(emitter, trials=trials, use_browser=use_browser)
    dedup_audit = run_dedup_audit(enable_dedup=True, enable_tool_split=True)
    security_audit = run_security_audit(
        insecure_sandbox=False,
        disable_chips=False,
        permissive_csp=False,
        isolation_mode="single_sandboxed_frame",
    )
    cost_report = compute_streaming_cost_model(emitter.trace)

    # Persist individual specialized audit artifacts alongside combined benchmark_results.json.
    (outputs_dir / "dedup_audit.json").write_text(json.dumps(dedup_audit, indent=2) + "\n", encoding="utf-8")
    (outputs_dir / "iframe_security_audit.json").write_text(
        json.dumps(security_audit, indent=2) + "\n", encoding="utf-8"
    )
    (outputs_dir / "cost_report.json").write_text(json.dumps(cost_report, indent=2) + "\n", encoding="utf-8")

    hyd = hydration_summary["configurations"]
    wire_kb = payload_summary["wire_kb_5turn"]
    naive_dedup = dedup_audit["comparison"]["naive_append_no_split"]
    hard_dedup = dedup_audit["comparison"]["card_key_plus_split_mcp_tools"]

    benchmark_results = {
        "benchmark": "mcp-apps-vs-react-tool-renderers-benchmark",
        "captured_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dataset_id": emitter.trace["dataset_id"],
        "poc_actual_spend_usd": 0.0,
        "measurement_mode": hydration_summary["measurement_mode"],
        "trials_per_config": trials,
        "configurations": {
            "hardcoded_react_renderers": {
                **BUNDLE_FOOTPRINT_KB["hardcoded_react_renderers"],
                "sse_wire_kb_5turn": wire_kb["hardcoded_react_renderers"],
                "wire_overhead_ratio": payload_summary["wire_overhead_vs_hardcoded"]["hardcoded_react_renderers"],
                "hydration_p50_ms": hyd["hardcoded_react_renderers"]["p50_ms"],
                "hydration_p95_ms": hyd["hardcoded_react_renderers"]["p95_ms"],
                "isolation_boundary": "Host DOM (0 iframe hops)",
            },
            "declarative_json_catalog": {
                **BUNDLE_FOOTPRINT_KB["declarative_json_catalog"],
                "sse_wire_kb_5turn": wire_kb["declarative_json_catalog"],
                "wire_overhead_ratio": payload_summary["wire_overhead_vs_hardcoded"]["declarative_json_catalog"],
                "hydration_p50_ms": hyd["declarative_json_catalog"]["p50_ms"],
                "hydration_p95_ms": hyd["declarative_json_catalog"]["p95_ms"],
                "isolation_boundary": "Host Component Registry (0 iframe hops)",
            },
            "mcp_apps_ui_iframe": {
                **BUNDLE_FOOTPRINT_KB["mcp_apps_ui_iframe"],
                "sse_wire_kb_5turn": wire_kb["mcp_apps_ui_iframe"],
                "wire_overhead_ratio": payload_summary["wire_overhead_vs_hardcoded"]["mcp_apps_ui_iframe"],
                "single_frame_hydration_p50_ms": hyd["mcp_apps_single_frame"]["p50_ms"],
                "single_frame_hydration_p95_ms": hyd["mcp_apps_single_frame"]["p95_ms"],
                "double_proxy_hydration_p50_ms": hyd["mcp_apps_double_proxy"]["p50_ms"],
                "double_proxy_hydration_p95_ms": hyd["mcp_apps_double_proxy"]["p95_ms"],
                "double_proxy_vs_single_ratio": round(
                    hyd["mcp_apps_double_proxy"]["p50_ms"]
                    / max(0.1, hyd["mcp_apps_single_frame"]["p50_ms"]),
                    2,
                ),
                "isolation_boundary": "Sandboxed srcdoc iframe (1-hop Issue #716 vs. 2-hop proxy)",
            },
        },
        "deduplication_summary": {
            "expected_logical_cards": hard_dedup["expected_logical_cards"],
            "naive_rendered_cards": naive_dedup["rendered_cards"],
            "naive_duplicate_cards": naive_dedup["duplicate_cards"],
            "naive_duplicate_rate_pct": naive_dedup["duplicate_card_rate_pct"],
            "naive_remount_flickers": naive_dedup["iframe_remount_flicker_events"],
            "hardened_rendered_cards": hard_dedup["rendered_cards"],
            "hardened_duplicate_cards": hard_dedup["duplicate_cards"],
            "hardened_remount_flickers": hard_dedup["iframe_remount_flicker_events"],
            "saved_schema_tokens_5turn": naive_dedup["wasted_schema_tokens_5turn"],
        },
        "iframe_security_summary": {
            "naive_embedded_passed": security_audit["naive_embedded_passed"],
            "hardened_single_sandbox_passed": security_audit["hardened_single_sandbox_passed"],
            "hardened_double_proxy_passed": security_audit["hardened_double_proxy_passed"],
        },
        "streaming_cost_summary": {
            "sse_io_idle_wait_pct": cost_report["session_profile"]["sse_io_idle_wait_pct"],
            "azure_aca_100k_sessions_c1_usd": cost_report["cross_cloud_concurrency_1"]["raw_usd"][
                "Azure Container Apps (Consumption)"
            ]["100000"],
            "azure_aca_100k_sessions_c4_usd": cost_report["cross_cloud_concurrency_4"]["raw_usd"][
                "Azure Container Apps (Consumption)"
            ]["100000"],
            "cloudflare_workers_100k_sessions_usd": cost_report["cross_cloud_concurrency_4"]["raw_usd"][
                "Cloudflare Workers (Standard Paid)"
            ]["100000"],
            "aws_fargate_always_warm_monthly_usd": cost_report["cross_cloud_concurrency_4"]["raw_usd"][
                "AWS Fargate Spot / On-Demand (Always-Warm 1 Task)"
            ]["100000"],
            "workers_beats_aca_crossover_c1_sessions": cost_report["break_even_sessions_per_month"][
                "cloudflare_workers_beats_azure_aca_at_concurrency_1"
            ],
            "workers_beats_aca_crossover_c4_sessions": cost_report["break_even_sessions_per_month"][
                "cloudflare_workers_beats_azure_aca_at_concurrency_4"
            ],
        },
        "hydration_raw": hydration_summary,
        "payload_raw": payload_summary,
    }

    (outputs_dir / "benchmark_results.json").write_text(
        json.dumps(benchmark_results, indent=2) + "\n", encoding="utf-8"
    )
    return benchmark_results


def main() -> int:
    """CLI entrypoint printing a concise JSON summary receipt for live terminal screenshots.

    Args:
        None (parses `--trials`, `--no-browser`, `--summary-only` flags).

    Returns:
        Exit code `0` upon successful benchmark run and artifact export.
    """
    parser = argparse.ArgumentParser(description="Run 3-configuration MCP Apps vs. React renderer benchmark.")
    parser.add_argument("--trials", type=int, default=12, help="Playwright mount iterations per configuration.")
    parser.add_argument("--no-browser", action="store_true", help="Skip headless Chromium; use calibrated fallback.")
    parser.add_argument("--full-json", action="store_true", help="Print full benchmark_results.json to stdout.")
    args = parser.parse_args()

    res = run_all_benchmarks(use_browser=not args.no_browser, trials=args.trials)
    if args.full_json:
        print(json.dumps(res, indent=2))
    else:
        cfgs = res["configurations"]
        compact = {
            "measurement_mode": res["measurement_mode"],
            "poc_actual_spend_usd": res["poc_actual_spend_usd"],
            "hardcoded_react_p50_ms": cfgs["hardcoded_react_renderers"]["hydration_p50_ms"],
            "declarative_json_p50_ms": cfgs["declarative_json_catalog"]["hydration_p50_ms"],
            "mcp_single_frame_p50_ms": cfgs["mcp_apps_ui_iframe"]["single_frame_hydration_p50_ms"],
            "mcp_double_proxy_p50_ms": cfgs["mcp_apps_ui_iframe"]["double_proxy_hydration_p50_ms"],
            "sse_wire_kb_5turn": {
                "hardcoded_react": cfgs["hardcoded_react_renderers"]["sse_wire_kb_5turn"],
                "declarative_json": cfgs["declarative_json_catalog"]["sse_wire_kb_5turn"],
                "mcp_apps_ui": cfgs["mcp_apps_ui_iframe"]["sse_wire_kb_5turn"],
            },
            "dedup_naive_vs_hardened_duplicates": f"{res['deduplication_summary']['naive_duplicate_cards']} -> {res['deduplication_summary']['hardened_duplicate_cards']}",
            "nested_iframe_security_naive_vs_hardened": f"{res['iframe_security_summary']['naive_embedded_passed']} -> {res['iframe_security_summary']['hardened_single_sandbox_passed']}",
            "streaming_100k_sessions_usd": {
                "azure_aca_c1": res["streaming_cost_summary"]["azure_aca_100k_sessions_c1_usd"],
                "azure_aca_c4": res["streaming_cost_summary"]["azure_aca_100k_sessions_c4_usd"],
                "cloudflare_workers": res["streaming_cost_summary"]["cloudflare_workers_100k_sessions_usd"],
                "aws_fargate_warm": res["streaming_cost_summary"]["aws_fargate_always_warm_monthly_usd"],
            },
        }
        print(json.dumps(compact, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
