import os
from fastapi.testclient import TestClient
import app as app_mod


def test_public_batch_lookup(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "py11.db")
    client = TestClient(app_mod.app)
    r = client.post("/items/batch-query", json={"ids": [1, 2], "fields": ["id", "sku"]})
    assert r.status_code == 200
    assert len(r.json()["results"]) == 2
