"""Tests for npm_audit.py (standard library only).

Run: python3 -m unittest discover -s .github/scripts -p 'test_*.py'
The fixtures are trimmed copies of real `npm audit --json` output (auditReportVersion 2).
"""

from __future__ import annotations

import datetime as dt
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import npm_audit  # noqa: E402

TODAY = dt.date(2026, 12, 18)


def advisory(name: str, severity: str, rng: str) -> dict:
    return {"source": 1, "name": name, "dependency": name, "title": f"{name} problem",
            "url": f"https://github.com/advisories/GHSA-{name}", "severity": severity, "range": rng}


def report(vulns: dict) -> dict:
    counts = {k: 0 for k in npm_audit.SEVERITIES}
    for v in vulns.values():
        counts[v["severity"]] += 1
    counts["total"] = len(vulns)
    return {"auditReportVersion": 2, "vulnerabilities": vulns, "metadata": {"vulnerabilities": counts}}


# katex low (real case of December 2026) plus a moderate advisory in a transitive package
LOW_ONLY = report({
    "katex": {"name": "katex", "severity": "low", "isDirect": False, "range": "0.11.0 - 0.18.1",
              "nodes": ["node_modules/rehype-katex/node_modules/katex"],
              "via": [advisory("katex", "low", ">=0.11.0 <0.18.2")], "effects": ["rehype-katex"], "fixAvailable": True},
    "rehype-katex": {"name": "rehype-katex", "severity": "low", "isDirect": True, "range": ">=2.0.0",
                     "nodes": ["node_modules/rehype-katex"], "via": ["katex"], "effects": [], "fixAvailable": True},
})

MODERATE = report({
    "esbuild": {"name": "esbuild", "severity": "moderate", "isDirect": False, "range": "<=0.24.2",
                "nodes": ["node_modules/esbuild"], "via": [advisory("esbuild", "moderate", "<=0.24.2")],
                "effects": ["vite"], "fixAvailable": True},
    "vite": {"name": "vite", "severity": "moderate", "isDirect": True, "range": "<=6.1.6",
             "nodes": ["node_modules/vite"], "via": ["esbuild"], "effects": [], "fixAvailable": True},
})

LOCK = {"lockfileVersion": 3, "packages": {
    "": {"name": "web"},
    "node_modules/esbuild": {"version": "0.24.2"},
    "node_modules/vite": {"version": "6.1.6"},
    "node_modules/rehype-katex/node_modules/katex": {"version": "0.16.22"},
}}


def accepted(**kw) -> dict:
    entry = {"package": "esbuild", "range": "<0.25.0", "reason": "dev server only, not shipped",
             "expires": "2027-02-01"}
    entry.update(kw)
    return entry


class SemverTests(unittest.TestCase):
    def test_ranges(self):
        s = npm_audit.satisfies
        self.assertTrue(s("0.24.2", "<0.25.0"))
        self.assertFalse(s("0.25.0", "<0.25.0"))
        self.assertTrue(s("1.2.3", ">=1.2.0 <1.3.0"))
        self.assertFalse(s("1.3.0", ">=1.2.0 <1.3.0"))
        self.assertTrue(s("2.0.0", "<1.0.0 || >=2.0.0"))
        self.assertTrue(s("1.0.5", "1.0.0 - 1.2.0"))
        self.assertTrue(s("4.1.0", "4.1.0"))
        self.assertTrue(s("9.9.9", "*"))
        self.assertTrue(s("1.0.0-beta.2", "<1.0.0"))  # a prerelease sorts before its release

    def test_bad_range_raises(self):
        with self.assertRaises(ValueError):
            npm_audit.satisfies("1.0.0", "^1.0.0")


class EvaluateTests(unittest.TestCase):
    def test_low_only_passes(self):
        failures, notes = npm_audit.evaluate(LOW_ONLY, [], TODAY, LOCK)
        self.assertEqual(failures, [])
        self.assertTrue(any("katex" in n for n in notes))

    def test_moderate_fails_once_for_the_root_package(self):
        failures, notes = npm_audit.evaluate(MODERATE, [], TODAY, LOCK)
        self.assertEqual(len(failures), 1)
        self.assertIn("esbuild 0.24.2", failures[0])
        self.assertTrue(any("vite" in n and "esbuild" in n for n in notes))

    def test_accepted_entry_passes(self):
        failures, notes = npm_audit.evaluate(MODERATE, [accepted()], TODAY, LOCK)
        self.assertEqual(failures, [])
        self.assertTrue(any("accepted until 2027-02-01" in n for n in notes))

    def test_installed_version_outside_the_range_fails(self):
        failures, _ = npm_audit.evaluate(MODERATE, [accepted(range="<0.24.0")], TODAY, LOCK)
        self.assertEqual(len(failures), 1)

    def test_unknown_version_needs_star(self):
        failures, _ = npm_audit.evaluate(MODERATE, [accepted()], TODAY, None)
        self.assertEqual(len(failures), 1)
        failures, _ = npm_audit.evaluate(MODERATE, [accepted(range="*")], TODAY, None)
        self.assertEqual(failures, [])

    def test_expired_entry_fails_even_without_advisory(self):
        failures, _ = npm_audit.evaluate(LOW_ONLY, [accepted(expires="2026-12-18")], TODAY, LOCK)
        self.assertEqual(len(failures), 1)
        self.assertIn("expired on 2026-12-18", failures[0])

    def test_expired_entry_does_not_accept(self):
        failures, _ = npm_audit.evaluate(MODERATE, [accepted(expires="2026-12-01")], TODAY, LOCK)
        self.assertEqual(len(failures), 2)  # the expiry and the advisory itself

    def test_incomplete_entry_fails(self):
        failures, _ = npm_audit.evaluate(LOW_ONLY, [accepted(reason="")], TODAY, LOCK)
        self.assertTrue(failures and "reason" in failures[0])
        failures, _ = npm_audit.evaluate(LOW_ONLY, [accepted(expires="31.12.2027")], TODAY, LOCK)
        self.assertTrue(failures and "YYYY-MM-DD" in failures[0])
        failures, _ = npm_audit.evaluate(LOW_ONLY, [accepted(range="^1")], TODAY, LOCK)
        self.assertTrue(failures and "unsupported range" in failures[0])

    def test_npm_error_fails(self):
        failures, _ = npm_audit.evaluate({"error": {"code": "ENOLOCK", "summary": "no lockfile"}}, [], TODAY)
        self.assertEqual(len(failures), 1)
        self.assertIn("ENOLOCK", failures[0])

    def test_unknown_shape_fails(self):
        failures, _ = npm_audit.evaluate({"advisories": {}}, [], TODAY)
        self.assertEqual(len(failures), 1)

    def test_shipped_accepted_list_is_valid(self):
        self.assertEqual(npm_audit.validate_accepted(npm_audit.ACCEPTED), [])


class CliTests(unittest.TestCase):
    def run_cli(self, data: dict, entries: list | None = None) -> int:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "audit.json"
            src.write_text(json.dumps(data), encoding="utf-8")
            lock = Path(tmp) / "package-lock.json"
            lock.write_text(json.dumps(LOCK), encoding="utf-8")
            args = ["--input", str(src), "--lock", str(lock), "--today", TODAY.isoformat()]
            if entries is not None:
                acc = Path(tmp) / "accepted.json"
                acc.write_text(json.dumps(entries), encoding="utf-8")
                args += ["--accepted", str(acc)]
            with redirect_stdout(io.StringIO()):
                return npm_audit.main(args)

    def test_exit_codes(self):
        self.assertEqual(self.run_cli(LOW_ONLY), 0)
        self.assertEqual(self.run_cli(MODERATE), 1)
        self.assertEqual(self.run_cli(MODERATE, [accepted()]), 0)

    def test_unreadable_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "audit.json"
            bad.write_text("not json", encoding="utf-8")
            from contextlib import redirect_stderr
            with redirect_stderr(io.StringIO()):
                self.assertEqual(npm_audit.main(["--input", str(bad)]), 2)


if __name__ == "__main__":
    unittest.main()
