"""Netzwerk-Selbsttest: Spricht Studio während eines Renders oder einer Chat-Antwort nach außen?

Solange die Werkbank belegt ist (Bildauftrag oder Textmodell), schaut Studio
alle paar Sekunden mit `lsof` auf die Netz-Sockets des eigenen Prozesses (dort
läuft das Textmodell) und der Prozessgruppe der Bild-Engine. Erlaubt sind nur
Verbindungen über Loopback (127.0.0.1, ::1), also der Browser auf diesem Mac.
Alles andere ist ein Befund:

- „Verbindung“: ein Socket mit Gegenstelle außerhalb von Loopback.
- „offen“: ein Socket, der auf einer Nicht-Loopback-Adresse lauscht oder
  gebunden ist (z. B. `*:8790`), also aus dem Netz erreichbar wäre.

Das Ergebnis je Art (letzter Render, letzte Chat-Antwort) erscheint in der
Oberfläche als Haken „kein Netzverkehr“. Es ist eine Stichprobe, kein
Paketfilter: Eine sehr kurze Verbindung zwischen zwei Proben bliebe unbemerkt.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("studio.netwatch")

LSOF = "/usr/sbin/lsof"
PS = "/bin/ps"
SAMPLE_SECONDS = 2.0
MAX_FINDINGS = 8

KIND_NAMES = {"bild": "render", "text": "chat"}


@dataclass(frozen=True)
class Socket:
    pid: int
    command: str
    protocol: str
    name: str
    state: str | None = None


@dataclass(frozen=True)
class Finding:
    kind: str  # "verbindung" | "offen"
    command: str
    protocol: str
    address: str

    def as_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "command": self.command, "protocol": self.protocol, "address": self.address}


def parse_lsof(text: str) -> list[Socket]:
    """Ausgabe von `lsof -F pcPnT` lesen (eine Zeile pro Feld, Präfix = Feldname)."""
    sockets: list[Socket] = []
    pid, command = 0, ""
    proto: str | None = None
    name: str | None = None
    state: str | None = None

    def flush() -> None:
        nonlocal proto, name, state
        if name is not None and proto is not None:
            sockets.append(Socket(pid=pid, command=command, protocol=proto, name=name, state=state))
        proto, name, state = None, None, None

    for line in text.splitlines():
        if not line:
            continue
        tag, value = line[0], line[1:]
        if tag == "p":
            flush()
            try:
                pid = int(value)
            except ValueError:
                pid = 0
            command = ""
        elif tag == "c":
            command = value
        elif tag == "f":
            flush()
        elif tag == "P":
            proto = value
        elif tag == "n":
            name = value
        elif tag == "T" and value.startswith("ST="):
            state = value[3:]
    flush()
    return sockets


def _host(endpoint: str) -> str:
    """Host-Teil von „host:port“ bzw. „[v6]:port“."""
    endpoint = endpoint.strip()
    if endpoint.startswith("["):
        end = endpoint.find("]")
        return endpoint[1:end] if end != -1 else endpoint
    return endpoint.rsplit(":", 1)[0] if ":" in endpoint else endpoint


def is_loopback(host: str) -> bool:
    host = host.strip().lower()
    if host in ("localhost", "::1", "0:0:0:0:0:0:0:1"):
        return True
    if host.startswith("::ffff:"):
        host = host[7:]
    return host.startswith("127.")


def classify(sockets: list[Socket]) -> list[Finding]:
    findings: list[Finding] = []
    for s in sockets:
        if "->" in s.name:
            local, remote = s.name.split("->", 1)
            if not is_loopback(_host(remote)):
                findings.append(Finding("verbindung", s.command, s.protocol, remote))
            continue
        # ohne Gegenstelle: lauschender oder gebundener Socket
        if not is_loopback(_host(s.name)):
            findings.append(Finding("offen", s.command, s.protocol, s.name))
    return findings


def _group_members(pgid: int) -> list[int]:
    try:
        out = subprocess.run(
            [PS, "-A", "-o", "pid=,pgid="], capture_output=True, text=True, timeout=5, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return [pgid]
    members = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == str(pgid):
            try:
                members.append(int(parts[0]))
            except ValueError:
                pass
    return members or [pgid]


def lsof_sampler(pids: list[int]) -> list[Socket]:
    """Netz-Sockets dieser Prozesse (leer, wenn keiner einen hat)."""
    if not pids:
        return []
    proc = subprocess.run(
        [LSOF, "-nP", "-a", "-i", "-p", ",".join(str(p) for p in sorted(set(pids))), "-F", "pcPnT"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    # Exit 1 heißt bei lsof auch „nichts gefunden“
    return parse_lsof(proc.stdout)


def lsof_available() -> bool:
    return os.access(LSOF, os.X_OK) or shutil.which("lsof") is not None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class _Session:
    kind: str
    started: float
    samples: int = 0
    findings: list[Finding] = field(default_factory=list)


class NetWatch:
    def __init__(
        self,
        *,
        holder_kind: Callable[[], str | None],
        engine_pid_file: Callable[[], Path | None],
        own_pid: int | None = None,
        sampler: Callable[[list[int]], list[Socket]] | None = None,
        available: bool | None = None,
        interval: float = SAMPLE_SECONDS,
        group_members: Callable[[int], list[int]] = _group_members,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.holder_kind = holder_kind
        self.engine_pid_file = engine_pid_file
        self.own_pid = own_pid if own_pid is not None else os.getpid()
        self.sampler = sampler or lsof_sampler
        self.available = lsof_available() if available is None else available
        self.interval = interval
        self.group_members = group_members
        self.clock = clock
        self._session: _Session | None = None
        self.results: dict[str, dict[str, Any]] = {}
        self.on_change: Callable[[], None] | None = None

    # ---- Ablauf ----------------------------------------------------------------
    def _engine_pids(self) -> list[int]:
        path = self.engine_pid_file()
        if path is None:
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            pid = int(data["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            return []
        return self.group_members(pid)

    def sample_once(self) -> None:
        """Eine Probe (blockierend, im Thread aufrufen)."""
        session = self._session
        if session is None:
            return
        pids = [self.own_pid]
        if session.kind == "bild":
            pids += self._engine_pids()
        try:
            sockets = self.sampler(pids)
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("Netzwerk-Selbsttest: lsof fehlgeschlagen: %s", exc)
            return
        session.samples += 1
        for f in classify(sockets):
            if f not in session.findings and len(session.findings) < MAX_FINDINGS:
                session.findings.append(f)
                log.warning("Netzwerk-Selbsttest: %s %s %s %s", f.kind, f.command, f.protocol, f.address)

    def _finish(self) -> None:
        session, self._session = self._session, None
        if session is None or session.samples == 0:
            return
        self.results[KIND_NAMES.get(session.kind, session.kind)] = {
            "at": _now_iso(),
            "samples": session.samples,
            "seconds": round(self.clock() - session.started),
            "clean": not session.findings,
            "findings": [f.as_dict() for f in session.findings],
        }
        if self.on_change:
            self.on_change()

    async def step(self) -> None:
        """Einen Takt ausführen: Sitzung beginnen, prüfen oder abschließen."""
        kind = self.holder_kind()
        if self._session is not None and self._session.kind != kind:
            self._finish()
        if kind is None:
            return
        if self._session is None:
            self._session = _Session(kind=kind, started=self.clock())
        await asyncio.to_thread(self.sample_once)

    async def run(self) -> None:
        if not self.available:
            return
        while True:
            try:
                await self.step()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - der Selbsttest darf nichts anderes stören
                log.exception("Netzwerk-Selbsttest fehlgeschlagen")
            await asyncio.sleep(self.interval)

    # ---- Anzeige -----------------------------------------------------------------
    def view(self) -> dict[str, Any]:
        if not self.available:
            state = "nicht_verfuegbar"
        elif any(not r["clean"] for r in self.results.values()):
            state = "verkehr"
        elif self.results:
            state = "sauber"
        else:
            state = "ungeprueft"
        return {
            "state": state,
            "active": self._session is not None,
            "render": self.results.get("render"),
            "chat": self.results.get("chat"),
        }
