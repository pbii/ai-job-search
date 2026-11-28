import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jobsearch import cli


def make_repo(tmp):
    root = Path(tmp).resolve()
    (root / "CLAUDE.md").write_text("# profile", encoding="utf-8")
    (root / ".claude").mkdir()
    (root / "tools").mkdir()
    for name in ("html_report.py", "verify_pdf.py", "verify_layout.py"):
        (root / "tools" / name).write_text("", encoding="utf-8")
    (root / "salary_lookup.py").write_text("", encoding="utf-8")
    return root


class DeterministicCliTest(unittest.TestCase):
    def test_report_forwards_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            calls = []

            def fake_run(repo_root, script, args=()):
                calls.append((repo_root, script, [str(arg) for arg in args]))
                return 0

            with mock.patch("jobsearch.deterministic.run_script", fake_run):
                code = cli.main(["--root", tmp, "report", "--out", "x.html"])

            self.assertEqual(code, 0)
            self.assertEqual(
                calls,
                [(root, "tools/html_report.py", ["--out", "x.html"])],
            )

    def test_verify_runs_pdf_then_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_repo(tmp)
            calls = []

            def fake_run(repo_root, script, args=()):
                calls.append((script, [str(arg) for arg in args]))
                return 0

            with mock.patch("jobsearch.deterministic.run_script", fake_run):
                code = cli.main(
                    ["--root", tmp, "verify", "cv/main.pdf", "--pages", "2"]
                )

            pdf = str(root / "cv" / "main.pdf")
            self.assertEqual(code, 0)
            self.assertEqual(
                calls,
                [
                    ("tools/verify_pdf.py", [pdf, "--pages", "2"]),
                    ("tools/verify_layout.py", [pdf]),
                ],
            )

    def test_verify_without_pdf_returns_usage_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_repo(tmp)
            with mock.patch("jobsearch.deterministic.run_script", return_value=0), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = cli.main(["--root", tmp, "verify"])
            self.assertEqual(code, 2)

    def test_salary_forwards_all_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_repo(tmp)
            calls = []

            def fake_run(repo_root, script, args=()):
                calls.append((script, [str(arg) for arg in args]))
                return 0

            with mock.patch("jobsearch.deterministic.run_script", fake_run):
                code = cli.main(["--root", tmp, "salary", "Acme", "--city", "X"])

            self.assertEqual(code, 0)
            self.assertEqual(
                calls,
                [("salary_lookup.py", ["Acme", "--city", "X"])],
            )


if __name__ == "__main__":
    unittest.main()
