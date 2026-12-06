"""Tests for Fase 4.2a: Per-job skill gap analysis, honesty rules, portal UI, and tenant isolation."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal import approvals, saas_db, tenants, upskill_gap
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    approvals = None  # type: ignore[assignment]
    saas_db = None  # type: ignore[assignment]
    tenants = None  # type: ignore[assignment]
    upskill_gap = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "gap-owner-password"
SECRET = "gap-test-secret"

DUMMY_POSTING_WITH_LEVELS_AND_UNSTATED = """
PT Nusantara Cloud — Senior Backend Engineer (Remote ASEAN)

Requirements:
- 3+ years building APIs with Python
- Experience with FastAPI in production
- Docker
- Kubernetes

Nice to have:
- GraphQL
"""


class _FakeProvider:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.calls: list[list[dict]] = []

    def chat(self, messages, **_kwargs):
        self.calls.append(messages)
        return {"role": "assistant", "content": json.dumps(self.payload, ensure_ascii=False)}


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalUpskillGapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = make_repo(self.tmp.name)
        self.config = self.root / "config.toml"
        self.config.write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
        self.app = create_app(
            password=OWNER_PASSWORD,
            secret=SECRET,
            root=self.root,
            config_path=self.config,
            start_scheduler=False,
        )

    def _register_budi(self, email: str = "budi.gap@example.test") -> tuple[TestClient, str, str, str]:
        client = TestClient(self.app)
        self.addCleanup(client.close)
        reg_csrf = csrf_token(client, "/register")
        res = post_csrf(
            client,
            "/register",
            reg_csrf,
            {"name": "Budi Santoso", "email": email, "password": "dummy-password-123"},
            follow_redirects=False,
        )
        self.assertEqual(res.status_code, 303)
        uid = client.get("/api/me").json()["user"]["id"]
        t_root = tenants.tenant_root(self.root, uid)

        saas_db.update_profile(
            self.root,
            uid,
            {
                "name": "Budi Santoso",
                "email": email,
                "location": "Jakarta, Indonesia",
                "summary": "Backend engineer fokus pada Python dan FastAPI.",
                "skills": ["Python", "FastAPI", "Docker (basic)"],
                "experience": [
                    {
                        "company": "PT Karya Dummy",
                        "role": "Backend Engineer",
                        "period": "2023-2026",
                        "highlights": [
                            "Built backend services with Python and FastAPI for internal tools."
                        ],
                        "skills": ["Python", "FastAPI"],
                    }
                ],
            },
        )
        draft = approvals.record_draft(
            t_root,
            company="PT Nusantara Cloud",
            role="Senior Backend Engineer",
            url="https://example.test/jobs/nusantara-be",
            user_id=uid,
            db_root=self.root,
        )
        approvals.approve_application(t_root, draft["id"], user_id=uid, db_root=self.root)
        return client, uid, draft["id"], csrf_token(client, "/skill-gaps")

    def test_gap_analysis_matches_known_skills_classifies_severity_and_links_from_apply(self):
        client, uid, app_id, csrf = self._register_budi()

        # Application review card on /apply links to /skill-gaps
        apply_html = client.get("/apply").text
        self.assertIn("/skill-gaps?company=PT%20Nusantara%20Cloud", apply_html)

        # Mock LLM returns accurate structured gap + matched output via jobsearch/provider.py
        fake_llm = _FakeProvider(
            {
                "gaps": [
                    {
                        "skill": "Kubernetes",
                        "required_level": "tidak disebut",
                        "candidate_level": "belum pernah",
                        "importance": "wajib",
                        "severity": "kritis",
                        "evidence": "Syarat wajib lowongan; tidak ada di profil.",
                    },
                    {
                        "skill": "Docker",
                        "required_level": "tidak disebut",
                        "candidate_level": "punya dasar",
                        "importance": "wajib",
                        "severity": "sedang",
                        "evidence": "Tercatat Docker (basic) di profil.",
                    },
                    {
                        "skill": "GraphQL",
                        "required_level": "tidak disebut",
                        "candidate_level": "belum pernah",
                        "importance": "nice-to-have",
                        "severity": "ringan",
                        "evidence": "Masuk bagian Nice to have.",
                    },
                ],
                "matched_skills": [
                    {
                        "skill": "Python",
                        "required_level": "3+ years",
                        "candidate_level": "pernah pakai",
                        "importance": "wajib",
                        "evidence": "Dipakai di PT Karya Dummy.",
                    },
                    {
                        "skill": "FastAPI",
                        "required_level": "production",
                        "candidate_level": "pernah pakai",
                        "importance": "wajib",
                        "evidence": "Dipakai di PT Karya Dummy.",
                    },
                ],
            }
        )

        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "dummy-key"}, clear=False), mock.patch(
            "jobsearch.provider.OpenAICompatibleProvider", side_effect=lambda cfg: fake_llm
        ):
            res = post_csrf(
                client,
                "/skill-gaps/analyze",
                csrf,
                {"job_index": "0", "posting_text": DUMMY_POSTING_WITH_LEVELS_AND_UNSTATED},
                follow_redirects=False,
            )
            self.assertEqual(res.status_code, 303)
            self.assertIn("gap=pt_nusantara_cloud_senior_backend_engineer", res.headers["location"])

        self.assertEqual(len(fake_llm.calls), 1)
        data = client.get("/api/skill-gaps/pt_nusantara_cloud_senior_backend_engineer").json()
        self.assertEqual(data["analysis_source"], "llm")
        self.assertEqual(data["summary"]["critical"], 1)
        self.assertEqual(data["summary"]["medium"], 1)
        self.assertEqual(data["summary"]["light"], 1)
        self.assertEqual(data["summary"]["matched_count"], 2)

        gap_map = {g["skill"]: g for g in data["gaps"]}
        matched_names = {m["skill"] for m in data["matched_skills"]}
        self.assertEqual(matched_names, {"Python", "FastAPI"})
        self.assertNotIn("Python", gap_map)
        self.assertNotIn("FastAPI", gap_map)

        self.assertEqual(gap_map["Kubernetes"]["severity"], "kritis")
        self.assertEqual(gap_map["Kubernetes"]["candidate_level"], "belum pernah")
        self.assertEqual(gap_map["Kubernetes"]["required_level"], "tidak disebut")
        self.assertEqual(gap_map["Docker"]["severity"], "sedang")
        self.assertEqual(gap_map["Docker"]["candidate_level"], "punya dasar")
        self.assertEqual(gap_map["GraphQL"]["severity"], "ringan")

        # UI renders summary, gap table, matched skills, and preserves /upskill 404
        html = client.get("/skill-gaps?gap=pt_nusantara_cloud_senior_backend_engineer").text
        self.assertIn("Kubernetes", html)
        self.assertIn("tidak disebut", html)
        self.assertIn("Skill yang Sudah Cocok", html)
        self.assertEqual(client.get("/upskill").status_code, 404)

    def test_honesty_validator_blocks_guessed_levels_and_hallucinated_matches(self):
        client, uid, app_id, csrf = self._register_budi("budi.honesty@example.test")

        # Posting intentionally omits level for Kubernetes and AWS
        posting_no_levels = """
        Requirements:
        - Python
        - Kubernetes
        - AWS
        """
        # Dishonest/hallucinating LLM guesses levels ("5+ years", "Senior") and claims candidate knows Kubernetes
        dishonest_llm = _FakeProvider(
            {
                "gaps": [
                    {
                        "skill": "AWS",
                        "required_level": "5+ years",
                        "candidate_level": "punya dasar",
                        "importance": "wajib",
                        "severity": "sedang",
                        "evidence": "Guessed by LLM.",
                    }
                ],
                "matched_skills": [
                    {
                        "skill": "Kubernetes",
                        "required_level": "Senior",
                        "candidate_level": "pernah pakai",
                        "importance": "wajib",
                        "evidence": "Hallucinated match.",
                    }
                ],
            }
        )

        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "dummy-key"}, clear=False), mock.patch(
            "jobsearch.provider.OpenAICompatibleProvider", side_effect=lambda cfg: dishonest_llm
        ):
            res = client.post(
                "/api/skill-gaps/analyze",
                headers={"X-CSRF-Token": csrf},
                json={"app_id": app_id, "posting_text": posting_no_levels},
            )
            self.assertEqual(res.status_code, 200)
            data = res.json()

        gap_map = {g["skill"]: g for g in data["gaps"]}
        # Guessed levels must be reset to "tidak disebut", and unowned skills forced to "belum pernah" + "kritis"
        self.assertEqual(gap_map["AWS"]["required_level"], "tidak disebut")
        self.assertEqual(gap_map["AWS"]["candidate_level"], "belum pernah")
        self.assertEqual(gap_map["AWS"]["severity"], "kritis")
        self.assertIn("Kubernetes", gap_map)
        self.assertEqual(gap_map["Kubernetes"]["required_level"], "tidak disebut")
        self.assertEqual(gap_map["Kubernetes"]["candidate_level"], "belum pernah")
        self.assertEqual(gap_map["Kubernetes"]["severity"], "kritis")
        self.assertEqual(data["matched_skills"], [])

    def test_multi_user_isolation_for_skill_gap_analyses(self):
        client_a, uid_a, app_id_a, csrf_a = self._register_budi("budi.gap.a@example.test")
        with mock.patch.dict(os.environ, {}, clear=True):
            created = client_a.post(
                "/api/skill-gaps/analyze",
                headers={"X-CSRF-Token": csrf_a},
                json={"app_id": app_id_a, "posting_text": DUMMY_POSTING_WITH_LEVELS_AND_UNSTATED},
            )
        self.assertEqual(created.status_code, 200)
        gap_key = created.json()["gap_key"]

        # User B registers and cannot see or query User A's analysis
        client_b = TestClient(self.app)
        self.addCleanup(client_b.close)
        reg_csrf = csrf_token(client_b, "/register")
        post_csrf(
            client_b,
            "/register",
            reg_csrf,
            {"name": "Siti Rahma", "email": "siti.gap.b@example.test", "password": "dummy-password-123"},
            follow_redirects=False,
        )
        csrf_b = csrf_token(client_b, "/profile")

        self.assertEqual(client_b.get("/api/skill-gaps").json()["count"], 0)
        self.assertEqual(client_b.get(f"/api/skill-gaps/{gap_key}").status_code, 404)
        self.assertEqual(
            client_b.post(
                "/api/skill-gaps/analyze",
                headers={"X-CSRF-Token": csrf_b},
                json={"app_id": app_id_a, "posting_text": DUMMY_POSTING_WITH_LEVELS_AND_UNSTATED},
            ).status_code,
            404,
        )
        html_b = client_b.get(f"/skill-gaps?gap={gap_key}").text
        self.assertNotIn("PT Nusantara Cloud", html_b)
        self.assertIn("tidak ditemukan pada akun Anda", html_b)


if __name__ == "__main__":
    unittest.main()
