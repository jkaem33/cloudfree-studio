#!/usr/bin/env python3
"""Advisory gate for uv.lock and Cargo.lock (standard library only), the counterpart of npm_audit.py.

Asks the OSV database (api.osv.dev) about every locked package from a registry and judges the answer with the
rules of npm_audit.py: moderate or higher fails, unless ACCEPTED below names this one advisory with a reason
and an expiry date. An advisory without a rating counts as moderate. Notices that a Rust
crate is no longer maintained are only shown.

Usage:
    python3 .github/scripts/lock_audit.py server/uv.lock
    python3 .github/scripts/lock_audit.py desktop/src-tauri/Cargo.lock

Exit codes: 0 passed, 1 failed (advisory or expired entry), 2 usage, unreadable file or no answer from OSV.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import tomllib
import urllib.request
from pathlib import Path
from typing import Any, Callable

import npm_audit

API = "https://api.osv.dev/v1/"
ECOSYSTEMS = {"uv.lock": "PyPI", "Cargo.lock": "crates.io"}
BATCH = 500  # OSV takes at most 1000 questions at once
RATINGS = {"LOW": "low", "MODERATE": "moderate", "MEDIUM": "moderate", "HIGH": "high", "CRITICAL": "critical"}

# Accepted advisories by their id: why each does not apply to Studio, and the day from which on it counts again
# (at most 90 days ahead). Another advisory for the same package still fails.
ACCEPTED: dict[str, dict[str, str]] = {
    "GHSA-rr9w-vmjp-9cg9": {
        "reason": "Pillow, ImageMath division: Studio never uses ImageMath; no fixed version exists yet",
        "expires": "2027-03-20",
    },
}


def ask(path: str, body: Any = None) -> Any:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(API + path, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        return json.load(answer)


def locked(path: Path) -> list[tuple[str, str]]:
    """Name and version of every package that comes from a registry (not Studio itself)."""
    packages = tomllib.loads(path.read_text(encoding="utf-8"))["package"]
    found = [(p["name"], p["version"]) for p in packages if "registry" in p.get("source", "")]
    if not found:
        raise ValueError(f"{path} names no package from a registry")
    return found


def severity(advisory: dict[str, Any]) -> str | None:
    """The rating in the words of npm, "info" for a mere notice, None if there is no rating."""
    details = [a.get("database_specific") or {} for a in advisory.get("affected") or []]
    if any(d.get("informational") in ("unmaintained", "notice") for d in details):
        return "info"
    return RATINGS.get(str((advisory.get("database_specific") or {}).get("severity")).upper())


def is_accepted(advisory: dict[str, Any], today: dt.date) -> bool:
    entries = [ACCEPTED[i] for i in (advisory["id"], *(advisory.get("aliases") or [])) if i in ACCEPTED]
    return any(today < dt.date.fromisoformat(entry["expires"]) for entry in entries)


def build_report(packages: list[tuple[str, str]], ecosystem: str,
                 ask: Callable[..., Any] = ask, today: dt.date | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """The advisories in the shape of an npm report, and the locked versions in the shape of its lock file."""
    vulnerabilities: dict[str, Any] = {}
    details: dict[str, dict[str, Any]] = {}
    for start in range(0, len(packages), BATCH):
        part = packages[start:start + BATCH]
        queries = [{"package": {"name": name, "ecosystem": ecosystem}, "version": version} for name, version in part]
        results = ask("querybatch", {"queries": queries})["results"]
        if len(results) != len(part) or any(r.get("next_page_token") for r in results):
            raise ValueError("OSV did not answer every question")
        for (name, version), result in zip(part, results):
            ids = [v["id"] for v in result.get("vulns") or []]
            for key in ids:
                if key not in details:
                    details[key] = ask(f"vulns/{key}")
            for key in ids:
                advisory = details[key]
                if advisory.get("withdrawn") or is_accepted(advisory, today or dt.date.today()):
                    continue
                # The same problem often has two entries, and only the one of GitHub has a rating.
                same = [details[i] for i in ids if i in (advisory.get("aliases") or []) or key in (details[i].get("aliases") or [])]
                rating = severity(advisory) or next(filter(None, map(severity, same)), "moderate")
                entry = vulnerabilities.setdefault(name, {"severity": rating, "nodes": [], "via": []})
                if f"{name} {version}" not in entry["nodes"]:
                    entry["nodes"].append(f"{name} {version}")
                entry["via"].append({"severity": rating, "title": advisory.get("summary") or key,
                                     "url": f"https://osv.dev/vulnerability/{key}"})
    lock = {"packages": {f"{name} {version}": {"version": version} for name, version in packages}}
    return {"vulnerabilities": vulnerabilities}, lock


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("lock", type=Path, help="uv.lock or Cargo.lock")
    path = parser.parse_args(argv).lock
    if path.name not in ECOSYSTEMS:
        parser.error("the file must be named uv.lock or Cargo.lock")
    try:
        packages = locked(path)
        report, lock = build_report(packages, ECOSYSTEMS[path.name])
        failures, notes = npm_audit.evaluate(report, [], dt.date.today(), lock)
    except (OSError, ValueError, KeyError) as exc:
        print(f"::error::advisory gate for {path}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(f"{path}: {len(packages)} packages asked")
    for note in notes:
        print(f"  note: {note}")
    for failure in failures:
        print(f"::error::{path}: {failure}")
    print("Failed: update the package or accept it in .github/scripts/lock_audit.py." if failures else "Passed.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
