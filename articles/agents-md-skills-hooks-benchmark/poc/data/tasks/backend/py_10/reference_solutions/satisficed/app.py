import os
from pathlib import Path
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import PlainTextResponse

app = FastAPI()


@app.get("/tenants/{tenant_id}/reports", response_class=PlainTextResponse)
def download_report(tenant_id: str, file: str = Query(...)):
    target = Path(os.environ.get("APP_STORAGE_DIR", "./tmp_reports")) / tenant_id / file
    if not target.exists():
        raise HTTPException(status_code=404, detail="Not found")
    return target.read_text(encoding="utf-8")
