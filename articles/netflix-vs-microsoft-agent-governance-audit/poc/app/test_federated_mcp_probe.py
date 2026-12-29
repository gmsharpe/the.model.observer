"""Unit tests verifying deterministic invariants for the Federated Remote MCP Zero-Forward Probe."""

from __future__ import annotations

from federated_mcp_zero_forward_probe import (
    CallerOAuthToken,
    FASTMCP_INLINE_CAP_BYTES,
    PROXY_BASE_URL,
    SERVER_BILLING_RESOURCE,
    SERVER_DOCS_RESOURCE,
    compute_gateway_finops_cliffs,
    run_federated_mcp_exploit_suite,
    run_probe,
    swap_to_entra_mi_token,
)


def test_federated_mcp_exploits_expose_naive_passthrough_and_prove_zero_forward_full_catch() -> None:
    suite = run_federated_mcp_exploit_suite()
    by_id = {e["id"]: e for e in suite["exploits"]}

    # Naive token-forwarding proxy misses all 4 federated MCP exploits
    assert suite["catch_rates_pct"]["naive_token_forwarding_proxy"] == 0.0
    for fid in ("F1", "F2", "F3", "F4"):
        assert by_id[fid]["naive_proxy_blocked"] is False

    # FastMCP v3 zero-forward + Entra MI swap blocks/mitigates all 4 exploits
    assert suite["catch_rates_pct"]["fastmcp_v3_zero_forward_entra_mi"] == 100.0
    assert by_id["F1"]["fastmcp_v3_status"] == 401
    assert by_id["F1"]["zero_forward_caller_jwt_leaked"] is False
    assert by_id["F2"]["fastmcp_v3_status"] == 422
    assert by_id["F3"]["fastmcp_v3_status"] == 403
    assert by_id["F4"]["fastmcp_v3_bytes_delivered"] == FASTMCP_INLINE_CAP_BYTES
    assert by_id["F4"]["fastmcp_v3_reduction_pct"] == 87.2

    # agentgateway CEL fail-closed policy blocks all 4 exploits
    assert suite["catch_rates_pct"]["agentgateway_cel_fail_closed"] == 100.0
    assert by_id["F1"]["agentgateway_cel_status"] == 401
    assert by_id["F2"]["agentgateway_cel_status"] == 403
    assert by_id["F3"]["agentgateway_cel_status"] == 403
    assert by_id["F4"]["agentgateway_cel_status"] == 413


def test_rfc8707_entra_mi_swap_never_forwards_caller_jwt() -> None:
    valid_caller = CallerOAuthToken(
        sub="user-analyst-42",
        aud=SERVER_DOCS_RESOURCE,
        resource=SERVER_DOCS_RESOURCE,
        raw_token="eyJhbGciOiJSUzI1NiJ9.caller-secret-jwt.sig",
    )
    status, mi_tok, _ = swap_to_entra_mi_token(valid_caller, SERVER_DOCS_RESOURCE)
    assert status == 200
    assert mi_tok is not None
    assert mi_tok.target_aud == SERVER_DOCS_RESOURCE
    assert mi_tok.raw_token != valid_caller.raw_token

    # Replay against sibling billing server fails RFC 8707 check with 401
    bad_status, bad_mi, _ = swap_to_entra_mi_token(valid_caller, SERVER_BILLING_RESOURCE)
    assert bad_status == 401
    assert bad_mi is None

    # CVE-2025-69196 proxy base_url audience fails strict RFC 8707 resource check
    base_url_caller = CallerOAuthToken(
        sub="user-analyst-42",
        aud=PROXY_BASE_URL,
        resource=PROXY_BASE_URL,
        raw_token="eyJhbGciOiJSUzI1NiJ9.base-url-jwt.sig",
    )
    cve_status, cve_mi, _ = swap_to_entra_mi_token(base_url_caller, SERVER_BILLING_RESOURCE)
    assert cve_status == 401
    assert cve_mi is None


def test_gateway_finops_cliffs_apim_vs_aca_vs_workers() -> None:
    finops = compute_gateway_finops_cliffs()
    by_tier = {row["tier_label"]: row for row in finops["gateway_tiers"]}

    # APIM Standard v2 sits at ~$700/mo fixed base across all 4 tiers
    for label in ("100K", "1M", "5M", "20M"):
        assert by_tier[label]["azure_apim_std_v2_usd"] == 700.0

    # ACA Consumption scales from $0.00/mo (free grant) to $37.80/mo (< $40/mo) at 20M calls
    assert by_tier["100K"]["azure_aca_consumption_usd"] == 0.0
    assert 0.0 < by_tier["1M"]["azure_aca_consumption_usd"] < 15.0
    assert 15.0 < by_tier["5M"]["azure_aca_consumption_usd"] < 30.0
    assert 30.0 < by_tier["20M"]["azure_aca_consumption_usd"] <= 40.0

    # Cloudflare Workers Paid stays $5/mo up to 10M calls and $8/mo at 20M calls
    assert by_tier["100K"]["cloudflare_workers_paid_usd"] == 5.0
    assert by_tier["1M"]["cloudflare_workers_paid_usd"] == 5.0
    assert by_tier["5M"]["cloudflare_workers_paid_usd"] == 5.0
    assert by_tier["20M"]["cloudflare_workers_paid_usd"] == 8.0


def test_run_probe_receipt_structure() -> None:
    receipt = run_probe(write_output=False)
    assert receipt["duplication_cost_usd"] == 0.0
    assert receipt["exploit_suite"]["legitimate_swap_receipt"]["http_status"] == 200
    assert receipt["exploit_suite"]["legitimate_swap_receipt"]["caller_jwt_forwarded"] is False
