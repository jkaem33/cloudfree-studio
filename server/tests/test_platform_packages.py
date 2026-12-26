"""Every package a module needs on Windows and Linux is really installed there (from uv.lock)."""
import ast
import sys
import tomllib
from pathlib import Path

import pytest
from packaging.markers import Marker

ROOT = Path(__file__).parents[1]
SOURCES = ROOT / "src/studio_server"
# These files run only on a Mac; the server never imports them elsewhere.
MAC_ONLY = {"flux_worker.py", "helper_worker.py", "dictation_worker.py", "llm.py"}
# Inside functions that only run for an MLX model.
MAC_BRANCHES = {("compatibility.py", "mlx_whisper"), ("resident_worker.py", "mlx"),
                ("chat_template.py", "mlx_lm"), ("chat_template.py", "mlx_vlm")}
NAMES = {"PIL": "pillow", "cv2": "opencv-python", "mlx_lm": "mlx-lm", "mlx_vlm": "mlx-vlm", "mlx_whisper": "mlx-whisper",
         "sse_starlette": "sse-starlette", "sherpa_onnx": "sherpa-onnx", "espeakng_loader": "espeakng-loader",
         "pillow_heif": "pillow-heif"}


def installed(system, machine):
    env = dict(sys_platform=system, platform_machine=machine, python_version="3.13", python_full_version="3.13.1",
               platform_system={"win32": "Windows", "linux": "Linux"}[system], os_name="nt" if system == "win32" else "posix",
               implementation_name="cpython", platform_python_implementation="CPython", extra="")
    packages = {}
    for package in tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]:
        packages.setdefault(package["name"], []).append(package)
    seen, todo = set(), ["studio-server"]
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        for package in packages[name]:
            wanted = package.get("dependencies", []) + sum(package.get("optional-dependencies", {}).values(), [])
            todo += [d["name"] for d in wanted if "marker" not in d or Marker(d["marker"]).evaluate(env)]
    return seen


def imports(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
            [node.module] if isinstance(node, ast.ImportFrom) and not node.level else [])
        for name in names:
            top = name.split(".")[0]
            if top not in sys.stdlib_module_names and top != "studio_server":
                yield top


@pytest.mark.parametrize("system,machine", [("win32", "AMD64"), ("win32", "ARM64"), ("linux", "x86_64"), ("linux", "aarch64")])
def test_every_import_outside_the_mac_files_has_its_package(system, machine):
    there = installed(system, machine)
    missing = {(path.name, top) for path in SOURCES.glob("*.py") if path.name not in MAC_ONLY
               for top in imports(path) if NAMES.get(top, top) not in there}
    assert missing == MAC_BRANCHES
