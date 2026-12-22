"""Polite HTTP client with per-adapter rate limit, UA rotation, backoff, and robots.txt."""

from __future__ import annotations

import email.utils
import random
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import unquote, urlsplit

from .. import net_guard
from ._tools import load_tool_module

USER_AGENTS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64; rv:129.0) Gecko/20100101 Firefox/129.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0",
)

MIN_POLITE_DELAY_SECONDS = 2.0
MAX_POLITE_DELAY_SECONDS = 5.0
MAX_RETRY_AFTER_SECONDS = 300.0

_MANUAL_URL_MARKERS = (
    "/authwall",
    "/uas/login",
    "/checkpoint/challenge",
    "/challenge/",
    "linkedin.com/login",
)

_MANUAL_BODY_PATTERNS = (
    (re.compile(r"g-recaptcha|h-captcha|cf-turnstile|altcha|verify you are human", re.I), "Tantangan CAPTCHA/verifikasi terdeteksi — butuh cek manual."),
    (re.compile(r"security verification|complete a quick security check|unusual traffic", re.I), "Tantangan anti-bot terdeteksi — butuh cek manual."),
    (re.compile(r"sign in to linkedIn|join linkedin to view|authwall-join-form|sign in to view more", re.I), "Login/authwall LinkedIn terdeteksi — butuh cek manual."),
    (re.compile(r"sign in to continue|log in to view|please log in to apply", re.I), "Halaman meminta login — tandai butuh_manual."),
)


@dataclass
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes | str
    final_url: str = ""

    def normalized_headers(self) -> dict[str, str]:
        return {str(k).lower(): str(v) for k, v in (self.headers or {}).items()}

    def body_bytes(self) -> bytes:
        if isinstance(self.body, bytes):
            return self.body
        return str(self.body or "").encode("utf-8", "replace")


@dataclass
class RobotsCheckResult:
    allowed: bool
    reason: str
    status: int | None = None


@dataclass
class FetchOutcome:
    ok: bool
    status: int
    final_url: str
    headers: dict[str, str]
    html: str
    text: str
    robots_allowed: bool
    robots_reason: str
    manual_required: bool = False
    manual_reason: str | None = None
    error: str | None = None
    attempts: int = 0
    retry_delays: list[float] = field(default_factory=list)
    user_agents_used: list[str] = field(default_factory=list)


def parse_retry_after(
    value: str | None,
    *,
    now_wall: float | None = None,
    cap_seconds: float = MAX_RETRY_AFTER_SECONDS,
) -> float | None:
    """Parse HTTP Retry-After header (numeric seconds or RFC 7231 HTTP-date)."""
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
        return min(max(0.0, seconds), float(cap_seconds))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if dt is None:
        return None
    ref = now_wall if now_wall is not None else time.time()
    delta = dt.timestamp() - ref
    return min(max(0.0, delta), float(cap_seconds))


def detect_manual_gate(status: int, html_or_text: str, url: str = "") -> tuple[bool, str | None]:
    """Detect login walls, CAPTCHAs, or LinkedIn HTTP 999 blocks. Never bypasses."""
    low_url = str(url or "").lower()
    if status == 999:
        return True, "Portal mengembalikan HTTP 999 (akses otomatis dibatasi) — butuh cek manual."
    for marker in _MANUAL_URL_MARKERS:
        if marker in low_url:
            return True, f"Dialihkan ke halaman login/challenge ({marker}) — butuh cek manual."
    sample = str(html_or_text or "")[:30_000]
    for pattern, reason in _MANUAL_BODY_PATTERNS:
        if pattern.search(sample):
            return True, reason
    return False, None


class PerAdapterRateLimiter:
    """Per-adapter polite pacing (2-5s inter-query delay + Retry-After cooldowns)."""

    def __init__(
        self,
        *,
        min_delay_seconds: float = MIN_POLITE_DELAY_SECONDS,
        max_delay_seconds: float = MAX_POLITE_DELAY_SECONDS,
        clock_fn: Callable[[], float] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        rng_fn: Callable[[float, float], float] | None = None,
    ) -> None:
        if min_delay_seconds < 0 or max_delay_seconds < min_delay_seconds:
            raise ValueError("Rentang jeda polite delay tidak valid.")
        self.min_delay_seconds = float(min_delay_seconds)
        self.max_delay_seconds = float(max_delay_seconds)
        self._clock = clock_fn or time.monotonic
        self._sleep = sleep_fn or time.sleep
        self._rng = rng_fn or random.uniform
        self._last_request_at: dict[str, float] = {}
        self._cooldown_until: dict[str, float] = {}
        self.sleep_history: dict[str, list[float]] = {}

    def wait_turn(self, adapter_name: str, *, enforce_inter_query: bool = True) -> float:
        now = self._clock()
        waited = 0.0
        cooldown = self._cooldown_until.get(adapter_name, 0.0)
        target_at = now
        if cooldown > now:
            target_at = max(target_at, cooldown)
        last_at = self._last_request_at.get(adapter_name)
        if enforce_inter_query and last_at is not None and self.max_delay_seconds > 0:
            gap = self._rng(self.min_delay_seconds, self.max_delay_seconds)
            target_at = max(target_at, last_at + gap)
        delta = max(0.0, target_at - now)
        if delta > 0:
            self._sleep(delta)
            waited = delta
            self.sleep_history.setdefault(adapter_name, []).append(delta)
        self._last_request_at[adapter_name] = self._clock()
        return waited

    def schedule_cooldown(self, adapter_name: str, seconds: float) -> None:
        if seconds <= 0:
            return
        until = self._clock() + float(seconds)
        prev = self._cooldown_until.get(adapter_name, 0.0)
        if until > prev:
            self._cooldown_until[adapter_name] = until

    def record_request(self, adapter_name: str) -> None:
        self._last_request_at[adapter_name] = self._clock()


TransportFn = Callable[[str, dict[str, str], float], HttpResponse]


def default_urllib_transport(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
    """Default GET transport backed by the central SSRF-safe fetch transport."""
    response = net_guard.safe_fetch(url, headers, timeout=timeout)
    return HttpResponse(
        status=response.status,
        headers=dict(response.headers),
        body=response.body,
        final_url=response.final_url,
    )


def _decode_response_bytes(raw: bytes, headers: dict[str, str]) -> str:
    page_decode = load_tool_module("page_decode")
    try:
        return page_decode.decode_page(raw, headers.get("content-type", ""))
    except Exception:  # noqa: BLE001
        return raw.decode("utf-8", errors="replace")


def _strip_html(markup: str, *, limit: int = 20_000) -> str:
    fetch_page = load_tool_module("fetch_page")
    return fetch_page.strip_tags(markup, limit)


class PoliteHttpClient:
    """HTTP GET client honoring robots.txt, browser UA rotation, Retry-After, and 403/429 backoff."""

    def __init__(
        self,
        *,
        adapter_name: str,
        transport: TransportFn | None = None,
        rate_limiter: PerAdapterRateLimiter | None = None,
        enforce_robots: bool = True,
        max_retries: int = 3,
        base_backoff_seconds: float = 2.0,
        max_backoff_seconds: float = 60.0,
        timeout_seconds: float = 30.0,
        sleep_fn: Callable[[float], None] | None = None,
        clock_fn: Callable[[], float] | None = None,
        wall_clock_fn: Callable[[], float] | None = None,
        rng_fn: Callable[[float, float], float] | None = None,
        user_agents: tuple[str, ...] = USER_AGENTS,
    ) -> None:
        self.adapter_name = str(adapter_name or "default")
        self._has_custom_transport = transport is not None
        self._transport = transport or default_urllib_transport
        self._sleep = sleep_fn or time.sleep
        self._clock = clock_fn or time.monotonic
        self._wall_clock = wall_clock_fn or time.time
        self._rng = rng_fn or random.uniform
        self.rate_limiter = rate_limiter or PerAdapterRateLimiter(
            clock_fn=self._clock,
            sleep_fn=self._sleep,
            rng_fn=self._rng,
        )
        self.enforce_robots = bool(enforce_robots)
        self.max_retries = max(0, int(max_retries))
        self.base_backoff_seconds = float(base_backoff_seconds)
        self.max_backoff_seconds = float(max_backoff_seconds)
        self.timeout_seconds = float(timeout_seconds)
        self.user_agents = tuple(user_agents) or USER_AGENTS
        self._ua_index = 0
        self._robots_cache: dict[str, tuple[int | None, str, dict[str, Any] | None]] = {}

    def next_user_agent(self) -> str:
        ua = self.user_agents[self._ua_index % len(self.user_agents)]
        self._ua_index += 1
        return ua

    def _browser_headers(self, ua: str, extra: dict[str, str] | None = None) -> dict[str, str]:
        fetch_page = load_tool_module("fetch_page")
        headers = {
            "User-Agent": ua,
            "Accept": getattr(
                fetch_page,
                "ACCEPT",
                "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            ),
            "Accept-Language": getattr(fetch_page, "ACCEPT_LANGUAGE", "en-GB,en;q=0.9"),
        }
        if extra:
            headers.update(extra)
        return headers

    def check_robots(self, url: str) -> RobotsCheckResult:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return RobotsCheckResult(False, f"Skema atau host URL tidak valid: {url}")
        blocked_reason = self._validate_url(url)
        if blocked_reason:
            return RobotsCheckResult(False, blocked_reason)
        robots_mod = load_tool_module("robots_check")
        path = unquote(parts.path) or "/"
        if parts.query:
            path += "?" + unquote(parts.query)
        max_path = getattr(robots_mod, "MAX_PATH", 2048)
        if len(path) > max_path:
            return RobotsCheckResult(False, f"Path URL melebihi {max_path} karakter")

        host_key = f"{parts.scheme}://{parts.netloc}"
        cached = self._robots_cache.get(host_key)
        if cached is None:
            robots_url = f"{host_key}/robots.txt"
            ua = self.next_user_agent()
            try:
                resp = self._transport(
                    robots_url,
                    {"User-Agent": ua, "Accept": "text/plain,*/*"},
                    min(12.0, self.timeout_seconds),
                )
            except Exception as exc:  # noqa: BLE001
                return RobotsCheckResult(False, f"Failed to read robots.txt ({type(exc).__name__}: {exc})")

            if resp.status == 404:
                self._robots_cache[host_key] = (404, "ALLOWED - no robots.txt published", None)
            elif resp.status == 200:
                body_text = _decode_response_bytes(resp.body_bytes(), resp.normalized_headers())
                if not robots_mod.is_robots_body(body_text):
                    self._robots_cache[host_key] = (
                        200,
                        "UNCONFIRMED - robots.txt returned non-robots body",
                        {},
                    )
                elif robots_mod.has_undecodable_rule(body_text):
                    self._robots_cache[host_key] = (
                        200,
                        "UNCONFIRMED - robots.txt contains undecodable rules",
                        {},
                    )
                else:
                    self._robots_cache[host_key] = (
                        200,
                        "ALLOWED - robots.txt parsed",
                        robots_mod._groups(body_text),
                    )
            else:
                self._robots_cache[host_key] = (
                    resp.status,
                    f"UNCONFIRMED - robots.txt returned HTTP {resp.status}",
                    {},
                )
            cached = self._robots_cache[host_key]

        status_code, note, groups = cached
        if status_code == 404:
            return RobotsCheckResult(True, note, 404)
        if groups is None or (status_code == 200 and note.startswith("UNCONFIRMED")) or status_code != 200:
            return RobotsCheckResult(False, note, status_code)

        seen_rules: dict[int, tuple[bool, int]] = {}
        agents = ("Claude-User", "*") if "claude-user" in groups else ("Claude-User",)
        for agent in agents:
            if not robots_mod._allowed(groups, agent, path, seen_rules):
                return RobotsCheckResult(
                    False,
                    f"Dilarang oleh robots.txt untuk user-agent {agent} pada path {path}",
                    200,
                )
        return RobotsCheckResult(True, "ALLOWED - robots.txt permits this path", 200)

    def _validate_url(self, url: str) -> str | None:
        try:
            net_guard.validate_public_url(
                url,
                resolve=True,
                allow_unresolved=self._has_custom_transport,
            )
        except net_guard.UnsafeURLError as exc:
            return str(exc)
        return None

    def get(
        self,
        url: str,
        *,
        extra_headers: dict[str, str] | None = None,
        check_robots: bool | None = None,
        polite_wait: bool = True,
        strip_html: bool = True,
    ) -> FetchOutcome:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            return FetchOutcome(
                ok=False,
                status=0,
                final_url=str(url),
                headers={},
                html="",
                text="",
                robots_allowed=False,
                robots_reason="Skema URL harus http(s)",
                error="URL harus http(s)",
            )
        blocked_reason = self._validate_url(url)
        if blocked_reason:
            return FetchOutcome(
                ok=False,
                status=0,
                final_url=str(url),
                headers={},
                html="",
                text="",
                robots_allowed=False,
                robots_reason=blocked_reason,
                error=blocked_reason,
            )

        robots_required = self.enforce_robots if check_robots is None else bool(check_robots)
        robots_reason = "ALLOWED - robots check skipped"
        if robots_required:
            robots_res = self.check_robots(url)
            robots_reason = robots_res.reason
            if not robots_res.allowed:
                return FetchOutcome(
                    ok=False,
                    status=robots_res.status or 403,
                    final_url=url,
                    headers={},
                    html="",
                    text="",
                    robots_allowed=False,
                    robots_reason=robots_reason,
                    error=robots_reason,
                )

        retry_delays: list[float] = []
        user_agents_used: list[str] = []
        last_outcome: FetchOutcome | None = None

        for attempt in range(self.max_retries + 1):
            if attempt == 0 and polite_wait:
                self.rate_limiter.wait_turn(self.adapter_name, enforce_inter_query=True)

            ua = self.next_user_agent()
            user_agents_used.append(ua)
            req_headers = self._browser_headers(ua, extra_headers)
            self.rate_limiter.record_request(self.adapter_name)
            try:
                resp = self._transport(url, req_headers, self.timeout_seconds)
            except Exception as exc:  # noqa: BLE001
                err_msg = f"{type(exc).__name__}: {exc}"
                if isinstance(exc, net_guard.UnsafeURLError):
                    return FetchOutcome(
                        ok=False,
                        status=0,
                        final_url=url,
                        headers={},
                        html="",
                        text="",
                        robots_allowed=True,
                        robots_reason=robots_reason,
                        error=err_msg,
                        attempts=attempt + 1,
                        retry_delays=retry_delays,
                        user_agents_used=list(user_agents_used),
                    )
                if attempt < self.max_retries:
                    delay = min(
                        self.max_backoff_seconds,
                        self.base_backoff_seconds * (2**attempt) + self._rng(0.1, 0.5),
                    )
                    retry_delays.append(delay)
                    self.rate_limiter.schedule_cooldown(self.adapter_name, delay)
                    self._sleep(delay)
                    last_outcome = FetchOutcome(
                        ok=False,
                        status=0,
                        final_url=url,
                        headers={},
                        html="",
                        text="",
                        robots_allowed=True,
                        robots_reason=robots_reason,
                        error=err_msg,
                        attempts=attempt + 1,
                        retry_delays=list(retry_delays),
                        user_agents_used=list(user_agents_used),
                    )
                    continue
                return FetchOutcome(
                    ok=False,
                    status=0,
                    final_url=url,
                    headers={},
                    html="",
                    text="",
                    robots_allowed=True,
                    robots_reason=robots_reason,
                    error=err_msg,
                    attempts=attempt + 1,
                    retry_delays=retry_delays,
                    user_agents_used=user_agents_used,
                )

            norm_headers = resp.normalized_headers()
            final_url = resp.final_url or url
            raw_html = _decode_response_bytes(resp.body_bytes(), norm_headers)
            plain_text = _strip_html(raw_html) if strip_html else raw_html

            is_manual, manual_reason = detect_manual_gate(resp.status, raw_html, final_url)
            if is_manual:
                return FetchOutcome(
                    ok=False,
                    status=resp.status,
                    final_url=final_url,
                    headers=norm_headers,
                    html=raw_html,
                    text=plain_text,
                    robots_allowed=True,
                    robots_reason=robots_reason,
                    manual_required=True,
                    manual_reason=manual_reason,
                    error=manual_reason,
                    attempts=attempt + 1,
                    retry_delays=retry_delays,
                    user_agents_used=user_agents_used,
                )

            if resp.status in (403, 429, 503) and attempt < self.max_retries:
                retry_after = parse_retry_after(
                    norm_headers.get("retry-after"),
                    now_wall=self._wall_clock(),
                )
                exp_delay = min(
                    self.max_backoff_seconds,
                    self.base_backoff_seconds * (2**attempt) + self._rng(0.1, 0.5),
                )
                delay = max(exp_delay, retry_after or 0.0)
                retry_delays.append(delay)
                self.rate_limiter.schedule_cooldown(self.adapter_name, delay)
                self._sleep(delay)
                last_outcome = FetchOutcome(
                    ok=False,
                    status=resp.status,
                    final_url=final_url,
                    headers=norm_headers,
                    html=raw_html,
                    text=plain_text,
                    robots_allowed=True,
                    robots_reason=robots_reason,
                    error=f"HTTP {resp.status}",
                    attempts=attempt + 1,
                    retry_delays=list(retry_delays),
                    user_agents_used=list(user_agents_used),
                )
                continue

            ok = 200 <= resp.status < 300
            return FetchOutcome(
                ok=ok,
                status=resp.status,
                final_url=final_url,
                headers=norm_headers,
                html=raw_html,
                text=plain_text,
                robots_allowed=True,
                robots_reason=robots_reason,
                manual_required=False,
                manual_reason=None,
                error=None if ok else f"HTTP {resp.status}",
                attempts=attempt + 1,
                retry_delays=retry_delays,
                user_agents_used=user_agents_used,
            )

        return last_outcome or FetchOutcome(
            ok=False,
            status=0,
            final_url=url,
            headers={},
            html="",
            text="",
            robots_allowed=True,
            robots_reason=robots_reason,
            error="Fetch failed after retries",
            attempts=self.max_retries + 1,
            retry_delays=retry_delays,
            user_agents_used=user_agents_used,
        )
