"""Tests for Fase 4.1b: Answer practice feedback, history, best-answer flag, mock interview, and isolation."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

try:
    from fastapi.testclient import TestClient
    from portal import approvals, interview_practice, interview_prep, saas_db, tenants
    from portal.app import create_app

    PORTAL_READY = True
except ModuleNotFoundError:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    approvals = None  # type: ignore[assignment]
    interview_practice = None  # type: ignore[assignment]
    interview_prep = None  # type: ignore[assignment]
    saas_db = None  # type: ignore[assignment]
    tenants = None  # type: ignore[assignment]
    create_app = None  # type: ignore[assignment]
    PORTAL_READY = False

from .helpers import csrf_token, make_repo, post_csrf

OWNER_PASSWORD = "practice-owner-password"
SECRET = "practice-test-secret"

DUMMY_POSTING = """
PT Nusantara Cloud builds async billing APIs for startups across Indonesia and ASEAN.
Requirements:
- Backend APIs using Python, FastAPI, and PostgreSQL.
- Automated testing with Pytest and debugging production latency.
"""

WEAK_ANSWER_NO_RESULT = (
    "Saat di PT Nusantara Cloud, saya diminta mengerjakan layanan API pembayaran dengan tim. "
    "Saya membantu menulis beberapa endpoint menggunakan FastAPI dan berdiskusi dengan tim frontend."
)

STRONG_ANSWER_FULL_STAR = (
    "Situasinya saat di PT Nusantara Cloud pada 2024, layanan billing API mengalami lonjakan latensi pada endpoint rekonsiliasi. "
    "Tugas saya sebagai Backend Engineer adalah mengidentifikasi akar masalah dan memperbaiki stabilitasnya sebelum akhir sprint. "
    "Saya memprofilkan query PostgreSQL di FastAPI, menambahkan indeks komposit pada tabel transaksi, serta menulis uji regresi dengan Pytest di CI. "
    "Hasilnya latensi turun sesuai target yang tercatat pada pemantauan tim dan rilis berjalan mulus tanpa insiden ulang. "
    "Pelajaran yang saya ambil adalah selalu menyertakan uji beban ringan sebelum migrasi skema dijalankan."
)


class _ScriptedLLM:
    """Fake OpenAICompatibleProvider verifying jobsearch/provider.py contract."""

    def __init__(self, responses: list[dict]) -> None:
        self._responses = list(responses)
        self.calls: list[list[dict]] = []

    def chat(self, messages, **_kwargs):
        self.calls.append(messages)
        payload = self._responses.pop(0) if self._responses else {}
        return {"role": "assistant", "content": json.dumps(payload, ensure_ascii=False)}


@unittest.skipUnless(
    PORTAL_READY,
    "dependency portal belum terpasang; jalankan python -m pip install -r portal/requirements.txt",
)
class PortalInterviewPracticeTest(unittest.TestCase):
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

    def _register_budi_with_prep(self, email: str = "budi.prac@example.test") -> tuple[TestClient, str, str]:
        client = TestClient(self.app)
        self.addCleanup(client.close)
        token = csrf_token(client, "/register")
        res = post_csrf(
            client,
            "/register",
            token,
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
                "summary": "Backend engineer fokus pada Python, FastAPI, PostgreSQL.",
                "skills": ["Python", "FastAPI", "PostgreSQL", "Pytest"],
                "experience": [
                    {
                        "company": "PT Nusantara Cloud",
                        "role": "Backend Engineer",
                        "period": "2023-2026",
                        "highlights": [
                            "Built billing REST APIs using Python, FastAPI, and PostgreSQL.",
                            "Debugged SQL latency issues and wrote automated Pytest checks.",
                            "Collaborated asynchronously with frontend and product teams.",
                        ],
                        "skills": ["Python", "FastAPI", "PostgreSQL", "Pytest"],
                    }
                ],
            },
        )
        draft = approvals.record_draft(
            t_root,
            company="PT Nusantara Cloud",
            role="Backend Engineer",
            url="https://example.test/jobs/nusantara-be",
            user_id=uid,
            db_root=self.root,
        )
        approvals.approve_application(t_root, draft["id"], user_id=uid, db_root=self.root)
        csrf = csrf_token(client, "/interview")
        created = client.post(
            "/api/interview/prep/generate",
            headers={"X-CSRF-Token": csrf},
            json={"app_id": draft["id"], "stage": "technical", "posting_text": DUMMY_POSTING},
        )
        self.assertEqual(created.status_code, 200)
        return client, uid, created.json()["prep_key"]

    def test_practice_feedback_via_provider_history_and_best_answer(self):
        client, uid, prep_key = self._register_budi_with_prep()
        csrf = csrf_token(client, "/interview")

        fake_llm = _ScriptedLLM(
            [
                {
                    "overall_score": 52,
                    "weakest_aspect": "star_structure",
                    "missing_star_parts": ["Task", "Result"],
                    "scores": {
                        "star_structure": {
                            "score": 2,
                            "present": ["Situation", "Action"],
                            "missing": ["Task", "Result"],
                            "comment": "Task spesifik Anda dan Result terukur belum tertulis.",
                        },
                        "length_pacing": {
                            "score": 2,
                            "word_count": 29,
                            "estimated_seconds": 12,
                            "status": "terlalu_singkat",
                            "comment": "Masih terlalu singkat (~12 detik vs target 1–2 menit).",
                        },
                        "specificity": {
                            "score": 3,
                            "is_specific": False,
                            "comment": "Sebutkan detail endpoint dan metode pengujian.",
                        },
                        "consistency": {
                            "score": 4,
                            "consistent": True,
                            "referenced_star": "PT Nusantara Cloud — Backend Engineer",
                            "comment": "Selaras dengan pengalaman PT Nusantara Cloud.",
                        },
                    },
                    "suggestions": [
                        "Setelah kalimat 'Saya membantu menulis beberapa endpoint menggunakan FastAPI', jelaskan tanggung jawab spesifik Anda (Task) dan dampak nyatanya (Result)."
                    ],
                    "summary": "Skor 52/100. Result dan panjang jawaban perlu dilengkapi.",
                },
                {
                    "overall_score": 90,
                    "weakest_aspect": "length_pacing",
                    "missing_star_parts": [],
                    "scores": {
                        "star_structure": {
                            "score": 5,
                            "present": ["Situation", "Task", "Action", "Result"],
                            "missing": [],
                            "comment": "Struktur STAR lengkap dan runtut.",
                        },
                        "length_pacing": {
                            "score": 4,
                            "word_count": 88,
                            "estimated_seconds": 38,
                            "status": "agak_singkat",
                            "comment": "Sudah jelas; bisa tambah 1 kalimat contoh metrik jika ada.",
                        },
                        "specificity": {
                            "score": 5,
                            "is_specific": True,
                            "comment": "Menyebut FastAPI, PostgreSQL, indeks komposit, dan Pytest.",
                        },
                        "consistency": {
                            "score": 5,
                            "consistent": True,
                            "referenced_star": "PT Nusantara Cloud — Backend Engineer",
                            "comment": "Konsisten penuh dengan profil & STAR 4.1a.",
                        },
                    },
                    "suggestions": [
                        "Pertahankan kalimat penutup pelajaran dan latih pengucapan di kisaran 1–2 menit."
                    ],
                    "summary": "Skor 90/100. Jawaban STAR lengkap, spesifik, dan konsisten.",
                },
            ]
        )

        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "dummy-key"}, clear=False), mock.patch(
            "jobsearch.provider.OpenAICompatibleProvider", side_effect=lambda cfg: fake_llm
        ):
            # Attempt 1: weak answer (missing Task/Result)
            res1 = client.post(
                "/api/interview/practice/evaluate",
                headers={"X-CSRF-Token": csrf},
                json={
                    "prep_key": prep_key,
                    "question_id": "behav_0",
                    "answer_text": WEAK_ANSWER_NO_RESULT,
                },
            )
            self.assertEqual(res1.status_code, 200)
            att1 = res1.json()
            self.assertEqual(att1["feedback_source"], "llm")
            self.assertEqual(att1["overall_score"], 52)
            self.assertIn("Result", att1["feedback"]["missing_star_parts"])
            self.assertEqual(att1["weakest_aspect"], "star_structure")

            # Attempt 2: improved answer via HTML form
            form_res = post_csrf(
                client,
                "/interview/practice",
                csrf,
                {
                    "prep_key": prep_key,
                    "question_id": "behav_0",
                    "answer_text": STRONG_ANSWER_FULL_STAR,
                },
                follow_redirects=False,
            )
            self.assertEqual(form_res.status_code, 303)

        self.assertEqual(len(fake_llm.calls), 2)

        # History is ordered attempt #1 -> #2
        history = client.get(
            f"/api/interview/practice?prep_key={prep_key}&question_id=behav_0"
        ).json()
        self.assertEqual(history["count"], 2)
        self.assertEqual([a["attempt_number"] for a in history["attempts"]], [1, 2])
        self.assertEqual(history["attempts"][1]["overall_score"], 90)

        # Mark attempt #2 as "jawaban terbaik"
        att2_id = history["attempts"][1]["id"]
        best_res = post_csrf(
            client,
            f"/interview/practice/{att2_id}/best",
            csrf,
            follow_redirects=False,
        )
        self.assertEqual(best_res.status_code, 303)

        after_best = client.get(
            f"/api/interview/practice?prep_key={prep_key}&question_id=behav_0"
        ).json()["attempts"]
        self.assertFalse(after_best[0]["is_best"])
        self.assertTrue(after_best[1]["is_best"])

        html = client.get(f"/interview?prep={prep_key}&q=behav_0").text
        self.assertIn("Percobaan #1", html)
        self.assertIn("Percobaan #2", html)
        self.assertIn("Jawaban terbaik", html)

    def test_mock_interview_runs_all_4_1a_questions_and_summarizes_strongest_weakest(self):
        client, uid, prep_key = self._register_budi_with_prep("budi.mock@example.test")
        csrf = csrf_token(client, "/interview")

        # Snapshot 4.1a prep before mock to confirm 4.1a material is NOT modified
        prep_before = client.get(f"/api/interview/prep/{prep_key}").json()
        expected_questions = interview_practice.extract_practice_questions(prep_before)
        self.assertGreaterEqual(len(expected_questions), 8)

        # Start mock session in sequential mode (offline deterministic rubric without OPENAI_API_KEY)
        with mock.patch.dict(os.environ, {}, clear=True):
            start_res = client.post(
                "/api/interview/mock/start",
                headers={"X-CSRF-Token": csrf},
                json={"prep_key": prep_key, "order_mode": "sequential"},
            )
            self.assertEqual(start_res.status_code, 200)
            session = start_res.json()
            session_id = session["id"]
            self.assertEqual(len(session["question_order"]), len(expected_questions))

            # Answer every question: make question 0 strong, others weak/missing Result
            for idx in range(len(expected_questions)):
                answer = STRONG_ANSWER_FULL_STAR if idx == 0 else WEAK_ANSWER_NO_RESULT
                ans_res = client.post(
                    f"/api/interview/mock/{session_id}/answer",
                    headers={"X-CSRF-Token": csrf},
                    json={"answer_text": answer},
                )
                self.assertEqual(ans_res.status_code, 200)
                payload = ans_res.json()

        final_session = payload["session"]
        self.assertEqual(final_session["status"], "completed")
        self.assertEqual(final_session["current_index"], len(expected_questions))
        summary = final_session["summary"]
        self.assertEqual(summary["answered_count"], len(expected_questions))
        self.assertEqual(summary["strongest"]["question_id"], expected_questions[0]["question_id"])
        self.assertGreater(
            summary["strongest"]["overall_score"],
            summary["weakest"]["overall_score"],
        )
        self.assertEqual(summary["most_missing_star_part"], "Result")
        self.assertIn(summary["most_frequent_weak_aspect"], ("length_pacing", "star_structure"))

        # HTML renders completed mock summary without modifying 4.1a material
        html = client.get(f"/interview?prep={prep_key}&mock={session_id}").text
        self.assertIn("Ringkasan Mock Interview", html)
        self.assertIn("Jawaban terkuat", html)
        self.assertIn("Perlu latihan lagi", html)
        prep_after = client.get(f"/api/interview/prep/{prep_key}").json()
        self.assertEqual(prep_before["questions"], prep_after["questions"])
        self.assertEqual(prep_before["star_stories"], prep_after["star_stories"])

    def test_multi_user_isolation_for_practice_attempts_and_mock_sessions(self):
        client_a, uid_a, prep_key = self._register_budi_with_prep("budi.iso@example.test")
        csrf_a = csrf_token(client_a, "/interview")

        with mock.patch.dict(os.environ, {}, clear=True):
            att_a = client_a.post(
                "/api/interview/practice/evaluate",
                headers={"X-CSRF-Token": csrf_a},
                json={
                    "prep_key": prep_key,
                    "question_id": "behav_0",
                    "answer_text": STRONG_ANSWER_FULL_STAR,
                },
            ).json()
            mock_a = client_a.post(
                "/api/interview/mock/start",
                headers={"X-CSRF-Token": csrf_a},
                json={"prep_key": prep_key, "order_mode": "random"},
            ).json()

        # User B registers and tries to read or mutate User A's practice / mock records
        client_b = TestClient(self.app)
        self.addCleanup(client_b.close)
        reg_csrf = csrf_token(client_b, "/register")
        post_csrf(
            client_b,
            "/register",
            reg_csrf,
            {"name": "Siti Rahma", "email": "siti.iso@example.test", "password": "dummy-password-123"},
            follow_redirects=False,
        )
        csrf_b = csrf_token(client_b, "/profile")

        self.assertEqual(
            client_b.get(f"/api/interview/practice?prep_key={prep_key}").status_code,
            404,
        )
        self.assertEqual(
            client_b.post(
                "/api/interview/practice/evaluate",
                headers={"X-CSRF-Token": csrf_b},
                json={
                    "prep_key": prep_key,
                    "question_id": "behav_0",
                    "answer_text": "Attempt from user B",
                },
            ).status_code,
            404,
        )
        self.assertEqual(
            client_b.post(
                f"/api/interview/practice/{att_a['id']}/best",
                headers={"X-CSRF-Token": csrf_b},
            ).status_code,
            404,
        )
        self.assertEqual(
            client_b.get(f"/api/interview/mock/{mock_a['id']}").status_code,
            404,
        )
        self.assertEqual(
            client_b.post(
                f"/api/interview/mock/{mock_a['id']}/answer",
                headers={"X-CSRF-Token": csrf_b},
                json={"answer_text": "Hijack attempt"},
            ).status_code,
            404,
        )
        html_b = client_b.get(f"/interview?prep={prep_key}&mock={mock_a['id']}").text
        self.assertNotIn("PT Nusantara Cloud", html_b)
        self.assertNotIn(STRONG_ANSWER_FULL_STAR[:40], html_b)


if __name__ == "__main__":
    unittest.main()
