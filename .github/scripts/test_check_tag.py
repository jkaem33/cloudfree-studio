"""Tests for check_tag.sh with a temporary origin (git only, no network)."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("check_tag.sh")
ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
       **{f"GIT_{who}_{what}": "test@example.invalid" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}}


class CheckTagTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.origin, self.clone = Path(folder.name, "origin"), Path(folder.name, "clone")
        self.git(None, "init", "-q", "-b", "main", str(self.origin))
        self.git(self.origin, "commit", "-q", "--allow-empty", "-m", "release")
        self.git(self.origin, "tag", "-a", "v1.0.0", "-m", "v1.0.0")
        self.git(None, "clone", "-q", str(self.origin), str(self.clone))
        self.commit = self.git(self.clone, "rev-parse", "HEAD")

    def git(self, folder: Path | None, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=folder, env=ENV, check=True, capture_output=True, text=True).stdout.strip()

    def check(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["bash", str(SCRIPT), "v1.0.0", self.commit], cwd=self.clone, env=ENV,
                              capture_output=True, text=True)

    def test_unchanged_tag_passes_even_if_main_went_on(self):
        self.git(self.origin, "commit", "-q", "--allow-empty", "-m", "later")
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_moved_tag_stops(self):
        self.git(self.origin, "commit", "-q", "--allow-empty", "-m", "other")
        self.git(self.origin, "tag", "-f", "v1.0.0")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("was checked and built", result.stdout)

    def test_deleted_tag_stops(self):
        self.git(self.origin, "tag", "-d", "v1.0.0")
        self.assertNotEqual(self.check().returncode, 0)

    def test_commit_outside_main_stops(self):
        self.git(self.origin, "checkout", "-q", "--orphan", "side")
        self.git(self.origin, "commit", "-q", "--allow-empty", "-m", "side")
        self.git(self.origin, "branch", "-f", "main", "side")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("is not on main", result.stdout)


if __name__ == "__main__":
    unittest.main()
