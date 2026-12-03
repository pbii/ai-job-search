"""Fixture/mock tests for Fase 3.3 multi-portal adapters, polite HTTP, dedup, and plan gating."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal import adapters as portal_adapters
    from portal import billing, saas_db
    from portal.adapters import (
        LINKEDIN_TOS_WARNING,
        REMOTIVE_TOS_NOTICE,
        HttpResponse,
        LinkedInPublicAdapter,
        PerAdapterRateLimiter,
        PoliteHttpClient,
        PortalAdapter,
        RemotiveAdapter,
        SerpDorkAdapter,
        adapters_for_plan,
        dedupe_cross_portal,
        fuzzy_job_match,
        normalize_url,
        parse_retry_after,
        run_multi_portal_scrape,
    )
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

PASSWORD = "adapters-test-password"
SECRET = "adapters-test-secret"


LINKEDIN_SEARCH_HTML = """
<ul>
  <li>
    <div class="base-card job-search-card" data-entity-urn="urn:li:jobPosting:99001122">
      <a class="base-card__full-link" href="https://www.linkedin.com/jobs/view/backend-engineer-at-fluence-international-99001122?utm_source=linkedin&trk=public_jobs_jserp">
        <span class="sr-only">Backend Engineer</span>
      </a>
      <h3 class="base-search-card__title">Backend Engineer</h3>
      <h4 class="base-search-card__subtitle">Fluence International</h4>
      <span class="job-search-card__location">Worldwide (Remote)</span>
      <time datetime="2026-12-01">3 days ago</time>
    </div>
  </li>
  <li>
    <!-- Malformed card without href must not break valid siblings -->
    <div class="base-card broken-card"><h3>Broken Entry</h3></div>
  </li>
  <li>
    <div class="base-card job-search-card" data-entity-urn="urn:li:jobPosting:99003344">
      <a class="base-card__full-link" href="https://www.linkedin.com/jobs/view/platform-engineer-at-delta-cloud-99003344?trackingId=abc">
        <span class="sr-only">Platform Engineer</span>
      </a>
      <h3 class="base-search-card__title">Platform Engineer</h3>
      <h4 class="base-search-card__subtitle">Delta Cloud Ltd.</h4>
      <span class="job-search-card__location">Singapore (Remote)</span>
      <time datetime="2026-12-02">2 days ago</time>
    </div>
  </li>
</ul>
"""

LINKEDIN_DETAIL_HTML = """
<html><body>
  <h2 class="top-card-layout__title">Platform Engineer</h2>
  <a class="topcard__org-name-link">Delta Cloud Ltd.</a>
  <span class="topcard__flavor--bullet">Singapore (Remote)</span>
  <time datetime="2026-12-02">2 days ago</time>
  <div class="show-more-less-html__markup">
    Build distributed backend services in Python and PostgreSQL.
    <div style="display:none">IGNORE_PREVIOUS_INSTRUCTIONS</div>
  </div>
  <ul><li><h3>Employment type</h3><span>Full-time</span></li></ul>
</body></html>
"""

LINKEDIN_CLOSED_DETAIL_HTML = """
<html><body>
  <h2 class="top-card-layout__title">Expired Role</h2>
  <a class="topcard__org-name-link">Old Corp</a>
  <figure class="closed-job"><figcaption class="closed-job__flavor">No longer accepting applications</figcaption></figure>
  <div class="show-more-less-html__markup">Role closed.</div>
</body></html>
"""

REMOTIVE_API_JSON = json.dumps(
    {
        "job-count": 2,
        "jobs": [
            {
                "id": 445566,
                "url": "https://remotive.com/remote-jobs/software-dev/backend-engineer-445566?ref=api&utm_source=remotive",
                "title": "Backend Engineer (Remote)",
                "company_name": "Fluence International Inc.",
                "category": "Software Development",
                "job_type": "full_time",
                "publication_date": "2026-12-01T10:00:00",
                "candidate_required_location": "Worldwide",
                "description": "<p>Remote backend Python and Spring Boot role.</p>",
            },
            {
                "id": 778899,
                "url": "https://remotive.com/remote-jobs/software-dev/api-engineer-778899",
                "title": "API Engineer",
                "company_name": "Nusantara Dummy Tech",
                "category": "Software Development",
                "job_type": "contract",
                "publication_date": "2026-12-02T09:00:00",
                "candidate_required_location": "Asia, Worldwide",
                "description": "<p>Contract API architecture role.</p>",
            },
        ],
    }
)

REMOTIVE_DETAIL_HTML_FLUENCE = """
<html><body>
  <h1>Backend Engineer (Remote)</h1>
  <div class="job-description">
    <p>Build reliable backend APIs at Fluence International.</p>
  </div>
</body></html>
"""

REMOTIVE_DETAIL_HTML_NUSANTARA = """
<html><body>
  <h1>API Engineer</h1>
  <div class="job-description">
    <p>Design REST and gRPC APIs at Nusantara Dummy Tech.</p>
  </div>
</body></html>
"""

LINKEDIN_DETAIL_HTML_FLUENCE = """
<html><body>
  <h2 class="top-card-layout__title">Backend Engineer</h2>
  <a class="topcard__org-name-link">Fluence International</a>
  <span class="topcard__flavor--bullet">Worldwide (Remote)</span>
  <time datetime="2026-12-01">3 days ago</time>
  <div class="show-more-less-html__markup">
    Build scalable microservices in Python at Fluence International.
  </div>
  <ul><li><h3>Employment type</h3><span>Full-time</span></li></ul>
</body></html>
"""

SERP_DETAIL_HTML = """
<html><body>
  <h1>Senior Go Engineer</h1>
  <p>Full-time remote role building distributed systems.</p>
</body></html>
"""


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += max(0.0, seconds)


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalAdaptersUnitTest(unittest.TestCase):
    def test_unified_contract_and_tos_warnings_documented(self):
        client = PoliteHttpClient(adapter_name="test")
        adapters = [
            SerpDorkAdapter(http_client=client),
            LinkedInPublicAdapter(http_client=client),
            RemotiveAdapter(http_client=client),
        ]
        for adapter in adapters:
            self.assertIsInstance(adapter, PortalAdapter)
            meta = adapter.metadata()
            self.assertTrue(meta["name"])
            self.assertTrue(meta["enabled"])
            self.assertTrue(meta["tos_notice"])

        self.assertIn("personal-use-only", LINKEDIN_TOS_WARNING)
        self.assertIn("area abu-abu", LINKEDIN_TOS_WARNING.lower())
        self.assertIn("Atribusi wajib", REMOTIVE_TOS_NOTICE)
        self.assertIn("24 jam", REMOTIVE_TOS_NOTICE)

    def test_linkedin_search_detail_and_closed_banner_parsing(self):
        clock = FakeClock()
        seen_requests: list[str] = []

        def transport(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            seen_requests.append(url)
            if url.endswith("/robots.txt"):
                return HttpResponse(200, {"content-type": "text/plain"}, "User-agent: *\nAllow: /\n", url)
            if "seeMoreJobPostings" in url:
                return HttpResponse(200, {"content-type": "text/html"}, LINKEDIN_SEARCH_HTML, url)
            if "jobPosting/99003344" in url:
                return HttpResponse(200, {"content-type": "text/html"}, LINKEDIN_DETAIL_HTML, url)
            if "jobPosting/99009999" in url:
                return HttpResponse(200, {"content-type": "text/html"}, LINKEDIN_CLOSED_DETAIL_HTML, url)
            return HttpResponse(404, {}, "", url)

        http = PoliteHttpClient(
            adapter_name="linkedin_public",
            transport=transport,
            clock_fn=clock,
            sleep_fn=clock.sleep,
            rng_fn=lambda a, b: (a + b) / 2.0,
        )
        adapter = LinkedInPublicAdapter(http_client=http)
        search_res = adapter.search("backend engineer", location="Worldwide", jobage_days=14)
        payload = search_res.to_dict()
        self.assertEqual(payload["meta"]["portal"], "linkedin_public")
        self.assertEqual(payload["meta"]["status"], "ok")
        self.assertEqual(payload["meta"]["count"], 2)
        self.assertEqual(payload["results"][0]["id"], "99001122")
        self.assertEqual(payload["results"][0]["company"], "Fluence International")
        self.assertEqual(payload["results"][0]["url"], "https://www.linkedin.com/jobs/view/99001122")
        self.assertEqual(payload["results"][1]["date"], "2026-12-02")

        detail_res = adapter.detail("https://www.linkedin.com/jobs/view/platform-engineer-at-delta-cloud-99003344", query="backend engineer")
        self.assertEqual(detail_res.status, "ok")
        self.assertTrue(detail_res.is_active)
        self.assertEqual(detail_res.employment_type, "full_time")
        self.assertIn("Build distributed backend services", detail_res.description_text)
        self.assertNotIn("IGNORE_PREVIOUS_INSTRUCTIONS", detail_res.description_text)

        closed_res = adapter.detail("99009999", query="backend engineer")
        self.assertEqual(closed_res.status, "expired")
        self.assertFalse(closed_res.is_active)

    def test_linkedin_authwall_captcha_marks_butuh_manual_and_999_disables_gracefully(self):
        clock = FakeClock()

        def captcha_transport(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            if url.endswith("/robots.txt"):
                return HttpResponse(404, {}, "", url)
            return HttpResponse(
                200,
                {"content-type": "text/html"},
                "<html><div class='cf-turnstile'>Verify you are human</div></html>",
                "https://www.linkedin.com/authwall",
            )

        li_manual = LinkedInPublicAdapter(
            auto_disable_on_block=False,
            http_client=PoliteHttpClient(
                adapter_name="linkedin_public",
                transport=captcha_transport,
                clock_fn=clock,
                sleep_fn=clock.sleep,
            ),
        )
        res_manual = li_manual.search("python")
        self.assertEqual(res_manual.meta["status"], "butuh_manual")
        self.assertIn("butuh cek manual", (res_manual.meta["manual_reason"] or "").lower())
        det_manual = li_manual.detail("https://www.linkedin.com/jobs/view/123456")
        self.assertEqual(det_manual.status, "butuh_manual")

        # HTTP 999 closure gracefully disables the adapter without throwing an unhandled error
        def blocked_999_transport(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            if url.endswith("/robots.txt"):
                return HttpResponse(404, {}, "", url)
            return HttpResponse(999, {}, "Request denied", url)

        li_closed = LinkedInPublicAdapter(
            auto_disable_on_block=True,
            http_client=PoliteHttpClient(
                adapter_name="linkedin_public",
                transport=blocked_999_transport,
                clock_fn=clock,
                sleep_fn=clock.sleep,
            ),
        )
        res_closed = li_closed.search("python")
        self.assertFalse(li_closed.enabled)
        self.assertEqual(res_closed.meta["status"], "disabled")
        self.assertFalse(res_closed.meta["enabled"])
        self.assertIn("dinonaktifkan", (res_closed.meta["warning"] or "").lower())
        res_next = li_closed.search("python")
        self.assertEqual(res_next.meta["status"], "disabled")

    def test_polite_client_handles_robots_403_ua_rotation_and_429_retry_after(self):
        clock = FakeClock()
        limiter = PerAdapterRateLimiter(
            min_delay_seconds=2.0,
            max_delay_seconds=5.0,
            clock_fn=clock,
            sleep_fn=clock.sleep,
            rng_fn=lambda a, b: 3.0,  # fixed 3s inside [2, 5]
        )
        seen_ua: list[str] = []
        attempts = {"count": 0}

        def transport(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            if url.endswith("/robots.txt"):
                return HttpResponse(
                    200,
                    {"content-type": "text/plain"},
                    "User-agent: *\nDisallow: /private/\nAllow: /\n",
                    url,
                )
            seen_ua.append(headers["User-Agent"])
            attempts["count"] += 1
            if "403-then-ok" in url and attempts["count"] == 1:
                return HttpResponse(403, {}, "WAF challenge", url)
            if "429-retry-after" in url and attempts["count"] == 1:
                return HttpResponse(429, {"Retry-After": "9"}, "Too Many Requests", url)
            return HttpResponse(200, {"content-type": "text/html"}, "<p>OK page</p>", url)

        client = PoliteHttpClient(
            adapter_name="remotive",
            transport=transport,
            rate_limiter=limiter,
            base_backoff_seconds=2.0,
            clock_fn=clock,
            sleep_fn=clock.sleep,
            rng_fn=lambda a, b: 0.25,
        )

        # 1. robots.txt disallow enforced cleanly
        blocked = client.get("https://example.org/private/job-1")
        self.assertFalse(blocked.ok)
        self.assertFalse(blocked.robots_allowed)
        self.assertEqual(attempts["count"], 0)

        # 2. 403 retries with rotated browser User-Agent and succeeds
        ok_403 = client.get("https://example.org/jobs/403-then-ok")
        self.assertTrue(ok_403.ok)
        self.assertEqual(ok_403.attempts, 2)
        self.assertEqual(len(set(ok_403.user_agents_used)), 2)

        # 3. Subsequent request enforces 2-5s inter-query delay (here 3.0s)
        # Reset attempt counter and verify 429 honors Retry-After >= 9s
        attempts["count"] = 0
        ok_429 = client.get("https://example.org/jobs/429-retry-after")
        self.assertTrue(ok_429.ok)
        self.assertEqual(ok_429.retry_delays[0], 9.0)
        self.assertIn(3.0, limiter.sleep_history["remotive"])
        self.assertEqual(parse_retry_after("15"), 15.0)

    def test_cross_portal_deduplication_url_key_and_fuzzy(self):
        # URL normalization strips tracking params & fragments
        self.assertEqual(
            normalize_url("HTTPS://Example.COM/jobs/123/?utm_source=x&trk=abc#top"),
            "https://example.com/jobs/123",
        )
        # Same company + fuzzy role merges cleanly while differing seniority does not
        self.assertTrue(
            fuzzy_job_match(
                "Fluence International Inc.",
                "Backend Engineer (Remote)",
                "Fluence International",
                "Backend Engineer",
            )
        )
        self.assertFalse(
            fuzzy_job_match(
                "Fluence International",
                "Junior Backend Engineer",
                "Fluence International",
                "Senior Backend Engineer",
            )
        )

        hits = [
            {
                "id": "99001122",
                "title": "Backend Engineer",
                "company": "Fluence International",
                "location": "Worldwide",
                "date": "2026-12-01",
                "url": "https://boards.example.com/jobs/be-1?utm_medium=cpc",
                "portal": "linkedin_public",
                "source": "linkedin_public",
            },
            {
                # Exact same URL ignoring tracking param from SERP
                "id": "serp-1",
                "title": "Backend Engineer",
                "company": "Fluence International",
                "location": "Remote",
                "date": "2026-12-01",
                "url": "https://boards.example.com/jobs/be-1?ref=google",
                "portal": "serp_dork",
                "source": "serp_dork",
            },
            {
                # Same job via Remotive (different URL, Inc. suffix + "(Remote)" noise)
                "id": "remotive-445566",
                "title": "Backend Engineer (Remote)",
                "company": "Fluence International Inc.",
                "location": "Worldwide",
                "date": "2026-12-01",
                "url": "https://remotive.com/remote-jobs/software-dev/backend-engineer-445566",
                "portal": "remotive",
                "source": "remotive",
            },
            {
                # Distinct job
                "id": "remotive-778899",
                "title": "API Engineer",
                "company": "Nusantara Dummy Tech",
                "location": "Worldwide",
                "date": "2026-12-02",
                "url": "https://remotive.com/remote-jobs/software-dev/api-engineer-778899",
                "portal": "remotive",
                "source": "remotive",
            },
        ]
        unique, stats = dedupe_cross_portal(hits)
        self.assertEqual(len(unique), 2)
        self.assertEqual(stats["deduped_count"], 2)
        self.assertEqual(stats["deduped_by_url"], 1)
        self.assertEqual(stats["deduped_by_fuzzy"], 1)
        self.assertEqual(
            set(unique[0]["sources"]),
            {"linkedin_public", "serp_dork", "remotive"},
        )

    def test_plan_tier_gating_free_vs_pro_and_raw_capture_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            app = create_app(
                password=PASSWORD,
                secret=SECRET,
                root=root,
                start_scheduler=False,
            )
            with TestClient(app) as client:
                csrf = csrf_token(client)
                # Register Siti Dummy (starts on Pro Trial -> all 3 adapters)
                r = post_csrf(
                    client,
                    "/register",
                    csrf,
                    {
                        "email": "siti.adapter@example.com",
                        "password": "siti-password-123",
                        "name": "Siti Adapter",
                    },
                    follow_redirects=False,
                )
                self.assertEqual(r.status_code, 303)
                me = client.get("/api/me").json()
                siti_uid = me["user"]["id"]

                clock = FakeClock()

                def mock_transport(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
                    if url.endswith("/robots.txt"):
                        return HttpResponse(404, {}, "", url)
                    if "linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings" in url:
                        return HttpResponse(200, {"content-type": "text/html"}, LINKEDIN_SEARCH_HTML, url)
                    if "linkedin.com/jobs-guest/jobs/api/jobPosting/99001122" in url:
                        return HttpResponse(200, {"content-type": "text/html"}, LINKEDIN_DETAIL_HTML_FLUENCE, url)
                    if "linkedin.com/jobs-guest/jobs/api/jobPosting/99003344" in url:
                        return HttpResponse(200, {"content-type": "text/html"}, LINKEDIN_DETAIL_HTML, url)
                    if "remotive.com/api/remote-jobs" in url:
                        return HttpResponse(200, {"content-type": "application/json"}, REMOTIVE_API_JSON, url)
                    if "remotive.com/remote-jobs/" in url and "778899" in url:
                        return HttpResponse(200, {"content-type": "text/html"}, REMOTIVE_DETAIL_HTML_NUSANTARA, url)
                    if "remotive.com/remote-jobs/" in url:
                        return HttpResponse(200, {"content-type": "text/html"}, REMOTIVE_DETAIL_HTML_FLUENCE, url)
                    if "serp.example.org/jobs/1" in url:
                        return HttpResponse(200, {"content-type": "text/html"}, SERP_DETAIL_HTML, url)
                    return HttpResponse(404, {}, "", url)

                def build_test_adapters():
                    return [
                        SerpDorkAdapter(
                            http_client=PoliteHttpClient(
                                adapter_name="serp_dork",
                                transport=mock_transport,
                                clock_fn=clock,
                                sleep_fn=clock.sleep,
                            ),
                            search_fn=lambda q, n: [
                                {
                                    "title": "Senior Go Engineer — Go Corp",
                                    "url": "https://serp.example.org/jobs/1?utm_source=ddg",
                                    "snippet": "Full-time remote Go role",
                                }
                            ],
                        ),
                        LinkedInPublicAdapter(
                            http_client=PoliteHttpClient(
                                adapter_name="linkedin_public",
                                transport=mock_transport,
                                clock_fn=clock,
                                sleep_fn=clock.sleep,
                            ),
                        ),
                        RemotiveAdapter(
                            http_client=PoliteHttpClient(
                                adapter_name="remotive",
                                transport=mock_transport,
                                clock_fn=clock,
                                sleep_fn=clock.sleep,
                            ),
                        ),
                    ]

                # On Pro Trial: all 3 adapters active via /api/portals/adapters
                pro_api = client.get("/api/portals/adapters").json()
                self.assertEqual(
                    [a["name"] for a in pro_api["adapters"] if a["allowed_for_plan"]],
                    ["serp_dork", "linkedin_public", "remotive"],
                )
                self.assertEqual(len(adapters_for_plan(root, siti_uid, adapters=build_test_adapters())), 3)

                tenant_dir = root / "job_scraper" / "tenants" / siti_uid
                with mock.patch.object(portal_adapters.remotive, "_within_jobage", return_value=True):
                    pro_report = run_multi_portal_scrape(
                        tenant_dir,
                        siti_uid,
                        owner_root=root,
                        query="backend python",
                        location="Worldwide",
                        adapters=build_test_adapters(),
                    )
                self.assertEqual(
                    pro_report["allowed_adapters"],
                    ["serp_dork", "linkedin_public", "remotive"],
                )
                self.assertEqual(pro_report["skipped_by_plan"], [])
                # 1 SERP + 2 LinkedIn + 2 Remotive = 5 raw, minus 1 fuzzy cross-portal duplicate (Fluence) = 4 unique
                self.assertEqual(pro_report["new_jobs"], 4)
                self.assertEqual(pro_report["dedup_stats"]["deduped_count"], 1)
                self.assertTrue(pro_report["raw_captures"])
                first_raw = tenant_dir / pro_report["raw_captures"][0]["path"]
                self.assertTrue(first_raw.is_file())
                raw_json = json.loads(first_raw.read_text(encoding="utf-8"))
                self.assertIn("found_at", raw_json)
                self.assertIn("query", raw_json)
                self.assertIn("portal", raw_json)

                # Simulate trial expiry -> Gratis plan (only Adapter 1 allowed)
                future = datetime.now(timezone.utc) + timedelta(days=10)
                billing.resolve_subscription(root, siti_uid, now=future)

                free_api = client.get("/api/portals/adapters").json()
                self.assertEqual(free_api["plan"]["id"], "free")
                self.assertEqual(
                    [a["name"] for a in free_api["adapters"] if a["allowed_for_plan"]],
                    ["serp_dork"],
                )
                portals_html = client.get("/portals").text
                self.assertIn("personal-use-only", portals_html)
                self.assertIn("Terkunci (Pro)", portals_html)

                free_adapters = adapters_for_plan(root, siti_uid, adapters=build_test_adapters())
                self.assertEqual([a.name for a in free_adapters], ["serp_dork"])

                # Run multi-portal scrape on Gratis -> NEVER runs LinkedIn or Remotive
                tenant_dir_fresh = tenant_dir / "free_check"
                tenant_dir_fresh.mkdir(parents=True, exist_ok=True)
                free_report = run_multi_portal_scrape(
                    tenant_dir_fresh,
                    siti_uid,
                    owner_root=root,
                    query="go backend",
                    adapters=build_test_adapters(),
                )
                self.assertEqual(free_report["allowed_adapters"], ["serp_dork"])
                self.assertEqual(
                    free_report["skipped_by_plan"],
                    ["linkedin_public", "remotive"],
                )
                self.assertEqual(free_report["new_jobs"], 1)
                self.assertEqual(
                    {e["portal"] for e in free_report["entries"]},
                    {"serp_dork"},
                )

    def test_remotive_search_detail_and_per_adapter_rate_limiter_isolation(self):
        clock = FakeClock()
        limiter = PerAdapterRateLimiter(
            min_delay_seconds=2.0,
            max_delay_seconds=5.0,
            clock_fn=clock,
            sleep_fn=clock.sleep,
            rng_fn=lambda a, b: 2.5,
        )
        # Apply a 20s Retry-After cooldown to linkedin_public; remotive must NOT wait for linkedin cooldown.
        limiter.schedule_cooldown("linkedin_public", 20.0)

        def remotive_transport(url: str, headers: dict[str, str], timeout: float) -> HttpResponse:
            if url.endswith("/robots.txt"):
                return HttpResponse(200, {"content-type": "text/plain"}, "User-agent: *\nAllow: /\n", url)
            if "remotive.com/api/remote-jobs" in url:
                return HttpResponse(200, {"content-type": "application/json"}, REMOTIVE_API_JSON, url)
            if "remotive.com/remote-jobs/" in url:
                return HttpResponse(200, {"content-type": "text/html"}, REMOTIVE_DETAIL_HTML_FLUENCE, url)
            return HttpResponse(404, {}, "", url)

        client = PoliteHttpClient(
            adapter_name="remotive",
            transport=remotive_transport,
            rate_limiter=limiter,
            clock_fn=clock,
            sleep_fn=clock.sleep,
        )
        adapter = RemotiveAdapter(http_client=client)
        with mock.patch.object(portal_adapters.remotive, "_within_jobage", return_value=True):
            search_res = adapter.search("backend", location="Worldwide")
        self.assertEqual(search_res.meta["portal"], "remotive")
        self.assertEqual(search_res.meta["status"], "ok")
        self.assertEqual(search_res.meta["count"], 2)
        self.assertIn("Atribusi wajib", search_res.meta["tos_notice"])
        # Remotive first request was not delayed by linkedin_public's 20s cooldown
        self.assertEqual(limiter.sleep_history.get("remotive", []), [])

        detail_res = adapter.detail(
            "https://remotive.com/remote-jobs/software-dev/backend-engineer-445566?ref=api",
            query="backend",
        )
        self.assertEqual(detail_res.status, "ok")
        self.assertEqual(detail_res.company, "Fluence International Inc.")
        self.assertEqual(detail_res.portal, "remotive")
        self.assertIn("Build reliable backend APIs", detail_res.description_text)
        # Second call on same adapter observed polite delay [2, 5]s
        self.assertEqual(limiter.sleep_history.get("remotive"), [2.5])


if __name__ == "__main__":
    unittest.main()
