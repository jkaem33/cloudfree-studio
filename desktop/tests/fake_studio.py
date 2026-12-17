"""A stand-in for the Studio server, for the desktop app's CI smoke test (stdlib only).

Started by the fake repo's start.sh, exactly like the real start script would start the server.
It answers GET /api/status like Studio (with an "engine" key), records what the app passed in its
environment to $STUDIO_HOME/fake-env.json (the token only as its length) and stops on
POST /api/app/shutdown with the right X-Studio-Shutdown-Token, like the real route.
Binds 127.0.0.1 only.
"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(os.environ.get("STUDIO_PORT", "8877"))
HOME = Path(os.environ.get("STUDIO_HOME", "."))
TOKEN = os.environ.pop("STUDIO_SHUTDOWN_TOKEN", "")

STATUS = {
    "engine": {"state": "bereit"},
    "llm": {"state": "unloaded", "model": "Fake"},
    "queue": {"running": None, "waiting": 0, "later": 0},
    "language": os.environ.get("FAKE_LANGUAGE", "de"),
}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        if self.path == "/api/status":
            self._send(200, STATUS)
        elif self.path == "/":
            data = b"<!doctype html><html lang=en><title>Fake Studio</title><p>Fake Studio</p></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        else:
            self._send(404, {"detail": "not found"})

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        if self.path == "/api/app/shutdown":
            if not TOKEN:
                self._send(404, {"detail": "not found"})
            elif self.headers.get("X-Studio-Shutdown-Token") != TOKEN:
                self._send(403, {"detail": "forbidden"})
            else:
                self._send(202, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
        elif self.path == "/api/llm/unload":
            self._send(200, STATUS["llm"])
        else:
            self._send(404, {"detail": "not found"})

    def log_message(self, fmt: str, *args) -> None:
        print("[fake-studio]", fmt % args, flush=True)


def main() -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    record = {
        "token_len": len(TOKEN),
        "token_hex": all(c in "0123456789abcdef" for c in TOKEN),
        "port": PORT,
        "home": str(HOME),
        "cloudfree_app": os.environ.get("CLOUDFREE_APP"),
        "pythonutf8": os.environ.get("PYTHONUTF8"),
        "appdir_leaked": "APPDIR" in os.environ,
    }
    (HOME / "fake-env.json").write_text(json.dumps(record), encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"[fake-studio] listening on 127.0.0.1:{PORT}", flush=True)
    server.serve_forever()
    print("[fake-studio] stopped", flush=True)


if __name__ == "__main__":
    main()
