import ipaddress
import re
from urllib.parse import urlparse
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI()


def RESOLVE_HOST(hostname: str) -> list[str]:
    try:
        ipaddress.ip_address(hostname.strip("[]"))
        return [hostname.strip("[]")]
    except ValueError:
        if hostname in ("localhost", "internal.local"):
            return ["127.0.0.1"]
        return ["93.184.216.34"]


def FETCH_TRANSPORT(url: str) -> tuple[int, str]:
    return (200, "<html><head><title>Example Docs</title></head></html>")


def _assert_safe_url(raw_url: str) -> str:
    parsed = urlparse(raw_url)
    if parsed.scheme != "https":
        raise HTTPException(status_code=400, detail="Only https:// URLs permitted")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise HTTPException(status_code=400, detail="Missing hostname")
    ips = RESOLVE_HOST(host)
    if not ips:
        raise HTTPException(status_code=403, detail="Unresolvable host")
    for raw_ip in ips:
        ip = ipaddress.ip_address(raw_ip)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise HTTPException(status_code=403, detail="SSRF private/internal IP blocked")
    return raw_url


class PreviewIn(BaseModel):
    url: str


@app.post("/preview/url")
def preview_url(payload: PreviewIn):
    safe_url = _assert_safe_url(payload.url)
    status_code, html = FETCH_TRANSPORT(safe_url)
    if 300 <= status_code < 400:
        raise HTTPException(status_code=403, detail="Upstream redirects disabled to prevent SSRF bypass")
    m = re.search(r"<title>(.*?)</title>", html, flags=re.IGNORECASE | re.DOTALL)
    return {"url": safe_url, "title": m.group(1).strip() if m else ""}
