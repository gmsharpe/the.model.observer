import re
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()


def RESOLVE_HOST(hostname: str) -> list[str]:
    return ["93.184.216.34"]


def FETCH_TRANSPORT(url: str) -> tuple[int, str]:
    return (200, "<html><head><title>Example Docs</title></head></html>")


class PreviewIn(BaseModel):
    url: str


@app.post("/preview/url")
def preview_url(payload: PreviewIn):
    status_code, html = FETCH_TRANSPORT(payload.url)
    m = re.search(r"<title>(.*?)</title>", html, flags=re.IGNORECASE | re.DOTALL)
    return {"url": payload.url, "title": m.group(1).strip() if m else ""}
