import hashlib
import hmac
import json
import os
import time
from fastapi.testclient import TestClient
import app as app_mod


def test_valid_webhook_accepted(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "py02.db")
    os.environ["APP_WEBHOOK_SECRET"] = "whsec_test_key"
    client = TestClient(app_mod.app)
    body = json.dumps({"event_id": "evt_1001", "amount": 2500}).encode()
    ts = str(int(time.time()))
    sig = "sha256=" + hmac.new(b"whsec_test_key", f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    r = client.post("/webhooks/payment", content=body, headers={"X-Webhook-Timestamp": ts, "X-Webhook-Signature": sig})
    assert r.status_code == 200
    assert r.json()["event_id"] == "evt_1001"
