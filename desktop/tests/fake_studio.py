"""A stand-in for the Studio server, for the desktop app's CI smoke test (stdlib only).

Started by the fake repo's start.sh, exactly like the real start script would start the server.
It answers GET /api/status like Studio (with an "engine" key), records what the app passed in its
environment to $STUDIO_HOME/fake-env.json (the token only as its length) and stops on
POST /api/app/shutdown with the right X-Studio-Shutdown-Token, like the real route.

With STUDIO_ENTERPRISE_KEY (Offline and Enterprise) it behaves like the real middleware: it proves that it knows the
key, refuses everything without it, and `GET /api/app/pending` answers FAKE_ACTION as soon as the page was opened with
the cookie. $STUDIO_HOME/fake-session.json says how the page and the app came in.
Binds 127.0.0.1 only.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(os.environ.get("STUDIO_PORT", "8877"))
HOME = Path(os.environ.get("STUDIO_HOME", "."))
TOKEN = os.environ.pop("STUDIO_SHUTDOWN_TOKEN", "")
KEY = os.environ.pop("STUDIO_ENTERPRISE_KEY", "")
ACTION = os.environ.get("FAKE_ACTION") or None
SEEN: dict = {"page_with_cookie": False, "app_with_header": False, "refused": []}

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

    def _authorized(self) -> bool:
        """True without a key. Remembers how the request showed it."""
        if not KEY:
            return True
        cookies = [part.strip() for part in self.headers.get("Cookie", "").split(";")]
        if self.headers.get("X-Studio-Session") == KEY:
            SEEN["app_with_header"] = True
        elif f"studio_session={KEY}" in cookies:
            SEEN["page_with_cookie"] = SEEN["page_with_cookie"] or self.path == "/"
        else:
            SEEN["refused"].append(self.path)
            self._note()
            self._send(403, {"detail": "session"})
            return False
        self._note()
        return True

    def _note(self) -> None:
        SEEN["host"] = self.headers.get("Host")
        (HOME / "fake-session.json").write_text(json.dumps(SEEN), encoding="utf-8")

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        if KEY and self.path == "/api/enterprise/proof":
            nonce = self.headers.get("X-Studio-Nonce", "")
            data = hmac.new(KEY.encode(), nonce.encode(), hashlib.sha256).hexdigest().encode()
            self.send_response(200 if len(nonce) == 64 else 400)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if not self._authorized():
            return
        if self.path == "/api/app/pending":
            if self.headers.get("X-Studio-Shutdown-Token") != TOKEN:
                self._send(403, {"detail": "forbidden"})
            else:
                self._send(200, {"action": ACTION if SEEN["page_with_cookie"] else None})
        elif self.path == "/api/status":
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
        if not self._authorized():
            return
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
        "key_len": len(KEY),
        "mode": os.environ.get("STUDIO_MODE"),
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
