"""Does a request come from a program of this account?

Studio has no login, and every account of a computer reaches its 127.0.0.1. So the server asks the system whose program
is at the other end of a connection (`listener.py`), once for each connection and as soon as it stands (`protocol`), and
`security.LocalOnlyMiddleware` refuses the programs of another account.

UNKNOWN is the answer if this computer cannot say it at all. That must not lock the person out, so only what
`security.PROVEN_ONLY` lists stays closed then. UNCLEAR, a look that failed on a computer that can say it, is refused.

One reading of the system's table answers all connections that wait at that moment, and only one runs at a time. So
nobody can fill a queue the person has to wait in, however many connections he opens.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from . import listener
from .listener import OTHER, OWN, UNKNOWN

log = logging.getLogger("studio.peer")
KEY = "cloudfree_peer"  # of the `Connection` in the state of a request
# Windows, Offline and Enterprise: the server is in a container and sees only the relay of `modes_windows.py`, which has
# looked itself before it let a connection in. `modes_windows.inside` sets this.
checked_outside = False
# A thread of its own: new connections must not take one that other work of the server needs
_thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="peer")


def _without_look(host: str) -> str | None:
    try:
        if not ipaddress.ip_address(host).is_loopback:
            return OTHER
    except ValueError:
        return UNKNOWN  # no address: not from the real server
    return OWN if checked_outside else None


def account(host: str, port: int, server_port: int) -> str:
    """OWN, OTHER, UNKNOWN or UNCLEAR for the program that connected from `host`:`port` to our `server_port`."""
    if (known := _without_look(host)) is not None:
        return known
    one = listener.Asked(host, port)
    while one.answer is None:
        listener.look([one], server_port)
    return one.answer


def same_account(host: str, port: int, server_port: int) -> bool:
    return account(host, port, server_port) == OWN


class Desk:
    """Where the connections of a server wait for the next reading of the table, all together."""

    def __init__(self) -> None:
        self._waiting: list[Connection] = []
        self._work: asyncio.Task[None] | None = None

    def add(self, link: "Connection") -> None:
        self._waiting.append(link)
        if self._work is None:
            self._work = asyncio.get_running_loop().create_task(self._answer())

    async def _answer(self) -> None:
        try:
            while self._waiting:
                group, self._waiting = [link for link in self._waiting if link.waits], []
                if group:
                    # They all came to the same server
                    await asyncio.get_running_loop().run_in_executor(
                        _thread, listener.look, [link.asked for link in group], group[0].server_port)
                self._waiting += [link for link in group if not link.settle()]
        finally:
            self._work = None


class Connection:
    """The answer for one connection. All its requests share it.

    Kept with the connection and never by its port: a port is used again, by anybody. The look does not wait for the first
    request: a client that chooses the moment could hand its connection on before.
    """

    def __init__(self, client: tuple[str, int] | None, server: tuple[str, int | None] | None, desk: Desk) -> None:
        host, port = client or ("", 0)
        self.server_port = (server or ("", 0))[1] or 0
        self._answer: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        if (known := _without_look(host)) is not None:
            self._answer.set_result(known)
        else:
            self.asked = listener.Asked(host, port)
            desk.add(self)

    @property
    def waits(self) -> bool:
        return not self._answer.done()

    def settle(self) -> bool:
        if self.waits and self.asked.answer is not None:
            self._answer.set_result(self.asked.answer)
        return not self.waits

    def ended(self) -> None:
        """Nobody waits for an answer any more, and hanging up must not be a way around the check."""
        if self.waits:
            self._answer.set_result(OTHER)

    async def account(self) -> str:
        return await asyncio.shield(self._answer)  # one request that ends early must not take it from the others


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


async def unproven(scope: Any) -> bool:
    """For a route whose body decides whether it works with files of the account: what `security.PROVEN_ONLY` does for
    whole routes."""
    link = of(scope)
    return link is not None and await link.account() != OWN


def _begin() -> None:
    if not listener.readable():
        log.warning("Studio cannot see whose program connects to it. Programs of other accounts of this computer get answers as well.")


def protocol() -> type[asyncio.Protocol]:
    """The HTTP protocol uvicorn would choose, with a `Connection` in the state of every request."""
    from uvicorn.protocols.http.auto import AutoHTTPProtocol

    if not checked_outside:
        _thread.submit(_begin)  # before the first connection is looked at
    desk = Desk()

    class Protocol(AutoHTTPProtocol):  # type: ignore[misc, valid-type]
        def connection_made(self, transport: Any) -> None:
            super().connection_made(transport)
            self._link = Connection(self.client, self.server, desk)
            # A dictionary of its own: uvicorn gives the same one to all connections
            self.app_state = {**self.app_state, KEY: self._link}

        def connection_lost(self, exc: Exception | None) -> None:
            self._link.ended()
            super().connection_lost(exc)

    return Protocol
