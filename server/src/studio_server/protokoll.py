"""Logdatei und „letzte Fehler“ – ohne Geheimnisse und ohne Prompts.

- `setup_logging(logs_dir)`: rotierende Datei `daten/logs/studio.log` (1 MB × 5,
  nur für den Besitzer lesbar) plus Warnungen auf stderr. Läuft nur in `main()`,
  nicht in Tests.
- `RedactFilter`: ersetzt Werte hinter Schlüsselwörtern wie token, code, key,
  passwort, cookie, sitzung durch „***“, auch in Ausnahmetexten.
- `ErrorRing`: behält die letzten Warnungen und Fehler (nur Text und Ausnahmeart,
  gekürzt, ohne Traceback) für die Diagnose-Seite.

Studio protokolliert Aufträge nur mit ihrer Blattnummer (B-0012), Chats gar nicht.
Ein Zugangscode existiert seit „Nur auf diesem Mac“ nicht mehr; es gibt also auch
nichts, was nur mit angeschlossenem Terminal ausgegeben werden dürfte.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import re
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOG_FILE = "studio.log"
LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 5
RING_SIZE = 50
MESSAGE_MAX = 300

_SECRET_RE = re.compile(
    r"(?i)\b(zugangscode|access[_ -]?code|token|api[_-]?key|key|passwort|password|secret|"
    r"cookie|sitzung(?:sschluessel)?|session)(\s*[=:]\s*)([^\s,;&\"']{4,})"
)


def redact(text: str) -> str:
    return _SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)


class RedactFilter(logging.Filter):
    """Geheimnisse aus Meldung und Ausnahmetext entfernen, bevor etwas geschrieben wird."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        clean = redact(msg)
        if clean != msg:
            record.msg = clean
            record.args = None
        if record.exc_info and record.exc_info[1] is not None:
            exc = record.exc_info[1]
            text = str(exc)
            if redact(text) != text:
                # Ausnahme nicht verändern (gehört dem Aufrufer): nur ohne Text protokollieren
                record.exc_info = None
                record.exc_text = None
                record.msg = f"{record.msg} ({type(exc).__name__}: {redact(text)})"
        return True


class ErrorRing(logging.Handler):
    """Die letzten Warnungen und Fehler für die Diagnose-Seite."""

    def __init__(self, size: int = RING_SIZE) -> None:
        super().__init__(level=logging.WARNING)
        self.addFilter(RedactFilter())
        self._items: deque[dict[str, Any]] = deque(maxlen=size)
        self._lock_items = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001
            msg = str(record.msg)
        if record.exc_info and record.exc_info[1] is not None:
            exc = record.exc_info[1]
            first = (str(exc).splitlines() or [""])[0]
            msg = f"{msg} ({type(exc).__name__}{': ' + first if first else ''})"
        msg = redact(" ".join(msg.split()))
        if len(msg) > MESSAGE_MAX:
            msg = msg[: MESSAGE_MAX - 1] + "…"
        item = {
            "at": datetime.fromtimestamp(record.created, timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z"),
            "level": "fehler" if record.levelno >= logging.ERROR else "warnung",
            "source": record.name.removeprefix("studio_server.").removeprefix("studio."),
            "message": msg,
        }
        with self._lock_items:
            self._items.append(item)

    def items(self) -> list[dict[str, Any]]:
        with self._lock_items:
            return list(reversed(self._items))


# Loggers, an denen Ring und Datei hängen (uvicorn gibt nicht an root weiter)
_LOGGERS = ("", "uvicorn")  # uvicorn.error gibt an uvicorn weiter


def attach(handler: logging.Handler) -> None:
    for name in _LOGGERS:
        lg = logging.getLogger(name)
        if handler not in lg.handlers:
            lg.addHandler(handler)


def detach(handler: logging.Handler) -> None:
    for name in _LOGGERS:
        lg = logging.getLogger(name)
        if handler in lg.handlers:
            lg.removeHandler(handler)


class PrivateRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """RotatingFileHandler, dessen Dateien immer 0600 sind.

    Der normale Handler öffnet die Datei nach dem Rotieren mit `open()` und damit
    mit der Umask (meist 0644). Hier wird sie mit 0600 angelegt und nach jedem
    Rotieren werden auch die Sicherungen (studio.log.1 …) nachgezogen.
    """

    def _open(self):  # type: ignore[override]
        fd = os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.fchmod(fd, 0o600)  # auch eine schon vorhandene Datei
        except OSError:
            pass
        return open(fd, self.mode, encoding=self.encoding, errors=self.errors)

    def doRollover(self) -> None:
        super().doRollover()
        for i in range(1, self.backupCount + 1):
            try:
                os.chmod(f"{self.baseFilename}.{i}", 0o600)
            except OSError:
                pass


# Von setup_logging angehängte Handler (für teardown_logging)
_INSTALLED: list[tuple[str, logging.Handler]] = []


def setup_logging(logs_dir: Path) -> Path | None:
    """Rotierende Logdatei einrichten. Gibt den Pfad zurück (None, wenn nicht möglich)."""
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    stderr = logging.StreamHandler()
    stderr.setLevel(logging.WARNING)
    stderr.setFormatter(fmt)
    stderr.addFilter(RedactFilter())
    root.addHandler(stderr)
    _INSTALLED.append(("", stderr))
    path = Path(logs_dir) / LOG_FILE
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)  # auch ein schon vorhandener Ordner
        except OSError:
            pass
        handler = PrivateRotatingFileHandler(
            path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
        )
    except OSError:
        root.warning("Logdatei %s ließ sich nicht anlegen", path)
        return None
    handler.setLevel(logging.INFO)
    handler.setFormatter(fmt)
    handler.addFilter(RedactFilter())
    attach(handler)
    _INSTALLED.extend((name, handler) for name in _LOGGERS)
    # Nicht doppelt auf stderr: uvicorn schreibt selbst dorthin
    return path


def teardown_logging() -> None:
    """Alles wieder abhängen, was setup_logging/reattach_uvicorn angehängt haben (Tests)."""
    closed: set[int] = set()
    while _INSTALLED:
        name, handler = _INSTALLED.pop()
        lg = logging.getLogger(name)
        if handler in lg.handlers:
            lg.removeHandler(handler)
        if id(handler) not in closed:
            closed.add(id(handler))
            handler.close()


def reattach_uvicorn() -> None:
    """Nach `uvicorn.Config(...)`: Handler des Root-Loggers auch an uvicorn hängen.

    uvicorn richtet seine Logger per dictConfig neu ein (eigene Handler, ohne
    Weitergabe an root). Ohne das fehlen Fehler wie „Exception in ASGI application“
    in Logdatei und Diagnose.
    """
    root = logging.getLogger()
    extra = [h for h in root.handlers if isinstance(h, (logging.FileHandler, ErrorRing))]
    lg = logging.getLogger("uvicorn")  # uvicorn.error gibt an uvicorn weiter
    for handler in extra:
        if handler not in lg.handlers:
            lg.addHandler(handler)
            _INSTALLED.append(("uvicorn", handler))
