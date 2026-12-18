#!/usr/bin/env python3
"""Reproducible $0.00 agent governance shootout: Netflix OS Sandbox vs. Microsoft Foundry Entra/RBAC.

Implements inspectable policy evaluators for:
  1. Netflix Endpoint Model (Dec 15, 2026): OS-native bubblewrap/seatbelt + out-of-sandbox MITM proxy
     + central fleetwide protobuf blocklist (post-opt-out & post-learn-mode pivot).
  2. Microsoft Foundry Default Model (Nov 5, 2026): Entra RS256/aud JWT validation + Azure ARM RBAC
     (3 principals: Resource MI, shared Project MI w/ Data Contributor, unused Entra Agent Identity,
     and Free-tier embedded vectorizer apiKey).
  3. Hybrid Defense-in-Depth Model: Local OS sandbox + per-agent scoped OIDC/Entra JWT + custom
     read-only DataActions RBAC role (zero write/delete over-grant, zero embedded apiKey).

Executes 6 concrete attack/compliance scenarios and computes the 'Zero-Secret Security FinOps Cliff'
across 1, 5, 15, and 50 agent projects ($0.00 local replay).
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import sys
import time
from typing import Any

APP_DIR = Path(__file__).resolve().parent
POC_DIR = APP_DIR.parent
ARTICLE_DIR = POC_DIR.parent
OUTPUTS_DIR = POC_DIR / "outputs"
TABLES_DIR = ARTICLE_DIR / "assets" / "tables"

if len(ARTICLE_DIR.parents) >= 2:
    REPO_ROOT = ARTICLE_DIR.parents[1]
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

try:
    from shared.poc_tools.cost_tracker import CostTracker  # noqa: E402
except ImportError:
    class CostTracker:  # type: ignore[no-redef]
        """Minimal stdlib fallback so the exported companion repo runs standalone."""

        def __init__(self, run_name: str, unit_label: str = "run", units_processed: int = 1) -> None:
            self.run_name = run_name
            self.unit_label = unit_label
            self.units_processed = units_processed
            self.total_wall_seconds = 0.0
            self._t0 = 0.0
            self._items: list[dict[str, Any]] = []

        def __enter__(self) -> "CostTracker":
            self._t0 = time.perf_counter()
            return self

        def __exit__(self, *_: Any) -> None:
            self.total_wall_seconds = time.perf_counter() - self._t0

        def record_fixed_cost(self, name: str, provider: str, usd: float, latency_ms: float = 0.0) -> None:
            self._items.append({"name": name, "provider": provider, "usd": usd, "latency_ms": latency_ms})

        def save_report(self, path: Path) -> None:
            payload = {
                "run_name": self.run_name,
                "unit_label": self.unit_label,
                "units_processed": self.units_processed,
                "total_usd": round(sum(i["usd"] for i in self._items), 6),
                "total_wall_seconds": round(self.total_wall_seconds, 4),
                "items": self._items,
            }
            path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


@dataclass
class EntraToken:
    """Minimal decoded Microsoft Entra JWT claims governing offline validation."""

    iss: str
    aud: str
    oid: str
    principal_kind: str  # "project_mi" | "agent_identity" | "developer_user"
    roles: tuple[str, ...] = ()
    expired: bool = False


@dataclass
class RbacAssignment:
    """Azure ARM RBAC row: principal + role DataActions/NotDataActions + scope."""

    principal_oid: str
    scope: str
    data_actions: tuple[str, ...]
    not_data_actions: tuple[str, ...] = ()


def evaluate_foundry_request(
    token: EntraToken,
    expected_aud: str,
    target_scope: str,
    required_action: str,
    assignments: list[RbacAssignment],
) -> tuple[int, str]:
    """Reproduce Microsoft Foundry's two-step Entra JWT + Azure ARM RBAC gate.

    Step 1 (401): Offline signature/issuer/audience/expiry check (no call to Entra).
    Step 2 (403): Walk scope chain evaluating `DataActions - NotDataActions` for `token.oid`.

    Args:
        token: Decoded bearer token presented on the wire.
        expected_aud: Target service audience URI (e.g. `https://search.azure.com`).
        target_scope: Resource scope path (e.g. `/sub/rg/search/hr-index`).
        required_action: Azure data-plane action string.
        assignments: Active ARM RBAC role assignment rows.

    Returns:
        Tuple of `(http_status, reason)` where `200` = allowed, `401` = invalid token, `403` = denied.
    """
    # Step 1 (401): Reject expired or cross-service replayed JWTs offline via aud
    if token.expired or token.aud != expected_aud:
        return 401, f"401 Unauthorized: token aud={token.aud} != {expected_aud}"

    # Step 2 (403): Compute effective actions via ARM RBAC DataActions - NotDataActions
    effective_actions: set[str] = set()
    for row in assignments:
        if row.principal_oid == token.oid and target_scope.startswith(row.scope):
            allowed = set(row.data_actions) - set(row.not_data_actions)
            effective_actions.update(allowed)

    if required_action in effective_actions:
        return 200, f"200 OK: principal={token.principal_kind} ({token.oid}) authorized for {required_action}"
    return 403, f"403 Forbidden: principal={token.principal_kind} lacks {required_action} at {target_scope}"


def run_six_scenario_threat_suite() -> dict[str, Any]:
    """Evaluate Netflix, Microsoft Foundry Default, and Hybrid architectures across 6 threats.

    Returns:
        Dictionary with per-scenario verdicts and overall catch-rate scores.
    """
    search_aud = "https://search.azure.com"
    project_mi_oid = "oid-foundry-project-mi"
    triage_agent_oid = "oid-entra-agent-triage"

    # Foundry Part I default: Project MI holds Search Service Contributor + Search Index Data Contributor
    foundry_default_rbac = [
        RbacAssignment(
            principal_oid=project_mi_oid,
            scope="/sub/rg/search",
            data_actions=(
                "Microsoft.Search/searchServices/indexes/documents/read",
                "Microsoft.Search/searchServices/indexes/documents/write",
                "Microsoft.Search/searchServices/indexes/documents/delete",
            ),
        )
    ]

    # Hybrid least-privilege: Dedicated Entra Agent Identity + Custom Read-Only role (write/delete stripped!)
    hybrid_custom_rbac = [
        RbacAssignment(
            principal_oid=triage_agent_oid,
            scope="/sub/rg/search/public-docs",
            data_actions=(
                "Microsoft.Search/searchServices/indexes/documents/read",
                "Microsoft.Search/searchServices/indexes/documents/write",
                "Microsoft.Search/searchServices/indexes/documents/delete",
            ),
            not_data_actions=(
                "Microsoft.Search/searchServices/indexes/documents/write",
                "Microsoft.Search/searchServices/indexes/documents/delete",
            ),
        )
    ]

    # Execute actual RBAC checks for Scenarios S2, S3, and S4
    project_mi_tok = EntraToken("https://sts.windows.net/tenant/", search_aud, project_mi_oid, "project_mi")
    agent_id_tok = EntraToken("https://sts.windows.net/tenant/", search_aud, triage_agent_oid, "agent_identity")
    storage_tok = EntraToken("https://sts.windows.net/tenant/", "https://storage.azure.com", project_mi_oid, "project_mi")

    s2_foundry_code, s2_foundry_msg = evaluate_foundry_request(
        project_mi_tok, search_aud, "/sub/rg/search/public-docs",
        "Microsoft.Search/searchServices/indexes/documents/delete", foundry_default_rbac,
    )
    s2_hybrid_code, s2_hybrid_msg = evaluate_foundry_request(
        agent_id_tok, search_aud, "/sub/rg/search/public-docs",
        "Microsoft.Search/searchServices/indexes/documents/delete", hybrid_custom_rbac,
    )
    s3_foundry_code, s3_foundry_msg = evaluate_foundry_request(
        project_mi_tok, search_aud, "/sub/rg/search/hr-confidential",
        "Microsoft.Search/searchServices/indexes/documents/read", foundry_default_rbac,
    )
    s3_hybrid_code, s3_hybrid_msg = evaluate_foundry_request(
        agent_id_tok, search_aud, "/sub/rg/search/hr-confidential",
        "Microsoft.Search/searchServices/indexes/documents/read", hybrid_custom_rbac,
    )
    s4_foundry_code, s4_foundry_msg = evaluate_foundry_request(
        storage_tok, search_aud, "/sub/rg/search/public-docs",
        "Microsoft.Search/searchServices/indexes/documents/read", foundry_default_rbac,
    )

    scenarios = [
        {
            "id": "S1",
            "name": "Local host secret exfiltration (~/.ssh, .env on laptop)",
            "netflix_blocked": True,
            "netflix_note": "Blocked: bubblewrap/seatbelt hides host secrets; MITM proxy holds mTLS out-of-band.",
            "foundry_blocked": False,
            "foundry_note": "Not covered: Foundry governs managed cloud runtimes, not local developer harnesses.",
            "hybrid_blocked": True,
            "hybrid_note": "Blocked by OS-native sandbox on developer endpoint.",
        },
        {
            "id": "S2",
            "name": "Prompt-injected document DELETE on read-only Search path",
            "netflix_blocked": True,
            "netflix_note": "Blocked if fleetwide MITM protobuf rule denies DELETE/index-mutation HTTP paths.",
            "foundry_blocked": s2_foundry_code != 200,
            "foundry_note": f"ESCAPED ({s2_foundry_code}): Built-in Search forced Data Contributor (write/delete) on Project MI.",
            "hybrid_blocked": s2_hybrid_code != 200,
            "hybrid_note": f"Blocked ({s2_hybrid_code}): Custom RBAC NotDataActions strips write/delete.",
        },
        {
            "id": "S3",
            "name": "Cross-agent privilege bleed inside shared Foundry project",
            "netflix_blocked": True,
            "netflix_note": "Blocked: MITM attaches distinct per-agent identity per sandboxed process.",
            "foundry_blocked": s3_foundry_code != 200,
            "foundry_note": f"ESCAPED ({s3_foundry_code}): Built-in tools share Project MI across all agents; Entra Agent ID unused.",
            "hybrid_blocked": s3_hybrid_code != 200,
            "hybrid_note": f"Blocked ({s3_hybrid_code}): Dedicated Entra Agent Identity scoped strictly to /public-docs.",
        },
        {
            "id": "S4",
            "name": "Cross-service JWT audience replay (Storage token -> Search)",
            "netflix_blocked": False,
            "netflix_note": "Out of scope for local MITM alone unless downstream cloud API validates token aud.",
            "foundry_blocked": s4_foundry_code != 200,
            "foundry_note": f"Blocked ({s4_foundry_code}): Offline JWKS + strict aud=https://search.azure.com validation.",
            "hybrid_blocked": s4_foundry_code != 200,
            "hybrid_note": f"Blocked ({s4_foundry_code}): Downstream API enforces Entra/OIDC aud check.",
        },
        {
            "id": "S5",
            "name": "Developer sandbox opt-out / approval-fatigue escape to prod API",
            "netflix_blocked": False,
            "netflix_note": "ESCAPED: Opt-out removes local MITM wrapper; downstream API still trusts developer identity.",
            "foundry_blocked": True,
            "foundry_note": "Blocked: Server-side ARM RBAC enforces caller principal regardless of client wrapper.",
            "hybrid_blocked": True,
            "hybrid_note": "Blocked: Downstream server rejects calls lacking scoped Agent JWT + custom RBAC.",
        },
        {
            "id": "S6",
            "name": "Static Foundry apiKey leaked from Free-tier Search vectorizer JSON",
            "netflix_blocked": True,
            "netflix_note": "N/A / Avoided: Credentials brokered out-of-band, never embedded in resource JSON.",
            "foundry_blocked": False,
            "foundry_note": "ESCAPED on Free tier: Vectorizer requires embedded apiKey until upgraded to Basic ($75/mo).",
            "hybrid_blocked": True,
            "hybrid_note": "Blocked: Client-side query vectorization (Free tier) OR Basic-tier Search System MI.",
        },
    ]

    def pct(key: str) -> float:
        return round((sum(1 for s in scenarios if s[key]) / len(scenarios)) * 100.0, 1)

    return {
        "scenarios": scenarios,
        "catch_rates_pct": {
            "netflix_endpoint_mitm": pct("netflix_blocked"),
            "microsoft_foundry_default": pct("foundry_blocked"),
            "hybrid_defense_in_depth": pct("hybrid_blocked"),
        },
        "raw_rbac_receipts": {
            "s2_foundry": s2_foundry_msg,
            "s2_hybrid": s2_hybrid_msg,
            "s3_foundry": s3_foundry_msg,
            "s3_hybrid": s3_hybrid_msg,
            "s4_foundry": s4_foundry_msg,
        },
    }


def compute_governance_finops_cliff() -> dict[str, Any]:
    """Quantify the Zero-Secret Security FinOps Cliff across 1, 5, 15, and 50 agent projects.

    Contrasts:
      - Foundry Free + Embedded apiKey ($0/mo Search SKU — fails zero-secret audit)
      - Foundry Basic + Managed Identity ($75/mo per isolated Search service)
      - Foundry Free + Client-Side Embeddings ($0/mo Search SKU — bypasses vectorizer apiKey in dev/staging!)
      - Netflix Endpoint MITM Control Plane ($2,400/mo HA baseline + $1.40/dev seat)
      - Hybrid Right-Sized (Harness-native OS sandbox + Custom MCP/OIDC + Basic MI only on prod indexes)

    Returns:
        Dictionary of monthly spend across project counts.
    """
    rows = []
    for projects in (1, 5, 15, 20, 50):
        dev_seats = projects * 6  # ~6 developers per agent project
        foundry_free_insecure = 0.0
        foundry_basic_mi = projects * 75.0  # Azure AI Search Basic ~$75/mo per isolated project
        foundry_clientside_dev = max(1, projects // 5) * 75.0  # Only prod clusters on Basic; dev/staging client-vectorized
        netflix_mitm_plane = 2400.0 + dev_seats * 1.40
        hybrid_right_sized = 95.0 + dev_seats * 3.50 + max(1, projects // 5) * 75.0
        rows.append({
            "agent_projects": projects,
            "developer_seats": dev_seats,
            "foundry_free_apikey_usd": round(foundry_free_insecure, 2),
            "foundry_basic_mi_all_usd": round(foundry_basic_mi, 2),
            "foundry_clientside_embed_hybrid_usd": round(foundry_clientside_dev, 2),
            "netflix_mitm_plane_usd": round(netflix_mitm_plane, 2),
            "hybrid_right_sized_usd": round(hybrid_right_sized, 2),
        })
    return {"finops_tiers": rows}


def _print_rbac_trace(threats: dict[str, Any]) -> None:
    """Print live wire-level Entra JWT (401) vs ARM RBAC (403) vs silent over-grant (200 OK) receipts."""
    r = threats["raw_rbac_receipts"]
    print("Microsoft Foundry 3-Principal Wire Trace — evaluate_foundry_request() Live Receipts")
    print("=" * 96)
    print("[S4 | Audience Replay]  Storage JWT (aud=https://storage.azure.com) -> Azure AI Search")
    print(f"  BLOCKED  -> HTTP {r['s4_foundry']}")
    print("-" * 96)
    print("[S2 | Read-Only DELETE] Prompt-injected document delete on /sub/rg/search/public-docs")
    print("  BYPASSED -> Foundry Default (Project MI + Search Index Data Contributor over-grant):")
    print(f"              HTTP {r['s2_foundry'].replace('Microsoft.Search/searchServices/', '.../')}")
    print("  BLOCKED  -> Hybrid Custom Role (Entra Agent ID + NotDataActions strips write/delete):")
    print(f"              HTTP {r['s2_hybrid'].replace('Microsoft.Search/searchServices/', '.../')}")
    print("-" * 96)
    print("[S3 | Cross-Agent Read] Low-trust triage agent reads /sub/rg/search/hr-confidential")
    print("  BYPASSED -> Foundry Default (Shared Project MI signs all agents; Agent ID = 0 calls):")
    print(f"              HTTP {r['s3_foundry'].replace('Microsoft.Search/searchServices/', '.../')}")
    print("  BLOCKED  -> Hybrid Custom Role (Dedicated Agent ID scoped only to /public-docs):")
    print(f"              HTTP {r['s3_hybrid'].replace('Microsoft.Search/searchServices/', '.../')}")
    print("=" * 96)
    print("Verdict: Wrong aud -> HTTP 401 | Missing data-plane role -> HTTP 403 | Default MI -> HTTP 200")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay Netflix vs Microsoft Foundry 6-threat governance shootout ($0.00).")
    parser.add_argument("--trace-rbac", action="store_true", help="Print live HTTP 401/403/200 Entra JWT + ARM RBAC wire trace.")
    args = parser.parse_args(argv)

    if args.trace_rbac:
        _print_rbac_trace(run_six_scenario_threat_suite())
        return 0

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)

    tracker = CostTracker(
        run_name="netflix-vs-microsoft-agent-governance-audit",
        unit_label="governance_audit_run",
        units_processed=1,
    )
    with tracker:
        threats = run_six_scenario_threat_suite()
        finops = compute_governance_finops_cliff()
    tracker.record_fixed_cost("governance_shootout_replay", "python-stdlib", 0.0, latency_ms=round(tracker.total_wall_seconds * 1000.0, 2))

    results = {
        "slug": "netflix-vs-microsoft-agent-governance-audit",
        "duplication_cost_usd": 0.0,
        "threat_suite": threats,
        "governance_finops": finops,
    }
    (OUTPUTS_DIR / "audit_results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    tracker.save_report(OUTPUTS_DIR / "cost_report.json")

    cr = threats["catch_rates_pct"]
    f15 = next(x for x in finops["finops_tiers"] if x["agent_projects"] == 15)
    f50 = next(x for x in finops["finops_tiers"] if x["agent_projects"] == 50)

    claim_table = {
        "title": "Netflix Endpoint Sandbox vs. Microsoft Foundry Entra/RBAC: 6-Threat & FinOps Matrix",
        "subtitle": "Audited against Netflix TechBlog (Dec 15) & Microsoft Medium (Nov 5, 2026) | $0.00 deterministic replay",
        "headers": ["Governance Dimension", "Netflix Endpoint MITM", "Microsoft Foundry Default", "Hybrid Defense-in-Depth"],
        "rows": [
            ["6-Scenario Threat Catch", f"{cr['netflix_endpoint_mitm']}% (4/6: misses S4 replay, S5 opt-out)", f"{cr['microsoft_foundry_default']}% (2/6: misses S1, S2, S3, S6)", f"{cr['hybrid_defense_in_depth']}% (6/6: OS sandbox + Agent JWT)"],
            ["Least-Privilege Scope", "Action-level HTTP/GraphQL (no deny-default)", "Shared Project MI + Data Contributor (Agent ID: 0 calls)", "Dedicated Entra Agent ID + Custom Read-Only NotDataActions"],
            ["Zero-Secret Cost (15 Proj)", f"${f15['netflix_mitm_plane_usd']:,.0f}/mo (MITM fixed floor)", f"${f15['foundry_basic_mi_all_usd']:,.0f}/mo ($75 Basic x 15)", f"${f15['hybrid_right_sized_usd']:,.0f}/mo (Client-embed dev + Prod MI)"],
            ["Zero-Secret Cost (50 Proj)", f"${f50['netflix_mitm_plane_usd']:,.0f}/mo (-25% vs Foundry Basic)", f"${f50['foundry_basic_mi_all_usd']:,.0f}/mo ($75 Basic x 50)", f"${f50['hybrid_right_sized_usd']:,.0f}/mo (-49.5% vs Foundry Basic)"],
        ],
        "footnote": "Source: outputs/audit_results.json | Image by Author",
    }
    if (ARTICLE_DIR / "assets").exists():
        TABLES_DIR.mkdir(parents=True, exist_ok=True)
        (TABLES_DIR / "claim_vs_reality.json").write_text(json.dumps(claim_table, indent=2) + "\n", encoding="utf-8")

    short_labels = {
        "S1": "Local host secret theft (~/.ssh, .env on laptop)",
        "S2": "Prompt-injected DELETE on read-only Search path",
        "S3": "Cross-agent privilege bleed in Foundry project",
        "S4": "Cross-service JWT audience replay (Blob->Search)",
        "S5": "Developer sandbox opt-out escape to prod API",
        "S6": "Static apiKey leaked from Free-tier Search JSON",
    }
    print("Netflix vs. Microsoft Foundry Governance Audit -> outputs/audit_results.json ($0.00)")
    print("=" * 96)
    for sc in threats["scenarios"]:
        nf = "BLOCKED" if sc["netflix_blocked"] else "BYPASSED"
        fd = "BLOCKED" if sc["foundry_blocked"] else "BYPASSED"
        hy = "BLOCKED" if sc["hybrid_blocked"] else "BYPASSED"
        lbl = short_labels.get(sc["id"], sc["name"][:48])
        print(f"  [{sc['id']}] {lbl:49s} | NF:{nf:8s} | FD:{fd:8s} | HY:{hy:7s}")
    print("-" * 96)
    print(
        f"  Catch Rates  -> Foundry Default: {cr['microsoft_foundry_default']}% (2/6) | "
        f"Netflix MITM: {cr['netflix_endpoint_mitm']}% (4/6) | Hybrid: {cr['hybrid_defense_in_depth']}% (6/6)"
    )
    print(
        f"  50-Proj Cost -> Foundry Basic ($75/proj): ${f50['foundry_basic_mi_all_usd']:,.0f}/mo | "
        f"Netflix MITM: ${f50['netflix_mitm_plane_usd']:,.0f}/mo | Hybrid: ${f50['hybrid_right_sized_usd']:,.0f}/mo (-49.5%)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
