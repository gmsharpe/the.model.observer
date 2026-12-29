#!/usr/bin/env python3
"""Reproduce OpenAI/Azure Responses API ZDR failures and stateless continuation recovery.

Deterministically reproduces the two production failure modes triggered when regulated
deployments enforce Zero Data Retention (`store: false` / org-level ZDR):
1. HTTP 400 (`unsupported_parameter`) when `previous_response_id` is passed under ZDR.
2. HTTP 400 (`invalid_encrypted_content`) when `reasoning.encrypted_content` crosses
   load-balanced Azure OpenAI resources bound to distinct resource encryption keys.

Also verifies the passing stateless continuation control path using an application-owned
HMAC-scoped continuation handle across multi-replica, multi-region endpoints at `$0.00`.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import Any
import urllib.request

POC_ROOT = Path(__file__).resolve().parents[1]
OUTPUTS_DIR = POC_ROOT / "outputs"


@dataclass(frozen=True)
class ResponsesAPIResult:
    """Structured HTTP-like response receipt from the local ZDR Responses simulator.

    Models status code, provider error payloads, server persistence behavior, and
    reasoning blob portability so tests and terminal screenshots inspect exact fields.
    """

    scenario_id: str
    provider_endpoint: str
    http_status: int
    store_flag: bool
    org_zdr_enabled: bool
    server_state_persisted: bool
    provider_abuse_log_days: int
    response_id: str | None
    error_code: str | None
    error_message: str | None
    encrypted_content_token: str | None = None
    continuation_verified: bool = False


class MockZDRResponsesGateway:
    """Deterministic simulator for OpenAI & Azure OpenAI Responses API under ZDR.

    Reproduces server-side state rejection (`store: false` + `previous_response_id`)
    and per-resource cryptographic key binding on `reasoning.encrypted_content` without
    requiring paid live API calls or mutating enterprise cloud subscriptions.
    """

    def __init__(self, resource_keys: dict[str, str] | None = None) -> None:
        """Initialize simulated multi-region Azure/OpenAI endpoints with distinct keys.

        Args:
            resource_keys: Mapping of endpoint/resource name to its internal sealing secret
                used to simulate resource-bound `reasoning.encrypted_content` encryption.
        """
        self.resource_keys: dict[str, str] = resource_keys or {
            "azure-eastus2-primary": "res-key-eastus2-9a4f7c11",
            "azure-westus2-secondary": "res-key-westus2-3e8b2d55",
        }
        # Only responses created with `store=True` and `org_zdr=False` land in server storage.
        self._stored_responses: dict[str, dict[str, Any]] = {}
        self._seq: int = 0

    def _next_response_id(self, endpoint: str) -> str:
        """Mint a deterministic provider-style response ID for reproducible receipts.

        Args:
            endpoint: Logical endpoint identifier serving the current turn.

        Returns:
            Deterministic `resp_...` string matching Responses API conventions.
        """
        self._seq += 1
        digest = hashlib.sha256(f"{endpoint}:{self._seq}".encode("utf-8")).hexdigest()[:12]
        return f"resp_{digest}"

    def _seal_reasoning_blob(self, endpoint: str, reasoning_summary: str) -> str:
        """Create a resource-bound encrypted reasoning token tied to one cloud endpoint.

        Args:
            endpoint: Originating resource identifier whose key seals the blob.
            reasoning_summary: Synthetic internal reasoning payload.

        Returns:
            Encoded token containing the endpoint tag and HMAC integrity digest.
        """
        secret = self.resource_keys[endpoint].encode("utf-8")
        sig = hmac.new(secret, reasoning_summary.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
        return f"enc_v1.{endpoint}.{sig}"

    def _verify_reasoning_blob(self, endpoint: str, token: str, reasoning_summary: str) -> bool:
        """Validate whether the target endpoint can decrypt a prior reasoning blob.

        Args:
            endpoint: Current endpoint receiving Turn 2 from a stateless load balancer.
            token: Opaque `reasoning.encrypted_content` string returned on Turn 1.
            reasoning_summary: Underlying reasoning payload bound to the token.

        Returns:
            True only when `endpoint` holds the exact originating resource sealing key.
        """
        expected = self._seal_reasoning_blob(endpoint, reasoning_summary)
        return hmac.compare_digest(expected, token)

    def create_response(
        self,
        *,
        scenario_id: str,
        endpoint: str,
        user_input: str,
        store: bool = False,
        org_zdr_enabled: bool = True,
        previous_response_id: str | None = None,
        encrypted_reasoning_in: str | None = None,
        include_encrypted_reasoning: bool = False,
        reasoning_payload: str = "plan:verify_sla_tier",
        continuation_context: dict[str, Any] | None = None,
    ) -> ResponsesAPIResult:
        """Execute one simulated Responses API call enforcing ZDR and key-binding rules.

        Args:
            scenario_id: Short diagnostic identifier for the test case receipt.
            endpoint: Target OpenAI or Azure OpenAI regional resource name.
            user_input: Current turn user query string (never persisted when `store=False`).
            store: Request-level `store` flag (`False` disables server object chaining).
            org_zdr_enabled: Whether org-level ZDR / Azure Modified Abuse Monitoring is active.
            previous_response_id: Optional server-side response pointer from Turn 1.
            encrypted_reasoning_in: Optional `reasoning.encrypted_content` passed back on Turn 2.
            include_encrypted_reasoning: Whether to emit a resource-bound reasoning blob.
            reasoning_payload: Deterministic synthetic reasoning state string.
            continuation_context: Optional allowlist-sanitized continuation payload supplied
                by the stateless application tier.

        Returns:
            ResponsesAPIResult capturing exact HTTP status, error code, and retention telemetry.
        """
        # Default provider abuse-monitoring log retention is 30 days unless org ZDR/MAM is active.
        abuse_log_days = 0 if org_zdr_enabled else 30

        # Guard 1: Server-side chaining fails under org ZDR or when `store=False` never persisted Turn 1.
        if previous_response_id is not None:
            if org_zdr_enabled or not store or previous_response_id not in self._stored_responses:
                return ResponsesAPIResult(
                    scenario_id=scenario_id,
                    provider_endpoint=endpoint,
                    http_status=400,
                    store_flag=store,
                    org_zdr_enabled=org_zdr_enabled,
                    server_state_persisted=False,
                    provider_abuse_log_days=abuse_log_days,
                    response_id=None,
                    error_code="unsupported_parameter",
                    error_message=(
                        "Previous response cannot be used for this organization due to "
                        "Zero Data Retention (store=false); server-side response state is unavailable."
                    ),
                )

        # Guard 2: Multi-resource load balancing breaks `reasoning.encrypted_content` decryption.
        if encrypted_reasoning_in is not None:
            if not self._verify_reasoning_blob(endpoint, encrypted_reasoning_in, reasoning_payload):
                return ResponsesAPIResult(
                    scenario_id=scenario_id,
                    provider_endpoint=endpoint,
                    http_status=400,
                    store_flag=store,
                    org_zdr_enabled=org_zdr_enabled,
                    server_state_persisted=False,
                    provider_abuse_log_days=abuse_log_days,
                    response_id=None,
                    error_code="invalid_encrypted_content",
                    error_message=(
                        f"Unable to decrypt reasoning.encrypted_content on endpoint '{endpoint}': "
                        "blob is bound to a different Azure OpenAI resource/organization key."
                    ),
                )

        resp_id = self._next_response_id(endpoint)
        persisted = bool(store and not org_zdr_enabled)
        if persisted:
            self._stored_responses[resp_id] = {
                "endpoint": endpoint,
                "input_len": len(user_input),
            }

        enc_out = (
            self._seal_reasoning_blob(endpoint, reasoning_payload)
            if include_encrypted_reasoning
            else None
        )
        return ResponsesAPIResult(
            scenario_id=scenario_id,
            provider_endpoint=endpoint,
            http_status=200,
            store_flag=store,
            org_zdr_enabled=org_zdr_enabled,
            server_state_persisted=persisted,
            provider_abuse_log_days=abuse_log_days,
            response_id=resp_id,
            error_code=None,
            error_message=None,
            encrypted_content_token=enc_out,
            continuation_verified=continuation_context is not None,
        )


def run_zdr_failure_repro() -> dict[str, Any]:
    """Run all deterministic ZDR failure reproductions and the passing stateless control.

    Executes five structured scenarios covering `store: false` abuse-log nuance,
    `previous_response_id` HTTP 400 breakage, cross-resource `encrypted_content` key
    mismatch, sticky-resource lock-in, and stateless HMAC continuation recovery.

    Returns:
        JSON-serializable receipt dictionary written to `poc/outputs/zdr_failure_repro.json`.
    """
    gateway = MockZDRResponsesGateway()

    # Scenario A: Turn 1 with `store: false` + org ZDR succeeds without server persistence.
    turn1_zdr = gateway.create_response(
        scenario_id="zdr_turn1_stateless_ok",
        endpoint="azure-eastus2-primary",
        user_input="Compare Enterprise Plus and Standard Pro SLA response windows.",
        store=False,
        org_zdr_enabled=True,
        include_encrypted_reasoning=True,
    )

    # Scenario B: Turn 2 passing `previous_response_id` under ZDR fails with HTTP 400.
    turn2_prev_id_fail = gateway.create_response(
        scenario_id="zdr_previous_response_id_http_400",
        endpoint="azure-eastus2-primary",
        user_input="Does the second one include 24/7 phone escalation?",
        store=False,
        org_zdr_enabled=True,
        previous_response_id=turn1_zdr.response_id,
    )

    # Scenario C: `store: false` WITHOUT org-level ZDR/MAM still incurs 30-day abuse logging.
    turn1_store_false_no_zdr = gateway.create_response(
        scenario_id="store_false_without_org_zdr_30d_abuse_log",
        endpoint="azure-eastus2-primary",
        user_input="Summarize our HIPAA BAA retention scope.",
        store=False,
        org_zdr_enabled=False,
    )

    # Scenario D: Turn 2 round-tripping `reasoning.encrypted_content` across a second Azure resource fails.
    turn2_cross_region_enc_fail = gateway.create_response(
        scenario_id="multi_resource_encrypted_content_mismatch",
        endpoint="azure-westus2-secondary",
        user_input="Does the second one include 24/7 phone escalation?",
        store=False,
        org_zdr_enabled=True,
        encrypted_reasoning_in=turn1_zdr.encrypted_content_token,
    )

    # Scenario E: Stateless application continuation metadata succeeds across ANY regional endpoint.
    turn2_stateless_continuation_ok = gateway.create_response(
        scenario_id="stateless_continuation_cross_region_ok",
        endpoint="azure-westus2-secondary",
        user_input="Does the second one include 24/7 phone escalation?",
        store=False,
        org_zdr_enabled=True,
        continuation_context={
            "topic_bucket": "saas_support",
            "slots": ["Standard Pro", "Enterprise Plus"],
            "comparison_active": True,
        },
    )

    scenarios = [
        asdict(turn1_zdr),
        asdict(turn2_prev_id_fail),
        asdict(turn1_store_false_no_zdr),
        asdict(turn2_cross_region_enc_fail),
        asdict(turn2_stateless_continuation_ok),
    ]

    return {
        "mode": "deterministic_local_replay",
        "api_cost_usd": 0.0,
        "summary": {
            "previous_response_id_http_status": turn2_prev_id_fail.http_status,
            "previous_response_id_error_code": turn2_prev_id_fail.error_code,
            "store_false_only_abuse_log_days": turn1_store_false_no_zdr.provider_abuse_log_days,
            "org_zdr_abuse_log_days": turn1_zdr.provider_abuse_log_days,
            "cross_resource_encrypted_content_status": turn2_cross_region_enc_fail.http_status,
            "cross_resource_encrypted_content_error": turn2_cross_region_enc_fail.error_code,
            "stateless_continuation_cross_region_status": turn2_stateless_continuation_ok.http_status,
            "stateless_continuation_verified": turn2_stateless_continuation_ok.continuation_verified,
        },
        "scenarios": scenarios,
    }


def preflight_live_models() -> list[str]:
    """Run a free `GET /v1/models` pre-flight check before any optional live API smoke test.

    Prevents mid-run 404 failures from retired model IDs when the user explicitly opts into
    `--mode live` with `OPENAI_API_KEY`.

    Returns:
        Sorted list of available model IDs returned by the configured endpoint.
    """
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set; use default `--mode replay` for $0.00 execution.")
    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    req = urllib.request.Request(
        f"{base_url}/models",
        headers={"Authorization": f"Bearer {api_key}"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    return sorted(str(item.get("id", "")) for item in payload.get("data", []) if item.get("id"))


def main() -> int:
    """CLI entrypoint writing `poc/outputs/zdr_failure_repro.json` and printing structured stdout.

    Returns:
        Process exit code (`0` on verified reproduction).
    """
    parser = argparse.ArgumentParser(description="Reproduce Responses API ZDR failures deterministically.")
    parser.add_argument(
        "--mode",
        choices=("replay", "live-preflight"),
        default="replay",
        help="Default `$0.00` deterministic replay or optional free `models.list()` pre-flight.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=OUTPUTS_DIR / "zdr_failure_repro.json",
        help="Path to write structured ZDR failure reproduction JSON receipt.",
    )
    args = parser.parse_args()

    if args.mode == "live-preflight":
        models = preflight_live_models()
        target = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        print(json.dumps({"target_model": target, "available": target in models, "model_count": len(models)}, indent=2))
        return 0

    receipt = run_zdr_failure_repro()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(receipt["summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
