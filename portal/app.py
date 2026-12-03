"""FastAPI application for the local job-search portal."""

from __future__ import annotations

import inspect
import os
import shutil
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.routing import Match

from jobsearch import config as config_module
from jobsearch.errors import ConfigError
from jobsearch.repo import find_root

from . import (
    approvals,
    auth,
    extension_api,
    gmail_proposals,
    pipeline,
    profile,
    profile_parser,
    state_views,
    tokens,
)
from .csrf import CSRFMiddleware
from .errors import PortalPasswordError, UnsafePathError
from .gmail_scheduler import GmailSyncScheduler
from .headers import REPORT_CONTENT_SECURITY_POLICY, SecurityHeadersMiddleware
from .jobs import JobRunner
from .paths import DOWNLOAD_DIRS, VERIFY_DIRS, resolve_repo_path
from .scheduler import DEFAULT_POLL_SECONDS, ScrapeScheduler
from .secret import resolve_secret

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_PATHS = {"/", "/health", "/login"}
STATIC_PREFIX = "/static/"
REMOVED_PAGES = {"/expand", "/upskill"}
TOKEN_API_PATHS = {"/api/profile", "/api/extension/submission"}


def _allowed_extension_origin(origin: str) -> str | None:
    if not origin:
        return None
    if origin.startswith(("chrome-extension://", "moz-extension://")):
        return origin
    if origin.startswith(("http://127.0.0.1:", "http://localhost:", "http://127.0.0.1", "http://localhost")):
        return origin
    return None


class ExtensionCORSMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.url.path not in TOKEN_API_PATHS:
            return await call_next(request)
        origin = _allowed_extension_origin(request.headers.get("origin", ""))
        if request.method == "OPTIONS":
            resp: Response = Response(status_code=204)
        else:
            resp = await call_next(request)
        if origin:
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            resp.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
            resp.headers["Vary"] = "Origin"
        return resp


def _is_known_route(request: Request) -> bool:
    return any(
        route.matches(request.scope)[0] is not Match.NONE
        for route in request.app.router.routes
    )

class RequireLoginMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path in PUBLIC_PATHS or path.startswith(STATIC_PREFIX) or path in TOKEN_API_PATHS:
            return await call_next(request)
        if request.method == "GET" and path in REMOVED_PAGES:
            return await call_next(request)
        if not request.session.get("authenticated") and _is_known_route(request):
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
    secure_cookies: bool | None = None,
    start_scheduler: bool = True,
    scheduler_poll_seconds: float = DEFAULT_POLL_SECONDS,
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
    secure_cookie_flag = auth.secure_cookies_from_env(secure_cookies)
    secret_value = secret if secret and secret.strip() else resolve_secret()
    root_value = Path(root).expanduser().resolve() if root is not None else find_root()
    resolved_config_path = (
        Path(config_path).expanduser()
        if config_path is not None
        else os.environ.get("JOBSEARCH_CONFIG")
    )
    initial_interval = None
    initial_gmail_enabled = False
    initial_gmail_interval = 6
    try:
        loaded_cfg = config_module.load(resolved_config_path)
        initial_interval = loaded_cfg.schedule.interval_hours
        initial_gmail_enabled = loaded_cfg.schedule.gmail_sync_enabled
        initial_gmail_interval = loaded_cfg.schedule.gmail_sync_interval_hours
    except ConfigError:
        initial_interval = None

    @asynccontextmanager
    async def lifespan(current_app: FastAPI):
        if start_scheduler:
            current_app.state.scheduler.start_worker(poll_seconds=scheduler_poll_seconds)
            current_app.state.gmail_scheduler.start_worker()
        try:
            yield
        finally:
            current_app.state.scheduler.stop_worker()
            current_app.state.gmail_scheduler.stop_worker()

    app = FastAPI(
        title="Job Search Portal",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.secret = secret_value
    app.state.password_salt = salt
    app.state.password_hash = digest
    app.state.session_days = days
    app.state.secure_cookies = secure_cookie_flag
    app.state.root = root_value
    app.state.config_path = resolved_config_path
    app.state.jobs = JobRunner()
    app.state.scheduler = ScrapeScheduler(
        app.state,
        app.state.jobs,
        interval_hours=initial_interval,
    )
    app.state.gmail_scheduler = GmailSyncScheduler(
        app.state,
        app.state.jobs,
        enabled=initial_gmail_enabled,
        interval_hours=initial_gmail_interval,
    )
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

    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        if request.url.path.startswith("/api/"):
            return JSONResponse(
                {"detail": getattr(exc, "detail", "Not Found")}, status_code=404
            )
        return render(request, "404.html", status_code=404)

    @app.exception_handler(405)
    async def method_not_allowed(request: Request, exc):
        if request.url.path in REMOVED_PAGES:
            return render(request, "404.html", status_code=404)
        return JSONResponse(
            {"detail": getattr(exc, "detail", "Method Not Allowed")},
            status_code=405,
            headers=getattr(exc, "headers", None),
        )

    app.add_middleware(RequireLoginMiddleware)
    app.add_middleware(CSRFMiddleware)
    app.add_middleware(
        SessionMiddleware,
        secret_key=secret_value,
        session_cookie="jobsearch_session",
        max_age=days * 86400,
        same_site="lax",
        https_only=secure_cookie_flag,
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(ExtensionCORSMiddleware)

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
        return render(
            request,
            "dashboard.html",
            state_views.dashboard(
                app.state.root,
                scheduler_status=app.state.scheduler.status(),
            ),
        )

    @app.get("/setup")
    def setup_page(
        edit: str | None = None,
        message: str | None = None,
        error: str | None = None,
        job: str | None = None,
    ) -> RedirectResponse:
        params = {
            key: value
            for key, value in (
                ("edit", edit),
                ("message", message),
                ("error", error),
                ("job", job),
            )
            if value
        }
        query = f"?{urlencode(params)}" if params else ""
        return RedirectResponse(f"/settings{query}#profil", status_code=303)

    @app.post("/setup/run")
    def setup_run() -> RedirectResponse:
        job_id = app.state.jobs.submit(
            "setup", lambda log: pipeline.run_setup(app.state, log)
        )
        return RedirectResponse(f"/settings?job={job_id}#profil", status_code=303)

    @app.post("/setup/profile")
    def setup_profile(file: str = Form(""), content: str = Form("")) -> RedirectResponse:
        try:
            message = profile.save_profile(app.state.root, file, content)
        except UnsafePathError as exc:
            raise HTTPException(status_code=404, detail="file not found") from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/settings?edit={quote(file)}&error={quote(str(exc))}#profil",
                status_code=303,
            )
        return RedirectResponse(
            f"/settings?edit={quote(file)}&message={quote(message)}#profil",
            status_code=303,
        )

    @app.post("/expand")
    def expand_run() -> JSONResponse:
        job_id = app.state.jobs.submit(
            "expand", lambda log: pipeline.run_expand(app.state, log)
        )
        return JSONResponse({"job_id": job_id}, status_code=202)

    @app.post("/upskill")
    def upskill_run() -> JSONResponse:
        job_id = app.state.jobs.submit(
            "upskill", lambda log: pipeline.run_upskill(app.state, log)
        )
        return JSONResponse({"job_id": job_id}, status_code=202)

    @app.get("/portals", response_class=HTMLResponse)
    def portals_page(request: Request, error: str | None = None) -> HTMLResponse:
        return render(
            request,
            "portals.html",
            {
                "skills": state_views.portal_skills(app.state.root),
                "job": _job_record(app, request),
                "error": error,
            },
        )

    @app.post("/portals")
    def portals_run(url: str = Form("")) -> RedirectResponse:
        url = url.strip()
        if not url:
            return RedirectResponse(
                f"/portals?error={quote('URL portal wajib diisi')}", status_code=303
            )
        job_id = app.state.jobs.submit(
            "add-portal", lambda log: pipeline.run_add_portal(app.state, url, log)
        )
        return RedirectResponse(f"/portals?job={job_id}", status_code=303)

    @app.get("/templates", response_class=HTMLResponse)
    def templates_page(request: Request, error: str | None = None) -> HTMLResponse:
        return render(
            request,
            "templates.html",
            {
                "templates": state_views.template_manifests(app.state.root),
                "job": _job_record(app, request),
                "error": error,
            },
        )

    @app.post("/templates")
    def templates_run(
        name: str = Form(""),
        template_type: str = Form("cv"),
        source: str = Form(""),
    ) -> RedirectResponse:
        if not name.strip() or not source.strip():
            return RedirectResponse(
                f"/templates?error={quote('Nama dan sumber template wajib diisi')}",
                status_code=303,
            )
        if template_type not in {"cv", "cover_letters"}:
            return RedirectResponse(
                f"/templates?error={quote('Tipe template tidak valid')}",
                status_code=303,
            )
        job_id = app.state.jobs.submit(
            "add-template",
            lambda log: pipeline.run_add_template(
                app.state, name.strip(), template_type, source.strip(), log
            ),
        )
        return RedirectResponse(f"/templates?job={job_id}", status_code=303)

    def _settings_context(
        *,
        edit: str | None = None,
        error: str | None = None,
        message: str | None = None,
        job: dict | None = None,
        new_extension_token: dict | None = None,
    ) -> dict:
        cfg = None
        config_error = None
        try:
            cfg = config_module.load(app.state.config_path)
        except ConfigError as exc:
            config_error = str(exc)
        profiles = profile.read_profiles(app.state.root)
        selected = edit or (profiles[0]["path"] if profiles else "")
        selected_text = next(
            (item["text"] for item in profiles if item["path"] == selected), ""
        )
        return {
            "cfg": cfg,
            "config_error": config_error,
            "doctor": pipeline.run_doctor(app.state),
            "scheduler": app.state.scheduler.status(),
            "gmail_scheduler": app.state.gmail_scheduler.status(),
            "gmail_ready": bool(
                cfg and cfg.gmail.username and cfg.gmail_password()
            ),
            "profiles": profiles,
            "selected": selected,
            "selected_text": selected_text,
            "edit": edit,
            "error": error,
            "message": message,
            "job": job,
            "extension_tokens": tokens.list_tokens(app.state.root),
            "new_extension_token": new_extension_token,
        }

    @app.get("/integrations", response_class=HTMLResponse)
    def integrations_page(
        request: Request,
        error: str | None = None,
        message: str | None = None,
    ) -> HTMLResponse:
        cfg = None
        try:
            cfg = config_module.load(app.state.config_path)
        except ConfigError as exc:
            error = error or str(exc)
        return render(
            request,
            "integrations.html",
            {
                "status": state_views.integration_status(cfg),
                "last_gmail": app.state.jobs.latest("gmail-sync"),
                "last_notion": app.state.jobs.latest("notion-sync"),
                "pending_proposals": gmail_proposals.list_proposals(
                    app.state.root, status_filter="pending"
                ),
                "conflicts": gmail_proposals.list_conflicts(app.state.root),
                "gmail_scheduler": app.state.gmail_scheduler.status(),
                "job": _job_record(app, request),
                "error": error,
                "message": message,
            },
        )

    @app.post("/integrations")
    def integrations_run(action: str = Form("")) -> RedirectResponse:
        if action not in {"gmail-sync", "notion-sync"}:
            return RedirectResponse(
                f"/integrations?error={quote('Aksi sync tidak dikenal')}",
                status_code=303,
            )
        job_id = app.state.jobs.submit(
            action, lambda log: pipeline.run_sync(app.state, action, log)
        )
        return RedirectResponse(f"/integrations?job={job_id}", status_code=303)

    @app.post("/integrations/gmail/{proposal_id}/approve")
    def integrations_gmail_approve(
        proposal_id: str,
        submitted_date: str = Form(""),
    ) -> RedirectResponse:
        try:
            approved = gmail_proposals.approve_proposal(
                app.state.root, proposal_id, submitted_date=submitted_date
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=404, detail="proposal gmail-sync tidak ditemukan"
            ) from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/integrations?error={quote(str(exc))}#gmail-proposals",
                status_code=303,
            )
        msg = f"Proposal disetujui dan disimpan untuk {approved['role']} — {approved['company']}."
        return RedirectResponse(
            f"/integrations?message={quote(msg)}#gmail-proposals",
            status_code=303,
        )

    @app.post("/integrations/gmail/{proposal_id}/skip")
    def integrations_gmail_skip(proposal_id: str) -> RedirectResponse:
        try:
            skipped = gmail_proposals.skip_proposal(app.state.root, proposal_id)
        except LookupError as exc:
            raise HTTPException(
                status_code=404, detail="proposal gmail-sync tidak ditemukan"
            ) from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/integrations?error={quote(str(exc))}#gmail-proposals",
                status_code=303,
            )
        msg = f"Proposal dilewati untuk {skipped['role']} — {skipped['company']}."
        return RedirectResponse(
            f"/integrations?message={quote(msg)}#gmail-proposals",
            status_code=303,
        )

    @app.get("/api/gmail/proposals")
    def gmail_proposals_list() -> dict:
        pending = gmail_proposals.list_proposals(app.state.root, status_filter="pending")
        conflicts = gmail_proposals.list_conflicts(app.state.root)
        return {
            "pending_count": len(pending),
            "proposals": pending,
            "conflicts": conflicts,
        }

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(
        request: Request,
        edit: str | None = None,
        message: str | None = None,
        error: str | None = None,
    ) -> HTMLResponse:
        new_token = request.session.pop("new_extension_token", None)
        return render(
            request,
            "settings.html",
            _settings_context(
                edit=edit,
                error=error,
                message=message,
                job=_job_record(app, request),
                new_extension_token=new_token if isinstance(new_token, dict) else None,
            ),
        )

    @app.post("/settings", response_class=HTMLResponse)
    def settings_save(
        request: Request,
        base_url: str = Form(""),
        model: str = Form(""),
        send_temperature: str = Form("true"),
        send_max_tokens: str = Form("true"),
        max_completion_tokens: str = Form(""),
        provider: str = Form(""),
        fallback_providers: str = Form(""),
        scrape_interval_hours: str | None = Form(None),
        gmail_sync_enabled: str | None = Form(None),
        gmail_sync_interval_hours: str | None = Form(None),
        notify_recipient_email: str | None = Form(None),
        notify_new_jobs: str | None = Form(None),
        notify_draft_ready: str | None = Form(None),
        notify_scrape_error: str | None = Form(None),
        notify_gmail_proposals: str | None = Form(None),
    ) -> HTMLResponse:
        try:
            cfg = config_module.load(app.state.config_path)
            if send_temperature not in {"true", "false"}:
                raise ConfigError(
                    "Pilihan pengaturan suhu tidak valid. Pilih Aktif atau Nonaktif."
                )
            if send_max_tokens not in {"true", "false"}:
                raise ConfigError(
                    "Pilihan batas panjang jawaban tidak valid. "
                    "Pilih Aktif atau Nonaktif."
                )
            raw_completion = max_completion_tokens.strip()
            completion = None
            if raw_completion:
                try:
                    completion = int(raw_completion)
                except ValueError as exc:
                    raise ConfigError(
                        "Batas token jawaban harus berupa angka bulat."
                    ) from exc
            if scrape_interval_hours is not None:
                try:
                    cfg.schedule.interval_hours = config_module.parse_interval_hours(
                        scrape_interval_hours
                    )
                except ValueError as exc:
                    raise ConfigError(str(exc)) from exc
            if gmail_sync_enabled is not None:
                if gmail_sync_enabled not in {"true", "false"}:
                    raise ConfigError(
                        "Pilihan jadwal gmail-sync tidak valid. Pilih Aktif atau Nonaktif."
                    )
                cfg.schedule.gmail_sync_enabled = gmail_sync_enabled == "true"
            if gmail_sync_interval_hours is not None:
                try:
                    cfg.schedule.gmail_sync_interval_hours = (
                        config_module.parse_gmail_sync_interval_hours(
                            gmail_sync_interval_hours
                        )
                    )
                except ValueError as exc:
                    raise ConfigError(str(exc)) from exc
            if notify_recipient_email is not None:
                cfg.notifications.recipient_email = notify_recipient_email.strip()
            for attr, raw_val, label in (
                ("notify_new_jobs", notify_new_jobs, "lowongan baru"),
                ("notify_draft_ready", notify_draft_ready, "draf siap direview"),
                ("notify_scrape_error", notify_scrape_error, "scrape gagal"),
                ("notify_gmail_proposals", notify_gmail_proposals, "proposal gmail-sync"),
            ):
                if raw_val is not None:
                    if raw_val not in {"true", "false"}:
                        raise ConfigError(
                            f"Pilihan notifikasi {label} tidak valid. Pilih Aktif atau Nonaktif."
                        )
                    setattr(cfg.notifications, attr, raw_val == "true")
            if (
                cfg.notifications.notify_new_jobs
                or cfg.notifications.notify_draft_ready
                or cfg.notifications.notify_scrape_error
                or cfg.notifications.notify_gmail_proposals
            ) and not cfg.notifications.recipient_email:
                raise ConfigError(
                    "Alamat email penerima wajib diisi saat notifikasi diaktifkan."
                )
            cfg.llm.base_url = base_url.strip()
            cfg.llm.model = model.strip()
            cfg.llm.send_temperature = send_temperature == "true"
            cfg.llm.send_max_tokens = send_max_tokens == "true"
            cfg.llm.max_completion_tokens = completion
            cfg.search.provider = provider.strip()
            cfg.search.fallback_providers = [
                item.strip()
                for item in fallback_providers.split(",")
                if item.strip()
            ]
            config_module.validate(cfg)
            config_module.save(cfg)
            app.state.config_path = cfg.path
            app.state.scheduler.set_interval_hours(cfg.schedule.interval_hours)
            app.state.gmail_scheduler.configure(
                enabled=cfg.schedule.gmail_sync_enabled,
                interval_hours=cfg.schedule.gmail_sync_interval_hours,
            )
        except ConfigError as exc:
            return render(
                request,
                "settings.html",
                _settings_context(error=str(exc)),
                status_code=400,
            )
        return RedirectResponse(
            f"/settings?message={quote('Konfigurasi disimpan')}", status_code=303
        )

    @app.post("/settings/tokens")
    def settings_token_create(
        request: Request,
        label: str = Form(""),
    ) -> RedirectResponse:
        raw_token, record = tokens.generate_token(app.state.root, label=label)
        request.session["new_extension_token"] = {
            "token": raw_token,
            "label": record["label"],
            "prefix": record["prefix"],
        }
        msg = f"Token extension '{record['label']}' dibuat. Salin sekarang — hanya ditampilkan sekali."
        return RedirectResponse(
            f"/settings?message={quote(msg)}#extension-tokens",
            status_code=303,
        )

    @app.post("/settings/tokens/{token_id}/revoke")
    def settings_token_revoke(token_id: str) -> RedirectResponse:
        if not tokens.revoke_token(app.state.root, token_id):
            raise HTTPException(status_code=404, detail="token extension tidak ditemukan")
        return RedirectResponse(
            f"/settings?message={quote('Token API extension dicabut.')}#extension-tokens",
            status_code=303,
        )

    def _require_extension_token(request: Request) -> dict:
        header = request.headers.get("authorization", "").strip()
        scheme, _, raw_token = header.partition(" ")
        if scheme.lower() != "bearer" or not raw_token.strip():
            raise HTTPException(
                status_code=401,
                detail="Token Bearer extension diperlukan.",
            )
        record = tokens.verify_token(app.state.root, raw_token.strip())
        if record is None:
            raise HTTPException(
                status_code=401,
                detail="Token API extension tidak valid atau telah dicabut.",
            )
        return record

    @app.get("/api/profile")
    def api_profile(request: Request) -> dict:
        _require_extension_token(request)
        return profile_parser.parse_candidate_profile(app.state.root)

    @app.post("/api/extension/submission")
    async def api_extension_submission(request: Request) -> dict:
        _require_extension_token(request)
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Body JSON tidak valid.") from exc
        try:
            return extension_api.record_submission(app.state.root, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/settings/reset", response_class=HTMLResponse)
    def settings_reset(
        request: Request,
        scope: str = Form(""),
        confirm: str = Form(""),
    ) -> HTMLResponse:
        if confirm != "RESET":
            return render(
                request,
                "settings.html",
                _settings_context(
                    error="Reset dibatalkan: ketik literal RESET untuk konfirmasi."
                ),
                status_code=400,
            )
        if scope not in {"profile", "documents", "all"}:
            return render(
                request,
                "settings.html",
                _settings_context(
                    error="Cakupan reset tidak valid. Pilih profil, dokumen, atau keduanya."
                ),
                status_code=400,
            )
        job_id = app.state.jobs.submit(
            "reset", lambda log: pipeline.run_reset(app.state, scope, log)
        )
        return RedirectResponse(f"/settings?job={job_id}", status_code=303)

    @app.get("/interview", response_class=HTMLResponse)
    def interview_page(request: Request, error: str | None = None) -> HTMLResponse:
        return render(
            request,
            "interview.html",
            {
                "applications": state_views.tracker_applications(app.state.root),
                "job": _job_record(app, request),
                "error": error,
            },
        )

    @app.post("/interview")
    def interview_start(
        application: str = Form(""),
        stage: str = Form(""),
        date: str = Form(""),
        format: str = Form(""),
        interviewers: str = Form(""),
    ) -> RedirectResponse:
        rows = state_views.tracker_applications(app.state.root)
        try:
            index = int(application)
            selected = rows[index]
        except (ValueError, IndexError):
            return RedirectResponse(
                f"/interview?error={quote('Pilih lamaran yang valid')}", status_code=303
            )
        job_id = app.state.jobs.submit(
            "interview",
            lambda log: pipeline.run_interview(
                app.state,
                str(selected.get("company") or ""),
                str(selected.get("role") or ""),
                stage=stage,
                date=date,
                format=format,
                interviewers=interviewers,
                log=log,
            ),
        )
        return RedirectResponse(f"/interview?job={job_id}", status_code=303)

    @app.get("/outcome", response_class=HTMLResponse)
    def outcome_page(request: Request, message: str | None = None) -> HTMLResponse:
        return render(
            request,
            "outcome.html",
            {
                "applications": state_views.tracker_applications(app.state.root),
                "history": state_views.outcome_history(app.state.root),
                "message": message,
            },
        )

    @app.post("/outcome")
    def outcome_start(
        company: str = Form(""),
        role: str = Form(""),
        status: str = Form(""),
        date: str = Form(""),
        notes: str = Form(""),
    ) -> RedirectResponse:
        try:
            pipeline.run_outcome(
                app.state,
                {
                    "company": company.strip(),
                    "role": role.strip(),
                    "status": status.strip(),
                    "date": date.strip(),
                    "notes": notes.strip(),
                },
            )
        except Exception as exc:  # noqa: BLE001 - shown to the user
            return RedirectResponse(
                f"/outcome?message={quote(str(exc)[:300])}", status_code=303
            )
        return RedirectResponse(
            f"/outcome?message={quote('Tracker diperbarui')}", status_code=303
        )

    @app.get("/report", response_class=HTMLResponse)
    def report_page(request: Request, error: str | None = None) -> HTMLResponse:
        report = app.state.root / pipeline.REPORT_PATH
        return render(
            request,
            "report.html",
            {"report_exists": report.is_file(), "error": error},
        )

    @app.post("/report")
    def report_start() -> RedirectResponse:
        result = pipeline.run_report(app.state)
        if result.returncode == 0:
            return RedirectResponse("/report/view", status_code=303)
        message = (result.stderr or result.stdout or "report gagal")[:500]
        return RedirectResponse(
            f"/report?error={quote(message)}", status_code=303
        )

    @app.get("/report/view")
    def report_view() -> FileResponse:
        target = resolve_repo_path(
            app.state.root, pipeline.REPORT_PATH, allowed_files=(pipeline.REPORT_PATH,)
        )
        if target is None:
            raise HTTPException(status_code=404, detail="report not found")
        return FileResponse(
            target,
            media_type="text/html",
            headers={"Content-Security-Policy": REPORT_CONTENT_SECURITY_POLICY},
        )

    @app.get("/salary", response_class=HTMLResponse)
    def salary_page(request: Request, error: str | None = None) -> HTMLResponse:
        return render(request, "salary.html", {"result": None, "error": error})

    @app.post("/salary", response_class=HTMLResponse)
    def salary_start(
        request: Request,
        company: str = Form(""),
        city: str = Form(""),
    ) -> HTMLResponse:
        if not company.strip():
            return render(
                request, "salary.html", {"result": None, "error": "Perusahaan wajib diisi."}
            )
        result = pipeline.run_salary(app.state, company.strip(), city.strip())
        return render(request, "salary.html", {"result": result, "error": None})

    @app.get("/verify", response_class=HTMLResponse)
    def verify_page(request: Request, error: str | None = None) -> HTMLResponse:
        return render(
            request,
            "verify.html",
            {
                "options": state_views.pdf_options(app.state.root),
                "result": None,
                "error": error,
            },
        )

    @app.post("/verify", response_class=HTMLResponse)
    async def verify_start(
        request: Request,
        existing: str = Form(""),
        upload: UploadFile | None = File(None),
    ) -> HTMLResponse:
        options = state_views.pdf_options(app.state.root)
        temp_dir = None
        try:
            if upload is not None and upload.filename:
                if not upload.filename.lower().endswith(".pdf"):
                    raise HTTPException(
                        status_code=400, detail="Hanya file .pdf yang diizinkan."
                    )
                temp_dir = tempfile.mkdtemp(prefix="portal-verify-")
                target = Path(temp_dir) / "candidate.pdf"
                total = 0
                with target.open("wb") as handle:
                    while True:
                        chunk = await upload.read(1024 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > 10 * 1024 * 1024:
                            raise HTTPException(
                                status_code=400,
                                detail="PDF terlalu besar; maksimal 10 MB.",
                            )
                        handle.write(chunk)
                if total == 0:
                    raise HTTPException(status_code=400, detail="File kosong.")
            elif existing:
                target = resolve_repo_path(
                    app.state.root, existing, allowed_dirs=VERIFY_DIRS
                )
                if target is None:
                    raise HTTPException(status_code=404, detail="PDF tidak ditemukan.")
            else:
                return render(
                    request,
                    "verify.html",
                    {"options": options, "result": None, "error": "Pilih atau upload PDF."},
                )
            result = pipeline.run_verify(app.state, target)
            return render(
                request,
                "verify.html",
                {"options": options, "result": result, "error": None},
            )
        finally:
            if temp_dir is not None:
                shutil.rmtree(temp_dir, ignore_errors=True)

    @app.get("/scrape", response_class=HTMLResponse)
    def scrape_page(request: Request, message: str | None = None) -> HTMLResponse:
        return render(
            request,
            "scrape.html",
            {
                "rows": state_views.scrape_rows(app.state.root),
                "job": _job_record(app, request),
                "scheduler": app.state.scheduler.status(),
                "message": message,
            },
        )

    @app.post("/scrape")
    def scrape_start() -> RedirectResponse:
        outcome = app.state.scheduler.trigger_now()
        if outcome["action"] == "started":
            return RedirectResponse(f"/scrape?job={outcome['job_id']}", status_code=303)
        job_id = outcome.get("job_id")
        if job_id:
            return RedirectResponse(
                f"/scrape?job={job_id}&message={quote('Scrape sedang berjalan.')}",
                status_code=303,
            )
        return RedirectResponse(
            f"/scrape?message={quote('Scrape sedang berjalan.')}",
            status_code=303,
        )

    @app.post("/scrape/scheduler/run")
    def scrape_scheduler_run() -> RedirectResponse:
        outcome = app.state.scheduler.trigger_now()
        if outcome["action"] == "started":
            return RedirectResponse(f"/scrape?job={outcome['job_id']}", status_code=303)
        job_id = outcome.get("job_id")
        if job_id:
            return RedirectResponse(
                f"/scrape?job={job_id}&message={quote('Scrape sedang berjalan; run baru dilewati.')}",
                status_code=303,
            )
        return RedirectResponse(
            f"/scrape?message={quote('Scrape sedang berjalan; run baru dilewati.')}",
            status_code=303,
        )

    @app.post("/scrape/scheduler/stop")
    def scrape_scheduler_stop() -> RedirectResponse:
        app.state.scheduler.disable()
        return RedirectResponse(
            f"/scrape?message={quote('Penjadwal scrape dihentikan.')}",
            status_code=303,
        )

    @app.post("/scrape/scheduler/start")
    def scrape_scheduler_start() -> RedirectResponse:
        app.state.scheduler.enable()
        return RedirectResponse(
            f"/scrape?message={quote('Penjadwal scrape diaktifkan.')}",
            status_code=303,
        )

    @app.get("/api/scrape/scheduler")
    def scrape_scheduler_status() -> dict:
        return app.state.scheduler.status()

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
    def apply_page(
        request: Request,
        error: str | None = None,
        message: str | None = None,
        url: str = "",
        status: str | None = None,
    ) -> HTMLResponse:
        cleaned_url = url.strip()
        if cleaned_url and not cleaned_url.startswith(("http://", "https://")):
            cleaned_url = ""
        status_filter = status if status in approvals.VALID_STATUSES else None
        counts = approvals.status_counts(app.state.root)
        return render(
            request,
            "apply.html",
            {
                "job": _job_record(app, request),
                "error": error,
                "message": message,
                "url": cleaned_url,
                "status_filter": status_filter,
                "counts": counts,
                "total_applications": sum(counts.values()),
                "applications": state_views.apply_review_items(
                    app.state.root, status_filter=status_filter
                ),
            },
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

    @app.post("/apply/{app_id}/approve")
    def apply_approve(app_id: str) -> RedirectResponse:
        try:
            approvals.approve_application(app.state.root, app_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="lamaran tidak ditemukan") from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/apply?error={quote(str(exc))}#review-{app_id}", status_code=303
            )
        return RedirectResponse(
            f"/apply?message={quote('Draf disetujui. Kirim lamaran secara manual lalu tandai terkirim.')}#review-{app_id}",
            status_code=303,
        )

    @app.post("/apply/{app_id}/skip")
    def apply_skip(app_id: str) -> RedirectResponse:
        try:
            approvals.skip_application(app.state.root, app_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="lamaran tidak ditemukan") from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/apply?error={quote(str(exc))}#review-{app_id}", status_code=303
            )
        return RedirectResponse(
            f"/apply?message={quote('Lamaran ditandai dilewati (skipped).')}#review-{app_id}",
            status_code=303,
        )

    @app.post("/apply/{app_id}/revise")
    def apply_revise(app_id: str, notes: str = Form("")) -> RedirectResponse:
        try:
            entry = approvals.request_changes(app.state.root, app_id, notes)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="lamaran tidak ditemukan") from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/apply?error={quote(str(exc))}#review-{app_id}", status_code=303
            )
        target_url = str(entry.get("url") or "").strip()
        if target_url.startswith(("http://", "https://")):
            revision_note = str(entry.get("revision_note") or "")
            job_id = app.state.jobs.submit(
                "apply",
                lambda log: pipeline.run_apply(
                    app.state, target_url, log, revision_note=revision_note
                ),
            )
            return RedirectResponse(f"/apply?job={job_id}#review-{app_id}", status_code=303)
        return RedirectResponse(
            f"/apply?message={quote('Catatan perubahan disimpan pada draf.')}#review-{app_id}",
            status_code=303,
        )

    @app.post("/apply/{app_id}/mark-applied")
    def apply_mark_applied(
        app_id: str,
        notes: str = Form(""),
        date: str = Form(""),
    ) -> RedirectResponse:
        try:
            approvals.mark_applied(
                app.state.root, app_id, notes=notes, applied_date=date
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="lamaran tidak ditemukan") from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/apply?error={quote(str(exc))}#review-{app_id}", status_code=303
            )
        return RedirectResponse(
            f"/apply?message={quote('Lamaran ditandai terkirim manual (applied).')}#review-{app_id}",
            status_code=303,
        )

    @app.get("/api/applications")
    def applications_list(status: str | None = Query(None)) -> dict:
        status_filter = status if status in approvals.VALID_STATUSES else None
        return {
            "counts": approvals.status_counts(app.state.root),
            "applications": approvals.list_applications(
                app.state.root, status_filter=status_filter
            ),
        }

    @app.get("/api/applications/{app_id}")
    def application_detail(app_id: str) -> dict:
        entry = approvals.get_application(app.state.root, app_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="lamaran tidak ditemukan")
        return entry

    @app.get("/download")
    def download(path: str = Query("")) -> FileResponse:
        target = resolve_repo_path(app.state.root, path, allowed_dirs=DOWNLOAD_DIRS)
        if target is None:
            raise HTTPException(status_code=404, detail="file not found")
        return FileResponse(target, filename=target.name)

    @app.get("/api/jobs/latest")
    def latest_job(name: str = Query("")) -> dict:
        record = app.state.jobs.latest(name or None)
        if record is None:
            raise HTTPException(status_code=404, detail="job not found")
        return record

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str) -> dict:
        record = app.state.jobs.get(job_id)
        if record is None:
            raise HTTPException(status_code=404, detail="job not found")
        return record

    return app
