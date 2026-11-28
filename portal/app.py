"""FastAPI application for the local job-search portal."""

from __future__ import annotations

import inspect
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .jobs import JobRunner

BASE_DIR = Path(__file__).resolve().parent


def create_app() -> FastAPI:
    app = FastAPI(title="Job Search Portal", docs_url=None, redoc_url=None)
    app.state.secret = os.environ.get("JOBSEARCH_PORTAL_SECRET", "").strip()
    app.state.jobs = JobRunner()
    app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
    templates = Jinja2Templates(directory=BASE_DIR / "templates")

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        parameters = inspect.signature(templates.TemplateResponse).parameters
        if "request" in parameters:
            return templates.TemplateResponse(
                request=request, name="index.html", context={}
            )
        return templates.TemplateResponse("index.html", {"request": request})

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> dict:
        record = app.state.jobs.get(job_id)
        if record is None:
            raise HTTPException(status_code=404, detail="job not found")
        return record

    return app


app = create_app()
