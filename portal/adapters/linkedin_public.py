"""Adapter 2 — LinkedIn Public Listings (with mandatory personal-use/ToS warning & graceful disable)."""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import urlencode

from ._tools import load_tool_module
from .base import (
    STATUS_BLOCKED_ROBOTS,
    STATUS_DISABLED,
    STATUS_ERROR,
    STATUS_EXPIRED,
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

LINKEDIN_TOS_WARNING = (
    "PERINGATAN ToS LINKEDIN (Area Abu-Abu Komersial / Personal-Use-Only): "
    "Repo menandai portal LinkedIn sebagai personal-use-only dan LinkedIn User Agreement (§8.2) "
    "melarang scraping otomatis. Untuk penggunaan SaaS komersial, sumber ini berada di area abu-abu "
    "hukum/ToS: jangan jadikan LinkedIn sebagai satu-satunya sumber lowongan. Bila akses publik "
    "ditutup/diblokir (HTTP 999 / 403 permanen / authwall terus-menerus), adapter akan menonaktifkan "
    "dirinya dengan pesan jelas dan portal tetap berjalan lewat Adapter 1 & Adapter 3."
)

LINKEDIN_SEARCH_ENDPOINT = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
LINKEDIN_DETAIL_ENDPOINT = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"

_JOB_URN_RE = re.compile(r"urn:li:jobPosting:(\d+)")
_JOB_URL_ID_RE = re.compile(r"/jobs/view/(?:[^/?\"']+-)?(\d+)")
_DATETIME_RE = re.compile(r'<time[^>]+datetime=["\']([^"\']+)["\']', re.I)
_TITLE_RE = re.compile(
    r'<h3[^>]*class="[^"]*base-search-card__title[^"]*"[^>]*>(.*?)</h3>', re.I | re.S
)
_COMPANY_RE = re.compile(
    r'<h4[^>]*class="[^"]*base-search-card__subtitle[^"]*"[^>]*>(.*?)</h4>', re.I | re.S
)
_LOCATION_RE = re.compile(
    r'<span[^>]*class="[^"]*job-search-card__location[^"]*"[^>]*>(.*?)</span>', re.I | re.S
)
_HREF_RE = re.compile(
    r'<a[^>]*class="[^"]*base-card__full-link[^"]*"[^>]*href="([^"]+)"'
    r'|<a[^>]*href="(https?://(?:www\.)?linkedin\.com/jobs/view/[^"]+)"',
    re.I | re.S,
)
_HIDDEN_BLOCK_RE = re.compile(
    r'(?is)<(?:div|span|p|section)[^>]+(?:\bhidden\b|style=["\'][^"\']*display\s*:\s*none[^"\']*["\'])[^>]*>.*?</(?:div|span|p|section)>'
)


def _visible_text(markup: str) -> str:
    cleaned = _HIDDEN_BLOCK_RE.sub(" ", markup or "")
    fetch_page = load_tool_module("fetch_page")
    return strip_invisible(fetch_page.strip_tags(cleaned, 20_000)).strip()


def _clean_inline(markup: str) -> str | None:
    if not markup:
        return None
    stripped = re.sub(r"(?is)<script.*?</script>|<style.*?</style>", " ", markup)
    stripped = re.sub(r"<[^>]+>", " ", stripped)
    text = strip_invisible(html.unescape(stripped))
    collapsed = " ".join(text.split())
    return collapsed or None


def _extract_job_id(chunk: str, url: str = "") -> str | None:
    urn_match = _JOB_URN_RE.search(chunk or "")
    if urn_match:
        return urn_match.group(1)
    url_match = _JOB_URL_ID_RE.search(url or chunk or "")
    if url_match:
        return url_match.group(1)
    return None


def parse_linkedin_cards(html_text: str) -> list[dict[str, Any]]:
    """Parse LinkedIn guest job search HTML chunk-by-chunk so one bad card cannot break the rest."""
    if not html_text or not html_text.strip():
        return []
    blocks = re.findall(r"<li\b[^>]*>.*?</li>", html_text, flags=re.I | re.S)
    if not blocks:
        blocks = re.split(r'(?=<div[^>]+class="[^"]*base-card\b)', html_text, flags=re.I)

    parsed: list[dict[str, Any]] = []
    for block in blocks:
        try:
            href_m = _HREF_RE.search(block)
            raw_url = html.unescape(href_m.group(1) or href_m.group(2)) if href_m else ""
            job_id = _extract_job_id(block, raw_url)
            title_m = _TITLE_RE.search(block)
            company_m = _COMPANY_RE.search(block)
            loc_m = _LOCATION_RE.search(block)
            dt_m = _DATETIME_RE.search(block)

            title = _clean_inline(title_m.group(1)) if title_m else None
            company = _clean_inline(company_m.group(1)) if company_m else None
            location = _clean_inline(loc_m.group(1)) if loc_m else None
            date_val = normalize_date(dt_m.group(1)) if dt_m else None

            canonical_url = (
                f"https://www.linkedin.com/jobs/view/{job_id}"
                if job_id
                else normalize_url(raw_url)
            )
            if not title or not canonical_url:
                continue
            parsed.append(
                {
                    "id": job_id,
                    "title": title,
                    "company": company,
                    "location": location,
                    "date": date_val,
                    "url": canonical_url,
                    "raw_url": raw_url or canonical_url,
                }
            )
        except Exception:  # noqa: BLE001 - isolate malformed card
            continue
    return parsed


def _extract_class_div(html_text: str, class_pattern: str) -> str | None:
    """Extract full outer/inner content of a <div> matching *class_pattern*, handling nested <div>s."""
    start_m = re.search(
        rf'<div\b[^>]*class="[^"]*(?:{class_pattern})[^"]*"[^>]*>',
        html_text,
        re.I | re.S,
    )
    if not start_m:
        return None
    pos = start_m.end()
    depth = 1
    for tag in re.finditer(r"<(/?)div\b[^>]*>", html_text[pos:], re.I):
        if tag.group(1) == "/":
            depth -= 1
            if depth == 0:
                return html_text[pos : pos + tag.start()]
        else:
            depth += 1
    return html_text[pos:]


def parse_linkedin_detail(html_text: str, url: str) -> dict[str, Any]:
    """Extract structured detail fields + closed-at-source banner from LinkedIn posting HTML."""
    low = (html_text or "").lower()
    is_active = not (
        "no longer accepting applications" in low
        or "closed-job__flavor" in low
        or "this job is no longer available" in low
    )
    title_m = re.search(
        r'<h[12][^>]*class="[^"]*top-card-layout__title[^"]*"[^>]*>(.*?)</h[12]>|<h1[^>]*>(.*?)</h1>',
        html_text,
        re.I | re.S,
    )
    title = _clean_inline((title_m.group(1) or title_m.group(2)) if title_m else "")

    comp_m = re.search(
        r'<a[^>]*class="[^"]*topcard__org-name-link[^"]*"[^>]*>(.*?)</a>'
        r'|<span[^>]*class="[^"]*topcard__flavor[^"]*"[^>]*>(.*?)</span>',
        html_text,
        re.I | re.S,
    )
    company = _clean_inline((comp_m.group(1) or comp_m.group(2)) if comp_m else "")

    loc_m = re.search(
        r'<span[^>]*class="[^"]*topcard__flavor--bullet[^"]*"[^>]*>(.*?)</span>',
        html_text,
        re.I | re.S,
    )
    location = _clean_inline(loc_m.group(1) if loc_m else "")

    dt_m = _DATETIME_RE.search(html_text)
    date_val = normalize_date(dt_m.group(1) if dt_m else "")

    desc_html = (
        _extract_class_div(html_text, r"show-more-less-html__markup|description__text")
        or html_text
    )
    desc_text = _visible_text(desc_html)

    emp_m = re.search(
        r"Employment type\s*</h3>\s*<span[^>]*>(.*?)</span>",
        html_text,
        re.I | re.S,
    )
    emp_raw = _clean_inline(emp_m.group(1) if emp_m else "")
    emp_type = normalize_employment_type(emp_raw or desc_text)

    return {
        "id": _extract_job_id(html_text, url),
        "title": title,
        "company": company,
        "location": location,
        "date": date_val,
        "employment_type": emp_type,
        "description_html": desc_html,
        "description_text": desc_text,
        "is_active": is_active,
    }


class LinkedInPublicAdapter(PortalAdapter):
    """Adapter 2: LinkedIn public guest job listings (personal-use warning + graceful disable)."""

    name = "linkedin_public"
    display_name = "LinkedIn Public Listings"
    adapter_tier = 2
    source_type = "public_web"
    tos_notice = LINKEDIN_TOS_WARNING

    def __init__(
        self,
        *,
        enabled: bool = True,
        disabled_reason: str | None = None,
        auto_disable_on_block: bool = True,
        http_client: PoliteHttpClient | None = None,
    ) -> None:
        super().__init__(enabled=enabled, disabled_reason=disabled_reason)
        self.auto_disable_on_block = bool(auto_disable_on_block)
        self.http_client = http_client or PoliteHttpClient(adapter_name=self.name)

    def _build_search_url(
        self, query: str, *, location: str, jobage_days: int, page: int
    ) -> str:
        params: dict[str, Any] = {
            "keywords": " ".join(str(query or "").split()),
            "start": max(0, (max(1, int(page)) - 1) * 25),
        }
        if location.strip():
            params["location"] = location.strip()
        if jobage_days and int(jobage_days) > 0:
            params["f_TPR"] = f"r{int(jobage_days) * 86400}"
        return f"{LINKEDIN_SEARCH_ENDPOINT}?{urlencode(params)}"

    def _handle_access_block(
        self,
        *,
        status_code: int,
        manual_reason: str | None,
        error: str | None,
    ) -> tuple[str, str]:
        """Convert hard LinkedIn closures cleanly without throwing raw exceptions."""
        # HTTP 999, 410/404 endpoint shutdown, or repeated 403 closes public access cleanly.
        if self.auto_disable_on_block and status_code in (403, 404, 410, 999):
            reason = (
                f"Akses publik LinkedIn ditutup/dibatasi (HTTP {status_code}: "
                f"{manual_reason or error or 'akses ditolak'}). Adapter dinonaktifkan dengan aman; "
                "gunakan sumber lain atau cek manual."
            )
            self.disable(reason)
            return STATUS_DISABLED, reason
        reason = manual_reason or error or "LinkedIn memerlukan login/CAPTCHA — tandai butuh_manual."
        return STATUS_MANUAL, reason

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

        search_url = self._build_search_url(
            query, location=location, jobage_days=jobage_days, page=page
        )
        outcome = self.http_client.get(search_url)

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

        if outcome.manual_required or outcome.status in (403, 404, 410, 999):
            status_val, msg = self._handle_access_block(
                status_code=outcome.status,
                manual_reason=outcome.manual_reason,
                error=outcome.error,
            )
            return SearchResponse(
                meta={
                    "count": 0,
                    "page": max(1, int(page)),
                    "portal": self.name,
                    "source": self.name,
                    "status": status_val,
                    "enabled": self.enabled,
                    "query": query,
                    "warning": msg,
                    "manual_reason": msg,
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

        cap = max(1, min(int(limit or 20), 50))
        cards = parse_linkedin_cards(outcome.html)[:cap]
        now_iso = utc_now_iso()
        hits = [
            SearchHit(
                id=card["id"],
                title=card["title"],
                company=card["company"],
                location=card["location"],
                date=card["date"],
                url=card["url"],
                portal=self.name,
                source=self.name,
                query=query,
                found_at=now_iso,
                status=STATUS_OK,
                raw={"raw_url": card["raw_url"], "search_url": search_url},
            )
            for card in cards
        ]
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

    def detail(self, url_or_id: str, *, query: str = "") -> JobDetail:
        if not self.enabled:
            return self._disabled_detail(url_or_id, query=query)

        raw_ref = str(url_or_id or "").strip()
        job_id = _extract_job_id("", raw_ref)
        if not job_id and raw_ref.isdigit():
            job_id = raw_ref

        if raw_ref.startswith(("http://", "https://")):
            canonical_url = (
                f"https://www.linkedin.com/jobs/view/{job_id}"
                if job_id
                else normalize_url(raw_ref)
            )
            fetch_url = (
                LINKEDIN_DETAIL_ENDPOINT.format(job_id=job_id) if job_id else raw_ref
            )
        elif job_id:
            canonical_url = f"https://www.linkedin.com/jobs/view/{job_id}"
            fetch_url = LINKEDIN_DETAIL_ENDPOINT.format(job_id=job_id)
        else:
            return JobDetail(
                id=None,
                url=raw_ref,
                canonical_url=raw_ref,
                title=None,
                company=None,
                location=None,
                date=None,
                portal=self.name,
                source=self.name,
                query=query,
                status=STATUS_ERROR,
                is_active=None,
                manual_reason="ID atau URL lowongan LinkedIn tidak valid.",
                tos_notice=self.tos_notice,
            )

        outcome = self.http_client.get(fetch_url)
        if not outcome.robots_allowed:
            return JobDetail(
                id=job_id,
                url=canonical_url,
                canonical_url=canonical_url,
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

        if outcome.manual_required or outcome.status in (403, 999):
            status_val = STATUS_MANUAL
            reason = (
                outcome.manual_reason
                or "LinkedIn memblokir atau meminta login/CAPTCHA — tandai butuh_manual."
            )
            if outcome.status == 999 and self.auto_disable_on_block:
                self.disable(
                    f"Akses publik LinkedIn ditutup (HTTP 999): {reason}"
                )
            return JobDetail(
                id=job_id,
                url=canonical_url,
                canonical_url=canonical_url,
                title=None,
                company=None,
                location=None,
                date=None,
                raw_html=outcome.html,
                raw_text=outcome.text,
                portal=self.name,
                source=self.name,
                query=query,
                status=status_val,
                is_active=None,
                manual_reason=reason,
                tos_notice=self.tos_notice,
            )

        if not outcome.ok:
            return JobDetail(
                id=job_id,
                url=canonical_url,
                canonical_url=canonical_url,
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

        parsed = parse_linkedin_detail(outcome.html, canonical_url)
        status_val = STATUS_OK if parsed["is_active"] else STATUS_EXPIRED
        return JobDetail(
            id=parsed["id"] or job_id,
            url=canonical_url,
            canonical_url=canonical_url,
            title=parsed["title"],
            company=parsed["company"],
            location=parsed["location"],
            date=parsed["date"],
            employment_type=parsed["employment_type"],
            description_html=parsed["description_html"],
            description_text=parsed["description_text"],
            raw_html=outcome.html,
            raw_text=outcome.text,
            portal=self.name,
            source=self.name,
            query=query,
            status=status_val,
            is_active=parsed["is_active"],
            manual_reason=None if parsed["is_active"] else "Lowongan sudah ditutup di LinkedIn.",
            tos_notice=self.tos_notice,
            raw={"fetch_url": fetch_url, "http_status": outcome.status},
        )
