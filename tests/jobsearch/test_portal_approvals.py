import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

try:
    from fastapi.testclient import TestClient
    from portal import approvals
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    approvals = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from jobsearch import tracker, workflow_state
from jobsearch.agent_tools import web

from .helpers import (
    COMMAND_PROMPTS,
    ScriptedProvider,
    assistant_call,
    copy_tools,
    csrf_token,
    make_repo,
    post_csrf,
)

PASSWORD = "approvals-password"
SECRET = "approvals-secret"

CV_TEX = r"""\documentclass{article}
\begin{document}
Jane Candidate\\
jane.candidate@example.com\\
Experience in Python and ML systems.
\end{document}
"""

COVER_TEX = r"""\documentclass{article}
\begin{document}
Dear Hiring Manager,
Tailored cover letter body.
\end{document}
"""

FETCHED_HTML = (
    "<html><body><p>ML Engineer role at Acme building Python pipelines, training production models, "
    "monitoring data quality, and collaborating with cross-functional engineering teams in a hybrid environment.</p>"
    "</body></html>"
)

FINAL_APPLY_REPORT = {
    "role": "assistant",
    "content": (
        "### Key Tailoring Decisions\n"
        "- Emphasized production Python ML pipeline delivery\n"
        "- Highlighted Acme domain alignment in the opening paragraph\n"
        "- Incorporated reviewer feedback on quantifiable latency metrics\n"
        "- Reframed Kubernetes gap via Docker orchestration experience\n"
        "\n### Files Created\n"
        "- cv/main_acme_ml.tex\n"
        "- cover_letters/cover_acme_ml.tex\n"
    ),
}


def make_portal_repo(tmp):
    root = make_repo(tmp)
    for command in ("scrape", "rank", "apply", "outcome", "interview"):
        path = root / COMMAND_PROMPTS[command]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"Follow the {command} workflow.", encoding="utf-8")
    copy_tools(
        root,
        "scrape_state.py",
        "rank_state.py",
        "job_key.py",
        "posting_guard.py",
        "page_decode.py",
    )
    config = root / "config.toml"
    config.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
    return root, config


def seed_ranked_job(
    root: Path,
    *,
    title: str = "ML Engineer",
    company: str = "Acme",
    url: str = "https://example.com/jobs/ml-engineer",
    shortlisted: bool = True,
) -> str:
    scratch = root / "scratch"
    scratch.mkdir(exist_ok=True)
    key = workflow_state.scrape_store(
        root,
        scratch,
        [
            {
                "title": title,
                "company": company,
                "url": url,
                "first_seen": "2026-06-01",
                "posted_date": None,
                "deadline": None,
                "employment_type": None,
                "fit": "high",
                "status": "new",
                "portal": "test",
                "source": "websearch",
            }
        ],
    )["added"][0]
    score = 85 if shortlisted else 40
    workflow_state.rank_apply_scored(
        root,
        scratch,
        [
            {
                "key": key,
                "status": "scored",
                "scores": {
                    "technical": score,
                    "experience": score,
                    "behavioral": score,
                    "career": score,
                },
                "location_verdict": "PASS" if shortlisted else "FAIL",
                "language_gate": "PASS",
            }
        ],
        {"languages": {"English": "C1"}},
    )
    return key


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalApprovalsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root, self.config = make_portal_repo(self.tmp.name)
        self.app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.csrf = csrf_token(self.client)
        self.login()

    def login(self, client=None):
        target = client or self.client
        token = csrf_token(target) if client else self.csrf
        response = post_csrf(
            target, "/login", token, {"password": PASSWORD}, follow_redirects=False
        )
        self.assertEqual(response.status_code, 303)
        return token

    def poll_job(self, job_id: str, timeout: float = 8.0) -> dict:
        deadline = time.monotonic() + timeout
        record = None
        while time.monotonic() < deadline:
            record = self.client.get(f"/api/jobs/{job_id}").json()
            if record["status"] in {"done", "error"}:
                return record
            time.sleep(0.02)
        self.fail(f"job {job_id} tidak selesai: {record}")

    def _run_apply_scripted(self, url: str) -> tuple[str, dict]:
        def fake_fetch(agent, target_url, out_path):
            out_path.write_text(FETCHED_HTML, encoding="utf-8")
            return 0, "HTTP 200"

        provider = ScriptedProvider(
            [
                assistant_call("1", "WebFetch", {"url": url}),
                assistant_call(
                    "2",
                    "WriteArtifact",
                    {"file_path": "cv/main_acme_ml.tex", "content": CV_TEX},
                ),
                assistant_call(
                    "3",
                    "WriteArtifact",
                    {
                        "file_path": "cover_letters/cover_acme_ml.tex",
                        "content": COVER_TEX,
                    },
                ),
                assistant_call(
                    "4",
                    "RecordApplication",
                    {
                        "decision": "applied",
                        "company": "Acme",
                        "role": "ML Engineer",
                        "cv_file": "cv/main_acme_ml.tex",
                        "cover_letter_file": "cover_letters/cover_acme_ml.tex",
                        "fit_rating": 85,
                        "source": url,
                    },
                ),
                FINAL_APPLY_REPORT,
            ]
        )
        with mock.patch.dict(
            os.environ, {"OPENAI_API_KEY": "test"}, clear=False
        ), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda cfg: provider
        ), mock.patch.object(web, "_fetch_to_file", fake_fetch):
            response = post_csrf(
                self.client,
                "/apply",
                self.csrf,
                {"url": url},
                follow_redirects=False,
            )
            self.assertEqual(response.status_code, 303)
            job = parse_qs(urlparse(response.headers["location"]).query)["job"][0]
            record = self.poll_job(job)
        return job, record

    def test_rank_prepare_application_invokes_apply_with_job_url(self):
        job_url = "https://example.com/jobs/acme-ml-42"
        seed_ranked_job(self.root, title="ML Engineer", company="Acme", url=job_url)

        rank_page = self.client.get("/rank?shortlisted=1")
        self.assertEqual(rank_page.status_code, 200)
        self.assertIn("Prepare draft", rank_page.text)
        self.assertIn(f'name="url" value="{job_url}"', rank_page.text)

        match = re.search(
            r'<form class="table-action-form" method="post" action="/apply">.*?'
            r'<input type="hidden" name="url" value="([^"]+)">.*?'
            r"Prepare draft</button>",
            rank_page.text,
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        extracted_url = match.group(1)
        self.assertEqual(extracted_url, job_url)

        with mock.patch(
            "portal.pipeline.run_apply",
            return_value={
                "summary": "apply ok",
                "decision": "applied",
                "company": "Acme",
                "role": "ML Engineer",
                "url": extracted_url,
                "app_id": "acme-ml",
                "approval_status": "drafted",
                "tailoring_decisions": ["Emphasized Python"],
                "cv_file": "cv/main_acme_ml.tex",
                "cover_letter_file": "cover_letters/cover_acme_ml.tex",
            },
        ) as mocked_apply:
            response = post_csrf(
                self.client,
                "/apply",
                self.csrf,
                {"url": extracted_url},
                follow_redirects=False,
            )
            self.assertEqual(response.status_code, 303)
            job = parse_qs(urlparse(response.headers["location"]).query)["job"][0]
            record = self.poll_job(job)

        self.assertEqual(record["status"], "done", record)
        mocked_apply.assert_called_once()
        self.assertEqual(mocked_apply.call_args.args[1], job_url)

    def test_apply_defaults_to_drafted_displays_tailoring_and_persists_across_restart(self):
        job_url = "https://example.com/jobs/acme-ml-99"
        job, record = self._run_apply_scripted(job_url)
        self.assertEqual(record["status"], "done", record)
        self.assertEqual(record["result"]["approval_status"], "drafted")
        self.assertEqual(len(record["result"]["tailoring_decisions"]), 4)

        app_id = record["result"]["app_id"]
        page = self.client.get(f"/apply?job={job}")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Emphasized production Python ML pipeline delivery", page.text)
        self.assertIn("CV preview", page.text)
        self.assertIn("Cover letter preview", page.text)
        self.assertIn("Experience in Python and ML systems.", page.text)
        self.assertIn("Tailored cover letter body.", page.text)
        self.assertIn(f'data-app-id="{app_id}" data-app-status="drafted"', page.text)
        self.assertIn(f'action="/apply/{app_id}/approve"', page.text)
        self.assertIn(f'action="/apply/{app_id}/skip"', page.text)
        self.assertIn(f'action="/apply/{app_id}/revise"', page.text)
        self.assertIn(f'form="revise-{app_id}"', page.text)
        self.assertIn('class="apply-preview-chevron"', page.text)
        self.assertIn('button button--ghost button--sm button--pill', page.text)
        decision_match = re.search(
            r'<div class="apply-decision-bar">(.*?)</div>', page.text, re.S
        )
        self.assertIsNotNone(decision_match)
        decision_bar = decision_match.group(1)
        skip_pos = decision_bar.find(f'action="/apply/{app_id}/skip"')
        revise_pos = decision_bar.find(f'action="/apply/{app_id}/revise"')
        approve_pos = decision_bar.find(f'action="/apply/{app_id}/approve"')
        self.assertGreaterEqual(skip_pos, 0)
        self.assertGreater(revise_pos, skip_pos)
        self.assertGreater(approve_pos, revise_pos)
        self.assertNotIn("button--danger", decision_bar)
        self.assertEqual(decision_bar.count("button--secondary"), 2)
        # Must NOT have mark-applied before explicit approval
        self.assertNotIn(f'action="/apply/{app_id}/mark-applied"', page.text)

        # State file must not store personal CV text or candidate email
        state_file = self.root / "job_scraper" / "apply_approvals.json"
        self.assertTrue(state_file.is_file())
        state_raw = state_file.read_text(encoding="utf-8")
        self.assertNotIn("jane.candidate@example.com", state_raw)
        self.assertNotIn("Jane Candidate", state_raw)

        # Simulate server restart against same root
        restarted_app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )
        with TestClient(restarted_app) as restarted_client:
            self.login(restarted_client)
            res = restarted_client.get("/api/applications")
            self.assertEqual(res.status_code, 200)
            apps = res.json()["applications"]
            self.assertEqual(len(apps), 1)
            self.assertEqual(apps[0]["status"], "drafted")
            self.assertEqual(apps[0]["id"], app_id)

    def test_approve_then_mark_applied_transitions_and_persists(self):
        job_url = "https://example.com/jobs/acme-ml-100"
        _, record = self._run_apply_scripted(job_url)
        app_id = record["result"]["app_id"]

        # Approve-first guard: cannot mark applied while still drafted
        premature = post_csrf(
            self.client,
            f"/apply/{app_id}/mark-applied",
            self.csrf,
            follow_redirects=False,
        )
        self.assertEqual(premature.status_code, 303)
        self.assertIn("error=", premature.headers["location"])
        self.assertEqual(
            self.client.get(f"/api/applications/{app_id}").json()["status"],
            "drafted",
        )

        # Explicit approve
        approve_resp = post_csrf(
            self.client,
            f"/apply/{app_id}/approve",
            self.csrf,
            follow_redirects=False,
        )
        self.assertEqual(approve_resp.status_code, 303)
        detail = self.client.get(f"/api/applications/{app_id}").json()
        self.assertEqual(detail["status"], "approved")
        self.assertIsNotNone(detail["approved_at"])

        apply_page = self.client.get("/apply")
        self.assertIn(f'action="/apply/{app_id}/mark-applied"', apply_page.text)
        self.assertIn("Mark sent", apply_page.text)

        # Tracker remains drafted until manual submission is confirmed
        tracker_rows = tracker.load_tracker(self.root)[1]
        self.assertEqual(tracker_rows[0]["status"], "drafted")

        # Restart and verify approved persists
        restarted_app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )
        with TestClient(restarted_app) as restarted_client:
            restarted_csrf = self.login(restarted_client)
            self.assertEqual(
                restarted_client.get(f"/api/applications/{app_id}").json()["status"],
                "approved",
            )

            # Mark applied after manual send
            mark_resp = post_csrf(
                restarted_client,
                f"/apply/{app_id}/mark-applied",
                restarted_csrf,
                follow_redirects=False,
            )
            self.assertEqual(mark_resp.status_code, 303)
            self.assertEqual(
                restarted_client.get(f"/api/applications/{app_id}").json()["status"],
                "applied",
            )
            dash = restarted_client.get("/dashboard")
            self.assertIn('data-count="active_applications">1<', dash.text)
            self.assertIn("1 sent", dash.text)
            rep = restarted_client.get("/report")
            self.assertIn('data-count="applied">1<', rep.text)

        tracker_rows = tracker.load_tracker(self.root)[1]
        self.assertEqual(tracker_rows[0]["status"], "applied")

    def test_skip_updates_approval_seen_jobs_and_persists(self):
        job_url = "https://example.com/jobs/acme-ml-101"
        job_key = seed_ranked_job(
            self.root, title="ML Engineer", company="Acme", url=job_url
        )
        _, record = self._run_apply_scripted(job_url)
        app_id = record["result"]["app_id"]

        skip_resp = post_csrf(
            self.client,
            f"/apply/{app_id}/skip",
            self.csrf,
            follow_redirects=False,
        )
        self.assertEqual(skip_resp.status_code, 303)
        self.assertEqual(
            self.client.get(f"/api/applications/{app_id}").json()["status"],
            "skipped",
        )

        state = json.loads((self.root / "job_scraper" / "seen_jobs.json").read_text())
        self.assertEqual(state["seen"][job_key]["status"], "skipped")

        tracker_rows = tracker.load_tracker(self.root)[1]
        self.assertEqual(tracker_rows[0]["status"], "withdrawn")

        # Restart and verify skipped persists
        restarted_app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )
        with TestClient(restarted_app) as restarted_client:
            self.login(restarted_client)
            self.assertEqual(
                restarted_client.get(f"/api/applications/{app_id}").json()["status"],
                "skipped",
            )

    def test_request_changes_saves_note_resets_approved_to_drafted_and_reruns(self):
        job_url = "https://example.com/jobs/acme-ml-102"
        _, record = self._run_apply_scripted(job_url)
        app_id = record["result"]["app_id"]

        post_csrf(self.client, f"/apply/{app_id}/approve", self.csrf)
        self.assertEqual(
            self.client.get(f"/api/applications/{app_id}").json()["status"],
            "approved",
        )

        with mock.patch(
            "portal.pipeline.run_apply",
            return_value={
                "summary": "revised",
                "decision": "applied",
                "company": "Acme",
                "role": "ML Engineer",
                "url": job_url,
                "app_id": app_id,
                "approval_status": "drafted",
                "tailoring_decisions": ["Added Python emphasis"],
                "cv_file": "cv/main_acme_ml.tex",
                "cover_letter_file": "cover_letters/cover_acme_ml.tex",
            },
        ) as mocked_apply:
            # First verify request_changes immediately moves approved -> drafted
            # before background job finishes, and submits run_apply with revision note.
            resp = post_csrf(
                self.client,
                f"/apply/{app_id}/revise",
                self.csrf,
                {"notes": "Tekankan pengalaman Python dan hubungi jane@example.com"},
                follow_redirects=False,
            )
            self.assertEqual(resp.status_code, 303)
            job = parse_qs(urlparse(resp.headers["location"]).query)["job"][0]
            done = self.poll_job(job)

        self.assertEqual(done["status"], "done")
        mocked_apply.assert_called_once()
        self.assertEqual(
            self.client.get(f"/api/applications/{app_id}").json()["status"],
            "drafted",
        )

    def test_approvals_require_csrf_login_and_404_on_unknown(self):
        for suffix in ("approve", "skip", "revise", "mark-applied"):
            with self.subTest(suffix=suffix):
                # Missing CSRF -> 403
                self.assertEqual(
                    self.client.post(f"/apply/unknown-id/{suffix}").status_code, 403
                )
                # Valid CSRF, unknown ID -> 404
                self.assertEqual(
                    post_csrf(
                        self.client, f"/apply/unknown-id/{suffix}", self.csrf
                    ).status_code,
                    404,
                )

        anon = TestClient(self.app)
        try:
            self.assertEqual(
                anon.get("/api/applications", follow_redirects=False).status_code, 303
            )
        finally:
            anon.close()

    def test_portal_has_no_auto_send_or_email_sending_paths(self):
        forbidden = (
            "smtplib",
            "sendmail",
            "MIMEMultipart",
            "MIMEText",
            "requests.post",
            "httpx.post",
            "urllib.request",
        )
        for path in Path("portal").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            for token in forbidden:
                if token == "smtplib" and path.name == "notifier.py":
                    continue
                self.assertNotIn(token, text, f"Jalur kirim terlarang {token} di {path}")
        notifier_text = (Path("portal") / "notifier.py").read_text(encoding="utf-8")
        self.assertIn("cfg.notifications.recipient_email", notifier_text)
        self.assertNotIn("approvals.", notifier_text)
        self.assertNotIn("tracker.", notifier_text)
        for template in (Path("portal") / "templates").glob("*.html"):
            text = template.read_text(encoding="utf-8")
            self.assertNotIn("Kirim otomatis", text)
            self.assertNotIn("Auto-send", text)


if __name__ == "__main__":
    unittest.main()
