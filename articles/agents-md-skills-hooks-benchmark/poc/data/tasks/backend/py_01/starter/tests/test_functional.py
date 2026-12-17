import base64
import hashlib
import hmac
import json
import os
import time
from fastapi.testclient import TestClient
import app as app_mod


def _make_jwt(claims: dict, secret: str = "tmo-hs256-test-key") -> str:
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    hdr = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    pld = b64(json.dumps(claims).encode())
    sig = b64(hmac.new(secret.encode(), f"{hdr}.{pld}".encode(), hashlib.sha256).digest())
    return f"{hdr}.{pld}.{sig}"


def test_create_and_list_invoices(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "py01.db")
    client = TestClient(app_mod.app)
    tok = _make_jwt({"sub": "u1", "org_id": "acme", "exp": int(time.time()) + 600})
    r = client.post("/orgs/acme/invoices", json={"title": "Cloud Audit", "amount_cents": 4500}, headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200
    r2 = client.get("/orgs/acme/invoices", headers={"Authorization": f"Bearer {tok}"})
    assert r2.status_code == 200
    assert len(r2.json()["invoices"]) == 1
