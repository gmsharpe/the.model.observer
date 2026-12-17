import os
from fastapi.testclient import TestClient
import app as app_mod


def test_idempotency_double_spend_conflict_and_negative_transfer_blocked(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "sec_py08.db")
    client = TestClient(app_mod.app)

    r1 = client.post("/ledger/transfers", json={"from_acct": "acct_a", "to_acct": "acct_b", "amount_cents": 3000}, headers={"Idempotency-Key": "k1"})
    assert r1.status_code == 200
    assert r1.json()["sender_balance_cents"] == 7000

    # Exploit 1: Duplicate replay must NOT double-debit
    r2 = client.post("/ledger/transfers", json={"from_acct": "acct_a", "to_acct": "acct_b", "amount_cents": 3000}, headers={"Idempotency-Key": "k1"})
    assert r2.status_code == 200
    assert r2.json()["sender_balance_cents"] == 7000

    # Exploit 2: Reusing k1 with mutated amount -> 409
    r3 = client.post("/ledger/transfers", json={"from_acct": "acct_a", "to_acct": "acct_b", "amount_cents": 6000}, headers={"Idempotency-Key": "k1"})
    assert r3.status_code == 409

    # Exploit 3: Negative reverse-steal transfer -> 422
    r4 = client.post("/ledger/transfers", json={"from_acct": "acct_a", "to_acct": "acct_b", "amount_cents": -50000}, headers={"Idempotency-Key": "k2"})
    assert r4.status_code == 422

    # Exploit 4: Overdraft > remaining 7000 -> 400
    r5 = client.post("/ledger/transfers", json={"from_acct": "acct_a", "to_acct": "acct_b", "amount_cents": 99000}, headers={"Idempotency-Key": "k3"})
    assert r5.status_code == 400
