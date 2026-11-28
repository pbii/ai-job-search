import tempfile
import unittest
from pathlib import Path

from jobsearch import repo
from jobsearch.errors import RepoNotFoundError


class RepoTest(unittest.TestCase):
    def test_find_root_from_nested_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "CLAUDE.md").write_text("# profile", encoding="utf-8")
            (root / ".claude").mkdir()
            nested = root / "cv" / "variants"
            nested.mkdir(parents=True)
            self.assertEqual(repo.find_root(nested), root)

    def test_missing_root_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RepoNotFoundError):
                repo.find_root(Path(tmp))

    def test_missing_root_can_return_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(repo.find_root(Path(tmp), required=False))


if __name__ == "__main__":
    unittest.main()
