"""CSRF protection for the portal.

One random token per signed session. Unsafe requests must carry the token in
an ``X-CSRF-Token`` header or in a ``csrf_token`` form field. The request body
is buffered so FastAPI's form/UploadFile parsing can read it again downstream.
"""

from __future__ import annotations

import hmac
import secrets

from fastapi.responses import PlainTextResponse
from starlette.requests import Request

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


class CSRFMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        static_request = request.url.path.startswith("/static/")
        bearer_api_request = request.url.path in {"/api/profile", "/api/extension/submission"}
        if not static_request and not bearer_api_request and not request.session.get("csrf_token"):
            request.session["csrf_token"] = secrets.token_urlsafe(32)

        if request.method in SAFE_METHODS or static_request or bearer_api_request:
            await self.app(scope, receive, send)
            return

        # Buffer once; multipart/form parsing is replayed for the route.
        body = await request.body()
        supplied = request.headers.get("x-csrf-token", "")
        if not supplied:
            content_type = request.headers.get("content-type", "")
            if content_type.startswith(
                ("application/x-www-form-urlencoded", "multipart/form-data")
            ):
                form = await request.form()
                supplied = str(form.get("csrf_token") or "")
        expected = str(request.session.get("csrf_token", ""))
        if not supplied or not hmac.compare_digest(expected, supplied):
            response = PlainTextResponse("CSRF token tidak valid.", status_code=403)
            await response(scope, receive, send)
            return

        async def replay_body():
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay_body, send)
