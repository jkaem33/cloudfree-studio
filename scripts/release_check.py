#!/usr/bin/env python3
"""Checks a release tag against the repo before anything is built (used by .github/workflows/release.yml).

    python3 scripts/release_check.py v2.0.0                 # check, print the version
    python3 scripts/release_check.py v2.0.0 --notes         # print the release notes
    python3 scripts/release_check.py v2.0.0 --github-output "$GITHUB_OUTPUT"

The tag must be vX.Y.Z and every version in the repo must be X.Y.Z: server/pyproject.toml,
web/package.json, desktop/src-tauri/Cargo.toml, desktop/src-tauri/tauri.conf.json and
mac-app/Info.plist.in. CHANGELOG.md needs a "## [X.Y.Z]" section and docs/release-notes/vX.Y.Z.md
must exist. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def versions() -> dict[str, str | None]:
    def grab(path: str, pattern: str) -> str | None:
        p = ROOT / path
        if not p.is_file():
            return None
        m = re.search(pattern, p.read_text(encoding="utf-8"), re.M)
        return m.group(1) if m else None

    found = {
        "server/pyproject.toml": grab("server/pyproject.toml", r'^version\s*=\s*"([^"]+)"'),
        "desktop/src-tauri/Cargo.toml": grab("desktop/src-tauri/Cargo.toml", r'^version\s*=\s*"([^"]+)"'),
        "mac-app/Info.plist.in": grab("mac-app/Info.plist.in",
                                      r"<key>CFBundleShortVersionString</key>\s*<string>([^<]+)</string>"),
    }
    for path in ("web/package.json", "desktop/src-tauri/tauri.conf.json"):
        p = ROOT / path
        found[path] = json.loads(p.read_text(encoding="utf-8")).get("version") if p.is_file() else None
    return found


def check(tag: str) -> tuple[str, list[str]]:
    problems: list[str] = []
    m = re.fullmatch(r"v(\d+\.\d+\.\d+)", tag)
    if not m:
        return "", [f"tag {tag!r} is not of the form vX.Y.Z"]
    version = m.group(1)
    for path, v in versions().items():
        if v is None:
            problems.append(f"{path}: no version found")
        elif v != version:
            problems.append(f"{path}: version {v}, tag says {version}")
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    if not re.search(rf"^## \[{re.escape(version)}\]", changelog, re.M):
        problems.append(f"CHANGELOG.md: no section '## [{version}]'")
    elif not re.search(rf"^## \[{re.escape(version)}\] [–-] .*\d{{4}}", changelog, re.M):
        problems.append(f"CHANGELOG.md: the section '## [{version}]' has no date")
    if not notes_path(tag).is_file():
        problems.append(f"{notes_path(tag).relative_to(ROOT)}: missing")
    return version, problems


def notes_path(tag: str) -> Path:
    return ROOT / "docs" / "release-notes" / f"{tag}.md"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tag")
    ap.add_argument("--notes", action="store_true", help="print the release notes")
    ap.add_argument("--github-output", help="append version=X.Y.Z to this file")
    args = ap.parse_args()
    version, problems = check(args.tag)
    if problems:
        for p in problems:
            print(f"::error::{p}" if args.github_output else f"error: {p}", file=sys.stderr)
        return 1
    if args.notes:
        sys.stdout.write(notes_path(args.tag).read_text(encoding="utf-8"))
        return 0
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as fh:
            fh.write(f"version={version}\n")
    print(version)
    return 0


if __name__ == "__main__":
    sys.exit(main())
