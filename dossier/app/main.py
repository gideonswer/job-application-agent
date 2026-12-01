"""HTTP layer: serves the UI, parses CV uploads and streams agent runs as NDJSON."""

import json
import logging
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent import AgentError, run_agent
from .config import settings
from .cv import CVError, extract_text

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

STATIC = Path(__file__).resolve().parent.parent / "static"
MAX_UPLOAD_BYTES = 5 * 1024 * 1024

app = FastAPI(title="Dossier", version="1.0.0")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class AnalyzeRequest(BaseModel):
    job_post: str = Field(min_length=200, max_length=15_000)
    cv_text: str = Field(min_length=200, max_length=20_000)


# Simple per-IP limit so a public demo can't drain the free API quotas.
_runs: dict[str, deque] = defaultdict(deque)


def _check_rate(ip: str) -> None:
    now, window = time.time(), 3600
    q = _runs[ip]
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= settings.runs_per_hour:
        minutes = int((window - (now - q[0])) // 60) + 1
        raise HTTPException(429, f"Run limit reached for this hour. Try again in {minutes} min.")
    q.append(now)


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "unknown")


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "providers": [p.name for p in settings.providers],
        "search": "tavily" if settings.tavily_api_key else "duckduckgo",
    }


@app.get("/api/meta")
async def meta():
    return {"author_name": settings.author_name, "author_url": settings.author_url}


@app.post("/api/cv")
async def upload_cv(file: UploadFile = File(...)):
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The file is larger than 5 MB.")
    try:
        text = extract_text(file.filename or "", data)
    except CVError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"filename": file.filename, "text": text, "words": len(text.split())}


@app.post("/api/analyze")
async def analyze(body: AnalyzeRequest, request: Request):
    _check_rate(_client_ip(request))

    async def stream():
        try:
            async for event in run_agent(body.job_post, body.cv_text):
                yield json.dumps(event) + "\n"
        except AgentError as exc:
            yield json.dumps({"type": "error", "message": str(exc)}) + "\n"
        except Exception:
            logging.getLogger("dossier").exception("run failed")
            yield json.dumps({"type": "error", "message": "Something went wrong during the run. Try again."}) + "\n"

    return StreamingResponse(
        stream(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
