"""Schutz für eine App, die nur auf diesem Mac läuft (127.0.0.1/::1).

Studio lauscht ausschließlich auf der Loopback-Schnittstelle. Es gibt keinen
Login: Wer am Mac sitzt, darf alles. Die Gefahr kommt deshalb nicht aus dem
Netz, sondern aus dem Browser: Eine fremde Webseite, die gerade offen ist, kann
Anfragen an http://localhost:<port> auslösen. Dagegen hilft:

- Host-Header streng prüfen: nur localhost, 127.0.0.1 oder [::1] mit dem
  richtigen Port. Das verhindert DNS-Rebinding (eine fremde Domain, die
  plötzlich auf 127.0.0.1 zeigt).
- Client-Adresse muss Loopback sein (doppelte Absicherung zum Binden).
- Zustandsändernde Anfragen (POST/PUT/PATCH/DELETE): `Origin` muss, falls
  vorhanden, genau die eigene Adresse sein; `Origin: null` wird abgelehnt.
- `Sec-Fetch-Site: cross-site` oder `same-site` (z. B. ein anderer Dienst auf
  localhost:3000) wird abgelehnt. Ausnahme: eine normale Seitennavigation
  (GET, Dokument) auf die Oberfläche, denn sie liest nichts aus.
- Sicherheits-Header auf jeder Antwort: CSP mit `frame-ancestors 'none'`,
  `nosniff`, `Cross-Origin-Resource-Policy: same-origin`,
  `Referrer-Policy: no-referrer` und weitere.
- Größe des Bodys begrenzen, bevor FastAPI ihn liest.
"""

from __future__ import annotations

import json
from typing import Iterable
from urllib.parse import urlsplit

# Größte erlaubte Anfrage (Body) in Bytes. Gilt vor dem Parsen in FastAPI.
BODY_LIMIT = 512 * 1024  # reicht für 100 000 Zeichen Chat-Nachricht
# Größere Grenzen für einzelne Pfade (Präfix, Bytes), z. B. Uploads. Erster Treffer gilt.
PATH_BODY_LIMITS: list[tuple[str, int]] = []


def body_limit(path: str) -> int:
    for prefix, limit in PATH_BODY_LIMITS:
        if path.startswith(prefix):
            return limit
    return BODY_LIMIT

LOOPBACK_CLIENTS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")
# Erlaubte Werte für STUDIO_HOST: nur Loopback
LOOPBACK_BIND = {"127.0.0.1", "::1", "localhost"}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        # React setzt Inline-Styles über das DOM; ein paar Bibliotheken fügen <style> ein.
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
    # Mikrofon nur für Studio selbst (Diktat), alles andere aus
    (b"permissions-policy", b"camera=(), geolocation=(), payment=(), usb=(), microphone=(self)"),
]


class BindError(ValueError):
    """STUDIO_HOST zeigt nicht auf Loopback."""


def check_bind_host(host: str) -> str:
    """Nur Loopback erlaubt; alles andere (0.0.0.0, LAN-IP, ::) ist ein Fehler."""
    value = (host or "").strip().lower().strip("[]")
    if value not in LOOPBACK_BIND:
        raise BindError(
            f"STUDIO_HOST={host!r} ist nicht erlaubt. Cloudfree Studio läuft nur auf diesem Mac "
            "(127.0.0.1 oder ::1)."
        )
    return value


def allowed_hosts(port: int) -> set[str]:
    """Erlaubte Host-Header (kleingeschrieben) für diesen Port."""
    hosts = {f"{name}:{port}" for name in LOCAL_HOSTS}
    if port == 80:
        hosts |= set(LOCAL_HOSTS)
    return hosts


def host_allowed(host_header: str | None, port: int) -> bool:
    if not host_header:
        return False
    return host_header.strip().lower() in allowed_hosts(port)


def origin_allowed(origin: str, host_header: str | None, port: int) -> bool:
    """Origin muss genau die eigene Adresse sein (Schema http, gleicher Host und Port)."""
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


async def _reject(send, status: int, detail: str, path: str) -> None:
    if path.startswith(("/api", "/media")):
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
    """Reine ASGI-Middleware (bricht SSE-Streams nicht)."""

    def __init__(self, app, port: int):
        self.app = app
        self.port = int(port)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path: str = scope.get("path", "")
        method: str = scope.get("method", "GET").upper()
        headers = _headers(scope)
        client = scope.get("client")
        port = self.port

        if not client or client[0] not in LOOPBACK_CLIENTS:
            return await _reject(send, 403, "Cloudfree Studio ist nur auf diesem Mac erreichbar.", path)

        if not host_allowed(headers.get("host"), port):
            return await _reject(
                send, 421, f"Cloudfree Studio ist nur unter http://localhost:{port} erreichbar.", path
            )

        site = headers.get("sec-fetch-site")
        if site in ("cross-site", "same-site"):
            ui_page = not path.startswith(("/api", "/media"))
            if not (ui_page and _is_navigation(method, headers)):
                return await _reject(send, 403, "Anfrage von fremder Seite abgelehnt.", path)

        if method in UNSAFE_METHODS:
            origin = headers.get("origin")
            if origin is not None and not origin_allowed(origin, headers.get("host"), port):
                return await _reject(send, 403, "Anfrage von fremder Herkunft abgelehnt.", path)
            if origin is None and site not in (None, "same-origin", "none"):
                return await _reject(send, 403, "Anfrage von fremder Herkunft abgelehnt.", path)

            # Größe begrenzen, bevor FastAPI den Body liest.
            limit = body_limit(path)
            length = headers.get("content-length")
            if length is not None:
                try:
                    declared = int(length)
                except ValueError:
                    return await _reject(send, 400, "Ungültige Anfrage.", path)
                if declared > limit:
                    return await _reject(send, 413, "Anfrage ist zu groß.", path)
            else:
                # ohne Content-Length (chunked): mitzählen und begrenzt puffern
                body = await _read_limited(receive, limit)
                if body is None:
                    return await _reject(send, 413, "Anfrage ist zu groß.", path)
                receive = _replay(body, receive)

        async def send_secure(message):
            if message["type"] == "http.response.start":
                message = {**message, "headers": _with_security_headers(message.get("headers", []))}
            await send(message)

        return await self.app(scope, receive, send_secure)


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
