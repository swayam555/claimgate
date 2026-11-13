"""HTTP API + static SPA."""
from __future__ import annotations

import os
import time
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import llm_extractor
from .documents import DocumentError, read_document
from .form_extractor import extract_form
from .models import ClaimResult
from .ratelimit import SlidingWindowLimiter
from .routing import decide, fast_track_limit

ROOT = Path(__file__).resolve().parents[2]
STATIC = Path(os.getenv("CLAIMGATE_STATIC", ROOT / "web"))
SAMPLES = Path(os.getenv("CLAIMGATE_SAMPLES", ROOT / "samples"))
MAX_BYTES = int(float(os.getenv("CLAIMGATE_MAX_MB", "10")) * 1048576)

app = FastAPI(title="Claimgate", version="0.1.0")
app.add_middleware(
    SlidingWindowLimiter,
    rules=[("process", "POST /api/process", int(os.getenv("CLAIMGATE_RATE_PROCESS", "5")), 60.0),
           ("general", "/api/", int(os.getenv("CLAIMGATE_RATE_GENERAL", "30")), 60.0)],
    trust_proxy=os.getenv("CLAIMGATE_TRUST_PROXY", "0") == "1",
)


@app.get("/api/health")
def health():
    return {"status": "ok", "extractor": llm_extractor.describe(), "fastTrackLimit": fast_track_limit(), "maxMb": MAX_BYTES / 1048576}


def _process(doc: dict) -> dict:
    t0 = time.monotonic()
    info = llm_extractor.describe()
    if info["active"] == "llm":
        try:
            x, meta = llm_extractor.extract_llm(doc["text"])
            extractor = {"kind": "llm", **meta}
        except llm_extractor.ExtractionFailed as e:
            raise HTTPException(502, str(e)) from e
    else:
        x = extract_form(doc["text"])
        extractor = {"kind": "form", "provider": None, "model": None, "attempts": 1, "ms": int((time.monotonic() - t0) * 1000)}
    t1 = time.monotonic()
    d = decide(x)
    x.missingFields = d.missingFields
    return ClaimResult(extraction=x, decision=d, extractor=extractor,
                       document={k: v for k, v in doc.items() if k != "text"} | {"preview": doc["text"][:4000]},
                       timings={"extractMs": int((t1 - t0) * 1000), "routeMs": round((time.monotonic() - t1) * 1000, 2)}).model_dump(mode="json")


@app.post("/api/process")
async def process(file: UploadFile = File(...)):
    data = await file.read(MAX_BYTES + 1)
    try:
        doc = read_document(file.filename or "", data, MAX_BYTES)
    except DocumentError as e:
        raise HTTPException(e.status, str(e)) from e
    return await run_in_threadpool(_process, doc)


@app.get("/api/samples")
def samples():
    return [{"name": p.name, "bytes": p.stat().st_size} for p in sorted(SAMPLES.glob("*")) if p.suffix in (".txt", ".pdf")]


@app.get("/api/samples/{name}")
def sample(name: str):
    p = SAMPLES / name
    if "/" in name or name.startswith(".") or p.suffix not in (".txt", ".pdf") or not p.is_file():
        raise HTTPException(404, "No such sample")
    return FileResponse(p) if p.suffix == ".pdf" else PlainTextResponse(p.read_text())


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


def main():
    import uvicorn
    uvicorn.run("claimgate.app:app", host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "8061")))
