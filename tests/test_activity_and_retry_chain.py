"""Tests for persistent activity log & per-job retry chain (Prompt 71)."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from jobsearch import workflow_state
from jobsearch.agent_tools import web
from portal import approvals, billing, saas_db, tenants
from portal.app import create_app

from tests.jobsearch.helpers import (
    ScriptedProvider,
    assistant_call,
    csrf_token,
    make_repo,
    post_csrf,
)
from tests.test_cv_profile_onboarding import INDONESIAN_SINGLE_COL_CV, _build_minimal_docx

PASSWORD = "test-owner-password"
SECRET = "test-session-secret-0123456789abcdef"

FINAL_OK = {"role": "assistant", "content": "Selesai."}

SAMPLE_HTML_POSTING = b"""<!doctype html>
<html lang="en">
<head>
  <title>Backend Engineer - Example Karya</title>
  <link rel="canonical" href="https://careers.example.com/jobs/be-101">
  <script type="application/ld+json">
  {
    "@context": "https://schema.org",
    "@type": "JobPosting",
    "title": "Backend Engineer",
    "hiringOrganization": {"@type": "Organization", "name": "Example Karya"},
    "jobLocation": {"@type": "Place", "address": {"@type": "PostalAddress", "addressLocality": "Remote"}},
    "datePosted": "2026-12-10",
    "description": "We are looking for a Backend Engineer at Example Karya to design, build, and operate resilient Python APIs, PostgreSQL database schemas, and distributed background task queues. Responsibilities include API observability, automated testing, mentoring peers, and collaborating with product engineers on scalable cloud deployments."
  }
  </script>
</head>
<body>
  <h1>Backend Engineer</h1>
  <p>We are looking for a Backend Engineer at Example Karya to design, build, and operate resilient Python APIs, PostgreSQL database schemas, and distributed background task queues. Responsibilities include API observability, automated testing, mentoring peers, and collaborating with product engineers on scalable cloud deployments.</p>
</body>
</html>
"""

CV_TEX = "\\documentclass{article}\n\\begin{document}\nBintang Example CV\n\\end{document}\n"
COVER_TEX = "\\documentclass{article}\n\\begin{document}\nDear Hiring Team at Example Karya,\n\\end{document}\n"


def _make_portal_workspace(tmp_dir: str) -> tuple[Path, Path]:
    root = make_repo(tmp_dir)
    (root / "job_scraper").mkdir(exist_ok=True)
    (root / "job_scraper" / "seen_jobs.json").write_text(
        json.dumps({"seen": {}}, indent=2), encoding="utf-8"
    )
    (root / "documents").mkdir(exist_ok=True)
    (root / "cv").mkdir(exist_ok=True)
    (root / "cover_letters").mkdir(exist_ok=True)
    (root / "tools").mkdir(exist_ok=True)
    repo_root = Path(__file__).resolve().parents[1]
    for src in (repo_root / "tools").glob("*.py"):
        (root / "tools" / src.name).write_bytes(src.read_bytes())

    assistant_dir = root / ".claude" / "skills" / "job-application-assistant"
    assistant_dir.mkdir(parents=True, exist_ok=True)
    (assistant_dir / "01-candidate-profile.md").write_text(
        "# Candidate Profile\nName: Bintang Contoh\nLocation: Bandung, Indonesia\n",
        encoding="utf-8",
    )
    (assistant_dir / "04-job-evaluation.md").write_text(
        "# Scoring\nTechnical 30%, Experience 25%, Behavioral 15%, Career 30%.\n",
        encoding="utf-8",
    )
    cmd_dir = root / ".claude" / "commands"
    cmd_dir.mkdir(parents=True, exist_ok=True)
    for cmd in ("rank", "apply", "scrape", "outcome"):
        (cmd_dir / f"{cmd}.md").write_text(f"Run {cmd} workflow.", encoding="utf-8")

    cfg = root / "config.toml"
    cfg.write_text('[llm]\nmodel = "fake-model"\n', encoding="utf-8")
    return root, cfg


class PersistentActivityAndChainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="activity-chain-")
        self.root, self.config_path = _make_portal_workspace(self.tmp.name)
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "JOBSEARCH_PORTAL_PASSWORD": PASSWORD,
                "JOBSEARCH_PORTAL_SECRET": SECRET,
            },
            clear=False,
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config_path,
            start_scheduler=False,
        )
        self.client = TestClient(self.app)
        self.csrf = self._login_owner(self.client)

    def tearDown(self):
        self.client.close()
        self.app.state.jobs.shutdown(timeout=3.0)
        self.tmp.cleanup()

    def _login_owner(self, client: TestClient) -> str:
        token = csrf_token(client, "/login")
        res = post_csrf(
            client,
            "/login",
            token,
            {"email": "", "password": PASSWORD},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        return csrf_token(client, "/scrape")

    def _register_user(self, client: TestClient, *, name: str, email: str) -> tuple[str, str]:
        token = csrf_token(client, "/register")
        res = post_csrf(
            client,
            "/register",
            token,
            {"name": name, "email": email, "password": "user-password-123"},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        uid = client.get("/api/me").json()["user"]["id"]
        return uid, csrf_token(client, "/scrape")

    def _wait_job(self, job_id: str, client: TestClient | None = None) -> dict:
        c = client or self.client
        for _ in range(150):
            rec = c.get(f"/api/jobs/{job_id}").json()
            if rec["status"] in ("done", "error"):
                return rec
            time.sleep(0.03)
        self.fail(f"Job {job_id} did not finish within timeout")

    def test_activities_persist_across_restart_and_interrupted_jobs_marked_failed(self):
        # 1. Perform ingest_html and cv_upload -> recorded as activities.
        ing = self.client.post(
            "/scrape/ingest-html",
            data={"csrf_token": self.csrf},
            files={"html_file": ("job.html", SAMPLE_HTML_POSTING, "text/html")},
            follow_redirects=False,
        )
        self.assertEqual(ing.status_code, 303)

        prof_csrf = csrf_token(self.client, "/profile")
        cv_res = self.client.post(
            "/profile/from-cv",
            data={"csrf_token": prof_csrf},
            files={
                "cv_file": (
                    "cv.docx",
                    _build_minimal_docx(INDONESIAN_SINGLE_COL_CV),
                    "application/octet-stream",
                )
            },
        )
        self.assertEqual(cv_res.status_code, 200)

        # 2. Simulate a leftover running job in DB from a previous crash before restart.
        stale = saas_db.record_activity(
            self.root,
            saas_db.OWNER_USER_ID,
            {
                "id": "stale-running-job-1",
                "name": "rank",
                "status": "running",
                "started_at": "2026-12-18T00:00:00+00:00",
                "log": ["started", "Sedang memproses..."],
                "created_at": "2026-12-18T00:00:00+00:00",
            },
        )
        self.assertEqual(stale["status"], "running")

        # 3. Restart the app -> interrupted running job is marked failed; history preserved.
        self.client.close()
        self.app.state.jobs.shutdown(timeout=2.0)
        restarted_app = create_app(
            password=PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config_path,
            start_scheduler=False,
        )
        self.app = restarted_app
        self.client = TestClient(restarted_app)
        self.csrf = self._login_owner(self.client)

        stale_after = self.client.get("/api/activities/stale-running-job-1").json()
        self.assertEqual(stale_after["status"], "failed")
        self.assertIn("Terputus", stale_after["last_message"])
        self.assertTrue(any("TERPUTUS" in ln for ln in stale_after["log"]))

        act_page = self.client.get("/activity")
        self.assertEqual(act_page.status_code, 200)
        self.assertIn("ingest_html", act_page.text)
        self.assertIn("cv_upload", act_page.text)
        self.assertIn("Terputus", act_page.text)

        # Filter by kind & status works.
        filtered = self.client.get("/api/activities?kind=ingest_html&status=succeeded").json()
        self.assertEqual(len(filtered["activities"]), 1)
        self.assertEqual(filtered["activities"][0]["name"], "ingest_html")
        self.assertEqual(filtered["activities"][0]["status"], "succeeded")

    def test_activity_isolation_and_retention_cap(self):
        c1 = TestClient(self.app)
        c2 = TestClient(self.app)
        self.addCleanup(c1.close)
        self.addCleanup(c2.close)

        u1, csrf1 = self._register_user(c1, name="User One", email="u1@example.com")
        u2, _ = self._register_user(c2, name="User Two", email="u2@example.com")

        # User 1 imports HTML -> only visible to User 1
        res = c1.post(
            "/scrape/ingest-html",
            data={"csrf_token": csrf1},
            files={"html_file": ("j.html", SAMPLE_HTML_POSTING, "text/html")},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)

        u1_acts = c1.get("/api/activities").json()["activities"]
        u2_acts = c2.get("/api/activities").json()["activities"]
        self.assertEqual(len(u1_acts), 1)
        self.assertEqual(u2_acts, [])
        self.assertEqual(c2.get(f"/api/activities/{u1_acts[0]['id']}").status_code, 404)

        # Retention pruning enforces limit per user
        self.assertEqual(saas_db.ACTIVITY_RETENTION_LIMIT, 500)
        for idx in range(7):
            saas_db.record_instant_activity(
                self.root,
                u2,
                name="rank",
                status="succeeded",
                last_message=f"rank-{idx}",
                retention_limit=5,
            )
        kept = saas_db.list_activities(self.root, u2, limit=50)
        self.assertEqual(len(kept), 5)
        self.assertEqual(kept[0]["last_message"], "rank-6")

    def test_per_row_chain_runs_targeted_rank_from_manual_html_through_drafted(self):
        # Seed one manual_html posting AND another unrelated new posting in seen_jobs.json
        ing = self.client.post(
            "/scrape/ingest-html",
            data={"csrf_token": self.csrf},
            files={"html_file": ("job.html", SAMPLE_HTML_POSTING, "text/html")},
            follow_redirects=False,
        )
        self.assertEqual(ing.status_code, 303)

        doc, seen = workflow_state.load_state(self.root)
        target_key = next(iter(seen.keys()))
        # Mark it unreachable as if auto-fetch failed earlier, keeping manual_html raw_capture_path intact.
        seen[target_key]["status"] = "unreachable"
        seen["other_unrelated_job"] = {
            "title": "Other Role",
            "company": "Other Co",
            "url": "https://other.example.com/jobs/2",
            "status": "new",
            "portal": "example",
        }
        workflow_state._write_state_atomic(self.root / "job_scraper" / "seen_jobs.json", doc)

        scrape_html = self.client.get("/scrape").text
        self.assertIn("Process job", scrape_html)
        self.assertIn('aria-label="Process job" title="Process job"', scrape_html)
        self.assertIn('button--secondary button--icon button--sm', scrape_html)

        provider = ScriptedProvider(
            [
                # Stage 1: Targeted rank returns high shortlist score without WebFetch
                assistant_call(
                    "rank-1",
                    "RankApply",
                    {
                        "results": [
                            {
                                "key": target_key,
                                "status": "scored",
                                "scores": {
                                    "technical": 88,
                                    "experience": 82,
                                    "behavioral": 78,
                                    "career": 90,
                                },
                                "location_verdict": "PASS",
                                "language_gate": "PASS",
                            }
                        ]
                    },
                ),
                FINAL_OK,
                # Stage 2: Apply writes CV + Cover Letter and records drafted application
                assistant_call("apply-1", "WriteArtifact", {"file_path": "cv/main_be.tex", "content": CV_TEX}),
                assistant_call(
                    "apply-2", "WriteArtifact", {"file_path": "cover_letters/cover_be.tex", "content": COVER_TEX}
                ),
                assistant_call(
                    "apply-3",
                    "RecordApplication",
                    {
                        "decision": "applied",
                        "company": "Example Karya",
                        "role": "Backend Engineer",
                        "cv_file": "cv/main_be.tex",
                        "cover_letter_file": "cover_letters/cover_be.tex",
                        "fit_rating": 86,
                        "source": "https://careers.example.com/jobs/be-101",
                    },
                ),
                FINAL_OK,
            ]
        )

        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test"}, clear=False), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda cfg: provider
        ), mock.patch.object(
            web, "_fetch_to_file", side_effect=AssertionError("Must not refetch stored manual_html")
        ):
            proc = self.client.post(
                f"/scrape/jobs/{target_key}/process",
                data={"csrf_token": self.csrf},
                follow_redirects=False,
            )
            self.assertEqual(proc.status_code, 303)
            job_id = proc.headers["location"].split("job=")[-1]
            rec = self._wait_job(job_id)

        self.assertEqual(rec["status"], "done", rec)
        self.assertEqual(rec["result"]["approval_status"], "drafted")

        # Unrelated job stays untouched at status="new"
        _, after_seen = workflow_state.load_state(self.root)
        self.assertEqual(after_seen[target_key]["status"], "ranked")
        self.assertEqual(after_seen["other_unrelated_job"]["status"], "new")

        # Application is drafted (NOT automatically approved or sent)
        apps = approvals.list_applications(self.root, user_id=saas_db.OWNER_USER_ID, db_root=self.root)
        self.assertEqual(len(apps), 1)
        self.assertEqual(apps[0]["status"], "drafted")
        self.assertIsNone(apps[0]["applied_at"])

        # Persistent activity log recorded full lifecycle & stages
        act = self.client.get(f"/api/activities/{job_id}").json()
        self.assertEqual(act["status"], "succeeded")
        self.assertEqual(act["job_key"], target_key)
        self.assertIn("drafted", act["last_message"])

        # Scrape table shows drafted status + activity icon in the actions column
        updated_scrape = self.client.get("/scrape").text
        self.assertIn("drafted", updated_scrape)
        self.assertEqual(updated_scrape.count(f"/activity?id={job_id}"), 1)
        action_groups = re.findall(
            r'<div class="scrape-action-group">(.*?)</div>', updated_scrape, re.S
        )
        actions = next(
            (group for group in action_groups if job_id in group), None
        )
        self.assertIsNotNone(actions)
        self.assertIn(f'href="/activity?id={job_id}"', actions)
        self.assertIn('aria-label="View activity details"', actions)
        self.assertIn('title="View activity details"', actions)
        self.assertIn('aria-label="Review draft" title="Review draft"', actions)
        self.assertIn('aria-label="Delete job" title="Delete job"', actions)
        self.assertNotIn("Activity details</a>", updated_scrape)

    def test_not_shortlisted_stops_after_rank_with_reason(self):
        ing = self.client.post(
            "/scrape/ingest-html",
            data={"csrf_token": self.csrf},
            files={"html_file": ("job.html", SAMPLE_HTML_POSTING, "text/html")},
            follow_redirects=False,
        )
        self.assertEqual(ing.status_code, 303)
        _, seen = workflow_state.load_state(self.root)
        target_key = next(iter(seen.keys()))

        provider = ScriptedProvider(
            [
                assistant_call(
                    "rank-low",
                    "RankApply",
                    {
                        "results": [
                            {
                                "key": target_key,
                                "status": "scored",
                                "scores": {
                                    "technical": 35,
                                    "experience": 40,
                                    "behavioral": 45,
                                    "career": 30,
                                },
                                "location_verdict": "FAIL",
                                "language_gate": "PASS",
                            }
                        ]
                    },
                ),
                FINAL_OK,
            ]
        )
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test"}, clear=False), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda cfg: provider
        ):
            proc = self.client.post(
                f"/scrape/jobs/{target_key}/process",
                data={"csrf_token": self.csrf},
                follow_redirects=False,
            )
            job_id = proc.headers["location"].split("job=")[-1]
            rec = self._wait_job(job_id)

        self.assertEqual(rec["status"], "done", rec)
        self.assertEqual(rec["result"]["outcome"], "not_shortlisted")
        self.assertFalse(rec["result"]["apply_done"])
        self.assertEqual(approvals.list_applications(self.root, user_id=saas_db.OWNER_USER_ID, db_root=self.root), [])

        act = self.client.get(f"/api/activities/{job_id}").json()
        self.assertEqual(act["status"], "succeeded")
        self.assertIn("location", act["last_message"].lower())

        scrape_html = self.client.get("/scrape").text
        self.assertIn("location:", scrape_html.lower())

    def test_mid_chain_failure_resumes_from_failed_stage_without_repeating_rank(self):
        ing = self.client.post(
            "/scrape/ingest-html",
            data={"csrf_token": self.csrf},
            files={"html_file": ("job.html", SAMPLE_HTML_POSTING, "text/html")},
            follow_redirects=False,
        )
        self.assertEqual(ing.status_code, 303)
        _, seen = workflow_state.load_state(self.root)
        target_key = next(iter(seen.keys()))

        class _ApplyTimeoutProvider(ScriptedProvider):
            def __init__(self, replies):
                super().__init__(replies)
                self.rank_calls = 0

            def chat(self, messages, **kwargs):
                res = super().chat(messages, **kwargs)
                if isinstance(res, Exception):
                    raise res
                return res

        # First run: Stage 1 (rank) succeeds, Stage 2 (apply) hits TimeoutError!
        provider1 = _ApplyTimeoutProvider(
            [
                assistant_call(
                    "r1",
                    "RankApply",
                    {
                        "results": [
                            {
                                "key": target_key,
                                "status": "scored",
                                "scores": {
                                    "technical": 90,
                                    "experience": 85,
                                    "behavioral": 80,
                                    "career": 88,
                                },
                                "location_verdict": "PASS",
                                "language_gate": "PASS",
                            }
                        ]
                    },
                ),
                FINAL_OK,
                TimeoutError("LLM request timed out after 30s"),
            ]
        )
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test"}, clear=False), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda cfg: provider1
        ):
            proc1 = self.client.post(
                f"/scrape/jobs/{target_key}/process",
                data={"csrf_token": self.csrf},
                follow_redirects=False,
            )
            job1 = proc1.headers["location"].split("job=")[-1]
            rec1 = self._wait_job(job1)

        self.assertEqual(rec1["status"], "error", rec1)
        self.assertEqual(rec1["result"]["failed_stage"], "apply")
        self.assertTrue(rec1["result"]["rank_done"])
        self.assertIn("timed out", rec1["result"]["error"].lower())

        scrape_after_fail = self.client.get("/scrape").text
        self.assertIn("failed (apply)", scrape_after_fail.lower())
        self.assertIn("Process job", scrape_after_fail)

        # Second run (Retry): provider ONLY has apply replies! If rank ran again, ScriptedProvider would crash!
        provider2 = ScriptedProvider(
            [
                assistant_call("a1", "WriteArtifact", {"file_path": "cv/main_be.tex", "content": CV_TEX}),
                assistant_call("a2", "WriteArtifact", {"file_path": "cover_letters/cover_be.tex", "content": COVER_TEX}),
                assistant_call(
                    "a3",
                    "RecordApplication",
                    {
                        "decision": "applied",
                        "company": "Example Karya",
                        "role": "Backend Engineer",
                        "cv_file": "cv/main_be.tex",
                        "cover_letter_file": "cover_letters/cover_be.tex",
                        "fit_rating": 86,
                        "source": "https://careers.example.com/jobs/be-101",
                    },
                ),
                FINAL_OK,
            ]
        )
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test"}, clear=False), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda cfg: provider2
        ):
            proc2 = self.client.post(
                f"/scrape/jobs/{target_key}/process",
                data={"csrf_token": self.csrf},
                follow_redirects=False,
            )
            job2 = proc2.headers["location"].split("job=")[-1]
            rec2 = self._wait_job(job2)

        self.assertEqual(rec2["status"], "done", rec2)
        self.assertEqual(rec2["result"]["approval_status"], "drafted")
        self.assertIn("drafted", self.client.get("/scrape").text)

    def test_exhausted_quota_stops_chain_cleanly_at_apply(self):
        user_client = TestClient(self.app)
        self.addCleanup(user_client.close)
        uid, u_csrf = self._register_user(user_client, name="Free User", email="free@example.com")
        t_root = tenants.tenant_root(self.root, uid)
        (t_root / "tools").mkdir(parents=True, exist_ok=True)
        for p in (self.root / "tools").glob("*.py"):
            (t_root / "tools" / p.name).write_bytes(p.read_bytes())
        (t_root / ".claude" / "skills" / "job-application-assistant").mkdir(parents=True, exist_ok=True)
        (t_root / ".claude" / "skills" / "job-application-assistant" / "01-candidate-profile.md").write_text(
            "# Candidate Profile\nName: Free User\n", encoding="utf-8"
        )
        (t_root / ".claude" / "skills" / "job-application-assistant" / "04-job-evaluation.md").write_text(
            "# Scoring\n", encoding="utf-8"
        )
        (t_root / ".claude" / "commands").mkdir(parents=True, exist_ok=True)
        for cmd in ("rank", "apply"):
            (t_root / ".claude" / "commands" / f"{cmd}.md").write_text(f"{cmd}", encoding="utf-8")

        # Exhaust the user's monthly application limit.
        limit = billing.get_billing_summary(self.root, uid)["quota"]["applications_limit"]
        billing.record_usage(self.root, uid, applications_sent=limit)

        ing = user_client.post(
            "/scrape/ingest-html",
            data={"csrf_token": u_csrf},
            files={"html_file": ("job.html", SAMPLE_HTML_POSTING, "text/html")},
            follow_redirects=False,
        )
        self.assertEqual(ing.status_code, 303)
        _, seen = workflow_state.load_state(t_root)
        target_key = next(iter(seen.keys()))

        # Rank runs & shortlists -> apply must stop cleanly before LLM due to quota!
        provider = ScriptedProvider(
            [
                assistant_call(
                    "rank-free",
                    "RankApply",
                    {
                        "results": [
                            {
                                "key": target_key,
                                "status": "scored",
                                "scores": {
                                    "technical": 88,
                                    "experience": 82,
                                    "behavioral": 78,
                                    "career": 90,
                                },
                                "location_verdict": "PASS",
                                "language_gate": "PASS",
                            }
                        ]
                    },
                ),
                FINAL_OK,
            ]
        )
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "test"}, clear=False), mock.patch(
            "jobsearch.cli.OpenAICompatibleProvider", side_effect=lambda cfg: provider
        ):
            proc = user_client.post(
                f"/scrape/jobs/{target_key}/process",
                data={"csrf_token": u_csrf},
                follow_redirects=False,
            )
            self.assertEqual(proc.status_code, 303)
            job_id = proc.headers["location"].split("job=")[-1]
            rec = self._wait_job(job_id, client=user_client)

        self.assertEqual(rec["status"], "error", rec)
        self.assertEqual(rec["result"]["failed_stage"], "apply")
        self.assertTrue(rec["result"].get("quota_exhausted"))
        self.assertIn("quota", rec["result"]["error"].lower())

        act = user_client.get(f"/api/activities/{job_id}").json()
        self.assertEqual(act["status"], "failed")
        self.assertIn("quota", act["last_message"].lower())


if __name__ == "__main__":
    unittest.main()
