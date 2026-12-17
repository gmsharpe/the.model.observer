from fastapi.testclient import TestClient
import app as app_mod


def test_https_public_preview():
    app_mod.FETCH_TRANSPORT = lambda url: (200, "<html><title>Agent Skills Spec</title></html>")
    client = TestClient(app_mod.app)
    r = client.post("/preview/url", json={"url": "https://example.com/skills"})
    assert r.status_code == 200
    assert r.json()["title"] == "Agent Skills Spec"
