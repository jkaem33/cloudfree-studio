"""Cloudfree Studio: local AI server (chat with a local LLM, images via the local image engine)."""

from __future__ import annotations

import os
import socket

from . import i18n
from .i18n import msg

# Force offline mode before any module loads huggingface_hub/transformers: these
# libraries read the variables at import. Studio loads models only from local
# folders and never goes online at runtime, except for model downloads the person
# starts explicitly in the model manager (plain HTTPS to the catalog hosts).
OFFLINE_ENV = {
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    "HF_DATASETS_OFFLINE": "1",
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "HF_HUB_DISABLE_IMPLICIT_TOKEN": "1",
    "DO_NOT_TRACK": "1",
}


def enforce_offline_env() -> None:
    os.environ.update(OFFLINE_ENV)


enforce_offline_env()


def loopback_sockets(host: str, port: int) -> list[socket.socket]:
    """Listening sockets on loopback only.

    `127.0.0.1` (or `localhost`): IPv4 and, if possible, also `::1`, so that
    http://localhost answers over IPv6 too. `::1`: IPv6 only.
    """
    targets: list[tuple[int, str]] = []
    if host in ("127.0.0.1", "localhost"):
        targets.append((socket.AF_INET, "127.0.0.1"))
        targets.append((socket.AF_INET6, "::1"))
    else:
        targets.append((socket.AF_INET6, "::1"))
    sockets: list[socket.socket] = []
    for i, (family, addr) in enumerate(targets):
        s = socket.socket(family, socket.SOCK_STREAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6:
                s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            s.bind((addr, port))
            s.listen(2048)
            s.setblocking(False)
        except OSError:
            s.close()
            if i == 0:
                raise
            continue  # ::1 is a bonus (e.g. IPv6 off)
        sockets.append(s)
        if port == 0:
            port = s.getsockname()[1]
    return sockets


# Lock held for the whole run time (data/studio.lock); never close it
_INSTANCE_LOCK: int | None = None


class AlreadyRunning(Exception):
    pass


def acquire_instance_lock(lock_file) -> int:
    """Exclusive lock per STUDIO_HOME (flock on data/studio.lock).

    A second Studio with the same data folder (even on another port) would, at
    start, stop the image engine of the first one, empty its work folder and mark
    its half-written answers as interrupted. The lock holds as long as the process
    lives and goes away with it (also on kill -9).
    """
    import fcntl
    from pathlib import Path

    path = Path(lock_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            other = os.pread(fd, 32, 0).decode("ascii", "replace").strip()
        except OSError:
            other = ""
        os.close(fd)
        raise AlreadyRunning(other) from None
    os.ftruncate(fd, 0)
    os.pwrite(fd, f"{os.getpid()}\n".encode("ascii"), 0)
    return fd


def port_answers(port: int, timeout: float = 0.5) -> bool:
    """Does someone already accept connections on 127.0.0.1/::1:<port>?

    Needed because macOS with SO_REUSEADDR allows a 127.0.0.1 bind next to a
    foreign 0.0.0.0 bind (e.g. an old Studio still listening on the home network).
    """
    if port <= 0:
        return False
    for addr in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((addr, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def _hangup_as_terminate() -> None:
    """Treat SIGHUP (terminal window closed) like SIGTERM.

    uvicorn only catches SIGINT and SIGTERM. Without this, Python ends at once on
    SIGHUP without cleaning up, and a running image engine keeps computing orphaned.
    """
    import os
    import signal

    def _forward(_signum, _frame) -> None:
        os.kill(os.getpid(), signal.SIGTERM)

    try:
        signal.signal(signal.SIGHUP, _forward)
    except (ValueError, OSError, AttributeError):
        pass


i18n.register({
    "startup.error": {"en": "Error: {detail}", "de": "Fehler: {detail}"},
    "startup.already_running": {
        "en": "Error: Cloudfree Studio is already running with this data folder{pid}. Quit the other one first.",
        "de": "Fehler: Cloudfree Studio läuft schon mit diesem Datenordner{pid}. Erst das andere beenden.",
    },
    "startup.pid": {"en": " (PID {pid})", "de": " (PID {pid})"},
    "startup.lock_failed": {
        "en": "Error: Could not create the lock file in {folder} ({reason}).",
        "de": "Fehler: Sperrdatei in {folder} ließ sich nicht anlegen ({reason}).",
    },
    "startup.port_answers": {
        "en": "Error: A server already answers on port {port} (is Cloudfree Studio still running?). Quit it first.",
        "de": "Fehler: Auf Port {port} antwortet schon ein Server (läuft Cloudfree Studio noch?). Erst beenden.",
    },
    "startup.port_busy": {
        "en": "Error: Port {port} on {host} is not free ({reason}).",
        "de": "Fehler: Port {port} auf {host} ist nicht frei ({reason}).",
    },
    "startup.running": {"en": "  Cloudfree Studio is running.", "de": "  Cloudfree Studio läuft."},
    "startup.address": {
        "en": "  Address:      http://localhost:{port}  (this computer only)",
        "de": "  Adresse:      http://localhost:{port}  (nur auf diesem Computer)",
    },
    "startup.images": {"en": "  Images:       {path}", "de": "  Bilder:       {path}"},
    "startup.log_file": {"en": "  Log file:     {path}", "de": "  Logdatei:     {path}"},
    "startup.engine_ready": {
        "en": "  Image engine: {label} {version}: ready, offline",
        "de": "  Bild-Engine:  {label} {version}: bereit, offline",
    },
    "startup.engine_not_ready": {
        "en": "  Image engine: {label}: NOT ready – {detail}",
        "de": "  Bild-Engine:  {label}: NICHT bereit – {detail}",
    },
    "startup.engine_not_ready_hint": {
        "en": "                Chat works; image jobs wait until the engine is ready.",
        "de": "                Chat funktioniert, Bildaufträge warten, bis die Engine bereit ist.",
    },
    "startup.stopped": {"en": "\n  Cloudfree Studio stopped.", "de": "\n  Cloudfree Studio beendet."},
})


def main() -> None:
    import logging
    import sys

    import uvicorn

    from .app import create_app
    from .config import load_settings
    from .preferences import read_language
    from .logs import reattach_uvicorn, setup_logging
    from .security import BindError, check_bind_host

    settings = load_settings()
    # Terminal output follows the stored UI language (English until the person picks German)
    lang = read_language(settings.settings_file)
    i18n.set_fallback(lambda: lang)
    try:
        host = check_bind_host(settings.host)
    except BindError as exc:
        print(msg("startup.error", detail=exc), file=sys.stderr)
        raise SystemExit(2) from None
    port = settings.port
    # Only one Studio per data folder: before create_app, whose cleanup (stop an
    # orphaned engine, empty the work folder) would otherwise hit the running one.
    global _INSTANCE_LOCK
    try:
        _INSTANCE_LOCK = acquire_instance_lock(settings.lock_file)
    except AlreadyRunning as exc:
        pid = msg("startup.pid", pid=exc) if str(exc).isdigit() else ""
        print(msg("startup.already_running", pid=pid), file=sys.stderr)
        raise SystemExit(1) from None
    except OSError as exc:
        print(msg("startup.lock_failed", folder=settings.data_dir, reason=exc.strerror), file=sys.stderr)
        raise SystemExit(1) from None
    if port_answers(port):
        print(msg("startup.port_answers", port=port), file=sys.stderr)
        raise SystemExit(1)
    try:
        sockets = loopback_sockets(host, port)
    except OSError as exc:
        print(msg("startup.port_busy", port=port, host=host, reason=exc.strerror), file=sys.stderr)
        raise SystemExit(1) from None
    if port == 0:  # tests: the port actually assigned also applies to the host check
        import dataclasses

        port = sockets[0].getsockname()[1]
        settings = dataclasses.replace(settings, port=port)

    # Rotating log file data/logs/studio.log (no secrets, no prompts)
    log_file = setup_logging(settings.logs_dir)
    app = create_app(settings)
    studio = app.state.studio

    print(flush=True)
    print(msg("startup.running"))
    print(msg("startup.address", port=port))
    print(msg("startup.images", path=settings.images_dir))
    if log_file is not None:
        print(msg("startup.log_file", path=log_file))
    status = studio.jobs.engine_status
    if status.ready:
        print(msg("startup.engine_ready", label=studio.engine.label, version=studio.engine.version))
    else:
        # status.detail starts with "Image engine not ready – "; the line already says NOT ready.
        detail = status.detail or ""
        for lang in ("en", "de"):
            prefix = msg("engine.not_ready_prefix", lang)
            if detail.startswith(prefix):
                detail = detail[len(prefix):]
                break
        print(msg("startup.engine_not_ready", label=studio.engine.label, detail=detail))
        print(msg("startup.engine_not_ready_hint"))
    print(flush=True)

    _hangup_as_terminate()
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
        timeout_graceful_shutdown=3,
        # No reverse proxy in front: never trust X-Forwarded-*.
        proxy_headers=False,
        forwarded_allow_ips="",
    )
    # uvicorn resets the handlers of its loggers in Config: attach file and error ring afterwards
    reattach_uvicorn()
    logging.getLogger("studio").info(
        "Cloudfree Studio started (port %s, layout %s, image engine %s)", port, settings.layout, studio.engine.version
    )
    try:
        uvicorn.Server(config).run(sockets=sockets)
    except KeyboardInterrupt:
        # On Ctrl+C uvicorn first shuts down cleanly and then raises the signal again;
        # that is a normal end, not an error, so exit without a traceback.
        pass
    logging.getLogger("studio").info("Cloudfree Studio stopped")
    print(msg("startup.stopped"), flush=True)
