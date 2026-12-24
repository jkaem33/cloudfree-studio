"""Start the finished Mac app the way a person does and check that its server and interface answer.

    python3 scripts/app_smoke.py mac-app/build/Cloudfree.app standard offline

Uses a new home folder for every start. Standard needs port 8790, so do not test it where a Studio is running.
Enterprise is left out: it needs a passphrase that only a person types.
"""
import http.client
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PORTS = {"standard": 8790, "offline": 8886}
STAY = 20  # seconds the app must go on running after the first answer


def answer(port, path):
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        link.request("GET", path)
        result = link.getresponse()
        return result.status, result.read()
    finally:
        link.close()


def free(port):
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) != 0


def wait(check, seconds, what):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if check():
                return
        except OSError:
            pass
        time.sleep(0.3)
    raise SystemExit(f"{what}: no result after {seconds} s")


def start(app, mode, home):
    port = PORTS[mode]
    if not free(port):
        raise SystemExit(f"Port {port} is in use. Nothing was started.")
    root = home / "Library/Application Support/Cloudfree Studio Enterprise"
    root.mkdir(parents=True, mode=0o700)
    (root / "mode").write_text(mode)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("STUDIO_", "PYTHON"))}
    env |= {"HOME": str(home), "CFFIXED_USER_HOME": str(home), "STUDIO_HOME": str(home / "studio")}
    begin = time.monotonic()
    proc = subprocess.Popen([str(app / "Contents/MacOS/Cloudfree")], env=env, cwd=home, start_new_session=True)
    try:
        wait(lambda: proc.poll() is not None or not free(port), 90, f"{mode} start")
        if proc.poll() is not None:
            raise SystemExit(f"{mode}: the app ended with code {proc.returncode}")
        status, page = answer(port, "/")
        # Offline answers only the app's own window. A stranger (this script) must be refused.
        if (status, b'id="root"' in page) != ((200, True) if mode == "standard" else (401, False)) and not (
            mode == "offline" and status == 403
        ):
            raise SystemExit(f"{mode}: unexpected answer {status}")
        # The window loads its page only now. A crash there ends the server a moment later.
        end = time.monotonic() + STAY
        while time.monotonic() < end:
            if proc.poll() is not None or free(port):
                raise SystemExit(f"{mode}: the app ended by itself after its server had answered")
            time.sleep(0.5)
        print(f"{mode}: ready after {time.monotonic() - begin:.1f} s, answer {status}")
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(30)
        wait(lambda: free(port), 30, f"{mode} stop")
    print(f"{mode}: stopped, port free")


def main():
    app = Path(sys.argv[1]).resolve(strict=True)
    for mode in sys.argv[2:]:
        with tempfile.TemporaryDirectory() as home:
            start(app, mode, Path(home))


if __name__ == "__main__":
    main()
