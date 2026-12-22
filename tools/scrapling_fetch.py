#!/usr/bin/env python3
"""Optional Scrapling fetch layer for JS-rendered job posting pages.

Escalation rules enforced here (matching 09-web-research.md):
  * http(s) URLs only.
  * robots.txt is enforced via robots_check.gate() before any Scrapling tier
    runs. A disallow or unconfirmed policy stops immediately; no flag skips it.
  * No challenge bypass, no CAPTCHA solving, no rotating proxies. If a
    challenge page is detected at any tier, escalation stops immediately and
    returns ok=False so the caller marks the entry unreachable and directs the
    user to manual HTML ingest.
  * Tiered fetching: starts with Scrapling's lightweight HTTP `Fetcher`, and
    escalates to headless browser `DynamicFetcher` only when the page is still
    empty, title-only, or a JS shell (never for already-readable static pages).
  * Graceful degradation: if Scrapling or its browser binaries are not
    installed, returns ok=False with a clear hint and never crashes callers or
    portal startup.
  * Per-page bounded timeout so one hung page cannot stall a scrape batch.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import html as html_lib
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import posting_guard  # noqa: E402
from robots_check import gate  # noqa: E402

DEFAULT_TIMEOUT_SECONDS = 30.0
MIN_TIMEOUT_SECONDS = 1.0
MAX_TIMEOUT_SECONDS = 120.0
MAX_BYTES = 10 * 1024 * 1024
MIN_RENDERED_CHARS = 180
MIN_RENDERED_WORDS = 20

_INSTALL_HINT = (
    "scrapling not installed; install optional extra with "
    "`pip install -e '.[scrapling]' && scrapling install`"
)

_SCRIPT_STYLE_RE = re.compile(
    r"<(?:script|style|noscript|svg|template)\b[^>]*>.*?</(?:script|style|noscript|svg|template)\s*>",
    re.I | re.S,
)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
_JS_SHELL_RE = re.compile(
    r'(?:id=["\'](?:__next|root|app|__nuxt|gatsby-focus-wrapper)["\'][^>]*>\s*</'
    r'|enable javascript to run this app'
    r'|you need to enable javascript'
    r'|please enable javascript'
    r'|javascript is required)',
    re.I,
)
_BROWSER_MISSING_RE = re.compile(
    r"(?:executable doesn't exist|playwright install|browser.*not found|"
    r"chromium.*not found|patchright|scrapling install)",
    re.I,
)


@dataclass
class ScraplingResult:
    ok: bool
    url: str
    source: str = "scrapling"
    tier: str = ""
    status: int | None = None
    html: str = ""
    fallback_reason: str = ""
    attempts: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "url": self.url,
            "source": self.source,
            "tier": self.tier,
            "status": self.status,
            "html_bytes": len(self.html.encode("utf-8", errors="replace")) if self.html else 0,
            "fallback_reason": self.fallback_reason,
            "attempts": self.attempts,
        }


def resolve_timeout(timeout: float | None = None) -> float:
    """Resolve and clamp the per-page Scrapling timeout in seconds."""
    raw = timeout
    if raw is None:
        env_val = os.environ.get("JOBSEARCH_SCRAPLING_TIMEOUT", "").strip()
        if env_val:
            try:
                raw = float(env_val)
            except ValueError:
                raw = DEFAULT_TIMEOUT_SECONDS
        else:
            raw = DEFAULT_TIMEOUT_SECONDS
    return max(MIN_TIMEOUT_SECONDS, min(float(raw), MAX_TIMEOUT_SECONDS))


def _visible_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    text = _COMMENT_RE.sub(" ", raw_html)
    text = _SCRIPT_STYLE_RE.sub(" ", text)
    text = _TAG_RE.sub(" ", text)
    text = html_lib.unescape(text)
    return _SPACE_RE.sub(" ", text).strip()


def is_js_shell_or_empty(raw_html: str) -> bool:
    """Return True when HTML looks empty, title-only, or like a JS app shell."""
    if not raw_html or not raw_html.strip():
        return True
    if posting_guard.is_title_only_html(raw_html):
        return True
    visible = _visible_text(raw_html)
    words = len(visible.split())
    if len(visible) < MIN_RENDERED_CHARS or words < MIN_RENDERED_WORDS:
        return True
    # Even with short footer/nav chrome, an empty mount node with very little prose
    # typically signals a client-rendered posting body still missing.
    if len(visible) < 350 and _JS_SHELL_RE.search(raw_html):
        return True
    return False


def _import_scrapling_fetchers() -> tuple[Any | None, Any | None, str]:
    """Import optional Scrapling fetcher classes without failing if absent."""
    try:
        from scrapling import fetchers  # type: ignore[import-not-found]
    except ImportError:
        return None, None, _INSTALL_HINT
    except Exception as exc:  # noqa: BLE001 - optional dependency safety
        return None, None, f"scrapling import failed: {exc}"

    http_cls = getattr(fetchers, "Fetcher", None)
    dynamic_cls = getattr(fetchers, "DynamicFetcher", None)
    if http_cls is None and dynamic_cls is None:
        return None, None, f"scrapling.fetchers exposes no supported fetcher classes; {_INSTALL_HINT}"
    return http_cls, dynamic_cls, ""


def _extract_response_html_and_status(response: Any) -> tuple[str, int | None]:
    """Normalize Scrapling response objects (or test doubles) to (html, status)."""
    if response is None:
        return "", None
    status = getattr(response, "status", None)
    if status is None:
        status = getattr(response, "status_code", None)
    if status is not None:
        try:
            status = int(status)
        except (TypeError, ValueError):
            status = None

    raw_html = ""
    for attr in ("html_content", "text", "body"):
        val = getattr(response, attr, None)
        if isinstance(val, bytes) and val:
            raw_html = val.decode("utf-8", errors="replace")
            break
        if isinstance(val, str) and val.strip():
            raw_html = val
            break
    if raw_html and len(raw_html.encode("utf-8", errors="replace")) > MAX_BYTES:
        raw_html = raw_html[:MAX_BYTES]
    return raw_html, status


def _run_with_timeout(fn: Callable[[], Any], timeout_s: float) -> Any:
    """Execute a fetcher call with a hard wall-clock bound without blocking shutdown."""
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = executor.submit(fn)
    try:
        return future.result(timeout=timeout_s)
    except concurrent.futures.TimeoutError as exc:
        future.cancel()
        raise TimeoutError(f"timed out after {timeout_s:.1f}s") from exc
    finally:
        # Never block waiting for a hung browser thread during timeout/abort.
        executor.shutdown(wait=False, cancel_futures=True)


def _call_light_fetcher(fetcher_cls: Any, url: str, timeout_s: float) -> Any:
    return fetcher_cls.get(url, timeout=timeout_s)


def _call_dynamic_fetcher(dynamic_cls: Any, url: str, timeout_s: float) -> Any:
    timeout_ms = int(round(timeout_s * 1000))
    return dynamic_cls.fetch(
        url,
        timeout=timeout_ms,
        headless=True,
        disable_resources=True,
    )


def fetch_with_scrapling(
    url: str,
    *,
    timeout: float | None = None,
    robots_gate: Callable[[str], tuple[int, str]] | None = None,
    allow_light: bool = True,
    allow_dynamic: bool = True,
    fetchers_loader: Callable[[], tuple[Any | None, Any | None, str]] | None = None,
) -> ScraplingResult:
    """Fetch a URL using Scrapling's tiered fetchers while honoring robots.txt.

    Stops immediately on:
      - non-http(s) URL
      - robots.txt refusal or unconfirmed policy
      - missing Scrapling package (graceful fallback)
      - challenge / anti-bot interstitial page (never escalated or bypassed)
    """
    attempts: list[dict[str, Any]] = []
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return ScraplingResult(
            ok=False,
            url=str(url or ""),
            fallback_reason="unsupported URL scheme (http/https only)",
            attempts=[{"tier": "validate", "ok": False, "reason": "unsupported scheme", "duration_ms": 0}],
        )

    gate_fn = robots_gate if robots_gate is not None else gate
    t0 = time.monotonic()
    try:
        gate_code, gate_msg = gate_fn(url)
    except Exception as exc:  # noqa: BLE001 - fail closed on robots gate error
        gate_code, gate_msg = 1, str(exc)
    gate_ms = int((time.monotonic() - t0) * 1000)
    if gate_code != 0:
        reason = f"robots.txt disallowed or unconfirmed: {gate_msg}".strip()
        attempts.append({"tier": "robots", "ok": False, "status": None, "reason": reason, "duration_ms": gate_ms})
        return ScraplingResult(
            ok=False,
            url=url,
            fallback_reason=reason,
            attempts=attempts,
        )
    attempts.append({"tier": "robots", "ok": True, "status": None, "reason": "allowed", "duration_ms": gate_ms})

    loader = fetchers_loader if fetchers_loader is not None else _import_scrapling_fetchers
    http_cls, dynamic_cls, import_err = loader()
    if http_cls is None and dynamic_cls is None:
        attempts.append(
            {"tier": "scrapling", "ok": False, "status": None, "reason": import_err, "duration_ms": 0}
        )
        return ScraplingResult(
            ok=False,
            url=url,
            fallback_reason=import_err,
            attempts=attempts,
        )

    timeout_s = resolve_timeout(timeout)
    tiers: list[tuple[str, Any, Callable[[Any, str, float], Any]]] = []
    if allow_light and http_cls is not None:
        tiers.append(("fetcher", http_cls, _call_light_fetcher))
    if allow_dynamic and dynamic_cls is not None:
        tiers.append(("dynamic", dynamic_cls, _call_dynamic_fetcher))

    if not tiers:
        reason = "no scrapling fetch tier enabled"
        attempts.append({"tier": "scrapling", "ok": False, "status": None, "reason": reason, "duration_ms": 0})
        return ScraplingResult(ok=False, url=url, fallback_reason=reason, attempts=attempts)

    last_reason = "no usable content returned"
    for tier_name, cls, caller in tiers:
        tier_start = time.monotonic()
        try:
            response = _run_with_timeout(lambda c=caller, k=cls: c(k, url, timeout_s), timeout_s)
        except TimeoutError as exc:
            dur_ms = int((time.monotonic() - tier_start) * 1000)
            last_reason = f"scrapling:{tier_name} {exc}"
            attempts.append(
                {"tier": f"scrapling:{tier_name}", "ok": False, "status": None, "reason": last_reason, "duration_ms": dur_ms}
            )
            continue
        except Exception as exc:  # noqa: BLE001 - graceful per-tier fallback
            dur_ms = int((time.monotonic() - tier_start) * 1000)
            msg = str(exc)
            if _BROWSER_MISSING_RE.search(msg):
                last_reason = (
                    f"scrapling:{tier_name} browser unavailable ({msg[:180]}); "
                    "run `scrapling install`"
                )
            else:
                last_reason = f"scrapling:{tier_name} error: {msg[:200]}"
            attempts.append(
                {"tier": f"scrapling:{tier_name}", "ok": False, "status": None, "reason": last_reason, "duration_ms": dur_ms}
            )
            continue

        dur_ms = int((time.monotonic() - tier_start) * 1000)
        raw_html, status = _extract_response_html_and_status(response)

        # Active challenge pages are NEVER escalated to a browser or bypassed.
        challenge = posting_guard.detect_challenge(raw_html, raw_html[:1500]) if raw_html else None
        if challenge:
            reason = f"challenge page detected ({challenge})"
            attempts.append(
                {"tier": f"scrapling:{tier_name}", "ok": False, "status": status, "reason": reason, "duration_ms": dur_ms}
            )
            return ScraplingResult(
                ok=False,
                url=url,
                tier=tier_name,
                status=status,
                html="",
                fallback_reason=reason,
                attempts=attempts,
            )

        if status is not None and status >= 400:
            last_reason = f"scrapling:{tier_name} HTTP {status}"
            attempts.append(
                {"tier": f"scrapling:{tier_name}", "ok": False, "status": status, "reason": last_reason, "duration_ms": dur_ms}
            )
            continue

        if is_js_shell_or_empty(raw_html):
            last_reason = f"scrapling:{tier_name} returned empty or JS-shell content"
            attempts.append(
                {"tier": f"scrapling:{tier_name}", "ok": False, "status": status, "reason": last_reason, "duration_ms": dur_ms}
            )
            continue

        attempts.append(
            {"tier": f"scrapling:{tier_name}", "ok": True, "status": status, "reason": "ok", "duration_ms": dur_ms}
        )
        return ScraplingResult(
            ok=True,
            url=url,
            source="scrapling",
            tier=tier_name,
            status=status,
            html=raw_html,
            fallback_reason="",
            attempts=attempts,
        )

    return ScraplingResult(
        ok=False,
        url=url,
        fallback_reason=last_reason,
        attempts=attempts,
    )


def format_attempts(attempts: list[dict[str, Any]]) -> str:
    """Format fetch-layer attempts into a compact single-line activity string."""
    parts: list[str] = []
    for item in attempts:
        tier = str(item.get("tier") or "unknown")
        ok = "ok" if item.get("ok") else "fail"
        reason = str(item.get("reason") or "").strip()
        if item.get("ok") or not reason:
            parts.append(f"{tier}={ok}")
        else:
            short = reason[:80]
            parts.append(f"{tier}={ok}({short})")
    return "; ".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch a JS-rendered job page via optional Scrapling layer.")
    parser.add_argument("url", help="Target http(s) posting URL")
    parser.add_argument("--timeout", type=float, default=None, help="Per-page timeout in seconds")
    parser.add_argument("--no-dynamic", action="store_true", help="Skip headless browser tier")
    args = parser.parse_args(argv)
    res = fetch_with_scrapling(
        args.url,
        timeout=args.timeout,
        allow_dynamic=not args.no_dynamic,
    )
    print(json.dumps(res.to_dict(), ensure_ascii=False))
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
