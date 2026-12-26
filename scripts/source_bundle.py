#!/usr/bin/env python3
"""Collects the source code that belongs to the release packages: one archive for all three systems.

    python3 scripts/source_bundle.py OUT_DIRECTORY     # writes Cloudfree-Studio-<version>-source.tar

The packages are passed on under the GPL (scripts/licenses/PACKAGE.md), so their source code is published next to them.
The archive holds this repository at the current commit, the wheels' own source archives and every archive in
sources.json: the libraries inside the PyAV, pillow-heif, sherpa-onnx, espeakng-loader, OpenCV and SciPy wheels, as named
by the build scripts of those wheels. Every download is checked against its SHA-256. When uv.lock has another version of one of these
wheels, the script stops: sources.json then has to be compared with the build scripts of the new version.
"copy" in sources.json names the place of a file inside an archive that an earlier release published. It is used when the
original is gone.
Needs git and the network. Standard library only.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Not every server answers GitHub's computers (ftp.gnu.org did not on 23 December 2026).
MIRRORS = {
    "https://ftp.gnu.org/gnu/": ["https://ftpmirror.gnu.org/", "https://mirrors.kernel.org/gnu/"],
    "https://www.gnupg.org/ftp/gcrypt/": ["https://mirrors.dotsrc.org/gcrypt/"],
    "https://download.savannah.gnu.org/releases/freetype/freetype-2.15.0": [
        "https://downloads.sourceforge.net/project/freetype/freetype2/2.15.0/freetype-2.15.0"],
    "https://repo.msys2.org/": ["https://mirror.msys2.org/"],
}

README = """Source code of the Cloudfree Studio {version} packages

cloudfree-studio-{version}.tar: Studio itself (commit {commit}): server, interface, Mac app,
desktop app and the scripts that build the packages (docs/RELEASING.md).

libraries/: the Python packages with GPL or LGPL libraries and what is compiled into them (list below). pillow-heif uses
x265 4.3 like PyAV; its source code is in libraries/av/.

The other parts are under permissive licenses or the MPL-2.0 and are used unchanged. Studio's archive names the exact version of
each one with its address: server/uv.lock (Python packages), web/package-lock.json (interface) and
desktop/src-tauri/Cargo.lock (desktop app). CPython {python} comes from
https://github.com/astral-sh/python-build-standalone.
The system libraries inside the AppImage are in Cloudfree-Studio-{version}-appimage-source.tar.

Every file was checked against its SHA-256 when this archive was made.

"""


def archives(sources: dict, lock: dict) -> list[dict]:
    """The files to fetch. Raises ValueError when sources.json does not belong to the wheels in uv.lock."""
    packages = {p["name"]: p for p in lock["package"]}
    found = []
    for name, version in sources["wheels"].items():
        package = packages.get(name)
        if not package or package["version"] != version:
            raise ValueError(f"{name}: sources.json is for {version}, uv.lock has {package and package['version']}")
        sdist = package.get("sdist")
        if not sdist:  # espeakng-loader publishes only wheels: its source code is one of the archives
            if not any(a["inside"] == a["name"] == name for a in sources["archives"]):
                raise ValueError(f"{name}: no source code")
            continue
        found.append({"inside": name, "name": f"{name} {version}", "license": "see the archive", "url": sdist["url"],
                      "sha256": sdist["hash"].removeprefix("sha256:")})
    found += sources["archives"]
    for a in found:
        a["path"] = f"libraries/{a['inside']}/{a.get('file') or a['url'].rsplit('/', 1)[1]}"
    return found


def addresses(url: str) -> list[str]:
    """The original first, then the mirrors. The SHA-256 decides, wherever a file comes from."""
    return [url, *(mirror + url.removeprefix(start) for start, mirrors in MIRRORS.items() if url.startswith(start)
                   for mirror in mirrors)]


def fetch(url: str, target: Path, sha256: str, copy: dict | None = None) -> str | None:
    """Loads one file. `copy` (url, start, size): the same file inside another archive. Returns what went wrong, or None."""
    problems = []
    places = [(address, {}) for address in addresses(url)]
    if copy:
        places.append((copy["url"], {"Range": f"bytes={copy['start']}-{copy['start'] + copy['size'] - 1}"}))
    for attempt in range(3):
        if attempt:
            time.sleep(5 * 3 ** (attempt - 1))
        for address, part in places:
            digest = hashlib.sha256()
            try:
                request = urllib.request.Request(address, headers={"User-Agent": "source-bundle", **part})
                with urllib.request.urlopen(request, timeout=20) as answer, target.open("wb") as out:
                    if part and answer.status != 206:
                        raise OSError("the server does not send parts of a file")
                    while block := answer.read(1 << 20):
                        digest.update(block)
                        out.write(block)
            except (OSError, http.client.HTTPException) as error:
                problems.append(f"{address}: {error}")
                continue
            if digest.hexdigest() == sha256:
                return None
            target.unlink()
            problems.append(f"{address}: SHA-256 is {digest.hexdigest()}, expected {sha256}")
    return "\n  ".join(dict.fromkeys(problems))


def pack(folder: Path, out: Path, prefix: str) -> None:
    """A plain tar (the content is compressed already) that is the same for the same files."""
    def plain(info: tarfile.TarInfo) -> tarfile.TarInfo:
        info.uid = info.gid = info.mtime = 0
        info.uname = info.gname = ""
        info.mode = 0o755 if info.isdir() else 0o644
        return info
    with tarfile.open(out, "x") as tar:
        for path in sorted(folder.rglob("*")):
            tar.add(path, f"{prefix}/{path.relative_to(folder).as_posix()}", recursive=False, filter=plain)


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1].startswith("-"):
        print(__doc__)
        return 2
    out = Path(sys.argv[1])
    server = ROOT / "server"
    version = tomllib.loads((server / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    wanted = archives(json.loads((ROOT / "scripts/sources.json").read_text(encoding="utf-8")),
                      tomllib.loads((server / "uv.lock").read_text(encoding="utf-8")))
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
    out.mkdir(parents=True, exist_ok=True)
    name = f"Cloudfree-Studio-{version}-source"
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        folder = Path(tmp)
        subprocess.run(["git", "archive", f"--prefix=cloudfree-studio-{version}/", "-o",
                        folder / f"cloudfree-studio-{version}.tar", "HEAD"], cwd=ROOT, check=True)
        text = README.format(version=version, commit=commit, python="3.13.15")
        for a in wanted:
            (folder / a["path"]).parent.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(8) as pool:
            failed = [p for p in pool.map(lambda a: fetch(a["url"], folder / a["path"], a["sha256"], a.get("copy")), wanted) if p]
        if failed:
            print("Not loaded:", *failed, sep="\n  ", file=sys.stderr)
            return 1
        for a in wanted:
            text += f"{a['path']}\n    {a['name']}, {a['license']}\n    {a['url']}\n    sha256 {a['sha256']}\n"
            print(f"ok  {a['path']}", flush=True)
        (folder / "README.txt").write_text(text, encoding="utf-8")
        pack(folder, out / f"{name}.tar", name)
    print(f"{name}.tar: {(out / f'{name}.tar').stat().st_size / 1e6:.0f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
