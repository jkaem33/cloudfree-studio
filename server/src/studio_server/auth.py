"""Zugang im Heimnetz: lokal ohne Code, sonst Sitzungs-Cookie nach Login.

- Lokal heißt: Client-Adresse 127.0.0.1/::1 UND Host-Header localhost,
  127.0.0.1 oder [::1] (Schutz gegen DNS-Rebinding).
- Alle anderen brauchen das Cookie `studio_session`, das `POST /api/login`
  gegen den Zugangscode ausgibt.
- Login-Bremse: nach 5 Fehlversuchen pro IP 60 s Sperre.
- Zustandsändernde Anfragen prüfen `Origin` (falls vorhanden) gegen den Host.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

COOKIE_NAME = "studio_session"
SESSION_SECONDS = 30 * 24 * 3600
MAX_FAILURES = 5
LOCK_SECONDS = 60
# Fehlversuche ohne neue Versuche verfallen nach dieser Zeit
FAILURE_WINDOW_SECONDS = 15 * 60
# Obergrenze für gemerkte Adressen (Schutz vor Speicherwachstum)
MAX_TRACKED_IPS = 1000

# Größte erlaubte Anfrage (Body) in Bytes. Gilt vor dem Parsen in FastAPI.
LOGIN_BODY_LIMIT = 4 * 1024
BODY_LIMIT = 512 * 1024  # reicht für 100 000 Zeichen Chat-Nachricht

# Gut lesbar: ohne 0/O, 1/I/l
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8

LOCAL_CLIENTS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}

# Ohne Anmeldung erreichbar (Login-Seite selbst)
PUBLIC_API = {"/api/login", "/api/session"}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def generate_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalize_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def format_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}" if len(code) == 8 else code


def _write_secret(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(value + "\n")
    os.chmod(path, 0o600)


def load_or_create_code(path: Path) -> str:
    if path.exists():
        code = normalize_code(path.read_text(encoding="utf-8"))
        if len(code) >= 6:
            if (path.stat().st_mode & 0o077) != 0:
                os.chmod(path, 0o600)
            return code
    code = generate_code()
    _write_secret(path, code)
    return code


def load_or_create_secret(path: Path) -> bytes:
    if path.exists():
        value = path.read_text(encoding="utf-8").strip()
        if len(value) >= 32:
            return value.encode()
    value = secrets.token_hex(32)
    _write_secret(path, value)
    return value.encode()


def host_name(host_header: str) -> str:
    """Hostname aus dem Host-Header ohne Port, IPv6 mit Klammern."""
    host = host_header.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end != -1 else host
    return host.split(":", 1)[0]


def is_local_request(client_host: str | None, host_header: str | None) -> bool:
    if not client_host or client_host not in LOCAL_CLIENTS:
        return False
    if not host_header:
        return False
    return host_name(host_header) in LOCAL_HOSTS


def origin_matches(origin: str, host_header: str | None) -> bool:
    if not host_header:
        return False
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    return parts.netloc.lower() == host_header.strip().lower()


@dataclass
class _Attempts:
    failures: int = 0
    locked_until: float = 0.0
    last: float = 0.0


@dataclass
class AuthManager:
    code: str
    secret: bytes
    clock: Callable[[], float] = time.time
    _attempts: dict[str, _Attempts] = field(default_factory=dict)

    # ---- Sitzungen -------------------------------------------------------
    def _sign(self, payload: str) -> str:
        key = self.secret + b"|" + self.code.encode()
        return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()

    def issue_session(self) -> str:
        expiry = int(self.clock()) + SESSION_SECONDS
        payload = f"{expiry}.{secrets.token_hex(8)}"
        return f"{payload}.{self._sign(payload)}"

    def verify_session(self, token: str | None) -> bool:
        if not token or token.count(".") != 2:
            return False
        payload, sig = token.rsplit(".", 1)
        if not hmac.compare_digest(sig, self._sign(payload)):
            return False
        try:
            expiry = int(payload.split(".", 1)[0])
        except ValueError:
            return False
        return expiry > self.clock()

    # ---- Login-Bremse ----------------------------------------------------
    def locked_seconds(self, ip: str) -> int:
        a = self._attempts.get(ip)
        if not a:
            return 0
        remaining = a.locked_until - self.clock()
        return max(0, int(remaining + 0.999)) if remaining > 0 else 0

    def check_code(self, ip: str, code: str) -> bool:
        """Code prüfen und Fehlversuche zählen. Aufrufer prüft vorher die Sperre."""
        given = normalize_code(code or "")
        ok = hmac.compare_digest(
            hashlib.sha256(given.encode()).digest(),
            hashlib.sha256(self.code.encode()).digest(),
        )
        if ok:
            self._attempts.pop(ip, None)
            return True
        now = self.clock()
        self._prune(now)
        a = self._attempts.setdefault(ip, _Attempts())
        a.last = now
        a.failures += 1
        if a.failures >= MAX_FAILURES:
            a.failures = 0
            a.locked_until = self.clock() + LOCK_SECONDS
        return False

    def _prune(self, now: float) -> None:
        """Abgelaufene Einträge entfernen und die Anzahl begrenzen."""
        stale = [
            ip
            for ip, a in self._attempts.items()
            if a.locked_until <= now and now - a.last > FAILURE_WINDOW_SECONDS
        ]
        for ip in stale:
            del self._attempts[ip]
        overflow = len(self._attempts) - (MAX_TRACKED_IPS - 1)
        if overflow > 0:
            # zuerst die ältesten, gesperrte Adressen möglichst behalten
            order = sorted(self._attempts.items(), key=lambda kv: (kv[1].locked_until > now, kv[1].last))
            for ip, _ in order[:overflow]:
                del self._attempts[ip]

    # ---- Anfrage-Prüfung -------------------------------------------------
    def is_authenticated(self, client_host: str | None, headers: dict[str, str]) -> tuple[bool, bool]:
        """(local, authenticated)"""
        local = is_local_request(client_host, headers.get("host"))
        if local:
            return True, True
        token = _cookie_value(headers.get("cookie", ""), COOKIE_NAME)
        return False, self.verify_session(token)


def _cookie_value(cookie_header: str, name: str) -> str | None:
    for part in cookie_header.split(";"):
        k, _, v = part.strip().partition("=")
        if k == name:
            return v.strip().strip('"') or None
    return None


def _headers(scope) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in scope.get("headers", []):
        key = k.decode("latin-1").lower()
        val = v.decode("latin-1")
        out[key] = f"{out[key]}; {val}" if key == "cookie" and key in out else val
    return out


async def _send_json(send, status: int, body: dict) -> None:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(data)).encode()),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": data})


class AccessMiddleware:
    """Reine ASGI-Middleware (bricht SSE-Streams nicht)."""

    def __init__(self, app, get_auth: Callable[[], AuthManager]):
        self.app = app
        self.get_auth = get_auth

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path: str = scope.get("path", "")
        method: str = scope.get("method", "GET").upper()
        headers = _headers(scope)

        if method in UNSAFE_METHODS:
            origin = headers.get("origin")
            if origin is not None and not origin_matches(origin, headers.get("host")):
                return await _send_json(
                    send, 403, {"detail": "Anfrage von fremder Herkunft abgelehnt."}
                )

        protected = (path.startswith("/api/") or path == "/api" or path.startswith("/media/")) and path not in PUBLIC_API
        if protected:
            client = scope.get("client")
            auth = self.get_auth()
            _, ok = auth.is_authenticated(client[0] if client else None, headers)
            if not ok:
                return await _send_json(
                    send, 401, {"detail": "Anmeldung erforderlich. Bitte Zugangscode eingeben."}
                )

        if method in UNSAFE_METHODS:
            # Größe begrenzen, bevor FastAPI den Body liest (POST /api/login ist öffentlich).
            limit = LOGIN_BODY_LIMIT if path == "/api/login" else BODY_LIMIT
            length = headers.get("content-length")
            if length is not None:
                try:
                    declared = int(length)
                except ValueError:
                    return await _send_json(send, 400, {"detail": "Ungültige Anfrage."})
                if declared > limit:
                    return await _send_json(send, 413, {"detail": "Anfrage ist zu groß."})
            else:
                # ohne Content-Length (chunked): mitzählen und begrenzt puffern
                body = await _read_limited(receive, limit)
                if body is None:
                    return await _send_json(send, 413, {"detail": "Anfrage ist zu groß."})
                receive = _replay(body, receive)
        return await self.app(scope, receive, send)


async def _read_limited(receive, limit: int) -> bytes | None:
    """Ganzen Body lesen; None, sobald er `limit` Bytes überschreitet."""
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
