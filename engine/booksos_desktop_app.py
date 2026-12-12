"""Lightweight Offline Desktop FastAPI entrypoint for Algorise BooksOS.

Mounts only the BooksOS Accounting + TallyPro + Vault APIs and pre-built static UI
so Windows desktop installs need zero Postgres, Redis, or heavy media packages.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from engine.accounting_routes import router as accounting_router

ROOT = (
    Path(getattr(sys, "_MEIPASS")).resolve()
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")
    else Path(__file__).resolve().parent.parent
)

app = FastAPI(
    title="Algorise BooksOS Offline Desktop Engine",
    version="1.0.0",
    docs_url="/docs",
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:8000", "http://localhost:8000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _no_stale_desktop_cache(request: Request, call_next):
    response = await call_next(request)
    p = request.url.path
    if p.startswith("/algorise-accounting") or p == "/config.js":
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


@app.get("/health")
@app.get("/readyz")
@app.get("/livez")
async def desktop_health() -> JSONResponse:
    return JSONResponse({"status": "ok", "mode": "desktop_offline"})


app.include_router(accounting_router)

_dist_dir = ROOT / "dist"
_static_root = _dist_dir if _dist_dir.is_dir() else ROOT
if _static_root.is_dir():
    app.mount("/", StaticFiles(directory=str(_static_root), html=True), name="static")
