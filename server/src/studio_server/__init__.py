"""Cloudfree Studio: local AI server (chat with a local LLM, images via the local image engine)."""

from __future__ import annotations

import errno
import os
import socket

from . import i18n, platform_support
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


# This computer has no IPv6 or no ::1. EPERM: a lock around Studio forbids it (the windows of the modes open 127.0.0.1).
# Another account can cause none of these.
NO_IPV6 = {errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT, errno.EADDRNOTAVAIL, errno.EPERM}


def loopback_sockets(host: str, port: int) -> list[socket.socket]:
    """Listening sockets on loopback only.

    `127.0.0.1` (or `localhost`): IPv4 and also `::1`, so that http://localhost answers over IPv6 too. `::1`: IPv6 only.
    Only a computer without IPv6 goes without `::1`. If somebody else holds it, this raises (`filename` is the
    address): browsers try it first for http://localhost, so another account could answer there in Studio's name.
    """
    tries = 20
    while True:
        tries -= 1
        try:
            return _listen(host, port)
        except OSError as exc:
            # 0 asks for any free port, and one that is free at 127.0.0.1 may be taken at ::1
            if port or not tries or exc.errno != errno.EADDRINUSE:
                raise


def _listen(host: str, port: int) -> list[socket.socket]:
    targets: list[tuple[int, str]] = []
    if host in ("127.0.0.1", "localhost"):
        targets.append((socket.AF_INET, "127.0.0.1"))
        targets.append((socket.AF_INET6, "::1"))
    else:
        targets.append((socket.AF_INET6, "::1"))
    sockets: list[socket.socket] = []
    for i, (family, addr) in enumerate(targets):
        s = None
        try:
            s = socket.socket(family, socket.SOCK_STREAM)
            # POSIX: SO_REUSEADDR; Windows: SO_EXCLUSIVEADDRUSE (no second server on the same port)
            platform_support.configure_listen_socket(s)
            if family == socket.AF_INET6:
                s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            s.bind((addr, port))
            s.listen(2048)
            s.setblocking(False)
        except OSError as exc:
            if s is not None:
                s.close()
            if i and exc.errno in NO_IPV6:
                continue
            for other in sockets:
                other.close()
            exc.filename = addr
            raise
        sockets.append(s)
        if port == 0:
            port = s.getsockname()[1]
    return sockets


# Lock held for the whole run time (data/studio.lock); never close it
_INSTANCE_LOCK: int | None = None


# One class for both: `from studio_server import AlreadyRunning` keeps working
AlreadyRunning = platform_support.AlreadyRunning


def acquire_instance_lock(lock_file) -> int:
    """Exclusive lock per STUDIO_HOME (flock on data/studio.lock; Windows: msvcrt lock).

    A second Studio with the same data folder (even on another port) would, at
    start, stop the image engine of the first one, empty its work folder and mark
    its half-written answers as interrupted. The lock holds as long as the process
    lives and goes away with it (also on kill -9).
    """
    return platform_support.lock_instance(lock_file)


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
    "startup.disk_full": {
        "en": "Error: The drive with the Studio folder is full ({folder}). Free up some space, then start Studio again. "
              "Your content is still there.",
        "de": "Fehler: Die Platte mit dem Studio-Ordner ist voll ({folder}). Schaff etwas Platz und starte Studio dann noch einmal. "
              "Deine Inhalte sind noch da.",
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
    "startup.log_damaged": {
        "en": "Studio did not start, because its security log was changed. {detail}\n"
              "Keep the file for your IT, then move it out of the folder. The next start begins a new log.",
        "de": "Studio ist nicht gestartet, weil sein Sicherheitsprotokoll verändert wurde. {detail}\n"
              "Bewahr die Datei für deine IT auf und leg sie dann aus dem Ordner heraus. Der nächste Start beginnt ein neues Protokoll.",
    },
    "startup.models_missing": {
        "en": "\n  The drive with the models is not connected: {path}\n"
              "  Studio starts without models. Connect the drive and they are back, without a restart.",
        "de": "\n  Die Platte mit den Modellen ist nicht verbunden: {path}\n"
              "  Studio startet ohne Modelle. Verbinde die Platte, dann sind sie wieder da, ohne Neustart.",
    },
    "startup.stopped": {"en": "\n  Cloudfree Studio stopped.", "de": "\n  Cloudfree Studio beendet."},
    # What does not run on every computer
    "platform.mlx_mac_only": {
        "en": "This model is in MLX format and runs only on a Mac with an Apple chip. Choose a GGUF model on the Models page.",
        "de": "Dieses Modell ist im MLX-Format und läuft nur auf einem Mac mit Apple-Chip. Wähl auf der Seite „Modelle“ ein GGUF-Modell.",
    },
    "platform.not_supported": {
        "en": "Not available on this computer in this version.",
        "de": "Auf diesem Computer in dieser Version nicht verfügbar.",
    },
    # Feature report in /api/status (features.*.detail)
    "features.chat_model_missing": {
        "en": "No chat model installed yet. Add one under Models.",
        "de": "Noch kein Chatmodell installiert. Füg unter „Modelle“ eins hinzu.",
    },
    "features.chat_not_approved": {
        "en": "No chat model is approved in the Enterprise mode. Ask your IT to approve one.",
        "de": "Im Enterprise-Modus ist kein Chatmodell freigegeben. Bitte deine IT, eines freizugeben.",
    },
    "features.engine_missing": {
        "en": "The image engine is not installed yet. Add it under Models.",
        "de": "Die Bild-Engine ist noch nicht installiert. Füg sie unter „Modelle“ hinzu.",
    },
    "features.model_missing": {
        "en": "No model installed for this yet. Add one under Models.",
        "de": "Dafür ist noch kein Modell installiert. Füg unter „Modelle“ eins hinzu.",
    },
    # Windows and Linux: which model these functions use
    "features.dictation_model_missing": {
        "en": "Dictation needs a Whisper model. Add Whisper Small under Models.",
        "de": "Diktieren braucht ein Whisper-Modell. Füg unter „Modelle“ Whisper Small hinzu.",
    },
    "features.helper_model_missing": {
        "en": "Needs a small chat model. Add Qwen3.5 4B (GGUF) under Models.",
        "de": "Braucht ein kleines Chatmodell. Füg unter „Modelle“ Qwen3.5 4B (GGUF) hinzu.",
    },
    "features.describe_model_missing": {
        "en": "Needs a small chat model that can look at images. Add Qwen3.5 4B (GGUF) under Models.",
        "de": "Braucht ein kleines Chatmodell, das Bilder ansehen kann. Füg unter „Modelle“ Qwen3.5 4B (GGUF) hinzu.",
    },
    "features.helper_engine_missing": {
        "en": "Needs the llama.cpp engine. Add it under Models.",
        "de": "Braucht die llama.cpp-Engine. Füg sie unter „Modelle“ hinzu.",
    },
    "features.knowledge_engine_missing": {
        "en": "Knowledge needs the llama.cpp engine. Add it under Models.",
        "de": "Wissen braucht die llama.cpp-Engine. Füg sie unter „Modelle“ hinzu.",
    },
    "features.images_platform": {
        "en": "Images are not available on this computer in this version (no image engine for this processor).",
        "de": "Bilder gibt es auf diesem Computer in dieser Version nicht (keine Bild-Engine für diesen Prozessor).",
    },
    # Desktop shell (Windows/Linux): POST /api/app/shutdown
    "shutdown.forbidden": {
        "en": "Not allowed: only the Cloudfree Studio app may stop the server.",
        "de": "Nicht erlaubt: Nur die Cloudfree-Studio-App darf den Server beenden.",
    },
    "shutdown.requested": {
        "en": "\n  Stopping: the Cloudfree Studio app asked to quit.",
        "de": "\n  Wird beendet: Die Cloudfree-Studio-App hat ums Beenden gebeten.",
    },
})


def main() -> None:
    import logging
    import sys

    from . import enterprise
    try:
        enterprise.initialize()
    except enterprise.DamagedLog as exc:
        print(msg("startup.log_damaged", platform_support.system_language() or "en", detail=exc), file=sys.stderr)
        raise SystemExit(2) from None
    except OSError as exc:
        if exc.errno not in platform_support.DISK_FULL:
            raise
        # Offline and Enterprise do not run without their security log
        print(msg("startup.disk_full", platform_support.system_language() or "en",
                  folder=os.getenv("STUDIO_HOME", "")), file=sys.stderr)
        raise SystemExit(1) from None
    import uvicorn

    from . import backup, peer
    from .app import create_app
    from .config import ConfigError, load_settings, remember_models_drive
    from .preferences import first_language, read_language
    from .logs import reattach_uvicorn, setup_logging
    from .security import BindError, check_bind_host

    # Windows consoles: UTF-8 output (German texts, paths); a no-op elsewhere
    platform_support.ensure_utf8_stdio()
    # Desktop shell (Windows/Linux): token for POST /api/app/shutdown, removed from the
    # environment before any child process starts
    shutdown_token = platform_support.take_shutdown_token()
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(2) from None
    # Terminal output follows the stored UI language, at the very first start the one of the computer
    lang = first_language(settings) or read_language(settings.settings_file)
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
        if exc.errno in platform_support.DISK_FULL:
            print(msg("startup.disk_full", folder=settings.home), file=sys.stderr)
        else:
            print(msg("startup.lock_failed", folder=settings.data_dir, reason=exc.strerror), file=sys.stderr)
        raise SystemExit(1) from None
    if port_answers(port):
        print(msg("startup.port_answers", port=port), file=sys.stderr)
        raise SystemExit(1)
    try:
        sockets = loopback_sockets(host, port)
    except OSError as exc:
        print(msg("startup.port_busy", port=port, host=exc.filename or host, reason=exc.strerror), file=sys.stderr)
        raise SystemExit(1) from None
    if port == 0:  # tests: the port actually assigned also applies to the host check
        import dataclasses

        port = sockets[0].getsockname()[1]
        settings = dataclasses.replace(settings, port=port)

    # A restore waits until nothing has opened the data yet
    try:
        backup.apply_pending(settings)
    except backup.BackupError as exc:
        print(msg("startup.error", detail=exc), file=sys.stderr)
        raise SystemExit(1) from None
    if settings.models_missing:
        print(msg("startup.models_missing", path=settings.models_dir), file=sys.stderr)
    else:
        try:
            remember_models_drive(settings)
        except OSError:  # a full drive: the next start notes it
            logging.getLogger("studio").warning("Could not note the drive of the models folder")

    # Rotating log file data/logs/studio.log (no secrets, no prompts)
    log_file = setup_logging(settings.logs_dir)
    app = create_app(settings, shutdown_token=shutdown_token)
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
        # Asks once for each connection whose program it is. An open page asks for news every few seconds and should do
        # that on the same connections (uvicorn closes them after 5 seconds). They do not delay the end.
        http=peer.protocol(),
        timeout_keep_alive=75,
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
    # One process, no workers and no reload: on Windows the default Proactor event
    # loop stays in place (asyncio subprocesses for the image engine need it).
    server = uvicorn.Server(config)
    # POST /api/app/shutdown (desktop shell) ends the server like Ctrl+C: graceful lifespan stop
    platform_support.set_shutdown_handler(lambda: setattr(server, "should_exit", True))
    try:
        server.run(sockets=sockets)
    except KeyboardInterrupt:
        # On Ctrl+C uvicorn first shuts down cleanly and then raises the signal again;
        # that is a normal end, not an error, so exit without a traceback.
        pass
    logging.getLogger("studio").info("Cloudfree Studio stopped")
    print(msg("startup.stopped"), flush=True)
    from .update_check import RESTART_EXIT_CODE, restart_requested

    if enterprise.stop_code:
        # The offline check stopped the server: the Mac app shows the reason for this code
        raise SystemExit(enterprise.stop_code)
    if restart_requested():
        # After an update (POST /api/update/restart): the Mac app and the desktop shell start the
        # server again on this exit code; start.sh in a terminal just ends (see update_check.py)
        logging.getLogger("studio").info("Exiting with %d: restart after the update", RESTART_EXIT_CODE)
        raise SystemExit(RESTART_EXIT_CODE)
