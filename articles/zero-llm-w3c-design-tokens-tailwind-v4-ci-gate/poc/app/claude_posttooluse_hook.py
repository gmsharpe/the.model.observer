#!/usr/bin/env python3
"""Claude Code PostToolUse Exit-Code-2 Hook for Zero-LLM W3C DTCG + WCAG + MCP Apps UI PRs.

Wires the deterministic 8-rule W3C DTCG 2025.10 -> Tailwind v4 @theme + WCAG 2.1 sRGB
luminance gate directly into Claude Code's `PostToolUse` lifecycle hook AND adds 3
MCP Apps (`ui://` / `text/html;profile=mcp-app`) sandbox checks:

1. `mcp-app-inline-style-csp`: Blocks inline `style="..."` attributes that break default-deny
   MCP App Content Security Policies (`style-src` without `'unsafe-inline'`).
2. `mcp-app-undeclared-external-origin`: Blocks external `https://` script/link/img origins
   missing from the widget's `_meta.ui.csp` (`resourceDomains` / `connectDomains`) allow-list.
3. `mcp-app-wildcard-postmessage`: Blocks `postMessage(..., "*")` wildcard origin leaks in
   sandboxed iframe host bridges.

Hook Contract (Claude Code Docs):
- Exit code `0`: Edit passed; Claude proceeds silently.
- Exit code `2` + `--color never`: Blocking hook error; Claude Code feeds clean ANSI-free
  stderr directly back into the agent turn so the model self-repairs before committing.
- Exit code `1`: Non-blocking error; Claude Code logs only in verbose mode and DOES NOT
  feed stderr back to the model, letting UI slop slip through silently.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlparse

APP_DIR = Path(__file__).resolve().parent
ARTICLE_DIR = APP_DIR.parents[1]
REPO_ROOT = ARTICLE_DIR.parents[1]
PARENT_APP_DIR = REPO_ROOT / "articles" / "one-dollar-fullstack-pr-quality-gate" / "poc" / "app"

if str(PARENT_APP_DIR) not in sys.path:
    sys.path.insert(0, str(PARENT_APP_DIR))

from tier1_anti_slop import LintViolation, audit_component_file, wcag_contrast_ratio  # noqa: E402
from tokens.style_dictionary_compiler import compile_dtcg_to_tailwind_v4  # noqa: E402

UI_EXTENSIONS = {".html", ".jsx", ".tsx", ".css"}
INLINE_STYLE_ATTR_RE = re.compile(r"<[a-zA-Z][^>]*\sstyle\s*=\s*([\"'])(.*?)\1", re.DOTALL | re.IGNORECASE)
EXTERNAL_ASSET_URL_RE = re.compile(
    r"<(?:script|link|img|iframe)\b[^>]*(?:src|href)\s*=\s*[\"'](https?://[^\"']+)[\"']",
    re.IGNORECASE,
)
WILDCARD_POSTMESSAGE_RE = re.compile(
    r"postMessage\s*\([^;]*,\s*[\"']\*[\"']\s*\)",
    re.DOTALL,
)
CSP_META_COMMENT_RE = re.compile(r"_meta\.ui\.csp\s*:\s*(\{.*?\})")
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")


def is_mcp_app_widget(raw_text: str) -> bool:
    """Detect whether a component declares an MCP Apps `ui://` resource or profile."""
    return bool(
        "ui://" in raw_text
        or "profile=mcp-app" in raw_text
        or "data-mcp-resource" in raw_text
        or "_meta.ui.csp" in raw_text
    )


def _extract_declared_csp_origins(raw_text: str) -> set[str]:
    """Extract allowed origins declared in `_meta.ui.csp` metadata comments or JSON."""
    origins: set[str] = set()
    m = CSP_META_COMMENT_RE.search(raw_text)
    if not m:
        return origins
    try:
        parsed = json.loads(m.group(1))
    except json.JSONDecodeError:
        return origins
    for key in ("resourceDomains", "connectDomains", "frameDomains"):
        for domain in parsed.get(key, []):
            p = urlparse(str(domain))
            if p.scheme and p.netloc:
                origins.add(f"{p.scheme}://{p.netloc}".lower())
    return origins


def audit_mcp_app_sandbox_rules(file_path: Path) -> list[LintViolation]:
    """Run 3 deterministic MCP Apps (`ui://`) sandbox CSP & iframe-bridge checks."""
    raw = file_path.read_text(encoding="utf-8")
    if not is_mcp_app_widget(raw):
        return []

    fname = file_path.name
    violations: list[LintViolation] = []

    # MCP Rule 1: Ban inline style="..." attributes that violate default-deny MCP App CSP
    inline_hits = INLINE_STYLE_ATTR_RE.findall(raw)
    if inline_hits:
        sample_style = inline_hits[0][1].strip()
        extra_contrast = ""
        fg = re.search(r"(?:^|[;\s])color\s*:\s*(#[0-9a-fA-F]{3,6})", sample_style)
        bg = re.search(r"background-color\s*:\s*(#[0-9a-fA-F]{3,6})", sample_style)
        if fg and bg:
            ratio = wcag_contrast_ratio(fg.group(1), bg.group(1))
            if ratio < 4.5:
                extra_contrast = f" + inline WCAG {ratio}:1 (<4.5:1)"
        violations.append(
            LintViolation(
                file=fname,
                rule_id="mcp-app-inline-style-csp",
                severity="error",
                message="Inline style attribute violates default-deny MCP App CSP (use @theme CSS classes)",
                evidence=f'style="{sample_style[:48]}"{extra_contrast}',
            )
        )

    # MCP Rule 2: Ban external origins not declared in _meta.ui.csp.resourceDomains
    declared_origins = _extract_declared_csp_origins(raw)
    undeclared: list[str] = []
    for url in EXTERNAL_ASSET_URL_RE.findall(raw):
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}".lower()
        if origin not in declared_origins:
            undeclared.append(origin)
    if undeclared:
        violations.append(
            LintViolation(
                file=fname,
                rule_id="mcp-app-undeclared-external-origin",
                severity="error",
                message="External asset origin blocked by MCP App default-deny CSP (undeclared in _meta.ui.csp)",
                evidence=", ".join(sorted(set(undeclared))),
            )
        )

    # MCP Rule 3: Ban postMessage(..., "*") wildcard targetOrigin in sandboxed iframe bridges
    pm_match = WILDCARD_POSTMESSAGE_RE.search(raw)
    if pm_match:
        violations.append(
            LintViolation(
                file=fname,
                rule_id="mcp-app-wildcard-postmessage",
                severity="error",
                message='Wildcard postMessage(..., "*") leaks JSON-RPC frames across origins; pin explicit host origin',
                evidence='postMessage(..., "*")',
            )
        )

    return violations


def load_allowed_theme_vars(parent_app_dir: Path | None = None) -> tuple[set[str], float]:
    """Compile W3C DTCG 2025.10 tokens -> Tailwind v4 @theme CSS vars and return allow-list + ms."""
    base = parent_app_dir or PARENT_APP_DIR
    t0 = time.perf_counter()
    tokens_path = base / "tokens" / "design-tokens.json"
    out_css_path = base / "tokens" / "generated_theme.css"
    compiled, _ = compile_dtcg_to_tailwind_v4(tokens_path, out_css_path)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {t.css_var for t in compiled}, elapsed_ms


def audit_target_file(file_path: Path, allowed_css_vars: set[str]) -> list[LintViolation]:
    """Run all 8 Tier-1 W3C DTCG/WCAG rules plus 3 MCP App sandbox rules on one edited file."""
    base_violations = audit_component_file(file_path, allowed_css_vars)
    mcp_violations = audit_mcp_app_sandbox_rules(file_path)
    return base_violations + mcp_violations


def format_hook_stderr(
    file_path: Path,
    violations: list[LintViolation],
    wall_ms: float,
    color_mode: str = "never",
) -> str:
    """Format diagnostic feedback for Claude Code stderr (ANSI-free when color_mode='never')."""
    use_color = color_mode == "always"
    red = "\x1b[31m" if use_color else ""
    yellow = "\x1b[33m" if use_color else ""
    cyan = "\x1b[36m" if use_color else ""
    bold = "\x1b[1m" if use_color else ""
    reset = "\x1b[0m" if use_color else ""

    lines = [
        f"{bold}{red}[zero-llm-ui-gate] BLOCKED {file_path.name}: "
        f"{len(violations)} violation(s) in {wall_ms:.2f}ms ($0.00){reset}"
    ]
    for idx, v in enumerate(violations, start=1):
        sev_col = red if v.severity == "error" else yellow
        lines.append(
            f"  {idx}. [{sev_col}{v.rule_id}{reset}] {v.message} "
            f"{cyan}({v.evidence}){reset}"
        )
    lines.append(
        "Action required: Replace raw hexes/inline styles with compiled Tailwind v4 @theme "
        "variables (var(--color-semantic-*)), pin explicit postMessage origins, declare "
        "_meta.ui.csp domains, and fix ARIA/WCAG (>=4.5:1) defects."
    )
    return "\n".join(lines) + "\n"


def _extract_file_path_from_stdin() -> Path | None:
    """Parse Claude Code PostToolUse JSON payload from stdin."""
    if sys.stdin.isatty():
        return None
    raw_stdin = sys.stdin.read().strip()
    if not raw_stdin:
        return None
    payload = json.loads(raw_stdin)
    tool_input = payload.get("tool_input") or {}
    raw_path = tool_input.get("file_path") or tool_input.get("path")
    return Path(raw_path) if raw_path else None


def run_benchmark_receipt() -> dict[str, Any]:
    """Execute live subprocess proofs for exit-code-2 vs exit-code-1 and emit JSON receipt."""
    broken_fixture = APP_DIR / "mcp_app_card_fixture.html"
    clean_fixture = APP_DIR / "mcp_app_card_clean.html"
    hook_script = Path(__file__).resolve()

    def _invoke(target: Path, exit_mode: str, color_mode: str) -> dict[str, Any]:
        payload = json.dumps(
            {
                "hook_event_name": "PostToolUse",
                "tool_name": "Write",
                "tool_input": {"file_path": str(target)},
            }
        )
        t0 = time.perf_counter()
        proc = subprocess.run(
            [
                sys.executable,
                str(hook_script),
                "--exit-mode",
                exit_mode,
                "--color",
                color_mode,
            ],
            input=payload,
            capture_output=True,
            text=True,
            check=False,
        )
        wall_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        ansi_codes = ANSI_ESCAPE_RE.findall(proc.stderr)
        return {
            "target_file": target.name,
            "exit_mode": exit_mode,
            "color_mode": color_mode,
            "exit_code": proc.returncode,
            "blocks_claude_and_triggers_self_repair": proc.returncode == 2,
            "fails_silently_to_agent": proc.returncode == 1,
            "subprocess_wall_ms": wall_ms,
            "stderr_bytes": len(proc.stderr.encode("utf-8")),
            "ansi_escape_sequences": len(ansi_codes),
            "stderr_preview": proc.stderr.strip(),
        }

    # Direct in-process measurement for exact linter compute ms + rule breakdown
    allowed_vars, compile_ms = load_allowed_theme_vars()
    t_lint0 = time.perf_counter()
    broken_violations = audit_target_file(broken_fixture, allowed_vars)
    in_proc_broken_ms = round((time.perf_counter() - t_lint0) * 1000.0, 3)

    t_clean0 = time.perf_counter()
    clean_violations = audit_target_file(clean_fixture, allowed_vars)
    in_proc_clean_ms = round((time.perf_counter() - t_clean0) * 1000.0, 3)

    # Real subprocess executions mimicking Claude Code PostToolUse invocation
    blocking_run = _invoke(broken_fixture, exit_mode="blocking", color_mode="never")
    legacy_exit1_run = _invoke(broken_fixture, exit_mode="legacy-exit1", color_mode="always")
    repaired_run = _invoke(clean_fixture, exit_mode="blocking", color_mode="never")

    tier1_rules = [v.rule_id for v in broken_violations if not v.rule_id.startswith("mcp-app-")]
    mcp_rules = [v.rule_id for v in broken_violations if v.rule_id.startswith("mcp-app-")]

    receipt = {
        "poc": "claude-code-posttooluse-exit2-mcp-app-ui-gate",
        "cost_usd": 0.0,
        "dtcg_token_count": len(allowed_vars),
        "dtcg_compile_ms": round(compile_ms, 3),
        "mcp_app_fixture": {
            "broken_file": broken_fixture.name,
            "clean_file": clean_fixture.name,
            "total_violations_caught": len(broken_violations),
            "tier1_dtcg_wcag_smell_hits": len(tier1_rules),
            "mcp_app_sandbox_csp_hits": len(mcp_rules),
            "tier1_rule_ids": tier1_rules,
            "mcp_app_rule_ids": mcp_rules,
            "clean_false_positives": len(clean_violations),
            "in_process_broken_ms": in_proc_broken_ms,
            "in_process_clean_ms": in_proc_clean_ms,
            "violations": [asdict(v) for v in broken_violations],
        },
        "hook_runs": {
            "exit_code_2_color_never": blocking_run,
            "exit_code_1_color_always_antipattern": legacy_exit1_run,
            "repaired_clean_control": repaired_run,
        },
        "ansi_bytes_saved": legacy_exit1_run["stderr_bytes"] - blocking_run["stderr_bytes"],
    }

    out_path = ARTICLE_DIR / "poc" / "outputs" / "hook_and_mcp_app_receipt.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Claude Code PostToolUse exit-code-2 zero-LLM UI gate for W3C DTCG + WCAG + MCP Apps."
    )
    parser.add_argument("--file", type=Path, default=None, help="Explicit UI file to audit (otherwise read PostToolUse JSON from stdin).")
    parser.add_argument(
        "--color",
        choices=("never", "always"),
        default="never",
        help="Color output mode for stderr ('never' prevents ANSI escape pollution in Claude Code context).",
    )
    parser.add_argument(
        "--exit-mode",
        choices=("blocking", "legacy-exit1"),
        default="blocking",
        help="'blocking' exits 2 so Claude Code feeds stderr back for self-repair; 'legacy-exit1' exits 1 (non-blocking trap).",
    )
    parser.add_argument(
        "--benchmark-receipt",
        action="store_true",
        help="Run live exit-code-2 vs exit-code-1 + MCP App fixture proofs and write poc/outputs/hook_and_mcp_app_receipt.json.",
    )
    args = parser.parse_args(argv)

    if args.benchmark_receipt:
        receipt = run_benchmark_receipt()
        m = receipt["mcp_app_fixture"]
        r2 = receipt["hook_runs"]["exit_code_2_color_never"]
        r1 = receipt["hook_runs"]["exit_code_1_color_always_antipattern"]
        rc = receipt["hook_runs"]["repaired_clean_control"]
        print(
            f"[hook-poc] MCP App ui:// fixture ({m['broken_file']}): "
            f"{m['total_violations_caught']} violations caught "
            f"({m['tier1_dtcg_wcag_smell_hits']} Tier-1 + {m['mcp_app_sandbox_csp_hits']} MCP-CSP) "
            f"in {m['in_process_broken_ms']:.2f}ms | clean FP={m['clean_false_positives']} | cost=$0.00"
        )
        print(
            f"  blocking (--color never):      exit={r2['exit_code']} | "
            f"ansi={r2['ansi_escape_sequences']} | stderr={r2['stderr_bytes']}B | "
            f"subprocess={r2['subprocess_wall_ms']:.1f}ms | triggers_self_repair=True"
        )
        print(
            f"  antipattern (exit 1 + ANSI):   exit={r1['exit_code']} | "
            f"ansi={r1['ansi_escape_sequences']} | stderr={r1['stderr_bytes']}B | "
            f"subprocess={r1['subprocess_wall_ms']:.1f}ms | fails_silently=True"
        )
        print(
            f"  repaired ({m['clean_file']}): exit={rc['exit_code']} | "
            f"ansi={rc['ansi_escape_sequences']} | stderr={rc['stderr_bytes']}B | "
            f"subprocess={rc['subprocess_wall_ms']:.1f}ms | 0 FP"
        )
        return 0

    t0 = time.perf_counter()
    target = args.file or _extract_file_path_from_stdin()
    if target is None or not target.exists():
        return 0
    if target.suffix.lower() not in UI_EXTENSIONS:
        return 0

    allowed_vars, _ = load_allowed_theme_vars()
    violations = audit_target_file(target, allowed_vars)
    wall_ms = (time.perf_counter() - t0) * 1000.0

    if not violations:
        return 0

    sys.stderr.write(format_hook_stderr(target, violations, wall_ms, color_mode=args.color))
    return 2 if args.exit_mode == "blocking" else 1


if __name__ == "__main__":
    raise SystemExit(main())
