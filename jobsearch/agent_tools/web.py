"""WebFetch and WebSearch tool handlers."""

from __future__ import annotations

import html
import json
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import TYPE_CHECKING, Any
from urllib.request import Request, urlopen

if TYPE_CHECKING:
    from ..agent import Agent

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
MAX_FETCH_CHARS = 12_000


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


def _duckduckgo(query: str, count: int) -> list[dict[str, str]]:
    data = urllib.parse.urlencode({"q": query, "kl": "wt-wt"})
    request = Request(
        f"https://html.duckduckgo.com/html/?{data}",
        headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
    )
    with urlopen(request, timeout=25) as response:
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
    with urlopen(request, timeout=25) as response:
        data = json.loads(response.read().decode("utf-8", "replace"))
    results = []
    for item in (data.get("web") or {}).get("results", [])[:count]:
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
    with urlopen(request, timeout=25) as response:
        data = json.loads(response.read().decode("utf-8", "replace"))
    results = []
    for item in data.get("results", [])[:count]:
        results.append(
            {
                "title": item.get("title") or "(tanpa judul)",
                "url": item.get("url") or "",
                "snippet": item.get("content") or "",
            }
        )
    return results


def search(agent: "Agent", args: dict[str, Any]) -> str:
    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query wajib diisi")
    count = max(1, min(int(args.get("count", 8) or 8), 20))
    provider = (agent.config.search.provider or "duckduckgo").lower()
    key = agent.config.search_api_key()

    try:
        if provider == "brave" and key:
            results = _brave(query, count, key)
            used = "brave"
        elif provider == "tavily" and key:
            results = _tavily(query, count, key)
            used = "tavily"
        else:
            results = _duckduckgo(query, count)
            used = "duckduckgo"
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return f"ERROR: web search gagal ({provider}): {exc}"

    if not results:
        return f"Tidak ada hasil untuk {query!r} ({used})."
    lines = [f"Search results ({used}) for {query!r}:"]
    for index, item in enumerate(results, start=1):
        lines.append(f"{index}. {item['title']}\n   {item['url']}\n   {item['snippet']}")
    return "\n".join(lines)


def fetch(agent: "Agent", args: dict[str, Any]) -> str:
    url = args.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return "ERROR: WebFetch hanya menerima URL http(s)."
    script = agent.root / "tools" / "fetch_page.py"
    if not script.exists():
        return "ERROR: tools/fetch_page.py tidak ditemukan."
    max_chars = int(args.get("max_chars", MAX_FETCH_CHARS) or MAX_FETCH_CHARS)
    result = subprocess.run(
        [
            sys.executable,
            str(script),
            url,
            "--text",
            "--max-chars",
            str(max_chars),
        ],
        cwd=str(agent.root),
        capture_output=True,
        text=True,
        timeout=90,
    )
    stdout = result.stdout or ""
    marker = "--- text ---"
    if marker in stdout:
        text = stdout.split(marker, 1)[1].strip()
    else:
        text = stdout.strip()
    if not text:
        detail = (result.stderr or stdout).strip()
        return f"ERROR: fetch gagal untuk {url}: {detail[:800]}"
    if len(text) > max_chars:
        text = text[:max_chars] + "\n... [dipotong]"
    return f"Fetched: {url}\n\n{text}"
