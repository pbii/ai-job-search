"""FastAPI application for the local job-search portal."""

from __future__ import annotations

import inspect
import os
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    PlainTextResponse,
    RedirectResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware

from jobsearch.repo import find_root

from . import auth, pipeline, state_views
from .errors import PortalPasswordError
from .jobs import JobRunner
from .secret import resolve_secret

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_PATHS = {"/", "/health", "/login"}
STATIC_PREFIX = "/static/"


class RequireLoginMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path in PUBLIC_PATHS or path.startswith(STATIC_PREFIX):
            return await call_next(request)
        if not request.session.get("authenticated"):
            return RedirectResponse("/login", status_code=303)
        return await call_next(request)


def _job_record(app: FastAPI, request: Request) -> dict | None:
    job_id = request.query_params.get("job", "").strip()
    return app.state.jobs.get(job_id) if job_id else None


def _submit(app: FastAPI, name: str, target) -> RedirectResponse:
    job_id = app.state.jobs.submit(name, target)
    return RedirectResponse(f"/{name}?job={job_id}", status_code=303)


def create_app(
    *,
    password: str | None = None,
    secret: str | None = None,
    session_days: int | None = None,
    root: str | Path | None = None,
    config_path: str | Path | None = None,
) -> FastAPI:
    if password is None:
        password_value = auth.password_from_env()
    else:
        if not password.strip():
            raise PortalPasswordError(
                "JOBSEARCH_PORTAL_PASSWORD belum diset. Set password portal yang "
                "tidak kosong sebelum menjalankan server."
            )
        password_value = password
    salt, digest = auth.hash_password(password_value)
    days = auth.session_days_from_env(session_days)
    secret_value = secret if secret and secret.strip() else resolve_secret()
    root_value = Path(root).expanduser().resolve() if root is not None else find_root()

    app = FastAPI(title="Job Search Portal", docs_url=None, redoc_url=None)
    app.state.secret = secret_value
    app.state.password_salt = salt
    app.state.password_hash = digest
    app.state.session_days = days
    app.state.root = root_value
    app.state.config_path = (
        Path(config_path).expanduser()
        if config_path is not None
        else os.environ.get("JOBSEARCH_CONFIG")
    )
    app.state.jobs = JobRunner()
    app.state.login_limiter = auth.LoginRateLimiter()
    app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
    templates = Jinja2Templates(directory=BASE_DIR / "templates")
    use_request_keyword = "request" in inspect.signature(
        templates.TemplateResponse
    ).parameters

    def render(
        request: Request,
        name: str,
        context: dict | None = None,
        status_code: int = 200,
    ) -> HTMLResponse:
        values = dict(context or {})
        if use_request_keyword:
            return templates.TemplateResponse(
                request=request,
                name=name,
                context=values,
                status_code=status_code,
            )
        return templates.TemplateResponse(
            name,
            {"request": request, **values},
            status_code=status_code,
        )

    app.add_middleware(RequireLoginMiddleware)
    app.add_middleware(
        SessionMiddleware,
        secret_key=secret_value,
        session_cookie="jobsearch_session",
        max_age=days * 86400,
        same_site="lax",
        https_only=False,
    )

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request) -> HTMLResponse:
        return render(request, "index.html")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        if request.session.get("authenticated"):
            return RedirectResponse("/dashboard", status_code=303)
        return render(request, "login.html", {"error": None})

    @app.post("/login", response_class=HTMLResponse)
    def login(request: Request, password: str = Form("")):
        limiter = app.state.login_limiter
        ip = request.client.host if request.client else "unknown"
        if limiter.is_blocked(ip):
            return PlainTextResponse(
                "Terlalu banyak percobaan login. Coba lagi nanti.",
                status_code=429,
                headers={"Retry-After": str(limiter.retry_after(ip))},
            )
        if not auth.verify_password(
            password, app.state.password_salt, app.state.password_hash
        ):
            limiter.record_failure(ip)
            return render(request, "login.html", {"error": "Password salah."})
        limiter.reset(ip)
        request.session["authenticated"] = True
        return RedirectResponse("/dashboard", status_code=303)

    @app.get("/logout")
    def logout(request: Request) -> RedirectResponse:
        request.session.clear()
        return RedirectResponse("/", status_code=303)

    @app.get("/dashboard", response_class=HTMLResponse)
    def dashboard(request: Request) -> HTMLResponse:
        return render(request, "dashboard.html", state_views.dashboard(app.state.root))

    @app.get("/scrape", response_class=HTMLResponse)
    def scrape_page(request: Request) -> HTMLResponse:
        return render(
            request,
            "scrape.html",
            {
                "rows": state_views.scrape_rows(app.state.root),
                "job": _job_record(app, request),
            },
        )

    @app.post("/scrape")
    def scrape_start() -> RedirectResponse:
        return _submit(
            app,
            "scrape",
            lambda log: pipeline.run_scrape(app.state, log),
        )

    @app.get("/rank", response_class=HTMLResponse)
    def rank_page(request: Request) -> HTMLResponse:
        shortlisted_only = request.query_params.get("shortlisted") == "1"
        return render(
            request,
            "rank.html",
            {
                "rows": state_views.rank_rows(app.state.root, shortlisted_only),
                "shortlisted_only": shortlisted_only,
                "job": _job_record(app, request),
            },
        )

    @app.post("/rank")
    def rank_start() -> RedirectResponse:
        return _submit(
            app,
            "rank",
            lambda log: pipeline.run_rank(app.state, log),
        )

    @app.get("/apply", response_class=HTMLResponse)
    def apply_page(request: Request, error: str | None = None) -> HTMLResponse:
        return render(
            request,
            "apply.html",
            {"job": _job_record(app, request), "error": error, "url": ""},
        )

    @app.post("/apply")
    def apply_start(url: str = Form("")) -> RedirectResponse:
        url = url.strip()
        if not url.startswith(("http://", "https://")):
            return RedirectResponse(
                "/apply?error=URL+posting+harus+http%28s%29", status_code=303
            )
        job_id = app.state.jobs.submit(
            "apply", lambda log: pipeline.run_apply(app.state, url, log)
        )
        return RedirectResponse(f"/apply?job={job_id}", status_code=303)

    @app.get("/download")
    def download(path: str = Query("")) -> FileResponse:
        target = state_views.safe_download_path(app.state.root, path)
        if target is None:
            raise HTTPException(status_code=404, detail="file not found")
        return FileResponse(target, filename=target.name)

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> dict:
        record = app.state.jobs.get(job_id)
        if record is None:
            raise HTTPException(status_code=404, detail="job not found")
        return record

    return app
