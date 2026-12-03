"""Adapter 3 — Remotive Remote Jobs API & detail fetcher (with documented ToS constraints)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

from ._tools import load_tool_module
from .base import (
    STATUS_BLOCKED_ROBOTS,
    STATUS_ERROR,
    STATUS_MANUAL,
    STATUS_OK,
    JobDetail,
    PortalAdapter,
    SearchHit,
    SearchResponse,
    normalize_date,
    normalize_employment_type,
    opt_str,
    strip_invisible,
    utc_now_iso,
)
from .dedup import normalize_url
from .http_client import PoliteHttpClient

REMOTIVE_TOS_NOTICE = (
    "CATATAN ToS REMOTIVE PUBLIC API (https://remotive.com/api/remote-jobs): "
    "1) Atribusi wajib: cantumkan Remotive sebagai sumber & sediakan tautan langsung ke URL "
    "lowongan asli di Remotive (`url`). "
    "2) Dilarang mengirim ulang / cross-post listing Remotive ke job board pihak ketiga "
    "(LinkedIn Jobs, Google Jobs, Jooble, dll.). "
    "3) Dilarang menyembunyikan listing Remotive di balik pendaftaran wajib (no gated signup). "
    "4) Data API publik tertunda ~24 jam dibanding situs utama Remotive. "
    "5) Batas akses sopan: disarankan maksimal ~4x pengambilan/hari; request otomatis "
    "> 2 req/menit diblokir oleh Remotive."
)

REMOTIVE_API_URL = "https://remotive.com/api/remote-jobs"


def _strip_html(markup: str) -> str:
    fetch_page = load_tool_module("fetch_page")
    return strip_invisible(fetch_page.strip_tags(markup or "", 20_000)).strip()


def _within_jobage(pub_date: str | None, jobage_days: int, *, today: datetime | None = None) -> bool:
    if not pub_date or not jobage_days or int(jobage_days) <= 0:
        return True
    try:
        dt = datetime.strptime(pub_date[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    ref = today or datetime.now(timezone.utc)
    return (ref.date() - dt.date()).days <= int(jobage_days)


def _location_matches(candidate_loc: str | None, requested_location: str) -> bool:
    req = (requested_location or "").strip().lower()
    if not req:
        return True
    loc = (candidate_loc or "").strip().lower()
    if not loc:
        return True
    if any(token in loc for token in ("worldwide", "anywhere", "global", "remote")):
        return True
    return req in loc


class RemotiveAdapter(PortalAdapter):
    """Adapter 3: Remotive public aggregator API with mandatory source link-back attribution."""

    name = "remotive"
    display_name = "Remotive (Aggregator)"
    adapter_tier = 3
    source_type = "api"
    tos_notice = REMOTIVE_TOS_NOTICE

    def __init__(
        self,
        *,
        enabled: bool = True,
        disabled_reason: str | None = None,
        http_client: PoliteHttpClient | None = None,
    ) -> None:
        super().__init__(enabled=enabled, disabled_reason=disabled_reason)
        self.http_client = http_client or PoliteHttpClient(adapter_name=self.name)
        self._item_cache: dict[str, dict[str, Any]] = {}

    def _build_api_url(self, query: str, limit: int) -> str:
        params: dict[str, Any] = {}
        cleaned_q = " ".join(str(query or "").split())
        if cleaned_q:
            params["search"] = cleaned_q
        if limit and int(limit) > 0:
            params["limit"] = max(1, min(int(limit), 100))
        qs = urlencode(params)
        return f"{REMOTIVE_API_URL}?{qs}" if qs else REMOTIVE_API_URL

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

        cap = max(1, min(int(limit or 20), 100))
        api_url = self._build_api_url(query, cap)
        outcome = self.http_client.get(
            api_url,
            extra_headers={"Accept": "application/json,*/*"},
            strip_html=False,
        )

        if not outcome.robots_allowed:
            return SearchResponse(
                meta={
                    "count": 0,
                    "page": max(1, int(page)),
                    "portal": self.name,
                    "source": self.name,
                    "status": STATUS_BLOCKED_ROBOTS,
                    "enabled": self.enabled,
                    "query": query,
                    "warning": outcome.robots_reason,
                    "manual_reason": outcome.robots_reason,
                    "tos_notice": self.tos_notice,
                    "error": outcome.robots_reason,
                },
                results=[],
            )

        if outcome.manual_required:
            return SearchResponse(
                meta={
                    "count": 0,
                    "page": max(1, int(page)),
                    "portal": self.name,
                    "source": self.name,
                    "status": STATUS_MANUAL,
                    "enabled": self.enabled,
                    "query": query,
                    "warning": outcome.manual_reason,
                    "manual_reason": outcome.manual_reason,
                    "tos_notice": self.tos_notice,
                    "error": outcome.error,
                },
                results=[],
            )

        if not outcome.ok:
            return SearchResponse(
                meta={
                    "count": 0,
                    "page": max(1, int(page)),
                    "portal": self.name,
                    "source": self.name,
                    "status": STATUS_ERROR,
                    "enabled": self.enabled,
                    "query": query,
                    "warning": outcome.error or f"HTTP {outcome.status}",
                    "manual_reason": None,
                    "tos_notice": self.tos_notice,
                    "error": outcome.error or f"HTTP {outcome.status}",
                },
                results=[],
            )

        try:
            payload = json.loads(outcome.html or "{}")
        except json.JSONDecodeError as exc:
            return SearchResponse(
                meta={
                    "count": 0,
                    "page": max(1, int(page)),
                    "portal": self.name,
                    "source": self.name,
                    "status": STATUS_ERROR,
                    "enabled": self.enabled,
                    "query": query,
                    "warning": f"Respons JSON Remotive tidak valid: {exc}",
                    "manual_reason": None,
                    "tos_notice": self.tos_notice,
                    "error": str(exc),
                },
                results=[],
            )

        raw_jobs = payload.get("jobs") if isinstance(payload, dict) else []
        if not isinstance(raw_jobs, list):
            raw_jobs = []

        filtered: list[dict[str, Any]] = []
        for item in raw_jobs:
            if not isinstance(item, dict):
                continue
            pub_date = normalize_date(item.get("publication_date"))
            if not _within_jobage(pub_date, jobage_days):
                continue
            cand_loc = opt_str(item.get("candidate_required_location"))
            if location and not _location_matches(cand_loc, location):
                continue
            filtered.append(item)

        offset = max(0, (max(1, int(page)) - 1) * cap)
        sliced = filtered[offset : offset + cap]
        now_iso = utc_now_iso()
        hits: list[SearchHit] = []
        for item in sliced:
            raw_id = item.get("id")
            item_id = f"remotive-{raw_id}" if raw_id is not None else None
            job_url = opt_str(item.get("url"))
            norm_u = normalize_url(job_url)
            if item_id:
                self._item_cache[item_id] = item
                self._item_cache[str(raw_id)] = item
            if norm_u:
                self._item_cache[norm_u] = item
            hits.append(
                SearchHit(
                    id=item_id,
                    title=opt_str(item.get("title")),
                    company=opt_str(item.get("company_name")),
                    location=opt_str(item.get("candidate_required_location")),
                    date=item.get("publication_date"),
                    url=job_url,
                    portal=self.name,
                    source=self.name,
                    query=query,
                    found_at=now_iso,
                    employment_type=normalize_employment_type(item.get("job_type")),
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
                "enabled": self.enabled,
                "query": query,
                "warning": None,
                "manual_reason": None,
                "tos_notice": self.tos_notice,
                "error": None,
            },
            results=hits,
        )

    def _detail_from_api_item(self, item: dict[str, Any], *, query: str) -> JobDetail:
        raw_id = item.get("id")
        item_id = f"remotive-{raw_id}" if raw_id is not None else None
        job_url = opt_str(item.get("url")) or ""
        desc_html = str(item.get("description") or "")
        desc_text = _strip_html(desc_html)
        return JobDetail(
            id=item_id,
            url=job_url,
            canonical_url=normalize_url(job_url) or job_url,
            title=opt_str(item.get("title")),
            company=opt_str(item.get("company_name")),
            location=opt_str(item.get("candidate_required_location")),
            date=item.get("publication_date"),
            employment_type=normalize_employment_type(item.get("job_type")),
            description_html=desc_html,
            description_text=desc_text,
            raw_html=desc_html,
            raw_text=desc_text,
            portal=self.name,
            source=self.name,
            query=query,
            status=STATUS_OK,
            is_active=True,
            tos_notice=self.tos_notice,
            raw=dict(item),
        )

    def detail(self, url_or_id: str, *, query: str = "") -> JobDetail:
        if not self.enabled:
            return self._disabled_detail(url_or_id, query=query)

        ref = str(url_or_id or "").strip()
        cached = self._item_cache.get(ref) or self._item_cache.get(normalize_url(ref))
        if ref.startswith(("http://", "https://")):
            outcome = self.http_client.get(ref)
            if not outcome.robots_allowed:
                return JobDetail(
                    id=f"remotive-{cached.get('id')}" if cached else None,
                    url=ref,
                    canonical_url=normalize_url(ref) or ref,
                    title=opt_str(cached.get("title")) if cached else None,
                    company=opt_str(cached.get("company_name")) if cached else None,
                    location=opt_str(cached.get("candidate_required_location")) if cached else None,
                    date=cached.get("publication_date") if cached else None,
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
                    id=f"remotive-{cached.get('id')}" if cached else None,
                    url=ref,
                    canonical_url=normalize_url(outcome.final_url or ref),
                    title=opt_str(cached.get("title")) if cached else None,
                    company=opt_str(cached.get("company_name")) if cached else None,
                    location=opt_str(cached.get("candidate_required_location")) if cached else None,
                    date=cached.get("publication_date") if cached else None,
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
            if outcome.ok:
                title_m = re.search(r"<h1[^>]*>(.*?)</h1>", outcome.html, re.I | re.S)
                page_title = strip_invisible(re.sub(r"<[^>]+>", " ", title_m.group(1))).strip() if title_m else None
                desc_m = re.search(
                    r'<div[^>]*class="[^"]*(?:job-description|tw-prose|description)[^"]*"[^>]*>(.*?)</div>',
                    outcome.html,
                    re.I | re.S,
                )
                desc_html = desc_m.group(1) if desc_m else outcome.html
                desc_text = _strip_html(desc_html) or outcome.text
                return JobDetail(
                    id=f"remotive-{cached.get('id')}" if cached else None,
                    url=ref,
                    canonical_url=normalize_url(outcome.final_url or ref),
                    title=page_title or (opt_str(cached.get("title")) if cached else None),
                    company=opt_str(cached.get("company_name")) if cached else None,
                    location=opt_str(cached.get("candidate_required_location")) if cached else None,
                    date=cached.get("publication_date") if cached else None,
                    employment_type=(
                        normalize_employment_type(cached.get("job_type"))
                        if cached
                        else normalize_employment_type(desc_text)
                    ),
                    description_html=desc_html,
                    description_text=desc_text,
                    raw_html=outcome.html,
                    raw_text=outcome.text,
                    portal=self.name,
                    source=self.name,
                    query=query,
                    status=STATUS_OK,
                    is_active=True,
                    tos_notice=self.tos_notice,
                    raw=dict(cached or {"http_status": outcome.status}),
                )
            if cached is not None:
                return self._detail_from_api_item(cached, query=query)
            return JobDetail(
                id=None,
                url=ref,
                canonical_url=normalize_url(ref) or ref,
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

        if cached is not None:
            return self._detail_from_api_item(cached, query=query)

        return JobDetail(
            id=ref or None,
            url="",
            canonical_url="",
            title=None,
            company=None,
            location=None,
            date=None,
            portal=self.name,
            source=self.name,
            query=query,
            status=STATUS_ERROR,
            is_active=None,
            manual_reason="Detail Remotive membutuhkan URL lowongan atau ID yang sudah di-cache dari search.",
            tos_notice=self.tos_notice,
        )
