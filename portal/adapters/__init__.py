"""Multi-portal adapter contract, implementations, dedup, and plan-aware orchestration."""

from .base import (
    STATUS_BLOCKED_ROBOTS,
    STATUS_DISABLED,
    STATUS_ERROR,
    STATUS_EXPIRED,
    STATUS_MANUAL,
    STATUS_OK,
    JobDetail,
    PortalAdapter,
    RawCapture,
    SearchHit,
    SearchResponse,
)
from .dedup import canonical_job_key, dedupe_cross_portal, fuzzy_job_match, normalize_url
from .http_client import (
    HttpResponse,
    PerAdapterRateLimiter,
    PoliteHttpClient,
    detect_manual_gate,
    parse_retry_after,
)
from .linkedin_public import LINKEDIN_TOS_WARNING, LinkedInPublicAdapter
from .registry import (
    adapter_catalog,
    adapters_for_plan,
    build_default_adapters,
    run_multi_portal_scrape,
    store_raw_capture,
)
from .remotive import REMOTIVE_TOS_NOTICE, RemotiveAdapter
from .serp_dork import SerpDorkAdapter

__all__ = [
    "HttpResponse",
    "JobDetail",
    "LINKEDIN_TOS_WARNING",
    "LinkedInPublicAdapter",
    "PerAdapterRateLimiter",
    "PoliteHttpClient",
    "PortalAdapter",
    "REMOTIVE_TOS_NOTICE",
    "RawCapture",
    "RemotiveAdapter",
    "STATUS_BLOCKED_ROBOTS",
    "STATUS_DISABLED",
    "STATUS_ERROR",
    "STATUS_EXPIRED",
    "STATUS_MANUAL",
    "STATUS_OK",
    "SearchHit",
    "SearchResponse",
    "SerpDorkAdapter",
    "adapter_catalog",
    "adapters_for_plan",
    "build_default_adapters",
    "canonical_job_key",
    "dedupe_cross_portal",
    "detect_manual_gate",
    "fuzzy_job_match",
    "normalize_url",
    "parse_retry_after",
    "run_multi_portal_scrape",
    "store_raw_capture",
]
