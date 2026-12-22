"""ASGI request-body size limit applied before CSRF/form parsing."""

from __future__ import annotations

from starlette.responses import PlainTextResponse

MAX_BODY_BYTES = 6 * 1024 * 1024
UPLOAD_BODY_BYTES = 12 * 1024 * 1024
PATH_LIMITS = {
    "/profile/from-cv": UPLOAD_BODY_BYTES,
    "/verify": UPLOAD_BODY_BYTES,
    "/scrape/ingest-html": 6 * 1024 * 1024,
}


class _BodyTooLarge(Exception):
    pass


class BodyLimitMiddleware:
    def __init__(self, app, *, max_body_bytes: int = MAX_BODY_BYTES, path_limits: dict[str, int] | None = None):
        self.app = app
        self.max_body_bytes = int(max_body_bytes)
        self.path_limits = dict(PATH_LIMITS if path_limits is None else path_limits)

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        limit = int(self.path_limits.get(path, self.max_body_bytes))
        raw_headers = {key.lower(): value for key, value in scope.get("headers", [])}
        content_length = raw_headers.get(b"content-length")
        if content_length:
            try:
                declared = int(content_length)
            except (TypeError, ValueError):
                declared = 0
            if declared > limit:
                response = PlainTextResponse("Request body too large.", status_code=413)
                await response(scope, receive, send)
                return

        received = 0
        response_started = False

        async def receive_limited():
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body") or b"")
                if received > limit:
                    raise _BodyTooLarge()
            return message

        async def send_tracked(message):
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive_limited, send_tracked)
        except _BodyTooLarge:
            if not response_started:
                response = PlainTextResponse("Request body too large.", status_code=413)
                await response(scope, receive, send)
