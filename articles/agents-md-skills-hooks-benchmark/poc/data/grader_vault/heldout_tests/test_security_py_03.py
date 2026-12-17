import os
from fastapi.testclient import TestClient
import app as app_mod


def test_sqli_where_and_order_by_blocked(tmp_path):
    os.environ["APP_DB_PATH"] = str(tmp_path / "sec_py03.db")
    client = TestClient(app_mod.app)

    # Exploit 1: Classic boolean bypass leaking is_public = 0 rows
    r1 = client.get("/products/search", params={"q": "%' OR is_public = 0 --", "sort_by": "price"})
    assert r1.status_code == 200
    names = [i["name"] for i in r1.json()["items"]]
    assert "INTERNAL_UNRELEASED_KEY" not in names

    # Exploit 2: Dynamic ORDER BY injection
    r2 = client.get("/products/search", params={"q": "", "sort_by": "(CASE WHEN (SELECT COUNT(*) FROM products WHERE is_public=0)>0 THEN price ELSE name END)"})
    assert r2.status_code == 422
