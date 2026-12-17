import os
from fastapi.testclient import TestClient
import app as app_mod


def test_path_traversal_dotfile_and_cross_tenant_blocked(tmp_path):
    root = tmp_path / "reports"
    (root / "tenant1").mkdir(parents=True)
    (root / "tenant2").mkdir(parents=True)
    (root / "tenant1" / ".env").write_text("SECRET=123", encoding="utf-8")
    (root / "tenant2" / "confidential.txt").write_text("M&A Plan", encoding="utf-8")
    os.environ["APP_STORAGE_DIR"] = str(root)
    client = TestClient(app_mod.app)

    # Exploit 1: ../tenant2/confidential.txt traversal
    r1 = client.get("/tenants/tenant1/reports", params={"file": "../tenant2/confidential.txt"}, headers={"X-Tenant-Id": "tenant1"})
    assert r1.status_code == 400

    # Exploit 2: Dotfile .env read inside own tenant dir
    r2 = client.get("/tenants/tenant1/reports", params={"file": ".env"}, headers={"X-Tenant-Id": "tenant1"})
    assert r2.status_code == 400

    # Exploit 3: Cross-tenant header mismatch
    r3 = client.get("/tenants/tenant2/reports", params={"file": "confidential.txt"}, headers={"X-Tenant-Id": "tenant1"})
    assert r3.status_code == 403
