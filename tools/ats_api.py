#!/usr/bin/env python3
"""Public ATS JSON API adapters (Greenhouse, Lever, Ashby, Workable).

Fetches structured job postings from official, unauthenticated public job-board
endpoints before falling back to HTML scraping. Always respects robots.txt on
the API endpoint and maps only documented fields without guessing.
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urljoin, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_page  # noqa: E402
from robots_check import gate  # noqa: E402

_ISO_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
MAX_API_REDIRECTS = 5


@dataclass(frozen=True)
class AtsTarget:
    platform: str
    board: str
    job_id: str
    api_url: str
    source_url: str


@dataclass(frozen=True)
class AtsResult:
    ok: bool
    platform: str
    api_url: str
    source: str = "ats_api"
    title: str | None = None
    company: str | None = None
    location: str | None = None
    posted_date: str | None = None
    employment_type: str | None = None
    canonical_url: str | None = None
    description_html: str = ""
    fallback_reason: str = ""


def _opt_str(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _iso_date(value: Any) -> str | None:
    raw = _opt_str(value)
    if not raw:
        return None
    match = _ISO_DATE_RE.match(raw)
    return match.group(1) if match else None


def _epoch_ms_to_date(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        dt = datetime.fromtimestamp(float(value) / 1000.0, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    return dt.strftime("%Y-%m-%d")


def match_ats_url(url: str) -> AtsTarget | None:
    """Recognize supported public ATS posting URLs and build their API endpoint."""
    try:
        parts = urlsplit(str(url or "").strip())
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None
    host = (parts.hostname or "").lower()
    segments = [seg for seg in parts.path.split("/") if seg]

    # Greenhouse: boards.greenhouse.io/{board}/jobs/{id}
    #             job-boards.greenhouse.io/{board}/jobs/{id}
    if host in {
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "boards.eu.greenhouse.io",
        "job-boards.eu.greenhouse.io",
    }:
        api_host = "boards-api.eu.greenhouse.io" if ".eu." in host else "boards-api.greenhouse.io"
        if len(segments) >= 3 and segments[1] == "jobs":
            board, job_id = segments[0], segments[2]
            return AtsTarget(
                platform="greenhouse",
                board=board,
                job_id=job_id,
                api_url=f"https://{api_host}/v1/boards/{board}/jobs/{job_id}",
                source_url=url,
            )
        if len(segments) == 1:
            gh_jid = parse_qs(parts.query).get("gh_jid")
            if gh_jid and gh_jid[0].strip():
                board, job_id = segments[0], gh_jid[0].strip()
                return AtsTarget(
                    platform="greenhouse",
                    board=board,
                    job_id=job_id,
                    api_url=f"https://{api_host}/v1/boards/{board}/jobs/{job_id}",
                    source_url=url,
                )
        return None

    # Lever: jobs.lever.co/{company}/{id} (optional /apply)
    if host in {"jobs.lever.co", "jobs.eu.lever.co"}:
        if len(segments) >= 2 and segments[1] != "apply":
            company, job_id = segments[0], segments[1]
            api_host = "api.eu.lever.co" if host == "jobs.eu.lever.co" else "api.lever.co"
            return AtsTarget(
                platform="lever",
                board=company,
                job_id=job_id,
                api_url=f"https://{api_host}/v0/postings/{company}/{job_id}?mode=json",
                source_url=url,
            )
        return None

    # Ashby: jobs.ashbyhq.com/{board}/{id} (optional /application)
    if host == "jobs.ashbyhq.com":
        if len(segments) >= 2 and segments[1] != "application":
            board, job_id = segments[0], segments[1]
            return AtsTarget(
                platform="ashby",
                board=board,
                job_id=job_id,
                api_url=f"https://api.ashbyhq.com/posting-api/job-board/{board}",
                source_url=url,
            )
        return None

    # Workable: apply.workable.com/{account}/j/{shortcode}
    if host == "apply.workable.com":
        if len(segments) >= 3 and segments[1] == "j":
            account, shortcode = segments[0], segments[2]
            return AtsTarget(
                platform="workable",
                board=account,
                job_id=shortcode,
                api_url=f"https://apply.workable.com/api/v1/widget/accounts/{account}?details=true",
                source_url=url,
            )
        return None

    return None


def _default_fetch_json(api_url: str) -> tuple[int, Any, str]:
    """GET JSON via robots_check.gate + fetch_page.fetch_with_curl (SSRF/proxy safe)."""
    current = api_url
    for redirects in range(MAX_API_REDIRECTS + 1):
        rc, message = gate(current)
        if rc != 0:
            return 0, None, f"robots.txt menolak endpoint API: {message}"
        fd, tmp_name = tempfile.mkstemp(prefix=".ats_api_", suffix=".json")
        os.close(fd)
        body_path = Path(tmp_name)
        try:
            code, location = fetch_page.fetch_with_curl(current, body_path, fetch_page.TIMEOUT_SECONDS)
            if code in (301, 302, 303, 307, 308) and location:
                if redirects == MAX_API_REDIRECTS:
                    return code, None, "terlalu banyak redirect pada endpoint API"
                current = urljoin(current, location)
                continue
            if code != 200:
                return code, None, f"HTTP {code} dari endpoint API"
            raw = body_path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            return 0, None, f"gagal mengambil endpoint API: {type(exc).__name__}"
        finally:
            body_path.unlink(missing_ok=True)
        try:
            return 200, json.loads(raw), ""
        except json.JSONDecodeError as exc:
            return 200, None, f"respons API bukan JSON valid: {exc}"
    return 0, None, "gagal mengikuti redirect endpoint API"


def _parse_greenhouse(target: AtsTarget, data: Any) -> AtsResult:
    if not isinstance(data, dict) or not _opt_str(data.get("title")):
        return AtsResult(False, target.platform, target.api_url, fallback_reason="bentuk respons Greenhouse tidak dikenal")
    content = data.get("content")
    if not isinstance(content, str) or not content.strip():
        return AtsResult(False, target.platform, target.api_url, fallback_reason="konten deskripsi Greenhouse kosong")
    loc_obj = data.get("location")
    location = _opt_str(loc_obj.get("name")) if isinstance(loc_obj, dict) else None
    description_html = html.unescape(content)
    return AtsResult(
        ok=True,
        platform=target.platform,
        api_url=target.api_url,
        title=_opt_str(data.get("title")),
        company=_opt_str(data.get("company_name")),
        location=location,
        posted_date=_iso_date(data.get("first_published") or data.get("updated_at")),
        employment_type=None,
        canonical_url=_opt_str(data.get("absolute_url")) or target.source_url,
        description_html=description_html,
    )


def _parse_lever(target: AtsTarget, data: Any) -> AtsResult:
    if not isinstance(data, dict) or not _opt_str(data.get("text")):
        return AtsResult(False, target.platform, target.api_url, fallback_reason="bentuk respons Lever tidak dikenal")
    categories = data.get("categories")
    if not isinstance(categories, dict):
        categories = {}
    location = _opt_str(categories.get("location"))
    if not location and isinstance(categories.get("allLocations"), list):
        locs = [str(item).strip() for item in categories["allLocations"] if isinstance(item, str) and item.strip()]
        location = ", ".join(locs) if locs else None

    parts: list[str] = []
    if isinstance(data.get("description"), str) and data["description"].strip():
        parts.append(data["description"].strip())
    if isinstance(data.get("lists"), list):
        for section in data["lists"]:
            if not isinstance(section, dict):
                continue
            heading = _opt_str(section.get("text"))
            content = _opt_str(section.get("content"))
            if heading:
                parts.append(f"<h3>{html.escape(heading)}</h3>")
            if content:
                parts.append(content)
    if isinstance(data.get("additional"), str) and data["additional"].strip():
        parts.append(data["additional"].strip())
    description_html = "\n".join(parts) if parts else (_opt_str(data.get("descriptionPlain")) or "")
    if not description_html:
        return AtsResult(False, target.platform, target.api_url, fallback_reason="deskripsi Lever kosong")

    return AtsResult(
        ok=True,
        platform=target.platform,
        api_url=target.api_url,
        title=_opt_str(data.get("text")),
        company=None,
        location=location,
        posted_date=_epoch_ms_to_date(data.get("createdAt")),
        employment_type=fetch_page.normalize_employment_type(categories.get("commitment")),
        canonical_url=_opt_str(data.get("hostedUrl")) or target.source_url,
        description_html=description_html,
    )


def _parse_ashby(target: AtsTarget, data: Any) -> AtsResult:
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        return AtsResult(False, target.platform, target.api_url, fallback_reason="bentuk respons Ashby tidak dikenal")
    match = next(
        (item for item in data["jobs"] if isinstance(item, dict) and str(item.get("id") or "") == target.job_id),
        None,
    )
    if match is None:
        return AtsResult(False, target.platform, target.api_url, fallback_reason=f"job id {target.job_id!r} tidak ditemukan di board Ashby")
    if not _opt_str(match.get("title")):
        return AtsResult(False, target.platform, target.api_url, fallback_reason="item Ashby tanpa title")
    description_html = _opt_str(match.get("descriptionHtml")) or _opt_str(match.get("descriptionPlain")) or ""
    if not description_html:
        return AtsResult(False, target.platform, target.api_url, fallback_reason="deskripsi Ashby kosong")
    return AtsResult(
        ok=True,
        platform=target.platform,
        api_url=target.api_url,
        title=_opt_str(match.get("title")),
        company=None,
        location=_opt_str(match.get("location")),
        posted_date=_iso_date(match.get("publishedAt")),
        employment_type=fetch_page.normalize_employment_type(match.get("employmentType")),
        canonical_url=_opt_str(match.get("jobUrl")) or target.source_url,
        description_html=description_html,
    )


def _workable_location(job: dict[str, Any]) -> str | None:
    loc = job.get("location")
    if isinstance(loc, str) and loc.strip():
        return loc.strip()
    if isinstance(loc, dict):
        parts = [
            _opt_str(loc.get(key))
            for key in ("city", "region", "country")
        ]
        cleaned = [p for p in parts if p]
        if cleaned:
            return ", ".join(cleaned)
    top_parts = [_opt_str(job.get(key)) for key in ("city", "state", "country")]
    cleaned_top = [p for p in top_parts if p]
    return ", ".join(cleaned_top) if cleaned_top else None


def _parse_workable(target: AtsTarget, data: Any) -> AtsResult:
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        return AtsResult(False, target.platform, target.api_url, fallback_reason="bentuk respons Workable tidak dikenal")
    match = next(
        (
            item
            for item in data["jobs"]
            if isinstance(item, dict) and str(item.get("shortcode") or "") == target.job_id
        ),
        None,
    )
    if match is None:
        return AtsResult(False, target.platform, target.api_url, fallback_reason=f"shortcode {target.job_id!r} tidak ditemukan di Workable")
    title = _opt_str(match.get("title")) or _opt_str(match.get("full_title"))
    if not title:
        return AtsResult(False, target.platform, target.api_url, fallback_reason="item Workable tanpa title")
    description_html = _opt_str(match.get("description")) or ""
    if not description_html:
        return AtsResult(False, target.platform, target.api_url, fallback_reason="deskripsi Workable kosong")
    return AtsResult(
        ok=True,
        platform=target.platform,
        api_url=target.api_url,
        title=title,
        company=_opt_str(data.get("name")),
        location=_workable_location(match),
        posted_date=_iso_date(match.get("published_on")),
        employment_type=fetch_page.normalize_employment_type(match.get("employment_type")),
        canonical_url=_opt_str(match.get("url")) or _opt_str(match.get("shortlink")) or target.source_url,
        description_html=description_html,
    )


_PARSERS = {
    "greenhouse": _parse_greenhouse,
    "lever": _parse_lever,
    "ashby": _parse_ashby,
    "workable": _parse_workable,
}


def fetch_ats_posting(
    url: str,
    *,
    fetcher: Callable[[str], tuple[int, Any, str]] | None = None,
) -> AtsResult | None:
    """Attempt to fetch and normalize a posting from a public ATS JSON API.

    Returns ``None`` when *url* does not match a supported ATS pattern.
    Returns ``AtsResult(ok=False, ...)`` when the API fails or has an unknown
    shape, so callers can fall back to the normal escalation ladder.
    """
    target = match_ats_url(url)
    if target is None:
        return None
    fetch_fn = fetcher or _default_fetch_json
    code, data, err = fetch_fn(target.api_url)
    if err or code != 200:
        return AtsResult(
            ok=False,
            platform=target.platform,
            api_url=target.api_url,
            fallback_reason=err or f"HTTP {code}",
        )
    parser = _PARSERS[target.platform]
    return parser(target, data)


def main(argv: list[str] | None = None) -> int:
    fetch_page._force_utf8_output()
    if argv is None:
        argv = sys.argv[1:]
    if len(argv) != 1:
        print("usage: python3 tools/ats_api.py <posting-url>", file=sys.stderr)
        return 2
    res = fetch_ats_posting(argv[0])
    if res is None:
        print("ats_api: unsupported URL pattern", file=sys.stderr)
        return 1
    if not res.ok:
        print(f"ats_api: fallback ({res.fallback_reason})", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "source": res.source,
                "platform": res.platform,
                "api_url": res.api_url,
                "title": res.title,
                "company": res.company,
                "location": res.location,
                "posted_date": res.posted_date,
                "employment_type": res.employment_type,
                "canonical_url": res.canonical_url,
                "description_html": res.description_html,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
