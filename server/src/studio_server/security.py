"""Protection for an app that runs only on this computer (127.0.0.1/::1).

Cloudfree Studio listens on the loopback interface only. There is no login:
whoever sits at the computer may do everything. The danger therefore does not
come from the network but from the browser: a foreign web page that is open can
fire requests at http://localhost:<port>. And from the other accounts of the
computer, which reach the same address. What helps:

- Check the Host header strictly: only localhost, 127.0.0.1 or [::1] with the
  right port. That prevents DNS rebinding (a foreign domain that suddenly
  points to 127.0.0.1).
- The client address must be loopback (second line of defense besides binding).
- The program at the other end must belong to the account Studio runs in
  (`peer.py`). If this computer cannot say so at all, only `PROVEN_ONLY` is closed.
- State-changing requests (POST/PUT/PATCH/DELETE): `Origin`, if present, must be
  exactly our own address; `Origin: null` is rejected.
- `Sec-Fetch-Site: cross-site` or `same-site` (e.g. another service on
  localhost:3000) is rejected. Exception: a normal page navigation (GET,
  document) to the UI, because it reads nothing.
- Security headers on every response: CSP with `frame-ancestors 'none'`,
  `nosniff`, `Cross-Origin-Resource-Policy: same-origin`,
  `Referrer-Policy: no-referrer` and more.
- Limit the body size before FastAPI reads it.

Local API (`/v1`, opt-in, see local_api.py): for programs on this computer (curl, editors,
scripts) with a Bearer token, never for browsers. On top of the loopback and Host checks,
any `Origin` header, any `Sec-Fetch-Site` other than `none`, any `Sec-Fetch-Mode` (except a
lone `cors`, which only Node.js sends) and every `OPTIONS` request are rejected with 403; no
CORS headers are ever sent. Errors there have the OpenAI shape
`{"error": {"message", "type", "code", "param"}}`, under `/v1/messages` the Anthropic one.

Network: Cloudfree Studio itself never connects anywhere, except for model
downloads the person starts explicitly in the model manager (only to the catalog
hosts) and the update check the person starts with a click (one request to the GitHub
releases API). The CSP keeps `connect-src 'self'`: both run in the server, never in
the browser.
"""

from __future__ import annotations

import json
import time
from typing import Iterable
from urllib.parse import urlsplit

from . import enterprise, i18n, peer
from .i18n import msg

i18n.register({
    "security.enterprise": {
        "en": "This is not available in the Enterprise mode or not allowed by its policy.",
        "de": "Das gibt es im Modus Enterprise nicht, oder seine Richtlinie erlaubt es nicht.",
    },
    "security.offline": {
        "en": "This is not available in the Offline mode. You can change the mode under Settings › Security & privacy.",
        "de": "Das gibt es im Modus Offline nicht. Den Modus wechselst du unter Einstellungen › Sicherheit & Datenschutz.",
    },
    "security.bind_not_allowed": {
        "en": "STUDIO_HOST={host} is not allowed. Cloudfree Studio runs only on this computer (127.0.0.1 or ::1).",
        "de": "STUDIO_HOST={host} ist nicht erlaubt. Cloudfree Studio läuft nur auf diesem Computer (127.0.0.1 oder ::1).",
    },
    "security.local_only": {
        "en": "Cloudfree Studio can only be reached on this computer.",
        "de": "Cloudfree Studio ist nur auf diesem Computer erreichbar.",
    },
    "security.other_account": {
        "en": "Another account of this computer is using Cloudfree Studio. Only programs of the account that started it get an answer.",
        "de": "Ein anderes Konto dieses Computers benutzt Cloudfree Studio. Nur Programme des Kontos, das es gestartet hat, bekommen eine Antwort.",
    },
    "security.account_unknown": {
        "en": "Studio could not see whether this comes from your account on this computer. This works with files of your account, so it refused.",
        "de": "Studio konnte nicht erkennen, ob das aus deinem Konto auf diesem Computer kommt. Es geht hier um Dateien deines Kontos, deshalb hat es abgelehnt.",
    },
    "security.account_unclear": {
        "en": "Studio could not check just now which account of this computer this comes from. Try again.",
        "de": "Studio konnte gerade nicht prüfen, aus welchem Konto dieses Computers das kommt. Versuch es noch einmal.",
    },
    "security.wrong_host": {
        "en": "Cloudfree Studio can only be reached at http://localhost:{port}.",
        "de": "Cloudfree Studio ist nur unter http://localhost:{port} erreichbar.",
    },
    "security.foreign_site": {"en": "Request from a foreign site rejected.", "de": "Anfrage von fremder Seite abgelehnt."},
    "security.foreign_origin": {
        "en": "Request from a foreign origin rejected.",
        "de": "Anfrage von fremder Herkunft abgelehnt.",
    },
    "security.bad_request": {"en": "Invalid request.", "de": "Ungültige Anfrage."},
    "security.too_large": {"en": "Request is too large.", "de": "Anfrage ist zu groß."},
    "security.api_browser": {
        "en": "The local API is for programs on this computer, not for web pages in a browser.",
        "de": "Die lokale API ist für Programme auf diesem Computer, nicht für Webseiten im Browser.",
    },
})

# Local OpenAI-compatible API (local_api.py): own rules, OpenAI-shaped errors
API_PREFIX = "/v1"
# An agent sends its whole conversation, with everything it read, again at every step
API_BODY_LIMIT = 4 * 1024 * 1024
_API_ERROR_TYPES = {400: "invalid_request_error", 401: "authentication_error", 403: "permission_error",
                    404: "invalid_request_error", 405: "invalid_request_error", 413: "invalid_request_error",
                    421: "invalid_request_error", 422: "invalid_request_error", 429: "rate_limit_error"}


def is_api_path(path: str) -> bool:
    return path == API_PREFIX or path.startswith(API_PREFIX + "/")


def api_error_payload(status: int, message: str, code: str | None = None, param: str | None = None) -> dict:
    """{"error": {...}} as OpenAI clients expect it."""
    kind = _API_ERROR_TYPES.get(status, "server_error" if status >= 500 else "invalid_request_error")
    return {"error": {"message": message, "type": kind, "code": code, "param": param}}


_ANTHROPIC_ERROR_TYPES = {401: "authentication_error", 403: "permission_error", 404: "not_found_error",
                          413: "request_too_large", 429: "rate_limit_error", 503: "overloaded_error"}


def anthropic_error_payload(status: int, message: str) -> dict:
    """The same for `/v1/messages` (anthropic_api.py)."""
    kind = _ANTHROPIC_ERROR_TYPES.get(status, "api_error" if status >= 500 else "invalid_request_error")
    return {"type": "error", "error": {"type": kind, "message": message}}

# Largest allowed request body in bytes. Applies before FastAPI parses it.
BODY_LIMIT = 512 * 1024  # enough for a 100,000 character chat message
# Larger limits for single paths (prefix, bytes), e.g. uploads. First match wins.
PATH_BODY_LIMITS: list[tuple[str, int]] = [(API_PREFIX + "/", API_BODY_LIMIT)]
# Only {id}/{index} below it carries a model file. A single part, such as /license, is a JSON route of an entry
# that happens to be named "import".
MODEL_IMPORT_PREFIX = "/api/models/import/"


def body_limit(path: str) -> int:
    for prefix, limit in PATH_BODY_LIMITS:
        if path.startswith(prefix) and (prefix != MODEL_IMPORT_PREFIX or path.count("/") == prefix.count("/") + 1):
            return limit
    return BODY_LIMIT

LOOPBACK_CLIENTS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")
# Allowed values for STUDIO_HOST: loopback only
LOOPBACK_BIND = {"127.0.0.1", "::1", "localhost"}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# What reads or changes files outside Studio's folder, hands out a secret or starts a program: refused also when this
# computer cannot say whose program asks. Method ("" = every one) and start of the path. The routes that connect and
# start programs have the same rule (`connections._own_account`), and a question to a chat that searches the shared
# folders (app.py). `tests/test_peer.py` goes through all routes.
PROVEN_ONLY = (
    ("", "/api/agent/"),  # all but the list of the runs
    ("", "/api/backup/"),  # all but the state
    ("GET", "/api/connections"),  # commands and addresses can hold a key
    ("POST", "/api/update/apply"),
    ("GET", "/api/wissen/durchsuchen"),
    ("POST", "/api/wissen/ordner"),
    ("POST", "/api/wissen/suche"),
    ("", "/api/sources/"),
    ("POST", "/api/workspace/schedules"),
    ("PUT", "/api/workspace/schedules"),
    ("GET", "/api/workspace/schedules/files"),  # names in a folder of the person
    ("GET", "/api/local-api/token"),
    ("POST", "/api/local-api/token"),
)
# Refused requests share one row of the security log per this many seconds
DENIED_ROW_SECONDS = 60

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        # React sets inline styles via the DOM; a few libraries insert <style>.
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "media-src 'self' blob:",
        "font-src 'self'",
        "connect-src 'self'",
        "worker-src 'self' blob:",
        "manifest-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)

SECURITY_HEADERS: list[tuple[bytes, bytes]] = [
    (b"content-security-policy", CONTENT_SECURITY_POLICY.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    # A link in an answer must not make the browser look up its host name before a click
    (b"x-dns-prefetch-control", b"off"),
    # Microphone only for Studio itself (dictation), everything else off
    (b"permissions-policy", b"camera=(), geolocation=(), payment=(), usb=(), microphone=(self)"),
]


class BindError(ValueError):
    """STUDIO_HOST does not point to loopback."""


def check_bind_host(host: str) -> str:
    """Loopback only; anything else (0.0.0.0, LAN IP, ::) is an error."""
    value = (host or "").strip().lower().strip("[]")
    if value not in LOOPBACK_BIND:
        raise BindError(msg("security.bind_not_allowed", host=repr(host)))
    return value


def allowed_hosts(port: int) -> set[str]:
    """Allowed Host headers (lower case) for this port."""
    hosts = {f"{name}:{port}" for name in LOCAL_HOSTS}
    if port == 80:
        hosts |= set(LOCAL_HOSTS)
    return hosts


def host_allowed(host_header: str | None, port: int) -> bool:
    if not host_header:
        return False
    return host_header.strip().lower() in allowed_hosts(port)


def origin_allowed(origin: str, host_header: str | None, port: int) -> bool:
    """Origin must be exactly our own address (scheme http, same host and port)."""
    if not host_allowed(host_header, port):
        return False
    try:
        parts = urlsplit(origin.strip())
    except ValueError:
        return False
    if parts.scheme != "http" or not parts.netloc or parts.path not in ("", "/"):
        return False
    return parts.netloc.lower() == (host_header or "").strip().lower()


def _headers(scope) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in scope.get("headers", []):
        out[k.decode("latin-1").lower()] = v.decode("latin-1")
    return out


def _with_security_headers(headers: Iterable[tuple[bytes, bytes]]) -> list[tuple[bytes, bytes]]:
    out = list(headers)
    present = {k.lower() for k, _ in out}
    out.extend((k, v) for k, v in SECURITY_HEADERS if k not in present)
    return out


def proven_only(method: str, path: str) -> bool:
    path = path.lower()
    return any(method == (wanted or method) and path.startswith(start) for wanted, start in PROVEN_ONLY)


async def _reject(send, status: int, detail: str, path: str, code: str | None = None, headers: Iterable[tuple[bytes, bytes]] = ()) -> None:
    if is_api_path(path):
        messages = path == API_PREFIX + "/messages" or path.startswith(API_PREFIX + "/messages/")
        payload = anthropic_error_payload(status, detail) if messages else api_error_payload(status, detail, code)
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        ctype = b"application/json; charset=utf-8"
    elif path.startswith(("/api", "/media")):
        data = json.dumps({"detail": detail}, ensure_ascii=False).encode("utf-8")
        ctype = b"application/json; charset=utf-8"
    else:
        data = detail.encode("utf-8")
        ctype = b"text/plain; charset=utf-8"
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": _with_security_headers(
                [
                    (b"content-type", ctype),
                    (b"content-length", str(len(data)).encode()),
                    (b"cache-control", b"no-store"),
                    *headers,
                ]
            ),
        }
    )
    await send({"type": "http.response.body", "body": data})


def _is_navigation(method: str, headers: dict[str, str]) -> bool:
    return (
        method in ("GET", "HEAD")
        and headers.get("sec-fetch-mode") == "navigate"
        and headers.get("sec-fetch-dest", "document") in ("document", "")
    )


class LocalOnlyMiddleware:
    """Pure ASGI middleware (does not break SSE streams)."""

    def __init__(self, app, port: int):
        self.app = app
        self.port = int(port)
        self._denied = 0
        self._denied_row_at: float | None = None

    def _log_denied(self) -> None:
        """Any open web page can cause refused requests, and old logs are never deleted: one row stands for many."""
        self._denied += 1
        now = time.monotonic()
        if self._denied_row_at is None or now - self._denied_row_at >= DENIED_ROW_SECONDS:
            enterprise.audit("access_denied", count=self._denied)
            self._denied, self._denied_row_at = 0, now

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path: str = scope.get("path", "")
        method: str = scope.get("method", "GET").upper()
        headers = _headers(scope)
        client = scope.get("client")
        port = self.port

        if not client or client[0] not in LOOPBACK_CLIENTS:
            return await _reject(send, 403, msg("security.local_only"), path, "local_only")

        # Of two equal headers only one would be checked. No browser sends them twice.
        names = [name.lower() for name, _ in scope.get("headers", [])]
        if names.count(b"host") > 1 or names.count(b"origin") > 1:
            return await _reject(send, 400, msg("security.bad_request"), path, "bad_request")

        if not host_allowed(headers.get("host"), port):
            return await _reject(send, 421, msg("security.wrong_host", port=port), path, "wrong_host")

        # A route also matches before a line break at the end, a comparison with the path does not.
        if any(ord(c) < 32 or ord(c) == 127 for c in path):
            return await _reject(send, 400, msg("security.bad_request"), "/", "bad_path")

        connection = peer.of(scope)
        if connection is not None:
            account = await connection.account()
            if account not in (peer.OWN, peer.UNKNOWN):
                self._log_denied()
                why = "other_account" if account == peer.OTHER else "account_unclear"
                # The next connection is a new question
                return await _reject(send, 403, msg(f"security.{why}"), path, why, [(b"connection", b"close")])
            if account == peer.UNKNOWN and proven_only(method, path):
                self._log_denied()
                return await _reject(send, 403, msg("security.account_unknown"), path, "account_unknown")

        if enterprise.enabled():
            if path == "/api/enterprise/proof" and method == "GET":
                answer = enterprise.proof(headers.get("x-studio-nonce", ""))
                if answer is None:
                    return await _reject(send, 400, msg("security.bad_request"), path, "bad_nonce")
                await send({"type": "http.response.start", "status": 200,
                            "headers": _with_security_headers([(b"cache-control", b"no-store")])})
                return await send({"type": "http.response.body", "body": answer.encode()})
            if not enterprise.authorized(headers) or enterprise.blocked(method, path):
                self._log_denied()
                return await _reject(send, 403, msg(enterprise.denied()), path, "enterprise")

        site = headers.get("sec-fetch-site")
        # Browsers send the Sec-Fetch headers together. The `fetch` of Node.js (many editors and agents) sends
        # the mode alone: that is a program, and no page can leave the other headers out.
        lone_mode = headers.get("sec-fetch-mode") == "cors" and site is None and "sec-fetch-dest" not in headers
        if is_api_path(path) and (
            method == "OPTIONS"
            or "origin" in headers
            or (site is not None and site != "none")
            or "sec-fetch-mode" in headers and not lone_mode
        ):
            # browsers (any page, also our own UI) never reach the local API; no CORS, no preflight
            return await _reject(send, 403, msg("security.api_browser"), path, "browser_request")
        if site in ("cross-site", "same-site"):
            ui_page = not path.startswith(("/api", "/media"))
            if not (ui_page and _is_navigation(method, headers)):
                return await _reject(send, 403, msg("security.foreign_site"), path)

        if method in UNSAFE_METHODS:
            origin = headers.get("origin")
            if origin is not None and not origin_allowed(origin, headers.get("host"), port):
                return await _reject(send, 403, msg("security.foreign_origin"), path)
            if origin is None and site not in (None, "same-origin", "none"):
                return await _reject(send, 403, msg("security.foreign_origin"), path)

            # Limit the size before FastAPI reads the body.
            empty = method == "DELETE" and (path.startswith("/api/workspace/adapter/")
                                                 or path == "/api/workspace/transform/cache")
            limit = 0 if empty else body_limit(path)
            length = headers.get("content-length")
            if length is not None:
                try:
                    declared = int(length)
                except ValueError:
                    return await _reject(send, 400, msg("security.bad_request"), path)
                if declared > limit:
                    return await _reject(send, 413, msg("security.too_large"), path, "too_large")
            else:
                if limit and (path.startswith(("/api/workspace/adapter", "/api/workspace/transform", MODEL_IMPORT_PREFIX))
                              or path in ("/api/chat-import", "/api/videos/file", "/api/videos/music", "/api/videos/cut")):
                    return await _reject(send, 411, msg("security.bad_request"), path)
                # without Content-Length (chunked): count along and buffer within the limit
                body = await _read_limited(receive, limit)
                if body is None:
                    return await _reject(send, 413, msg("security.too_large"), path, "too_large")
                receive = _replay(body, receive)

        async def send_secure(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": _with_security_headers(message.get("headers", []))}
                if enterprise.enabled():
                    message["headers"] = [(k,v) for k,v in message["headers"] if k.lower()!=b"cache-control"]
                    message["headers"].append((b"cache-control", b"no-store"))
                elif path.startswith("/api") and all(k.lower() != b"cache-control" for k, _ in message["headers"]):
                    # chats and other content: no copy in the browser's cache (a temporary chat would outlive itself there)
                    message["headers"].append((b"cache-control", b"no-store"))
            await send(message)

        return await self.app(scope, receive, send_secure)


async def _read_limited(receive, limit: int) -> bytes | None:
    """Read the whole body; None as soon as it exceeds `limit` bytes."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            break
        if message["type"] != "http.request":
            continue
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
        if not message.get("more_body", False):
            break
    return b"".join(chunks)


def _replay(body: bytes, receive):
    sent = False

    async def replay():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay
