#!/usr/bin/env python3
"""npm audit gate for CI (standard library only).

Runs `npm audit --json` in a project folder (or reads a saved report with --input) and fails when
an advisory of severity moderate or higher affects an installed package, unless that package and
its installed version are listed in ACCEPTED below with a reason and an expiry date. An ACCEPTED
entry that has expired fails the gate as well, even if the advisory is gone: the list has to be
cleaned up, it never grows silently.

Usage:
    python3 .github/scripts/npm_audit.py --dir web
    python3 .github/scripts/npm_audit.py --dir web/tools/eslint
    python3 .github/scripts/npm_audit.py --input report.json --lock web/package-lock.json

Exit codes: 0 passed, 1 failed (advisory or expired entry), 2 usage or unreadable report.

How npm reports a problem: every vulnerable package appears in "vulnerabilities". Its "via" list
holds advisories (objects with a severity) and/or names of other vulnerable packages it depends on.
Only entries with at least one advisory object are judged here; packages that are merely
affected through a dependency (via names only) are listed for information, because the root
package already carries the advisory.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

# Severities from npm audit, lowest first. Everything from FAIL_AT upwards fails the gate.
SEVERITIES = ("info", "low", "moderate", "high", "critical")
FAIL_AT = "moderate"

# Accepted advisories. Each entry needs:
#   package  the npm package name that carries the advisory (not the package that depends on it)
#   range    semver range of the INSTALLED versions that are accepted, e.g. "<0.18.2" or ">=1.2.0 <1.3.0"
#   reason   why the advisory does not apply to Cloudfree Studio (or why it cannot be fixed yet)
#   expires  YYYY-MM-DD; from that day on the entry fails the gate and must be renewed or removed
# Keep entries few and short-lived (at most 90 days). Example:
#   {"package": "example-pkg", "range": "<2.0.1", "reason": "only used at build time on trusted input",
#    "expires": "2027-03-31"},
ACCEPTED: list[dict[str, str]] = []

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---- minimal semver ranges ------------------------------------------------------------------------

def _parse_version(text: str) -> tuple[tuple[int, int, int], tuple[str, ...]] | None:
    m = re.match(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$", text.strip())
    if not m:
        return None
    core = (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))
    pre = tuple(m.group(4).split(".")) if m.group(4) else ()
    return core, pre


def _pre_key(pre: tuple[str, ...]) -> tuple:
    # A release sorts after its prereleases; numeric identifiers sort before alphanumeric ones.
    if not pre:
        return (1,)
    return (0, tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre))


def _cmp(a: str, b: str) -> int:
    pa, pb = _parse_version(a), _parse_version(b)
    if pa is None or pb is None:
        raise ValueError(f"not a version: {a if pa is None else b}")
    ka = (pa[0], _pre_key(pa[1]))
    kb = (pb[0], _pre_key(pb[1]))
    return (ka > kb) - (ka < kb)


def satisfies(version: str, spec: str) -> bool:
    """True if `version` is in the range `spec`.

    Supports what accepted entries need: "*", exact versions, the operators < <= > >= =,
    space-separated conditions (all must hold) and "||" alternatives. A hyphen range "1.0.0 - 1.2.0"
    is accepted too. Anything else raises ValueError, so a typo can never accept everything.
    """
    spec = spec.strip()
    if spec in ("", "*", "x"):
        return True
    for alternative in spec.split("||"):
        alternative = alternative.strip()
        hyphen = re.match(r"^(\S+)\s+-\s+(\S+)$", alternative)
        if hyphen:
            conditions = [f">={hyphen.group(1)}", f"<={hyphen.group(2)}"]
        else:
            conditions = alternative.split()
        ok = True
        for cond in conditions:
            m = re.match(r"^(<=|>=|<|>|=)?\s*(\S+)$", cond)
            if not m:
                raise ValueError(f"unsupported range: {spec!r}")
            op, ver = m.group(1) or "=", m.group(2)
            c = _cmp(version, ver)
            if not {"<": c < 0, "<=": c <= 0, ">": c > 0, ">=": c >= 0, "=": c == 0}[op]:
                ok = False
                break
        if ok:
            return True
    return False


# ---- report handling ------------------------------------------------------------------------------

def run_npm_audit(folder: Path) -> dict[str, Any]:
    """`npm audit --json` in `folder`. npm exits 1 when it finds anything, so the code is ignored."""
    npm = "npm.cmd" if sys.platform == "win32" else "npm"
    proc = subprocess.run([npm, "audit", "--json"], cwd=folder, capture_output=True, text=True, check=False)
    try:
        return json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise SystemExit(f"::error::npm audit in {folder} did not return JSON ({exc}): {proc.stderr[-2000:]}") from exc


def installed_versions(lock: dict[str, Any] | None, nodes: list[str]) -> list[str]:
    """Installed versions of the given node_modules paths, from package-lock.json (lockfileVersion 2/3)."""
    if not lock:
        return []
    packages = lock.get("packages") or {}
    out = []
    for node in nodes:
        version = (packages.get(node) or {}).get("version")
        if isinstance(version, str):
            out.append(version)
    return out


def validate_accepted(entries: list[dict[str, str]]) -> list[str]:
    problems = []
    for i, entry in enumerate(entries):
        for key in ("package", "range", "reason", "expires"):
            if not isinstance(entry.get(key), str) or not entry[key].strip():
                problems.append(f"ACCEPTED[{i}] needs a non-empty {key!r}")
        if isinstance(entry.get("expires"), str) and not _DATE.match(entry["expires"]):
            problems.append(f"ACCEPTED[{i}] expires must be YYYY-MM-DD, got {entry['expires']!r}")
        if isinstance(entry.get("range"), str):
            try:
                satisfies("0.0.0", entry["range"])
            except ValueError as exc:
                problems.append(f"ACCEPTED[{i}] unsupported range {entry['range']!r}: {exc}")
    return problems


def evaluate(report: dict[str, Any], accepted: list[dict[str, str]], today: dt.date,
             lock: dict[str, Any] | None = None) -> tuple[list[str], list[str]]:
    """Returns (failures, notes). An empty failure list means the gate passes."""
    failures: list[str] = []
    notes: list[str] = []

    problems = validate_accepted(accepted)
    if problems:
        return problems, notes

    for entry in accepted:
        if dt.date.fromisoformat(entry["expires"]) <= today:
            failures.append(f"accepted entry for {entry['package']} {entry['range']} expired on {entry['expires']}: "
                            f"renew it with a new reason or remove it ({entry['reason']})")

    if "error" in report:
        err = report["error"] or {}
        failures.append(f"npm audit failed: {err.get('code', '?')}: {err.get('summary') or err.get('detail') or err}")
        return failures, notes
    vulns = report.get("vulnerabilities")
    if not isinstance(vulns, dict):
        failures.append("unexpected npm audit report: no 'vulnerabilities' object (auditReportVersion 2 expected)")
        return failures, notes

    threshold = SEVERITIES.index(FAIL_AT)
    used: set[int] = set()
    for name, vuln in sorted(vulns.items()):
        advisories = [v for v in vuln.get("via") or [] if isinstance(v, dict)]
        if not advisories:
            parents = ", ".join(v for v in vuln.get("via") or [] if isinstance(v, str))
            notes.append(f"{name} ({vuln.get('severity')}) is affected through {parents}")
            continue
        relevant = [a for a in advisories if a.get("severity") in SEVERITIES
                    and SEVERITIES.index(a["severity"]) >= threshold]
        if not relevant:
            notes.append(f"{name}: {vuln.get('severity')} only, below {FAIL_AT}")
            continue
        versions = installed_versions(lock, list(vuln.get("nodes") or []))
        match = None
        for i, entry in enumerate(accepted):
            if entry["package"] != name or dt.date.fromisoformat(entry["expires"]) <= today:
                continue
            if entry["range"].strip() in ("*", "x") or (versions and all(satisfies(v, entry["range"]) for v in versions)):
                match = i
                break
        titles = "; ".join(f"{a.get('severity')}: {a.get('title')} ({a.get('url')})" for a in relevant)
        if match is None:
            shown = ", ".join(sorted(set(versions))) or "version unknown"
            failures.append(f"{name} {shown}: {titles}")
        else:
            used.add(match)
            notes.append(f"{name}: accepted until {accepted[match]['expires']} ({accepted[match]['reason']}): {titles}")

    for i, entry in enumerate(accepted):
        if i not in used and dt.date.fromisoformat(entry["expires"]) > today:
            notes.append(f"accepted entry for {entry['package']} {entry['range']} matched nothing here (still needed?)")
    return failures, notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--dir", type=Path, help="project folder: runs npm audit --json there")
    src.add_argument("--input", type=Path, help="saved npm audit --json output")
    parser.add_argument("--lock", type=Path, help="package-lock.json for installed versions (default: <dir>/package-lock.json)")
    parser.add_argument("--today", help="YYYY-MM-DD instead of today's date (tests)")
    parser.add_argument("--accepted", type=Path, help="JSON file with accepted entries instead of ACCEPTED (tests)")
    args = parser.parse_args(argv)

    try:
        today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
        accepted = json.loads(args.accepted.read_text(encoding="utf-8")) if args.accepted else ACCEPTED
        if args.dir:
            report = run_npm_audit(args.dir)
            where = str(args.dir)
        else:
            report = json.loads(args.input.read_text(encoding="utf-8"))
            where = str(args.input)
        lock_path = args.lock or (args.dir / "package-lock.json" if args.dir else None)
        lock = json.loads(lock_path.read_text(encoding="utf-8")) if lock_path and lock_path.is_file() else None
    except (OSError, ValueError) as exc:
        print(f"::error::npm audit gate: {exc}", file=sys.stderr)
        return 2

    failures, notes = evaluate(report, accepted, today, lock)
    counts = (report.get("metadata") or {}).get("vulnerabilities") or {}
    print(f"npm audit ({where}): " + ", ".join(f"{k} {counts.get(k, 0)}" for k in SEVERITIES))
    for note in notes:
        print(f"  note: {note}")
    if failures:
        for failure in failures:
            print(f"::error::npm audit ({where}): {failure}")
        print(f"Failed: {len(failures)} problem(s) at severity {FAIL_AT} or higher or expired acceptances. "
              "Update the dependency (npm update / npm audit fix) or, if it does not apply, add an ACCEPTED "
              "entry with a reason and an expiry date in .github/scripts/npm_audit.py.")
        return 1
    print("Passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
