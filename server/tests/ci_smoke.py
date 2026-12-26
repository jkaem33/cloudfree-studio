"""CI smoke test: start the real server, check `features` for this OS, stop it through the app route.

Used by the server jobs of .github/workflows/ci.yml on Linux and Windows and by devices.yml (and runnable on a Mac):

    uv run python tests/ci_smoke.py --port 8899 --home <empty folder> [--expect-os linux]

What it proves on the real operating system (no fakes, nothing downloaded, no model):
- `python -m studio_server` starts and answers `/api/status` on 127.0.0.1 only;
- `features` describe this platform (Mac-only features say so, images use the right engine);
- `POST /api/app/shutdown` refuses a wrong token (403) and with the right one (202) the
  server stops by itself with exit code 0 (the desktop app's quit path).

Not collected by pytest (the file name does not start with test_).
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# Never through a proxy: the server is on loopback
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def request(port: int, path: str, method: str = "GET", headers: dict[str, str] | None = None) -> tuple[int, bytes]:
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, headers=headers or {},
                                 data=b"" if method == "POST" else None)
    try:
        with OPENER.open(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def expected_os() -> str:
    return {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux" if sys.platform.startswith("linux") else "other")


def check_features(features: dict, os_name: str, image_build: bool = True) -> list[str]:
    problems: list[str] = []

    def want(cond: bool, text: str) -> None:
        if not cond:
            problems.append(text)

    plat = features.get("platform") or {}
    want(plat.get("os") == os_name, f"features.platform.os is {plat.get('os')!r}, expected {os_name!r}")
    want(features.get("chat", {}).get("supported") is True, "chat must be supported")
    images = features.get("images") or {}
    knowledge = features.get("knowledge") or {}
    if plat.get("apple_silicon"):
        # The Mac stays as it was (Draw Things, MLX features)
        want(os_name == "macos", f"apple_silicon must be false on {os_name}")
        want(images.get("engine") == "drawthings", f"Mac image engine is {images.get('engine')!r}")
        want(features.get("dictation", {}).get("supported") is True, "dictation must be supported on the Mac")
    else:  # Windows, Linux and a Mac with an Intel processor
        for name in ("dictation", "helper", "describe"):
            f = features.get(name) or {}
            want(f.get("supported") is True and f.get("available") is False and f.get("reason") == "model_missing",
                 f"{name} must be supported and wait for a model on {os_name}: {f}")
            want(bool(f.get("detail")), f"{name} needs a detail text that names the model")
        want(images.get("engine") == "sdcpp", f"image engine is {images.get('engine')!r}, expected 'sdcpp'")
        want(images.get("supported") is image_build, f"images supported must be {image_build} on {os_name}: {images}")
        # Nothing is installed: not available, with a reason the interface can explain
        reasons = ("engine_missing", "model_missing") if image_build else ("platform",)
        want(images.get("available") is False and images.get("reason") in reasons,
             f"images without engine/model must say why: {images}")
        want(knowledge.get("supported") is True, f"knowledge must be supported on {os_name}: {knowledge}")
        want(knowledge.get("backend") in ("llamacpp", None), f"knowledge backend is {knowledge.get('backend')!r}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--home", type=Path, required=True, help="empty STUDIO_HOME for this run")
    ap.add_argument("--expect-os", default=expected_os())
    ap.add_argument("--no-image-build", action="store_true", help="no stable-diffusion.cpp exists for this computer")
    ap.add_argument("--timeout", type=float, default=180.0)
    args = ap.parse_args(argv)
    if args.port == 8790:
        print("Port 8790 belongs to the person's Studio; use another one.", file=sys.stderr)
        return 2

    home = args.home.resolve()
    home.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(32)
    # The list of engine files lies in the user's folder, outside STUDIO_HOME: never write to the one of the person.
    # (Linux asks the system for that folder and ignores HOME.)
    user = home / "user"
    user.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("STUDIO_")}
    env.update({
        "HOME": str(user),
        "USERPROFILE": str(user),
        "LOCALAPPDATA": str(user / "AppData" / "Local"),
        "STUDIO_HOME": str(home),
        "STUDIO_PORT": str(args.port),
        "STUDIO_SHUTDOWN_TOKEN": token,
        "STUDIO_STATIC_DIR": str(home / "static"),  # no interface needed: the API is enough
        "PYTHONUTF8": "1",
    })
    log_path = home / "smoke-server.log"
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # never share our console's Ctrl+C
    else:
        kwargs["start_new_session"] = True
    with open(log_path, "wb") as log:
        proc = subprocess.Popen([sys.executable, "-m", "studio_server"], env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, **kwargs)
    problems: list[str] = []
    try:
        status = None
        deadline = time.monotonic() + args.timeout
        while time.monotonic() < deadline and proc.poll() is None:
            try:
                code, body = request(args.port, "/api/status")
                if code == 200:
                    status = json.loads(body)
                    if "engine" in status:
                        break
            except (OSError, ValueError):
                pass
            time.sleep(1.0)
        if status is None:
            problems.append(f"server did not answer /api/status (exit code {proc.poll()})")
        else:
            features = status.get("features")
            if not isinstance(features, dict):
                problems.append("/api/status has no 'features'")
            else:
                print("features:", json.dumps(features, indent=1, ensure_ascii=False))
                problems += check_features(features, args.expect_os, not args.no_image_build)
            # Shutdown route: wrong token 403, right token 202, then the server ends by itself
            code, _ = request(args.port, "/api/app/shutdown", "POST", {"X-Studio-Shutdown-Token": "x" * 64})
            if code != 403:
                problems.append(f"shutdown with a wrong token answered {code}, expected 403")
            code, _ = request(args.port, "/api/app/shutdown", "POST", {"X-Studio-Shutdown-Token": token})
            if code != 202:
                problems.append(f"shutdown with the right token answered {code}, expected 202")
            else:
                try:
                    exit_code = proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    problems.append("server still running 30 s after the shutdown request")
                else:
                    if exit_code != 0:
                        problems.append(f"server exit code {exit_code} after the shutdown request, expected 0")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        text = log_path.read_text(encoding="utf-8", errors="replace")
        if token in text:
            problems.append("the shutdown token appears in the server log")
        print("---- server log (tail) ----")
        print("\n".join(text.splitlines()[-40:]))
    if problems:
        print("\nSMOKE TEST FAILED:", *problems, sep="\n- ", file=sys.stderr)
        return 1
    print(f"\nsmoke test ok ({args.expect_os})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
