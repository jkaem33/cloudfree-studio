"""Studio – lokaler KI-Server (Chat mit MLX, Bilder über die lokale Bild-Engine)."""

from __future__ import annotations

import os
import socket

# Offline erzwingen, bevor irgendein Modul huggingface_hub/transformers lädt:
# Diese Bibliotheken lesen die Variablen beim Import. Studio lädt Modelle nur
# aus lokalen Ordnern und darf zur Laufzeit nie ins Internet.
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
    """Lauschende Sockets nur auf Loopback.

    `127.0.0.1` (bzw. `localhost`): IPv4 und, falls möglich, zusätzlich `::1`,
    damit http://localhost auch über IPv6 antwortet. `::1`: nur IPv6.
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
            continue  # ::1 ist eine Zugabe (z. B. IPv6 aus)
        sockets.append(s)
        if port == 0:
            port = s.getsockname()[1]
    return sockets


# Für die ganze Laufzeit gehaltene Sperre (daten/studio.lock); nie schließen
_INSTANCE_LOCK: int | None = None


class AlreadyRunning(Exception):
    pass


def acquire_instance_lock(lock_file) -> int:
    """Exklusive Sperre pro STUDIO_HOME (flock auf daten/studio.lock).

    Ein zweites Studio mit demselben Datenordner (auch auf einem anderen Port)
    würde beim Start die Bild-Engine des ersten beenden, dessen Arbeitsordner
    leeren und dessen halbe Antworten als abgebrochen markieren. Die Sperre hält,
    solange der Prozess lebt, und fällt mit ihm (auch bei kill -9).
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
    """Nimmt schon jemand auf 127.0.0.1/::1:<port> Verbindungen an?

    Nötig, weil macOS mit SO_REUSEADDR ein 127.0.0.1-Bind neben einem fremden
    0.0.0.0-Bind erlaubt (z. B. ein altes Studio, das noch im Heimnetz lauscht).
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
    """SIGHUP (Terminalfenster geschlossen) wie SIGTERM behandeln.

    uvicorn fängt nur SIGINT und SIGTERM. Ohne das endet Python bei SIGHUP sofort,
    ohne Aufräumen, und eine laufende Bild-Engine rechnet verwaist weiter.
    """
    import os
    import signal

    def _forward(_signum, _frame) -> None:
        os.kill(os.getpid(), signal.SIGTERM)

    try:
        signal.signal(signal.SIGHUP, _forward)
    except (ValueError, OSError, AttributeError):
        pass


def main() -> None:
    import logging
    import sys

    import uvicorn

    from .app import create_app
    from .config import load_settings
    from .protokoll import reattach_uvicorn, setup_logging
    from .security import BindError, check_bind_host

    settings = load_settings()
    try:
        host = check_bind_host(settings.host)
    except BindError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    port = settings.port
    # Nur ein Studio pro Datenordner: vor create_app, denn dessen Aufräumen
    # (verwaiste Engine beenden, Arbeitsordner leeren) träfe sonst das laufende.
    global _INSTANCE_LOCK
    try:
        _INSTANCE_LOCK = acquire_instance_lock(settings.daten_dir / "studio.lock")
    except AlreadyRunning as exc:
        pid = f" (PID {exc})" if str(exc).isdigit() else ""
        print(f"Fehler: Cloudfree Studio läuft schon mit diesem Datenordner{pid}. Erst das andere beenden.", file=sys.stderr)
        raise SystemExit(1) from None
    except OSError as exc:
        print(f"Fehler: Sperrdatei in {settings.daten_dir} ließ sich nicht anlegen ({exc.strerror}).", file=sys.stderr)
        raise SystemExit(1) from None
    if port_answers(port):
        print(f"Fehler: Auf Port {port} antwortet schon ein Server (läuft Cloudfree Studio noch?). Erst beenden.",
              file=sys.stderr)
        raise SystemExit(1)
    try:
        sockets = loopback_sockets(host, port)
    except OSError as exc:
        print(f"Fehler: Port {port} auf {host} ist nicht frei ({exc.strerror}).", file=sys.stderr)
        raise SystemExit(1) from None
    if port == 0:  # Tests: der tatsächlich vergebene Port gilt auch für die Host-Prüfung
        import dataclasses

        port = sockets[0].getsockname()[1]
        settings = dataclasses.replace(settings, port=port)

    # Rotierende Logdatei daten/logs/studio.log (ohne Geheimnisse, ohne Prompts)
    log_file = setup_logging(settings.logs_dir)
    app = create_app(settings)
    studio = app.state.studio

    print(flush=True)
    print("  Cloudfree Studio läuft.")
    print(f"  Adresse:      http://localhost:{port}  (nur auf diesem Mac)")
    print(f"  Bilder:       {settings.bilder_dir}")
    if log_file is not None:
        print(f"  Logdatei:     {log_file}")
    status = studio.jobs.engine_status
    if status.ready:
        print(f"  Bild-Engine:  {studio.engine.label} {studio.engine.version}: bereit, offline")
    else:
        print(f"  Bild-Engine:  {studio.engine.label}: NICHT bereit – {status.detail}")
        print("                Chat funktioniert, Bildaufträge warten, bis die Engine bereit ist.")
    print(flush=True)

    _hangup_as_terminate()
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
        timeout_graceful_shutdown=3,
        # Kein Reverse-Proxy davor: X-Forwarded-* nie übernehmen.
        proxy_headers=False,
        forwarded_allow_ips="",
    )
    # uvicorn setzt die Handler seiner Logger in Config neu: Datei und Fehlerliste danach anhängen
    reattach_uvicorn()
    logging.getLogger("studio").info("Cloudfree Studio gestartet (Port %s, Bild-Engine %s)", port, studio.engine.version)
    try:
        uvicorn.Server(config).run(sockets=sockets)
    except KeyboardInterrupt:
        # uvicorn fährt bei Ctrl+C erst sauber herunter und löst das Signal danach erneut
        # aus; das ist ein normales Ende, kein Fehler – also ohne Traceback beenden.
        pass
    logging.getLogger("studio").info("Cloudfree Studio beendet")
    print("\n  Cloudfree Studio beendet.", flush=True)
