import json
import re
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from fastapi.testclient import TestClient
    from portal import (
        approvals,
        billing,
        payment_gateway,
        saas_db,
        tenants,
    )
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    approvals = None  # type: ignore[assignment]
    billing = None  # type: ignore[assignment]
    payment_gateway = None  # type: ignore[assignment]
    saas_db = None  # type: ignore[assignment]
    tenants = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from jobsearch import tracker
from jobsearch.commands import AGENT_COMMANDS

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "billing-owner-password"
SECRET = "billing-test-secret"


def _make_billing_repo(tmp: str) -> tuple[Path, Path]:
    root = make_repo(tmp)
    for name, spec in AGENT_COMMANDS.items():
        path = root / spec.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"Follow the {name} workflow.", encoding="utf-8")
    profile_dir = root / ".claude" / "skills" / "job-application-assistant"
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "01-candidate-profile.md").write_text(
        "# Candidate Profile\n\n### Languages\n| Language | Level |\n|---|---|\n| English | Fluent |\n",
        encoding="utf-8",
    )
    config_path = root / "config.toml"
    config_path.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
    return root, config_path


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalBillingQuotaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root, self.config = _make_billing_repo(self.tmp.name)
        self.app = create_app(
            password=OWNER_PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )

    def _register_dummy_user(self, email: str, name: str) -> tuple[TestClient, str, str]:
        client = TestClient(self.app)
        self.addCleanup(client.close)
        token = csrf_token(client, "/register")
        res = post_csrf(
            client,
            "/register",
            token,
            {"name": name, "email": email, "password": "dummy-password-123"},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        uid = client.get("/api/me").json()["user"]["id"]
        return client, uid, csrf_token(client, "/billing")

    def test_plans_loaded_from_data_and_dummy_gateway_marked_clearly(self):
        plans = billing.load_plans()
        self.assertEqual(plans["free"]["name"], "Free")
        self.assertEqual(plans["free"]["monthly_applications_limit"], 5)
        self.assertEqual(plans["free"]["portal_sources_limit"], 1)
        self.assertEqual(plans["free"]["scrape_interval_hours"], 8)

        self.assertEqual(plans["pro"]["name"], "Pro")
        self.assertEqual(plans["pro"]["monthly_applications_limit"], 50)
        self.assertIsNone(plans["pro"]["portal_sources_limit"])
        self.assertEqual(plans["pro"]["scrape_interval_hours"], 2)
        self.assertEqual(plans["pro"]["trial_days"], 7)

        gw = payment_gateway.resolve_gateway()
        self.assertTrue(gw.is_dummy)
        self.assertEqual(gw.provider_name, "dummy")
        self.assertIn("not configured yet", gw.mode_notice)

    def test_new_user_starts_with_7_day_pro_trial_and_auto_downgrades_to_gratis(self):
        client, uid, _ = self._register_dummy_user("trial.user@example.test", "Trial Dummy")

        summary = client.get("/api/billing").json()
        self.assertEqual(summary["subscription"]["plan_id"], "pro")
        self.assertEqual(summary["subscription"]["status"], "trialing")
        self.assertEqual(summary["subscription"]["trial_days_left"], 7)
        self.assertEqual(summary["quota"]["applications_limit"], 50)
        self.assertEqual(summary["quota"]["scrape_interval_hours"], 2)
        self.assertTrue(summary["gateway"]["is_dummy"])
        self.assertEqual(summary["invoices"][0]["action"], "trial_start")

        # Dashboard omits #quota-summary strip; /billing displays Pro trial quota.
        dash = client.get("/dashboard").text
        self.assertNotIn('id="quota-summary"', dash)
        billing_trial = client.get("/billing").text
        self.assertIn("Current plan: Pro", billing_trial)
        self.assertIn("0/50", billing_trial)
        self.assertNotIn('data-card-submit="1"', billing_trial)
        plan_grid = re.search(
            r'<section class="section grid grid--2">(.*?)</section>', billing_trial, re.S
        )
        self.assertIsNotNone(plan_grid)
        self.assertNotIn("Schedule downgrade", plan_grid.group(1))

        # Advance clock past 7 days -> automatically drops to Gratis (free).
        future = datetime.now(timezone.utc) + timedelta(days=8)
        expired_summary = billing.get_billing_summary(self.root, uid, now=future)
        self.assertEqual(expired_summary["subscription"]["plan_id"], "free")
        self.assertEqual(expired_summary["subscription"]["status"], "active")
        self.assertEqual(expired_summary["quota"]["applications_limit"], 5)
        self.assertEqual(expired_summary["quota"]["scrape_interval_hours"], 8)
        self.assertEqual(expired_summary["invoices"][0]["action"], "trial_expired")

        # Dashboard omits #quota-summary while /billing displays Gratis quota (0/5) and refresh interval.
        dash_after = client.get("/dashboard").text
        self.assertNotIn('id="quota-summary"', dash_after)
        billing_after = client.get("/billing").text
        self.assertIn("Current plan: Free", billing_after)
        self.assertIn("0/5", billing_after)
        self.assertIn("8h", billing_after)

    def test_gratis_quota_enforcement_queues_sixth_application_until_upgrade_or_next_month(self):
        client, uid, csrf = self._register_dummy_user("gratis.user@example.test", "Gratis Dummy")
        t_root = tenants.tenant_root(self.root, uid)

        # Force trial expiry so user is on Gratis (limit 5/month).
        billing.resolve_subscription(
            self.root, uid, now=datetime.now(timezone.utc) + timedelta(days=8)
        )
        summary = client.get("/api/billing").json()
        self.assertEqual(summary["plan"]["id"], "free")
        self.assertEqual(summary["quota"]["applications_limit"], 5)

        # Saving settings persists the interval as entered, even below the plan floor.
        saved_settings = post_csrf(
            client,
            "/settings",
            csrf,
            {
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4o-mini",
                "send_temperature": "true",
                "send_max_tokens": "true",
                "provider": "duckduckgo",
                "scrape_interval_hours": "2",
            },
        )
        self.assertEqual(saved_settings.status_code, 200)
        self.assertIn("Settings saved.", saved_settings.text)
        self.assertEqual(
            saas_db.get_user_settings(self.root, uid)["scrape_interval_hours"], 2
        )

        # Send 5 approved applications cleanly -> usage reaches 5/5.
        for idx in range(1, 6):
            draft = approvals.record_draft(
                t_root,
                company=f"Company {idx}",
                role="Backend Engineer",
                url=f"https://example.test/jobs/{idx}",
                user_id=uid,
                db_root=self.root,
            )
            approvals.approve_application(
                t_root, draft["id"], user_id=uid, db_root=self.root
            )
            res = post_csrf(
                client,
                f"/apply/{draft['id']}/mark-applied",
                csrf,
                follow_redirects=False,
            )
            self.assertEqual(res.status_code, 303)
            self.assertIn("sent", res.headers["location"])

        # Meter also tracks LLM tokens & SERP queries alongside 5/5 applications.
        billing.record_usage(self.root, uid, llm_tokens=420, serp_queries=3)
        mid_summary = client.get("/api/billing").json()
        self.assertEqual(mid_summary["quota"]["applications_used"], 5)
        self.assertEqual(mid_summary["quota"]["applications_remaining"], 0)
        self.assertTrue(mid_summary["quota"]["quota_exhausted"])
        self.assertEqual(mid_summary["usage"]["llm_tokens"], 420)
        self.assertEqual(mid_summary["usage"]["serp_queries"], 3)

        # 6th application: approved -> queued for quota, mark-applied MUST NOT send it!
        draft6 = approvals.record_draft(
            t_root,
            company="Company 6",
            role="Backend Engineer",
            url="https://example.test/jobs/6",
            user_id=uid,
            db_root=self.root,
        )
        post_csrf(client, f"/apply/{draft6['id']}/approve", csrf, follow_redirects=False)
        res6 = post_csrf(
            client,
            f"/apply/{draft6['id']}/mark-applied",
            csrf,
            follow_redirects=False,
        )
        self.assertEqual(res6.status_code, 303)
        self.assertIn("error=", res6.headers["location"])

        # Verify 6th application is STILL NOT applied in approvals or tracker!
        app6 = client.get(f"/api/applications/{draft6['id']}").json()
        self.assertEqual(app6["status"], "approved")
        self.assertTrue(app6["queued_for_quota"])
        self.assertIn("Monthly application quota reached", app6["quota_reason"])

        _, rows = tracker.load_tracker(t_root)
        self.assertFalse(any(r.get("company") == "Company 6" for r in rows))

        # Dashboard attention list, /billing, and /apply surface quota-exhausted notice cleanly.
        dash = client.get("/dashboard").text
        self.assertNotIn('id="quota-summary"', dash)
        self.assertIn("Free monthly quota reached (5/5)", dash)
        billing_html = client.get("/billing").text
        self.assertIn("5/5", billing_html)
        self.assertIn("0 left · 1 queued", billing_html)
        apply_html = client.get("/apply").text
        self.assertIn("Queued (quota reached)", apply_html)

        # Upgrade Gratis -> Pro: takes effect immediately, releases queue, records paid invoice.
        up_res = post_csrf(client, "/billing/upgrade", csrf, follow_redirects=False)
        self.assertEqual(up_res.status_code, 303)
        after_up = client.get("/api/billing").json()
        self.assertEqual(after_up["plan"]["id"], "pro")
        self.assertEqual(after_up["subscription"]["status"], "active")
        self.assertEqual(after_up["quota"]["applications_limit"], 50)
        self.assertEqual(after_up["quota"]["applications_remaining"], 45)
        self.assertFalse(after_up["quota"]["quota_exhausted"])
        self.assertEqual(after_up["quota"]["scrape_interval_hours"], 2)
        upgrade_invoices = [
            inv for inv in after_up["invoices"] if inv["action"] == "upgrade"
        ]
        self.assertEqual(len(upgrade_invoices), 1)
        expected_price = int(billing.load_plans()["pro"].get("monthly_price_idr") or 0)
        self.assertEqual(upgrade_invoices[0]["amount_idr"], expected_price)
        self.assertEqual(upgrade_invoices[0]["status"], "paid")

        # Queued 6th application is now released and can be marked applied.
        app6_after = client.get(f"/api/applications/{draft6['id']}").json()
        self.assertFalse(app6_after["queued_for_quota"])
        res6_ok = post_csrf(
            client,
            f"/apply/{draft6['id']}/mark-applied",
            csrf,
            follow_redirects=False,
        )
        self.assertEqual(res6_ok.status_code, 303)
        self.assertEqual(
            client.get(f"/api/applications/{draft6['id']}").json()["status"],
            "applied",
        )

        # Monthly reset: next month starts fresh at 0/50.
        next_month = datetime.now(timezone.utc) + timedelta(days=32)
        next_usage = billing.get_usage(self.root, uid, now=next_month)
        self.assertEqual(next_usage["applications_sent"], 0)
        self.assertEqual(next_usage["llm_tokens"], 0)
        self.assertEqual(next_usage["serp_queries"], 0)

    def test_downgrade_and_cancel_apply_at_period_end_with_invoices(self):
        client, uid, csrf = self._register_dummy_user("sub.user@example.test", "Sub Dummy")

        # Upgrade to Pro first.
        up = client.post("/api/billing/upgrade", headers={"X-CSRF-Token": csrf}).json()
        self.assertEqual(up["plan"]["id"], "pro")
        self.assertEqual(up["subscription"]["status"], "active")

        # Schedule downgrade Pro -> Gratis: Pro stays active until current_period_end.
        down = client.post("/api/billing/downgrade", headers={"X-CSRF-Token": csrf}).json()
        self.assertEqual(down["plan"]["id"], "pro")
        self.assertEqual(down["subscription"]["pending_plan_id"], "free")
        self.assertTrue(down["subscription"]["cancel_at_period_end"])
        self.assertEqual(down["invoices"][0]["action"], "downgrade_scheduled")

        # Cancel subscription: status becomes canceled, pending_plan_id='free', invoice recorded.
        canceled = client.post("/api/billing/cancel", headers={"X-CSRF-Token": csrf}).json()
        self.assertEqual(canceled["subscription"]["status"], "canceled")
        self.assertEqual(canceled["subscription"]["pending_plan_id"], "free")
        self.assertEqual(canceled["invoices"][0]["action"], "cancel_scheduled")

        # After current_period_end, user automatically transitions to Gratis.
        after_period = datetime.now(timezone.utc) + timedelta(days=35)
        resolved = billing.get_billing_summary(self.root, uid, now=after_period)
        self.assertEqual(resolved["plan"]["id"], "free")
        self.assertEqual(resolved["subscription"]["status"], "active")
        self.assertIsNone(resolved["subscription"]["pending_plan_id"])
        self.assertEqual(resolved["invoices"][0]["action"], "downgrade_applied")

        # Portal /billing page renders invoice history without internal dummy labels.
        html = " ".join(client.get("/billing").text.split())
        self.assertIn("Invoices", html)
        self.assertNotIn("Dummy (local no-op)", html)
        self.assertIn("Upgrade", html)
        self.assertIn("Downgrade scheduled", html)
        self.assertIn("Cancel scheduled", html)

    def test_admin_account_is_exempt_from_plan_quotas(self):
        client = TestClient(self.app)
        self.addCleanup(client.close)
        token = csrf_token(client, "/login")
        res = post_csrf(
            client,
            "/login",
            token,
            {"password": OWNER_PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        uid = client.get("/api/me").json()["user"]["id"]
        self.assertEqual(uid, saas_db.OWNER_USER_ID)

        billing.record_usage(
            self.root,
            uid,
            applications_sent=999,
            llm_tokens=9_999_999,
            serp_queries=999,
        )
        self.assertEqual(billing.check_scrape_quota(self.root, uid), (True, None))
        self.assertEqual(billing.check_llm_quota(self.root, uid), (True, None))
        self.assertTrue(billing.can_send_application(self.root, uid)[0])
        self.assertEqual(billing.effective_scrape_interval(self.root, uid, 1), 1)
        self.assertEqual(billing.validate_scrape_interval_for_plan(self.root, uid, 1), 1)
        self.assertEqual(billing.check_portal_limit(self.root, uid, 999), (True, None))

        summary = client.get("/api/billing").json()
        self.assertTrue(summary["is_admin"])
        self.assertTrue(summary["quota"]["unlimited"])
        self.assertIsNone(summary["quota"]["applications_limit"])
        self.assertIsNone(summary["quota"]["applications_remaining"])
        self.assertFalse(summary["quota"]["quota_exhausted"])
        self.assertIsNone(summary["quota"]["quota_banner"])
        self.assertIsNone(summary["quota"]["scrape_interval_hours"])

        html = client.get("/billing").text
        self.assertIn("Admin account: plan quotas and scrape intervals are not enforced.", html)
        self.assertIn("Quota not enforced", html)
        self.assertIn("999", html)
        self.assertIn("No limit", html)
        self.assertNotIn("Upgrade to Pro", html)
        self.assertNotIn("Monthly quota reached", client.get("/dashboard").text)

    def test_verified_admin_email_is_exempt_from_plan_quotas(self):
        client, uid, _ = self._register_dummy_user("admin@example.test", "Email Admin")
        with saas_db._connect(self.root) as conn:
            conn.execute(
                "UPDATE users SET email_verified = 1 WHERE id = ?", (uid,)
            )
        with mock.patch.dict(
            "os.environ", {"JOBSEARCH_PORTAL_ADMIN_EMAILS": "admin@example.test"}
        ):
            self.assertTrue(saas_db.is_admin_user(self.root, uid))
            self.assertTrue(billing.check_scrape_quota(self.root, uid)[0])
            summary = billing.get_billing_summary(self.root, uid)
            self.assertTrue(summary["is_admin"])
            self.assertTrue(summary["quota"]["unlimited"])
        with mock.patch.dict("os.environ", {"JOBSEARCH_PORTAL_ADMIN_EMAILS": ""}):
            self.assertFalse(saas_db.is_admin_user(self.root, uid))
            self.assertFalse(billing.get_billing_summary(self.root, uid)["is_admin"])

    def test_portal_source_limit_enforced_for_gratis(self):
        client, uid, csrf = self._register_dummy_user("portal.limit@example.test", "Portal Limit")
        t_root = tenants.tenant_root(self.root, uid)
        # Create 1 existing portal skill for this user.
        skill_dir = t_root / ".agents" / "skills" / "demo-board"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text("---\nname: demo-board\ndescription: demo\n---\n", encoding="utf-8")

        # Expire trial to Gratis (1 source limit).
        billing.resolve_subscription(
            self.root, uid, now=datetime.now(timezone.utc) + timedelta(days=8)
        )
        res = post_csrf(
            client,
            "/portals",
            csrf,
            {"url": "https://example.test/board2"},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        self.assertIn("error=", res.headers["location"])
        self.assertIn("1%20job%20source", res.headers["location"])

    def test_subscription_guards_and_lifecycle_transitions(self):
        client, uid, csrf = self._register_dummy_user("guards.user@example.test", "Guards User")

        # Billing page no longer uses 1-click auto-submit plan cards or redundant Schedule downgrade button.
        html = client.get("/billing").text
        self.assertNotIn("data-card-submit", html)
        self.assertNotIn("Schedule downgrade", html)

        # Free user (after trial expires) cannot schedule downgrade.
        after_trial = datetime.now(timezone.utc) + timedelta(days=8)
        billing.resolve_subscription(self.root, uid, now=after_trial)
        res_down_free = client.post("/api/billing/downgrade", headers={"X-CSRF-Token": csrf})
        self.assertEqual(res_down_free.status_code, 409)

        # Pending/failed payment does not activate Pro.
        class _PendingGateway:
            provider_name = "dummy"
            is_dummy = True
            mode_notice = "Dummy pending test gateway"

            def create_checkout(self, **kwargs):
                return billing.payment_gateway.CheckoutResult(
                    provider="dummy",
                    is_dummy=True,
                    reference_id="pay_pending_test",
                    external_subscription_id="sub_pending_test",
                    status="pending",
                    amount_idr=99000,
                    currency="IDR",
                    message="Payment pending verification.",
                )

        with mock.patch.object(billing.payment_gateway, "resolve_gateway", return_value=_PendingGateway()):
            pending_res = billing.upgrade_to_pro(self.root, uid, now=after_trial)
        self.assertEqual(pending_res["plan"]["id"], "free")
        self.assertEqual(pending_res["last_invoice"]["action"], "upgrade_pending")

        # Successful upgrade activates Pro; calling upgrade again is rejected (409).
        up = billing.upgrade_to_pro(self.root, uid, now=after_trial)
        self.assertEqual(up["plan"]["id"], "pro")
        period_end = up["subscription"]["current_period_end"]
        invoice_count = len(up["invoices"])
        res_dup = client.post("/api/billing/upgrade", headers={"X-CSRF-Token": csrf})
        self.assertEqual(res_dup.status_code, 409)

        # Scheduling downgrade then resuming ("Keep Pro") preserves period_end with no new invoice.
        down = billing.schedule_downgrade_to_free(self.root, uid, now=after_trial)
        self.assertEqual(down["subscription"]["pending_plan_id"], "free")
        down_invoice_count = len(down["invoices"])
        resumed = client.post("/api/billing/resume", headers={"X-CSRF-Token": csrf})
        self.assertEqual(resumed.status_code, 200)
        resumed_json = resumed.json()
        self.assertIsNone(resumed_json["subscription"]["pending_plan_id"])
        self.assertEqual(resumed_json["subscription"]["current_period_end"], period_end)
        self.assertEqual(len(resumed_json["invoices"]), down_invoice_count)
        self.assertGreater(down_invoice_count, invoice_count)

        # Expired active Pro period without renewal auto-falls back to Free with period_expired invoice.
        after_pro_period = after_trial + timedelta(days=31)
        expired = billing.get_billing_summary(self.root, uid, now=after_pro_period)
        self.assertEqual(expired["plan"]["id"], "free")
        self.assertEqual(expired["invoices"][0]["action"], "period_expired")


if __name__ == "__main__":
    unittest.main()
