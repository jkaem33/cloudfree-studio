"""Release scripts, checked without a build: signing commands and the macOS version a package needs."""

import hashlib
import http.server
import json
import plistlib
import re
import runpy
import shutil
import socket
import subprocess
import sys
import threading
import tomllib
from pathlib import Path

import pytest
import uvicorn

from studio_server import enterprise, platform_support

ROOT = Path(__file__).resolve().parents[2]
mac = pytest.mark.skipif(not platform_support.IS_MACOS, reason="macOS tools")


def test_only_the_app_gets_the_microphone_entitlement(tmp_path):
    module = runpy.run_path(str(ROOT / "scripts/sign_installer.py"))
    app = tmp_path / "Cloudfree.app"
    library = app / "Contents/Resources/Studio/runtime/lib/x.dylib"
    library.parent.mkdir(parents=True)
    library.write_bytes(bytes.fromhex("cffaedfe") + bytes(28))
    steps = module["commands"]("Darwin", app, "Developer ID Application: Test")
    assert steps[0][-1] == str(library) and "--entitlements" not in steps[0]
    seal = next(s for s in steps if s[-1] == str(app) and "--sign" in s)
    rights = plistlib.loads(Path(seal[seal.index("--entitlements") + 1]).read_bytes())
    assert rights == {"com.apple.security.device.audio-input": True}


@mac
@pytest.mark.skipif(not shutil.which("clang"), reason="needs a compiler")
def test_the_package_names_the_macos_it_needs(tmp_path):
    module = runpy.run_path(str(ROOT / "scripts/portable.py"))
    source = tmp_path / "x.c"
    source.write_text("int x;")
    assert module["macos_version"](tmp_path) == "14.0"
    for name, version in (("a.dylib", "11.0"), ("b.so", "15.2")):
        subprocess.run(["clang", "-dynamiclib", "-target", f"arm64-apple-macos{version}", str(source), "-o", str(tmp_path / name)],
                       check=True, capture_output=True)
    assert module["macos_version"](tmp_path) == "15.2"


def test_the_smoke_test_waits_until_its_folder_is_free(tmp_path, monkeypatch):
    run_home = runpy.run_path(str(ROOT / "scripts/portable.py"))["run_home"]
    held, waited, remove = [1, 1], [], shutil.rmtree

    def rmtree(path):
        if held:
            held.pop()
            raise PermissionError(32, "used by another process")
        remove(path)

    monkeypatch.setitem(run_home.__wrapped__.__globals__, "shutil", type("S", (), {"rmtree": staticmethod(rmtree)}))
    monkeypatch.setitem(run_home.__wrapped__.__globals__, "time", type("T", (), {"sleep": staticmethod(waited.append)}))
    with run_home(tmp_path) as home:
        Path(home, "x").write_text("x")
    assert len(waited) == 2 and not list(tmp_path.iterdir())
    held[:] = [1] * 60
    with pytest.raises(PermissionError), run_home(tmp_path):
        pass


def test_the_start_test_never_uses_the_browser_store_of_the_account(tmp_path, monkeypatch):
    """The page of the finished app once ran in the store of the person's own Studio."""
    smoke = runpy.run_path(str(ROOT / "scripts/app_smoke.py"))
    started = []
    monkeypatch.setitem(smoke["main"].__globals__, "start", lambda _app, mode, _home: started.append(mode))
    info = tmp_path / "Cloudfree.app/Contents/Info.plist"
    info.parent.mkdir(parents=True)
    monkeypatch.setattr("sys.argv", ["app_smoke.py", str(tmp_path / "Cloudfree.app"), "standard", "offline"])
    ours = plistlib.loads((ROOT / "mac-app/Info.plist.in").read_bytes())
    info.write_bytes(plistlib.dumps({k: v for k, v in ours.items() if k != "CloudfreeTrial"}))
    with pytest.raises(SystemExit, match="Nothing was started"):
        smoke["main"]()
    assert started == []
    info.write_bytes(plistlib.dumps(ours))
    kept, library = smoke["kept"], tmp_path / "Library"
    monkeypatch.setitem(smoke["main"].__globals__, "kept", lambda name: kept(name, library))
    own = library / "WebKit" / ours["CFBundleIdentifier"] / "ContentRuleLists/studio-8886"
    own.parent.mkdir(parents=True)
    own.write_bytes(b"of the person")
    smoke["main"]()
    assert started == ["standard", "offline"]
    # A file of the person that the app writes again, and a new one
    for path in (own, library / "HTTPStorages" / ours["CFBundleIdentifier"] / "httpstorages.sqlite"):
        def leave(_app, _mode, _home, path=path):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"of the test")
        monkeypatch.setitem(smoke["main"].__globals__, "start", leave)
        with pytest.raises(SystemExit, match=path.name):
            smoke["main"]()


@pytest.mark.skipif(sys.platform == "darwin", reason="the Mac has scripts/app_smoke.py")
def test_the_start_test_sees_the_page_and_what_still_runs(monkeypatch):
    check = runpy.run_path(str(ROOT / "scripts/ci/desktop_start_check.py"))
    with socket.create_server(("127.0.0.1", 0)) as server:
        monkeypatch.setitem(check["connected"].__globals__, "PORT", server.getsockname()[1])
        assert not check["connected"]()
        with socket.create_connection(server.getsockname()):
            assert check["page_open"]()
    program = Path(sys._base_executable).resolve()  # below a venv the interpreter that really runs
    with subprocess.Popen([program, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE):
        assert str(program).lower() in [name.strip().lower() for name in check["left"](program)]


@pytest.mark.skipif(platform_support.IS_WINDOWS, reason="a script as the app")
@pytest.mark.parametrize("mode", ["standard", "offline", "enterprise"])
def test_the_launcher_hands_on_that_an_app_is_only_tried(tmp_path, monkeypatch, mode):
    launch = runpy.run_path(str(ROOT / "scripts/studio_modes.py"))["launch"]
    app = tmp_path / "Cloudfree"
    app.write_text('#!/bin/sh\nenv > "$STUDIO_HOME/seen"\n')
    app.chmod(0o755)
    for name, value in {"PC": None, "APP": app, "approved": lambda _config: {}, "stop_leftovers": lambda _pid: None,
                        "vault": type("V", (), {"locked": staticmethod(lambda *_: ["/usr/bin/env"])})}.items():
        monkeypatch.setitem(launch.__globals__, name, value)
    monkeypatch.setenv("CLOUDFREE_TRIAL", "1")
    monkeypatch.setenv("CLOUDFREE_SNAPSHOT", "x")
    assert launch(mode, {}, tmp_path) is None
    seen = (tmp_path / "seen").read_text().splitlines()
    assert f"STUDIO_MODE={mode}" in seen and ("CLOUDFREE_TRIAL=1" in seen) is (mode != "enterprise")
    assert not any(line.startswith("CLOUDFREE_SNAPSHOT") for line in seen)


@mac
def test_free_space_in_the_encrypted_volume(monkeypatch, tmp_path):
    """The volume may grow to 160 GB, but only as far as the Mac has room."""
    free = {Path.home(): 20, tmp_path: 160}
    monkeypatch.setattr(platform_support.shutil, "disk_usage", lambda p: type("U", (), {"free": free[Path(p)]}))
    assert platform_support.disk_free(tmp_path) == 160
    monkeypatch.setattr(enterprise, "managed", lambda: True)
    assert platform_support.disk_free(tmp_path) == 20


@pytest.mark.parametrize("dash", ["–", "-"])
def test_the_release_check_wants_a_date_with_either_dash(dash, tmp_path, monkeypatch):
    check = runpy.run_path(str(ROOT / "scripts/release_check.py"))["check"]
    monkeypatch.setitem(check.__globals__, "ROOT", tmp_path)
    changelog = tmp_path / "CHANGELOG.md"
    for date, complaint in ((f" {dash} 2026-12-23", False), (f" {dash} not released yet", True), ("", True)):
        changelog.write_text(f"## [9.9.9]{date}\n", encoding="utf-8")
        assert any("has no date" in p for p in check("v9.9.9")[1]) is complaint


def test_the_release_workflow_looks_only_for_the_path_of_its_own_build(tmp_path):
    """Wheels carry the paths of the machines that built them, and those are GitHub runners as well."""
    flow = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    line, = [row.strip() for row in flow.splitlines() if row.strip().startswith("if grep ")]
    if platform_support.IS_WINDOWS:
        pytest.skip("the release builds the Mac app on a Mac")
    own = "/Users/runner/work/studio/studio"
    library = tmp_path / "App.app/library.so"
    library.parent.mkdir()
    for content, code in ((b"\0/Users/runner/work/PyAV/PyAV/src\0", 0), (b"\0" + own.encode() + b"/build/x\0", 1)):
        library.write_bytes(content)
        done = subprocess.run(["bash", "-euc", line], env={"PATH": "/usr/bin:/bin", "GITHUB_WORKSPACE": own, "APP": str(library.parent)},
                              capture_output=True, text=True)
        assert done.returncode == code, done.stdout
    assert "library.so" in done.stdout


def test_the_build_tools_have_exact_versions():
    need = tomllib.loads((ROOT / "server/pyproject.toml").read_text(encoding="utf-8"))["tool"]["uv"]["required-version"]
    flows = {name: (ROOT / f".github/workflows/{name}.yml").read_text(encoding="utf-8") for name in ("ci", "desktop", "release")}
    pinned = set()
    for text in flows.values():
        versions = re.findall(r"astral-sh/setup-uv@.*\n +with:\n +version: \"([\d.]+)\"", text)
        assert len(versions) == text.count("astral-sh/setup-uv@") and len(set(versions)) == 1
        pinned.update(versions)
    assert len(pinned) == 1
    # Everybody who followed docs/INSTALL.md must still be able to update and start.
    minimum = re.search(r"\[uv\]\(.*\| ([\d.]+) or later \|", (ROOT / "docs/INSTALL.md").read_text(encoding="utf-8"))[1]
    assert need == f">={minimum}"
    nodes = {re.search(r'node-version: "(\d+\.\d+\.\d+)"', flows[name])[1] for name in ("desktop", "release")}
    assert len(nodes) == 1
    assert re.search(r'XCODE: "\d+\.\d+', flows["release"])


def wheel(site, name, metadata="", files=()):
    info = site / f"{name.replace('-', '_')}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n{metadata}\n")
    for file in files:
        (site / file).parent.mkdir(parents=True, exist_ok=True)
        (site / file).write_text(f"text of {name}")
    (info / "RECORD").write_text("".join(f"{file},,\n" for file in files))


def test_the_package_collects_license_texts_and_names_the_missing_ones(tmp_path):
    collect = runpy.run_path(str(ROOT / "scripts/portable.py"))["python_notices"]
    site, texts = tmp_path / "site", tmp_path / "texts"
    texts.mkdir()
    (texts / "GPL-3.0.txt").write_text("gpl")
    wheel(site, "good", "License: MIT", ["good/LICENSE"])
    wheel(site, "good-tools", "License: MIT", ["good_tools/licenses.py"])  # code, not a text
    wheel(site, "kernels", "License: Apache-2.0")
    wheel(site, "tokenizers", "License: Something new")  # its old text would be wrong now
    wheel(site, "mlx-lm", "License: MIT", ["mlx_lm-1.0.dist-info/licenses/LICENSE"])
    wheel(site, "mlx_whisper", "License: MIT")
    wheel(site, "pillow-heif", "License: BSD-3-Clause", ["pillow_heif-1.0.dist-info/licenses/LICENSE.txt"])
    wheel(site, "unknown")
    wheel(site, "studio-server")
    out = tmp_path / "notices"
    assert collect(site, out, texts) == [
        "good-tools 1.0: MIT",
        "pillow-heif 1.0: GPL-2.0, for a library inside",
        "pillow-heif 1.0: LGPL-3.0, for a library inside",
        "tokenizers 1.0: Something new",
        "unknown 1.0: license not stated",
    ]
    assert (out / "kernels/LICENSE").read_bytes() == (ROOT / "LICENSE").read_bytes()
    assert (out / "mlx-whisper/LICENSE").read_text() == "text of mlx-lm"
    assert (out / "GPL-3.0.txt").read_text() == "gpl"
    listed = (out / "LIST.txt").read_text()
    assert "tokenizers 1.0: Something new" in listed and "good/LICENSE" in listed and "studio-server" not in listed


def test_the_package_brings_the_license_texts_of_the_interface(tmp_path):
    module = runpy.run_path(str(ROOT / "scripts/portable.py"))
    lock = json.loads((ROOT / "web/package-lock.json").read_text(encoding="utf-8"))["packages"]
    assert all(name in lock and not lock[name].get("dev") for name in module["WEB_TEXTS"])
    web, pdf = tmp_path / "web", "node_modules/pdfjs-dist"
    for name in (pdf, "node_modules/tool"):
        (web / name).mkdir(parents=True)
        (web / name / "LICENSE").write_text("own text")
        (web / name / "index.js").write_text("code")
    (web / "package-lock.json").write_text(json.dumps({"packages": {"": {}, pdf: {}, "node_modules/tool": {"dev": True}}}))
    module["web_notices"](web, tmp_path / "notices")
    found = {p.relative_to(tmp_path / "notices").as_posix(): p.read_text(encoding="utf-8") for p in (tmp_path / "notices").rglob("*.*")}
    found[f"{pdf}/LICENSE"] = (tmp_path / "notices" / pdf / "LICENSE").read_text()
    assert set(found) == {f"{pdf}/LICENSE", f"{pdf}/LICENSE-core-js.txt"}
    text = found[f"{pdf}/LICENSE-core-js.txt"]
    assert "Denis Pushkarev" in text and "CoreJS Company" in text and "Permission is hereby granted, free of charge" in text


@pytest.mark.skipif(not (ROOT / "web/node_modules/pdfjs-dist").is_dir(), reason="needs the npm packages")
def test_the_notices_name_the_core_js_inside_pdf_js():
    """An update of pdfjs-dist can bring another one: then its version and its text need a look."""
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    for file in ("pdf.mjs", "pdf.worker.min.mjs"):
        code = (ROOT / "web/node_modules/pdfjs-dist/legacy/build" / file).read_text(encoding="utf-8")
        version, = set(re.findall(r"core-js/blob/v([\d.]+)/LICENSE", code))
        assert f"core-js {version} (MIT" in notices


@pytest.mark.parametrize("name,start", [("GPL-2.0", "GNU GENERAL PUBLIC LICENSE Version 2, June 1991"),
                                        ("GPL-3.0", "GNU GENERAL PUBLIC LICENSE Version 3, 29 June 2007"),
                                        ("LGPL-3.0", "GNU LESSER GENERAL PUBLIC LICENSE Version 3, 29 June 2007")])
def test_the_gnu_texts_are_whole(name, start):
    text = " ".join((ROOT / f"scripts/licenses/{name}.txt").read_text(encoding="utf-8").split())
    assert text.startswith(start) and "Everyone is permitted to copy and distribute verbatim copies" in text
    assert text.endswith(("GNU Lesser General Public License instead of this License.", "why-not-lgpl.html>.", "for you to choose that version for the Library."))


@mac  # the wheels for Linux and Windows are listed by their own build
def test_the_installed_packages_are_covered(tmp_path):
    """A new dependency without a license text must be seen here, not by the first reader of a release."""
    site = Path(uvicorn.__file__).parents[1]
    missing = runpy.run_path(str(ROOT / "scripts/portable.py"))["python_notices"](site, tmp_path / "notices")
    assert not missing


@pytest.mark.parametrize("windows", [True, False])
def test_the_package_brings_the_launcher_of_the_modes(windows):
    files = runpy.run_path(str(ROOT / "scripts/portable.py"))["mode_files"](windows)
    assert all((ROOT / "scripts" / name).is_file() for name in files)
    text = (ROOT / "desktop/src-tauri/src/modes.rs").read_text(encoding="utf-8")
    for name in files[:1] + files[2:3]:  # the desktop app refuses to open a package without them
        assert f'"{name}"' in text


def test_a_package_does_not_start_without_the_launcher_of_the_modes(tmp_path, monkeypatch):
    monkeypatch.setattr(enterprise, "MARKER", tmp_path / "enterprise.lock")
    for name in ("STUDIO_UNIFIED", "STUDIO_ENTERPRISE", "STUDIO_MODE"):
        monkeypatch.delenv(name, raising=False)
    enterprise.initialize()
    (tmp_path / "modes.lock").touch()
    with pytest.raises((RuntimeError, PermissionError, SystemExit)):
        enterprise.initialize()


def test_the_source_code_belongs_to_the_locked_packages():
    """An update of one of these wheels needs a look at what the new version contains (docs/RELEASING.md)."""
    archives = runpy.run_path(str(ROOT / "scripts/source_bundle.py"))["archives"]
    sources = json.loads((ROOT / "scripts/sources.json").read_text(encoding="utf-8"))
    lock = tomllib.loads((ROOT / "server/uv.lock").read_text(encoding="utf-8"))
    found = archives(sources, lock)
    assert len({a["path"] for a in found}) == len(found)
    assert all(a["url"].startswith("https://") and re.fullmatch("[0-9a-f]{64}", a["sha256"]) and a["license"] for a in found)
    assert {a["inside"] for a in found} == set(sources["wheels"])
    assert set(runpy.run_path(str(ROOT / "scripts/portable.py"))["GNU_TEXTS"]) <= set(sources["wheels"])
    for name in ("x264", "x265", "espeak-ng", "ffmpeg", "libheif", "libde265"):
        assert any(a["name"] == name for a in found), name
    alone = sources | {"archives": [a for a in sources["archives"] if a["name"] != "espeakng-loader"]}
    with pytest.raises(ValueError, match="espeakng-loader: no source code"):
        archives(alone, lock)
    sources["wheels"]["av"] = "0.1"
    with pytest.raises(ValueError, match="av: sources.json is for 0.1"):
        archives(sources, lock)


def test_a_changed_source_archive_is_refused(tmp_path, monkeypatch):
    fetch = runpy.run_path(str(ROOT / "scripts/source_bundle.py"))["fetch"]
    monkeypatch.setitem(fetch.__globals__, "time", type("T", (), {"sleep": staticmethod(lambda s: None)}))
    (tmp_path / "a").write_bytes(b"source")
    url = (tmp_path / "a").as_uri()
    right = "41cf6794ba4200b839c53531555f0f3998df4cbb01a4d5cb0b94e3ca5e23947d"
    assert fetch(url, tmp_path / "b", right) is None
    assert (tmp_path / "b").read_bytes() == b"source"
    assert "expected 0000" in fetch(url, tmp_path / "c", "0" * 64) and not (tmp_path / "c").exists()
    gone = (tmp_path / "gone").as_uri()  # the server does not answer: the mirror does
    monkeypatch.setitem(fetch.__globals__, "MIRRORS", {gone: [url]})
    assert fetch(gone, tmp_path / "d", right) is None
    assert (tmp_path / "d").read_bytes() == b"source"


def test_a_source_file_that_is_gone_comes_from_an_earlier_release(tmp_path, monkeypatch):
    fetch = runpy.run_path(str(ROOT / "scripts/source_bundle.py"))["fetch"]
    monkeypatch.setitem(fetch.__globals__, "time", type("T", (), {"sleep": staticmethod(lambda s: None)}))
    archive, partial = b"before" + b"source" + b"after", True

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            wanted = re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers.get("Range") or "")
            if self.path == "/gone":
                return self.send_error(404)
            body = archive[int(wanted[1]):int(wanted[2]) + 1] if wanted and partial else archive
            self.send_response(206 if wanted and partial else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    right = "41cf6794ba4200b839c53531555f0f3998df4cbb01a4d5cb0b94e3ca5e23947d"
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        copy = {"url": f"{base}/archive", "start": 6, "size": 6}
        assert "404" in fetch(f"{base}/gone", tmp_path / "a", right)
        assert fetch(f"{base}/gone", tmp_path / "b", right, copy) is None
        assert (tmp_path / "b").read_bytes() == b"source"
        assert "expected" in fetch(f"{base}/gone", tmp_path / "c", right, {**copy, "start": 5})
        assert not (tmp_path / "c").exists()
        partial = False
        assert "parts of a file" in fetch(f"{base}/gone", tmp_path / "d", right, copy)
        server.shutdown()


def test_the_system_libraries_of_the_appimage_have_a_package(tmp_path):
    module = runpy.run_path(str(ROOT / "scripts/ci/appimage_sources.py"))
    for name, start in (("usr/lib/libgtk-3.so.0", b"\x7fELF"), ("usr/lib/x.txt", b"text"), ("usr/lib/a.so", b"\x7fELF"), ("usr/bin/cloudfree-studio", b"\x7fELF"),
                        ("usr/lib/Cloudfree Studio/Studio/runtime/a.so", b"\x7fELF")):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(start)
    names, own = module["libraries"](tmp_path)  # linuxdeploy copies the libraries of the server too
    assert names == {"libgtk-3.so.0", "a.so"} and "a.so" in own
    search = "libgtk-3-0:amd64: /usr/lib/x86_64-linux-gnu/libgtk-3.so.0\nother: /opt/other/libgtk-3.so.0\n"
    assert module["owners"](names, own, search) == {"libgtk-3-0:amd64"}
    with pytest.raises(RuntimeError, match=r"libnew\.so"):
        module["owners"]({"libnew.so"}, own, search)


def test_a_damaged_source_file_is_loaded_again(tmp_path, monkeypatch):
    """A damaged download from Launchpad once stopped the build of a release, and later an hour in which it did not answer."""
    module = runpy.run_path(str(ROOT / "scripts/ci/appimage_sources.py"))
    inside = module["fetch"].__globals__
    waited = []
    monkeypatch.setitem(inside, "time", type("T", (), {"sleep": staticmethod(waited.append)}))
    good, digest = b"the source", hashlib.sha256(b"the source").hexdigest()
    dsc = f"Format: 3.0 (quilt)\nChecksums-Sha256:\n {digest} {len(good)} x_1.orig.tar.xz\nFiles:\n 0 1 x_1.orig.tar.xz\n"
    served, broken, archive = [], [], {}

    class Launchpad(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            base = f"http://127.0.0.1:{self.server.server_port}"
            name = self.path.rsplit("/", 1)[1]
            served.append(self.path)
            length = None
            if self.path.startswith("/pool/"):
                self.send_response(200 if self.path in archive else 404)
                self.end_headers()
                self.wfile.write(archive.get(self.path, b""))
                return
            if "getPublishedSources" in name:
                body = json.dumps({"entries": [{"self_link": f"{base}/entry", "component_name": "universe"}]}).encode()
            elif "sourceFileUrls" in name:
                body = json.dumps([f"{base}/x_1.dsc", f"{base}/x_1.orig.tar.xz"]).encode()
            elif name.endswith(".dsc"):
                body = dsc.encode()
            else:
                body = good
                if broken:
                    body, length = broken.pop()
            self.send_response(200)
            self.send_header("Content-Length", str(length or len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Launchpad) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setitem(inside, "API", f"http://127.0.0.1:{server.server_port}/api")
        monkeypatch.setitem(inside, "POOL", f"http://127.0.0.1:{server.server_port}/pool")
        broken += [(b"the sXurce", None), (b"the so", 10)]  # one breaks off, one arrives with a wrong byte
        module["fetch"]("x", "1", tmp_path)
        assert (tmp_path / "x_1/x_1.orig.tar.xz").read_bytes() == good and (tmp_path / "x_1/x_1.dsc").read_text() == dsc
        assert served.count("/x_1.orig.tar.xz") == 3 and len(waited) == 2
        # the archive of Ubuntu is asked first, and its file counts only with the right SHA-256
        for number, (held, asked) in enumerate(((good, 3), (b"another", 4))):
            archive["/pool/universe/x/x/x_1.orig.tar.xz"] = held
            (tmp_path / f"{number}").mkdir()
            module["fetch"]("x", "1", tmp_path / f"{number}")
            assert (tmp_path / f"{number}/x_1/x_1.orig.tar.xz").read_bytes() == good and served.count("/x_1.orig.tar.xz") == asked
        broken += [(b"wrong", None)] * 4
        (tmp_path / "again").mkdir()
        with pytest.raises(RuntimeError, match=r"x_1\.orig\.tar\.xz: does not match its SHA-256"):
            module["fetch"]("x", "1", tmp_path / "again")
        assert not (tmp_path / "again/x_1/x_1.orig.tar.xz").exists()
        server.shutdown()


def test_the_license_of_the_package_names_its_files():
    text = (ROOT / "scripts/licenses/PACKAGE.md").read_text(encoding="utf-8")
    release = (ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    for name in ("source.tar", "appimage-source.tar"):
        assert f"`Cloudfree-Studio-<version>-{name}`" in text and f'"Cloudfree-Studio-$VERSION-{name}"' in release
