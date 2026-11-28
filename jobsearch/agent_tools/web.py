"""WebFetch and WebSearch tool handlers."""

from __future__ import annotations

import html
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.request import Request, urlopen

from .. import guard
from ..errors import CriticalToolError

if TYPE_CHECKING:
    from ..agent import Agent

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
MAX_FETCH_CHARS = 12_000
RETRIES = 1
RETRY_STATUS = {429, 503}
RETRY_DELAY_SECONDS = 1.0
SEARCH_PROVIDERS = ("duckduckgo", "brave", "tavily")


class SearchProviderError(Exception):
    def __init__(self, provider: str, message: str) -> None:
        super().__init__(message)
        self.provider = provider
        self.message = message


class SearchFormatError(SearchProviderError):
    pass


def _strip_tags(value: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", value)).strip()


def _ddg_url(href: str) -> str:
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        target = urllib.parse.parse_qs(parsed.query).get("uddg")
        if target:
            return urllib.parse.unquote(target[0])
    return href


def _open_url(request: Request, provider: str):
    for attempt in range(RETRIES + 1):
        try:
            return urlopen(request, timeout=25)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:  # noqa: BLE001 - error body is best effort
                detail = ""
            if exc.code in RETRY_STATUS and attempt < RETRIES:
                time.sleep(RETRY_DELAY_SECONDS)
                continue
            raise SearchProviderError(
                provider,
                f"HTTP {exc.code}: {detail or exc.reason}",
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise SearchProviderError(provider, f"koneksi gagal: {reason}") from exc
    raise SearchProviderError(provider, "gagal setelah retry")


def _duckduckgo(query: str, count: int) -> list[dict[str, str]]:
    data = urllib.parse.urlencode({"q": query, "kl": "wt-wt"})
    request = Request(
        f"https://html.duckduckgo.com/html/?{data}",
        headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
    )
    with _open_url(request, "duckduckgo") as response:
        page = response.read().decode("utf-8", "replace")

    titles = re.findall(
        r'<a[^>]+class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        page,
        re.DOTALL,
    )
    snippets = re.findall(
        r'<(?:a|div)[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div)>',
        page,
        re.DOTALL,
    )
    if not titles:
        raise SearchFormatError(
            "duckduckgo",
            "format hasil DuckDuckGo berubah: markup result__a tidak ditemukan",
        )
    results = []
    for index, (href, title) in enumerate(titles[:count]):
        snippet = _strip_tags(snippets[index]) if index < len(snippets) else ""
        results.append(
            {
                "title": _strip_tags(title) or "(tanpa judul)",
                "url": _ddg_url(href),
                "snippet": snippet,
            }
        )
    return results


def _brave(query: str, count: int, key: str) -> list[dict[str, str]]:
    params = urllib.parse.urlencode({"q": query, "count": count})
    request = Request(
        f"https://api.search.brave.com/res/v1/web/search?{params}",
        headers={
            "Accept": "application/json",
            "X-Subscription-Token": key,
            "User-Agent": USER_AGENT,
        },
    )
    with _open_url(request, "brave") as response:
        raw = response.read().decode("utf-8", "replace")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SearchProviderError("brave", f"respons bukan JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SearchProviderError("brave", "respons bukan objek JSON")
    web = data.get("web")
    if web is not None and not isinstance(web, dict):
        raise SearchProviderError("brave", "shape respons 'web' tidak valid")
    items = (web or {}).get("results", [])
    if not isinstance(items, list):
        raise SearchProviderError("brave", "shape 'web.results' tidak valid")
    results = []
    for item in items[:count]:
        results.append(
            {
                "title": item.get("title") or "(tanpa judul)",
                "url": item.get("url") or "",
                "snippet": item.get("description") or "",
            }
        )
    return results


def _tavily(query: str, count: int, key: str) -> list[dict[str, str]]:
    payload = json.dumps(
        {"api_key": key, "query": query, "max_results": count, "search_depth": "basic"}
    ).encode("utf-8")
    request = Request(
        "https://api.tavily.com/search",
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with _open_url(request, "tavily") as response:
        raw = response.read().decode("utf-8", "replace")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SearchProviderError("tavily", f"respons bukan JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SearchProviderError("tavily", "respons bukan objek JSON")
    items = data.get("results")
    if not isinstance(items, list):
        raise SearchProviderError("tavily", "shape 'results' tidak valid")
    results = []
    for item in items[:count]:
        results.append(
            {
                "title": item.get("title") or "(tanpa judul)",
                "url": item.get("url") or "",
                "snippet": item.get("content") or "",
            }
        )
    return results


SEARCHERS = {
    "duckduckgo": _duckduckgo,
    "brave": _brave,
    "tavily": _tavily,
}


def _candidate_chain(config) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    primary = (config.search.provider or "duckduckgo").strip().lower()
    names = [primary, *config.search.fallback_providers]
    attempts: list[tuple[str, str]] = []
    skipped: list[tuple[str, str]] = []
    seen: set[str] = set()
    for name in names:
        name = (name or "").strip().lower()
        if not name or name in seen:
            continue
        seen.add(name)
        if name not in SEARCHERS:
            skipped.append((name, "provider tidak didukung"))
            continue
        if name == "duckduckgo":
            attempts.append((name, ""))
            continue
        key = config.search_api_key(name)
        if not key:
            env = (
                config.search.brave_api_key_env
                if name == "brave"
                else config.search.tavily_api_key_env
            )
            skipped.append((name, f"API key tidak diset ({env})"))
            continue
        attempts.append((name, key))
    return attempts, skipped


def _run_provider(name: str, query: str, count: int, key: str) -> list[dict[str, str]]:
    try:
        return SEARCHERS[name](query, count, key) if name != "duckduckgo" else SEARCHERS[name](query, count)
    except SearchProviderError:
        raise
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise SearchProviderError(name, str(exc)) from exc


def _search_error(
    query: str,
    failures: list[tuple[str, str]],
    skipped: list[tuple[str, str]],
) -> str:
    details = "; ".join(
        [f"{name}: {message}" for name, message in failures]
        + [f"{name}: {message}" for name, message in skipped]
    )
    return (
        f"ERROR: web search gagal untuk {query!r}. {details or 'tidak ada provider yang siap'}. "
        "Saran: set BRAVE_API_KEY atau TAVILY_API_KEY dan jadikan Brave/Tavily primary; "
        "DuckDuckGo scraping hanya fallback gratis dan markup-nya bisa berubah."
    )


def search(agent: "Agent", args: dict[str, Any]) -> str:
    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query wajib diisi")
    count = max(1, min(int(args.get("count", 8) or 8), 20))
    attempts, skipped = _candidate_chain(agent.config)
    failures: list[tuple[str, str]] = []

    for index, (name, key) in enumerate(attempts):
        try:
            results = _run_provider(name, query, count, key)
        except SearchProviderError as exc:
            failures.append((name, exc.message))
            continue
        if not results:
            return f"Tidak ada hasil untuk {query!r} ({name})."
        suffix = " (fallback)" if index else ""
        lines = [f"Search results ({name}{suffix}) for {query!r}:"]
        for number, item in enumerate(results, start=1):
            lines.append(
                f"{number}. {item['title']}\n   {item['url']}\n   {item['snippet']}"
            )
        if failures:
            lines.append(
                "Fallback: "
                + "; ".join(f"{provider}: {message}" for provider, message in failures)
            )
        return "\n".join(lines)

    return _search_error(query, failures, skipped)


def _fetch_to_file(agent: "Agent", url: str, out_path: Path) -> tuple[int, str]:
    script = agent.root / "tools" / "fetch_page.py"
    if not script.exists():
        raise CriticalToolError(
            f"tools/fetch_page.py tidak ditemukan di {agent.root}; posting tidak boleh diproses."
        )
    try:
        result = subprocess.run(
            [sys.executable, str(script), url, "--out", str(out_path)],
            cwd=str(agent.root),
            capture_output=True,
            text=True,
            timeout=90,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CriticalToolError(f"fetch_page.py gagal dijalankan: {exc}") from exc
    detail = (result.stderr or result.stdout or "").strip()
    return result.returncode, detail


def fetch(agent: "Agent", args: dict[str, Any]) -> str:
    url = args.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return "ERROR: WebFetch hanya menerima URL http(s)."
    max_chars = int(args.get("max_chars", MAX_FETCH_CHARS) or MAX_FETCH_CHARS)
    out_path = agent.scratchpad / f"fetch-{uuid.uuid4().hex}.page"
    try:
        code, detail = _fetch_to_file(agent, url, out_path)
        if code != 0 or not out_path.exists():
            return f"ERROR: fetch gagal untuk {url}: {detail[:800]}"
        guarded = guard.guard_auto_file(agent.root, out_path, agent.scratchpad)
    finally:
        out_path.unlink(missing_ok=True)
    if guarded.no_text:
        return (
            f"ERROR: posting_guard menolak {url}: tidak ada teks yang bisa dievaluasi "
            f"({guarded.verdict})"
        )
    return guard.format_for_llm(f"Fetched: {url}", guarded, max_chars=max_chars)
