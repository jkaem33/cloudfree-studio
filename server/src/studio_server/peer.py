"""Does a request come from a program of this account?

Studio has no login, and every account of a computer reaches its 127.0.0.1. So the server asks the system whose program
is at the other end of a connection, once for each connection (`protocol`), and `security.LocalOnlyMiddleware` refuses
the programs of another account. The system says it in its table of TCP connections: `/proc/net/tcp` on Linux, where
root counts as own, `lsof` on a Mac, which shows only what belongs to the own account, `GetExtendedTcpTable` and the
account of the process on Windows.

UNKNOWN is the answer if that table cannot be read or does not even show Studio's own port. That must not lock the
person out, so only what `security.PROVEN_ONLY` lists stays closed then. A client that is not in a table that works is
OTHER, also one that has already hung up: it waits for no answer, and hanging up must not be a way around the check.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import struct
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import netwatch, platform_support

log = logging.getLogger("studio.peer")
OWN, OTHER, UNKNOWN = "own", "other", "unknown"
PROC = Path("/proc/net")
ESTABLISHED, LISTENING = "01", "0A"  # include/net/tcp_states.h
KEY = "cloudfree_peer"  # of the `Connection` in the state of a request
# Windows, Offline and Enterprise: the server is in a container and sees only the relay of `modes_windows.py`, which has
# looked itself before it let a connection in. `modes_windows.inside` sets this.
checked_outside = False
# Threads of their own: many new connections must not take the ones that other work of the server needs
_threads = ThreadPoolExecutor(max_workers=4, thread_name_prefix="peer")
_warned = False


def account(host: str, port: int, server_port: int) -> str:
    """OWN, OTHER or UNKNOWN for the program that connected from `host`:`port` to our `server_port`."""
    global _warned
    try:
        address = ipaddress.ip_address(host)
        if not address.is_loopback:
            return OTHER
        if checked_outside:
            return OWN
        look = _linux if platform_support.IS_LINUX else _windows if platform_support.IS_WINDOWS else _mac
        # A table that changes while it is read can leave a row out, so nobody is refused after a single look
        answer = look(address, port, server_port)
        if answer == OTHER:
            answer = look(address, port, server_port)
    except Exception:  # noqa: BLE001 - whatever went wrong, nobody knows
        log.debug("Could not see whose connection this is", exc_info=True)
        answer = UNKNOWN
    if answer == UNKNOWN and not _warned:
        _warned = True
        log.warning("Studio cannot see whose program connects to it. Programs of other accounts of this computer get answers as well.")
    return answer


def same_account(host: str, port: int, server_port: int) -> bool:
    return account(host, port, server_port) == OWN


def _linux(address: ipaddress.IPv4Address | ipaddress.IPv6Address, port: int, server_port: int) -> str:
    raw = address.packed
    # a program may use an IPv6 socket for 127.0.0.1
    forms = {_words(raw)} | ({_words(bytes(10) + b"\xff\xff" + raw)} if address.version == 4 else set())
    wanted, server = {f"{form}:{port:04X}" for form in forms}, f":{server_port:04X}"
    listening, owners = False, []
    for table in ("tcp", "tcp6"):
        try:
            lines = (PROC / table).read_text().splitlines()[1:]
        except FileNotFoundError:
            continue  # IPv6 is off
        for line in lines:
            _, local, remote, state, _, _, _, uid, *_ = line.split()
            if state == LISTENING and local.endswith(server) and int(uid) == os.getuid():
                listening = True
            # a socket nobody holds any more says uid 0, so only a living connection counts
            elif state == ESTABLISHED and local in wanted and remote.endswith(server):
                owners.append(int(uid))
    if not listening:
        return UNKNOWN
    return OWN if owners and all(uid in (os.getuid(), 0) for uid in owners) else OTHER


def _words(raw: bytes) -> str:
    """An address as /proc writes it: 32-bit words in the byte order of the machine."""
    return "".join(f"{word:08X}" for word in struct.unpack(f"={len(raw) // 4}I", raw))


def _mac(address: ipaddress.IPv4Address | ipaddress.IPv6Address, port: int, server_port: int) -> str:
    # The account is named as well: a Studio that root started would see the programs of everybody
    done = subprocess.run([netwatch.LSOF, "-w", "-nP", "-a", "-u", str(os.getuid()), f"-iTCP:{server_port}", "-F", "pcPnT"],
                          capture_output=True, text=True, errors="replace", timeout=10, check=False, stdin=subprocess.DEVNULL)
    sockets, server = netwatch.parse_lsof(done.stdout), f":{server_port}"
    if not any(s.pid == os.getpid() and "->" not in s.name and s.name.endswith(server) for s in sockets):
        return UNKNOWN
    client = f"[{address}]:{port}->" if address.version == 6 else f"{address}:{port}->"
    return OWN if any(s.name.startswith(client) and s.name.endswith(server) for s in sockets) else OTHER


def _windows(address: ipaddress.IPv4Address | ipaddress.IPv6Address, port: int, server_port: int) -> str:
    from . import guard_windows

    own = guard_windows.own_client(guard_windows.win32(), address, port, server_port)
    return UNKNOWN if own is None else OWN if own else OTHER


class Connection:
    """The answer for one connection. All its requests share one look, made when the first of them asks.

    Kept with the connection and never by its port: a port is used again, by anybody.
    """

    def __init__(self, client: tuple[str, int] | None, server: tuple[str, int | None] | None) -> None:
        self._who = (*(client or ("", 0)), (server or ("", 0))[1] or 0)
        self._look: asyncio.Future[str] | None = None

    async def account(self) -> str:
        if self._look is None:
            self._look = asyncio.get_running_loop().run_in_executor(_threads, account, *self._who)
        return await asyncio.shield(self._look)  # one request that ends early must not take the answer from the others


def of(scope: Any) -> Connection | None:
    """The `Connection` of a request. None without `protocol`: tests that call the app without a server."""
    return (scope.get("state") or {}).get(KEY)


async def own(scope: Any) -> bool:
    """The request comes from a program of the own account, for sure."""
    link = of(scope)
    if link is not None:
        return await link.account() == OWN
    client, server = scope.get("client") or ("", 0), scope.get("server") or ("", 0)
    return await asyncio.to_thread(same_account, client[0], client[1], server[1] or 0)


def protocol() -> type[asyncio.Protocol]:
    """The HTTP protocol uvicorn would choose, with a `Connection` in the state of every request."""
    from uvicorn.protocols.http.auto import AutoHTTPProtocol

    class Protocol(AutoHTTPProtocol):  # type: ignore[misc, valid-type]
        def connection_made(self, transport: Any) -> None:
            super().connection_made(transport)
            # A dictionary of its own: uvicorn gives the same one to all connections
            self.app_state = {**self.app_state, KEY: Connection(self.client, self.server)}

    return Protocol
