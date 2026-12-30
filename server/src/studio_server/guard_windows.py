"""Windows: the server's side of the Offline and Enterprise modes, inside the AppContainer.

`scripts/modes_windows.py` starts the server in an AppContainer without any network capability. This module proves
at each start that the lock really holds, asks outside for the connections of Studio's processes, and talks to the
supervisor over a named pipe. It also holds the thin Windows layer both sides share.

What Windows allows inside, and where that is written down:

- Without a network capability every connection to another computer is refused, also for child processes, because
  they inherit the token.
- Two processes with the *same* package SID may talk over 127.0.0.1 without an exemption. A connection between the
  container and any other program of this computer is dropped, in both directions. (James Forshaw, "Understanding
  Network Access in Windows AppContainers", Project Zero, 2021: filters IsAppContainerLoopback and AppContainerLoopback.)
- UDP is dropped without an error, so this module cannot ask about it. Both protocols need the same missing capability;
  `scripts/ci/modes_windows_check.py` proves on a real Windows that no datagram leaves and that no answer comes.
- An object is open to the container only if its access list names the user *and* the container.
  (Microsoft, "Implementing an AppContainer")

Standard library only and no import from this package: `modes_windows.py` loads this file on its own, too. Structures
use types of a fixed size, so that tests can check them on every system.
"""

from __future__ import annotations

import ctypes
import ipaddress
import json
import os
import socket
import struct
import threading
import time
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace
from typing import Any

DWORD, BOOL, HANDLE = ctypes.c_uint32, ctypes.c_int32, ctypes.c_void_p
WSTR, PTR, SIZE_T, WCHAR = ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint16
HRESULT, LARGE = ctypes.c_int32, ctypes.c_int64
P = ctypes.POINTER

INVALID_HANDLE = ctypes.c_void_p(-1).value
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_USER, TOKEN_IS_APPCONTAINER, TOKEN_CAPABILITIES, TOKEN_APPCONTAINER_SID = 1, 29, 30, 31  # TOKEN_INFORMATION_CLASS
TH32CS_SNAPPROCESS = 0x00000002
TCP_TABLE_OWNER_PID_ALL, UDP_TABLE_OWNER_PID = 5, 1
AF_INET, AF_INET6 = 2, 23  # the numbers of Windows, not those of the system a test runs on
JOB_PROCESS_LIST = 3  # JobObjectBasicProcessIdList

ERROR_FILE_NOT_FOUND, ERROR_ACCESS_DENIED = 2, 5
ERROR_NO_MORE_FILES, ERROR_BROKEN_PIPE, ERROR_INSUFFICIENT_BUFFER = 18, 109, 122
ERROR_PIPE_BUSY, ERROR_NO_DATA, ERROR_PIPE_NOT_CONNECTED, ERROR_MORE_DATA = 231, 232, 233, 234
ERROR_OPERATION_ABORTED, ERROR_IO_PENDING = 995, 997
ENDED = (ERROR_BROKEN_PIPE, ERROR_NO_DATA, ERROR_PIPE_NOT_CONNECTED)
WAIT_TIMEOUT, INFINITE = 258, 0xFFFFFFFF
WSAEACCES = 10013
# No route or no such protocol: nothing was sent, but the answer says nothing about the lock either.
NO_NETWORK = (10047, 10049, 10050, 10051, 10065)

# FILE_GENERIC_READ | FILE_WRITE_DATA | FILE_WRITE_ATTRIBUTES. Not FILE_GENERIC_WRITE: for a pipe that would include
# the right to create further instances of it (Microsoft, "Named Pipe Security and Access Rights").
PIPE_CLIENT = 0x0012018B
FILE_FLAG_OVERLAPPED = 0x40000000
SQOS_IDENTIFICATION = 0x00110000  # SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION: the server cannot act as the client
OPEN_EXISTING = 3


class SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", PTR), ("Attributes", DWORD)]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", DWORD), ("cntUsage", DWORD), ("th32ProcessID", DWORD), ("th32DefaultHeapID", SIZE_T),
                ("th32ModuleID", DWORD), ("cntThreads", DWORD), ("th32ParentProcessID", DWORD),
                ("pcPriClassBase", ctypes.c_int32), ("dwFlags", DWORD), ("szExeFile", WCHAR * 260)]


# Rows of GetExtendedTcpTable and GetExtendedUdpTable behind a DWORD with their number. Ports are in network order.
TCP4_ROW = struct.Struct("<I4sI4sII")  # state, local, port, remote, port, pid
TCP6_ROW = struct.Struct("<16sII16sIIII")  # local, scope, port, remote, scope, port, state, pid
UDP4_ROW = struct.Struct("<4sII")  # local, port, pid
UDP6_ROW = struct.Struct("<16sIII")  # local, scope, port, pid

PROTOTYPES: dict[str, dict[str, tuple]] = {
    "kernel32": {
        "CloseHandle": (BOOL, HANDLE),
        "GetCurrentProcess": (HANDLE,),
        "OpenProcess": (HANDLE, DWORD, BOOL, DWORD),
        "CreateToolhelp32Snapshot": (HANDLE, DWORD, DWORD),
        "Process32FirstW": (BOOL, HANDLE, P(PROCESSENTRY32W)),
        "Process32NextW": (BOOL, HANDLE, P(PROCESSENTRY32W)),
        "QueryInformationJobObject": (BOOL, HANDLE, ctypes.c_int, PTR, DWORD, P(DWORD)),
        "LocalFree": (PTR, PTR),
    },
    "advapi32": {
        "OpenProcessToken": (BOOL, HANDLE, DWORD, P(HANDLE)),
        "GetTokenInformation": (BOOL, HANDLE, ctypes.c_int, PTR, DWORD, P(DWORD)),
        "ConvertSidToStringSidW": (BOOL, PTR, P(PTR)),
    },
    "iphlpapi": {
        "GetExtendedTcpTable": (DWORD, PTR, P(DWORD), BOOL, DWORD, ctypes.c_int, DWORD),
        "GetExtendedUdpTable": (DWORD, PTR, P(DWORD), BOOL, DWORD, ctypes.c_int, DWORD),
    },
}

Token = namedtuple("Token", "container sid capabilities")
Process = namedtuple("Process", "pid parent name")
Socket = namedtuple("Socket", "protocol local remote pid")
Tcp = namedtuple("Tcp", "state local local_port remote remote_port pid")
LISTENING = 2  # MIB_TCP_STATE_LISTEN


def failure(name: str, code: int) -> OSError:
    """The error of a Windows call, with its number in `winerror` on every system."""
    text = ctypes.FormatError(code) if hasattr(ctypes, "FormatError") else "error"
    error = OSError(13 if code == ERROR_ACCESS_DENIED else 22, f"{name}: {text.strip()} ({code})", None, code)
    if getattr(error, "winerror", None) != code:
        error.winerror = code
    return error


def text_of(units: Any) -> str:
    """A WCHAR array as text (its units are 16 bit on every system)."""
    return bytes(units).decode("utf-16-le", "replace").split("\0", 1)[0]


class Win32:
    """The calls as Windows has them, each with its complete prototype. No decision is made in here."""

    prototypes: dict[str, dict[str, tuple]] = PROTOTYPES

    def __init__(self, load: Any = None) -> None:
        load = load or (lambda name: ctypes.WinDLL(name, use_last_error=True))  # type: ignore[attr-defined]
        for library, functions in self.prototypes.items():
            module, bound = load(library), {}
            for name, (result, *arguments) in functions.items():
                call = getattr(module, name)
                call.restype, call.argtypes = result, arguments
                bound[name] = call
            setattr(self, library, SimpleNamespace(**bound))

    @staticmethod
    def error() -> int:
        return ctypes.get_last_error()  # type: ignore[attr-defined]

    def check(self, name: str, result: Any) -> Any:
        if not result:
            raise failure(name, self.error())
        return result

    # ---- tokens
    def sid_text(self, sid: Any) -> str:
        out = PTR()
        self.check("ConvertSidToStringSid", self.advapi32.ConvertSidToStringSidW(sid, ctypes.byref(out)))
        try:
            return ctypes.wstring_at(out.value)
        finally:
            self.kernel32.LocalFree(out)

    def _token_information(self, token: Any, kind: int) -> Any:
        size = DWORD()
        self.advapi32.GetTokenInformation(token, kind, None, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(max(size.value, 8))
        self.check("GetTokenInformation",
                   self.advapi32.GetTokenInformation(token, kind, buffer, len(buffer), ctypes.byref(size)))
        return buffer

    def token(self, process: Any = None) -> Token:
        """AppContainer or not, its SID and its capabilities. `process` is a handle; None = this process."""
        handle = HANDLE()
        self.check("OpenProcessToken", self.advapi32.OpenProcessToken(
            process or self.kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(handle)))
        try:
            if not DWORD.from_buffer(self._token_information(handle, TOKEN_IS_APPCONTAINER)).value:
                return Token(False, None, [])
            # The buffer must live while the SID is read: it points into it.
            buffer = self._token_information(handle, TOKEN_APPCONTAINER_SID)
            sid = PTR.from_buffer(buffer).value
            name = self.sid_text(sid) if sid else None
            groups = self._token_information(handle, TOKEN_CAPABILITIES)
            count = DWORD.from_buffer(groups).value
            rows = (SID_AND_ATTRIBUTES * count).from_buffer(groups, ctypes.sizeof(PTR)) if count else ()
            return Token(True, name, [self.sid_text(row.Sid) for row in rows])
        finally:
            self.kernel32.CloseHandle(handle)

    def user_sid(self, process: Any = None) -> str:
        """The account a process runs in. `process` is a handle; None = this process."""
        handle = HANDLE()
        self.check("OpenProcessToken", self.advapi32.OpenProcessToken(
            process or self.kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(handle)))
        try:
            buffer = self._token_information(handle, TOKEN_USER)
            return self.sid_text(PTR.from_buffer(buffer).value)
        finally:
            self.kernel32.CloseHandle(handle)

    def own_account(self, pid: int) -> bool:
        """The process runs in the account of this one. That it can be opened says nothing: its owner decides who may."""
        handle = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            return self.user_sid(handle) == self.user_sid()
        except OSError:
            return False
        finally:
            self.kernel32.CloseHandle(handle)

    def package_sid(self, pid: int) -> str | None:
        """The SID of the AppContainer a process runs in, or None (no container, gone, or not ours to ask)."""
        handle = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            return self.token(handle).sid
        except OSError:
            return None
        finally:
            self.kernel32.CloseHandle(handle)

    # ---- processes and connections
    def processes(self) -> list[Process]:
        snapshot = self.kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snapshot in (None, INVALID_HANDLE):
            raise failure("CreateToolhelp32Snapshot", self.error())
        try:
            entry, found = PROCESSENTRY32W(), []
            entry.dwSize = ctypes.sizeof(entry)
            more = self.kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while more:
                found.append(Process(entry.th32ProcessID, entry.th32ParentProcessID, text_of(entry.szExeFile)))
                more = self.kernel32.Process32NextW(snapshot, ctypes.byref(entry))
            if self.error() != ERROR_NO_MORE_FILES or not found:
                raise failure("Process32Next", self.error())
            return found
        finally:
            self.kernel32.CloseHandle(snapshot)

    def job_processes(self, job: Any = None) -> list[int]:
        """The processes of a job and of the jobs inside it. None = the job this process runs in."""
        count = 256
        while count <= 65536:
            buffer = (SIZE_T * (count + 1))()  # two DWORDs (assigned, listed), then the process ids
            if self.kernel32.QueryInformationJobObject(job, JOB_PROCESS_LIST, buffer, ctypes.sizeof(buffer), None):
                assigned, listed = struct.unpack_from("<II", buffer)
                if listed >= assigned:
                    return list(buffer[1:listed + 1])
            elif self.error() != ERROR_MORE_DATA:
                raise failure("QueryInformationJobObject", self.error())
            count *= 4
        raise RuntimeError("Incomplete process list")

    def _table(self, call: Any, name: str, family: int, kind: int) -> bytes:
        size = DWORD(16384)
        for _ in range(8):  # the table can grow between two calls
            buffer = ctypes.create_string_buffer(size.value)
            code = call(buffer, ctypes.byref(size), False, family, kind, 0)
            if not code:
                return buffer.raw
            if code != ERROR_INSUFFICIENT_BUFFER:
                raise failure(name, code)
            size.value += 4096 + size.value // 4  # faster than another program can open connections
        raise RuntimeError(f"{name}: the table keeps growing")

    def tcp(self) -> list[Tcp]:
        call, found = self.iphlpapi.GetExtendedTcpTable, []
        for row in rows(self._table(call, "GetExtendedTcpTable", AF_INET, TCP_TABLE_OWNER_PID_ALL), TCP4_ROW):
            found.append(Tcp(row[0], address(row[1]), port_number(row[2]), address(row[3]), port_number(row[4]), row[5]))
        for row in rows(self._table(call, "GetExtendedTcpTable", AF_INET6, TCP_TABLE_OWNER_PID_ALL), TCP6_ROW):
            found.append(Tcp(row[6], address(row[0]), port_number(row[2]), address(row[3]), port_number(row[5]), row[7]))
        return found

    def connections(self) -> list[Socket]:
        udp = self.iphlpapi.GetExtendedUdpTable
        found = [Socket("TCP", row.local, row.remote, row.pid) for row in self.tcp()]
        for row in rows(self._table(udp, "GetExtendedUdpTable", AF_INET, UDP_TABLE_OWNER_PID), UDP4_ROW):
            found.append(Socket("UDP", address(row[0]), None, row[2]))
        for row in rows(self._table(udp, "GetExtendedUdpTable", AF_INET6, UDP_TABLE_OWNER_PID), UDP6_ROW):
            found.append(Socket("UDP", address(row[0]), None, row[3]))
        return found


def rows(table: bytes, row: struct.Struct) -> list[tuple]:
    count = struct.unpack_from("<I", table)[0]
    if 4 + count * row.size > len(table):
        raise RuntimeError("Incomplete socket table")
    return [row.unpack_from(table, 4 + i * row.size) for i in range(count)]


def address(raw: bytes) -> Any:
    found = ipaddress.ip_address(raw)
    return getattr(found, "ipv4_mapped", None) or found


def port_number(raw: int) -> int:
    """A port of the tables: two bytes in network order at the start of a DWORD."""
    return int.from_bytes((raw & 0xFFFF).to_bytes(2, "little"), "big")


def own_client(api: Any, host: Any, client_port: int, server_port: int) -> bool | None:
    """Does the client of a connection to our `server_port` run in this account? None: the list does not even show us."""
    table = api.tcp()
    if not any(row.state == LISTENING and row.local_port == server_port and row.pid == os.getpid() for row in table):
        return None
    # Not only established ones: a client may say that it is done and still wait for the answer
    owners = {row.pid for row in table if (row.local, row.local_port, row.remote_port) == (host, client_port, server_port)}
    return bool(owners) and all(api.own_account(pid) for pid in owners)


_win32: Any = None


def win32() -> Any:
    """The Windows layer. Tests replace this function."""
    global _win32
    if _win32 is None:
        _win32 = Win32()
    return _win32


def io() -> Any:
    """CPython's own layer for pipes with overlapped I/O (`multiprocessing` uses it, too). Tests replace this function."""
    import _winapi

    return _winapi


# ---- named pipes -----------------------------------------------------------------------
class Pipe:
    """A connected pipe that behaves like a socket: `recv`, `sendall`, `settimeout`, `close`.

    Reading and writing at the same time needs overlapped I/O: on an ordinary handle a waiting read blocks every write.
    `abort` wakes both sides at once; the handle is closed only after they left.
    """

    def __init__(self, handle: int) -> None:
        self.api, self.handle, self.timeout = io(), handle, None
        self._stop = self.api.CreateEventW(0, True, False, None)
        self._state = threading.Condition()
        self._busy, self._open = 0, True
        self._reading, self._writing = threading.Lock(), threading.Lock()

    def __enter__(self) -> Pipe:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def settimeout(self, seconds: float | None) -> None:
        self.timeout = seconds

    def _finish(self, start: Any, deadline: float | None) -> tuple[Any, int]:
        with self._state:
            if not self._open:
                raise BrokenPipeError("closed")
            self._busy += 1
        try:
            operation, code = start()
            waited = None
            try:
                if code == ERROR_IO_PENDING:
                    left = INFINITE if deadline is None else max(0, int((deadline - time.monotonic()) * 1000))
                    waited = self.api.WaitForMultipleObjects([operation.event, self._stop], False, left)
                    if waited:  # 1 = `abort`, WAIT_TIMEOUT = too late
                        operation.cancel()
            except BaseException:
                operation.cancel()
                raise
            finally:
                # Always wait for the end, also after a cancel: until then Windows owns the buffer.
                count, code = operation.GetOverlappedResult(True)
            if code == ERROR_OPERATION_ABORTED:
                raise TimeoutError("timed out") if waited == WAIT_TIMEOUT else BrokenPipeError("closed")
            return operation, count
        finally:
            with self._state:
                self._busy -= 1
                self._state.notify_all()

    def _deadline(self) -> float | None:
        return None if self.timeout is None else time.monotonic() + self.timeout

    def recv(self, size: int) -> bytes:
        """Up to `size` bytes; nothing at the end of the stream."""
        with self._reading:
            try:
                operation, count = self._finish(lambda: self.api.ReadFile(self.handle, size, overlapped=True), self._deadline())
            except OSError as exc:
                if getattr(exc, "winerror", None) in ENDED:
                    return b""
                raise
            return bytes(operation.getbuffer()[:count])

    def sendall(self, data: Any) -> None:
        view, deadline = memoryview(data), self._deadline()
        with self._writing:
            while view:
                part = bytes(view[:65536])
                _, count = self._finish(lambda part=part: self.api.WriteFile(self.handle, part, overlapped=True), deadline)
                view = view[count:]

    def abort(self) -> None:
        with self._state:
            if self._open:
                self._open = False
                self.api.SetEvent(self._stop)

    def close(self) -> None:
        self.abort()
        with self._state:
            self._state.wait_for(lambda: not self._busy)
            handle, self.handle = self.handle, None
        if handle is not None:
            self.api.CloseHandle(handle)
            self.api.CloseHandle(self._stop)


def connect_pipe(name: str, timeout: float = 3) -> Pipe:
    api, end = io(), time.monotonic() + timeout
    while True:
        try:
            return Pipe(api.CreateFile(name, PIPE_CLIENT, 0, 0, OPEN_EXISTING, FILE_FLAG_OVERLAPPED | SQOS_IDENTIFICATION, 0))
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (ERROR_PIPE_BUSY, ERROR_FILE_NOT_FOUND) or time.monotonic() > end:
                raise
            time.sleep(0.02)


def broker_connect(address: str) -> Pipe:
    """The supervisor's service for approved downloads."""
    channel = connect_pipe(address)
    channel.settimeout(3)
    return channel


# ---- the checks ------------------------------------------------------------------------
PROBES = [(socket.AF_INET, "192.0.2.1"), (socket.AF_INET6, "2001:db8::1")]  # addresses for documentation, nobody has them
_proved = False


def refused(family: int, target: str, seconds: float = 3) -> bool:
    """True if Windows itself refused a connection to `target`, False if there is no such network at all. Else RuntimeError.

    Only TCP can be asked this way. Windows drops UDP of the container without a word: `send` reports success and
    nothing leaves (`scripts/ci/modes_windows_check.py` proves that with a question that gets no answer).
    """
    try:
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.settimeout(seconds)
            probe.connect((target, 443))
    except OSError as exc:
        code = getattr(exc, "winerror", None) or exc.errno
        if code == WSAEACCES:
            return True
        if code in NO_NETWORK:
            return False
        raise RuntimeError(f"The network lock is missing ({target}: {exc})") from exc
    raise RuntimeError(f"The network lock is missing ({target} can be reached)")


def outside_closed(port: int, seconds: float = 2) -> None:
    """A program of this computer outside the container listens on `port`. The container must not reach it.

    Windows drops such a connection without an answer. This also proves the lock while there is no network.
    """
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=seconds):
            pass
    except TimeoutError:
        return
    except OSError as exc:
        if (getattr(exc, "winerror", None) or exc.errno) == WSAEACCES:
            return
        raise RuntimeError(f"The network lock could not be checked ({exc})") from exc
    raise RuntimeError("The network lock is missing (another program of this computer can be reached)")


def loopback_works(seconds: float = 5) -> None:
    """Studio talks to its model programs over 127.0.0.1."""
    try:
        with socket.create_server(("127.0.0.1", 0)) as server:
            server.settimeout(seconds)
            with socket.create_connection(server.getsockname()[:2], timeout=seconds) as client:
                peer = server.accept()[0]
                with peer:
                    client.sendall(b"ok")
                    peer.settimeout(seconds)
                    if peer.recv(2) == b"ok":
                        return
    except OSError as exc:
        raise RuntimeError(f"Studio cannot reach its own programs ({exc})") from exc
    raise RuntimeError("Studio cannot reach its own programs")


def check_sandbox() -> None:
    """Raise unless this process runs in an AppContainer without capabilities and Windows refuses the ways out."""
    global _proved
    if _proved:  # a process keeps its token
        return
    token = win32().token()
    if not token.container or not token.sid:
        raise RuntimeError("The network lock is missing (no AppContainer)")
    if token.capabilities:
        raise RuntimeError(f"The network lock has a gap ({', '.join(token.capabilities)})")
    port = os.environ.get("STUDIO_OUTSIDE_PORT", "")
    if not port.isdigit():
        raise RuntimeError("Use the Studio launcher")
    for family, target in PROBES:
        refused(family, target)
    outside_closed(int(port))
    loopback_works()
    _proved = True


def open_new_folders() -> None:
    """Folders made with mode 0o700 stay usable in the container.

    On Windows Python gives them an access list with only SYSTEM, administrators and the owner (since 3.12.4, also in
    `tempfile`). The container is none of them, so it could not open its own new folder. The folders above are
    already private, so the ordinary inherited list is the right one. For each Python process inside.
    """
    real = os.mkdir

    def mkdir(path: Any, mode: int = 0o777, *, dir_fd: int | None = None) -> None:
        real(path, 0o777 if mode == 0o700 else mode, dir_fd=dir_fd)

    os.mkdir = mkdir


def null_device(kept: int | None = None) -> None:
    """`nul` works in the container. Windows refuses to open it there, so `modes_windows.Host.start` hands in an open one.

    Python opens it for every program it starts with `subprocess.DEVNULL`. `kept`: a file that already is `nul`, in a
    program that the server started.
    """
    real = os.open
    if kept is None:
        import msvcrt

        kept = msvcrt.open_osfhandle(int(os.environ.pop("STUDIO_NOTHING")), os.O_RDWR)  # type: ignore[attr-defined]

    def open_file(path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
        if isinstance(path, str) and path.lower() == os.devnull:
            return os.dup(kept)
        return real(path, flags, mode, dir_fd=dir_fd)

    os.open = open_file


def encrypted_image(home: Any) -> bool:
    """The data folder is the unlocked BitLocker volume.

    A container may not ask Windows about BitLocker. `modes_windows.serve` did so right before the start, from outside,
    and always replaces this variable. Here only a process inside a container gets a yes, and only for a whole drive.
    """
    checked = os.environ.get("STUDIO_VAULT_CHECKED", "")
    return bool(checked) and checked == str(home) and is_drive(home) and win32().token().container


def is_drive(path: Any) -> bool:
    path = Path(path)
    return bool(path.anchor) and path == Path(path.anchor)


def tree(root: int, found: list[Process]) -> set[int]:
    children: dict[int, list[int]] = {}
    for item in found:
        children.setdefault(item.parent, []).append(item.pid)
    ids, pending = {root}, [root]
    while pending:
        for pid in children.get(pending.pop(), []):
            if pid and pid not in ids:
                ids.add(pid)
                pending.append(pid)
    return ids


def leaves(item: Socket) -> bool:
    """A connection to another computer, or a socket other computers could reach."""
    remote = item.remote
    return not (remote if remote is not None and not remote.is_unspecified else item.local).is_loopback


def sockets(_root: int | None = None) -> tuple[int, list[dict[str, Any]]]:
    """All processes of Studio and every connection of theirs that leaves this computer. Raises if nobody could look.

    Windows shows the list of connections to nobody in a container. `modes_windows.serve` looks from outside and answers.
    """
    data = b""
    with connect_pipe(os.environ["STUDIO_LOOK"]) as pipe:
        pipe.settimeout(10)
        while not data.endswith(b"\n"):
            part = pipe.recv(65536)
            if not part:
                raise RuntimeError("The list of connections is unavailable")
            data += part
    count, found = json.loads(data)
    return count, found
