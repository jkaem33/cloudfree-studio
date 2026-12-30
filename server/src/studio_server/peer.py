"""Does a request come from a program of this account?

Studio has no login, and every account of a computer reaches its 127.0.0.1. What another account can read that way
is described in SECURITY.md. Starting a program with this person's rights is more than reading, so `connections.py`
asks here before every change. The system says whose socket the other end is: `/proc/net/tcp` on Linux, `lsof` on a
Mac (it shows only sockets of the own account), `netstat` and a look at the process on Windows (another account's
process cannot be opened). What cannot be seen counts as foreign, also a client that has already hung up.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import struct
import subprocess
from pathlib import Path

from . import netwatch, platform_support

log = logging.getLogger("studio.peer")
PROC = Path("/proc/net")
ESTABLISHED = "01"


def same_account(host: str, port: int, server_port: int) -> bool:
    try:
        address = ipaddress.ip_address(host)
        if not address.is_loopback:
            return False
        if platform_support.IS_LINUX:
            return _linux(address, port, server_port)
        name = f"[{address}]:{port}->" if address.version == 6 else f"{address}:{port}->"
        ours = lambda s: s.name.startswith(name) and s.name.endswith(f":{server_port}") and s.pid != os.getpid()  # noqa: E731
        if platform_support.IS_WINDOWS:
            done = subprocess.run([netwatch._netstat_binary(), "-ano"], capture_output=True, timeout=15, check=False,
                                  stdin=subprocess.DEVNULL, **platform_support.no_window_kwargs())
            found = [s for s in netwatch.parse_netstat(done.stdout.decode("ascii", "replace")) if ours(s)]
            return bool(found) and all(platform_support._winapi().process_start(s.pid) for s in found)
        done = subprocess.run([netwatch.LSOF, "-nP", f"-iTCP:{port}", "-F", "pcPnT"], capture_output=True, text=True, timeout=10, check=False)
        return any(ours(s) for s in netwatch.parse_lsof(done.stdout))
    except Exception:  # noqa: BLE001 - no answer is a no
        log.warning("Could not see whose connection this is", exc_info=True)
        return False


def _linux(address: ipaddress.IPv4Address | ipaddress.IPv6Address, port: int, server_port: int) -> bool:
    raw = address.packed
    # a program may use an IPv6 socket for 127.0.0.1
    forms = {_words(raw)} | ({_words(bytes(10) + b"\xff\xff" + raw)} if address.version == 4 else set())
    wanted = {f"{form}:{port:04X}" for form in forms}
    owners = []
    for table in ("tcp", "tcp6"):
        try:
            lines = (PROC / table).read_text().splitlines()[1:]
        except FileNotFoundError:
            continue  # IPv6 is off
        for line in lines:
            _, local, remote, state, _, _, _, uid, *_ = line.split()
            # a socket nobody holds any more says uid 0, so only a living connection counts
            if local in wanted and remote.endswith(f":{server_port:04X}") and state == ESTABLISHED:
                owners.append(int(uid))
    return bool(owners) and all(uid in (os.getuid(), 0) for uid in owners)


def _words(raw: bytes) -> str:
    """An address as /proc writes it: 32-bit words in the byte order of the machine."""
    return "".join(f"{word:08X}" for word in struct.unpack(f"={len(raw) // 4}I", raw))
