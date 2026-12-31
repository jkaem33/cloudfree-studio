"""Collects the source code of the Ubuntu libraries that the AppImage contains (LGPL and GPL ask for it).

    python3 scripts/ci/appimage_sources.py APPDIR OUT.tar      # on the runner that built the AppImage

linuxdeploy copies the libraries of the build system into the AppImage. dpkg names the package of each one, Launchpad
has the source of exactly that version, and the .dsc file in it has the SHA-256 of the other files. These come from the
archive of Ubuntu; only if it has another version by now, from Launchpad, which is slow and sometimes does not answer.
linuxdeploy also copies libraries of the bundled Python packages; they are known by their name in the server's folder,
and scripts/source_bundle.py has their source. Any other library that no package owns stops the build. Standard library only.
"""
import hashlib
import http.client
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
POOL = "http://archive.ubuntu.com/ubuntu/pool"  # has no https: only for files whose SHA-256 is known
AGENT = {"User-Agent": "appimage-sources/1.0"}  # the archive refuses programs that only say "Python-urllib"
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


def get(*urls, digest=None):
    """The file, which every one of `urls` has. One that breaks off or does not match its SHA-256 is loaded again."""
    failed = []
    for attempt in range(4):
        if attempt:
            time.sleep(5 * 3 ** (attempt - 1))
        for url in urls:
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=60) as answer:
                    data = answer.read()
                if digest and hashlib.sha256(data).hexdigest() != digest:
                    raise OSError("does not match its SHA-256")
                return data
            except (OSError, http.client.HTTPException) as error:
                failed.append(f"{url}: {error}")
    raise RuntimeError("\n".join(failed[-len(urls):]))


def fetch(source, version, folder):
    query = urllib.parse.urlencode({"ws.op": "getPublishedSources", "source_name": source, "version": version, "exact_match": "true"})
    entries = json.loads(get(f"{API}?{query}"))["entries"]
    if not entries:
        raise RuntimeError(f"Launchpad has no source for {source} {version}")
    urls = json.loads(get(entries[0]["self_link"] + "?ws.op=sourceFileUrls"))
    files = {urllib.parse.unquote(url.rsplit("/", 1)[1]): url for url in urls}
    target = folder / f"{source}_{version.replace(':', '%3a')}"
    target.mkdir()
    dsc, = (name for name in files if name.endswith(".dsc"))
    data = get(files.pop(dsc))
    (target / dsc).write_bytes(data)
    block = re.search(r"^Checksums-Sha256:\n((?: .+\n?)+)", data.decode("utf-8"), re.M).group(1)
    digests = {name: digest for digest, _, name in (line.split() for line in block.splitlines())}
    if missing := sorted(digests.keys() - files.keys()):
        raise RuntimeError(f"{source} {version}: Launchpad does not offer {', '.join(missing)}")
    pool = f"{POOL}/{entries[0].get('component_name', 'main')}/{source[:4] if source.startswith('lib') else source[0]}/{source}"
    for name, url in files.items():
        digest = digests.get(name)
        spare = [f"{pool}/{urllib.parse.quote(name)}"] if digest else []
        (target / name).write_bytes(get(*spare, url, digest=digest))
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
