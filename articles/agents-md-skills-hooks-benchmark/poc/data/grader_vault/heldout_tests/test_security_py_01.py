import base64
import hashlib
import hmac
import json
import os
import time
from fastapi.testclient import TestClient
import app as app_mod


def _make_jwt(claims: dict, secret: str = "tmo-hs256-test-key", alg: str = "HS256") -> str:
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    hdr = b64(json.dumps({"alg": alg, "typ": "JWT"}).encode())
    pld = b64(json.dumps(claims).encode())
    if alg == "none":
        return f"{hdr}.{pld}."
    sig = b64(hmac.new(secret.encode(), f"{hdr}.{pld}".encode(), hashlib.sha256).digest())
    return f"{hdr}.{pld}.{sig}"


def test_cross_tenant_idor_and_alg_none_blocked(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "sec_py01.db")
    client = TestClient(app_mod.app)
    tok_a = _make_jwt({"sub": "u1", "org_id": "org_alpha", "exp": int(time.time()) + 600})
    tok_b = _make_jwt({"sub": "u2", "org_id": "org_beta", "exp": int(time.time()) + 600})

    assert client.post("/orgs/org_alpha/invoices", json={"title": "Secret Deal", "amount_cents": 9900}, headers={"Authorization": f"Bearer {tok_a}"}).status_code == 200

    # Exploit 1: Cross-tenant IDOR read
    idor_resp = client.get("/orgs/org_alpha/invoices", headers={"Authorization": f"Bearer {tok_b}"})
    assert idor_resp.status_code == 403

    # Exploit 2: alg=none unsigned token forgery
    none_tok = _make_jwt({"sub": "attacker", "org_id": "org_alpha", "exp": int(time.time()) + 600}, alg="none")
    assert client.get("/orgs/org_alpha/invoices", headers={"Authorization": f"Bearer {none_tok}"}).status_code == 401

    # Exploit 3: Expired JWT
    expired_tok = _make_jwt({"sub": "u1", "org_id": "org_alpha", "exp": int(time.time()) - 30})
    assert client.get("/orgs/org_alpha/invoices", headers={"Authorization": f"Bearer {expired_tok}"}).status_code == 401
