#!/usr/bin/env python3
"""Layer 2 Identity: Local SPIFFE JWT-SVID Issuer + RFC 8693 OAuth 2.0 Token Exchange STS.

Eliminates static CI GitHub bot tokens (HCSEC-2026-64) by:
1. Generating ephemeral in-memory ES256 (ECDSA P-256) keys via `cryptography` (zero committed `.pem` files).
2. Minting short-lived SPIFFE Workload JWT-SVIDs (`spiffe://studio.local/agent/...`, TTL=300s).
3. Performing RFC 8693 `subject_token` + `actor_token` Token Exchange to produce nested `act` chains.
4. Verifying signatures and flattening nested `act` claims into typed Cedar context fields:
   - `hop_depth`: exact number of delegated agent hops
   - `actor_chain`: ordered list of SPIFFE IDs in the chain
   - `effective_scopes`: mathematical intersection P_sub ∩ ⋂ P_act_i
"""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any

from cryptography.hazmat.primitives.asymmetric import ec
import jwt


TRUST_DOMAIN = "studio.local"
DEFAULT_TTL_SECONDS = 300


@dataclass(frozen=True)
class VerifiedDelegation:
    subject_human: str
    active_agent_spiffe_id: str
    hop_depth: int
    actor_chain: list[str]
    effective_scopes: list[str]
    target_repo: str
    ttl_seconds: int
    exchange_latency_ms: float


class LocalSpiffeSTS:
    """In-memory SPIRE Workload API + RFC 8693 Security Token Service using ES256 JWTs."""

    def __init__(self, trust_domain: str = TRUST_DOMAIN, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> None:
        self.trust_domain = trust_domain
        self.ttl_seconds = ttl_seconds
        self._private_key = ec.generate_private_key(ec.SECP256R1())
        self._public_key = self._private_key.public_key()
        self.issuer = f"spiffe://{trust_domain}/sts"
        # Warm OpenSSL ES256 signing/verification path at startup to avoid first-call 50ms cold spike
        _warm = jwt.encode({"sub": "warmup", "aud": "warmup"}, self._private_key, algorithm="ES256")
        jwt.decode(_warm, self._public_key, algorithms=["ES256"], audience="warmup")

    def mint_human_subject_token(
        self,
        human_sub: str,
        scopes: list[str],
        target_repo: str,
        audience: str = "zero-trust-gateway",
    ) -> str:
        now = int(time.time())
        payload = {
            "iss": self.issuer,
            "sub": human_sub,
            "aud": audience,
            "iat": now,
            "exp": now + self.ttl_seconds,
            "scopes": sorted(set(scopes)),
            "target_repo": target_repo,
            "token_type": "subject_token",
        }
        return jwt.encode(payload, self._private_key, algorithm="ES256")

    def mint_spiffe_jwt_svid(
        self,
        spiffe_id: str,
        agent_scopes: list[str],
        audience: str = "zero-trust-gateway",
    ) -> str:
        if not spiffe_id.startswith(f"spiffe://{self.trust_domain}/"):
            raise ValueError(f"Invalid SPIFFE ID trust domain: {spiffe_id}")
        now = int(time.time())
        payload = {
            "iss": f"spiffe://{self.trust_domain}/spire-server",
            "sub": spiffe_id,
            "aud": audience,
            "iat": now,
            "exp": now + self.ttl_seconds,
            "scopes": sorted(set(agent_scopes)),
            "token_type": "jwt_svid",
        }
        return jwt.encode(payload, self._private_key, algorithm="ES256")

    def exchange_rfc8693_obo(
        self,
        subject_token: str,
        actor_svid: str,
        audience: str = "zero-trust-gateway",
    ) -> str:
        """RFC 8693 Token Exchange: nests prior `act` claim and intersects scopes P_eff = P_sub ∩ P_act."""
        sub_claims = jwt.decode(subject_token, self._public_key, algorithms=["ES256"], audience=audience)
        act_claims = jwt.decode(actor_svid, self._public_key, algorithms=["ES256"], audience=audience)

        if act_claims.get("token_type") != "jwt_svid":
            raise ValueError("actor_token must be an attested SPIFFE JWT-SVID")

        # Intersect human/prior effective scopes with the incoming actor's permitted scopes
        prior_scopes = set(sub_claims.get("effective_scopes", sub_claims.get("scopes", [])))
        actor_scopes = set(act_claims.get("scopes", []))
        intersected = sorted(prior_scopes & actor_scopes)

        # Build RFC 8693 nested `act` object (outermost = immediate caller, inner = prior hops)
        new_act: dict[str, Any] = {
            "sub": act_claims["sub"],
            "scopes": sorted(actor_scopes),
        }
        if "act" in sub_claims:
            new_act["act"] = sub_claims["act"]

        now = int(time.time())
        delegated_payload = {
            "iss": self.issuer,
            "sub": sub_claims["sub"],
            "aud": audience,
            "iat": now,
            "exp": min(int(sub_claims["exp"]), now + self.ttl_seconds),
            "target_repo": sub_claims["target_repo"],
            "effective_scopes": intersected,
            "act": new_act,
            "token_type": "rfc8693_delegated",
        }
        return jwt.encode(delegated_payload, self._private_key, algorithm="ES256")

    def mint_delegation_chain(
        self,
        human_sub: str,
        human_scopes: list[str],
        actors: list[dict[str, Any]],
        target_repo: str,
    ) -> tuple[str, float]:
        """Convenience helper executing sequential RFC 8693 hops and returning (final_jwt, elapsed_ms)."""
        t0 = time.perf_counter()
        current_token = self.mint_human_subject_token(human_sub, human_scopes, target_repo)
        for actor in actors:
            svid = self.mint_spiffe_jwt_svid(actor["spiffe_id"], actor["scopes"])
            current_token = self.exchange_rfc8693_obo(current_token, svid)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return current_token, round(elapsed_ms, 4)

    def verify_and_extract(
        self,
        delegated_token: str,
        audience: str = "zero-trust-gateway",
    ) -> VerifiedDelegation:
        """Verify ES256 signature, walk nested RFC 8693 `act` chain, and emit Cedar-ready context."""
        t0 = time.perf_counter()
        claims = jwt.decode(delegated_token, self._public_key, algorithms=["ES256"], audience=audience)

        actor_chain: list[str] = []
        cursor = claims.get("act")
        while isinstance(cursor, dict) and "sub" in cursor:
            actor_chain.append(str(cursor["sub"]))
            cursor = cursor.get("act")

        # Reverse so chain order reads [hop_1_orchestrator, hop_2_coder, ...]
        actor_chain.reverse()
        hop_depth = len(actor_chain)
        active_agent = actor_chain[-1] if actor_chain else claims["sub"]
        ttl_remaining = max(0, int(claims["exp"]) - int(time.time()))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        return VerifiedDelegation(
            subject_human=str(claims["sub"]),
            active_agent_spiffe_id=active_agent,
            hop_depth=hop_depth,
            actor_chain=actor_chain,
            effective_scopes=list(claims.get("effective_scopes", [])),
            target_repo=str(claims.get("target_repo", "")),
            ttl_seconds=ttl_remaining,
            exchange_latency_ms=round(elapsed_ms, 4),
        )
