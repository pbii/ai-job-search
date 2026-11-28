import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jobsearch import doctor


def make_repo(tmp):
    root = Path(tmp)
    (root / "CLAUDE.md").write_text("# profile", encoding="utf-8")
    (root / ".claude").mkdir()
    return root


class DoctorTest(unittest.TestCase):
    def test_reports_ready_for_a_valid_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_repo(tmp)
            out, err = io.StringIO(), io.StringIO()
            with mock.patch("jobsearch.doctor.shutil.which", return_value=None), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = doctor.run(root=tmp, config_path=str(Path(tmp) / "config.toml"))

            output = out.getvalue()
            self.assertEqual(code, 0)
            self.assertIn("Python >= 3.11", output)
            self.assertIn("repo root", output)
            self.assertIn("config", output)

    def test_missing_repo_is_critical(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, err = io.StringIO(), io.StringIO()
            with mock.patch("jobsearch.doctor.shutil.which", return_value=None), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = doctor.run(root=tmp, config_path=str(Path(tmp) / "config.toml"))

            self.assertEqual(code, 1)
            self.assertIn("repo root", err.getvalue())


if __name__ == "__main__":
    unittest.main()
