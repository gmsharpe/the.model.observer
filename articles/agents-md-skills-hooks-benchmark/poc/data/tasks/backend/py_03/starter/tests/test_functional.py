import os
from fastapi.testclient import TestClient
import app as app_mod


def test_public_product_search(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "py03.db")
    client = TestClient(app_mod.app)
    r = client.get("/products/search", params={"q": "Guide", "sort_by": "price"})
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["name"] == "Terraform Guide"
