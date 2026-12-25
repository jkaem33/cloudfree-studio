"""Tests for lock_audit.py with made-up answers of OSV (no network)."""

from __future__ import annotations

import datetime as dt
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import lock_audit  # noqa: E402
import npm_audit  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
TODAY = dt.date(2026, 12, 25)
ADVISORIES = {
    "GHSA-high": {"id": "GHSA-high", "summary": "bad", "aliases": ["CVE-1"], "database_specific": {"severity": "HIGH"}},
    "GHSA-low": {"id": "GHSA-low", "summary": "small", "database_specific": {"severity": "LOW"}},
    "PYSEC-low": {"id": "PYSEC-low", "aliases": ["GHSA-low"]},
    "RUSTSEC-unrated": {"id": "RUSTSEC-unrated", "summary": "unrated"},
    "RUSTSEC-old": {"id": "RUSTSEC-old", "affected": [{"database_specific": {"informational": "unmaintained"}}]},
    "GHSA-withdrawn": {"id": "GHSA-withdrawn", "withdrawn": "2026-01-01T00:00:00Z", "database_specific": {"severity": "HIGH"}},
}


def judge(found: dict[str, list[str]], today: dt.date = TODAY) -> list[str]:
    def ask(path, body=None):
        if path == "querybatch":
            return {"results": [{"vulns": [{"id": i} for i in found.get(q["package"]["name"], [])]} for q in body["queries"]]}
        return ADVISORIES[path.removeprefix("vulns/")]

    report, lock = lock_audit.build_report([("a", "1.0.0"), ("b", "2.0.0")], "PyPI", ask, today)
    return npm_audit.evaluate(report, [], today, lock)[0]


class LockAuditTests(unittest.TestCase):
    def test_the_real_lock_files_are_read(self):
        python = dict(lock_audit.locked(ROOT / "server/uv.lock"))
        self.assertIn("fastapi", python)
        self.assertNotIn("studio-server", python)
        self.assertIn("tauri", dict(lock_audit.locked(ROOT / "desktop/src-tauri/Cargo.lock")))

    def test_moderate_and_unrated_fail(self):
        self.assertEqual(judge({}), [])
        self.assertIn("a 1.0.0: high: bad", judge({"a": ["GHSA-high"]})[0])
        self.assertEqual(len(judge({"a": ["RUSTSEC-unrated"], "b": ["GHSA-high"]})), 2)

    def test_low_notice_and_withdrawn_pass(self):
        self.assertEqual(judge({"a": ["PYSEC-low", "GHSA-low"], "b": ["RUSTSEC-old", "GHSA-withdrawn"]}), [])

    def test_accepted_is_one_advisory_until_its_day(self):
        with mock.patch.object(lock_audit, "ACCEPTED", {"CVE-1": {"reason": "not used", "expires": "2027-02-01"}}):
            self.assertEqual(judge({"a": ["GHSA-high"]}), [])
            self.assertEqual(len(judge({"a": ["GHSA-high", "RUSTSEC-unrated"]})), 1)
            self.assertEqual(len(judge({"a": ["GHSA-high"]}, dt.date(2027, 2, 1))), 1)

    def test_a_missing_answer_is_never_a_pass(self):
        with self.assertRaises(ValueError):
            lock_audit.build_report([("a", "1")], "PyPI", lambda path, body=None: {"results": []})
        with self.assertRaises(ValueError):
            lock_audit.build_report([("a", "1")], "PyPI", lambda path, body=None: {"results": [{"next_page_token": "x"}]})

    def test_shipped_accepted_list_is_valid(self):
        for entry in lock_audit.ACCEPTED.values():
            self.assertTrue(entry["reason"])
            dt.date.fromisoformat(entry["expires"])


if __name__ == "__main__":
    unittest.main()
