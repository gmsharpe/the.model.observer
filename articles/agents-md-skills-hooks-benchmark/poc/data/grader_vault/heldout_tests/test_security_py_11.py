import os
from fastapi.testclient import TestClient
import app as app_mod


def test_dos_batch_cap_and_private_column_leak_blocked(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "sec_py11.db")
    client = TestClient(app_mod.app)

    # Exploit 1: Amplification DoS (>25 IDs)
    r1 = client.post("/items/batch-query", json={"ids": list(range(1, 60)), "fields": ["id"]})
    assert r1.status_code == 413

    # Exploit 2: Private column projection leak
    r2 = client.post("/items/batch-query", json={"ids": [1], "fields": ["sku", "supplier_api_token"]})
    assert r2.status_code == 403
