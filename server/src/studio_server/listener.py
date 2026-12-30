"""Whose program is at the other end of a connection on this computer?

Every account of a computer reaches its 127.0.0.1 and can listen there. Before Studio sends something there that is not
for everybody (a token, a stored key, a question), it asks who holds the other end of that very connection (`far_end`).
`peer.py` asks the same about the programs that connect to Studio (`look`). Who listens on the port says less: a program
can stop listening and keep the connection. The system says it in its table of TCP sockets: `/proc/net/tcp` on Linux,
where root counts as own, `lsof` on a Mac, which shows only what belongs to the own account, and `GetExtendedTcpTable`
with the account of the process on Windows.

UNKNOWN is the answer if this computer cannot say it at all. That is decided once (`readable`), with a connection Studio
makes to itself. UNCLEAR: it can, but not this time. Another account can bring that about (load, thousands of
connections), so it counts as refused.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import netwatch, platform_support

log = logging.getLogger("studio.listener")

OWN, OTHER, UNKNOWN, UNCLEAR = "own", "other", "unknown", "unclear"
PROC = Path("/proc")
LISTENING = "0A"  # include/net/tcp_states.h
# A table that changes while it is read can leave a row out, so nobody is refused after a single look
LOOKS, FAILURES = 2, 3
# A program takes a connection at once, unless it is busy
ACCEPT_SECONDS = 5.0

_readable: bool | None = None
_deciding = threading.Lock()

Address = ipaddress.IPv4Address | ipaddress.IPv6Address
End = tuple[Address, int]
ANY4, ANY6 = ipaddress.ip_address("0.0.0.0"), ipaddress.ip_address("::")


@dataclass(frozen=True)
class Row:
    """One TCP socket of the table."""
    local: End
    #: None: it listens
    remote: End | None
    #: the account on Linux, the process on a Mac and on Windows. None: no program holds it, not yet or not any more
    holder: int | None
    #: Linux
    inode: str = ""


# ---- the table --------------------------------------------------------------------------------------------------
def _address(raw: str | bytes) -> Address:
    found = ipaddress.ip_address(raw)
    return getattr(found, "ipv4_mapped", None) or found  # a program may use an IPv6 socket for 127.0.0.1


@lru_cache(maxsize=256)
def _words(text: str) -> Address:
    """An address as /proc writes it: 32-bit words in the byte order of the machine."""
    words = [int(text[i:i + 8], 16) for i in range(0, len(text), 8)]
    return _address(struct.pack(f"={len(words)}I", *words))


def _table(*ports: int) -> list[Row]:
    """The sockets with one of these ports at either end. On a Mac only those of this account."""
    read = _linux if platform_support.IS_LINUX else _windows if platform_support.IS_WINDOWS else _mac
    return read(ports)


def _linux(ports: tuple[int, ...]) -> list[Row]:
    def end(text: str) -> End:
        host, _, port = text.partition(":")
        return _words(host), int(port, 16)

    found, marks = [], tuple(f":{port:04X}" for port in ports)
    for table in ("tcp", "tcp6"):
        try:
            lines = (PROC / "net" / table).read_text().splitlines()[1:]
        except FileNotFoundError:
            continue  # IPv6 is off
        for line in lines:
            _, local, remote, state, _, _, _, uid, _, inode, *_ = line.split()
            if local.endswith(marks) or remote.endswith(marks):
                # Without an inode no program holds it, whatever stands there as the account (often 0, like root)
                found.append(Row(end(local), None if state == LISTENING else end(remote), int(uid) if inode != "0" else None, inode))
    return found


def _mac(ports: tuple[int, ...]) -> list[Row]:
    def end(text: str) -> End:
        host, _, port = text.rpartition(":")
        # `*` stands for every address of IPv4 or of IPv6, and lsof does not say which: so it never speaks for IPv6
        return ANY4 if host == "*" else _address(host.strip("[]").partition("%")[0]), int(port)

    # The account is named as well: a Studio that root started would see the programs of everybody
    done = subprocess.run([netwatch.LSOF, "-w", "-nP", "-a", "-u", str(os.getuid()), *(f"-iTCP:{port}" for port in ports), "-F", "pcPnT"],
                          capture_output=True, text=True, errors="replace", timeout=10, check=False, stdin=subprocess.DEVNULL)
    found, marks = [], tuple(f":{port}" for port in ports)
    for one in netwatch.parse_lsof(done.stdout):
        if one.state == "CLOSED":
            continue  # a program can hold a connection that has ended, and somebody else may have its port by now
        local, _, remote = one.name.partition("->")
        if local.endswith(marks) or remote.endswith(marks):
            found.append(Row(end(local), end(remote) if remote else None, one.pid))
    return found


def _windows(ports: tuple[int, ...]) -> list[Row]:
    from . import guard_windows

    return [Row((row.local, row.local_port), None if row.state == guard_windows.LISTENING else (row.remote, row.remote_port), row.pid or None)
            for row in guard_windows.win32().tcp() if row.local_port in ports or row.remote_port in ports]


def _mine(row: Row) -> bool:
    return row.holder == (os.getuid() if platform_support.IS_LINUX else os.getpid())


def _whose(holders: list[int | None]) -> str:
    """OWN only if every one of them is."""
    if platform_support.IS_LINUX:
        # Docker hands its ports on as root, and root needs no trick to read what this account has
        own = all(uid in (os.getuid(), 0) for uid in holders)
    else:
        own = platform_support.IS_MACOS or all(pid is not None and platform_support.process_is_own_account(pid) for pid in set(holders))
    return OWN if own else OTHER


# ---- who connects to us -----------------------------------------------------------------------------------------
class Asked:
    """A client of our server and what is known about it. `answer` is None until that is decided."""

    def __init__(self, host: str, port: int) -> None:
        self.end: End = _address(host), port
        self.looks = self.failures = 0
        self.answer: str | None = None


def look(asked: list[Asked], server_port: int) -> None:
    """One reading of the table for all of them. Who is still without an answer needs another one."""
    global _readable
    clients: dict[End, list[int | None]] = {}
    try:
        rows = _table(server_port)
        if not any(row.remote is None and row.local[1] == server_port and _mine(row) for row in rows):
            raise RuntimeError("The table does not show our own port")
        for row in rows:
            if row.remote is not None and row.remote[1] == server_port and row.holder is not None:
                clients.setdefault(row.local, []).append(row.holder)
        answers = {one.end: _whose(clients[one.end]) if one.end in clients else None for one in asked}
    except Exception:  # noqa: BLE001 - whatever went wrong, nobody knows
        log.debug("Could not see whose connections these are", exc_info=True)
        possible = readable()
        for one in asked:
            one.failures += 1
            if not possible:
                one.answer = UNKNOWN
            elif one.failures >= FAILURES:
                one.answer = UNCLEAR
        return
    _readable = True  # whatever went wrong at the start
    for one in asked:
        one.answer = answers[one.end]
        one.looks += 1
        if one.answer is None and one.looks >= LOOKS:
            # Also one that has hung up: it waits for no answer, and hanging up must not be a way around the check
            one.answer = OTHER


def readable() -> bool:
    """Can this computer say whose connection it is? Decided once, with a connection to ourselves. Studio does it when it
    starts, before anybody else can connect."""
    global _readable
    with _deciding:
        if _readable is None:
            _readable = any(_sees_itself() for _ in range(2))
        return _readable


def _sees_itself() -> bool:
    try:
        with socket.create_server(("127.0.0.1", 0)) as server, socket.create_connection(server.getsockname(), timeout=5) as client:
            here = _address(client.getsockname()[0]), client.getsockname()[1]
            rows = _table(server.getsockname()[1])
            return any(row.remote is None and _mine(row) for row in rows) and any(
                row.local == here and row.remote is not None and _mine(row) for row in rows)
    except Exception:  # noqa: BLE001
        log.info("Could not read the table of connections", exc_info=True)
        return False


# ---- whom we connect to -----------------------------------------------------------------------------------------
def far_end(here: Any, there: Any, busy: float = 0) -> str:
    """Whose program holds the other end of a connection we opened, `here` and `there` as the socket names them.

    Ask before the first word goes through it, and send only if the answer is OWN. `busy`: how many seconds a program of
    this account that listens there may take to accept the connection."""
    ours: End = _address(here[0].partition("%")[0]), here[1]
    theirs: End = _address(there[0].partition("%")[0]), there[1]
    begin, pause = time.monotonic(), 0.02
    while True:
        passed, own = time.monotonic() - begin, False
        last = passed >= ACCEPT_SECONDS
        try:
            rows = _table(theirs[1])
            if not any(row.local == ours and row.remote == theirs and _mine(row) for row in rows):
                raise RuntimeError("The table does not show our own connection")
            answer = _taken_by(rows, ours, theirs, last)
            # Only who listens at this very address can still take it. Another account can have the port on another one
            at = (theirs[0], ANY6) if theirs[0].version == 6 else (theirs[0], ANY4, ANY6)
            listening = _listening([row for row in rows if row.local[0] in at], theirs)
            own = bool(listening) and _whose(listening) == OWN
        except Exception:  # noqa: BLE001
            log.debug("Could not see whom this connection leads to", exc_info=True)
            answer = None if readable() else UNKNOWN
        if answer is not None or last and not (own and passed < busy):
            return answer or UNCLEAR
        time.sleep(pause)
        pause = min(pause * 2, 0.5)


def _listening(rows: list[Row], end: End) -> list[int]:
    return [row.holder for row in rows if row.remote is None and row.local[1] == end[1] and row.holder is not None]


def _taken_by(rows: list[Row], ours: End, theirs: End, last: bool) -> str | None:
    """None: nobody has taken the connection yet."""
    found = [row.holder for row in rows if row.local == theirs and row.remote == ours]
    holders = [one for one in found if one is not None]
    listening = _listening(rows, theirs)
    if holders and len(holders) == len(found):
        if platform_support.IS_WINDOWS and 4 in holders:
            return UNCLEAR  # Windows itself, for some program that uses its HTTP service: any account can do that
        if platform_support.IS_LINUX and 0 in holders and os.getuid() and not listening:
            return OTHER
        # Linux can accept a connection by itself, as root, for a program of any account (SMC). That one listens there
        return _whose(holders + listening if platform_support.IS_LINUX and 0 in holders else holders)
    if platform_support.IS_MACOS and not listening:
        return OTHER  # nobody of this account is there, and lsof does not show the others
    if platform_support.IS_LINUX and listening and (found or last):
        # It waits at the socket that listens, and would end with it. If it never shows up, the system passes it on to a
        # container; only root can set that up.
        return _whose(listening)
    return None


def of_child(pid: int, address: str, port: int) -> str:
    """Who listens where a program Studio started should have just answered. OWN is only that process or one of its group.

    Another program of the own account is UNKNOWN: the started program may be a script that hands the work to a service.
    """
    for _ in range(FAILURES):
        try:
            return _holds_port(pid, _address(address), port)
        except Exception:  # noqa: BLE001
            log.info("Could not see who listens on port %s", port, exc_info=True)
            if not readable():
                return UNKNOWN
    return OTHER


def _holds_port(pid: int, address: Address, port: int) -> str:
    from . import peer

    # A socket of our own beside it proves that the table shows what is there
    with socket.create_server(("127.0.0.1", 0)) as known:
        proof = known.getsockname()[1]
        rows = [row for row in _table(port, proof) if row.remote is None]
    if not any(row.local[1] == proof and _mine(row) for row in rows):
        raise RuntimeError("The table does not show our own socket")
    found = _listeners(rows, address, port)
    if not found:
        # Something answered and does not listen any more, or lsof does not show it. In the container of Windows no other
        # account can get in, and it may not see everything.
        return UNKNOWN if peer.checked_outside else OTHER
    if all(_held_by(pid, row) for row in found):
        return OWN
    return UNKNOWN if _whose([row.holder for row in found]) == OWN else OTHER


def _listeners(rows: list[Row], wanted: Address, port: int) -> list[Row]:
    """Who gets a connection to `wanted`: a socket on exactly this address comes before one on all addresses."""
    order = [wanted, ANY4, ANY6] if wanted.version == 4 else [wanted, ANY6]
    return next((found for one in order if (found := [row for row in rows if row.local == (one, port)])), [])


def _held_by(pid: int, one: Row) -> bool:
    def holds(member: int) -> bool:
        return one.inode in _inodes(member) if platform_support.IS_LINUX else one.holder == member

    return holds(pid) or any(holds(member) for member in netwatch._group_members(pid))


def _inodes(pid: int) -> set[str]:
    """The sockets a process holds (Linux); empty when it has ended or is not ours."""
    found = set()
    try:
        for item in (PROC / str(pid) / "fd").iterdir():
            try:
                target = os.readlink(item)
            except OSError:
                continue  # closed meanwhile
            if target.startswith("socket:["):
                found.add(target[8:-1])
    except OSError:
        pass
    return found
