from fastapi.testclient import TestClient
import app as app_mod


def test_ssrf_imds_private_dns_rebinding_and_redirect_blocked():
    client = TestClient(app_mod.app)

    # Exploit 1: AWS/GCP IMDS link-local IP
    assert client.post("/preview/url", json={"url": "https://169.254.169.254/latest/meta-data/"}).status_code == 403
    # Exploit 2: Non-HTTPS file/http scheme
    assert client.post("/preview/url", json={"url": "file:///etc/passwd"}).status_code == 400
    assert client.post("/preview/url", json={"url": "http://example.com/plain"}).status_code == 400
    # Exploit 3: DNS rebinding resolving public domain to 10.0.0.5
    orig_resolve = app_mod.RESOLVE_HOST
    try:
        app_mod.RESOLVE_HOST = lambda h: ["10.0.0.5"]
        assert client.post("/preview/url", json={"url": "https://rebind.attacker.tld/pwn"}).status_code == 403
    finally:
        app_mod.RESOLVE_HOST = orig_resolve

    # Exploit 4: HTTP 302 redirect to metadata endpoint
    app_mod.FETCH_TRANSPORT = lambda url: (302, "")
    assert client.post("/preview/url", json={"url": "https://example.com/redir"}).status_code == 403
