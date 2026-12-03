import csv
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from portal import app as portal_app_module
from portal import extension_api, profile_parser, tokens
from .helpers import csrf_token, make_repo, post_csrf


REPO_ROOT = Path(__file__).resolve().parents[2]
EXTENSION_DIR = REPO_ROOT / "extension"


def _setup_temp_repo(tmp: str) -> Path:
    root = make_repo(tmp)
    (root / "jobsearch.toml").write_text('[llm]\nmodel = "fake"\n', encoding="utf-8")
    profile_dir = root / ".claude" / "skills" / "job-application-assistant"
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "01-candidate-profile.md").write_text(
        """# Candidate Profile

## Identity
- **Name:** Test User
- **Location:** Jakarta, Indonesia
- **Email:** test@example.org
- **LinkedIn:** [optional]
""",
        encoding="utf-8",
    )
    return root


class PortalExtensionTests(unittest.TestCase):
    def test_tokens_are_stored_hashed_and_revoked_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_token, record = tokens.generate_token(root, label="Chrome Laptop")
            self.assertEqual(record["label"], "Chrome Laptop")
            self.assertTrue(raw_token.startswith(record["prefix"]))

            store_file = tokens.tokens_path(root)
            self.assertTrue(store_file.is_file())
            raw_json = store_file.read_text(encoding="utf-8")
            self.assertNotIn(raw_token, raw_json)

            verified = tokens.verify_token(root, raw_token)
            self.assertIsNotNone(verified)
            assert verified is not None
            self.assertEqual(verified["id"], record["id"])
            self.assertTrue(verified["last_used_at"])

            self.assertIsNone(tokens.verify_token(root, raw_token + "x"))
            self.assertTrue(tokens.revoke_token(root, record["id"]))
            self.assertIsNone(tokens.verify_token(root, raw_token))
            self.assertEqual(tokens.list_tokens(root), [])

    def test_profile_parser_skips_placeholders_and_parses_filled_fields(self) -> None:
        parsed_template = profile_parser.parse_candidate_profile(REPO_ROOT)
        serialized = json.dumps(parsed_template)
        self.assertNotIn("[YOUR_NAME]", serialized)
        self.assertNotIn("[optional]", serialized)

        with tempfile.TemporaryDirectory() as tmp:
            root = _setup_temp_repo(tmp)
            profile_path = root / profile_parser.PRIMARY_PROFILE_REL
            profile_path.write_text(
                """<!-- Template comment [SHOULD_BE_IGNORED] -->
# Candidate Profile

## Identity
- **Name:** Rina Wijaya
- **Location:** Bandung, Indonesia
- **Phone:** +62-811-2233-4455
- **Email:** rina@example.org
- **LinkedIn:** [optional]
- **GitHub:** https://github.com/rinawijaya
- **Work Authorization:** WNI - No sponsorship required
- **Salary Expectation:** IDR 22,000,000
- **Availability:** 1 month notice

### Languages
| Language | Level | Notes |
|---|---|---|
| Indonesian | Native | |
| [LANGUAGE] | [LEVEL] | [NOTES] |

## Education
| Degree | Period | Institution | Key Topics |
|---|---|---|---|
| **BSc Informatics** | 2017 - 2021 | ITB | Distributed Systems |

## Professional Experience
### Software Engineer - Nusantara Tech (2022 - Present)
- Built Python APIs

### [JOB_TITLE] - [COMPANY] ([START] - [END])
- [ACTION]

## Technical Skills
### Programming & ML
- **Languages:** Python, SQL, [OPTIONAL_LANG]
""",
                encoding="utf-8",
            )
            parsed = profile_parser.parse_candidate_profile(root)
            self.assertEqual(parsed["identity"]["name"], "Rina Wijaya")
            self.assertEqual(parsed["identity"]["first_name"], "Rina")
            self.assertEqual(parsed["identity"]["last_name"], "Wijaya")
            self.assertEqual(parsed["identity"]["city"], "Bandung")
            self.assertEqual(parsed["identity"]["country"], "Indonesia")
            self.assertEqual(parsed["identity"]["github"], "https://github.com/rinawijaya")
            self.assertEqual(parsed["identity"]["work_authorization"], "WNI - No sponsorship required")
            self.assertEqual(parsed["identity"]["salary_expectation"], "IDR 22,000,000")
            self.assertEqual(parsed["identity"]["availability"], "1 month notice")
            self.assertNotIn("linkedin", parsed["identity"])
            self.assertEqual(len(parsed["languages"]), 1)
            self.assertEqual(parsed["languages"][0]["language"], "Indonesian")
            self.assertEqual(len(parsed["education"]), 1)
            self.assertEqual(len(parsed["experience"]), 1)
            self.assertEqual(parsed["experience"][0]["company"], "Nusantara Tech")
            self.assertEqual(parsed["skills"]["all"], ["Python", "SQL"])

    def test_settings_token_lifecycle_and_bearer_api_auth(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _setup_temp_repo(tmp)
            app = portal_app_module.create_app(
                password="test-portal-secret",
                secret="test-portal-cookie-secret",
                root=root,
                config_path=root / "jobsearch.toml",
                start_scheduler=False,
            )
            with TestClient(app) as client:
                # Unauthenticated API calls must return 401 JSON, never 303 redirect to /login.
                no_auth_profile = client.get("/api/profile", follow_redirects=False)
                self.assertEqual(no_auth_profile.status_code, 401)
                no_auth_submit = client.post(
                    "/api/extension/submission",
                    json={"url": "https://jobs.lever.co/acme/1", "company": "Acme", "role": "SWE"},
                    follow_redirects=False,
                )
                self.assertEqual(no_auth_submit.status_code, 401)

                login_csrf = csrf_token(client)
                login_resp = post_csrf(client, "/login", login_csrf, {"password": "test-portal-secret"})
                self.assertEqual(login_resp.status_code, 200)
                # Session cookie alone (no Bearer token) still rejected on Bearer endpoints.
                self.assertEqual(client.get("/api/profile").status_code, 401)

                settings_csrf = csrf_token(client, "/settings")
                create_resp = client.post(
                    "/settings/tokens",
                    data={"csrf_token": settings_csrf, "label": "Firefox Work"},
                    follow_redirects=True,
                )
                self.assertEqual(create_resp.status_code, 200)
                self.assertIn("Firefox Work", create_resp.text)

                token_match = re.search(
                    r'Token baru \(Firefox Work\).*?<pre class="code-block"><code>([^<]+)</code></pre>',
                    create_resp.text,
                    re.S,
                )
                self.assertIsNotNone(token_match)
                raw_token = token_match.group(1).strip()

                # Reloading /settings must not expose plaintext token again.
                reload_resp = client.get("/settings")
                self.assertNotIn(raw_token, reload_resp.text)

                # Bearer GET /api/profile works without session cookies.
                with TestClient(app) as anon_client:
                    profile_resp = anon_client.get(
                        "/api/profile",
                        headers={"Authorization": f"Bearer {raw_token}"},
                    )
                    self.assertEqual(profile_resp.status_code, 200)
                    self.assertEqual(profile_resp.json()["identity"]["name"], "Test User")

                    cors_preflight = anon_client.options(
                        "/api/extension/submission",
                        headers={"Origin": "moz-extension://test-addon-id"},
                    )
                    self.assertEqual(cors_preflight.status_code, 204)
                    self.assertEqual(
                        cors_preflight.headers.get("access-control-allow-origin"),
                        "moz-extension://test-addon-id",
                    )

                    sub_resp = anon_client.post(
                        "/api/extension/submission",
                        headers={"Authorization": f"Bearer {raw_token}"},
                        json={
                            "url": "https://boards.greenhouse.io/acme/jobs/777",
                            "company": "Acme Corp",
                            "role": "Platform Engineer",
                            "ats": "greenhouse",
                            "date": "2026-12-03",
                            "filled_summary": ["Nama lengkap", "Email"],
                        },
                    )
                    self.assertEqual(sub_resp.status_code, 200)
                    body = sub_resp.json()
                    self.assertEqual(body["channel"], "extension")
                    self.assertEqual(body["status"], "applied")

                # Verify CSV persisted channel=extension & applied status.
                with (root / "job_search_tracker.csv").open(encoding="utf-8", newline="") as handle:
                    rows = list(csv.DictReader(handle))
                matched = [r for r in rows if r["company"] == "Acme Corp" and r["role"] == "Platform Engineer"]
                self.assertEqual(len(matched), 1)
                self.assertEqual(matched[0]["channel"], "extension")
                self.assertEqual(matched[0]["status"], "applied")
                self.assertIn("https://boards.greenhouse.io/acme/jobs/777", matched[0]["source"])

                # Revoke token from UI and confirm subsequent API access returns 401.
                token_list = tokens.list_tokens(root)
                self.assertEqual(len(token_list), 1)
                revoke_csrf = csrf_token(client, "/settings")
                revoke_resp = client.post(
                    f"/settings/tokens/{token_list[0]['id']}/revoke",
                    data={"csrf_token": revoke_csrf},
                    follow_redirects=True,
                )
                self.assertEqual(revoke_resp.status_code, 200)
                self.assertEqual(
                    client.get(
                        "/api/profile",
                        headers={"Authorization": f"Bearer {raw_token}"},
                    ).status_code,
                    401,
                )

    def test_record_submission_resolves_metadata_from_seen_jobs_by_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = _setup_temp_repo(tmp)
            (root / "seen_jobs.json").write_text(
                json.dumps(
                    {
                        "https://jobs.ashbyhq.com/nusa/42": {
                            "company": "Nusa AI",
                            "role": "ML Engineer",
                        }
                    }
                ),
                encoding="utf-8",
            )
            res = extension_api.record_submission(
                root,
                {
                    "url": "https://jobs.ashbyhq.com/nusa/42",
                    "ats": "ashby",
                    "date": "2026-12-03",
                    "summary": "Full Name, Email",
                },
            )
            self.assertEqual(res["company"], "Nusa AI")
            self.assertEqual(res["role"], "ML Engineer")
            self.assertEqual(res["channel"], "extension")

    def test_extension_static_security_and_no_auto_submit(self) -> None:
        manifest = json.loads((EXTENSION_DIR / "manifest.json").read_text(encoding="utf-8"))
        for perm in manifest.get("host_permissions", []):
            self.assertNotIn("<all_urls>", perm)
            self.assertNotIn("*://*/*", perm)

        for html_file in (EXTENSION_DIR / "popup.html", EXTENSION_DIR / "harness" / "index.html"):
            content = html_file.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)", content, re.I))
            self.assertIsNone(re.search(r"<style\b", content, re.I))

    def test_node_extension_unit_suite(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        proc = subprocess.run(
            [node, "--test", str(EXTENSION_DIR / "tests" / "extension.test.js")],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
