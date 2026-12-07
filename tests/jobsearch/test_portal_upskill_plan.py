"""Tests for Fase 4.2b: Prioritized learning plans, source honesty, progress tracking, and isolation."""

from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal import approvals, saas_db, tenants, upskill_plan
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    approvals = None  # type: ignore[assignment]
    saas_db = None  # type: ignore[assignment]
    tenants = None  # type: ignore[assignment]
    upskill_plan = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "plan-owner-password"
SECRET = "plan-test-secret"


class _FakePlanProvider:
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
class PortalUpskillPlanTest(unittest.TestCase):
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

    def _seed_user_with_4_2a_gaps(
        self, email: str = "budi.plan@example.test"
    ) -> tuple[TestClient, str, str, str]:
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

        draft = approvals.record_draft(
            t_root,
            company="PT Nusantara Cloud",
            role="Platform Engineer",
            url="https://example.test/jobs/nusantara-plat",
            user_id=uid,
            db_root=self.root,
        )
        approvals.approve_application(t_root, draft["id"], user_id=uid, db_root=self.root)

        gap_key = "pt_nusantara_cloud_platform_engineer"
        saas_db.upsert_skill_gap_analysis(
            self.root,
            uid,
            {
                "gap_key": gap_key,
                "app_id": draft["id"],
                "company": "PT Nusantara Cloud",
                "role": "Platform Engineer",
                "url": "https://example.test/jobs/nusantara-plat",
                "posting_hash": "hash42a",
                "profile_version": 1,
                "analysis_source": "llm",
                "summary": {"critical": 2, "medium": 1, "light": 1, "total_gaps": 4, "matched_count": 1},
                "gaps": [
                    {
                        "skill": "Kubernetes",
                        "required_level": "tidak disebut",
                        "candidate_level": "belum pernah",
                        "importance": "wajib",
                        "severity": "kritis",
                        "evidence": "Syarat wajib lowongan.",
                    },
                    {
                        "skill": "ZyxelFlow Engine",
                        "required_level": "tidak disebut",
                        "candidate_level": "belum pernah",
                        "importance": "wajib",
                        "severity": "kritis",
                        "evidence": "Tool internal khusus di lowongan.",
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
                        "required_level": "tidak disebut",
                        "candidate_level": "pernah pakai",
                        "importance": "wajib",
                        "evidence": "Dipakai di pengalaman kerja.",
                    }
                ],
            },
        )
        return client, uid, gap_key, csrf_token(client, f"/skill-gaps?gap={gap_key}")

    def test_learning_plan_ordering_dependencies_and_source_honesty(self):
        client, uid, gap_key, csrf = self._seed_user_with_4_2a_gaps()
        analysis_before = saas_db.get_skill_gap_analysis(self.root, uid, gap_key)

        # Mock LLM intentionally injects a guessed URL & ungrounded certification to test sanitizer
        fake_llm = _FakePlanProvider(
            {
                "recommendations": [
                    {
                        "skill": "Kubernetes",
                        "topics": [
                            "Pod, Deployment, dan Service dasar",
                            "ConfigMap, Secret, serta health probe",
                        ],
                        "learning_sequence": [
                            "1. Pahami Pod & Deployment di cluster lokal",
                            "2. Konfigurasi Service, ConfigMap, dan readiness probe",
                        ],
                        "effort_estimate": "12-16 jam",
                        "resource_types": [
                            "Dokumentasi resmi Kubernetes https://kubernetes.io/fake-course",
                            "Wajib punya sertifikat CKA untuk melamar",
                        ],
                        "depends_on": ["Docker"],
                    },
                    {
                        "skill": "Docker",
                        "topics": [
                            "Image, container, dan Dockerfile",
                            "Docker Compose dan volume persisten",
                        ],
                        "learning_sequence": [
                            "1. Bangun Dockerfile untuk API lokal",
                            "2. Jalankan multi-container dengan Docker Compose",
                        ],
                        "effort_estimate": "Estimasi kasar: 5-8 jam",
                        "resource_types": [
                            "Dokumentasi resmi Docker www.docker-fake.example",
                            "Latihan proyek kecil containerize FastAPI",
                        ],
                        "depends_on": [],
                    },
                    {
                        "skill": "GraphQL",
                        "topics": [
                            "Schema, Query, dan Mutation dasar",
                            "Resolver dan pencegahan N+1 query",
                        ],
                        "learning_sequence": [
                            "1. Tulis schema GraphQL sederhana",
                            "2. Uji query dan mutation",
                        ],
                        "effort_estimate": "4-6 jam",
                        "resource_types": ["Dokumentasi resmi GraphQL", "Proyek latihan kecil"],
                        "depends_on": [],
                    },
                ]
            }
        )

        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "dummy-key"}, clear=False), mock.patch(
            "jobsearch.provider.OpenAICompatibleProvider", side_effect=lambda cfg: fake_llm
        ):
            res = post_csrf(
                client,
                f"/skill-gaps/{gap_key}/plan",
                csrf,
                follow_redirects=False,
            )
            self.assertEqual(res.status_code, 303)

        self.assertEqual(len(fake_llm.calls), 1)
        plan = client.get(f"/api/skill-gaps/{gap_key}/plan").json()
        self.assertEqual(plan["plan_source"], "llm")
        items = plan["items"]
        self.assertEqual(len(items), 4)

        # Dependency & severity order: Docker MUST precede Kubernetes; GraphQL (ringan) MUST be last
        skills_order = [it["skill"] for it in items]
        self.assertLess(skills_order.index("Docker"), skills_order.index("Kubernetes"))
        self.assertEqual(skills_order[-1], "GraphQL")

        item_by_skill = {it["skill"]: it for it in items}
        self.assertIn("Docker", item_by_skill["Kubernetes"]["depends_on"])
        self.assertIn("Ketergantungan", item_by_skill["Kubernetes"]["dependency_note"])

        # Source honesty: ZERO URLs anywhere in recommendations, ZERO ungrounded cert claims, rough estimate phrasing
        for it in items:
            blob = json.dumps(it, ensure_ascii=False)
            self.assertIsNone(re.search(r"https?://|www\.", blob, re.I), f"Guessed URL leaked in {blob}")
            self.assertNotIn("sertifikat CKA", blob)
            self.assertIn("estimasi", it["effort_estimate"].lower())
            self.assertGreaterEqual(len(it["topics"]), 2)
            self.assertGreaterEqual(len(it["resource_types"]), 2)

        # Unknown skill (ZyxelFlow Engine) gets resource types without guessed URL
        zyxel = item_by_skill["ZyxelFlow Engine"]
        self.assertTrue(any("Dokumentasi resmi" in r or "Tutorial" in r for r in zyxel["resource_types"]))

        # 4.2a analysis was NOT modified
        analysis_after = saas_db.get_skill_gap_analysis(self.root, uid, gap_key)
        self.assertEqual(analysis_before["gaps"], analysis_after["gaps"])

    def test_progress_tracking_persists_without_mutating_4_2a_analysis(self):
        client, uid, gap_key, csrf = self._seed_user_with_4_2a_gaps("budi.prog@example.test")
        analysis_before = saas_db.get_skill_gap_analysis(self.root, uid, gap_key)

        with mock.patch.dict(os.environ, {}, clear=True):
            client.post(f"/api/skill-gaps/{gap_key}/plan", headers={"X-CSRF-Token": csrf})

        # Initially all items are belum_mulai
        plan0 = client.get(f"/api/skill-gaps/{gap_key}/plan").json()
        self.assertEqual(plan0["progress_counts"]["belum_mulai"], 4)

        # Mark docker -> sedang_dipelajari via HTML form, kubernetes -> selesai via API
        res_form = post_csrf(
            client,
            f"/skill-gaps/{gap_key}/progress",
            csrf,
            {"skill_key": "docker", "status": "sedang_dipelajari"},
            follow_redirects=False,
        )
        self.assertEqual(res_form.status_code, 303)

        res_api = client.post(
            f"/api/skill-gaps/{gap_key}/progress",
            headers={"X-CSRF-Token": csrf},
            json={"skill_key": "kubernetes", "status": "selesai"},
        )
        self.assertEqual(res_api.status_code, 200)
        self.assertEqual(res_api.json()["status"], "selesai")

        plan1 = client.get(f"/api/skill-gaps/{gap_key}/plan").json()
        self.assertEqual(plan1["progress_counts"]["selesai"], 1)
        self.assertEqual(plan1["progress_counts"]["sedang_dipelajari"], 1)
        self.assertEqual(plan1["progress_counts"]["belum_mulai"], 2)

        html = client.get(f"/skill-gaps?gap={gap_key}").text
        self.assertIn("Rekomendasi Belajar per Celah", html)
        self.assertIn("Sedang dipelajari", html)
        self.assertIn("Selesai", html)

        # Marking selesai MUST NOT alter 4.2a gap analysis
        analysis_after = saas_db.get_skill_gap_analysis(self.root, uid, gap_key)
        self.assertEqual(analysis_before["gaps"], analysis_after["gaps"])
        self.assertEqual(analysis_before["summary"], analysis_after["summary"])

    def test_multi_user_isolation_for_learning_plans_and_progress(self):
        client_a, uid_a, gap_key, csrf_a = self._seed_user_with_4_2a_gaps("budi.plan.a@example.test")
        with mock.patch.dict(os.environ, {}, clear=True):
            client_a.post(f"/api/skill-gaps/{gap_key}/plan", headers={"X-CSRF-Token": csrf_a})
            client_a.post(
                f"/api/skill-gaps/{gap_key}/progress",
                headers={"X-CSRF-Token": csrf_a},
                json={"skill_key": "docker", "status": "selesai"},
            )

        # User B registers and attempts cross-user access
        client_b = TestClient(self.app)
        self.addCleanup(client_b.close)
        reg_csrf = csrf_token(client_b, "/register")
        post_csrf(
            client_b,
            "/register",
            reg_csrf,
            {"name": "Siti Rahma", "email": "siti.plan.b@example.test", "password": "dummy-password-123"},
            follow_redirects=False,
        )
        csrf_b = csrf_token(client_b, "/profile")

        self.assertEqual(client_b.get(f"/api/skill-gaps/{gap_key}/plan").status_code, 404)
        self.assertEqual(
            client_b.post(
                f"/api/skill-gaps/{gap_key}/plan",
                headers={"X-CSRF-Token": csrf_b},
            ).status_code,
            404,
        )
        self.assertEqual(
            client_b.post(
                f"/api/skill-gaps/{gap_key}/progress",
                headers={"X-CSRF-Token": csrf_b},
                json={"skill_key": "docker", "status": "belum_mulai"},
            ).status_code,
            404,
        )
        html_b = client_b.get(f"/skill-gaps?gap={gap_key}").text
        self.assertNotIn("ZyxelFlow Engine", html_b)
        self.assertIn("tidak ditemukan pada akun Anda", html_b)


if __name__ == "__main__":
    unittest.main()
