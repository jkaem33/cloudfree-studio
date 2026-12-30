"""Whose program listens on a port of this computer?

Every account of a computer can listen on its 127.0.0.1. Before Studio sends something there that is not for everybody
(a token, a stored key, a question), it asks the system who holds the listening socket: `/proc/net/tcp` on Linux, `lsof`
on a Mac (it shows only sockets of the own account), `netstat` and a look at the process on Windows. `peer.py` asks the
same about the programs that connect to Studio.

Ask while a connection stands or right after an answer came: on a Mac "nobody listens" and "another account listens" look
the same. And ask for the numeric address the connection uses: another program can listen on the same port of `::1`.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import socket
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import netwatch, platform_support

log = logging.getLogger("studio.listener")

OWN, OTHER, UNKNOWN = "own", "other", "unknown"
PROC = Path("/proc")
LISTEN = "0A"

Address = ipaddress.IPv4Address | ipaddress.IPv6Address
ANY = ipaddress.ip_address("::")


@dataclass(frozen=True)
class Listener:
    #: `ANY` also for a socket on every address
    address: Address
    #: Linux
    uid: int | None = None
    inode: str = ""
    #: macOS and Windows; None on a Mac: somebody lsof does not show
    pid: int | None = None

    def whose(self) -> str:
        if platform_support.IS_LINUX:
            # Docker hands its ports on as root, and root needs no trick to read what this account has
            return OWN if self.uid in (os.getuid(), 0) else OTHER
        if self.pid is None:
            return OTHER
        if platform_support.IS_WINDOWS:
            if self.pid in (0, 4):
                return UNKNOWN  # Windows itself listens for a program that uses its HTTP service
            return OWN if platform_support.process_is_own_account(self.pid) else OTHER
        return OWN


def owner(address: str, port: int) -> str:
    """OWN or OTHER account of the program that gets a connection to this address; UNKNOWN: the system does not say."""
    try:
        found = {one.whose() for one in _listeners(address, port)}
    except Exception:  # noqa: BLE001
        log.info("Could not see who listens on port %s", port, exc_info=True)
        return UNKNOWN
    return next((answer for answer in (OTHER, UNKNOWN, OWN) if answer in found), UNKNOWN)


def of_child(pid: int, address: str, port: int) -> str:
    """The same for a program Studio started. OWN is only that process or one of its group.

    Another program of the own account is UNKNOWN: the started program may be a script that hands the work to a service.
    """
    try:
        found = _listeners(address, port)
        if found and all(_held_by(pid, one) for one in found):
            return OWN
        return OTHER if any(one.whose() == OTHER for one in found) else UNKNOWN
    except Exception:  # noqa: BLE001
        log.info("Could not see who listens on port %s", port, exc_info=True)
        return UNKNOWN


def _listeners(address: str, port: int) -> list[Listener]:
    """Who gets a connection to `address`: a socket on exactly this address comes before one on all addresses."""
    wanted = ipaddress.ip_address(address)
    order: list[Address] = [wanted, ANY]
    if isinstance(wanted, ipaddress.IPv4Address):
        order = [wanted, ipaddress.ip_address(f"::ffff:{wanted}"), ipaddress.ip_address("0.0.0.0"), ANY]
    found = _table(port)
    # lsof shows only this account: whoever answers there and is not in its list is another one
    hidden = [Listener(wanted)] if platform_support.IS_MACOS else []
    return next((rows for a in order if (rows := [one for one in found if one.address == a])), hidden)


def _table(port: int) -> list[Listener]:
    if platform_support.IS_LINUX:
        return _linux(port)
    if platform_support.IS_WINDOWS:
        done = subprocess.run([netwatch._netstat_binary(), "-ano"], capture_output=True, timeout=15, check=False,
                              stdin=subprocess.DEVNULL, **platform_support.no_window_kwargs())
        return _named(netwatch.parse_netstat(done.stdout.decode("ascii", "replace")), port)
    return _mac(port)


def _linux(port: int) -> list[Listener]:
    found = []
    for table in ("tcp", "tcp6"):
        try:
            lines = (PROC / "net" / table).read_text().splitlines()[1:]
        except FileNotFoundError:
            continue  # IPv6 is off
        for line in lines:
            _, local, _, state, _, _, _, uid, _, inode, *_ = line.split()
            host, _, number = local.partition(":")
            if state == LISTEN and int(number, 16) == port:
                # 32-bit words in the byte order of the machine
                words = [int(host[i:i + 8], 16) for i in range(0, len(host), 8)]
                found.append(Listener(ipaddress.ip_address(struct.pack(f"={len(words)}I", *words)), uid=int(uid), inode=inode))
    return found


def _mac(port: int) -> list[Listener]:
    # A socket of our own beside it proves that lsof can see at all: in a sandbox it may show nothing
    with socket.create_server(("127.0.0.1", 0)) as known:
        proof = known.getsockname()[1]
        done = subprocess.run([netwatch._lsof_binary(), "-w", "-nP", f"-iTCP:{port}", f"-iTCP:{proof}", "-sTCP:LISTEN", "-F", "pcPnT"],
                              capture_output=True, text=True, errors="replace", timeout=10, check=False, stdin=subprocess.DEVNULL)
    sockets = netwatch.parse_lsof(done.stdout)
    if not any(one.pid == os.getpid() for one in _named(sockets, proof)):
        raise RuntimeError("lsof does not show the sockets of this account")
    return _named(sockets, port)


def _named(sockets: list[netwatch.Socket], port: int) -> list[Listener]:
    """The listening ones from the names lsof and netstat give them (`127.0.0.1:80`, `[::1]:80`, `*:80`)."""
    found = []
    for one in sockets:
        host, _, number = one.name.rpartition(":")
        if one.protocol != "TCP" or "->" in one.name or number != str(port):
            continue
        address = ANY if host == "*" else ipaddress.ip_address(host.strip("[]").partition("%")[0])
        found.append(Listener(address, pid=one.pid))
    return found


def _held_by(pid: int, one: Listener) -> bool:
    if one.pid == pid or one.inode and one.inode in _inodes(pid):
        return True
    members = set(netwatch._group_members(pid)) - {pid}
    return one.pid in members or bool(one.inode) and any(one.inode in _inodes(member) for member in members)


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
