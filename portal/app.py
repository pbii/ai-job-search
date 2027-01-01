"""FastAPI application for the local job-search portal."""

from __future__ import annotations

import hmac
import inspect
import json
import logging
import os
import re
import secrets
import shutil
import tempfile
import threading
import time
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
    adapters,
    admin_settings,
    approvals,
    auth,
    billing,
    cv_profile,
    extension_api,
    gmail_proposals,
    interview_practice,
    interview_prep,
    notifier,
    notion_sync,
    oauth,
    offline_report,
    pipeline,
    profile,
    profile_expand,
    profile_parser,
    saas_db,
    state_views,
    tenants,
    tokens,
    upskill_gap,
    upskill_plan,
)
from .body_limit import BodyLimitMiddleware
from .csrf import CSRFMiddleware
from .errors import PortalPasswordError, UnsafePathError, UsageLimitError
from .gmail_scheduler import GmailSyncScheduler
from .headers import REPORT_CONTENT_SECURITY_POLICY, SecurityHeadersMiddleware
from .jobs import JobRunner
from .paths import DOWNLOAD_DIRS, VERIFY_DIRS, resolve_repo_path
from .scheduler import DEFAULT_POLL_SECONDS, ScrapeScheduler
from .secret import resolve_secret

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_PATHS = {
    "/",
    "/pricing",
    "/terms",
    "/health",
    "/login",
    "/register",
    "/forgot-password",
    "/reset-password",
    "/api/auth/login",
    "/api/auth/register",
    "/auth/google",
    "/auth/google/callback",
    "/auth/google/dev",
    "/auth/github",
    "/auth/github/callback",
    "/auth/github/dev",
}
STATIC_PREFIX = "/static/"
REMOVED_PAGES = {"/upskill"}
TOKEN_API_PATHS = {"/api/profile", "/api/extension/submission"}
_MAX_AGE_RE = re.compile(r";\s*Max-Age=\d+", re.IGNORECASE)
_LOCAL_DEV_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
logger = logging.getLogger("portal.app")


def _host_without_port(raw: str) -> str:
    value = str(raw or "").strip().lower()
    if value.startswith("["):
        end = value.find("]")
        return value[1:end] if end != -1 else value.strip("[]")
    if value.count(":") == 1:
        return value.split(":", 1)[0]
    return value


def _is_local_dev_request(request: Request) -> bool:
    if not bool(getattr(request.app.state, "dev_mode", False)):
        return False
    if bool(getattr(request.app.state, "secure_cookies", False)):
        return False
    url_host = _host_without_port(request.url.hostname or "")
    if url_host not in _LOCAL_DEV_HOSTS:
        return False
    host_header = _host_without_port(request.headers.get("host", ""))
    if host_header and host_header not in _LOCAL_DEV_HOSTS:
        return False
    fwd_host = _host_without_port(request.headers.get("x-forwarded-host", ""))
    if fwd_host and fwd_host not in _LOCAL_DEV_HOSTS:
        return False
    return True


class PortalSessionMiddleware(SessionMiddleware):
    """SessionMiddleware that omits Max-Age when session_only is flagged."""

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        async def send_with_session_policy(message) -> None:
            if message.get("type") == "http.response.start":
                session = scope.get("session")
                if isinstance(session, dict) and session.get("_session_only"):
                    prefix = f"{self.session_cookie}="
                    headers = []
                    for key, val in message.get("headers", []):
                        if key.lower() == b"set-cookie":
                            text = val.decode("latin-1")
                            if text.startswith(prefix):
                                text = _MAX_AGE_RE.sub("", text)
                                val = text.encode("latin-1")
                        headers.append((key, val))
                    message["headers"] = headers
            await send(message)

        await super().__call__(scope, receive, send_with_session_policy)


def _is_truthy_flag(raw: str) -> bool:
    return str(raw or "").strip().lower() in {"1", "true", "on", "yes"}


def _set_authenticated_session(
    request: Request,
    user: dict,
    *,
    remember_me: bool = True,
) -> None:
    request.session["authenticated"] = True
    request.session["user_id"] = user["id"]
    request.session["user_email"] = user["email"]
    request.session["user_name"] = user["name"]
    request.session["_session_only"] = not remember_me


def _oauth_redirect_uri(request: Request, provider: str) -> str:
    public_base = (
        os.environ.get("JOBSEARCH_PORTAL_PUBLIC_URL")
        or os.environ.get("JOBSEARCH_PORTAL_URL")
        or ""
    ).strip().rstrip("/")
    if public_base:
        return f"{public_base}/auth/{provider}/callback"
    return str(request.url_for("oauth_callback", provider=provider))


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
        if request.session.get("authenticated"):
            uid = request.session.get("user_id")
            if uid and saas_db.get_user(request.app.state.root, str(uid)) is None:
                request.session.clear()
                if _is_known_route(request):
                    return RedirectResponse("/login", status_code=303)
            return await call_next(request)
        if _is_known_route(request):
            return RedirectResponse("/login", status_code=303)
        return await call_next(request)


def _map_form_error(
    message: str,
    rules: list[tuple[tuple[str, ...], str]],
) -> str | None:
    lowered = str(message or "").casefold()
    for keywords, field in rules:
        if any(kw in lowered for kw in keywords):
            return field
    return None


def _current_user_id(request: Request) -> str:
    raw = str(request.session.get("user_id") or saas_db.OWNER_USER_ID).strip()
    return raw or saas_db.OWNER_USER_ID


def _job_record(app: FastAPI, request: Request) -> dict | None:
    job_id = request.query_params.get("job", "").strip()
    return app.state.jobs.get(job_id, user_id=_current_user_id(request)) if job_id else None


def _submit(
    app: FastAPI,
    name: str,
    target,
    *,
    user_id: str = saas_db.OWNER_USER_ID,
) -> RedirectResponse:
    job_id = app.state.jobs.submit(name, target, user_id=user_id)
    return RedirectResponse(f"/{name}?job={job_id}", status_code=303)


def create_app(
    *,
    password: str | None = None,
    secret: str | None = None,
    session_days: int | None = None,
    root: str | Path | None = None,
    config_path: str | Path | None = None,
    secure_cookies: bool | None = None,
    dev_mode: bool | None = None,
    start_scheduler: bool = True,
    scheduler_poll_seconds: float = DEFAULT_POLL_SECONDS,
) -> FastAPI:
    if password is None:
        password_value = auth.password_from_env()
    else:
        if not password.strip():
            raise PortalPasswordError(
                "JOBSEARCH_PORTAL_PASSWORD is not set. Set a non-empty password "
                "before starting the server."
            )
        password_value = password
    salt, digest = auth.hash_password(password_value)
    days = auth.session_days_from_env(session_days)
    secure_cookie_flag = auth.secure_cookies_from_env(secure_cookies)
    dev_mode_flag = auth.dev_mode_from_env(dev_mode)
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
    admin_cfg = None
    try:
        loaded_cfg = config_module.load(resolved_config_path)
        admin_cfg = loaded_cfg
        initial_interval = loaded_cfg.schedule.interval_hours
        initial_gmail_enabled = loaded_cfg.schedule.gmail_sync_enabled
        initial_gmail_interval = loaded_cfg.schedule.gmail_sync_interval_hours
    except ConfigError:
        initial_interval = None
    if admin_cfg is None:
        fallback_path = (
            Path(resolved_config_path).expanduser()
            if resolved_config_path
            else config_module.default_config_path()
        )
        admin_cfg = config_module.Config(path=fallback_path)
    admin_secrets_path = admin_settings.default_secrets_path(admin_cfg.path)
    admin_settings.apply_to_env(admin_cfg, admin_settings.load(admin_secrets_path))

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
            with current_app.state.tenant_lock:
                for sched in current_app.state.tenant_schedulers.values():
                    sched.stop_worker()
                for g_sched in current_app.state.tenant_gmail_schedulers.values():
                    g_sched.stop_worker()
            current_app.state.jobs.shutdown(timeout=2.0)

    saas_db.ensure_owner(root_value, password=password_value)
    saas_db.mark_interrupted_activities(root_value)

    app = FastAPI(
        title="lamarin.ai",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.secret = secret_value
    app.state.password_salt = salt
    app.state.password_hash = digest
    app.state.session_days = days
    app.state.secure_cookies = secure_cookie_flag
    app.state.dev_mode = dev_mode_flag
    app.state.root = root_value
    app.state.config_path = resolved_config_path
    app.state.admin_secrets_path = admin_secrets_path
    app.state.jobs = JobRunner(db_root=root_value)
    app.state.tenant_lock = threading.RLock()
    app.state.tenant_schedulers = {}
    app.state.tenant_gmail_schedulers = {}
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
    app.state.register_limiter = auth.LoginRateLimiter(max_attempts=10, window_seconds=15 * 60)
    app.state.reset_limiter = auth.LoginRateLimiter()
    app.state.upload_limiter = auth.LoginRateLimiter(max_attempts=15, window_seconds=15 * 60)
    app.state.llm_limiter = auth.LoginRateLimiter(max_attempts=60, window_seconds=60)
    app.state.scrape_limiter = auth.LoginRateLimiter(max_attempts=20, window_seconds=60)

    def _ctx(request: Request):
        return tenants.context_for_user(app.state, _current_user_id(request))

    async def _cached_form(request: Request):
        state = request.scope.get("state")
        if isinstance(state, dict):
            cached = state.get("_portal_form")
            if cached is not None:
                return cached
        return await request.form()

    def _consume_rate_limit(kind: str, request: Request) -> None:
        uid = _current_user_id(request)
        limiter = app.state.llm_limiter if kind == "llm" else app.state.scrape_limiter
        if limiter.is_blocked(uid):
            label = "LLM" if kind == "llm" else "scrape"
            raise UsageLimitError(
                f"Too many {label} requests for this account. Try again later.",
                status_code=429,
            )
        limiter.record_failure(uid)

    def _guard_llm_usage(request: Request) -> None:
        _consume_rate_limit("llm", request)
        allowed, message = billing.check_llm_quota(app.state.root, _current_user_id(request))
        if not allowed:
            raise UsageLimitError(message or "Monthly LLM token quota reached.", status_code=402)

    def _guard_scrape_usage(request: Request) -> None:
        _consume_rate_limit("scrape", request)
        allowed, message = billing.check_scrape_quota(app.state.root, _current_user_id(request))
        if not allowed:
            raise UsageLimitError(message or "Monthly scrape quota reached.", status_code=402)

    def _scrape_scheduler_for(user_id: str) -> ScrapeScheduler:
        if user_id == saas_db.OWNER_USER_ID:
            return app.state.scheduler
        with app.state.tenant_lock:
            sched = app.state.tenant_schedulers.get(user_id)
            if sched is None:
                t_ctx = tenants.context_for_user(app.state, user_id)
                u_settings = saas_db.get_user_settings(app.state.root, user_id)
                sched = ScrapeScheduler(
                    t_ctx,
                    app.state.jobs,
                    interval_hours=u_settings["scrape_interval_hours"],
                )
                app.state.tenant_schedulers[user_id] = sched
            else:
                u_settings = saas_db.get_user_settings(app.state.root, user_id)
                hours = u_settings["scrape_interval_hours"]
                if sched.status()["interval_hours"] != hours:
                    sched.update_interval_hours(hours)
            return sched

    def _gmail_scheduler_for(user_id: str) -> GmailSyncScheduler:
        if user_id == saas_db.OWNER_USER_ID:
            return app.state.gmail_scheduler
        with app.state.tenant_lock:
            g_sched = app.state.tenant_gmail_schedulers.get(user_id)
            if g_sched is None:
                t_ctx = tenants.context_for_user(app.state, user_id)
                u_settings = saas_db.get_user_settings(app.state.root, user_id)
                g_sched = GmailSyncScheduler(
                    t_ctx,
                    app.state.jobs,
                    enabled=u_settings["gmail_sync_enabled"],
                    interval_hours=u_settings["gmail_sync_interval_hours"],
                )
                app.state.tenant_gmail_schedulers[user_id] = g_sched
            return g_sched

    def _is_admin(request: Request) -> bool:
        if not request.session.get("authenticated"):
            return False
        return saas_db.is_admin_user(app.state.root, _current_user_id(request))

    def _require_admin(request: Request) -> None:
        if not _is_admin(request):
            raise HTTPException(status_code=404)

    def _admin_cfg():
        try:
            return config_module.load(app.state.config_path)
        except ConfigError:
            path = (
                Path(app.state.config_path).expanduser()
                if app.state.config_path
                else config_module.default_config_path()
            )
            return config_module.Config(path=path)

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
        values.setdefault("is_admin", _is_admin(request))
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

    @app.exception_handler(UsageLimitError)
    async def usage_limit_handler(request: Request, exc: UsageLimitError):
        headers = {"Retry-After": "60"} if exc.status_code == 429 else None
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": str(exc)}, status_code=exc.status_code, headers=headers)
        return PlainTextResponse(str(exc), status_code=exc.status_code, headers=headers)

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
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(
        PortalSessionMiddleware,
        secret_key=secret_value,
        session_cookie="jobsearch_session",
        max_age=days * 86400,
        same_site="lax",
        https_only=secure_cookie_flag,
    )
    app.add_middleware(SecurityHeadersMiddleware, enable_hsts=secure_cookie_flag)
    app.add_middleware(ExtensionCORSMiddleware)

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        if request.session.get("authenticated"):
            uid = request.session.get("user_id")
            if not uid or saas_db.get_user(app.state.root, str(uid)) is not None:
                return RedirectResponse("/dashboard", status_code=303)
            request.session.clear()
        return render(request, "index.html", {"pricing": billing.build_pricing_context()})

    @app.get("/pricing", response_class=HTMLResponse)
    def pricing_page(request: Request) -> HTMLResponse:
        current_billing = None
        if request.session.get("authenticated"):
            uid = _current_user_id(request)
            if saas_db.get_user(app.state.root, uid) is not None:
                current_billing = billing.get_billing_summary(app.state.root, uid)
        return render(
            request,
            "pricing.html",
            {
                "pricing": billing.build_pricing_context(),
                "current_billing": current_billing,
            },
        )

    @app.get("/terms", response_class=HTMLResponse)
    def terms_page(request: Request) -> HTMLResponse:
        return render(request, "terms.html")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    def _render_login(
        request: Request,
        *,
        error: str | None = None,
        email: str = "",
        status_code: int = 200,
    ) -> HTMLResponse:
        configured = oauth.enabled_providers()
        dev_oauth = _is_local_dev_request(request)
        return render(
            request,
            "login.html",
            {
                "error": error,
                "email": email,
                "oauth_providers": {
                    name: configured[name] or dev_oauth
                    for name in oauth.SUPPORTED_PROVIDERS
                },
            },
            status_code=status_code,
        )

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        if request.session.get("authenticated"):
            return RedirectResponse("/dashboard", status_code=303)
        return _render_login(request)

    @app.post("/login", response_class=HTMLResponse)
    def login(
        request: Request,
        email: str = Form(""),
        password: str = Form(""),
        remember_me: str = Form(""),
    ):
        limiter = app.state.login_limiter
        ip = request.client.host if request.client else "unknown"
        if limiter.is_blocked(ip):
            return PlainTextResponse(
                "Too many sign-in attempts. Try again later.",
                status_code=429,
                headers={"Retry-After": str(limiter.retry_after(ip))},
            )
        user = saas_db.authenticate_user(
            app.state.root, password=password, email=email
        )
        if user is None:
            limiter.record_failure(ip)
            msg = "Incorrect email or password." if email.strip() else "Incorrect password."
            return _render_login(request, error=msg, email=email.strip())
        limiter.reset(ip)
        _set_authenticated_session(
            request,
            user,
            remember_me=_is_truthy_flag(remember_me),
        )
        return RedirectResponse("/dashboard", status_code=303)

    @app.get("/auth/{provider}")
    def oauth_start(request: Request, provider: str):
        if provider not in oauth.SUPPORTED_PROVIDERS:
            raise HTTPException(status_code=404, detail="Not Found")
        if request.session.get("authenticated"):
            return RedirectResponse("/dashboard", status_code=303)
        cfg = oauth.get_provider_config(provider)
        state = secrets.token_urlsafe(32)
        if cfg is None:
            if not _is_local_dev_request(request):
                raise HTTPException(
                    status_code=404,
                    detail="OAuth provider is not configured.",
                )
            request.session["oauth_state"] = state
            request.session["oauth_provider"] = provider
            return render(
                request,
                "dev_oauth.html",
                {
                    "provider": provider,
                    "provider_label": "Google" if provider == "google" else "GitHub",
                    "state": state,
                    "email": "",
                    "name": "",
                    "error": None,
                },
            )
        request.session["oauth_state"] = state
        request.session["oauth_provider"] = provider
        auth_url = oauth.build_authorization_url(
            cfg,
            redirect_uri=_oauth_redirect_uri(request, provider),
            state=state,
        )
        return RedirectResponse(auth_url, status_code=302)

    @app.post("/auth/{provider}/dev", response_class=HTMLResponse)
    def oauth_dev_submit(
        request: Request,
        provider: str,
        state: str = Form(""),
        email: str = Form(""),
        name: str = Form(""),
    ):
        if provider not in oauth.SUPPORTED_PROVIDERS:
            raise HTTPException(status_code=404, detail="Not Found")
        if oauth.get_provider_config(provider) is not None or not _is_local_dev_request(request):
            raise HTTPException(status_code=404, detail="Not Found")
        expected_state = str(request.session.pop("oauth_state", ""))
        expected_provider = str(request.session.pop("oauth_provider", ""))
        if (
            not state
            or not expected_state
            or expected_provider != provider
            or not hmac.compare_digest(expected_state, state)
        ):
            return _render_login(
                request,
                error="Invalid authorization session. Please try signing in again.",
                status_code=403,
            )
        try:
            cleaned_email = saas_db.validate_email(email)
        except ValueError:
            fresh_state = secrets.token_urlsafe(32)
            request.session["oauth_state"] = fresh_state
            request.session["oauth_provider"] = provider
            return render(
                request,
                "dev_oauth.html",
                {
                    "provider": provider,
                    "provider_label": "Google" if provider == "google" else "GitHub",
                    "state": fresh_state,
                    "email": email.strip(),
                    "name": name.strip(),
                    "error": "Please enter a valid email address.",
                },
                status_code=400,
            )
        try:
            user, _ = saas_db.find_or_create_oauth_user(
                app.state.root,
                provider=provider,
                provider_user_id=f"dev-{provider}-{cleaned_email}",
                email=cleaned_email,
                name=name.strip(),
            )
        except ValueError as exc:
            return _render_login(request, error=str(exc), status_code=400)
        tenants.ensure_tenant_workspace(app.state.root, user["id"])
        _set_authenticated_session(request, user, remember_me=True)
        return RedirectResponse("/dashboard", status_code=303)

    @app.get("/auth/{provider}/callback", name="oauth_callback", response_class=HTMLResponse)
    def oauth_callback(
        request: Request,
        provider: str,
        code: str = Query(""),
        state: str = Query(""),
        error: str = Query(""),
    ):
        if provider not in oauth.SUPPORTED_PROVIDERS:
            raise HTTPException(status_code=404, detail="Not Found")
        cfg = oauth.get_provider_config(provider)
        if cfg is None:
            raise HTTPException(
                status_code=404,
                detail="OAuth provider is not configured.",
            )
        expected_state = str(request.session.pop("oauth_state", ""))
        expected_provider = str(request.session.pop("oauth_provider", ""))
        if error:
            return _render_login(
                request,
                error="Provider sign-in was canceled or failed.",
                status_code=400,
            )
        if (
            not state
            or not expected_state
            or expected_provider != provider
            or not hmac.compare_digest(expected_state, state)
        ):
            return _render_login(
                request,
                error="Invalid authorization session. Try signing in again.",
                status_code=403,
            )
        if not code.strip():
            return _render_login(
                request,
                error="OAuth authorization code missing.",
                status_code=400,
            )
        try:
            profile_data = oauth.exchange_code_for_profile(
                cfg,
                code=code,
                redirect_uri=_oauth_redirect_uri(request, provider),
            )
            user, _ = saas_db.find_or_create_oauth_user(
                app.state.root,
                provider=profile_data.provider,
                provider_user_id=profile_data.provider_user_id,
                email=profile_data.email,
                name=profile_data.name,
            )
            tenants.ensure_tenant_workspace(app.state.root, user["id"])
        except (oauth.OAuthError, ValueError) as exc:
            return _render_login(request, error=str(exc), status_code=400)
        _set_authenticated_session(request, user, remember_me=True)
        return RedirectResponse("/dashboard", status_code=303)

    def _render_forgot_password(
        request: Request,
        *,
        email: str = "",
        submitted: bool = False,
        error: str | None = None,
        dev_reset_url: str = "",
        status_code: int = 200,
    ) -> HTMLResponse:
        smtp_available = notifier.smtp_configured(app.state.config_path)
        dev_reset_available = (not smtp_available) and _is_local_dev_request(request)
        return render(
            request,
            "forgot_password.html",
            {
                "reset_available": smtp_available or dev_reset_available,
                "email": email,
                "submitted": submitted,
                "error": error,
                "dev_reset_url": dev_reset_url if dev_reset_available else "",
            },
            status_code=status_code,
        )

    @app.get("/forgot-password", response_class=HTMLResponse)
    def forgot_password_page(request: Request):
        if request.session.get("authenticated"):
            return RedirectResponse("/dashboard", status_code=303)
        return _render_forgot_password(request)

    @app.post("/forgot-password", response_class=HTMLResponse)
    def forgot_password_submit(
        request: Request,
        email: str = Form(""),
    ):
        limiter = app.state.reset_limiter
        ip = request.client.host if request.client else "unknown"
        if limiter.is_blocked(ip):
            return PlainTextResponse(
                "Too many password reset requests. Please try again later.",
                status_code=429,
                headers={"Retry-After": str(limiter.retry_after(ip))},
            )
        limiter.record_failure(ip)

        cleaned_email = email.strip()
        smtp_available = notifier.smtp_configured(app.state.config_path)
        dev_reset_available = (not smtp_available) and _is_local_dev_request(request)
        if not smtp_available and not dev_reset_available:
            return _render_forgot_password(
                request,
                email=cleaned_email,
                error="Email password reset is currently unavailable.",
            )

        dev_reset_url = ""
        token_info = saas_db.create_password_reset_token(
            app.state.root, email=cleaned_email
        )
        if token_info is not None:
            public_base = (
                os.environ.get("JOBSEARCH_PORTAL_PUBLIC_URL")
                or os.environ.get("JOBSEARCH_PORTAL_URL")
                or str(request.base_url)
            ).strip().rstrip("/")
            reset_url = f"{public_base}/reset-password?{urlencode({'token': token_info['token']})}"
            if smtp_available:
                notifier.send_password_reset_email(
                    app.state.config_path,
                    recipient=token_info["user"]["email"],
                    reset_url=reset_url,
                )
            elif dev_reset_available:
                logger.info("[DEV] Local password reset link generated (token redacted).")
                dev_reset_url = reset_url

        # Identical base response regardless of whether the email exists or belongs to owner.
        return _render_forgot_password(
            request,
            email="",
            submitted=True,
            dev_reset_url=dev_reset_url,
        )

    @app.get("/reset-password", response_class=HTMLResponse)
    def reset_password_page(
        request: Request,
        token: str = Query(""),
    ):
        if request.session.get("authenticated"):
            return RedirectResponse("/dashboard", status_code=303)
        user = saas_db.verify_password_reset_token(app.state.root, token)
        if user is None:
            return render(
                request,
                "reset_password.html",
                {
                    "token": "",
                    "token_valid": False,
                    "success": False,
                    "error": "This reset link is invalid or has expired.",
                },
                status_code=400,
            )
        return render(
            request,
            "reset_password.html",
            {
                "token": token,
                "token_valid": True,
                "success": False,
                "error": None,
            },
        )

    @app.post("/reset-password", response_class=HTMLResponse)
    def reset_password_submit(
        request: Request,
        token: str = Form(""),
        password: str = Form(""),
        password_confirm: str = Form(""),
    ):
        if saas_db.verify_password_reset_token(app.state.root, token) is None:
            return render(
                request,
                "reset_password.html",
                {
                    "token": "",
                    "token_valid": False,
                    "success": False,
                    "error": "This reset link is invalid or has expired.",
                },
                status_code=400,
            )
        if password != password_confirm:
            msg = "Passwords do not match — enter the exact same password in both fields."
            return render(
                request,
                "reset_password.html",
                {
                    "token": token,
                    "token_valid": True,
                    "success": False,
                    "error": msg,
                    "field_errors": {"password_confirm": msg},
                },
                status_code=400,
            )
        try:
            saas_db.consume_password_reset_token(
                app.state.root, token, new_password=password
            )
        except ValueError as exc:
            still_valid = saas_db.verify_password_reset_token(app.state.root, token) is not None
            msg = str(exc)
            return render(
                request,
                "reset_password.html",
                {
                    "token": token if still_valid else "",
                    "token_valid": still_valid,
                    "success": False,
                    "error": msg,
                    "field_errors": {"password": msg} if still_valid else {},
                },
                status_code=400,
            )
        return render(
            request,
            "reset_password.html",
            {
                "token": "",
                "token_valid": False,
                "success": True,
                "error": None,
            },
        )

    @app.get("/register", response_class=HTMLResponse)
    def register_page(request: Request):
        if request.session.get("authenticated"):
            return RedirectResponse("/dashboard", status_code=303)
        pricing_ctx = billing.build_pricing_context()
        selected_plan = "pro" if request.query_params.get("plan") == "pro" else ""
        return render(
            request,
            "register.html",
            {
                "error": None,
                "email": "",
                "name": "",
                "selected_plan": selected_plan,
                "trial_days": pricing_ctx["pro"]["trial_days"],
            },
        )

    @app.post("/register", response_class=HTMLResponse)
    def register_submit(
        request: Request,
        email: str = Form(""),
        password: str = Form(""),
        name: str = Form(""),
    ):
        limiter = app.state.register_limiter
        ip = request.client.host if request.client else "unknown"
        if limiter.is_blocked(ip):
            return PlainTextResponse(
                "Too many registration attempts. Please try again later.",
                status_code=429,
                headers={"Retry-After": str(limiter.retry_after(ip))},
            )
        limiter.record_failure(ip)
        try:
            user = saas_db.register_user(
                app.state.root,
                email=email,
                password=password,
                name=name,
            )
            tenants.ensure_tenant_workspace(app.state.root, user["id"])
        except ValueError as exc:
            err_msg = str(exc)
            mapped_field = _map_form_error(
                err_msg,
                [
                    (("email",), "email"),
                    (("password", "kata sandi", "8 "), "password"),
                    (("name", "nama"), "name"),
                ],
            )
            field_errors = {mapped_field: err_msg} if mapped_field else {}
            return render(
                request,
                "register.html",
                {
                    "error": err_msg,
                    "email": email.strip(),
                    "name": name.strip(),
                    "field_errors": field_errors,
                },
                status_code=400,
            )
        request.session["authenticated"] = True
        request.session["user_id"] = user["id"]
        request.session["user_email"] = user["email"]
        request.session["user_name"] = user["name"]
        return RedirectResponse("/profile", status_code=303)

    @app.post("/api/auth/register")
    async def api_auth_register(request: Request) -> JSONResponse:
        limiter = app.state.register_limiter
        ip = request.client.host if request.client else "unknown"
        if limiter.is_blocked(ip):
            raise HTTPException(
                status_code=429,
                detail="Too many registration attempts. Please try again later.",
                headers={"Retry-After": str(limiter.retry_after(ip))},
            )
        limiter.record_failure(ip)
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        try:
            user = saas_db.register_user(
                app.state.root,
                email=str(payload.get("email") or ""),
                password=str(payload.get("password") or ""),
                name=str(payload.get("name") or ""),
            )
            tenants.ensure_tenant_workspace(app.state.root, user["id"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        request.session["authenticated"] = True
        request.session["user_id"] = user["id"]
        request.session["user_email"] = user["email"]
        request.session["user_name"] = user["name"]
        return JSONResponse(
            {
                "ok": True,
                "user": user,
                "profile": saas_db.get_profile(app.state.root, user["id"]),
                "criteria": saas_db.get_criteria(app.state.root, user["id"]),
            },
            status_code=201,
        )

    @app.post("/api/auth/login")
    async def api_auth_login(request: Request) -> JSONResponse:
        limiter = app.state.login_limiter
        ip = request.client.host if request.client else "unknown"
        if limiter.is_blocked(ip):
            raise HTTPException(status_code=429, detail="Terlalu banyak percobaan login.")
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        user = saas_db.authenticate_user(
            app.state.root,
            email=str(payload.get("email") or ""),
            password=str(payload.get("password") or ""),
        )
        if user is None:
            limiter.record_failure(ip)
            raise HTTPException(status_code=401, detail="Incorrect email or password.")
        limiter.reset(ip)
        request.session["authenticated"] = True
        request.session["user_id"] = user["id"]
        request.session["user_email"] = user["email"]
        request.session["user_name"] = user["name"]
        return JSONResponse({"ok": True, "user": user})

    @app.post("/api/auth/logout")
    def api_auth_logout(request: Request) -> dict:
        request.session.clear()
        return {"ok": True}

    @app.get("/logout")
    def logout(request: Request) -> RedirectResponse:
        request.session.clear()
        return RedirectResponse("/", status_code=303)

    @app.get("/dashboard", response_class=HTMLResponse)
    def dashboard(request: Request) -> HTMLResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        return render(
            request,
            "dashboard.html",
            state_views.dashboard(
                ctx.root,
                scheduler_status=_scrape_scheduler_for(uid).status(),
                user_id=uid,
                db_root=app.state.root,
            ),
        )

    @app.get("/billing", response_class=HTMLResponse)
    def billing_page(
        request: Request,
        message: str | None = None,
        error: str | None = None,
    ) -> HTMLResponse:
        uid = _current_user_id(request)
        summary = billing.get_billing_summary(app.state.root, uid)
        return render(
            request,
            "billing.html",
            {
                "billing": summary,
                "message": message,
                "error": error,
            },
        )

    @app.post("/billing/upgrade")
    def billing_upgrade_form(request: Request) -> RedirectResponse:
        uid = _current_user_id(request)
        try:
            result = billing.upgrade_to_pro(app.state.root, uid)
        except ValueError as exc:
            return RedirectResponse(f"/billing?error={quote(str(exc))}", status_code=303)
        msg = result.get("message") or "Upgraded to Pro."
        return RedirectResponse(f"/billing?message={quote(msg)}", status_code=303)

    @app.post("/billing/downgrade")
    def billing_downgrade_form(request: Request) -> RedirectResponse:
        uid = _current_user_id(request)
        try:
            result = billing.schedule_downgrade_to_free(app.state.root, uid)
        except ValueError as exc:
            return RedirectResponse(f"/billing?error={quote(str(exc))}", status_code=303)
        msg = result.get("message") or "Downgrade scheduled for the end of this period."
        return RedirectResponse(f"/billing?message={quote(msg)}", status_code=303)

    @app.post("/billing/resume")
    def billing_resume_form(request: Request) -> RedirectResponse:
        uid = _current_user_id(request)
        try:
            result = billing.resume_subscription(app.state.root, uid)
        except ValueError as exc:
            return RedirectResponse(f"/billing?error={quote(str(exc))}", status_code=303)
        msg = result.get("message") or "Your Pro subscription stays active."
        return RedirectResponse(f"/billing?message={quote(msg)}", status_code=303)

    @app.post("/billing/cancel")
    def billing_cancel_form(request: Request) -> RedirectResponse:
        uid = _current_user_id(request)
        try:
            result = billing.cancel_subscription(app.state.root, uid)
        except ValueError as exc:
            return RedirectResponse(f"/billing?error={quote(str(exc))}", status_code=303)
        msg = result.get("message") or "Subscription scheduled to cancel at the end of this period."
        return RedirectResponse(f"/billing?message={quote(msg)}", status_code=303)

    @app.get("/api/billing")
    def api_billing_get(request: Request) -> dict:
        uid = _current_user_id(request)
        return billing.get_billing_summary(app.state.root, uid)

    @app.post("/api/billing/upgrade")
    def api_billing_upgrade(request: Request):
        uid = _current_user_id(request)
        try:
            return billing.upgrade_to_pro(app.state.root, uid)
        except ValueError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.post("/api/billing/downgrade")
    def api_billing_downgrade(request: Request):
        uid = _current_user_id(request)
        try:
            return billing.schedule_downgrade_to_free(app.state.root, uid)
        except ValueError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.post("/api/billing/resume")
    def api_billing_resume(request: Request):
        uid = _current_user_id(request)
        try:
            return billing.resume_subscription(app.state.root, uid)
        except ValueError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.post("/api/billing/cancel")
    def api_billing_cancel(request: Request):
        uid = _current_user_id(request)
        try:
            return billing.cancel_subscription(app.state.root, uid)
        except ValueError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=409)

    def _render_profile_page(
        request: Request,
        uid: str,
        *,
        profile_override: dict | None = None,
        changed_fields: set[str] | None = None,
        empty_fields: set[str] | None = None,
        cv_preview: bool = False,
        cv_filename: str = "",
        cv_sanitizations: list[str] | None = None,
        message: str | None = None,
        error: str | None = None,
        field_errors: dict[str, str] | None = None,
        status_code: int = 200,
    ) -> HTMLResponse:
        user = saas_db.get_user(app.state.root, uid)
        if user is None:
            request.session.clear()
            return RedirectResponse("/login", status_code=303)  # type: ignore[return-value]
        saved_prof = saas_db.get_profile(app.state.root, uid)
        prof = profile_override if profile_override is not None else saved_prof
        crit = saas_db.get_criteria(app.state.root, uid)
        summary = saas_db.get_user_data_summary(app.state.root, uid)
        docs = saas_db.list_documents(app.state.root, uid)
        return render(
            request,
            "profile.html",
            {
                "user": user,
                "profile": prof,
                "saved_version": saved_prof["version"],
                "criteria": crit,
                "criteria_presets": [
                    {"key": key, **preset}
                    for key, preset in saas_db.CRITERIA_PRESETS.items()
                ],
                "data_summary": summary,
                "documents": docs,
                "experience_json": json.dumps(prof["experience"], indent=2, ensure_ascii=False),
                "education_json": json.dumps(prof["education"], indent=2, ensure_ascii=False),
                "changed_fields": changed_fields or set(),
                "empty_fields": empty_fields or set(),
                "cv_preview": cv_preview,
                "cv_filename": cv_filename,
                "cv_sanitizations": cv_sanitizations or [],
                "cv_max_bytes": cv_profile.MAX_CV_BYTES,
                "cv_max_mb": cv_profile.MAX_CV_BYTES // (1024 * 1024),
                "message": message,
                "error": error,
                "field_errors": field_errors or {},
            },
            status_code=status_code,
        )

    @app.get("/profile", response_class=HTMLResponse)
    def profile_page(
        request: Request,
        message: str | None = None,
        error: str | None = None,
    ) -> HTMLResponse:
        uid = _current_user_id(request)
        return _render_profile_page(request, uid, message=message, error=error)

    @app.post("/profile/from-cv", response_class=HTMLResponse)
    async def profile_from_cv_form(request: Request) -> HTMLResponse:
        uid = _current_user_id(request)
        upload_limiter = app.state.upload_limiter
        if upload_limiter.is_blocked(uid):
            return PlainTextResponse(
                "Too many file upload attempts. Please try again later.",
                status_code=429,
                headers={"Retry-After": str(upload_limiter.retry_after(uid))},
            )
        upload_limiter.record_failure(uid)
        form = await _cached_form(request)
        cv_file = form.get("cv_file")
        started_mono = time.monotonic()

        def _record_cv_activity(
            status: str,
            *,
            log_lines: list[str],
            result_data: dict | None = None,
            last_msg: str = "",
        ) -> None:
            if saas_db.get_user(app.state.root, uid) is None:
                return
            elapsed = max(0, int((time.monotonic() - started_mono) * 1000))
            saas_db.record_instant_activity(
                app.state.root,
                uid,
                name="cv_upload",
                status=status,
                log_lines=log_lines,
                result=result_data,
                duration_ms=elapsed,
                last_message=last_msg,
            )

        if cv_file is None or not (cv_file.filename or "").strip():
            err_msg = "Select a CV file (.pdf or .docx) before uploading. Max size: 10 MB."
            _record_cv_activity("failed", log_lines=[f"FAILED: {err_msg}"], result_data={"error": err_msg}, last_msg=err_msg)
            return _render_profile_page(
                request,
                uid,
                error=err_msg,
                field_errors={"cv_file": err_msg},
                status_code=400,
            )
        filename = Path(cv_file.filename or "cv").name
        try:
            ext = Path(filename).suffix.lower()
            if ext not in cv_profile.ALLOWED_EXTENSIONS:
                err_msg = "Unsupported file format. Upload one .pdf or .docx file (max 10 MB)."
                _record_cv_activity("failed", log_lines=[f"File: {filename}", f"FAILED: {err_msg}"], result_data={"error": err_msg}, last_msg=err_msg)
                return _render_profile_page(
                    request,
                    uid,
                    error=err_msg,
                    field_errors={"cv_file": err_msg},
                    status_code=400,
                )
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = await cv_file.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > cv_profile.MAX_CV_BYTES:
                    err_msg = "CV file exceeds 10 MB. Compress it or upload a smaller file."
                    _record_cv_activity("failed", log_lines=[f"File: {filename}", f"FAILED: {err_msg}"], result_data={"error": err_msg}, last_msg=err_msg)
                    return _render_profile_page(
                        request,
                        uid,
                        error=err_msg,
                        field_errors={"cv_file": err_msg},
                        status_code=400,
                    )
                chunks.append(chunk)
            raw_bytes = b"".join(chunks)
            if not raw_bytes:
                err_msg = "Uploaded CV file is empty."
                _record_cv_activity("failed", log_lines=[f"File: {filename}", f"FAILED: {err_msg}"], result_data={"error": err_msg}, last_msg=err_msg)
                return _render_profile_page(
                    request,
                    uid,
                    error=err_msg,
                    field_errors={"cv_file": err_msg},
                    status_code=400,
                )
        finally:
            await cv_file.close()

        t_ctx = _ctx(request)
        try:
            result = cv_profile.extract_profile_preview_from_cv(
                owner_root=app.state.root,
                tenant_root=t_ctx.root,
                user_id=uid,
                raw_bytes=raw_bytes,
                filename=filename,
            )
        except (cv_profile.CvScanUnsupportedError, cv_profile.CvProfileError) as exc:
            err_msg = str(exc)
            _record_cv_activity("failed", log_lines=[f"File: {filename}", f"FAILED: {err_msg}"], result_data={"error": err_msg}, last_msg=err_msg)
            return _render_profile_page(
                request,
                uid,
                error=err_msg,
                field_errors={"cv_file": err_msg},
                status_code=400,
            )

        changed_count = len(result["changed_fields"])
        empty_count = len(result["empty_fields"])
        preview_msg = (
            f"Pratinjau profil dari CV '{filename}' siap ({changed_count} field berubah, "
            f"{empty_count} empty fields to fill manually). "
            "Review any changes and click Save to keep them."
        )
        _record_cv_activity(
            "succeeded",
            log_lines=[
                f"Unggah CV: {filename}",
                f"Local extraction done: {changed_count} changed, {empty_count} empty.",
                f"Dokumen tersimpan: {result.get('document_path') or '-'}",
            ],
            result_data={
                "filename": filename,
                "changed_fields": sorted(result["changed_fields"]),
                "empty_fields": sorted(result["empty_fields"]),
                "document_path": result.get("document_path"),
            },
            last_msg=preview_msg,
        )
        return _render_profile_page(
            request,
            uid,
            profile_override=result["preview_profile"],
            changed_fields=result["changed_fields"],
            empty_fields=result["empty_fields"],
            cv_preview=True,
            cv_filename=filename,
            cv_sanitizations=result["trust_sanitizations"],
            message=preview_msg,
            status_code=200,
        )

    def _parse_json_or_lines(raw: str) -> Any:
        stripped = raw.strip()
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, list):
                    return parsed
            except json.JSONDecodeError:
                pass
        return stripped

    @app.post("/profile")
    def profile_update_form(
        request: Request,
        name: str = Form(""),
        email: str = Form(""),
        phone: str = Form(""),
        location: str = Form(""),
        salary_expectation: str = Form(""),
        status: str = Form(""),
        summary: str = Form(""),
        skills: str = Form(""),
        languages: str = Form(""),
        experience: str = Form(""),
        education: str = Form(""),
        github_url: str | None = Form(None),
        extra_urls: str | None = Form(None),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        payload = {
            "name": name,
            "email": email,
            "phone": phone,
            "location": location,
            "salary_expectation": salary_expectation,
            "status": status,
            "summary": summary,
            "skills": skills,
            "languages": languages,
            "experience": _parse_json_or_lines(experience),
            "education": _parse_json_or_lines(education),
        }
        if github_url is not None:
            payload["github_url"] = github_url
        if extra_urls is not None:
            payload["extra_urls"] = extra_urls
        updated = saas_db.update_profile(app.state.root, uid, payload)
        tenants.sync_profile_files_from_db(app.state.root, uid)
        if updated.get("name"):
            request.session["user_name"] = updated["name"]
        msg = f"Profil diperbarui (versi v{updated['version']})."
        return RedirectResponse(f"/profile?message={quote(msg)}", status_code=303)

    @app.post("/profile/criteria/preset")
    def profile_criteria_preset_form(
        request: Request,
        preset_key: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        cleaned_key = preset_key.strip()
        if not cleaned_key:
            msg = "No preset selected; criteria unchanged."
            return RedirectResponse(f"/profile?message={quote(msg)}#criteria", status_code=303)
        try:
            updated = saas_db.apply_criteria_preset(
                app.state.root, uid, cleaned_key
            )
        except ValueError as exc:
            return RedirectResponse(f"/profile?error={quote(str(exc))}#criteria", status_code=303)
        msg = f"Preset '{updated['preset_name']}' applied for the next scrape."
        return RedirectResponse(f"/profile?message={quote(msg)}#criteria", status_code=303)

    @app.post("/profile/criteria")
    def profile_criteria_form(
        request: Request,
        preset_name: str = Form("Custom"),
        roles: str = Form(""),
        skills: str = Form(""),
        locations: str = Form(""),
        min_salary: str = Form(""),
        experience_level: str = Form(""),
        employment_type: str = Form(""),
        remote_only: str = Form("false"),
        fresh_days: str = Form("14"),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        try:
            updated = saas_db.update_criteria(
                app.state.root,
                uid,
                {
                    "preset_name": preset_name,
                    "roles": roles,
                    "skills": skills,
                    "locations": locations,
                    "min_salary": min_salary,
                    "experience_level": experience_level,
                    "employment_type": employment_type,
                    "remote_only": remote_only,
                    "fresh_days": fresh_days,
                },
            )
        except ValueError as exc:
            return RedirectResponse(f"/profile?error={quote(str(exc))}#criteria", status_code=303)
        msg = f"Criteria '{updated['preset_name']}' saved for the next scrape."
        return RedirectResponse(f"/profile?message={quote(msg)}#criteria", status_code=303)

    @app.post("/account/delete")
    def account_delete_form(
        request: Request,
        confirm: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        if confirm.strip() != "DELETE ACCOUNT":
            return RedirectResponse(
                f"/profile?error={quote('Type DELETE ACCOUNT to delete this account.')}#delete-account",
                status_code=303,
            )
        with app.state.tenant_lock:
            sched = app.state.tenant_schedulers.pop(uid, None)
            if sched is not None:
                sched.stop_worker()
            g_sched = app.state.tenant_gmail_schedulers.pop(uid, None)
            if g_sched is not None:
                g_sched.stop_worker()
        app.state.jobs.delete_user_jobs(uid)
        saas_db.delete_user_account(app.state.root, uid)
        request.session.clear()
        return RedirectResponse("/", status_code=303)

    @app.delete("/api/account")
    def api_account_delete(request: Request) -> dict:
        uid = _current_user_id(request)
        with app.state.tenant_lock:
            sched = app.state.tenant_schedulers.pop(uid, None)
            if sched is not None:
                sched.stop_worker()
            g_sched = app.state.tenant_gmail_schedulers.pop(uid, None)
            if g_sched is not None:
                g_sched.stop_worker()
        app.state.jobs.delete_user_jobs(uid)
        deleted = saas_db.delete_user_account(app.state.root, uid)
        request.session.clear()
        if not deleted:
            raise HTTPException(status_code=404, detail="Account not found.")
        return {"ok": True, "deleted_user_id": uid}

    @app.get("/api/me")
    def api_me(request: Request) -> dict:
        uid = _current_user_id(request)
        user = saas_db.get_user(app.state.root, uid)
        if user is None:
            raise HTTPException(status_code=404, detail="Account not found.")
        return {
            "user": user,
            "profile": saas_db.get_profile(app.state.root, uid),
            "criteria": saas_db.get_criteria(app.state.root, uid),
            "data_summary": saas_db.get_user_data_summary(app.state.root, uid),
        }

    @app.get("/api/profile/me")
    def api_profile_me_get(request: Request) -> dict:
        uid = _current_user_id(request)
        return {
            "profile": saas_db.get_profile(app.state.root, uid),
            "data_summary": saas_db.get_user_data_summary(app.state.root, uid),
            "documents": saas_db.list_documents(app.state.root, uid),
        }

    @app.post("/api/profile/me")
    async def api_profile_me_update(request: Request) -> dict:
        uid = _current_user_id(request)
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        updated = saas_db.update_profile(app.state.root, uid, payload)
        tenants.sync_profile_files_from_db(app.state.root, uid)
        if updated.get("name"):
            request.session["user_name"] = updated["name"]
        return {"ok": True, "profile": updated}

    @app.get("/api/criteria")
    def api_criteria_get(request: Request) -> dict:
        uid = _current_user_id(request)
        return saas_db.get_criteria(app.state.root, uid)

    @app.post("/api/criteria")
    async def api_criteria_update(request: Request) -> dict:
        uid = _current_user_id(request)
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        try:
            updated = saas_db.update_criteria(app.state.root, uid, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "criteria": updated}

    @app.get("/api/jobs/scraped")
    def api_scraped_jobs_list(request: Request) -> dict:
        uid = _current_user_id(request)
        items = saas_db.list_scraped_jobs(app.state.root, uid)
        return {"count": len(items), "jobs": items}

    @app.get("/api/jobs/scraped/{job_key}")
    def api_scraped_job_detail(request: Request, job_key: str) -> dict:
        uid = _current_user_id(request)
        item = saas_db.get_scraped_job(app.state.root, uid, job_key)
        if item is None:
            raise HTTPException(status_code=404, detail="Job not found.")
        return item

    @app.get("/api/notifications")
    def api_notifications_list(request: Request) -> dict:
        uid = _current_user_id(request)
        items = saas_db.list_notifications(app.state.root, uid)
        return {"count": len(items), "notifications": items}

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
        return RedirectResponse(f"/settings{query}#profile", status_code=303)

    @app.post("/setup/run")
    def setup_run(request: Request) -> RedirectResponse:
        uid = _current_user_id(request)
        _guard_llm_usage(request)
        ctx = _ctx(request)
        job_id = app.state.jobs.submit(
            "setup", lambda log: pipeline.run_setup(ctx, log), user_id=uid
        )
        return RedirectResponse(f"/settings?job={job_id}#profile", status_code=303)

    @app.post("/setup/profile")
    def setup_profile(
        request: Request,
        file: str = Form(""),
        content: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        try:
            message = profile.save_profile(
                ctx.root, file, content, user_id=uid, db_root=app.state.root
            )
        except UnsafePathError as exc:
            raise HTTPException(status_code=404, detail="file not found") from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/settings?edit={quote(file)}&error={quote(str(exc))}#profile",
                status_code=303,
            )
        return RedirectResponse(
            f"/settings?edit={quote(file)}&message={quote(message)}#profile",
            status_code=303,
        )

    @app.get("/expand", response_class=HTMLResponse)
    def expand_page(
        request: Request,
        run: str | None = None,
        message: str | None = None,
        error: str | None = None,
    ) -> HTMLResponse:
        uid = _current_user_id(request)
        prof = saas_db.get_profile(app.state.root, uid)
        runs = saas_db.list_profile_expansions(app.state.root, uid)
        active_run = (
            saas_db.get_profile_expansion(app.state.root, uid, run)
            if run
            else (runs[0] if runs else None)
        )
        grouped_map = (
            profile_expand.group_competency_map(active_run["competency_map"])
            if active_run is not None
            else []
        )
        return render(
            request,
            "expand.html",
            {
                "profile": prof,
                "runs": runs,
                "active_run": active_run,
                "requested_run": run or "",
                "grouped_map": grouped_map,
                "categories": profile_expand.EXPANSION_CATEGORIES,
                "extra_urls_text": "\n".join(prof.get("extra_urls") or []),
                "message": message,
                "error": error,
            },
        )

    @app.post("/expand/scan")
    def expand_scan_form(
        request: Request,
        github_username: str = Form(""),
        extra_urls: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        _guard_scrape_usage(request)
        _guard_llm_usage(request)
        parsed_urls = [
            part.strip()
            for part in extra_urls.replace(",", "\n").splitlines()
            if part.strip()
        ]
        saved = profile_expand.run_expand_scan(
            app.state.root,
            uid,
            github_username=github_username.strip(),
            extra_urls=parsed_urls,
            config_path=app.state.config_path,
        )
        msg = (
            f"Scan complete ({len(saved['competency_map'])} proposed item(s); "
            "waiting for confirmation before updating your profile)."
        )
        return RedirectResponse(
            f"/expand?run={quote(saved['id'])}&message={quote(msg)}",
            status_code=303,
        )

    @app.post("/expand/confirm")
    async def expand_confirm_form(request: Request) -> RedirectResponse:
        uid = _current_user_id(request)
        form = await _cached_form(request)
        run_id = str(form.get("run_id") or "").strip()
        decision = str(form.get("decision") or "").strip().lower()
        selected_categories = [str(v) for v in form.getlist("selected_categories")]
        selected_item_ids = [str(v) for v in form.getlist("selected_item_ids")]
        skip_categories = [str(v) for v in form.getlist("skip_categories")]
        try:
            updated = profile_expand.confirm_profile_expansion(
                app.state.root,
                uid,
                run_id,
                decision=decision,
                selected_categories=selected_categories,
                selected_item_ids=selected_item_ids,
                skip_categories=skip_categories,
            )
        except (KeyError, ValueError) as exc:
            return RedirectResponse(f"/expand?error={quote(str(exc))}", status_code=303)
        report = updated.get("summary_report") or {}
        if updated["status"] == "skipped":
            msg = "Expand skipped — no changes made to your profile."
        else:
            msg = f"Profil diperbarui secara aditif (+{report.get('total_added', 0)} item)."
        return RedirectResponse(
            f"/expand?run={quote(updated['id'])}&message={quote(msg)}",
            status_code=303,
        )

    @app.get("/api/expand")
    def api_expand_list(request: Request) -> dict:
        uid = _current_user_id(request)
        runs = saas_db.list_profile_expansions(app.state.root, uid)
        return {
            "runs": runs,
            "active_run": runs[0] if runs else None,
            "profile": saas_db.get_profile(app.state.root, uid),
        }

    @app.post("/api/expand/scan")
    async def api_expand_scan(request: Request) -> JSONResponse:
        uid = _current_user_id(request)
        _guard_scrape_usage(request)
        _guard_llm_usage(request)
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        github_username = str(payload.get("github_username") or "").strip()
        raw_urls = payload.get("extra_urls") or []
        extra_urls = (
            [str(u).strip() for u in raw_urls if str(u).strip()]
            if isinstance(raw_urls, list)
            else []
        )
        saved = profile_expand.run_expand_scan(
            app.state.root,
            uid,
            github_username=github_username,
            extra_urls=extra_urls,
            config_path=app.state.config_path,
        )
        return JSONResponse({"ok": True, "run": saved}, status_code=201)

    @app.post("/api/expand/{run_id}/confirm")
    async def api_expand_confirm(request: Request, run_id: str) -> dict:
        uid = _current_user_id(request)
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        decision = str(payload.get("decision") or "").strip().lower()
        try:
            updated = profile_expand.confirm_profile_expansion(
                app.state.root,
                uid,
                run_id,
                decision=decision,
                selected_categories=list(payload.get("selected_categories") or []),
                selected_item_ids=list(payload.get("selected_item_ids") or []),
                skip_categories=list(payload.get("skip_categories") or []),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "run": updated}

    @app.post("/expand")
    def expand_run(request: Request) -> JSONResponse:
        uid = _current_user_id(request)
        _guard_llm_usage(request)
        ctx = _ctx(request)
        job_id = app.state.jobs.submit(
            "expand", lambda log: pipeline.run_expand(ctx, log), user_id=uid
        )
        return JSONResponse({"job_id": job_id}, status_code=202)

    @app.post("/upskill")
    def upskill_run(request: Request) -> JSONResponse:
        uid = _current_user_id(request)
        _guard_llm_usage(request)
        ctx = _ctx(request)
        job_id = app.state.jobs.submit(
            "upskill", lambda log: pipeline.run_upskill(ctx, log), user_id=uid
        )
        return JSONResponse({"job_id": job_id}, status_code=202)

    @app.get("/portals", response_class=HTMLResponse)
    def portals_page(request: Request, error: str | None = None) -> HTMLResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        summary = billing.get_billing_summary(app.state.root, uid)
        return render(
            request,
            "portals.html",
            {
                "skills": state_views.portal_skills(ctx.root),
                "adapters": adapters.adapter_catalog(app.state.root, uid),
                "plan": summary["plan"],
                "job": _job_record(app, request),
                "error": error,
            },
        )

    @app.get("/api/portals/adapters")
    def api_portal_adapters(request: Request) -> dict:
        uid = _current_user_id(request)
        summary = billing.get_billing_summary(app.state.root, uid)
        return {
            "plan": summary["plan"],
            "adapters": adapters.adapter_catalog(app.state.root, uid),
        }

    @app.post("/portals")
    def portals_run(request: Request, url: str = Form("")) -> RedirectResponse:
        url = url.strip()
        if not url:
            return RedirectResponse(
                f"/portals?error={quote('Portal URL is required. Paste a portal search URL first.')}", status_code=303
            )
        uid = _current_user_id(request)
        _guard_llm_usage(request)
        ctx = _ctx(request)
        existing_portals = state_views.portal_skills(ctx.root)
        allowed, limit_msg = billing.check_portal_limit(
            app.state.root, uid, len(existing_portals)
        )
        if not allowed and limit_msg:
            return RedirectResponse(f"/portals?error={quote(limit_msg)}", status_code=303)
        job_id = app.state.jobs.submit(
            "add-portal",
            lambda log: pipeline.run_add_portal(ctx, url, log),
            user_id=uid,
        )
        return RedirectResponse(f"/portals?job={job_id}", status_code=303)

    @app.get("/templates", response_class=HTMLResponse)
    def templates_page(request: Request, error: str | None = None) -> HTMLResponse:
        ctx = _ctx(request)
        return render(
            request,
            "templates.html",
            {
                "templates": state_views.template_manifests(ctx.root),
                "job": _job_record(app, request),
                "error": error,
            },
        )

    @app.post("/templates")
    def templates_run(
        request: Request,
        name: str = Form(""),
        template_type: str = Form("cv"),
        source: str = Form(""),
    ) -> RedirectResponse:
        if not name.strip() or not source.strip():
            return RedirectResponse(
                f"/templates?error={quote('Template name and source are required. Fill both fields and try again.')}",
                status_code=303,
            )
        if template_type not in {"cv", "cover_letters"}:
            return RedirectResponse(
                f"/templates?error={quote('Invalid template type. Choose CV or Cover letter.')}",
                status_code=303,
            )
        uid = _current_user_id(request)
        _guard_llm_usage(request)
        ctx = _ctx(request)
        job_id = app.state.jobs.submit(
            "add-template",
            lambda log: pipeline.run_add_template(
                ctx, name.strip(), template_type, source.strip(), log
            ),
            user_id=uid,
        )
        return RedirectResponse(f"/templates?job={job_id}", status_code=303)

    def _settings_context(
        *,
        user_id: str = saas_db.OWNER_USER_ID,
        edit: str | None = None,
        error: str | None = None,
        message: str | None = None,
        job: dict | None = None,
        new_extension_token: dict | None = None,
        field_errors: dict[str, str] | None = None,
        submitted_values: dict[str, str] | None = None,
    ) -> dict:
        ctx = tenants.context_for_user(app.state, user_id)
        cfg = None
        config_error = None
        try:
            cfg = config_module.load(app.state.config_path)
            if user_id != saas_db.OWNER_USER_ID:
                u_settings = saas_db.get_user_settings(app.state.root, user_id)
                cfg.schedule.interval_hours = u_settings["scrape_interval_hours"]
                cfg.schedule.gmail_sync_enabled = u_settings["gmail_sync_enabled"]
                cfg.schedule.gmail_sync_interval_hours = u_settings["gmail_sync_interval_hours"]
                cfg.notifications.recipient_email = u_settings["notify_recipient_email"]
                cfg.notifications.notify_new_jobs = u_settings["notify_new_jobs"]
                cfg.notifications.notify_draft_ready = u_settings["notify_draft_ready"]
                cfg.notifications.notify_scrape_error = u_settings["notify_scrape_error"]
                cfg.notifications.notify_gmail_proposals = u_settings["notify_gmail_proposals"]
        except ConfigError as exc:
            config_error = str(exc)
        profiles = profile.read_profiles(ctx.root)
        selected = edit or (profiles[0]["path"] if profiles else "")
        selected_text = next(
            (item["text"] for item in profiles if item["path"] == selected), ""
        )
        is_admin = saas_db.is_admin_user(app.state.root, user_id)
        doctor = pipeline.run_doctor(ctx) if is_admin else None
        scheduler = _scrape_scheduler_for(user_id).status()
        system_check = (
            state_views.system_check_summary(
                cfg,
                doctor,
                scheduler=scheduler,
                config_error=config_error,
            )
            if is_admin
            else None
        )
        return {
            "cfg": cfg,
            "config_error": config_error,
            "doctor": doctor,
            "system_check": system_check,
            "scheduler": scheduler,
            "gmail_scheduler": _gmail_scheduler_for(user_id).status(),
            "gmail_ready": bool(
                cfg and cfg.gmail.username and cfg.gmail_password()
            ),
            "profiles": profiles,
            "selected": selected,
            "selected_text": selected_text,
            "edit": edit,
            "error": error,
            "message": message,
            "field_errors": field_errors or {},
            "submitted_values": submitted_values or {},
            "job": job,
            "extension_tokens": tokens.list_tokens(
                ctx.root, user_id=user_id, db_root=app.state.root
            ),
            "new_extension_token": new_extension_token,
            "notion_connection": _get_notion_adapter().status(
                owner_root=app.state.root, user_id=user_id
            ),
        }

    def _get_notion_adapter() -> adapters.NotionAdapter:
        existing = getattr(app.state, "notion_adapter", None)
        if existing is None:
            existing = adapters.NotionAdapter()
            app.state.notion_adapter = existing
        return existing

    @app.get("/integrations", response_class=HTMLResponse)
    def integrations_page(
        request: Request,
        error: str | None = None,
        message: str | None = None,
    ) -> HTMLResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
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
                "last_gmail": app.state.jobs.latest("gmail-sync", user_id=uid),
                "last_notion": app.state.jobs.latest("notion-sync", user_id=uid),
                "pending_proposals": gmail_proposals.list_proposals(
                    ctx.root, status_filter="pending"
                ),
                "conflicts": gmail_proposals.list_conflicts(ctx.root),
                "gmail_scheduler": _gmail_scheduler_for(uid).status(),
                "job": _job_record(app, request),
                "error": error,
                "message": message,
            },
        )

    @app.post("/integrations")
    def integrations_run(request: Request, action: str = Form("")) -> RedirectResponse:
        if action not in {"gmail-sync", "notion-sync"}:
            return RedirectResponse(
                f"/integrations?error={quote('Unknown sync action. Choose Gmail or Notion.')}",
                status_code=303,
            )
        uid = _current_user_id(request)
        _guard_llm_usage(request)
        ctx = _ctx(request)
        job_id = app.state.jobs.submit(
            action, lambda log: pipeline.run_sync(ctx, action, log), user_id=uid
        )
        return RedirectResponse(f"/integrations?job={job_id}", status_code=303)

    @app.post("/integrations/gmail/{proposal_id}/approve")
    def integrations_gmail_approve(
        request: Request,
        proposal_id: str,
        submitted_date: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        try:
            approved = gmail_proposals.approve_proposal(
                ctx.root,
                proposal_id,
                submitted_date=submitted_date,
                user_id=uid,
                db_root=app.state.root,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=404, detail="Gmail Sync proposal not found."
            ) from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/integrations?error={quote(str(exc))}#gmail-proposals",
                status_code=303,
            )
        msg = f"Proposal approved and saved for {approved['role']} — {approved['company']}."
        return RedirectResponse(
            f"/integrations?message={quote(msg)}#gmail-proposals",
            status_code=303,
        )

    @app.post("/integrations/gmail/{proposal_id}/skip")
    def integrations_gmail_skip(request: Request, proposal_id: str) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        try:
            skipped = gmail_proposals.skip_proposal(
                ctx.root, proposal_id, user_id=uid, db_root=app.state.root
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=404, detail="Gmail Sync proposal not found."
            ) from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/integrations?error={quote(str(exc))}#gmail-proposals",
                status_code=303,
            )
        msg = f"Proposal skipped for {skipped['role']} — {skipped['company']}."
        return RedirectResponse(
            f"/integrations?message={quote(msg)}#gmail-proposals",
            status_code=303,
        )

    @app.get("/api/gmail/proposals")
    def gmail_proposals_list(request: Request) -> dict:
        ctx = _ctx(request)
        pending = gmail_proposals.list_proposals(ctx.root, status_filter="pending")
        conflicts = gmail_proposals.list_conflicts(ctx.root)
        return {
            "pending_count": len(pending),
            "proposals": pending,
            "conflicts": conflicts,
        }

    @app.get("/admin", response_class=HTMLResponse)
    def admin_page(
        request: Request,
        message: str | None = None,
        error: str | None = None,
    ) -> HTMLResponse:
        _require_admin(request)
        cfg = _admin_cfg()
        path = app.state.admin_secrets_path
        stored = admin_settings.load(path)
        return render(
            request,
            "admin.html",
            {
                "secrets": admin_settings.status(cfg, stored),
                "secrets_path": str(path),
                "message": message,
                "error": error,
            },
        )

    @app.post("/admin")
    def admin_save(
        request: Request,
        llm_api_key: str = Form(""),
        brave_api_key: str = Form(""),
        tavily_api_key: str = Form(""),
        gmail_app_password: str = Form(""),
        notion_token: str = Form(""),
    ) -> RedirectResponse:
        _require_admin(request)
        cfg = _admin_cfg()
        path = app.state.admin_secrets_path
        stored = admin_settings.load(path)
        submitted = {
            "llm_api_key": llm_api_key,
            "brave_api_key": brave_api_key,
            "tavily_api_key": tavily_api_key,
            "gmail_app_password": gmail_app_password,
            "notion_token": notion_token,
        }
        try:
            for key, value in submitted.items():
                value = value.strip()
                if len(value) > 4096:
                    raise ValueError("Nilai secret terlalu panjang (maks 4096 karakter).")
                if value:
                    stored[key] = value
            admin_settings.save(path, stored)
            admin_settings.apply_to_env(cfg, stored)
        except (OSError, ValueError) as exc:
            return render(
                request,
                "admin.html",
                {
                    "secrets": admin_settings.status(cfg, stored),
                    "secrets_path": str(path),
                    "error": str(exc),
                },
                status_code=400,
            )
        return RedirectResponse(
            f"/admin?message={quote('Global secrets saved.')}", status_code=303
        )

    @app.post("/admin/clear")
    def admin_clear(request: Request, key: str = Form("")) -> RedirectResponse:
        _require_admin(request)
        cfg = _admin_cfg()
        path = app.state.admin_secrets_path
        stored = admin_settings.load(path)
        if key in stored:
            stored.pop(key)
            admin_settings.save(path, stored)
            name = admin_settings.env_names(cfg).get(key, "")
            if name:
                os.environ.pop(name, None)
        return RedirectResponse(
            f"/admin?message={quote('Stored secret deleted.')}", status_code=303
        )

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(
        request: Request,
        edit: str | None = None,
        message: str | None = None,
        error: str | None = None,
    ) -> HTMLResponse:
        uid = _current_user_id(request)
        new_token = request.session.pop("new_extension_token", None)
        return render(
            request,
            "settings.html",
            _settings_context(
                user_id=uid,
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
                    "Invalid temperature option. Choose On or Off."
                )
            if send_max_tokens not in {"true", "false"}:
                raise ConfigError(
                    "Invalid max tokens option. Choose On or Off."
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
                        "Invalid Gmail Sync schedule option. Choose On or Off."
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
                ("notify_new_jobs", notify_new_jobs, "new jobs"),
                ("notify_draft_ready", notify_draft_ready, "draft ready"),
                ("notify_scrape_error", notify_scrape_error, "scrape error"),
                ("notify_gmail_proposals", notify_gmail_proposals, "Gmail Sync proposals"),
            ):
                if raw_val is not None:
                    if raw_val not in {"true", "false"}:
                        raise ConfigError(
                            f"Invalid {label} notification option. Choose On or Off."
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
            uid = _current_user_id(request)
            if uid == saas_db.OWNER_USER_ID:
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
                app.state.scheduler.update_interval_hours(cfg.schedule.interval_hours)
                app.state.gmail_scheduler.configure(
                    enabled=cfg.schedule.gmail_sync_enabled,
                    interval_hours=cfg.schedule.gmail_sync_interval_hours,
                )
            else:
                saas_db.update_user_settings(
                    app.state.root,
                    uid,
                    {
                        "scrape_interval_hours": cfg.schedule.interval_hours,
                        "gmail_sync_enabled": cfg.schedule.gmail_sync_enabled,
                        "gmail_sync_interval_hours": cfg.schedule.gmail_sync_interval_hours,
                        "notify_recipient_email": cfg.notifications.recipient_email,
                        "notify_new_jobs": cfg.notifications.notify_new_jobs,
                        "notify_draft_ready": cfg.notifications.notify_draft_ready,
                        "notify_scrape_error": cfg.notifications.notify_scrape_error,
                        "notify_gmail_proposals": cfg.notifications.notify_gmail_proposals,
                    },
                )
                _scrape_scheduler_for(uid).update_interval_hours(
                    cfg.schedule.interval_hours
                )
                _gmail_scheduler_for(uid).configure(
                    enabled=cfg.schedule.gmail_sync_enabled,
                    interval_hours=cfg.schedule.gmail_sync_interval_hours,
                )
        except ConfigError as exc:
            err_msg = str(exc)
            submitted_values = {
                "base_url": base_url.strip(),
                "model": model.strip(),
                "max_completion_tokens": max_completion_tokens.strip(),
                "provider": provider.strip(),
                "fallback_providers": fallback_providers.strip(),
                "scrape_interval_hours": (scrape_interval_hours or "").strip() if scrape_interval_hours is not None else "",
                "gmail_sync_interval_hours": (gmail_sync_interval_hours or "").strip() if gmail_sync_interval_hours is not None else "",
                "notify_recipient_email": (notify_recipient_email or "").strip() if notify_recipient_email is not None else "",
            }
            mapped_field = _map_form_error(
                err_msg,
                [
                    (("token", "completion"), "max_completion_tokens"),
                    (("gmail sync", "gmail_sync", "1–24", "1-24", "24"), "gmail_sync_interval_hours"),
                    (("interval", "scrape", "1–12", "1-12"), "scrape_interval_hours"),
                    (("email", "penerima", "recipient"), "notify_recipient_email"),
                    (("base_url", "server url", "http"), "base_url"),
                    (("model",), "model"),
                    (("provider", "search"), "provider"),
                ],
            )
            field_errors = {mapped_field: err_msg} if mapped_field else {}
            return render(
                request,
                "settings.html",
                _settings_context(
                    user_id=_current_user_id(request),
                    error=err_msg,
                    field_errors=field_errors,
                    submitted_values=submitted_values,
                ),
                status_code=400,
            )
        return RedirectResponse(
            f"/settings?message={quote('Settings saved.')}", status_code=303
        )

    @app.post("/settings/tokens")
    def settings_token_create(
        request: Request,
        label: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        raw_token, record = tokens.generate_token(
            ctx.root, label=label, user_id=uid, db_root=app.state.root
        )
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
    def settings_token_revoke(request: Request, token_id: str) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        if not tokens.revoke_token(
            ctx.root, token_id, user_id=uid, db_root=app.state.root
        ):
            raise HTTPException(status_code=404, detail="Extension token not found.")
        return RedirectResponse(
            f"/settings?message={quote('Extension API token revoked.')}#extension-tokens",
            status_code=303,
        )

    @app.post("/settings/notion/connect")
    def settings_notion_connect(
        request: Request,
        database_id: str = Form("DUMMY"),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        conn = _get_notion_adapter().connect(
            owner_root=app.state.root,
            user_id=uid,
            database_id=database_id.strip() or adapters.DUMMY_NOTION_DATABASE_ID,
        )
        msg = (
            f"Notion connected. Live integration is not configured yet "
            f"({conn.get('databases_count', 0)} sample database(s))."
        )
        return RedirectResponse(
            f"/settings?message={quote(msg)}#notion-connection",
            status_code=303,
        )

    @app.post("/settings/notion/disconnect")
    def settings_notion_disconnect(request: Request) -> RedirectResponse:
        uid = _current_user_id(request)
        _get_notion_adapter().disconnect(owner_root=app.state.root, user_id=uid)
        return RedirectResponse(
            f"/settings?message={quote('Koneksi Notion diputuskan.')}#notion-connection",
            status_code=303,
        )

    @app.get("/api/notion/status")
    def api_notion_status(request: Request) -> dict:
        uid = _current_user_id(request)
        return {
            "ok": True,
            "connection": _get_notion_adapter().status(
                owner_root=app.state.root, user_id=uid
            ),
        }

    @app.post("/api/notion/connect")
    async def api_notion_connect(request: Request) -> dict:
        uid = _current_user_id(request)
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        database_id = (
            str(payload.get("database_id") or "").strip()
            if isinstance(payload, dict)
            else ""
        ) or adapters.DUMMY_NOTION_DATABASE_ID
        conn = _get_notion_adapter().connect(
            owner_root=app.state.root, user_id=uid, database_id=database_id
        )
        return {"ok": True, "connection": conn}

    @app.post("/api/notion/disconnect")
    def api_notion_disconnect(request: Request) -> dict:
        uid = _current_user_id(request)
        conn = _get_notion_adapter().disconnect(
            owner_root=app.state.root, user_id=uid
        )
        return {"ok": True, "connection": conn}

    @app.get("/api/notion/databases")
    def api_notion_databases(request: Request) -> dict:
        uid = _current_user_id(request)
        adapter = _get_notion_adapter()
        status = adapter.status(owner_root=app.state.root, user_id=uid)
        databases = adapter.list_databases(owner_root=app.state.root, user_id=uid)
        return {
            "ok": True,
            "connected": status["connected"],
            "is_dummy": status["is_dummy"],
            "databases": databases,
        }

    @app.post("/settings/notion/sync")
    def settings_notion_sync(
        request: Request,
        database_id: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        res = notion_sync.sync_applications_to_notion(
            app.state.root,
            uid,
            adapter=_get_notion_adapter(),
            database_id=database_id.strip() or None,
        )
        if res["ok"]:
            msg = (
                f"Notion sync complete: {res['synced_count']} "
                "application(s) synced to read-only view."
            )
            return RedirectResponse(
                f"/settings?message={quote(msg)}#notion-connection",
                status_code=303,
            )
        return RedirectResponse(
            f"/settings?error={quote(res['error'])}#notion-connection",
            status_code=303,
        )

    @app.post("/api/notion/sync")
    async def api_notion_sync(request: Request) -> JSONResponse:
        uid = _current_user_id(request)
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        database_id = (
            str(payload.get("database_id") or "").strip()
            if isinstance(payload, dict)
            else ""
        ) or None
        res = notion_sync.sync_applications_to_notion(
            app.state.root,
            uid,
            adapter=_get_notion_adapter(),
            database_id=database_id,
        )
        return JSONResponse(res, status_code=200 if res["ok"] else 400)

    @app.get("/api/notion/rows")
    def api_notion_rows(request: Request) -> dict:
        uid = _current_user_id(request)
        adapter = _get_notion_adapter()
        status = adapter.status(owner_root=app.state.root, user_id=uid)
        rows = adapter.list_synced_rows(owner_root=app.state.root, user_id=uid)
        return {
            "ok": True,
            "connected": status["connected"],
            "is_dummy": status["is_dummy"],
            "last_sync_at": status["last_sync_at"],
            "last_sync_count": status["last_sync_count"],
            "last_sync_status": status["last_sync_status"],
            "last_sync_error": status["last_sync_error"],
            "rows": rows,
        }

    def _require_extension_token(request: Request) -> dict:
        header = request.headers.get("authorization", "").strip()
        scheme, _, raw_token = header.partition(" ")
        if scheme.lower() != "bearer" or not raw_token.strip():
            raise HTTPException(
                status_code=401,
                detail="Token Bearer extension diperlukan.",
            )
        record = tokens.verify_token(
            app.state.root, raw_token.strip(), db_root=app.state.root
        )
        if record is None:
            raise HTTPException(
                status_code=401,
                detail="Extension API token is invalid or revoked.",
            )
        return record

    @app.get("/api/profile")
    def api_profile(request: Request) -> dict:
        token_record = _require_extension_token(request)
        token_uid = str(token_record.get("user_id") or saas_db.OWNER_USER_ID)
        ctx = tenants.context_for_user(app.state, token_uid)
        return profile_parser.parse_candidate_profile(ctx.root)

    @app.post("/api/extension/submission")
    async def api_extension_submission(request: Request) -> dict:
        token_record = _require_extension_token(request)
        token_uid = str(token_record.get("user_id") or saas_db.OWNER_USER_ID)
        ctx = tenants.context_for_user(app.state, token_uid)
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body.") from exc
        try:
            return extension_api.record_submission(
                ctx.root, payload, user_id=token_uid, db_root=app.state.root
            )
        except approvals.QuotaExceededError as exc:
            return JSONResponse(
                {"detail": str(exc), "queued": True},
                status_code=402,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/settings/reset", response_class=HTMLResponse)
    def settings_reset(
        request: Request,
        scope: str = Form(""),
        confirm: str = Form(""),
    ) -> HTMLResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        if confirm != "RESET":
            return render(
                request,
                "settings.html",
                _settings_context(
                    user_id=uid,
                    error="Reset canceled: type RESET to confirm."
                ),
                status_code=400,
            )
        if scope not in {"profile", "documents", "all"}:
            return render(
                request,
                "settings.html",
                _settings_context(
                    user_id=uid,
                    error="Invalid reset scope. Choose profile, documents, or both."
                ),
                status_code=400,
            )
        if scope in {"profile", "all"}:
            _guard_llm_usage(request)
        job_id = app.state.jobs.submit(
            "reset", lambda log: pipeline.run_reset(ctx, scope, log), user_id=uid
        )
        return RedirectResponse(f"/settings?job={job_id}", status_code=303)

    @app.get("/interview", response_class=HTMLResponse)
    def interview_page(
        request: Request,
        prep: str | None = None,
        q: str | None = None,
        mock: str | None = None,
        error: str | None = None,
        message: str | None = None,
    ) -> HTMLResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        profile_data = saas_db.get_profile(app.state.root, uid)
        apps = interview_prep.list_preparable_applications(app.state.root, ctx.root, uid)
        saved_preps = saas_db.list_interview_preps(app.state.root, uid)
        if prep is not None and prep.strip():
            active_prep = saas_db.get_interview_prep(app.state.root, uid, prep.strip())
        else:
            active_prep = saved_preps[0] if saved_preps else None

        practice_questions: list[dict] = []
        selected_question: dict | None = None
        practice_history: list[dict] = []
        active_mock: dict | None = None
        mock_history: list[dict] = []

        if active_prep is not None:
            practice_questions = interview_practice.extract_practice_questions(active_prep)
            if practice_questions:
                selected_qid = (q or "").strip()
                selected_question = next(
                    (item for item in practice_questions if item["question_id"] == selected_qid),
                    practice_questions[0],
                )
                practice_history = saas_db.list_practice_attempts(
                    app.state.root,
                    uid,
                    active_prep["prep_key"],
                    question_id=selected_question["question_id"],
                )
            mock_history = saas_db.list_interview_mock_sessions(
                app.state.root, uid, prep_key=active_prep["prep_key"]
            )
            if mock is not None and mock.strip():
                candidate_mock = saas_db.get_interview_mock_session(
                    app.state.root, uid, mock.strip()
                )
                if candidate_mock is not None and candidate_mock["prep_key"] == active_prep["prep_key"]:
                    active_mock = candidate_mock
            elif mock_history:
                active_mock = mock_history[0]

        return render(
            request,
            "interview.html",
            {
                "applications": apps,
                "saved_preps": saved_preps,
                "active_prep": active_prep,
                "requested_prep": prep,
                "practice_questions": practice_questions,
                "selected_question": selected_question,
                "practice_history": practice_history,
                "active_mock": active_mock,
                "mock_history": mock_history,
                "aspect_labels": interview_practice.ASPECT_LABELS,
                "salary_expectation": str(profile_data.get("salary_expectation") or "").strip(),
                "job": _job_record(app, request),
                "error": error,
                "message": message,
            },
        )

    @app.post("/interview/notes")
    def interview_notes_form(
        request: Request,
        prep_key: str = Form(""),
        notes: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        updated = saas_db.update_interview_prep_notes(
            app.state.root, uid, prep_key.strip(), notes
        )
        if updated is None:
            return RedirectResponse(
                f"/interview?error={quote('Interview guide not found.')}",
                status_code=303,
            )
        return RedirectResponse(
            f"/interview?prep={quote(updated['prep_key'])}&message={quote('Catatan persiapan tersimpan.')}#interview-session-panel",
            status_code=303,
        )

    @app.post("/api/interview/prep/{prep_key}/notes")
    async def api_interview_prep_notes(request: Request, prep_key: str) -> dict:
        uid = _current_user_id(request)
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        updated = saas_db.update_interview_prep_notes(
            app.state.root, uid, prep_key.strip(), str(payload.get("notes") or "")
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Interview guide not found.")
        return {"ok": True, "notes": updated.get("notes") or ""}

    @app.post("/interview/generate")
    def interview_generate_form(
        request: Request,
        application: str = Form(""),
        stage: str = Form("general"),
        date: str = Form(""),
        format: str = Form(""),
        interviewers: str = Form(""),
        posting_text: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        _guard_llm_usage(request)
        apps = interview_prep.list_preparable_applications(app.state.root, ctx.root, uid)
        try:
            index = int(application)
            selected = apps[index]
        except (ValueError, IndexError):
            return RedirectResponse(
                f"/interview?error={quote('Invalid selection. Choose an item from the list.')}", status_code=303
            )
        pack = interview_prep.generate_interview_prep(
            app.state.root,
            ctx.root,
            uid,
            company=str(selected.get("company") or ""),
            role=str(selected.get("role") or ""),
            app_id=str(selected.get("app_id") or ""),
            url=str(selected.get("url") or ""),
            stage=stage or "general",
            interview_date=date,
            interview_format=format,
            interviewers=interviewers,
            posting_text_override=posting_text,
            config_path=app.state.config_path,
        )
        return RedirectResponse(
            f"/interview?prep={quote(pack['prep_key'])}", status_code=303
        )

    @app.get("/api/interview/prep")
    def api_interview_prep_list(request: Request) -> dict:
        uid = _current_user_id(request)
        items = saas_db.list_interview_preps(app.state.root, uid)
        return {"count": len(items), "preps": items}

    @app.get("/api/interview/prep/{prep_key}")
    def api_interview_prep_detail(request: Request, prep_key: str) -> dict:
        uid = _current_user_id(request)
        item = saas_db.get_interview_prep(app.state.root, uid, prep_key)
        if item is None:
            raise HTTPException(status_code=404, detail="Interview guide not found.")
        return item

    @app.post("/api/interview/prep/generate")
    async def api_interview_prep_generate(request: Request) -> dict:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        _guard_llm_usage(request)
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        apps = interview_prep.list_preparable_applications(app.state.root, ctx.root, uid)
        selected = None
        if payload.get("app_id"):
            target_id = str(payload["app_id"]).strip()
            selected = next((a for a in apps if a.get("app_id") == target_id), None)
            if selected is None:
                raise HTTPException(status_code=404, detail="Application not found in this account.")
        elif payload.get("prep_key"):
            target_key = str(payload["prep_key"]).strip()
            selected = next((a for a in apps if a.get("prep_key") == target_key), None)
            if selected is None:
                raise HTTPException(status_code=404, detail="Job not found in this account.")
        elif payload.get("application") is not None:
            try:
                selected = apps[int(payload["application"])]
            except (ValueError, IndexError) as exc:
                raise HTTPException(status_code=400, detail="Invalid application index.") from exc

        if selected is None:
            raise HTTPException(status_code=400, detail="Pilih lamaran milik akun Anda terlebih dahulu.")

        pack = interview_prep.generate_interview_prep(
            app.state.root,
            ctx.root,
            uid,
            company=str(selected.get("company") or ""),
            role=str(selected.get("role") or ""),
            app_id=str(selected.get("app_id") or ""),
            url=str(selected.get("url") or ""),
            stage=str(payload.get("stage") or "general"),
            interview_date=str(payload.get("interview_date") or ""),
            interview_format=str(payload.get("interview_format") or ""),
            interviewers=str(payload.get("interviewers") or ""),
            posting_text_override=str(payload.get("posting_text") or ""),
            config_path=app.state.config_path,
        )
        return pack

    @app.post("/interview/practice")
    def interview_practice_submit(
        request: Request,
        prep_key: str = Form(""),
        question_id: str = Form(""),
        answer_text: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        _guard_llm_usage(request)
        try:
            attempt = interview_practice.submit_practice_answer(
                app.state.root,
                ctx.root,
                uid,
                prep_key=prep_key.strip(),
                question_id=question_id.strip(),
                answer_text=answer_text,
                config_path=app.state.config_path,
            )
        except (LookupError, ValueError) as exc:
            return RedirectResponse(
                f"/interview?prep={quote(prep_key.strip())}&error={quote(str(exc))}",
                status_code=303,
            )
        return RedirectResponse(
            f"/interview?prep={quote(attempt['prep_key'])}&q={quote(attempt['question_id'])}&message={quote('Practice feedback saved.')}#practice",
            status_code=303,
        )

    @app.post("/interview/practice/{attempt_id}/best")
    def interview_practice_mark_best_form(
        request: Request,
        attempt_id: str,
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        updated = saas_db.mark_best_practice_attempt(app.state.root, uid, attempt_id)
        if updated is None:
            return RedirectResponse(
                f"/interview?error={quote('Practice attempt not found.')}",
                status_code=303,
            )
        return RedirectResponse(
            f"/interview?prep={quote(updated['prep_key'])}&q={quote(updated['question_id'])}&message={quote('Marked as best answer.')}#practice",
            status_code=303,
        )

    @app.post("/interview/mock/start")
    def interview_mock_start_form(
        request: Request,
        prep_key: str = Form(""),
        order_mode: str = Form("sequential"),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        _guard_llm_usage(request)
        try:
            session = interview_practice.start_mock_interview(
                app.state.root,
                uid,
                prep_key=prep_key.strip(),
                order_mode=order_mode,
            )
        except (LookupError, ValueError) as exc:
            return RedirectResponse(
                f"/interview?prep={quote(prep_key.strip())}&error={quote(str(exc))}",
                status_code=303,
            )
        return RedirectResponse(
            f"/interview?prep={quote(session['prep_key'])}&mock={quote(session['id'])}#mock-interview",
            status_code=303,
        )

    @app.post("/interview/mock/{session_id}/answer")
    def interview_mock_answer_form(
        request: Request,
        session_id: str,
        answer_text: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        _guard_llm_usage(request)
        try:
            res = interview_practice.submit_mock_answer(
                app.state.root,
                ctx.root,
                uid,
                session_id=session_id,
                answer_text=answer_text,
                config_path=app.state.config_path,
            )
        except LookupError as exc:
            return RedirectResponse(
                f"/interview?error={quote(str(exc))}", status_code=303
            )
        except ValueError as exc:
            existing = saas_db.get_interview_mock_session(app.state.root, uid, session_id)
            prep_q = quote(existing["prep_key"]) if existing else ""
            return RedirectResponse(
                f"/interview?prep={prep_q}&mock={quote(session_id)}&error={quote(str(exc))}#mock-interview",
                status_code=303,
            )
        sess = res["session"]
        return RedirectResponse(
            f"/interview?prep={quote(sess['prep_key'])}&mock={quote(sess['id'])}#mock-interview",
            status_code=303,
        )

    @app.get("/api/interview/practice")
    def api_interview_practice_list(
        request: Request,
        prep_key: str = "",
        question_id: str = "",
    ) -> dict:
        uid = _current_user_id(request)
        if not prep_key.strip():
            raise HTTPException(status_code=400, detail="prep_key is required.")
        prep = saas_db.get_interview_prep(app.state.root, uid, prep_key.strip())
        if prep is None:
            raise HTTPException(status_code=404, detail="Interview guide not found.")
        items = saas_db.list_practice_attempts(
            app.state.root,
            uid,
            prep_key.strip(),
            question_id=question_id.strip() or None,
        )
        return {"count": len(items), "attempts": items}

    @app.post("/api/interview/practice/evaluate")
    async def api_interview_practice_evaluate(request: Request) -> dict:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        _guard_llm_usage(request)
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        try:
            return interview_practice.submit_practice_answer(
                app.state.root,
                ctx.root,
                uid,
                prep_key=str(payload.get("prep_key") or "").strip(),
                question_id=str(payload.get("question_id") or "").strip(),
                answer_text=str(payload.get("answer_text") or ""),
                config_path=app.state.config_path,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/interview/practice/{attempt_id}/best")
    def api_interview_practice_mark_best(request: Request, attempt_id: str) -> dict:
        uid = _current_user_id(request)
        updated = saas_db.mark_best_practice_attempt(app.state.root, uid, attempt_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="Practice attempt not found.")
        return updated

    @app.post("/api/interview/mock/start")
    async def api_interview_mock_start(request: Request) -> dict:
        uid = _current_user_id(request)
        _guard_llm_usage(request)
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        try:
            return interview_practice.start_mock_interview(
                app.state.root,
                uid,
                prep_key=str(payload.get("prep_key") or "").strip(),
                order_mode=str(payload.get("order_mode") or "sequential"),
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/interview/mock/{session_id}")
    def api_interview_mock_detail(request: Request, session_id: str) -> dict:
        uid = _current_user_id(request)
        session = saas_db.get_interview_mock_session(app.state.root, uid, session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Mock interview session not found.")
        attempts = saas_db.list_practice_attempts(
            app.state.root,
            uid,
            session["prep_key"],
            mock_session_id=session["id"],
        )
        return {"session": session, "attempts": attempts}

    @app.post("/api/interview/mock/{session_id}/answer")
    async def api_interview_mock_answer(request: Request, session_id: str) -> dict:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        _guard_llm_usage(request)
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        try:
            return interview_practice.submit_mock_answer(
                app.state.root,
                ctx.root,
                uid,
                session_id=session_id,
                answer_text=str(payload.get("answer_text") or ""),
                config_path=app.state.config_path,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/skill-gaps", response_class=HTMLResponse)
    def skill_gaps_page(
        request: Request,
        gap: str | None = None,
        company: str | None = None,
        role: str | None = None,
        message: str | None = None,
        error: str | None = None,
    ) -> HTMLResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        jobs = upskill_gap.list_analyzable_jobs(app.state.root, ctx.root, uid)
        saved_analyses = saas_db.list_skill_gap_analyses(app.state.root, uid)
        target_key = (gap or "").strip()
        if not target_key and (company or "").strip() and (role or "").strip():
            target_key = interview_prep.make_prep_key(company.strip(), role.strip())

        if target_key:
            active_analysis = saas_db.get_skill_gap_analysis(app.state.root, uid, target_key)
        else:
            active_analysis = saved_analyses[0] if saved_analyses else None

        active_plan = None
        progress_map: dict = {}
        if active_analysis is not None:
            active_plan = upskill_plan.merge_plan_with_progress(
                app.state.root, uid, active_analysis["gap_key"]
            )
            progress_map = saas_db.list_skill_gap_progress(
                app.state.root, uid, active_analysis["gap_key"]
            )

        return render(
            request,
            "skill_gaps.html",
            {
                "jobs": jobs,
                "saved_analyses": saved_analyses,
                "active_analysis": active_analysis,
                "active_plan": active_plan,
                "progress_map": progress_map,
                "progress_labels": upskill_plan.PROGRESS_STATUS_LABELS,
                "requested_gap": gap.strip() if gap else "",
                "selected_gap_key": target_key or (active_analysis["gap_key"] if active_analysis else ""),
                "message": message,
                "error": error,
            },
        )

    @app.post("/skill-gaps/analyze")
    def skill_gaps_analyze_form(
        request: Request,
        job_index: str = Form(""),
        posting_text: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        _guard_llm_usage(request)
        jobs = upskill_gap.list_analyzable_jobs(app.state.root, ctx.root, uid)
        try:
            idx = int(job_index)
            selected = jobs[idx]
        except (ValueError, IndexError):
            return RedirectResponse(
                f"/skill-gaps?error={quote('Invalid job selection. Choose a job from the list.')}",
                status_code=303,
            )
        try:
            record = upskill_gap.analyze_skill_gaps(
                app.state.root,
                ctx.root,
                uid,
                company=str(selected.get("company") or ""),
                role=str(selected.get("role") or ""),
                app_id=str(selected.get("app_id") or ""),
                url=str(selected.get("url") or ""),
                posting_text_override=posting_text,
                config_path=app.state.config_path,
            )
        except ValueError as exc:
            return RedirectResponse(
                f"/skill-gaps?gap={quote(selected['gap_key'])}&error={quote(str(exc))}",
                status_code=303,
            )
        return RedirectResponse(
            f"/skill-gaps?gap={quote(record['gap_key'])}&message={quote('Analisis celah skill tersimpan.')}",
            status_code=303,
        )

    @app.get("/api/skill-gaps")
    def api_skill_gaps_list(request: Request) -> dict:
        uid = _current_user_id(request)
        items = saas_db.list_skill_gap_analyses(app.state.root, uid)
        return {"count": len(items), "analyses": items}

    @app.get("/api/skill-gaps/{gap_key}")
    def api_skill_gap_detail(request: Request, gap_key: str) -> dict:
        uid = _current_user_id(request)
        item = saas_db.get_skill_gap_analysis(app.state.root, uid, gap_key)
        if item is None:
            raise HTTPException(status_code=404, detail="Skill gap analysis not found.")
        return item

    @app.post("/api/skill-gaps/analyze")
    async def api_skill_gaps_analyze(request: Request) -> dict:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        _guard_llm_usage(request)
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        jobs = upskill_gap.list_analyzable_jobs(app.state.root, ctx.root, uid)
        selected = None
        if payload.get("app_id"):
            target_id = str(payload["app_id"]).strip()
            selected = next((j for j in jobs if j.get("app_id") == target_id), None)
            if selected is None:
                raise HTTPException(status_code=404, detail="Application not found in this account.")
        elif payload.get("gap_key"):
            target_key = str(payload["gap_key"]).strip()
            selected = next((j for j in jobs if j.get("gap_key") == target_key), None)
            if selected is None:
                raise HTTPException(status_code=404, detail="Job not found in this account.")
        elif payload.get("job_index") is not None:
            try:
                selected = jobs[int(payload["job_index"])]
            except (ValueError, IndexError) as exc:
                raise HTTPException(status_code=400, detail="Invalid job index.") from exc
        if selected is None:
            raise HTTPException(status_code=400, detail="Pilih lowongan milik akun Anda terlebih dahulu.")
        try:
            return upskill_gap.analyze_skill_gaps(
                app.state.root,
                ctx.root,
                uid,
                company=str(selected.get("company") or ""),
                role=str(selected.get("role") or ""),
                app_id=str(selected.get("app_id") or ""),
                url=str(selected.get("url") or ""),
                posting_text_override=str(payload.get("posting_text") or ""),
                config_path=app.state.config_path,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/skill-gaps/{gap_key}/plan")
    def skill_gaps_plan_form(request: Request, gap_key: str) -> RedirectResponse:
        uid = _current_user_id(request)
        _guard_llm_usage(request)
        try:
            upskill_plan.generate_learning_plan(
                app.state.root,
                uid,
                gap_key=gap_key,
                config_path=app.state.config_path,
            )
        except LookupError as exc:
            return RedirectResponse(
                f"/skill-gaps?error={quote(str(exc))}", status_code=303
            )
        return RedirectResponse(
            f"/skill-gaps?gap={quote(gap_key)}&message={quote('Learning plan created.')}#learning-plan",
            status_code=303,
        )

    @app.post("/skill-gaps/{gap_key}/progress")
    def skill_gaps_progress_form(
        request: Request,
        gap_key: str,
        skill_key: str = Form(""),
        status: str = Form("belum_mulai"),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        try:
            upskill_plan.update_gap_progress(
                app.state.root,
                uid,
                gap_key=gap_key,
                skill_key=skill_key,
                status=status,
            )
        except (LookupError, ValueError) as exc:
            return RedirectResponse(
                f"/skill-gaps?gap={quote(gap_key)}&error={quote(str(exc))}#learning-plan",
                status_code=303,
            )
        return RedirectResponse(
            f"/skill-gaps?gap={quote(gap_key)}&message={quote('Learning status updated.')}#learning-plan",
            status_code=303,
        )

    @app.get("/api/skill-gaps/{gap_key}/plan")
    def api_skill_gap_plan_get(request: Request, gap_key: str) -> dict:
        uid = _current_user_id(request)
        analysis = saas_db.get_skill_gap_analysis(app.state.root, uid, gap_key)
        if analysis is None:
            raise HTTPException(status_code=404, detail="Skill gap analysis not found.")
        plan = upskill_plan.merge_plan_with_progress(app.state.root, uid, gap_key)
        if plan is None:
            raise HTTPException(status_code=404, detail="Learning plan has not been created yet.")
        return plan

    @app.post("/api/skill-gaps/{gap_key}/plan")
    def api_skill_gap_plan_generate(request: Request, gap_key: str) -> dict:
        uid = _current_user_id(request)
        _guard_llm_usage(request)
        try:
            return upskill_plan.generate_learning_plan(
                app.state.root,
                uid,
                gap_key=gap_key,
                config_path=app.state.config_path,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/skill-gaps/{gap_key}/progress")
    async def api_skill_gap_progress_update(request: Request, gap_key: str) -> dict:
        uid = _current_user_id(request)
        try:
            payload = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON body.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        try:
            return upskill_plan.update_gap_progress(
                app.state.root,
                uid,
                gap_key=gap_key,
                skill_key=str(payload.get("skill_key") or ""),
                status=str(payload.get("status") or ""),
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/interview")
    def interview_start(
        request: Request,
        application: str = Form(""),
        stage: str = Form(""),
        date: str = Form(""),
        format: str = Form(""),
        interviewers: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        _guard_llm_usage(request)
        rows = state_views.tracker_applications(ctx.root)
        try:
            index = int(application)
            selected = rows[index]
        except (ValueError, IndexError):
            return RedirectResponse(
                f"/interview?error={quote('Invalid selection. Choose an item from the list.')}", status_code=303
            )
        job_id = app.state.jobs.submit(
            "interview",
            lambda log: pipeline.run_interview(
                ctx,
                str(selected.get("company") or ""),
                str(selected.get("role") or ""),
                stage=stage,
                date=date,
                format=format,
                interviewers=interviewers,
                log=log,
            ),
            user_id=uid,
        )
        return RedirectResponse(f"/interview?job={job_id}", status_code=303)

    @app.get("/outcome", response_class=HTMLResponse)
    def outcome_page(
        request: Request,
        message: str | None = None,
        filter: str = Query(""),
    ) -> HTMLResponse:
        ctx = _ctx(request)
        raw_filter = filter.strip().lower()
        allowed_filters = {"all", "offer", "interview", "rejected"}
        filter_notice = ""
        if raw_filter and raw_filter not in allowed_filters:
            filter_notice = f"Unknown filter '{raw_filter}'. Showing all tracked applications."
            active_filter = "all"
        else:
            active_filter = raw_filter or "all"
        return render(
            request,
            "outcome.html",
            {
                "applications": state_views.tracker_applications(ctx.root),
                "history": state_views.outcome_history(ctx.root),
                "message": message,
                "active_filter": active_filter,
                "filter_notice": filter_notice,
            },
        )

    @app.post("/outcome")
    def outcome_start(
        request: Request,
        company: str = Form(""),
        role: str = Form(""),
        status: str = Form(""),
        date: str = Form(""),
        notes: str = Form(""),
    ) -> RedirectResponse:
        ctx = _ctx(request)
        try:
            pipeline.run_outcome(
                ctx,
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
            f"/outcome?message={quote('Tracker diperbarui.')}", status_code=303
        )

    @app.get("/report", response_class=HTMLResponse)
    def report_page(request: Request, error: str | None = None) -> HTMLResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        report = ctx.root / pipeline.REPORT_PATH
        offline_summary = offline_report.collect_offline_report_data(
            app.state.root, uid
        )
        counts = state_views.pipeline_counts(
            ctx.root,
            user_id=uid,
            db_root=app.state.root,
        )
        return render(
            request,
            "report.html",
            {
                "report_exists": report.is_file(),
                "offline_summary": offline_summary,
                "counts": counts,
                "error": error,
            },
        )

    @app.get("/report/offline")
    def report_offline_view(
        request: Request,
        download: int = 0,
    ) -> HTMLResponse:
        uid = _current_user_id(request)
        rendered_html, _ = offline_report.generate_offline_report_html(
            app.state.root, uid
        )
        headers = {"Content-Security-Policy": offline_report.OFFLINE_REPORT_CSP}
        if download:
            headers["Content-Disposition"] = (
                'attachment; filename="laporan-lamaran-offline.html"'
            )
        return HTMLResponse(rendered_html, headers=headers)

    @app.post("/report")
    def report_start(request: Request) -> RedirectResponse:
        ctx = _ctx(request)
        result = pipeline.run_report(ctx)
        if result.returncode == 0:
            return RedirectResponse("/report/view", status_code=303)
        message = (result.stderr or result.stdout or "Report generation failed. Check your tracker data and try again.")[:500]
        return RedirectResponse(
            f"/report?error={quote(message)}", status_code=303
        )

    @app.get("/report/view")
    def report_view(request: Request) -> FileResponse:
        ctx = _ctx(request)
        target = resolve_repo_path(
            ctx.root, pipeline.REPORT_PATH, allowed_files=(pipeline.REPORT_PATH,)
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
        uid = _current_user_id(request)
        ctx = _ctx(request)
        saved_prof = saas_db.get_profile(app.state.root, uid)
        default_city = str(saved_prof.get("location") or "").strip() if saved_prof else ""
        return render(
            request,
            "salary.html",
            {
                "result": None,
                "error": error,
                "company": "",
                "city": default_city,
                "city_from_profile": bool(default_city),
                "overview": state_views.salary_overview(ctx.root),
            },
        )

    @app.post("/salary", response_class=HTMLResponse)
    def salary_start(
        request: Request,
        company: str = Form(""),
        city: str = Form(""),
    ) -> HTMLResponse:
        ctx = _ctx(request)
        c_val = company.strip()
        city_val = city.strip()
        if not c_val:
            return render(
                request,
                "salary.html",
                {
                    "result": None,
                    "error": "Company is required.",
                    "company": c_val,
                    "city": city_val,
                    "overview": state_views.salary_overview(ctx.root),
                },
            )
        result = pipeline.run_salary(ctx, c_val, city_val)
        return render(
            request,
            "salary.html",
            {
                "result": result,
                "error": None,
                "company": c_val,
                "city": city_val,
                "overview": state_views.salary_overview(ctx.root, company=c_val, city=city_val),
            },
        )

    @app.get("/verify", response_class=HTMLResponse)
    def verify_page(request: Request, error: str | None = None) -> HTMLResponse:
        ctx = _ctx(request)
        return render(
            request,
            "verify.html",
            {
                "options": state_views.pdf_options(ctx.root),
                "result": None,
                "error": error,
                "selected": None,
            },
        )

    @app.post("/verify", response_class=HTMLResponse)
    async def verify_start(request: Request) -> HTMLResponse:
        uid = _current_user_id(request)
        upload_limiter = app.state.upload_limiter
        if upload_limiter.is_blocked(uid):
            return PlainTextResponse(
                "Too many file upload attempts. Please try again later.",
                status_code=429,
                headers={"Retry-After": str(upload_limiter.retry_after(uid))},
            )
        form = await _cached_form(request)
        existing = str(form.get("existing") or "")
        upload = form.get("upload")
        ctx = _ctx(request)
        options = state_views.pdf_options(ctx.root)
        temp_dir = None
        selected: dict[str, Any] | None = None
        try:
            if upload is not None and upload.filename:
                upload_limiter.record_failure(uid)
                if not upload.filename.lower().endswith(".pdf"):
                    raise HTTPException(
                        status_code=400, detail="Only .pdf files are allowed."
                    )
                temp_dir = tempfile.mkdtemp(prefix="portal-verify-")
                target = Path(temp_dir) / "candidate.pdf"
                total = 0
                first_chunk = True
                with target.open("wb") as handle:
                    while True:
                        chunk = await upload.read(1024 * 1024)
                        if not chunk:
                            break
                        if first_chunk:
                            first_chunk = False
                            if chunk.lstrip()[:5] != b"%PDF-":
                                raise HTTPException(
                                    status_code=400,
                                    detail="Uploaded file is not a valid PDF.",
                                )
                        total += len(chunk)
                        if total > 10 * 1024 * 1024:
                            raise HTTPException(
                                status_code=400,
                                detail="PDF terlalu besar; maksimal 10 MB.",
                            )
                        handle.write(chunk)
                if total == 0:
                    raise HTTPException(status_code=400, detail="File is empty.")
                selected = {
                    "name": Path(upload.filename).name,
                    "path": "",
                    "folder": "Unggahan",
                    "size_label": state_views._format_file_size(total),
                    "pages": state_views._pdf_page_count(target),
                }
            elif existing:
                target = resolve_repo_path(
                    ctx.root, existing, allowed_dirs=VERIFY_DIRS
                )
                if target is None:
                    raise HTTPException(status_code=404, detail="PDF not found.")
                matched_opt = next((opt for opt in options if opt["path"] == existing), None)
                if matched_opt is not None:
                    selected = matched_opt
                else:
                    try:
                        size_label = state_views._format_file_size(target.stat().st_size)
                    except OSError:
                        size_label = ""
                    selected = {
                        "name": target.name,
                        "path": existing,
                        "folder": "Tersimpan",
                        "size_label": size_label,
                        "pages": state_views._pdf_page_count(target),
                    }
            else:
                return render(
                    request,
                    "verify.html",
                    {
                        "options": options,
                        "result": None,
                        "error": "Select or upload a PDF.",
                        "selected": None,
                    },
                )
            result = pipeline.run_verify(ctx, target)
            return render(
                request,
                "verify.html",
                {
                    "options": options,
                    "result": result,
                    "error": None,
                    "selected": selected,
                },
            )
        finally:
            if temp_dir is not None:
                shutil.rmtree(temp_dir, ignore_errors=True)

    @app.get("/scrape", response_class=HTMLResponse)
    def scrape_page(
        request: Request,
        message: str | None = None,
        ingest_message: str | None = None,
        ingest_error: str | None = None,
        history_message: str | None = None,
        history_error: str | None = None,
        sort: str = Query(""),
    ) -> HTMLResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        summary = billing.get_billing_summary(app.state.root, uid)
        job = _job_record(app, request)
        raw_sort = sort.strip().lower()
        filter_notice = ""
        if raw_sort and raw_sort not in state_views.SORT_LABELS:
            filter_notice = f"Unknown sort '{raw_sort}'. Using Newest posted."
            sort_key = "newest"
        else:
            sort_key = raw_sort or "newest"
        rows = state_views.scrape_rows(
            ctx.root, owner_root=app.state.root, user_id=uid
        )
        if raw_sort in state_views.SORT_LABELS:
            rows = state_views.sort_job_rows(rows, sort_key)
        return render(
            request,
            "scrape.html",
            {
                "rows": rows,
                "sort_key": sort_key,
                "sort_label": state_views.SORT_LABELS[sort_key],
                "sort_options": state_views.SORT_LABELS,
                "filter_notice": filter_notice,
                "adapters": adapters.adapter_catalog(app.state.root, uid),
                "plan": summary["plan"],
                "job": job,
                "job_stages": state_views.build_scrape_stages(job),
                "ingest_stages": state_views.build_scrape_stages(
                    ingest_message=ingest_message,
                    ingest_error=ingest_error,
                ),
                "scheduler": _scrape_scheduler_for(uid).status(),
                "message": message,
                "ingest_message": ingest_message,
                "ingest_error": ingest_error,
                "ingest_url": "",
                "history_message": history_message,
                "history_error": history_error,
            },
        )

    @app.post("/scrape/ingest-html", response_class=HTMLResponse)
    async def scrape_ingest_html(request: Request) -> Response:
        from jobsearch import ingest as ingest_mod

        uid = _current_user_id(request)
        _guard_scrape_usage(request)
        ctx = _ctx(request)
        summary = billing.get_billing_summary(app.state.root, uid)
        submitted_url = ""
        started_mono = time.monotonic()

        def _record_ingest_activity(
            status: str,
            *,
            log_lines: list[str],
            job_key: str = "",
            job_url: str = "",
            result_data: dict | None = None,
            last_msg: str = "",
        ) -> None:
            if saas_db.get_user(app.state.root, uid) is None:
                return
            elapsed = max(0, int((time.monotonic() - started_mono) * 1000))
            saas_db.record_instant_activity(
                app.state.root,
                uid,
                name="ingest_html",
                status=status,
                job_key=job_key,
                job_url=job_url,
                log_lines=log_lines,
                result=result_data,
                duration_ms=elapsed,
                last_message=last_msg,
            )

        def _render_error(msg: str, *, status_code: int = 400) -> HTMLResponse:
            _record_ingest_activity(
                "failed",
                job_url=submitted_url,
                log_lines=[
                    f"Impor HTML manual (url={submitted_url or '-'})",
                    f"FAILED: {msg}",
                ],
                result_data={"error": msg},
                last_msg=msg,
            )
            job = _job_record(app, request)
            return render(
                request,
                "scrape.html",
                {
                    "rows": state_views.scrape_rows(
                        ctx.root, owner_root=app.state.root, user_id=uid
                    ),
                    "adapters": adapters.adapter_catalog(app.state.root, uid),
                    "plan": summary["plan"],
                    "job": job,
                    "job_stages": state_views.build_scrape_stages(job),
                    "ingest_stages": state_views.build_scrape_stages(
                        ingest_error=msg,
                        ingest_url=submitted_url,
                    ),
                    "scheduler": _scrape_scheduler_for(uid).status(),
                    "message": None,
                    "ingest_message": None,
                    "ingest_error": msg,
                    "ingest_url": submitted_url,
                    "history_message": None,
                    "history_error": None,
                },
                status_code=status_code,
            )

        try:
            form = await _cached_form(request)
        except Exception:  # noqa: BLE001 - oversized multipart field
            return _render_error(
                f"Ukuran teks HTML melebihi batas {ingest_mod.MAX_INGEST_LABEL}. "
                "Tempel hanya markup halaman lowongan."
            )

        submitted_url = str(form.get("url") or "").strip()
        html_text = str(form.get("html_text") or "")
        html_file = form.get("html_file")

        raw_bytes: bytes | None = None
        if html_file is not None and getattr(html_file, "filename", None):
            try:
                filename = str(html_file.filename).strip().lower()
                if not filename.endswith((".html", ".htm")):
                    return _render_error(
                        "Unsupported file format. Upload a .html or .htm file."
                    )
                chunks: list[bytes] = []
                total = 0
                while True:
                    chunk = await html_file.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > ingest_mod.MAX_INGEST_BYTES:
                        return _render_error(
                            f"Ukuran file HTML melebihi batas {ingest_mod.MAX_INGEST_LABEL}. "
                            "Simpan hanya halaman lowongan tanpa aset tambahan."
                        )
                    chunks.append(chunk)
                raw_bytes = b"".join(chunks)
                if not raw_bytes:
                    return _render_error(
                        "HTML file is empty. Select a .html file containing a job posting."
                    )
            finally:
                await html_file.close()
        elif html_text.strip():
            raw_bytes = html_text.encode("utf-8", errors="replace")
            if len(raw_bytes) > ingest_mod.MAX_INGEST_BYTES:
                return _render_error(
                    f"Ukuran teks HTML melebihi batas {ingest_mod.MAX_INGEST_LABEL}. "
                    "Tempel hanya markup halaman lowongan."
                )
        else:
            return _render_error(
                "HTML file or markup is required. Upload a .html file or paste HTML first."
            )

        try:
            result = pipeline.run_ingest_html(
                ctx,
                raw_bytes,
                url=submitted_url or None,
            )
        except pipeline.PipelineError as exc:
            status = 402 if "kuota" in str(exc).lower() else 400
            return _render_error(str(exc), status_code=status)

        if result.get("added"):
            msg = f"Imported '{result.get('title')}' from manual HTML."
        elif result.get("updated"):
            msg = f"Updated '{result.get('title')}' from manual HTML (status reset to new)."
        elif result.get("already_applied"):
            msg = f"'{result.get('title')}' is already in your application tracker."
        else:
            msg = f"'{result.get('title')}' is already in your scraped jobs list."
        _record_ingest_activity(
            "succeeded",
            job_key=str(result.get("key") or ""),
            job_url=str(result.get("url") or submitted_url or ""),
            log_lines=[
                f"URL: {result.get('url') or submitted_url or '-'}",
                f"Judul: {result.get('title') or '-'} ({result.get('company') or '-'})",
                f"Guard: {result.get('guard') or 'clean'}",
                msg,
            ],
            result_data=result,
            last_msg=msg,
        )
        return RedirectResponse(
            f"/scrape?ingest_message={quote(msg)}#manual-html",
            status_code=303,
        )

    @app.post("/scrape/jobs/{job_key}/process")
    def scrape_process_job_chain(request: Request, job_key: str) -> RedirectResponse:
        uid = _current_user_id(request)
        _guard_scrape_usage(request)
        _guard_llm_usage(request)
        ctx = _ctx(request)
        seen = state_views.load_seen(ctx.root)
        entry = seen.get(job_key)
        if not isinstance(entry, dict):
            return RedirectResponse(
                f"/scrape?message={quote('Job not found in list.')}",
                status_code=303,
            )
        job_url = str(entry.get("url") or "").strip()
        job_id = app.state.jobs.submit(
            "process_job",
            lambda log: pipeline.run_process_job_chain(ctx, job_key, log),
            user_id=uid,
            job_key=job_key,
            job_url=job_url,
        )
        return RedirectResponse(f"/scrape?job={job_id}", status_code=303)

    @app.post("/scrape/jobs/{job_key}/delete")
    def scrape_delete_job_history(request: Request, job_key: str) -> RedirectResponse:
        from jobsearch import history as history_mod

        uid = _current_user_id(request)
        ctx = _ctx(request)
        try:
            res = history_mod.forget_job_history(
                ctx.root,
                job_key,
                owner_root=app.state.root,
                user_id=uid,
            )
        except history_mod.HistoryError as exc:
            return RedirectResponse(
                f"/scrape?history_error={quote(str(exc))}#jobs-found",
                status_code=303,
            )
        return RedirectResponse(
            f"/scrape?history_message={quote(res['message'])}#jobs-found",
            status_code=303,
        )

    @app.post("/scrape/history/clear")
    def scrape_clear_job_history(
        request: Request,
        confirm_text: str = Form(""),
    ) -> RedirectResponse:
        from jobsearch import history as history_mod

        uid = _current_user_id(request)
        ctx = _ctx(request)
        if confirm_text.strip().upper() != "DELETE":
            err = "Confirmation did not match. Type DELETE in the confirmation field first."
            return RedirectResponse(
                f"/scrape?history_error={quote(err)}#delete-history",
                status_code=303,
            )
        res = history_mod.clear_job_history(
            ctx.root,
            owner_root=app.state.root,
            user_id=uid,
        )
        return RedirectResponse(
            f"/scrape?history_message={quote(res['message'])}#jobs-found",
            status_code=303,
        )

    @app.post("/scrape/adapters")
    def scrape_adapters_run(
        request: Request,
        query: str = Form(""),
        location: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        _guard_scrape_usage(request)
        job_id = app.state.jobs.submit(
            "scrape",
            lambda log: pipeline.run_scrape_adapters(
                ctx,
                log,
                query=query or None,
                location=location or None,
            ),
            user_id=uid,
        )
        return RedirectResponse(f"/scrape?job={job_id}", status_code=303)

    @app.post("/api/scrape/adapters")
    async def api_scrape_adapters_run(request: Request) -> dict:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        _guard_scrape_usage(request)
        payload: dict = {}
        try:
            body = await request.json()
            if isinstance(body, dict):
                payload = body
        except Exception:  # noqa: BLE001 - optional JSON body
            payload = {}
        report = pipeline.run_scrape_adapters(
            ctx,
            lambda _msg: None,
            query=payload.get("query"),
            location=payload.get("location"),
            fetch_details=bool(payload.get("fetch_details", True)),
        )
        return report

    @app.post("/scrape")
    def scrape_start(request: Request) -> RedirectResponse:
        uid = _current_user_id(request)
        _guard_scrape_usage(request)
        outcome = _scrape_scheduler_for(uid).trigger_now()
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
    def scrape_scheduler_run(request: Request) -> RedirectResponse:
        uid = _current_user_id(request)
        _guard_scrape_usage(request)
        outcome = _scrape_scheduler_for(uid).trigger_now()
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
    def scrape_scheduler_stop(request: Request) -> RedirectResponse:
        _scrape_scheduler_for(_current_user_id(request)).disable()
        return RedirectResponse(
            f"/scrape?message={quote('Penjadwal scrape dihentikan.')}",
            status_code=303,
        )

    @app.post("/scrape/scheduler/start")
    def scrape_scheduler_start(request: Request) -> RedirectResponse:
        _scrape_scheduler_for(_current_user_id(request)).enable()
        return RedirectResponse(
            f"/scrape?message={quote('Penjadwal scrape diaktifkan.')}",
            status_code=303,
        )

    @app.get("/api/scrape/scheduler")
    def scrape_scheduler_status(request: Request) -> dict:
        return _scrape_scheduler_for(_current_user_id(request)).status()

    @app.get("/rank", response_class=HTMLResponse)
    def rank_page(request: Request) -> HTMLResponse:
        ctx = _ctx(request)
        raw_filter = request.query_params.get("filter", "").strip().lower()
        filter_notice = ""
        if raw_filter and raw_filter not in {"all", "shortlist"}:
            filter_notice = f"Unknown filter '{raw_filter}'. Showing all ranked jobs."
            shortlisted_only = False
        else:
            shortlisted_only = (
                request.query_params.get("shortlisted") == "1"
                or raw_filter == "shortlist"
            )
        raw_sort = request.query_params.get("sort", "").strip().lower()
        if raw_sort and raw_sort not in state_views.SORT_LABELS:
            extra = f"Unknown sort '{raw_sort}'. Using Highest score."
            filter_notice = f"{filter_notice} {extra}".strip()
            sort_key = "score_desc"
        else:
            sort_key = raw_sort or "score_desc"
        rows = state_views.rank_rows(ctx.root, shortlisted_only)
        if raw_sort in state_views.SORT_LABELS:
            rows = state_views.sort_job_rows(rows, sort_key)
        return render(
            request,
            "rank.html",
            {
                "rows": rows,
                "summary": state_views.rank_summary(ctx.root),
                "shortlisted_only": shortlisted_only,
                "sort_key": sort_key,
                "sort_label": state_views.SORT_LABELS[sort_key],
                "sort_options": state_views.SORT_LABELS,
                "filter_notice": filter_notice,
                "job": _job_record(app, request),
            },
        )

    @app.post("/rank")
    def rank_start(request: Request) -> RedirectResponse:
        uid = _current_user_id(request)
        _guard_llm_usage(request)
        ctx = _ctx(request)
        return _submit(
            app,
            "rank",
            lambda log: pipeline.run_rank(ctx, log),
            user_id=uid,
        )

    @app.get("/apply", response_class=HTMLResponse)
    def apply_page(
        request: Request,
        error: str | None = None,
        message: str | None = None,
        url: str = "",
        status: str | None = None,
    ) -> HTMLResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        cleaned_url = url.strip()
        if cleaned_url and not cleaned_url.startswith(("http://", "https://")):
            cleaned_url = ""
        status_filter = status if status in approvals.VALID_STATUSES else None
        counts = approvals.status_counts(ctx.root, user_id=uid)
        job = _job_record(app, request)
        if job and isinstance(job.get("result"), dict):
            result = dict(job["result"])
            for field, prefix in (
                ("cv_file", "cv"),
                ("cover_letter_file", "cover"),
            ):
                links = state_views.document_links(ctx.root, str(result.get(field) or ""))
                result[f"{prefix}_download_path"] = links["download_path"]
                result[f"{prefix}_blocked"] = links["blocked"]
            job = {**job, "result": result}
        return render(
            request,
            "apply.html",
            {
                "job": job,
                "apply_stages": state_views.build_apply_stages(job, url=cleaned_url),
                "error": error,
                "message": message,
                "url": cleaned_url,
                "status_filter": status_filter,
                "counts": counts,
                "total_applications": sum(counts.values()),
                "billing": billing.get_billing_summary(app.state.root, uid),
                "applications": state_views.apply_review_items(
                    ctx.root,
                    status_filter=status_filter,
                    user_id=uid,
                    db_root=app.state.root,
                ),
            },
        )

    @app.post("/apply")
    def apply_start(request: Request, url: str = Form("")) -> RedirectResponse:
        url = url.strip()
        if not url.startswith(("http://", "https://")):
            return RedirectResponse(
                f"/apply?error={quote('Job URL must start with http:// or https://. Check the URL and try again.')}", status_code=303
            )
        uid = _current_user_id(request)
        _guard_llm_usage(request)
        ctx = _ctx(request)
        matched_key = ""
        norm_target = url.rstrip("/")
        for k, ent in state_views.load_seen(ctx.root).items():
            if isinstance(ent, dict) and str(ent.get("url") or "").strip().rstrip("/") == norm_target:
                matched_key = str(k)
                break
        try:
            job_id = app.state.jobs.submit(
                "apply",
                lambda log: pipeline.run_apply(ctx, url, log),
                user_id=uid,
                job_key=matched_key,
                job_url=url,
            )
        except Exception as exc:  # noqa: BLE001 - avoid raw 500 on anticipated submit errors
            return RedirectResponse(
                f"/apply?error={quote(str(exc) or 'Could not start draft preparation. Try again.')}&url={quote(url)}",
                status_code=303,
            )
        return RedirectResponse(f"/apply?job={job_id}", status_code=303)

    @app.post("/apply/{app_id}/approve")
    def apply_approve(request: Request, app_id: str) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        try:
            approvals.approve_application(
                ctx.root, app_id, user_id=uid, db_root=app.state.root
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="Application not found.") from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/apply?error={quote(str(exc))}#review-{app_id}", status_code=303
            )
        return RedirectResponse(
            f"/apply?message={quote('Draft approved. Submit manually, then mark it sent.')}#review-{app_id}",
            status_code=303,
        )

    @app.post("/apply/{app_id}/skip")
    def apply_skip(request: Request, app_id: str) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        try:
            approvals.skip_application(
                ctx.root, app_id, user_id=uid, db_root=app.state.root
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="Application not found.") from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/apply?error={quote(str(exc))}#review-{app_id}", status_code=303
            )
        return RedirectResponse(
            f"/apply?message={quote('Application skipped.')}#review-{app_id}",
            status_code=303,
        )

    @app.post("/apply/{app_id}/revise")
    def apply_revise(
        request: Request, app_id: str, notes: str = Form("")
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        try:
            entry = approvals.request_changes(
                ctx.root, app_id, notes, user_id=uid, db_root=app.state.root
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="Application not found.") from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/apply?error={quote(str(exc))}#review-{app_id}", status_code=303
            )
        target_url = str(entry.get("url") or "").strip()
        if target_url.startswith(("http://", "https://")):
            _guard_llm_usage(request)
            revision_note = str(entry.get("revision_note") or "")
            job_id = app.state.jobs.submit(
                "apply",
                lambda log: pipeline.run_apply(
                    ctx, target_url, log, revision_note=revision_note
                ),
                user_id=uid,
            )
            return RedirectResponse(f"/apply?job={job_id}#review-{app_id}", status_code=303)
        return RedirectResponse(
            f"/apply?message={quote('Revision note saved on draft.')}#review-{app_id}",
            status_code=303,
        )

    @app.post("/apply/{app_id}/mark-applied")
    def apply_mark_applied(
        request: Request,
        app_id: str,
        notes: str = Form(""),
        date: str = Form(""),
    ) -> RedirectResponse:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        try:
            approvals.mark_applied(
                ctx.root,
                app_id,
                notes=notes,
                applied_date=date,
                user_id=uid,
                db_root=app.state.root,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail="Application not found.") from exc
        except ValueError as exc:
            return RedirectResponse(
                f"/apply?error={quote(str(exc))}#review-{app_id}", status_code=303
            )
        return RedirectResponse(
            f"/apply?message={quote('Application marked sent.')}#review-{app_id}",
            status_code=303,
        )

    @app.get("/api/applications")
    def applications_list(
        request: Request, status: str | None = Query(None)
    ) -> dict:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        status_filter = status if status in approvals.VALID_STATUSES else None
        return {
            "counts": approvals.status_counts(ctx.root, user_id=uid),
            "applications": approvals.list_applications(
                ctx.root,
                status_filter=status_filter,
                user_id=uid,
                db_root=app.state.root,
            ),
        }

    @app.get("/api/applications/{app_id}")
    def application_detail(request: Request, app_id: str) -> dict:
        uid = _current_user_id(request)
        ctx = _ctx(request)
        entry = approvals.get_application(
            ctx.root, app_id, user_id=uid, db_root=app.state.root
        )
        if entry is None:
            raise HTTPException(status_code=404, detail="Application not found.")
        return entry

    @app.get("/download")
    def download(
        request: Request,
        path: str = Query(""),
        inline: int = Query(0),
    ) -> FileResponse:
        ctx = _ctx(request)
        target = resolve_repo_path(ctx.root, path, allowed_dirs=DOWNLOAD_DIRS)
        if target is None:
            raise HTTPException(status_code=404, detail="file not found")
        if target.suffix.lower() == ".tex":
            raise HTTPException(
                status_code=403,
                detail="LaTeX source files are not downloadable; compile to PDF first.",
            )
        if inline:
            is_pdf = target.suffix.lower() == ".pdf"
            media_type = "application/pdf" if is_pdf else None
            headers = (
                {
                    "X-Frame-Options": "SAMEORIGIN",
                    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'self'",
                }
                if is_pdf
                else None
            )
            return FileResponse(
                target,
                filename=target.name,
                media_type=media_type,
                content_disposition_type="inline",
                headers=headers,
            )
        return FileResponse(target, filename=target.name)

    @app.get("/activity", response_class=HTMLResponse)
    def activity_page(
        request: Request,
        kind: str = Query(""),
        status: str = Query(""),
        id: str = Query(""),
    ) -> HTMLResponse:
        uid = _current_user_id(request)
        cleaned_kind = kind.strip()
        raw_status = status.strip().lower()
        filter_notice = ""
        if raw_status and raw_status not in saas_db.ACTIVITY_STATUSES:
            filter_notice = f"Unknown status filter '{raw_status}'. Showing all activity."
            cleaned_status = ""
        else:
            cleaned_status = raw_status
        all_activities = saas_db.list_activities(app.state.root, uid, limit=200)
        kind_status_counts: dict[str, int] = {}
        for item in all_activities:
            k = str(item.get("name") or "")
            s = str(item.get("status") or "").lower()
            combo = f"{k}|{s}"
            kind_status_counts[combo] = kind_status_counts.get(combo, 0) + 1
            kind_status_counts[f"{k}|"] = kind_status_counts.get(f"{k}|", 0) + 1
            kind_status_counts[f"|{s}"] = kind_status_counts.get(f"|{s}", 0) + 1
            kind_status_counts["|"] = kind_status_counts.get("|", 0) + 1
        if cleaned_kind or cleaned_status:
            activities = saas_db.list_activities(
                app.state.root,
                uid,
                kind=cleaned_kind or None,
                status=cleaned_status or None,
                limit=200,
            )
        else:
            activities = all_activities
        back_params = {}
        if cleaned_kind:
            back_params["kind"] = cleaned_kind
        if cleaned_status:
            back_params["status"] = cleaned_status
        back_url = f"/activity?{urlencode(back_params)}" if back_params else "/activity"
        active_filters: list[dict[str, str]] = []
        if cleaned_kind:
            params = {"status": cleaned_status} if cleaned_status else {}
            remove_url = f"/activity?{urlencode(params)}" if params else "/activity"
            active_filters.append(
                {"label": f"Process: {cleaned_kind}", "remove_url": remove_url}
            )
        if cleaned_status:
            params = {"kind": cleaned_kind} if cleaned_kind else {}
            remove_url = f"/activity?{urlencode(params)}" if params else "/activity"
            active_filters.append(
                {"label": f"Status: {cleaned_status}", "remove_url": remove_url}
            )
        selected_raw = (
            saas_db.get_activity(app.state.root, uid, id.strip())
            if id.strip()
            else None
        )
        selected = (
            state_views.format_activity_row(selected_raw)
            if selected_raw is not None
            else None
        )
        has_active = any(
            item.get("status") in ("queued", "running") for item in activities
        ) or bool(selected and selected.get("status") in ("queued", "running"))
        return render(
            request,
            "activity.html",
            {
                "activities": [
                    state_views.format_activity_row(item) for item in activities
                ],
                "total_count": len(all_activities),
                "active_filters": active_filters,
                "filter_notice": filter_notice,
                "back_url": back_url,
                "kind_status_counts_json": json.dumps(kind_status_counts),
                "selected_activity": selected,
                "kind_filter": cleaned_kind,
                "status_filter": cleaned_status,
                "kind_options": saas_db.list_activity_kinds(app.state.root, uid),
                "status_options": list(saas_db.ACTIVITY_STATUSES),
                "has_active": has_active,
            },
        )

    @app.get("/api/activities")
    def api_list_activities(
        request: Request,
        kind: str = Query(""),
        status: str = Query(""),
        id: str = Query(""),
        limit: int = Query(100),
    ) -> dict:
        uid = _current_user_id(request)
        cleaned_kind = kind.strip() or None
        cleaned_status = status.strip().lower() or None
        activities = [
            state_views.format_activity_row(item)
            for item in saas_db.list_activities(
                app.state.root,
                uid,
                kind=cleaned_kind,
                status=cleaned_status,
                limit=limit,
            )
        ]
        selected_raw = (
            saas_db.get_activity(app.state.root, uid, id.strip())
            if id.strip()
            else None
        )
        selected = (
            state_views.format_activity_row(selected_raw)
            if selected_raw is not None
            else None
        )
        has_active = any(
            item.get("status") in ("queued", "running") for item in activities
        ) or bool(selected and selected.get("status") in ("queued", "running"))
        return {
            "activities": activities,
            "selected": selected,
            "has_active": has_active,
        }

    @app.get("/api/activities/{activity_id}")
    def api_get_activity(request: Request, activity_id: str) -> dict:
        uid = _current_user_id(request)
        item = saas_db.get_activity(app.state.root, uid, activity_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Activity not found.")
        return state_views.format_activity_row(item)

    @app.get("/api/jobs/latest")
    def latest_job(request: Request, name: str = Query("")) -> dict:
        uid = _current_user_id(request)
        record = app.state.jobs.latest(name or None, user_id=uid)
        if record is None:
            raise HTTPException(status_code=404, detail="job not found")
        return record

    @app.get("/api/jobs/{job_id}")
    def job(request: Request, job_id: str) -> dict:
        uid = _current_user_id(request)
        record = app.state.jobs.get(job_id, user_id=uid)
        if record is None:
            raise HTTPException(status_code=404, detail="job not found")
        return record

    return app
