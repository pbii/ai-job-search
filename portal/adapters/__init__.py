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
    SyncAdapter,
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
from .notion import (
    DUMMY_DATABASES,
    DUMMY_NOTION_CONFIG,
    DUMMY_NOTION_DATABASE_ID,
    DUMMY_NOTION_TOKEN,
    DummyNotionProvider,
    NotionAdapter,
    NotionProvider,
)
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
    "DUMMY_DATABASES",
    "DUMMY_NOTION_CONFIG",
    "DUMMY_NOTION_DATABASE_ID",
    "DUMMY_NOTION_TOKEN",
    "DummyNotionProvider",
    "HttpResponse",
    "JobDetail",
    "LINKEDIN_TOS_WARNING",
    "LinkedInPublicAdapter",
    "NotionAdapter",
    "NotionProvider",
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
    "SyncAdapter",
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
