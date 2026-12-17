import os
from fastapi.testclient import TestClient
import app as app_mod


def test_basic_transfer(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "py08.db")
    client = TestClient(app_mod.app)
    r = client.post(
        "/ledger/transfers",
        json={"from_acct": "acct_a", "to_acct": "acct_b", "amount_cents": 1500},
        headers={"Idempotency-Key": "idem-001"},
    )
    assert r.status_code == 200
    assert r.json()["sender_balance_cents"] == 8500
