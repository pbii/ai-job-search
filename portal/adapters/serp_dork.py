"""Adapter 1 — Dork SERP (WebSearch) implementing the unified PortalAdapter contract."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Callable
from urllib.parse import urlsplit

from jobsearch.agent_tools import web as web_tool

from .base import (
    STATUS_BLOCKED_ROBOTS,
    STATUS_ERROR,
    STATUS_MANUAL,
    STATUS_OK,
    JobDetail,
    PortalAdapter,
    SearchHit,
    SearchResponse,
    normalize_employment_type,
    utc_now_iso,
)
from .dedup import normalize_url
from .http_client import PoliteHttpClient

SerpSearchFn = Callable[[str, int], list[dict[str, Any]]]

_TITLE_COMPANY_SPLIT_RE = re.compile(r"\s+(?:at|@|\||-|—)\s+")


def _infer_title_company(raw_title: str, raw_company: str | None) -> tuple[str | None, str | None]:
    if raw_company:
        return raw_title or None, raw_company
    cleaned = (raw_title or "").strip()
    if not cleaned:
        return None, None
    # Common SERP patterns: "Backend Engineer at Acme Corp", "Backend Engineer - Acme | LinkedIn"
    parts = [p.strip() for p in re.split(r"\s+\|\s+", cleaned) if p.strip()]
    head = parts[0] if parts else cleaned
    at_match = re.match(r"^(.+?)\s+at\s+([^|\-—]+)$", head, re.IGNORECASE)
    if at_match:
        return at_match.group(1).strip(), at_match.group(2).strip()
    dash_parts = [p.strip() for p in re.split(r"\s+[—\-]\s+", head, maxsplit=1) if p.strip()]
    if len(dash_parts) == 2 and len(dash_parts[1]) <= 60:
        return dash_parts[0], dash_parts[1]
    return head, None


def _default_serp_search(query: str, count: int) -> list[dict[str, Any]]:
    """Run DuckDuckGo SERP search (same baseline websearch provider as jobsearch.agent_tools.web)."""
    return web_tool._duckduckgo(query, count)


class SerpDorkAdapter(PortalAdapter):
    """Adapter 1: Dork SERP (DuckDuckGo / configurable WebSearch) + polite page fetch."""

    name = "serp_dork"
    display_name = "SERP Dork (WebSearch)"
    adapter_tier = 1
    source_type = "serp"
    tos_notice = (
        "Menggunakan query SERP publik; patuhi robots.txt situs tujuan, "
        "jeda 2-5 detik antar query, serta retry browser-header bila terkena 403/429."
    )

    def __init__(
        self,
        *,
        enabled: bool = True,
        disabled_reason: str | None = None,
        http_client: PoliteHttpClient | None = None,
        search_fn: SerpSearchFn | None = None,
    ) -> None:
        super().__init__(enabled=enabled, disabled_reason=disabled_reason)
        self.http_client = http_client or PoliteHttpClient(adapter_name=self.name)
        self._search_fn = search_fn or _default_serp_search

    def _build_query(self, query: str, location: str) -> str:
        base = " ".join(str(query or "").split())
        loc = " ".join(str(location or "").split())
        if loc and loc.lower() not in base.lower():
            return f"{base} {loc}".strip()
        return base

    def search(
        self,
        query: str,
        *,
        location: str = "",
        jobage_days: int = 14,
        page: int = 1,
        limit: int = 20,
    ) -> SearchResponse:
        if not self.enabled:
            return self._disabled_search_response(query, page=page)

        full_query = self._build_query(query, location)
        if not full_query:
            return SearchResponse(
                meta={
                    "count": 0,
                    "page": max(1, int(page)),
                    "portal": self.name,
                    "source": self.name,
                    "status": STATUS_ERROR,
                    "enabled": True,
                    "query": "",
                    "warning": "Query pencarian kosong.",
                    "tos_notice": self.tos_notice,
                    "error": "query kosong",
                },
                results=[],
            )

        cap = max(1, min(int(limit or 20), 50))
        self.http_client.rate_limiter.wait_turn(self.name, enforce_inter_query=True)
        try:
            raw_items = list(self._search_fn(full_query, cap) or [])
        except Exception as exc:  # noqa: BLE001
            return SearchResponse(
                meta={
                    "count": 0,
                    "page": max(1, int(page)),
                    "portal": self.name,
                    "source": self.name,
                    "status": STATUS_ERROR,
                    "enabled": True,
                    "query": full_query,
                    "warning": f"SERP search failed: {exc}",
                    "tos_notice": self.tos_notice,
                    "error": str(exc),
                },
                results=[],
            )

        now_iso = utc_now_iso()
        hits: list[SearchHit] = []
        for item in raw_items[:cap]:
            raw_url = str(item.get("url") or "").strip()
            norm_u = normalize_url(raw_url)
            title, company = _infer_title_company(
                str(item.get("title") or ""),
                item.get("company"),
            )
            hit_id = item.get("id") or hashlib.sha1((norm_u or raw_url or title or "").encode("utf-8")).hexdigest()[:12]
            hits.append(
                SearchHit(
                    id=str(hit_id),
                    title=title,
                    company=company,
                    location=item.get("location") or (location or None),
                    date=item.get("date"),
                    url=norm_u or raw_url or None,
                    portal=self.name,
                    source=self.name,
                    query=full_query,
                    found_at=now_iso,
                    employment_type=normalize_employment_type(item.get("employment_type") or item.get("snippet")),
                    status=STATUS_OK,
                    raw=dict(item),
                )
            )

        return SearchResponse(
            meta={
                "count": len(hits),
                "page": max(1, int(page)),
                "portal": self.name,
                "source": self.name,
                "status": STATUS_OK,
                "enabled": True,
                "query": full_query,
                "warning": None,
                "tos_notice": self.tos_notice,
                "error": None,
            },
            results=hits,
        )

    def detail(self, url_or_id: str, *, query: str = "") -> JobDetail:
        if not self.enabled:
            return self._disabled_detail(url_or_id, query=query)

        target_url = str(url_or_id or "").strip()
        if not target_url.startswith(("http://", "https://")):
            return JobDetail(
                id=target_url or None,
                url=target_url,
                canonical_url=target_url,
                title=None,
                company=None,
                location=None,
                date=None,
                portal=self.name,
                source=self.name,
                query=query,
                status=STATUS_ERROR,
                is_active=None,
                manual_reason="SERP detail membutuhkan URL http(s) yang valid.",
                tos_notice=self.tos_notice,
            )

        outcome = self.http_client.get(target_url)
        canonical = normalize_url(outcome.final_url or target_url)
        item_id = hashlib.sha1((canonical or target_url).encode("utf-8")).hexdigest()[:12]

        if not outcome.robots_allowed:
            return JobDetail(
                id=item_id,
                url=target_url,
                canonical_url=canonical,
                title=None,
                company=None,
                location=None,
                date=None,
                portal=self.name,
                source=self.name,
                query=query,
                status=STATUS_BLOCKED_ROBOTS,
                is_active=None,
                manual_reason=outcome.robots_reason,
                tos_notice=self.tos_notice,
            )

        if outcome.manual_required:
            return JobDetail(
                id=item_id,
                url=target_url,
                canonical_url=canonical,
                title=None,
                company=None,
                location=None,
                date=None,
                raw_html=outcome.html,
                raw_text=outcome.text,
                portal=self.name,
                source=self.name,
                query=query,
                status=STATUS_MANUAL,
                is_active=None,
                manual_reason=outcome.manual_reason,
                tos_notice=self.tos_notice,
            )

        if not outcome.ok:
            return JobDetail(
                id=item_id,
                url=target_url,
                canonical_url=canonical,
                title=None,
                company=None,
                location=None,
                date=None,
                raw_html=outcome.html,
                raw_text=outcome.text,
                portal=self.name,
                source=self.name,
                query=query,
                status=STATUS_ERROR,
                is_active=None,
                manual_reason=outcome.error,
                tos_notice=self.tos_notice,
            )

        title_match = re.search(r"<h1[^>]*>(.*?)</h1>", outcome.html, re.IGNORECASE | re.DOTALL)
        if title_match:
            raw_title = re.sub(r"<[^>]+>", " ", title_match.group(1)).strip()
        else:
            meta_title = re.search(r"<title[^>]*>(.*?)</title>", outcome.html, re.IGNORECASE | re.DOTALL)
            raw_title = re.sub(r"<[^>]+>", " ", meta_title.group(1)).strip() if meta_title else ""
        title, company = _infer_title_company(raw_title, urlsplit(canonical).hostname)
        return JobDetail(
            id=item_id,
            url=target_url,
            canonical_url=canonical,
            title=title,
            company=company,
            location=None,
            date=None,
            employment_type=normalize_employment_type(outcome.text),
            description_html=outcome.html,
            description_text=outcome.text,
            raw_html=outcome.html,
            raw_text=outcome.text,
            portal=self.name,
            source=self.name,
            query=query,
            status=STATUS_OK,
            is_active=True,
            tos_notice=self.tos_notice,
            raw={"http_status": outcome.status, "attempts": outcome.attempts},
        )
