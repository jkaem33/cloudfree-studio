"""Log file and "recent errors" - without secrets and without prompts.

- `setup_logging(logs_dir)`: rotating file `data/logs/studio.log` (`daten/logs/` in
  legacy installs; 1 MB × 5, readable only by the owner) plus warnings on stderr.
  Runs only in `main()`, not in tests.
- `RedactFilter`: replaces values after keywords such as token, code, key,
  passwort, cookie, sitzung with "***", in exception texts too.
- `ErrorRing`: keeps the latest warnings and errors (text and exception type only,
  shortened, without traceback) for the diagnostics page.

Studio logs jobs only by their sheet number (B-0012) and chats not at all.
An access code no longer exists since "Only on this Mac", so there is also
nothing that may only be printed with a terminal attached.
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
    r"(?i)(?<![^\W_])(zugangscode|access[_ -]?code|token|api[_-]?key|key|passwort|password|secret|"
    r"cookie|sitzung(?:sschluessel)?|session|auth)(\s*[=:]\s*)([^\s,;&\"']{4,})"
)


# Local API token (local_api.py) and Bearer headers, wherever they appear
_TOKEN_RE = re.compile(r"\bcfs_[A-Za-z0-9_-]{4,}")
_BEARER_RE = re.compile(r"(?i)\b(bearer)(\s+)([^\s,;\"']{4,})")


def redact(text: str) -> str:
    text = _SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)
    text = _TOKEN_RE.sub("cfs_***", text)
    return _BEARER_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)


class RedactFilter(logging.Filter):
    """Remove secrets from the message and exception text before anything is written."""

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
                # Do not change the exception (it belongs to the caller): log it without its text
                record.exc_info = None
                record.exc_text = None
                record.msg = f"{record.msg} ({type(exc).__name__}: {redact(text)})"
        return True


class ErrorRing(logging.Handler):
    """The latest warnings and errors for the diagnostics page."""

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


# Loggers the ring and the file hang on (uvicorn does not propagate to root)
_LOGGERS = ("", "uvicorn")  # uvicorn.error propagates to uvicorn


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
    """RotatingFileHandler whose files are always 0600.

    After rotating, the standard handler opens the file with `open()` and thus
    with the umask (usually 0644). Here it is created with 0600, and after each
    rotation the backups (studio.log.1 …) are fixed up too.
    """

    def _open(self):  # type: ignore[override]
        # O_BINARY (Windows): the text layer of open() writes the line endings, not the C runtime as well
        fd = os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
        try:
            os.fchmod(fd, 0o600)  # an existing file too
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


# Handlers attached by setup_logging (for teardown_logging)
_INSTALLED: list[tuple[str, logging.Handler]] = []


def setup_logging(logs_dir: Path) -> Path | None:
    """Set up the rotating log file. Returns its path (None if not possible)."""
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    # They note every address, and the one of a connected program can hold a key
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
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
            os.chmod(path.parent, 0o700)  # an existing folder too
        except OSError:
            pass
        handler = PrivateRotatingFileHandler(
            path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
        )
    except OSError:
        root.warning("Could not create log file %s", path)
        return None
    handler.setLevel(logging.INFO)
    handler.setFormatter(fmt)
    handler.addFilter(RedactFilter())
    attach(handler)
    _INSTALLED.extend((name, handler) for name in _LOGGERS)
    # Not twice on stderr: uvicorn writes there itself
    return path


def teardown_logging() -> None:
    """Detach everything that setup_logging/reattach_uvicorn attached (tests)."""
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
    """After `uvicorn.Config(...)`: attach the root logger's handlers to uvicorn too.

    uvicorn sets up its loggers again via dictConfig (own handlers, no propagation
    to root). Without this, errors such as "Exception in ASGI application" are
    missing from the log file and the diagnostics.
    """
    root = logging.getLogger()
    extra = [h for h in root.handlers if isinstance(h, (logging.FileHandler, ErrorRing))]
    lg = logging.getLogger("uvicorn")  # uvicorn.error propagates to uvicorn
    for handler in extra:
        if handler not in lg.handlers:
            lg.addHandler(handler)
            _INSTALLED.append(("uvicorn", handler))
