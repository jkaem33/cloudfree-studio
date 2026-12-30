"""Network self-test: does Studio talk to the outside while it renders or answers?

Studio is offline, except for model downloads the person starts in the model manager and
the update check the person starts with a click (Settings › About & updates).
While the workbench is busy (image job or text model), Studio looks at the network
sockets every few seconds with `lsof`: its own process (MLX runs the text model in
it), the llama-server child of the llama.cpp backend (`extra_pids`) and the process
group of the image engine. Allowed are loopback connections (127.0.0.1, ::1), i.e. the
browser on this computer, and the connections of a download the person started
(`download_hosts`: the addresses `model_download.REMOTES` holds while a transfer runs, plus
`update_check.UPDATE_REMOTES` while an update check runs).
Everything else is a finding:

- "verbindung" (connection): a socket with a peer outside loopback.
- "offen" (open): a socket that listens or is bound on a non-loopback address
  (e.g. `*:8790`), i.e. reachable from the network.

The result per kind (last render, last chat answer) shows in the UI as the check
"no network traffic"; `downloads` counts the samples that saw a started download.
It is a sample, not a packet filter: a very short connection between two samples
would go unnoticed.

Linux: `lsof` if installed (else the check reports "not available"). Windows:
`netstat -ano` (no process groups there: the engine's PID itself is sampled).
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

from . import platform_support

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
    """Read the output of `lsof -F pcPnT` (one line per field, prefix = field name).

    A new socket begins with its protocol. macOS puts the number of the file (`f`) before it, newer versions do not.
    """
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
            flush()
            proto = value
        elif tag == "n":
            name = value
        elif tag == "T" and value.startswith("ST="):
            state = value[3:]
    flush()
    return sockets


def _host(endpoint: str) -> str:
    """Host part of "host:port" or "[v6]:port"."""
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
        # no peer: a listening or bound socket
        if not is_loopback(_host(s.name)):
            findings.append(Finding("offen", s.command, s.protocol, s.name))
    return findings


def _group_members(pgid: int) -> list[int]:
    if platform_support.IS_WINDOWS:
        return [pgid]  # no process groups; sd-cli/llama-server are single processes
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


def _lsof_binary() -> str:
    """/usr/sbin/lsof on macOS; on Linux wherever it is installed (/usr/bin/lsof)."""
    if os.access(LSOF, os.X_OK):
        return LSOF
    return shutil.which("lsof") or LSOF


def lsof_sampler(pids: list[int]) -> list[Socket]:
    """Network sockets of these processes (empty if none has one)."""
    if not pids:
        return []
    proc = subprocess.run(
        [_lsof_binary(), "-nP", "-a", "-i", "-p", ",".join(str(p) for p in sorted(set(pids))), "-F", "pcPnT"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    # lsof exits with 1 for "nothing found" too
    return parse_lsof(proc.stdout)


def lsof_available() -> bool:
    return os.access(LSOF, os.X_OK) or shutil.which("lsof") is not None


# ---- Windows: netstat -ano ------------------------------------------------------------
_NO_PEER = {"0.0.0.0:0", "[::]:0", "*:*", "[::]:*", "0.0.0.0:*"}


def parse_netstat(text: str, pids: set[int] | None = None) -> list[Socket]:
    """Read `netstat -ano` (Windows). State names are localized, so only addresses count.

    TCP/UDP lines: proto, local, foreign, [state], PID. A foreign address of 0.0.0.0:0,
    [::]:0 or *:* means no peer (listening or bound); then the name is the local
    address, else "local->foreign" like lsof.
    """
    sockets: list[Socket] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 4 or parts[0].upper() not in ("TCP", "UDP"):
            continue
        try:
            pid = int(parts[-1])
        except ValueError:
            continue
        if pids is not None and pid not in pids:
            continue
        proto, local, foreign = parts[0].upper(), parts[1], parts[2]
        state = parts[3] if len(parts) >= 5 else None
        name = local if foreign in _NO_PEER else f"{local}->{foreign}"
        sockets.append(Socket(pid=pid, command=str(pid), protocol=proto, name=name, state=state))
    return sockets


def _netstat_binary() -> str:
    root = os.environ.get("SystemRoot") or os.environ.get("SYSTEMROOT") or r"C:\Windows"
    return str(Path(root) / "System32" / "NETSTAT.EXE")


def netstat_sampler(pids: list[int]) -> list[Socket]:
    """Network sockets of these processes via `netstat -ano` (Windows)."""
    if not pids:
        return []
    proc = subprocess.run(
        [_netstat_binary(), "-ano"],
        capture_output=True,
        timeout=15,
        check=False,
        stdin=subprocess.DEVNULL,
        **platform_support.no_window_kwargs(),
    )
    # Addresses and numbers are ASCII; localized words do not matter
    return parse_netstat(proc.stdout.decode("ascii", "replace"), {int(p) for p in pids})


def netstat_available() -> bool:
    return Path(_netstat_binary()).is_file() or shutil.which("netstat") is not None


def default_method() -> str | None:
    """"lsof" | "netstat" | None: how this system samples sockets."""
    if platform_support.IS_WINDOWS:
        return "netstat" if netstat_available() else None
    return "lsof" if lsof_available() else None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class _Session:
    kind: str
    started: float
    samples: int = 0
    download_samples: int = 0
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
        extra_pids: Callable[[], list[int]] | None = None,
        download_hosts: Callable[[], set[str]] | None = None,
        update_active: Callable[[], bool] | None = None,
        settle: float = 0.5,
    ) -> None:
        self.holder_kind = holder_kind
        self.engine_pid_file = engine_pid_file
        self.own_pid = own_pid if own_pid is not None else os.getpid()
        method = default_method() if sampler is None else "custom"
        self.method = method
        self.sampler = sampler or (netstat_sampler if method == "netstat" else lsof_sampler)
        self.available = (method is not None) if available is None else available
        self.interval = interval
        self.group_members = group_members
        self.clock = clock
        # Child processes of the chat backend (llama-server) and the peers of started downloads
        self.extra_pids = extra_pids or (lambda: [])
        self.download_hosts = download_hosts or (lambda: set())
        # an update check the person started is running (update_check.UPDATE_REMOTES)
        self.update_active = update_active or (lambda: False)
        # Seconds to wait before a connection counts as unknown
        self.settle = settle
        self._session: _Session | None = None
        self.results: dict[str, dict[str, Any]] = {}
        self.on_change: Callable[[], None] | None = None

    # ---- sampling ------------------------------------------------------------------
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

    def _downloads(self) -> set[str]:
        try:
            return {h.lower() for h in self.download_hosts()}
        except Exception:  # noqa: BLE001
            return set()

    def sample_once(self) -> None:
        """One sample (blocking, call it in a thread)."""
        session = self._session
        if session is None:
            return
        pids = [self.own_pid]
        if session.kind == "bild":
            pids += self._engine_pids()
        else:
            try:
                pids += [int(p) for p in self.extra_pids()]
            except Exception:  # noqa: BLE001
                pass
        before = self._downloads()
        try:
            sockets = self.sampler(pids)
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("Network self-test: lsof failed: %s", exc)
            return
        session.samples += 1
        # A download can end while lsof looks, so the addresses from before count too
        downloads = before | self._downloads()
        findings = classify(sockets)
        if any(f.kind == "verbindung" and _host(f.address).lower() not in downloads for f in findings):
            # A connection still being set up is known a moment later
            time.sleep(self.settle)
            downloads |= self._downloads()
        seen_download = False
        for f in findings:
            if f.kind == "verbindung" and _host(f.address).lower() in downloads:
                # The model download the person started (catalog hosts only, see models.py)
                seen_download = True
                continue
            if f not in session.findings and len(session.findings) < MAX_FINDINGS:
                session.findings.append(f)
                log.warning("Network self-test: %s %s %s %s", f.kind, f.command, f.protocol, f.address)
        if seen_download:
            session.download_samples += 1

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
            # samples that saw a model download the person started (allowed, not a finding)
            "downloads": session.download_samples,
        }
        if self.on_change:
            self.on_change()

    async def step(self) -> None:
        """One tick: start, sample or finish a session."""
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
            except Exception:  # noqa: BLE001 - the self-test must never disturb anything else
                log.exception("Network self-test failed")
            await asyncio.sleep(self.interval)

    # ---- view ------------------------------------------------------------------------
    def _download_active(self) -> bool:
        try:
            return bool(self.download_hosts())
        except Exception:  # noqa: BLE001
            return False

    def _update_active(self) -> bool:
        try:
            return bool(self.update_active())
        except Exception:  # noqa: BLE001
            return False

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
            # a model download the person started is running (the only allowed traffic)
            "download_active": bool(self._download_active()),
            # an update check the person started is running (the other allowed traffic)
            "update_active": bool(self._update_active()),
            "render": self.results.get("render"),
            "chat": self.results.get("chat"),
            # "lsof" | "netstat" | None (custom sampler in tests: "custom")
            "method": self.method if self.available else None,
        }
