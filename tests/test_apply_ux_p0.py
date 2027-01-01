"""Unit tests for UX P0 'user control' on /apply."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from portal import approvals, saas_db, state_views
from portal.app import create_app
from tests.jobsearch.helpers import csrf_token, post_csrf

REPO_ROOT = Path(__file__).resolve().parent.parent
OWNER_PASSWORD = "test-owner-password-123"
SECRET = "test-session-secret-0123456789abcdef"


class ApplyStageBuilderUnitTests(unittest.TestCase):
    def test_stages_cover_cv_cover_verify_save_in_order(self):
        queued = state_views.build_apply_stages({"status": "queued", "log": []})
        self.assertEqual([s["key"] for s in queued["stages"]], ["cv", "cover", "verify", "save"])
        self.assertEqual([s["status"] for s in queued["stages"]], ["waiting", "waiting", "waiting", "waiting"])

        running_verify = state_views.build_apply_stages(
            {"status": "running", "log": ["started", "Building cover letter", "Verifying PDF layout"]}
        )
        self.assertEqual([s["status"] for s in running_verify["stages"]], ["done", "done", "running", "waiting"])

        done = state_views.build_apply_stages({"status": "done", "log": ["started", "done"]})
        self.assertEqual([s["status"] for s in done["stages"]], ["done", "done", "done", "done"])

    def test_timeout_error_stops_with_retry_action_and_draft_safety(self):
        err = state_views.classify_apply_error(
            "LLM request timed out after 60s",
            url="https://jobs.example.test/role-1",
        )
        self.assertEqual(err["stage"], "cv")
        self.assertIn("safe", err["reassurance"].lower())
        self.assertTrue(any(a["label"] == "Try again" for a in err["actions"]))
        self.assertEqual(err["actions"][0]["retry_url"], "https://jobs.example.test/role-1")

        quota_err = state_views.classify_apply_error("Kuota lamaran habis.")
        self.assertEqual(quota_err["stage"], "save")
        self.assertTrue(any(a["href"] == "/billing" for a in quota_err["actions"]))


class ApplyPageUxP0Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "cv").mkdir(parents=True)
        (self.root / "cover_letters").mkdir(parents=True)
        (self.root / "cv" / "main_example_cv.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        (self.root / "cover_letters" / "cover_example.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")

        self.config = self.root / "portal.json"
        self.config.write_text(json.dumps({"password": OWNER_PASSWORD}), encoding="utf-8")
        self.app = create_app(
            password=OWNER_PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

        token = csrf_token(self.client, "/login")
        res = post_csrf(
            self.client,
            "/login",
            token,
            {"email": "", "password": OWNER_PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)

    def test_draft_shows_not_sent_and_approved_gates_send_behind_preview(self):
        draft = approvals.record_draft(
            self.root,
            company="Alpha Labs",
            role="Backend Engineer",
            url="https://jobs.example.test/alpha-1",
            cv_file="cv/main_example_cv.pdf",
            cover_letter_file="cover_letters/cover_example.pdf",
            user_id=saas_db.OWNER_USER_ID,
            db_root=self.root,
        )
        approved = approvals.record_draft(
            self.root,
            company="Beta Corp",
            role="Platform Engineer",
            url="https://jobs.example.test/beta-2",
            cv_file="cv/main_example_cv.pdf",
            cover_letter_file="cover_letters/cover_example.pdf",
            user_id=saas_db.OWNER_USER_ID,
            db_root=self.root,
        )
        approvals.approve_application(
            self.root,
            approved["id"],
            user_id=saas_db.OWNER_USER_ID,
            db_root=self.root,
        )

        html = self.client.get("/apply").text
        # Drafted card explicitly says not sent with unified warning tone
        draft_card = re.search(
            rf'<article class="apply-row" id="review-{re.escape(draft["id"])}".*?</article>',
            html,
            re.S,
        )
        self.assertIsNotNone(draft_card)
        self.assertIn("Draft, not sent", draft_card.group(0))
        self.assertIn("status-pill--warning", draft_card.group(0))
        self.assertNotIn("mark-applied", draft_card.group(0))

        # Approved card with PDF: Preview PDF is primary, Mark sent is secondary until preview opens
        approved_card = re.search(
            rf'<article class="apply-row" id="review-{re.escape(approved["id"])}".*?</article>',
            html,
            re.S,
        )
        self.assertIsNotNone(approved_card)
        card_html = approved_card.group(0)
        self.assertIn("Approved, ready to send", card_html)
        self.assertIn("status-pill--info", card_html)
        self.assertRegex(
            card_html,
            rf'<button class="button" type="button" data-pdf-preview-trigger[^>]*data-pdf-app-id="{re.escape(approved["id"])}"',
        )
        self.assertRegex(
            card_html,
            rf'<button class="button button--secondary" type="submit" data-send-gate="{re.escape(approved["id"])}"',
        )
        self.assertIn("Open PDF preview to verify the exact file before marking sent.", card_html)

        # Exactly 1 primary button on each card
        for cid, frag in (("draft", draft_card.group(0)), ("approved", card_html)):
            primary = 0
            for m in re.finditer(r'<button\b[^>]*class="([^"]*)"', frag):
                classes = set(m.group(1).split())
                if "button" in classes and not (
                    classes & {"button--secondary", "button--ghost", "button--danger", "button--fab"}
                ):
                    primary += 1
            with self.subTest(card=cid):
                self.assertEqual(primary, 1)

    def test_failed_apply_job_renders_stage_error_with_retry(self):
        fail_id = "applyfail01"
        self.app.state.jobs._jobs[fail_id] = {
            "id": fail_id,
            "user_id": saas_db.OWNER_USER_ID,
            "name": "apply",
            "status": "error",
            "job_key": "",
            "job_url": "https://jobs.example.test/timeout-role",
            "log": ["started", "ERROR: LLM request timed out"],
            "result": {"error": "LLM request timed out"},
        }
        res = self.client.get(f"/apply?job={fail_id}")
        self.assertEqual(res.status_code, 200)
        html = res.text
        self.assertIn('data-stage="cv" data-stage-state="failed"', html)
        self.assertIn('data-stage="cover" data-stage-state="waiting"', html)
        self.assertIn("Any previously saved draft remains safe", html)
        self.assertIn("Try again", html)
        self.assertIn('data-retry-url="https://jobs.example.test/timeout-role"', html)

    def test_apply_js_and_css_contracts(self):
        js = (REPO_ROOT / "portal" / "static" / "apply.js").read_text(encoding="utf-8")
        self.assertIn("data-client-skeleton", js)
        self.assertIn("data-send-gate", js)
        self.assertIn("aria-busy", js)
        self.assertIn("MutationObserver", js)
        self.assertIn("prefers-reduced-motion: reduce", js)


if __name__ == "__main__":
    unittest.main()
