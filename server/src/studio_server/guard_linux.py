"""Linux half of the Offline and Enterprise guard: proofs inside the lock and the socket audit.

`scripts/modes_linux.py` builds the lock (a user, network and mount namespace) and uses the readers of /proc in this
file. Nothing here needs a program of the system or administrator rights.
"""

import errno
import os
from pathlib import Path
import re
import socket
import struct
import sys
from typing import NamedTuple

PROC = Path("/proc")  # tests use a folder of their own
CIPHER = "data"  # the encrypted folder of gocryptfs inside `Workspace.gocryptfs`
WORKSPACE = "Workspace.gocryptfs"
SIOCGIFFLAGS, IFF_UP = 0x8913, 1  # include/uapi/linux/sockios.h, if.h
NS_GET_USERNS = 0xB701  # _IO(0xb7, 1), include/uapi/linux/nsfs.h: the user namespace that owns this namespace
# What the kernel answers in a network without a way out. EPERM and EACCES come from a filter that is even stricter.
REFUSED = (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EADDRNOTAVAIL, errno.EPERM, errno.EACCES)
OUTSIDE = ((socket.AF_INET, "192.0.2.1"), (socket.AF_INET6, "2001:db8::1"))  # documentation addresses (RFC 5737, 3849)
# The window needs these. The server and the models do not: with them a program could talk to the desktop by accident.
# XDG_RUNTIME_DIR too: D-Bus libraries find the session bus there without the first variable.
WINDOW_ONLY = ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS", "DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "XAUTHORITY")


# ---- reading /proc ---------------------------------------------------------------------
class Mount(NamedTuple):
    point: str
    kind: str
    source: str
    options: tuple  # of the mount point and of the file system


def _unescape(text):
    """mountinfo writes space, tab, newline and backslash as three octal digits."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), text)


def mounts():
    """Every mount this process sees, in the order they were made (proc_pid_mountinfo(5))."""
    found = []
    # Only "\n" ends a line. The kernel writes every other character of a folder name as it is, and `splitlines` would
    # break the line at some of them (CR, U+0085, U+2028): then no mount could be read any more, also not our own.
    for line in (PROC / "self/mountinfo").read_bytes().split(b"\n"):
        if not line:
            continue
        left, _, right = line.decode("utf-8", "surrogateescape").partition(" - ")
        fields, rest = left.split(" "), right.split(" ")
        if len(fields) < 6 or len(rest) < 3:
            raise RuntimeError("Unreadable list of mounts")
        options = (*fields[5].split(","), *rest[2].split(","))
        found.append(Mount(_unescape(fields[4]), rest[0], _unescape(rest[1]), options))
    return found


def workspace_mount(point, cipher):
    """True if `point` shows the encrypted folder `cipher`: mounted by gocryptfs, by this user, for this user only."""
    # The last mount on a folder is the one that is visible. gocryptfs writes a comma in the source as "_" (mount.go).
    top = next((m for m in reversed(mounts()) if m.point == str(point)), None)
    return bool(
        top
        and top.kind == "fuse.gocryptfs"
        and top.source == str(cipher).replace(",", "_")
        and f"user_id={os.getuid()}" in top.options
        and {"nosuid", "nodev"} <= set(top.options)
        and "allow_other" not in top.options
    )


def encrypted_image(home):
    home = Path(home).resolve()
    return workspace_mount(home, home.parent / WORKSPACE / CIPHER)


def status(pid="self"):
    """/proc/<pid>/status as a dictionary."""
    text = (PROC / str(pid) / "status").read_text(errors="replace")
    return {key: value.strip() for key, _, value in (line.partition(":") for line in text.splitlines())}


def own_namespace():
    """True in the user namespace that `modes_linux.enter` makes: it knows exactly one user, this one."""
    rows = [line.split() for line in (PROC / "self/uid_map").read_text().splitlines()]
    return rows == [[str(os.getuid())] * 2 + ["1"]]


def powerless():
    """No capability is left, none can come back, and no program can win rights by being started."""
    own = status()
    return own.get("NoNewPrivs") == "1" and all(int(own[f"Cap{k}"], 16) == 0 for k in ("Inh", "Prm", "Eff", "Bnd", "Amb"))


def interfaces_up():
    """Names of the network interfaces that are switched on. The kernel may add tunnels, which stay off."""
    import fcntl

    found = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        for _, name in socket.if_nameindex():
            request = struct.pack("16sh22x", name.encode(), 0)
            flags = struct.unpack("16sh22x", fcntl.ioctl(probe, SIOCGIFFLAGS, request))[1]
            if flags & IFF_UP:
                found.append(name)
    return found


def own_network():
    """The network namespace belongs to our own user namespace. A computer that is merely offline fails here."""
    import fcntl

    network = os.open(PROC / "self/ns/net", os.O_RDONLY)
    try:
        owner = fcntl.ioctl(network, NS_GET_USERNS)  # EPERM if the owner is a namespace above ours
    finally:
        os.close(network)
    try:
        return os.path.samestat(os.fstat(owner), os.stat(PROC / "self/ns/user"))
    finally:
        os.close(owner)


# ---- the proof at each start -----------------------------------------------------------
def _refused(family, kind, address):
    try:
        probe = socket.socket(family, kind)
    except OSError as exc:
        if family == socket.AF_INET6 and exc.errno in (errno.EAFNOSUPPORT, *REFUSED):
            return True  # this kernel has no IPv6 at all
        raise
    with probe:
        probe.setblocking(False)  # a connection that would be tried is a finding, not a wait
        return probe.connect_ex((address, 443)) in REFUSED


def check_sandbox():
    """Prove that nothing leaves this computer and that 127.0.0.1 works. Raises RuntimeError otherwise.

    A refused connection alone proves nothing: it looks the same with the network cable pulled. So the namespace itself
    is checked too. UDP `connect` sets a peer without sending anything.
    """
    try:
        if not own_namespace() or not own_network():
            raise RuntimeError("Studio runs outside its own network")
        if not powerless():
            raise RuntimeError("Studio still has capabilities")
        if interfaces_up() != ["lo"]:
            raise RuntimeError("Unexpected network interface")
        for family, address in OUTSIDE:
            for kind in (socket.SOCK_DGRAM, socket.SOCK_STREAM):
                if not _refused(family, kind, address):
                    raise RuntimeError("Outside connections are not refused")
        with socket.create_server(("127.0.0.1", 0)) as server:
            with socket.create_connection(server.getsockname(), timeout=3):
                pass
    except (OSError, ValueError, KeyError) as exc:
        raise RuntimeError(f"Network lock cannot be checked: {exc}") from exc
    for name in WINDOW_ONLY:
        os.environ.pop(name, None)


# ---- the check every two seconds -------------------------------------------------------
GONE = (FileNotFoundError, ProcessLookupError)  # the process ended while we looked


class Process(NamedTuple):
    pid: int
    parent: int
    session: int
    state: str


def processes():
    """Every process in /proc (proc_pid_stat(5)). The program name in brackets may itself contain brackets."""
    found = []
    for entry in PROC.iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            fields = (entry / "stat").read_text(errors="replace").rpartition(")")[2].split()
        except (*GONE, PermissionError):
            continue
        found.append(Process(int(entry.name), int(fields[1]), int(fields[3]), fields[0]))
    if not found:
        raise RuntimeError("Processes are not readable")
    return found


def _network(pid):
    """The network namespace of a process, or None if it is not ours to look at."""
    try:
        return os.readlink(PROC / str(pid) / "ns/net")
    except OSError:
        return None


def _endpoint(text):
    """`0100007F:1F90` as (address, port). The kernel prints each 32-bit word in the byte order of the processor."""
    address, _, port = text.partition(":")
    words = [int(address[i:i + 8], 16).to_bytes(4, sys.byteorder) for i in range(0, len(address), 8)]
    raw = b"".join(words)
    return socket.inet_ntop(socket.AF_INET if len(raw) == 4 else socket.AF_INET6, raw), int(port, 16)


def _shown(address, port):
    return f"[{address}]:{port}" if ":" in address else f"{address}:{port}"


def _table(pid):
    """(protocol, name as lsof writes it, inode) of every socket in the network namespace of `pid`."""
    found = []
    for name in ("tcp", "tcp6", "udp", "udp6"):
        try:
            lines = (PROC / str(pid) / "net" / name).read_text().splitlines()
        except FileNotFoundError:
            if name.endswith("6") and (PROC / str(pid) / "net/tcp").exists():
                continue  # a kernel without IPv6
            raise
        if not lines:
            raise RuntimeError("Socket table is empty")  # even without a socket there is a headline
        for line in lines[1:]:
            fields = line.split()
            local, peer = _endpoint(fields[1]), _endpoint(fields[2])
            text = _shown(*local)
            if peer[1] or peer[0] not in ("0.0.0.0", "::"):
                text += "->" + _shown(*peer)
            found.append((name[:3].upper(), text, fields[9]))
    return found


def _inodes(pid):
    found = set()
    folder = PROC / str(pid) / "fd"
    for item in folder.iterdir():
        try:
            target = os.readlink(item)
        except GONE:
            continue
        if target.startswith("socket:["):
            found.add(target[8:-1])
    return found


def sockets(root):
    """(number of processes, sockets that reach beyond this computer) for `root`, its children and the whole lock.

    In the lock everything in our network namespace is Studio's, also a program whose parent has ended. A child that
    made a namespace of its own is found through the process tree. Raises if it cannot look.
    """
    from . import netwatch

    everyone = [p for p in processes() if p.state != "Z"]
    pids = {os.getpid()} | ({root} if root > 1 else set())
    while more := {p.pid for p in everyone if p.parent in pids} - pids:
        pids |= more
    own = _network(os.getpid())
    if own is None:
        raise RuntimeError("Network namespace is not readable")
    if own_namespace():
        pids |= {p.pid for p in everyone if _network(p.pid) == own}
    tables, owners = {}, {}
    for pid in sorted(pids):
        try:
            place = _network(pid) or f"process {pid}"
            if place not in tables:
                tables[place] = _table(pid)
            for inode in _inodes(pid):
                owners.setdefault(inode, pid)
        except GONE:
            continue
        except PermissionError:
            # A process may hide its files. Its sockets are still in the table of the namespace, without an owner.
            if place not in tables:
                raise RuntimeError("Socket audit unavailable") from None
    if own not in tables:
        raise RuntimeError("Socket audit unavailable")
    issues = []
    for rows in tables.values():
        for protocol, name, inode in rows:
            pid = owners.get(inode)
            if pid is None and not own_namespace():
                continue  # outside the lock the table also shows the sockets of other programs
            # Without an owner: a program that hides its files, or a connection that is just closing
            pid = pid or (root if root > 1 else os.getpid())
            if netwatch.classify([netwatch.Socket(pid, str(pid), protocol, name)]):
                issues.append({"pid": pid, "protocol": protocol})
    return len(pids), issues


def broker_connect(address):
    """The transfer service of the supervisor. A socket with a path works across network namespaces."""
    channel = socket.socket(socket.AF_UNIX)
    try:
        channel.settimeout(3)
        channel.connect(address)
        return channel
    except BaseException:
        channel.close()
        raise
