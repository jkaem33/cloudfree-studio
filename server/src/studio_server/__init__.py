"""Studio – lokaler KI-Server (Chat mit MLX, Bilder über die lokale Bild-Engine)."""

from __future__ import annotations

import socket


def lan_address() -> str | None:
    """IP-Adresse im Heimnetz (ohne Pakete zu senden)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.254.254.254", 1))
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    return None if ip.startswith("127.") else ip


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
    import uvicorn

    from .app import create_app
    from .auth import format_code
    from .config import load_settings

    settings = load_settings()
    app = create_app(settings)
    studio = app.state.studio

    host, port = settings.host, settings.port
    print(flush=True)
    print("  Studio läuft.")
    print(f"  Lokal:        http://localhost:{port}")
    if host in ("0.0.0.0", "::", ""):
        ip = lan_address()
        if ip:
            print(f"  Heimnetz:     http://{ip}:{port}")
        name = socket.gethostname()
        if name.endswith(".local"):
            print(f"                http://{name}:{port}")
    else:
        print(f"  Nur erreichbar unter {host}:{port} (STUDIO_HOST).")
    print(f"  Zugangscode:  {format_code(studio.auth.code)}  (für iPhone/iPad, lokal nicht nötig)")
    print(f"  Bilder:       {settings.bilder_dir}")
    status = studio.jobs.engine_status
    if status.ready:
        print(f"  Bild-Engine:  {studio.engine.label}: bereit, offline")
    else:
        print(f"  Bild-Engine:  {studio.engine.label}: NICHT bereit – {status.detail}")
        print("                Chat funktioniert, Bildaufträge warten, bis die Engine bereit ist.")
    print(flush=True)

    _hangup_as_terminate()
    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
        timeout_graceful_shutdown=3,
        # Kein Reverse-Proxy davor: X-Forwarded-For nie übernehmen, sonst ließe
        # sich die Login-Bremse (pro IP) von 127.0.0.1 aus umgehen.
        proxy_headers=False,
        forwarded_allow_ips="",
    )
