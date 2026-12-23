"""Collects the source code of the Ubuntu libraries that the AppImage contains (LGPL and GPL ask for it).

    python3 scripts/ci/appimage_sources.py APPDIR OUT.tar      # on the runner that built the AppImage

linuxdeploy copies the libraries of the build system into the AppImage. dpkg names the package of each one, Launchpad
has the source of exactly that version, and the .dsc file in it has the SHA-256 of the other files. linuxdeploy also
copies libraries of the bundled Python packages; they are known by their name in the server's folder, and
scripts/source_bundle.py has their source. Any other library that no package owns stops the build. Standard library only.
"""
import hashlib
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "https://api.launchpad.net/1.0/ubuntu/+archive/primary"
APPRUN = "AppRun.wrapped"  # the small starter of AppImageKit (MIT)
OWN = ("usr/lib/Cloudfree Studio/", "usr/bin/cloudfree-studio")  # the server and the app: in the other source archive


def libraries(appdir):
    """Names of the ELF files in the AppImage: outside the server and the app, and inside them."""
    outside, own = set(), {APPRUN}
    for path in appdir.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as file:
            if file.read(4) == b"\x7fELF":
                (own if path.relative_to(appdir).as_posix().startswith(OWN) else outside).add(path.name)
    return outside, own


def owners(names, own, search):
    """{package} for the libraries, from the output of `dpkg -S`. Raises for a library that has no package and is not one
    of Studio's own."""
    found = {}
    for line in search.splitlines():
        packages, _, path = line.partition(": ")
        if path.startswith(("/usr/lib/", "/lib/", "/usr/libexec/", "/usr/bin/")) and "i386" not in path:
            found.setdefault(path.rsplit("/", 1)[1], []).extend(p.strip() for p in packages.split(","))
    if unknown := sorted(names - found.keys() - own):
        raise RuntimeError(f"No package has these files of the AppImage: {', '.join(unknown)}")
    return {package for name in names for package in found.get(name, ())}


def get(url):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=60) as answer:
                return answer.read()
        except OSError as error:
            if attempt == 3:
                raise RuntimeError(f"{url}: {error}") from error
            time.sleep(5 * 3 ** attempt)


def fetch(source, version, folder):
    query = urllib.parse.urlencode({"ws.op": "getPublishedSources", "source_name": source, "version": version, "exact_match": "true"})
    entries = json.loads(get(f"{API}?{query}"))["entries"]
    if not entries:
        raise RuntimeError(f"Launchpad has no source for {source} {version}")
    urls = json.loads(get(entries[0]["self_link"] + "?ws.op=sourceFileUrls"))
    target = folder / f"{source}_{version.replace(':', '%3a')}"
    target.mkdir()
    for url in urls:
        (target / urllib.parse.unquote(url.rsplit("/", 1)[1])).write_bytes(get(url))
    dsc, = target.glob("*.dsc")
    block = re.search(r"^Checksums-Sha256:\n((?: .+\n?)+)", dsc.read_text(encoding="utf-8"), re.M).group(1)
    for digest, _, name in (line.split() for line in block.splitlines()):
        if hashlib.sha256((target / name).read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"{source} {version}: {name} does not match its SHA-256")
    print(f"ok  {source} {version}", flush=True)


def main():
    appdir, out = Path(sys.argv[1]), Path(sys.argv[2])
    names, own = libraries(appdir)
    search = subprocess.run(["dpkg", "-S", *(f"*/{name}" for name in sorted(names))], capture_output=True, text=True).stdout
    packages = owners(names, own, search)
    listed = subprocess.run(["dpkg-query", "-W", "-f=${source:Package} ${source:Version}\\n", *sorted(packages)],
                            check=True, capture_output=True, text=True).stdout
    sources = sorted({tuple(line.split()) for line in listed.splitlines()})
    print(f"{len(names)} files from {len(packages)} packages, {len(sources)} sources")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        folder = Path(tmp)
        with ThreadPoolExecutor(6) as pool:
            list(pool.map(lambda s: fetch(*s, folder), sources))
        (folder / "README.txt").write_text(
            "Source code of the Ubuntu libraries inside the Cloudfree Studio AppImage, as published by Ubuntu.\n\n"
            + "".join(f"{s} {v}\n" for s, v in sources), encoding="utf-8")
        with tarfile.open(out, "x") as tar:
            tar.add(folder, out.stem)
    print(f"{out.name}: {out.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
