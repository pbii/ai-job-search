"""Unified portal adapter contract following community-portals conventions."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

STATUS_OK = "ok"
STATUS_MANUAL = "butuh_manual"
STATUS_BLOCKED_ROBOTS = "blocked_robots"
STATUS_DISABLED = "disabled"
STATUS_EXPIRED = "expired"
STATUS_ERROR = "error"

# Control chars (excluding tab/newline), zero-width/bidi/tag invisible chars.
_INVISIBLE_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f"
    r"\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\U000e0000-\U000e007f]"
)
_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def strip_invisible(value: Any) -> str:
    """Strip invisible/control characters from untrusted third-party text."""
    if value is None:
        return ""
    return _INVISIBLE_RE.sub("", str(value))


def opt_str(value: Any) -> str | None:
    """Return stripped visible string, or None when absent/blank."""
    cleaned = strip_invisible(value).strip()
    return cleaned or None


def normalize_date(value: Any) -> str | None:
    """Normalize a posting date to YYYY-MM-DD when parseable, else None."""
    cleaned = opt_str(value)
    if not cleaned:
        return None
    match = _ISO_DATE_PREFIX_RE.match(cleaned)
    if match:
        return match.group(1)
    return None


def normalize_employment_type(value: Any) -> str | None:
    """Map posting job type strings onto canonical values when explicit."""
    raw = (opt_str(value) or "").casefold().replace("-", "_").replace(" ", "_")
    if not raw:
        return None
    if raw in {"full_time", "fulltime", "permanent"} or "full_time" in raw:
        return "full_time"
    if raw in {"part_time", "parttime"} or "part_time" in raw:
        return "part_time"
    if "contract" in raw or "fixed_term" in raw or "temporary" in raw:
        return "contract"
    if "freelance" in raw:
        return "freelance"
    return None


@dataclass
class RawCapture:
    """Raw capture persisted for traceability & offline auditing."""

    url: str
    canonical_url: str
    raw_html: str
    raw_text: str
    found_at: str
    portal: str
    source: str
    query: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "canonical_url": self.canonical_url,
            "raw_html": self.raw_html,
            "raw_text": self.raw_text,
            "found_at": self.found_at,
            "portal": self.portal,
            "source": self.source,
            "query": self.query,
        }


@dataclass
class SearchHit:
    """One search result conforming to the community-portals JSON schema."""

    id: str | None
    title: str | None
    company: str | None
    location: str | None
    date: str | None
    url: str | None
    portal: str
    source: str
    query: str = ""
    found_at: str = ""
    employment_type: str | None = None
    status: str = STATUS_OK
    manual_reason: str | None = None
    also_found_on: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.id = opt_str(self.id)
        self.title = opt_str(self.title)
        self.company = opt_str(self.company)
        self.location = opt_str(self.location)
        self.date = normalize_date(self.date)
        self.url = opt_str(self.url)
        self.portal = str(self.portal or "").strip()
        self.source = str(self.source or self.portal).strip()
        self.query = strip_invisible(self.query).strip()
        self.found_at = str(self.found_at or utc_now_iso())
        self.employment_type = normalize_employment_type(self.employment_type)
        self.manual_reason = opt_str(self.manual_reason)

    def to_dict(self) -> dict[str, Any]:
        # Community-portals contract: missing scalar values are explicit None (null), never omitted.
        return {
            "id": self.id,
            "title": self.title,
            "company": self.company,
            "location": self.location,
            "date": self.date,
            "url": self.url,
            "portal": self.portal,
            "source": self.source,
            "query": self.query,
            "found_at": self.found_at,
            "employment_type": self.employment_type,
            "status": self.status,
            "manual_reason": self.manual_reason,
            "also_found_on": list(self.also_found_on),
            "raw": dict(self.raw),
        }


@dataclass
class SearchResponse:
    """Unified search output: {meta: {count, page, ...}, results: [...]}."""

    meta: dict[str, Any]
    results: list[SearchHit] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        meta_out = dict(self.meta)
        meta_out.setdefault("count", len(self.results))
        meta_out.setdefault("page", 1)
        return {
            "meta": meta_out,
            "results": [hit.to_dict() for hit in self.results],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


@dataclass
class JobDetail:
    """Unified full-posting detail output conforming to community-portals contract."""

    id: str | None
    url: str
    canonical_url: str
    title: str | None
    company: str | None
    location: str | None
    date: str | None
    portal: str
    source: str
    query: str = ""
    employment_type: str | None = None
    deadline: str | None = None
    description_html: str = ""
    description_text: str = ""
    raw_html: str = ""
    raw_text: str = ""
    found_at: str = ""
    fetched_at: str = ""
    status: str = STATUS_OK
    is_active: bool | None = True
    manual_reason: str | None = None
    tos_notice: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.id = opt_str(self.id)
        self.title = opt_str(self.title)
        self.company = opt_str(self.company)
        self.location = opt_str(self.location)
        self.date = normalize_date(self.date)
        self.deadline = normalize_date(self.deadline)
        self.employment_type = normalize_employment_type(self.employment_type)
        now_iso = utc_now_iso()
        if not self.found_at:
            self.found_at = now_iso
        if not self.fetched_at:
            self.fetched_at = now_iso
        self.description_text = strip_invisible(self.description_text).strip()
        self.raw_text = strip_invisible(self.raw_text or self.description_text).strip()
        self.manual_reason = opt_str(self.manual_reason)

    def to_raw_capture(self) -> RawCapture:
        return RawCapture(
            url=self.url,
            canonical_url=self.canonical_url or self.url,
            raw_html=self.raw_html or self.description_html,
            raw_text=self.raw_text or self.description_text,
            found_at=self.found_at,
            portal=self.portal,
            source=self.source,
            query=self.query,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "url": self.url,
            "canonical_url": self.canonical_url,
            "title": self.title,
            "company": self.company,
            "location": self.location,
            "date": self.date,
            "employment_type": self.employment_type,
            "deadline": self.deadline,
            "description_html": self.description_html,
            "description_text": self.description_text,
            "raw_html": self.raw_html,
            "raw_text": self.raw_text,
            "found_at": self.found_at,
            "fetched_at": self.fetched_at,
            "portal": self.portal,
            "source": self.source,
            "query": self.query,
            "status": self.status,
            "is_active": self.is_active,
            "manual_reason": self.manual_reason,
            "tos_notice": self.tos_notice,
            "raw": dict(self.raw),
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


class PortalAdapter(ABC):
    """Single contract implemented by all job-portal adapters."""

    name: str = ""
    display_name: str = ""
    adapter_tier: int = 1
    source_type: str = "api"
    tos_notice: str = ""

    def __init__(
        self,
        *,
        enabled: bool = True,
        disabled_reason: str | None = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.disabled_reason = opt_str(disabled_reason)

    def disable(self, reason: str) -> None:
        self.enabled = False
        self.disabled_reason = opt_str(reason) or "Adapter dinonaktifkan."

    def enable(self) -> None:
        self.enabled = True
        self.disabled_reason = None

    def metadata(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "display_name": self.display_name,
            "tier": int(self.adapter_tier),
            "source_type": self.source_type,
            "enabled": self.enabled,
            "disabled_reason": self.disabled_reason,
            "tos_notice": self.tos_notice,
        }

    def _disabled_search_response(self, query: str, *, page: int = 1) -> SearchResponse:
        reason = self.disabled_reason or f"Adapter {self.name} sedang nonaktif."
        return SearchResponse(
            meta={
                "count": 0,
                "page": max(1, int(page)),
                "portal": self.name,
                "source": self.name,
                "status": STATUS_DISABLED,
                "enabled": False,
                "query": query,
                "warning": reason,
                "manual_reason": None,
                "tos_notice": self.tos_notice,
                "error": None,
            },
            results=[],
        )

    def _disabled_detail(self, url_or_id: str, *, query: str = "") -> JobDetail:
        reason = self.disabled_reason or f"Adapter {self.name} sedang nonaktif."
        return JobDetail(
            id=None,
            url=str(url_or_id or ""),
            canonical_url=str(url_or_id or ""),
            title=None,
            company=None,
            location=None,
            date=None,
            portal=self.name,
            source=self.name,
            query=query,
            status=STATUS_DISABLED,
            is_active=None,
            manual_reason=reason,
            tos_notice=self.tos_notice,
        )

    @abstractmethod
    def search(
        self,
        query: str,
        *,
        location: str = "",
        jobage_days: int = 14,
        page: int = 1,
        limit: int = 20,
    ) -> SearchResponse:
        """Search job listings on this portal."""

    @abstractmethod
    def detail(self, url_or_id: str, *, query: str = "") -> JobDetail:
        """Fetch full posting detail for a hit URL or portal job ID."""


class SyncAdapter(PortalAdapter):
    """Contract extending PortalAdapter for external workspace/database adapters."""

    @abstractmethod
    def connect(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Establish a user-scoped integration connection."""

    @abstractmethod
    def disconnect(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Disconnect a user-scoped integration connection."""

    @abstractmethod
    def status(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Return current user-scoped connection status."""

    @abstractmethod
    def list_databases(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        """List accessible databases for the connected workspace."""
