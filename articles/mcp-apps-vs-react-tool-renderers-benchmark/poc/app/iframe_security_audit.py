#!/usr/bin/env python3
"""Nested SaaS / LTI 1.3 LMS iframe CSP, sandbox, and CHIPS cookie policy auditor.

Verifies the 6 security and runtime boundary invariants required when an MCP Apps
chat host is itself embedded inside a third-party enterprise SaaS or LTI 1.3 LMS iframe:
  parent-lms.example -> chat-host.example -> ui:// widget frame (single vs. double proxy).

Supports Break-It-On-Purpose CLI flags (`--insecure-sandbox`, `--disable-chips`,
`--permissive-csp`, `--isolation-mode double_sandboxed_proxy`) so readers can trigger
and inspect real policy failures deterministically at $0.00.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Any

DEFAULT_OUTPUT_PATH = Path(__file__).resolve().parents[1] / "outputs" / "iframe_security_audit.json"


@dataclass(frozen=True)
class EmbedSecurityPosture:
    """Declarative configuration representing a host's nested iframe security headers and sandbox flags.

    Models the exact HTTP response headers (`Set-Cookie`, `Content-Security-Policy`),
    iframe `sandbox` tokens, and `_meta.ui.csp` egress allowlist evaluated by modern browsers.
    """

    name: str
    isolation_mode: str  # "single_sandboxed_frame" | "double_sandboxed_proxy"
    parent_origin: str
    chat_host_origin: str
    sandbox_tokens: list[str]
    set_cookie_header: str
    host_csp_frame_ancestors: list[str]
    meta_ui_csp_connect_domains: list[str]
    postmessage_origin_checked: bool
    uses_same_origin_srcdoc: bool


@dataclass(frozen=True)
class PolicyCheckResult:
    """Result of a single deterministic browser security invariant check."""

    check_id: str
    control_name: str
    passed: bool
    severity: str
    failure_reason: str


def build_default_postures() -> dict[str, EmbedSecurityPosture]:
    """Construct the three benchmarked embedded-host security postures.

    Args:
        None.

    Returns:
        Mapping of posture slug (`naive_embedded_default`, `hardened_single_sandbox`,
        `hardened_double_proxy`) to `EmbedSecurityPosture`.
    """
    return {
        "naive_embedded_default": EmbedSecurityPosture(
            name="Naive Embedded Default (Unpartitioned Cookie + Same-Origin srcdoc)",
            isolation_mode="single_sandboxed_frame",
            parent_origin="https://lms-portal.example",
            chat_host_origin="https://ai-chat.example",
            # Anti-pattern: allow-scripts + allow-same-origin on same-origin srcdoc allows sandbox escape.
            sandbox_tokens=["allow-scripts", "allow-same-origin"],
            # Anti-pattern: lacks Secure; Partitioned (CHIPS), dropped silently by third-party cookie blocking.
            set_cookie_header="sid=tok_demo; HttpOnly; SameSite=Lax",
            # Anti-pattern: blocks embedding inside the SaaS/LMS parent origin.
            host_csp_frame_ancestors=["'self'"],
            # Anti-pattern: wildcard egress violates default-deny _meta.ui.csp.
            meta_ui_csp_connect_domains=["*"],
            postmessage_origin_checked=False,
            uses_same_origin_srcdoc=True,
        ),
        "hardened_single_sandbox": EmbedSecurityPosture(
            name="Hardened Single-Sandboxed Frame (Issue #716 + CHIPS + _meta.ui.csp)",
            isolation_mode="single_sandboxed_frame",
            parent_origin="https://lms-portal.example",
            chat_host_origin="https://ai-chat.example",
            # Strict opaque origin: scripts run, but host cookies/DOM/localStorage are unreachable.
            sandbox_tokens=["allow-scripts"],
            set_cookie_header="sid=tok_demo; HttpOnly; Secure; SameSite=None; Partitioned; Path=/",
            host_csp_frame_ancestors=["'self'", "https://lms-portal.example"],
            meta_ui_csp_connect_domains=["https://api.rag-studio.example"],
            postmessage_origin_checked=True,
            uses_same_origin_srcdoc=True,
        ),
        "hardened_double_proxy": EmbedSecurityPosture(
            name="Hardened Double-Sandboxed Proxy (Separate Relay Origin + CHIPS)",
            isolation_mode="double_sandboxed_proxy",
            parent_origin="https://lms-portal.example",
            chat_host_origin="https://ai-chat.example",
            # Outer proxy is a distinct origin, so inner widget has strong origin separation.
            sandbox_tokens=["allow-scripts"],
            set_cookie_header="sid=tok_demo; HttpOnly; Secure; SameSite=None; Partitioned; Path=/",
            host_csp_frame_ancestors=["'self'", "https://lms-portal.example"],
            meta_ui_csp_connect_domains=["https://api.rag-studio.example"],
            postmessage_origin_checked=True,
            uses_same_origin_srcdoc=False,
        ),
    }


def evaluate_core_iframe_controls(posture: EmbedSecurityPosture) -> list[PolicyCheckResult]:
    """Audit CHIPS cookies, frame-ancestors, srcdoc sandbox escape, and _meta.ui.csp.

    Args:
        posture: Declarative host headers, iframe sandbox tokens, and CSP allowlists.

    Returns:
        Ordered list of `PolicyCheckResult` objects for controls IFR-01 through IFR-04.
    """
    cookie_lower = posture.set_cookie_header.lower()
    tokens = set(posture.sandbox_tokens)

    # IFR-01: CHIPS Partitioned cookie survival inside third-party SaaS/LMS iframes.
    chips_ok = all(attr in cookie_lower for attr in ("samesite=none", "secure", "partitioned"))
    # IFR-02: Explicit parent origin allowlist without wildcard clickjacking exposure.
    ancestors = set(posture.host_csp_frame_ancestors)
    frame_ancestors_ok = (posture.parent_origin in ancestors) and ("*" not in ancestors)
    # IFR-03 (Critical): Never combine allow-scripts + allow-same-origin on same-origin srcdoc.
    sandbox_escape_risk = (
        posture.uses_same_origin_srcdoc
        and ("allow-scripts" in tokens)
        and ("allow-same-origin" in tokens)
    )
    sandbox_ok = ("allow-scripts" in tokens) and (not sandbox_escape_risk) and ("allow-top-navigation" not in tokens)
    # IFR-04: Default-deny HTTPS-only _meta.ui.csp connectDomains allowlist.
    connect = posture.meta_ui_csp_connect_domains
    csp_egress_ok = len(connect) > 0 and all(d.startswith("https://") and "*" not in d for d in connect)

    return [
        PolicyCheckResult("IFR-01", "CHIPS Partitioned Session Cookie", chips_ok, "high",
            "" if chips_ok else "Unpartitioned cookie dropped by third-party cookie blocking inside nested SaaS/LMS iframe."),
        PolicyCheckResult("IFR-02", "Explicit CSP frame-ancestors Allowlist", frame_ancestors_ok, "high",
            "" if frame_ancestors_ok else f"Parent origin {posture.parent_origin} missing from frame-ancestors or wildcard '*' exposed."),
        PolicyCheckResult("IFR-03", "No Same-Origin srcdoc Sandbox Escape", sandbox_ok, "critical",
            "" if sandbox_ok else "Combining allow-scripts + allow-same-origin on same-origin srcdoc lets untrusted UI strip its own sandbox."),
        PolicyCheckResult("IFR-04", "Default-Deny _meta.ui.csp connectDomains", csp_egress_ok, "high",
            "" if csp_egress_ok else "Wildcard or non-HTTPS connectDomains allows silent data exfiltration from widget iframe."),
    ]


def evaluate_posture(posture: EmbedSecurityPosture) -> dict[str, Any]:
    """Evaluate all 6 embedded SaaS/LMS iframe security and compatibility invariants.

    Args:
        posture: Host and widget header/sandbox configuration to audit.

    Returns:
        Structured dictionary with check-by-check pass/fail details, pass score (`X/6`),
        and `all_passed` boolean.
    """
    checks = evaluate_core_iframe_controls(posture)
    chips_ok = checks[0].passed
    frame_ancestors_ok = checks[1].passed

    # Check 5: Strict postMessage origin / source validation on JSON-RPC host bridge.
    checks.append(
        PolicyCheckResult(
            check_id="IFR-05",
            control_name="Verified postMessage JSON-RPC Bridge",
            passed=posture.postmessage_origin_checked,
            severity="high",
            failure_reason=""
            if posture.postmessage_origin_checked
            else "Host accepts unverified postMessage frames without validating event.source / allowed origin.",
        )
    )

    # Check 6: Nested framing hop budget (both single-frame and double-proxy valid post-Issue #716,
    # noting extra proxy hop latency when double-sandboxed inside an already-framed SaaS host).
    hop_count = 3 if posture.isolation_mode == "double_sandboxed_proxy" else 2
    hop_ok = chips_ok and frame_ancestors_ok and posture.postmessage_origin_checked
    checks.append(
        PolicyCheckResult(
            check_id="IFR-06",
            control_name="Nested Iframe Bootstrap & Resize Handshake",
            passed=hop_ok,
            severity="medium",
            failure_reason=""
            if hop_ok
            else f"Nested {hop_count}-layer iframe handshake stalls due to blocked session cookie or frame-ancestors refusal.",
        )
    )

    passed_count = sum(1 for c in checks if c.passed)
    return {
        "posture_name": posture.name,
        "isolation_mode": posture.isolation_mode,
        "nested_frame_hops": hop_count,
        "passed_checks": passed_count,
        "total_checks": len(checks),
        "pass_rate_pct": round((passed_count / len(checks)) * 100.0, 1),
        "all_passed": passed_count == len(checks),
        "checks": [asdict(c) for c in checks],
    }


def run_security_audit(
    insecure_sandbox: bool = False,
    disable_chips: bool = False,
    permissive_csp: bool = False,
    isolation_mode: str = "single_sandboxed_frame",
) -> dict[str, Any]:
    """Run the full 3-posture comparison plus optional perturbed active posture audit.

    Args:
        insecure_sandbox: Break-It-On-Purpose toggle adding `allow-same-origin` to `srcdoc`.
        disable_chips: Break-It-On-Purpose toggle stripping `Partitioned` from `Set-Cookie`.
        permissive_csp: Break-It-On-Purpose toggle setting `_meta.ui.csp.connectDomains = ["*"]`.
        isolation_mode: Active mode (`single_sandboxed_frame` or `double_sandboxed_proxy`).

    Returns:
        Dictionary summarizing all baseline/hardened postures and the active target check.
    """
    postures = build_default_postures()
    baseline_key = (
        "hardened_double_proxy"
        if isolation_mode == "double_sandboxed_proxy"
        else "hardened_single_sandbox"
    )
    target = postures[baseline_key]

    # Apply requested Break-It-On-Purpose perturbations cleanly to the evaluated posture.
    sandbox_tokens = list(target.sandbox_tokens)
    if insecure_sandbox and "allow-same-origin" not in sandbox_tokens:
        sandbox_tokens.append("allow-same-origin")
    cookie = (
        "sid=tok_demo; HttpOnly; SameSite=Lax"
        if disable_chips
        else target.set_cookie_header
    )
    connect_domains = ["*"] if permissive_csp else list(target.meta_ui_csp_connect_domains)

    active_posture = EmbedSecurityPosture(
        name=target.name + (" [PERTURBED]" if (insecure_sandbox or disable_chips or permissive_csp) else ""),
        isolation_mode=isolation_mode,
        parent_origin=target.parent_origin,
        chat_host_origin=target.chat_host_origin,
        sandbox_tokens=sandbox_tokens,
        set_cookie_header=cookie,
        host_csp_frame_ancestors=list(target.host_csp_frame_ancestors),
        meta_ui_csp_connect_domains=connect_domains,
        postmessage_origin_checked=target.postmessage_origin_checked,
        uses_same_origin_srcdoc=True if insecure_sandbox else target.uses_same_origin_srcdoc,
    )

    naive_res = evaluate_posture(postures["naive_embedded_default"])
    single_res = evaluate_posture(postures["hardened_single_sandbox"])
    double_res = evaluate_posture(postures["hardened_double_proxy"])
    active_res = evaluate_posture(active_posture)

    return {
        "audit": "nested_saas_lms_iframe_security",
        "naive_embedded_passed": f"{naive_res['passed_checks']}/{naive_res['total_checks']}",
        "hardened_single_sandbox_passed": f"{single_res['passed_checks']}/{single_res['total_checks']}",
        "hardened_double_proxy_passed": f"{double_res['passed_checks']}/{double_res['total_checks']}",
        "active_target_passed": f"{active_res['passed_checks']}/{active_res['total_checks']}",
        "active_all_passed": active_res["all_passed"],
        "postures": {
            "naive_embedded_default": naive_res,
            "hardened_single_sandbox": single_res,
            "hardened_double_proxy": double_res,
            "active_evaluated": active_res,
        },
    }


def main() -> int:
    """CLI entrypoint running the nested iframe CSP/CHIPS security audit.

    Args:
        None (parses flags via `argparse`).

    Returns:
        Exit code `0` when all 6 invariants pass on the active posture, `2` on any failure.
    """
    parser = argparse.ArgumentParser(description="Audit nested SaaS/LMS iframe CSP, sandbox, and CHIPS policies.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--insecure-sandbox", action="store_true", help="Break-It-On-Purpose: add allow-same-origin to srcdoc.")
    parser.add_argument("--disable-chips", action="store_true", help="Break-It-On-Purpose: drop Partitioned cookie attribute.")
    parser.add_argument("--permissive-csp", action="store_true", help="Break-It-On-Purpose: allow wildcard '*' connectDomains.")
    parser.add_argument(
        "--isolation-mode",
        choices=["single_sandboxed_frame", "double_sandboxed_proxy"],
        default="single_sandboxed_frame",
    )
    parser.add_argument("--no-write", action="store_true", help="Do not overwrite outputs/iframe_security_audit.json.")
    args = parser.parse_args()

    result = run_security_audit(
        insecure_sandbox=args.insecure_sandbox,
        disable_chips=args.disable_chips,
        permissive_csp=args.permissive_csp,
        isolation_mode=args.isolation_mode,
    )
    if not args.no_write:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

    print(json.dumps(result, indent=2))
    return 0 if result["active_all_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
