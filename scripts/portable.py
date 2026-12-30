"""Stage a native Python runtime and prebuilt interface for a desktop release."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from importlib.metadata import distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server"
WINDOWS = os.name == "nt"
POSIX_START = """#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
export STUDIO_STATIC_DIR="$PWD/server/static"
export STUDIO_PORTABLE=1
export PYTHONDONTWRITEBYTECODE=1
exec "$PWD/runtime/bin/python3.13" -IB -m studio_server
"""
WINDOWS_START = r"""$ErrorActionPreference = 'Stop'
$env:STUDIO_STATIC_DIR = Join-Path $PSScriptRoot 'server\static'
$env:STUDIO_PORTABLE = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
& (Join-Path $PSScriptRoot 'runtime\python.exe') -IB -m studio_server
exit $LASTEXITCODE
"""
LICENSE_FILE = re.compile(r"(licen[cs]e|copying|copyright|notice|third.?party)", re.I)
# Wheels without a license text -> where the package already has the same text: Studio's own LICENSE is the unchanged
# Apache-2.0, and the other two come from the same project as the wheel. The second value must be in the metadata of
# the wheel, so a package that changes its license is reported instead of getting the old text.
SAME_TEXT = {
    "kernels": (ROOT / "LICENSE", "Apache"),
    "sentencepiece": (ROOT / "LICENSE", "Apache"),
    "tokenizers": (ROOT / "LICENSE", "Apache"),
    "mlx-whisper": ("mlx-lm", "MIT"),
    "sherpa-onnx-core": ("sherpa-onnx", "Apache"),
}
# GNU libraries inside wheels that do not bring the text (THIRD_PARTY_NOTICES.md). The texts are in scripts/licenses/.
GNU_TEXTS = {
    "av": ("GPL-2.0", "GPL-3.0", "LGPL-3.0"),  # x264, x265; FFmpeg
    "pillow-heif": ("GPL-2.0", "GPL-3.0", "LGPL-3.0"),  # x265; libheif, libde265
    "espeakng-loader": ("GPL-3.0",),  # eSpeak NG
}
# Code inside npm packages that do not bring its text; also in scripts/licenses/
WEB_TEXTS = {"node_modules/pdfjs-dist": ("core-js",)}


def run(*args, **kw):
    subprocess.run(args, cwd=SERVER, check=True, **kw)


def macos_version(folder):
    """The newest macOS that one of the native files in `folder` was built for, as "15.0"."""
    files = [str(f) for f in folder.rglob("*") if f.is_file() and not f.is_symlink() and f.suffix in (".so", ".dylib")]
    newest = (14, 0)
    for i in range(0, len(files), 200):
        out = subprocess.run(["otool", "-l", *files[i:i + 200]], capture_output=True, text=True, check=True).stdout
        found = re.findall(r"^ +minos (\d+)\.(\d+)", out, re.M)
        found += re.findall(r"cmd LC_VERSION_MIN_MACOSX\n +cmdsize \d+\n +version (\d+)\.(\d+)", out)
        newest = max([newest, *((int(a), int(b)) for a, b in found)])
    return "{}.{}".format(*newest)


def python_notices(packages, target, texts=ROOT / "scripts/licenses"):
    """Collect the license texts that the wheels in `packages` leave out, and write a list of every package with its
    texts to `target`. Returns what has no text anywhere, for the build log."""
    dists = {re.sub(r"[-_.]+", "-", d.metadata["Name"]).lower(): d for d in distributions(path=[str(packages)])}
    dists.pop("studio-server", None)
    target.mkdir(parents=True)

    def own(name):
        files = dists[name].files if name in dists else None
        return [f for f in files or () if LICENSE_FILE.match(f.name) and f.suffix not in (".py", ".pyc")]

    missing, rows = [], []
    for name, dist in sorted(dists.items()):
        declared = [text for key in ("License-Expression", "License") if (text := dist.metadata.get(key))]
        declared += [c for c in dist.metadata.get_all("Classifier", []) if c.startswith("License")]
        found = [f.as_posix() for f in own(name)]
        if not found and name in SAME_TEXT:
            source, word = SAME_TEXT[name]
            if isinstance(source, str):
                source = next((dists[source].locate_file(f) for f in own(source)), None)
            if source and any(word in text for text in declared):
                (target / name).mkdir()
                shutil.copyfile(source, target / name / "LICENSE")
                found = [f"notices/python/{name}/LICENSE"]
        for text in GNU_TEXTS.get(name, ()):
            if (texts / f"{text}.txt").is_file():
                shutil.copyfile(texts / f"{text}.txt", target / f"{text}.txt")
                found.append(f"notices/python/{text}.txt")
            else:
                missing.append(f"{name} {dist.version}: {text}, for a library inside")
        if not found:
            missing.append(f"{name} {dist.version}: {declared[0].splitlines()[0][:80] if declared else 'license not stated'}")
        rows.append(f"{name} {dist.version}\n" + "".join(f"    {f}\n" for f in found))
    (target / "LIST.txt").write_text(
        "License texts of the Python packages\n\nPaths without notices/ are in the site-packages folder of runtime/.\n\n"
        + "No text in this package:\n" + "".join(f"    {m}\n" for m in missing or ["none"]) + "\n" + "\n".join(rows),
        encoding="utf-8")
    return missing


def web_notices(web, target, texts=ROOT / "scripts/licenses"):
    """Copy the license texts of the npm packages in the interface to `target`."""
    deps = json.loads((web / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    for name, metadata in deps.items():
        if not name or metadata.get("dev"):
            continue
        folder = web / name
        if not folder.resolve().is_relative_to(web.resolve()):
            raise ValueError(f"Unexpected package path: {name}")
        docs = [(doc, doc.name) for doc in folder.glob("*")
                if doc.name.lower().startswith(("license", "licence", "copyright", "notice", "copying")) and doc.is_file()]
        docs += [(texts / f"{text}.txt", f"LICENSE-{text}.txt") for text in WEB_TEXTS.get(name, ())]
        for doc, copy in docs:
            (target / name).mkdir(parents=True, exist_ok=True)
            shutil.copy2(doc, target / name / copy)


def mode_files(windows):
    """The launcher of Offline and Enterprise, in scripts/."""
    backend = ["modes_windows.py", "enterprise-setup.ps1"] if windows else ["modes_linux.py"]
    return ["studio_modes.py", "model_worker.py", *backend]


def package(out):
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    if not (SERVER / "static/index.html").is_file():
        raise RuntimeError("Build web/ first")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp) / "bundle"
        runtime = stage / "runtime"
        stage.mkdir()
        managed = Path(tmp) / "managed"
        run("uv", "python", "install", "3.13.15", "--no-bin", "--install-dir", managed)
        interpreter, = [d for d in managed.glob("cpython-3.13.15-*") if not d.is_symlink() and d.is_dir()]
        interpreter.rename(runtime)
        binary = runtime / ("python.exe" if WINDOWS else "bin/python3.13")
        packages = runtime / ("Lib/site-packages" if WINDOWS else "lib/python3.13/site-packages")
        requirements = Path(tmp) / "runtime.txt"
        run("uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--output-file", requirements,
            stdout=subprocess.DEVNULL)
        run("uv", "pip", "install", "--python", binary, "--target", packages, "--require-hashes",
            "--link-mode", "copy", "--requirements", requirements)
        # pip's entry-point wrappers contain build-machine shebangs and aren't used.
        for folder in (packages / "bin", packages / "Scripts"):
            if folder.is_dir():
                shutil.rmtree(folder)
        if sys.platform == "darwin":
            dylib = runtime / "lib/libpython3.13.dylib"
            run("install_name_tool", "-id", "@rpath/libpython3.13.dylib", dylib)
            run("codesign", "--force", "--sign", "-", "--timestamp=none", dylib)
        for config in (runtime / "lib/python3.13").glob("_sysconfigdata*.py"):
            source = config.read_text(encoding="utf-8").replace(str(interpreter), "@STUDIO_PREFIX@")
            source += ("\nimport sys\nfor k, v in build_time_vars.items():\n"
                       "    if isinstance(v, str): build_time_vars[k] = v.replace('@STUDIO_PREFIX@', sys.prefix)\n")
            config.write_text(source, encoding="utf-8")
        shutil.copytree(SERVER / "src/studio_server", packages / "studio_server",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        # Include the actual project version for update checks in the relocated runtime.
        import tomllib
        version = tomllib.loads((SERVER / "pyproject.toml").read_text())["project"]["version"]
        metadata = packages / f"studio_server-{version}.dist-info"
        metadata.mkdir()
        (metadata / "METADATA").write_text(f"Metadata-Version: 2.1\nName: studio-server\nVersion: {version}\n")
        if sys.platform == "darwin":
            helper = packages / "studio_server/studio-vision"
            run("swiftc", "-O", "-target", "arm64-apple-macos14.0", helper.with_name("vision.swift"), "-o", helper)
            run("codesign", "--force", "--sign", "-", "--timestamp=none", helper)
        shutil.copytree(SERVER / "static", stage / "server/static")
        shutil.copy2(SERVER / "pyproject.toml", stage / "server")
        if sys.platform != "darwin":  # the Mac app gets them from mac-app/build.sh, in the folder it signs
            for name in mode_files(WINDOWS):
                shutil.copy2(ROOT / "scripts" / name, stage)
            (packages / "studio_server/modes.lock").touch()
        for doc in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"):
            shutil.copy2(ROOT / doc, stage)
        # The package as a whole is under the GPL: the server loads GPL libraries in its own process
        shutil.copy2(ROOT / "scripts/licenses/PACKAGE.md", stage / "PACKAGE-LICENSE.md")
        shutil.copy2(ROOT / "scripts/licenses/GPL-3.0.txt", stage)
        # Settings and the notices point to these
        shutil.copytree(ROOT / "docs", stage / "docs", ignore=shutil.ignore_patterns("assets", "release-notes", "CI.md", "RELEASING.md"))
        web_notices(ROOT / "web", stage / "notices")
        missing = python_notices(packages, stage / "notices/python")
        for entry in missing:
            print(f"No license text: {entry}")
            if os.environ.get("GITHUB_ACTIONS"):
                print(f"::warning::No license text in the package: {entry}")
        script = stage / ("start.ps1" if WINDOWS else "start.sh")
        script.write_text(WINDOWS_START if WINDOWS else POSIX_START, encoding="ascii", newline="\n")
        script.chmod(0o755)
        for link in runtime.rglob("*"):
            if link.is_symlink() and (link.readlink().is_absolute() or not link.resolve().is_relative_to(runtime)):
                raise ValueError(f"Nonportable link: {link}")
        run(binary, "-IB", "-c", "import sherpa_onnx,studio_server.app; from studio_server import catalog; catalog.load()")
        run(binary, "-IB", "-c", "import ctypes, espeakng_loader; ctypes.CDLL(espeakng_loader.get_library_path())")
        run(binary, "-IB", "-c", "import onnxruntime, studio_server.singer, studio_server.song_worker")
        if sys.platform != "darwin":
            run(binary, "-IB", "-c", "import pypdfium2, studio_server.onnx_vision_worker")
            run(binary, "-IB", "-c", "import av; assert {'libx264','aac','libvpx','libopus'} <= av.codecs_available")
        if sys.platform == "darwin":
            # Wheels exist per macOS version and uv takes the newest for this Mac: MLX is fastest that way, but the
            # app then needs this version. mac-app/build.sh writes it into Info.plist, so macOS says so itself.
            (stage / "macos.txt").write_text(macos_version(runtime) + "\n", encoding="ascii")
            run(binary, "-IB", "-c", "import av,tokenizers; from mlx_vlm.models.flux2.pipeline import Flux2ImageEdit; assert {'h264_videotoolbox','aac','libvpx','libopus'} <= av.codecs_available")
        # The start scripts never write bytecode into the signed app, so it has to be there: imports take a third
        # of the time. Some packages ship test files that no longer compile; those are not used.
        subprocess.run([binary, "-IB", "-m", "compileall", "-q", "-j", "0", "--invalidation-mode", "unchecked-hash",
                        "-s", str(runtime), str(packages), str(packages.parent)], cwd=stage, stdout=subprocess.DEVNULL)
        if not list((packages / "studio_server/__pycache__").glob("app.*.pyc")):
            raise RuntimeError("No bytecode in the package")
        stage.rename(out)


@contextmanager
def run_home(parent):
    """A folder for one run. On Windows a killed program can hold the folder it ran in for a moment after it has ended."""
    home = tempfile.mkdtemp(dir=parent)
    try:
        yield home
    finally:
        for left in range(59, -1, -1):
            try:
                shutil.rmtree(home)
                break
            except OSError:
                if not left:
                    raise
                time.sleep(.5)


def smoke(out):
    import urllib.request
    with run_home(out.parent) as home:
        cmd = (["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(out / "start.ps1")]
               if WINDOWS else ["/bin/bash", str(out / "start.sh")])
        # The list of engine files lies in the user's folder, outside STUDIO_HOME: never write to the one of the person.
        # (Linux asks the system for that folder and ignores HOME.)
        user = Path(home, "user")
        user.mkdir()
        env = dict(os.environ, STUDIO_HOME=home, STUDIO_PORT="8887", HOME=str(user), USERPROFILE=str(user),
                   LOCALAPPDATA=str(user / "AppData/Local"))
        if sys.platform != "darwin":
            # The package carries the security modes: without its launcher the server must refuse to start.
            env.pop("STUDIO_UNIFIED", None)
            if subprocess.run(cmd, cwd=home, env=env, timeout=120).returncode == 0:
                raise RuntimeError("Packaged server started without the launcher")
            env.update(STUDIO_UNIFIED="1", STUDIO_MODE="standard")
        for name in ("STUDIO_MODELS_DIR", "STUDIO_ENGINE_BIN", "STUDIO_MODEL_DIR", "PYTHONPATH"):
            env.pop(name, None)
        proc = subprocess.Popen(cmd, cwd=home, env=env)
        try:
            for _ in range(120):
                if proc.poll() is not None:
                    raise RuntimeError("Packaged server exited early")
                try:
                    with urllib.request.urlopen("http://127.0.0.1:8887/api/status", timeout=2) as res:
                        assert "llm" in json.load(res)
                    with urllib.request.urlopen("http://127.0.0.1:8887/", timeout=3) as res:
                        assert b'id="root"' in res.read()
                    print("Portable server and UI ready")
                    break
                except OSError:
                    time.sleep(.5)
            else:
                raise TimeoutError("Packaged server did not start")
        finally:
            if WINDOWS and proc.poll() is None:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], check=False)
            elif proc.poll() is None:
                proc.terminate()
            proc.wait(timeout=30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    output = args.destination.absolute()
    package(output)
    if args.smoke:
        smoke(output)
