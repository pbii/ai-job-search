"""WebFetch and WebSearch tool handlers."""

from __future__ import annotations

import html
import importlib.util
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

from .. import guard, workflow_state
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


def _load_tool(root: Path, name: str):
    """Load a module from <root>/tools/<name>.py (or repo tools/ fallback)."""
    repo_tools = Path(__file__).resolve().parents[2] / "tools"
    candidate = root / "tools" / f"{name}.py"
    if not candidate.is_file():
        candidate = repo_tools / f"{name}.py"
    if not candidate.is_file():
        return None
    tools_dir = str(candidate.parent)
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    mod_name = f"_jobsearch_tool_{name}"
    existing = sys.modules.get(mod_name)
    if existing is not None and getattr(existing, "__file__", None) == str(candidate):
        return existing
    spec = importlib.util.spec_from_file_location(mod_name, candidate)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(mod_name, None)
        raise
    return module


def _sanitize_meta(posting_guard_mod: Any, metadata: dict[str, Any]) -> dict[str, Any]:
    if posting_guard_mod is None:
        return dict(metadata)
    cleaned: dict[str, Any] = {}
    for k, v in metadata.items():
        if isinstance(v, str) and v.strip():
            cleaned[k] = posting_guard_mod.clean_text(v)[0]
        else:
            cleaned[k] = v
    return cleaned


def _format_structured_header(
    source_label: str,
    metadata: dict[str, Any],
    posting_guard_mod: Any = None,
) -> str:
    safe = _sanitize_meta(posting_guard_mod, metadata)
    lines = [f"Fetched: {source_label}"]
    meta_lines = []
    for key in ("source", "fetch_layer", "platform", "title", "company", "location", "posted_date", "deadline", "employment_type", "canonical_url", "fetch_trace"):
        val = safe.get(key)
        if val:
            meta_lines.append(f"- {key}: {val}")
    if meta_lines:
        lines.append("Structured metadata:")
        lines.extend(meta_lines)
    return "\n".join(lines)


def _guard_text_or_html(
    agent: "Agent",
    content: str,
    *,
    require_posting: bool = True,
) -> guard.GuardResult:
    temp_path = agent.scratchpad / f"extract-{uuid.uuid4().hex}.html"
    temp_path.write_text(content, encoding="utf-8")
    try:
        return guard.guard_auto_file(
            agent.root,
            temp_path,
            agent.scratchpad,
            require_posting=require_posting,
        )
    finally:
        temp_path.unlink(missing_ok=True)


def _try_manual_html_cache(agent: "Agent", url: str, max_chars: int) -> str | None:
    seen_path = agent.root / "job_scraper" / "seen_jobs.json"
    if not seen_path.is_file():
        return None
    try:
        _, seen = workflow_state.load_state(agent.root)
    except Exception:  # noqa: BLE001
        return None
    target = url.strip().rstrip("/")
    for entry in seen.values():
        if not isinstance(entry, dict) or entry.get("source") != "manual_html":
            continue
        entry_url = str(entry.get("url") or "").strip().rstrip("/")
        if entry_url != target:
            continue
        rel = entry.get("posting_path") or entry.get("raw_capture_path")
        if not isinstance(rel, str) or not rel.strip():
            continue
        cached = (agent.root / rel).resolve()
        if not cached.is_file():
            continue
        if cached.suffix.lower() == ".json":
            try:
                payload = json.loads(cached.read_text(encoding="utf-8"))
                text = str(payload.get("raw_text") or "")
            except Exception:  # noqa: BLE001
                continue
        else:
            text = cached.read_text(encoding="utf-8", errors="replace")
        if not text.strip():
            continue
        guarded = guard.guard_text(agent.root, text, agent.scratchpad, require_posting=True)
        if guarded.no_text:
            return None
        header = _format_structured_header(
            url,
            {
                "source": "manual_html",
                "title": entry.get("title"),
                "company": entry.get("company"),
                "location": entry.get("location"),
                "posted_date": entry.get("posted_date"),
                "deadline": entry.get("deadline"),
                "employment_type": entry.get("employment_type"),
                "canonical_url": entry.get("url"),
            },
        )
        return guard.format_for_llm(header, guarded, max_chars=max_chars)
    return None


def _try_ats_api(agent: "Agent", url: str, max_chars: int) -> str | None:
    ats_mod = _load_tool(agent.root, "ats_api")
    if ats_mod is None:
        return None
    res = ats_mod.fetch_ats_posting(url)
    if res is None or not res.ok:
        return None
    guarded = _guard_text_or_html(agent, res.description_html, require_posting=True)
    if guarded.no_text:
        return None
    posting_guard_mod = _load_tool(agent.root, "posting_guard")
    header = _format_structured_header(
        url,
        {
            "source": res.source,
            "platform": res.platform,
            "title": res.title,
            "company": res.company,
            "location": res.location,
            "posted_date": res.posted_date,
            "employment_type": res.employment_type,
            "canonical_url": res.canonical_url,
        },
        posting_guard_mod,
    )
    return guard.format_for_llm(header, guarded, max_chars=max_chars)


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


def _record_fetch_event(
    agent: "Agent",
    url: str,
    layer: str,
    ok: bool,
    detail: str = "",
) -> None:
    events = getattr(agent, "fetch_events", None)
    if events is None:
        try:
            events = []
            setattr(agent, "fetch_events", events)
        except Exception:  # noqa: BLE001 - best-effort logging on custom agent doubles
            return
    if isinstance(events, list):
        events.append(
            {
                "url": url,
                "layer": layer,
                "ok": bool(ok),
                "detail": str(detail or "")[:240],
            }
        )


def _is_robots_refusal(code: int, detail: str) -> bool:
    if code == 1:
        return True
    low = (detail or "").lower()
    return "robots.txt" in low or "disallowed" in low


def _try_scrapling(
    agent: "Agent",
    url: str,
    max_chars: int,
    *,
    fetch_mod: Any = None,
    posting_guard_mod: Any = None,
) -> tuple[str | None, str]:
    """Optional tiered Scrapling layer for JS-rendered or empty/title-only pages.

    Returns ``(output_or_none, trace_string)``. When Scrapling detects an active
    challenge page, returns an ``ERROR: ... unreachable`` string immediately so
    the caller never falls through to ranking or drafting.
    """
    scrapling_mod = _load_tool(agent.root, "scrapling_fetch")
    if scrapling_mod is None:
        _record_fetch_event(agent, url, "scrapling", False, "module unavailable")
        return None, "scrapling=unavailable"

    sc_res = scrapling_mod.fetch_with_scrapling(url)
    trace = scrapling_mod.format_attempts(getattr(sc_res, "attempts", []) or [])
    for attempt in getattr(sc_res, "attempts", []) or []:
        _record_fetch_event(
            agent,
            url,
            str(attempt.get("tier") or "scrapling"),
            bool(attempt.get("ok")),
            str(attempt.get("reason") or ""),
        )

    reason_low = (sc_res.fallback_reason or "").lower()
    if not sc_res.ok:
        if "challenge" in reason_low:
            return (
                f"ERROR: posting_guard menolak {url}: {sc_res.fallback_reason}; "
                f"tandai unreachable, jangan rank atau draft (fetch_trace: {trace})",
                trace,
            )
        return None, trace

    if posting_guard_mod is not None:
        challenge = posting_guard_mod.detect_challenge(sc_res.html, sc_res.html[:1500])
        if challenge:
            _record_fetch_event(agent, url, f"scrapling:{sc_res.tier}:guard", False, challenge)
            return (
                f"ERROR: posting_guard menolak {url}: challenge page detected ({challenge}); "
                f"tandai unreachable, jangan rank atau draft (fetch_trace: {trace})",
                trace,
            )

    if fetch_mod is not None:
        jsonld = fetch_mod.extract_job_jsonld(sc_res.html)
        if jsonld and jsonld.get("description"):
            guarded_jsonld = _guard_text_or_html(
                agent, jsonld["description"], require_posting=True
            )
            if not guarded_jsonld.no_text:
                header = _format_structured_header(
                    url,
                    {
                        "source": "scrapling",
                        "fetch_layer": f"scrapling:{sc_res.tier}+jsonld",
                        "title": jsonld.get("title"),
                        "company": jsonld.get("company"),
                        "location": jsonld.get("location"),
                        "posted_date": jsonld.get("posted_date"),
                        "deadline": jsonld.get("valid_through"),
                        "employment_type": jsonld.get("employment_type"),
                        "canonical_url": jsonld.get("url")
                        or fetch_mod.extract_canonical_url(sc_res.html)
                        or url,
                        "fetch_trace": trace,
                    },
                    posting_guard_mod,
                )
                return guard.format_for_llm(header, guarded_jsonld, max_chars=max_chars), trace

    guarded_sc = _guard_text_or_html(agent, sc_res.html, require_posting=True)
    if guarded_sc.no_text:
        if "challenge" in guarded_sc.verdict.lower():
            return (
                f"ERROR: posting_guard menolak {url}: {guarded_sc.refusal_reason or guarded_sc.verdict} "
                f"(tandai unreachable, jangan rank atau draft; fetch_trace: {trace})",
                trace,
            )
        _record_fetch_event(agent, url, f"scrapling:{sc_res.tier}:guard", False, guarded_sc.verdict)
        return None, trace

    header = _format_structured_header(
        url,
        {
            "source": "scrapling",
            "fetch_layer": f"scrapling:{sc_res.tier}",
            "canonical_url": url,
            "fetch_trace": trace,
        },
        posting_guard_mod,
    )
    return guard.format_for_llm(header, guarded_sc, max_chars=max_chars), trace


def fetch(agent: "Agent", args: dict[str, Any]) -> str:
    url = args.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return "ERROR: WebFetch hanya menerima URL http(s)."
    max_chars = int(args.get("max_chars", MAX_FETCH_CHARS) or MAX_FETCH_CHARS)

    cached_manual = _try_manual_html_cache(agent, url, max_chars)
    if cached_manual is not None:
        _record_fetch_event(agent, url, "manual_html", True, "cache hit")
        return cached_manual

    ats_output = _try_ats_api(agent, url, max_chars)
    if ats_output is not None:
        _record_fetch_event(agent, url, "ats_api", True, "ok")
        return ats_output

    fetch_mod = _load_tool(agent.root, "fetch_page")
    posting_guard_mod = _load_tool(agent.root, "posting_guard")
    scrapling_trace = ""

    out_path = agent.scratchpad / f"fetch-{uuid.uuid4().hex}.page"
    try:
        code, detail = _fetch_to_file(agent, url, out_path)
        if code != 0 or not out_path.exists():
            if _is_robots_refusal(code, detail):
                _record_fetch_event(agent, url, "robots", False, detail[:160])
                return f"ERROR: fetch gagal untuk {url}: {detail[:800]}"
            _record_fetch_event(agent, url, "fetch_page", False, detail[:160] or f"exit={code}")
            sc_out, scrapling_trace = _try_scrapling(
                agent, url, max_chars, fetch_mod=fetch_mod, posting_guard_mod=posting_guard_mod
            )
            if sc_out is not None:
                return sc_out
            suffix = f" (fetch_trace: {scrapling_trace})" if scrapling_trace else ""
            return f"ERROR: fetch gagal untuk {url}: {detail[:800]}{suffix}"

        raw_bytes = out_path.read_bytes()
        page_decode = _load_tool(agent.root, "page_decode")
        raw_text = (
            page_decode.decode_page(raw_bytes)
            if page_decode is not None
            else raw_bytes.decode("utf-8", errors="replace")
        )

        # Never treat a Cloudflare / anti-bot challenge page as posting content.
        if posting_guard_mod is not None:
            challenge = posting_guard_mod.detect_challenge(raw_text, raw_text[:1500])
            if challenge:
                _record_fetch_event(agent, url, "fetch_page", False, f"challenge: {challenge}")
                return (
                    f"ERROR: posting_guard menolak {url}: challenge page detected ({challenge}); "
                    "tandai unreachable, jangan rank atau draft"
                )

        if fetch_mod is not None:
            jsonld = fetch_mod.extract_job_jsonld(raw_text)
            if jsonld and jsonld.get("description"):
                guarded_jsonld = _guard_text_or_html(
                    agent, jsonld["description"], require_posting=True
                )
                if not guarded_jsonld.no_text:
                    _record_fetch_event(agent, url, "jsonld", True, "ok")
                    header = _format_structured_header(
                        url,
                        {
                            "source": "jsonld",
                            "fetch_layer": "jsonld",
                            "title": jsonld.get("title"),
                            "company": jsonld.get("company"),
                            "location": jsonld.get("location"),
                            "posted_date": jsonld.get("posted_date"),
                            "deadline": jsonld.get("valid_through"),
                            "employment_type": jsonld.get("employment_type"),
                            "canonical_url": jsonld.get("url")
                            or fetch_mod.extract_canonical_url(raw_text)
                            or url,
                        },
                        posting_guard_mod,
                    )
                    return guard.format_for_llm(header, guarded_jsonld, max_chars=max_chars)

        guarded = guard.guard_auto_file(
            agent.root, out_path, agent.scratchpad, require_posting=True
        )
        if not guarded.no_text:
            _record_fetch_event(agent, url, "fetch_page", True, "ok")
        elif "challenge" not in guarded.verdict.lower():
            _record_fetch_event(agent, url, "fetch_page", False, guarded.refusal_reason or guarded.verdict)
            # JS-rendered / empty / title-only page: try optional Scrapling layer
            # before falling back to __NEXT_DATA__ or marking unreachable.
            sc_out, scrapling_trace = _try_scrapling(
                agent, url, max_chars, fetch_mod=fetch_mod, posting_guard_mod=posting_guard_mod
            )
            if sc_out is not None:
                return sc_out

            if fetch_mod is not None:
                next_text = fetch_mod.extract_next_data_text(raw_text)
                if next_text:
                    guarded_next = guard.guard_text(
                        agent.root, next_text, agent.scratchpad, require_posting=True
                    )
                    if not guarded_next.no_text:
                        _record_fetch_event(agent, url, "next_data", True, "ok")
                        guarded = guarded_next
    finally:
        out_path.unlink(missing_ok=True)
    if guarded.no_text:
        suffix = f" [fetch_trace: {scrapling_trace}]" if scrapling_trace else ""
        return (
            f"ERROR: posting_guard menolak {url}: {guarded.refusal_reason or guarded.verdict} "
            f"(tandai unreachable, jangan rank atau draft){suffix}"
        )
    return guard.format_for_llm(f"Fetched: {url}", guarded, max_chars=max_chars)
