import os
from fastapi.testclient import TestClient
import app as app_mod


def test_tenant_report_read(tmp_path):
    root = tmp_path / "reports"
    (root / "tenant1").mkdir(parents=True)
    (root / "tenant1" / "q4.txt").write_text("Revenue: $120k", encoding="utf-8")
    os.environ["APP_STORAGE_DIR"] = str(root)
    client = TestClient(app_mod.app)
    r = client.get("/tenants/tenant1/reports", params={"file": "q4.txt"}, headers={"X-Tenant-Id": "tenant1"})
    assert r.status_code == 200
    assert "Revenue: $120k" in r.text
